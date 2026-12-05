package onboardstore

import (
	"context"
	"errors"
	"slices"
	"testing"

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
