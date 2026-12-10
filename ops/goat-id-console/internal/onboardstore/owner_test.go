package onboardstore

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// The tests below open several stores on one database, each with its own site.
// That is what two sites' consoles see once the tables replicate and the
// sites are connected: the same rows, read by consoles that differ only in the
// site they were given.

var (
	siteHub   = siteid.Identity{Site: "site_a", Hub: "site_a"}
	siteOther = siteid.Identity{Site: "site_b", Hub: "site_a"}
)

func openAt(t *testing.T, dsn string, site siteid.Identity) *Store {
	t.Helper()
	s, err := Open(dsn, WithSite(site))
	if err != nil {
		t.Fatalf("open at %+v: %v", site, err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s
}

func approvedProposal(t *testing.T, s *Store, handle string) *Proposal {
	t.Helper()
	p := &Proposal{Sponsor: "op", Env: "zagros", Handle: handle, Email: handle + "@example.org", ManifestJSON: "{}", Status: ProposalApproved}
	if err := s.CreateProposal(context.Background(), p); err != nil {
		t.Fatalf("create %s: %v", handle, err)
	}
	return p
}

func proposalStatus(t *testing.T, s *Store, id string) string {
	t.Helper()
	p, err := s.GetProposal(context.Background(), id)
	if err != nil {
		t.Fatalf("get %s: %v", id, err)
	}
	return p.Status
}

func schemaVersion(t *testing.T, s *Store) int {
	t.Helper()
	v, err := pgstore.SchemaVersion(context.Background(), s.DB())
	if err != nil {
		t.Fatal(err)
	}
	return v
}

func TestClaimProposalAtOwnerSucceeds(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	b := openAt(t, dsn, siteOther)
	p := approvedProposal(t, b, "owned-by-b")
	if p.OwnerSite != "site_b" {
		t.Fatalf("OwnerSite after create = %q, want site_b", p.OwnerSite)
	}
	if got, err := b.GetProposal(ctx, p.ID); err != nil || got.OwnerSite != "site_b" {
		t.Fatalf("stored owner_site = %+v, %v; want site_b", got, err)
	}
	if err := b.ClaimProposal(ctx, p.ID); err != nil {
		t.Fatalf("claim at the owner: %v", err)
	}
	if st := proposalStatus(t, b, p.ID); st != ProposalOnboarding {
		t.Fatalf("status = %q, want onboarding", st)
	}
	// A second claim at the owner loses on status, as it always did.
	if err := b.ClaimProposal(ctx, p.ID); !errors.Is(err, ErrProposalNotApproved) {
		t.Fatalf("second claim: err = %v, want ErrProposalNotApproved", err)
	}
}

func TestClaimProposalAtNonOwnerFindsNothing(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)

	// Owned by the hub: the other site cannot claim it.
	pa := approvedProposal(t, a, "owned-by-a")
	if err := b.ClaimProposal(ctx, pa.ID); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("claim at site_b of a site_a row: err = %v, want ErrNotOwnerSite", err)
	}
	if st := proposalStatus(t, a, pa.ID); st != ProposalApproved {
		t.Fatalf("status after the refused claim = %q, want approved", st)
	}
	// Owned by the other site: the hub cannot claim it either. Being the hub
	// gives no claim on a row another site owns.
	pb := approvedProposal(t, b, "owned-by-b")
	if err := a.ClaimProposal(ctx, pb.ID); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("claim at the hub of a site_b row: err = %v, want ErrNotOwnerSite", err)
	}
	// Each owner then claims its own.
	if err := a.ClaimProposal(ctx, pa.ID); err != nil {
		t.Fatalf("claim at site_a: %v", err)
	}
	if err := b.ClaimProposal(ctx, pb.ID); err != nil {
		t.Fatalf("claim at site_b: %v", err)
	}
	if err := b.ClaimProposal(ctx, "prop-unknown"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("unknown id: err = %v, want ErrNotFound", err)
	}
}

func TestEmptyOwnerRowClaimableOnlyAtHub(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	// Written before any site was configured: no owner.
	single, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	p := approvedProposal(t, single, "older-row")

	b := openAt(t, dsn, siteOther)
	if got, err := b.GetProposal(ctx, p.ID); err != nil || got.OwnerSite != "" {
		t.Fatalf("older row owner_site = %+v, %v; want empty", got, err)
	}
	if err := b.ClaimProposal(ctx, p.ID); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("claim of an unowned row at site_b: err = %v, want ErrNotOwnerSite", err)
	}
	a := openAt(t, dsn, siteHub)
	if err := a.ClaimProposal(ctx, p.ID); err != nil {
		t.Fatalf("claim of an unowned row at the hub: %v", err)
	}
}

