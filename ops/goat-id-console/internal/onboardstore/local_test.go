package onboardstore

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// rawSSHKeyRow reads the replicated row itself, not this site's view of it.
func rawSSHKeyRow(t *testing.T, s *Store, id string) (status string, installedAt int64, skip string) {
	t.Helper()
	row := s.DB().QueryRowContext(context.Background(),
		`SELECT status, installed_at, skip_reason FROM ssh_keys WHERE id = $1`, id)
	if err := row.Scan(&status, &installedAt, &skip); err != nil {
		t.Fatalf("read ssh_keys row %s: %v", id, err)
	}
	return status, installedAt, skip
}

// With a site, an installer's reports are this site's own: the key reads as
// installed here, the replicated row stays approved and untouched, and a
// revoke on the replicated row wins over the report (inventory C24, rule X9).
func TestInstallerReportsStayAtTheirSite(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := submittedSSHKey(t, a)
	if err := a.ApproveSSHKey(ctx, k.ID, "admin"); err != nil {
		t.Fatal(err)
	}

	if err := a.RecordSSHKeySkip(ctx, k.ID, "installer", "no manifest"); err != nil {
		t.Fatalf("skip report: %v", err)
	}
	got, err := a.SSHKeyByID(ctx, k.ID)
	if err != nil || got.Status != SSHKeyApproved || got.SkipReason != "no manifest" || got.SkipReportedBy != "installer" {
		t.Fatalf("after the skip report = %+v, %v; want approved with this site's skip note", got, err)
	}

	if err := a.MarkSSHKeyInstalled(ctx, k.ID, "installer"); err != nil {
		t.Fatalf("installed report: %v", err)
	}
	got, err = a.SSHKeyByID(ctx, k.ID)
	if err != nil || got.Status != SSHKeyInstalled || got.InstalledAt == 0 || got.SkipReason != "" {
		t.Fatalf("after the installed report = %+v, %v; want installed, a time, no skip note", got, err)
	}
	if status, at, skip := rawSSHKeyRow(t, a, k.ID); status != SSHKeyApproved || at != 0 || skip != "" {
		t.Fatalf("replicated row = (%s, %d, %q); want (approved, 0, \"\"): a report writes no replicated row", status, at, skip)
	}
	if installed, err := a.ListSSHKeys(ctx, SSHKeyInstalled); err != nil || !slices.ContainsFunc(installed, func(x SSHKey) bool { return x.ID == k.ID }) {
		t.Fatalf("installed list = %v, %v; want it to hold %s", installed, err, k.ID)
	}
	if err := a.MarkSSHKeyInstalled(ctx, k.ID, "installer"); !errors.Is(err, ErrSSHKeyWrongState) {
		t.Fatalf("second installed report: err = %v, want ErrSSHKeyWrongState", err)
	}
	if err := a.RecordSSHKeySkip(ctx, k.ID, "installer", "late"); !errors.Is(err, ErrSSHKeyWrongState) {
		t.Fatalf("skip report on an installed key: err = %v, want ErrSSHKeyWrongState", err)
	}

	if err := a.RevokeSSHKey(ctx, k.ID, "admin"); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	if got, err := a.SSHKeyByID(ctx, k.ID); err != nil || got.Status != SSHKeyRevoked {
		t.Fatalf("after the revoke = %+v, %v; want revoked although this site holds an install report", got, err)
	}
	// The cut-off case as replication delivers it: the revoke has reached
	// the row, and a host's report arrives at this site afterwards.
	if err := a.MarkSSHKeyInstalled(ctx, k.ID, "installer"); !errors.Is(err, ErrSSHKeyWrongState) {
		t.Fatalf("installed report on a revoked key: err = %v, want ErrSSHKeyWrongState", err)
	}
	if err := a.MarkSSHKeyInstalled(ctx, "sshk-ghost", "installer"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("installed report on an unknown key: err = %v, want ErrNotFound", err)
	}
}

// The local tables are in neither list that replicates.
func TestLocalTablesAreNotReplicated(t *testing.T) {
	for _, tb := range LocalTables {
		if slices.Contains(Tables, tb) || slices.Contains(ReplicatedTables, tb) {
			t.Fatalf("%s is local and also listed for replication", tb)
		}
	}
	if !slices.Contains(LocalTables, "ssh_key_installs") {
		t.Fatalf("LocalTables = %v, want ssh_key_installs", LocalTables)
	}
}