func TestSingleSiteClaimUnchangedAndSchemaStaysAtVersion1(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	s, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	if v := schemaVersion(t, s); v != 1 {
		t.Fatalf("single-site schema version = %d, want 1", v)
	}
	var cols int
	if err := s.DB().GetContext(ctx, &cols, `SELECT COUNT(*) FROM information_schema.columns
		WHERE table_schema = current_schema() AND column_name = 'owner_site'`); err != nil {
		t.Fatal(err)
	}
	if cols != 0 {
		t.Fatalf("single-site store has %d owner_site column(s), want none", cols)
	}
	p := approvedProposal(t, s, "single")
	if p.OwnerSite != "" {
		t.Fatalf("single-site OwnerSite = %q, want empty", p.OwnerSite)
	}
	if err := s.ClaimProposal(ctx, p.ID); err != nil {
		t.Fatalf("single-site claim: %v", err)
	}
	if err := s.ClaimProposal(ctx, p.ID); !errors.Is(err, ErrProposalNotApproved) {
		t.Fatalf("single-site second claim: err = %v, want ErrProposalNotApproved", err)
	}
	if _, err := s.RequeueStaleClaims(ctx, time.Minute); err != nil {
		t.Fatalf("single-site requeue sweep: %v", err)
	}

	// A site configured later moves the schema to version 2; a console opened
	// single-site afterwards (the site removed again) still works on it, and
	// claims any row, owned or not.
	a := openAt(t, dsn, siteHub)
	if v, want := schemaVersion(t, a), pgstore.MaxVersion(Migrations); v != want {
		t.Fatalf("schema version with a site = %d, want %d", v, want)
	}
	owned := approvedProposal(t, a, "owned-by-a")
	again, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = again.Close() })
	unowned := approvedProposal(t, again, "single-again")
	if got, err := again.GetProposal(ctx, unowned.ID); err != nil || got.OwnerSite != "" {
		t.Fatalf("row written single-site on the version 2 schema: %+v, %v; want no owner", got, err)
	}
	for _, id := range []string{owned.ID, unowned.ID} {
		if err := again.ClaimProposal(ctx, id); err != nil {
			t.Fatalf("single-site claim of %s on the version 2 schema: %v", id, err)
		}
	}
}

func TestClaimActionOwnerFiltered(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	p := approvedProposal(t, b, "reissue")
	if err := b.ClaimProposal(ctx, p.ID); err != nil {
		t.Fatal(err)
	}
	if err := b.SetProposalStatus(ctx, p.ID, ProposalOnboarded); err != nil {
		t.Fatal(err)
	}
	act, err := b.EnqueueAction(ctx, p.ID, ActionReissueHandset, "admin@example.org")
	if err != nil {
		t.Fatal(err)
	}
	if err := a.ClaimAction(ctx, act.ID, "onboard-runner-site_a"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("claim at site_a of a site_b action: err = %v, want ErrNotOwnerSite", err)
	}
	if err := b.ClaimAction(ctx, act.ID, "onboard-runner-site_b"); err != nil {
		t.Fatalf("claim at the owner: %v", err)
	}
	if err := b.ClaimAction(ctx, act.ID, "onboard-runner-site_b"); !errors.Is(err, ErrActionNotQueued) {
		t.Fatalf("second claim: err = %v, want ErrActionNotQueued", err)
	}
}

func TestReapersActOnlyOnOwnedRows(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)

	// A claim at site_b that its runner never reported on.
	p := approvedProposal(t, b, "stranded")
	if err := b.ClaimProposal(ctx, p.ID); err != nil {
		t.Fatal(err)
	}
	old := time.Now().Add(-time.Hour).Unix()
	if _, err := b.DB().ExecContext(ctx, `UPDATE onboard_proposals SET claimed_at = $1 WHERE id = $2`, old, p.ID); err != nil {
		t.Fatal(err)
	}
	moved, err := a.RequeueStaleClaims(ctx, time.Minute)
	if err != nil || len(moved) != 0 {
		t.Fatalf("requeue sweep at site_a moved %d row(s), err %v; want none", len(moved), err)
	}
	moved, err = b.RequeueStaleClaims(ctx, time.Minute)
	if err != nil || len(moved) != 1 || moved[0].ID != p.ID {
		t.Fatalf("requeue sweep at the owner moved %+v, err %v; want the stranded row", moved, err)
	}

	// An invite of site_b's, past its TTL for longer than the archive window.
	inv := &Invite{Sponsor: "op", Env: "zagros", ExpiresAt: time.Now().Add(-48 * time.Hour).Unix()}
	if _, err := b.MintInvite(ctx, inv); err != nil {
		t.Fatal(err)
	}
	// Read at site_a it is expired, and the stored row is left as it was.
	got, err := a.GetInvite(ctx, inv.ID)
	if err != nil || got.Status != InviteExpired {
		t.Fatalf("invite read at site_a = %+v, %v; want status expired", got, err)
	}
	var stored string
	if err := a.DB().GetContext(ctx, &stored, `SELECT status FROM onboard_invites WHERE id = $1`, inv.ID); err != nil {
		t.Fatal(err)
	}
	if stored != InviteInvited {
		t.Fatalf("a read at site_a wrote the invite: stored status = %q, want invited", stored)
	}
	archived, err := a.ArchiveStaleInvites(ctx, time.Hour)
	if err != nil || len(archived) != 0 {
		t.Fatalf("archive sweep at site_a moved %d invite(s), err %v; want none", len(archived), err)
	}
	archived, err = b.ArchiveStaleInvites(ctx, time.Hour)
	if err != nil || len(archived) != 1 || archived[0].ID != inv.ID {
		t.Fatalf("archive sweep at the owner moved %+v, err %v; want the expired invite", archived, err)
	}
}

// Racing claimers at the owner site, with the owner filter and SKIP LOCKED in
// the statement: exactly one wins, and no loser is told another site owns it.
func TestConcurrentClaimAtOwnerSiteOneWinner(t *testing.T) {
	ctx := context.Background()
	b := openAt(t, pgtest.DSN(t), siteOther)
	p := approvedProposal(t, b, "raced")
	wins, errs := race(t, func() error { return b.ClaimProposal(ctx, p.ID) })
	if wins != 1 {
		t.Fatalf("%d claims succeeded, want 1 (errors: %v)", wins, errs)
	}
	for _, err := range errs {
		if !errors.Is(err, ErrProposalNotApproved) {
			t.Fatalf("loser got %v, want ErrProposalNotApproved", err)
		}
	}
}

// A console started with no site on a store at schema version 2 whose tables
// replicate refuses to open: with no owner filter its claims and reapers would
// act on every site's rows, and two sites would mint for one proposal (review
// finding: the site settings lost on a redeploy). The test stands in for
// Spock's catalog with a table of the same name and the column read.
func TestSingleSiteOpenRefusesAReplicatedVersion2Store(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	s := openAt(t, dsn, siteHub)
	if v := schemaVersion(t, s); v < 2 {
		t.Fatalf("schema version = %d, want 2 or above after an open with a site", v)
	}
	for _, q := range []string{
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.replication_set_table (set_id oid, set_reloid regclass)`,
		`INSERT INTO spock.replication_set_table VALUES (1, to_regclass(quote_ident(current_schema()) || '.onboard_proposals'))`,
	} {
		if _, err := s.DB().ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() {
		_, _ = s.DB().ExecContext(context.Background(), `DELETE FROM spock.replication_set_table
			WHERE set_reloid = to_regclass(quote_ident(current_schema()) || '.onboard_proposals')`)
	})
	_, err := Open(dsn)
	if err == nil || !strings.Contains(err.Error(), "GOAT_SITE") {
		t.Fatalf("Open with no site on a replicated version 2 store: err = %v, want a refusal naming GOAT_SITE", err)
	}
}

// An offboard may be claimed at any site (inventory C11), so the site that
// took the claim is the one that requeues it when its runner does not report
// back, whoever owns the row. The owner requeueing it instead would put a live
// claim at another site back on the queue and run the offboard twice; and the
// claiming site, if it could not requeue, would strand it (review finding).
func TestOffboardRequeueOnlyAtTheClaimingSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	p := &Proposal{ID: "prop-off-claimed-at-b", Sponsor: "s", Env: "zagros", Handle: "off-b", Email: "off-b@example.org",
		Status: ProposalOffboardRequested, ManifestJSON: "{}"}
	if err := a.CreateProposal(ctx, p); err != nil {
		t.Fatalf("seed at site_a: %v", err)
	}
	if err := b.ClaimOffboard(ctx, p.ID); err != nil {
		t.Fatalf("claim offboard at site_b: %v", err)
	}
	// The claim is site_b's own row (local.go); the two stores share one
	// database here, so the site column is what keeps it site_b's.
	if _, err := a.DB().ExecContext(ctx, `UPDATE offboard_claims SET claimed_at = $1 WHERE proposal_id = $2`,
		time.Now().Add(-20*time.Minute).Unix(), p.ID); err != nil {
		t.Fatal(err)
	}

	moved, err := a.RequeueStaleClaims(ctx, 10*time.Minute)
	if err != nil {
		t.Fatalf("requeue at site_a: %v", err)
	}
	if len(moved) != 0 {
		t.Fatalf("site_a, the owner, requeued %+v: the claim is site_b's", moved)
	}
	moved, err = b.RequeueStaleClaims(ctx, 10*time.Minute)
	if err != nil {
		t.Fatalf("requeue at site_b: %v", err)
	}
	if len(moved) != 1 || moved[0].ID != p.ID {
		t.Fatalf("site_b, which claimed it, moved %+v; want exactly %q", moved, p.ID)
	}
	if got := proposalStatus(t, a, p.ID); got != ProposalOffboardRequested {
		t.Fatalf("status = %q, want %q", got, ProposalOffboardRequested)
	}
}