// With a site, an offboard's claim is this site's own: the proposal reads as
// offboarding here and offboard-requested on the replicated row, the result
// moves the replicated row once, and a stale claim is dropped without writing
// the row (inventory C11, class 3).
func TestOffboardClaimStaysAtItsSite(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	p := &Proposal{ID: "prop-off-local", Sponsor: "s", Env: "zagros", Handle: "h", Email: "h@example.org",
		Status: ProposalOffboardRequested, ManifestJSON: "{}"}
	if err := a.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	raw := func() string {
		t.Helper()
		var st string
		if err := a.DB().QueryRowContext(ctx, `SELECT status FROM onboard_proposals WHERE id = $1`, p.ID).Scan(&st); err != nil {
			t.Fatal(err)
		}
		return st
	}
	if err := a.ClaimOffboard(ctx, p.ID); err != nil {
		t.Fatalf("claim: %v", err)
	}
	got, err := a.GetProposal(ctx, p.ID)
	if err != nil || got.Status != ProposalOffboarding || got.ClaimedAt == 0 || got.ClaimSite != "site_a" {
		t.Fatalf("after the claim = %+v, %v; want offboarding, claimed here", got, err)
	}
	if st := raw(); st != ProposalOffboardRequested {
		t.Fatalf("replicated status = %s, want offboard-requested: a claim writes no replicated row", st)
	}
	if err := a.ClaimOffboard(ctx, p.ID); !errors.Is(err, ErrProposalNotOffboardRequested) {
		t.Fatalf("second claim: err = %v, want ErrProposalNotOffboardRequested", err)
	}
	if queued, err := a.ListProposals(ctx, ProposalOffboardRequested); err != nil || slices.ContainsFunc(queued, func(x Proposal) bool { return x.ID == p.ID }) {
		t.Fatalf("offboard queue = %v, %v; want the claimed proposal off it", queued, err)
	}
	if running, err := a.ListProposals(ctx, ProposalOffboarding); err != nil || !slices.ContainsFunc(running, func(x Proposal) bool { return x.ID == p.ID }) {
		t.Fatalf("offboarding list = %v, %v; want the claimed proposal on it", running, err)
	}

	// A claim older than the window is dropped, and the offboard is queued here again.
	if _, err := a.DB().ExecContext(ctx, `UPDATE offboard_claims SET claimed_at = 1 WHERE proposal_id = $1`, p.ID); err != nil {
		t.Fatal(err)
	}
	moved, err := a.RequeueStaleClaims(ctx, time.Minute)
	if err != nil || !slices.ContainsFunc(moved, func(x Proposal) bool { return x.ID == p.ID && x.Status == ProposalOffboardRequested }) {
		t.Fatalf("requeue = %v, %v; want the proposal back as offboard-requested", moved, err)
	}
	if got, _ := a.GetProposal(ctx, p.ID); got.Status != ProposalOffboardRequested {
		t.Fatalf("after the requeue status = %s, want offboard-requested", got.Status)
	}

	if err := a.ClaimOffboard(ctx, p.ID); err != nil {
		t.Fatalf("claim again: %v", err)
	}
	if err := a.SetOffboardResult(ctx, p.ID, ProposalOffboarded, "", "recorded"); err != nil {
		t.Fatalf("result: %v", err)
	}
	if st := raw(); st != ProposalOffboarded {
		t.Fatalf("replicated status = %s, want offboarded", st)
	}
	var claims int
	if err := a.DB().GetContext(ctx, &claims, `SELECT count(*) FROM offboard_claims WHERE proposal_id = $1`, p.ID); err != nil || claims != 0 {
		t.Fatalf("claims left = %d, %v; want 0", claims, err)
	}
}

// claimedOffboard is a proposal queued for offboarding and claimed at a, with
// helpers that write the replicated row as another site's result would arrive
// by replication, and count a's claims on it.
func claimedOffboard(t *testing.T, a *Store, id string) (replicate func(status string), claims func() int) {
	t.Helper()
	ctx := context.Background()
	p := &Proposal{ID: id, Sponsor: "s", Env: "zagros", Handle: "h", Email: id + "@example.org",
		Status: ProposalOffboardRequested, ManifestJSON: "{}"}
	if err := a.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	if err := a.ClaimOffboard(ctx, id); err != nil {
		t.Fatalf("claim: %v", err)
	}
	replicate = func(status string) {
		t.Helper()
		if _, err := a.DB().ExecContext(ctx, `UPDATE onboard_proposals SET status = $1 WHERE id = $2`, status, id); err != nil {
			t.Fatal(err)
		}
	}
	claims = func() int {
		t.Helper()
		var n int
		if err := a.DB().GetContext(ctx, &n, `SELECT count(*) FROM offboard_claims WHERE proposal_id = $1`, id); err != nil {
			t.Fatal(err)
		}
		return n
	}
	return replicate, claims
}

// A result this site's runner reports after another site's result landed is
// refused, and drops this site's claim: the offboard is no longer queued.
func TestRefusedOffboardResultDropsTheClaim(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	replicate, claims := claimedOffboard(t, a, "prop-off-refused")
	replicate(ProposalOffboarded)
	if err := a.SetOffboardResult(ctx, "prop-off-refused", ProposalOffboarded, "", "recorded"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("result after the other site's: err = %v, want ErrNotFound", err)
	}
	if n := claims(); n != 0 {
		t.Fatalf("claims left after a refused result = %d, want 0", n)
	}
}

// The stale-claim sweep drops a claim whose runner never reported on an
// offboard another site's runner finished, and does not re-queue a person
// already offboarded.
func TestStaleClaimSweepSkipsAFinishedOffboard(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	replicate, claims := claimedOffboard(t, a, "prop-off-swept")
	replicate(ProposalOffboarded)
	if _, err := a.DB().ExecContext(ctx, `UPDATE offboard_claims SET claimed_at = 1 WHERE proposal_id = $1`, "prop-off-swept"); err != nil {
		t.Fatal(err)
	}
	moved, err := a.RequeueStaleClaims(ctx, time.Minute)
	if err != nil {
		t.Fatalf("requeue: %v", err)
	}
	if slices.ContainsFunc(moved, func(x Proposal) bool { return x.ID == "prop-off-swept" }) {
		t.Fatalf("requeue = %v; want the offboarded proposal not re-queued", moved)
	}
	if n := claims(); n != 0 {
		t.Fatalf("claims left after the sweep = %d, want 0", n)
	}
}

// A claim left from an earlier offboard of the person does not hold a new
// request for it at this site: the proposal reads as queued and the runner
// claims it again.
func TestStaleOffboardClaimDoesNotBlockARerequest(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	const id = "prop-off-rerequest"
	replicate, _ := claimedOffboard(t, a, id)
	// The claim predates the new request; the other site's runner reported
	// the earlier offboard as failed and this site's never reported.
	if _, err := a.DB().ExecContext(ctx, `UPDATE offboard_claims SET claimed_at = claimed_at - 5 WHERE proposal_id = $1`, id); err != nil {
		t.Fatal(err)
	}
	replicate(ProposalOffboardFailed)
	if ok, err := a.RequestOffboard(ctx, id, "admin"); err != nil || !ok {
		t.Fatalf("re-request: %v, %v", ok, err)
	}
	if got, err := a.GetProposal(ctx, id); err != nil || got.Status != ProposalOffboardRequested {
		t.Fatalf("after the re-request = %+v, %v; want offboard-requested", got, err)
	}
	if queued, err := a.ListProposals(ctx, ProposalOffboardRequested); err != nil || !slices.ContainsFunc(queued, func(x Proposal) bool { return x.ID == id }) {
		t.Fatalf("offboard queue = %v, %v; want the re-requested proposal on it", queued, err)
	}
	if err := a.ClaimOffboard(ctx, id); err != nil {
		t.Fatalf("claim the re-request: %v", err)
	}
	if got, err := a.GetProposal(ctx, id); err != nil || got.Status != ProposalOffboarding {
		t.Fatalf("after the new claim = %+v, %v; want offboarding", got, err)
	}
}
