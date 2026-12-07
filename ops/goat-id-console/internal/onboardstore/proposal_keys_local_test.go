package onboardstore

import (
	"context"
	"slices"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// rawProposalKeys reads the key columns of the replicated row itself.
func rawProposalKeys(t *testing.T, s *Store, id string) (setup, handset string) {
	t.Helper()
	row := struct {
		Setup   string `db:"setup_key"`
		Handset string `db:"handset_key"`
	}{}
	if err := s.DB().GetContext(context.Background(), &row,
		`SELECT setup_key, handset_key FROM onboard_proposals WHERE id = $1`, id); err != nil {
		t.Fatalf("read onboard_proposals row %s: %v", id, err)
	}
	return row.Setup, row.Handset
}

// localProposalKeys reads this site's held keys for a proposal; ok is false
// when the site holds no row for it.
func localProposalKeys(t *testing.T, s *Store, id string) (setup, handset string, ok bool) {
	t.Helper()
	var rows []struct {
		Setup   string `db:"setup_key"`
		Handset string `db:"handset_key"`
	}
	if err := s.DB().SelectContext(context.Background(), &rows,
		`SELECT setup_key, handset_key FROM onboard_proposal_keys WHERE proposal_id = $1`, id); err != nil {
		t.Fatalf("read onboard_proposal_keys for %s: %v", id, err)
	}
	if len(rows) == 0 {
		return "", "", false
	}
	return rows[0].Setup, rows[0].Handset, true
}

func wantRowWithoutKeys(t *testing.T, s *Store, id, when string) {
	t.Helper()
	if setup, handset := rawProposalKeys(t, s, id); setup != "" || handset != "" {
		t.Fatalf("%s: the replicated onboard_proposals row holds a key (setup %v, handset %v)", when, setup != "", handset != "")
	}
}

// With a site, the NetBird keys the runner minted for a person wait in
// onboard_proposal_keys at the proposal's owner site and are never written to
// the replicated onboard_proposals row (design island-mode-multi-writer.md
// §3.2, inventory C8). Every read at that site returns them; a later result
// with one key replaces only that key.
func TestProposalKeysStayAtTheOwnerSite(t *testing.T) {
	ctx := context.Background()
	if !slices.Contains(LocalTables, "onboard_proposal_keys") {
		t.Fatalf("LocalTables = %v, want onboard_proposal_keys", LocalTables)
	}
	if slices.Contains(ReplicatedTables, "onboard_proposal_keys") || slices.Contains(Tables, "onboard_proposal_keys") {
		t.Fatal("onboard_proposal_keys is in a replicated table list")
	}
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	p := approvedProposal(t, a, "keyed")
	if err := a.SetProposalResult(ctx, p.ID, ProposalOnboarded, "SETUP-1", "HANDSET-1", "/bundle", "", "", false); err != nil {
		t.Fatalf("result: %v", err)
	}
	wantRowWithoutKeys(t, a, p.ID, "after the result")
	if setup, handset, ok := localProposalKeys(t, a, p.ID); !ok || setup != "SETUP-1" || handset != "HANDSET-1" {
		t.Fatalf("local keys = %q, %q, held %v; want SETUP-1, HANDSET-1", setup, handset, ok)
	}
	got, err := a.GetProposal(ctx, p.ID)
	if err != nil || got.SetupKey != "SETUP-1" || got.HandsetKey != "HANDSET-1" || got.BundlePath != "/bundle" {
		t.Fatalf("GetProposal = %+v, %v; want both keys and the bundle path", got, err)
	}
	list, err := a.ListProposals(ctx, "")
	if err != nil {
		t.Fatal(err)
	}
	i := slices.IndexFunc(list, func(x Proposal) bool { return x.ID == p.ID })
	if i < 0 || list[i].SetupKey != "SETUP-1" || list[i].HandsetKey != "HANDSET-1" {
		t.Fatalf("ListProposals does not carry the keys for %s", p.ID)
	}

	// A resend with a corrected setup key alone keeps the handset key.
	if err := a.SetProposalResult(ctx, p.ID, ProposalOnboarded, "SETUP-2", "", "", "", "", false); err != nil {
		t.Fatalf("second result: %v", err)
	}
	wantRowWithoutKeys(t, a, p.ID, "after the second result")
	if setup, handset, _ := localProposalKeys(t, a, p.ID); setup != "SETUP-2" || handset != "HANDSET-1" {
		t.Fatalf("local keys after the second result = %q, %q; want SETUP-2, HANDSET-1", setup, handset)
	}

	// Another site's console reads the same row, as it would once the row
	// replicates, and finds no key in it: its own onboard_proposal_keys holds
	// none (here the shared table is emptied to stand for it).
	b := openAt(t, dsn, siteOther)
	if _, err := b.DB().ExecContext(ctx, `DELETE FROM onboard_proposal_keys`); err != nil {
		t.Fatal(err)
	}
	other, err := b.GetProposal(ctx, p.ID)
	if err != nil || other.SetupKey != "" || other.HandsetKey != "" {
		t.Fatalf("the other site's read = %+v, %v; want no key", other, err)
	}
}

// A reissue's new key goes to the owner site's table, and the proposal the
// reissue hands to the welcome resend carries the key it did not replace.
func TestReissueKeyStaysAtTheOwnerSite(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	p := approvedProposal(t, a, "reissued")
	if err := a.SetProposalResult(ctx, p.ID, ProposalOnboarded, "SETUP-1", "HANDSET-1", "", "", "", false); err != nil {
		t.Fatal(err)
	}
	act, err := a.EnqueueAction(ctx, p.ID, ActionReissueHandset, "fixture")
	if err != nil {
		t.Fatal(err)
	}
	if err := a.ClaimAction(ctx, act.ID, "runner"); err != nil {
		t.Fatal(err)
	}
	got, err := a.FinishReissue(ctx, act.ID, ActionDone, `{"handset_key_set":true}`, "", "", "HANDSET-2")
	if err != nil {
		t.Fatal(err)
	}
	if got.SetupKey != "SETUP-1" || got.HandsetKey != "HANDSET-2" {
		t.Fatalf("reissued proposal keys = %q, %q; want SETUP-1, HANDSET-2", got.SetupKey, got.HandsetKey)
	}
	wantRowWithoutKeys(t, a, p.ID, "after the reissue")
	if setup, handset, _ := localProposalKeys(t, a, p.ID); setup != "SETUP-1" || handset != "HANDSET-2" {
		t.Fatalf("local keys after the reissue = %q, %q; want SETUP-1, HANDSET-2", setup, handset)
	}
}

// A restore empties the setup key this site holds, as it emptied the column,
// so the re-mint's key is the one the welcome package hands over.
func TestRestoreEmptiesTheLocalSetupKey(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	p := &Proposal{ID: "restored", Handle: "restored", Email: "restored@example.test", Env: "zagros",
		Status: ProposalOnboarded, ManifestJSON: validRestoreManifest}
	if err := a.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	if err := a.SetProposalResult(ctx, p.ID, ProposalOnboarded, "SETUP-1", "HANDSET-1", "/bundle", "", "", false); err != nil {
		t.Fatal(err)
	}
	if moved, err := a.ArchiveProposal(ctx, p.ID, "left"); err != nil || !moved {
		t.Fatalf("archive: moved=%v err=%v", moved, err)
	}
	if moved, err := a.RestoreProposal(ctx, p.ID, "admin@example.test"); err != nil || !moved {
		t.Fatalf("restore: moved=%v err=%v", moved, err)
	}
	got, err := a.GetProposal(ctx, p.ID)
	if err != nil || got.SetupKey != "" || got.Status != ProposalApproved {
		t.Fatalf("restored proposal = %+v, %v; want approved with no setup key", got, err)
	}
	wantRowWithoutKeys(t, a, p.ID, "after the restore")
}

// Keys a version 9 database holds in an onboard_proposals row move to this
// site's table when the store reaches version 10.
func TestVersion10MovesHeldKeysToTheLocalTable(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	p := approvedProposal(t, a, "legacy-keys")
	if err := a.SetProposalResult(ctx, p.ID, ProposalOnboarded, "SETUP-1", "HANDSET-1", "", "", "", false); err != nil {
		t.Fatal(err)
	}
	// Put the database back to version 9 as it stood: the keys in the row.
	db := a.DB()
	for _, q := range []string{
		`UPDATE onboard_proposals p SET setup_key = k.setup_key, handset_key = k.handset_key
		   FROM onboard_proposal_keys k WHERE k.proposal_id = p.id`,
		`DROP TABLE onboard_proposal_keys CASCADE`,
		`DELETE FROM schema_migrations WHERE version = 10`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if setup, handset := rawProposalKeys(t, a, p.ID); setup != "SETUP-1" || handset != "HANDSET-1" {
		t.Fatal("setup: the version 9 row holds no keys")
	}
	_ = a.Close()

	again := openAt(t, dsn, siteHub)
	wantRowWithoutKeys(t, again, p.ID, "at version 10")
	got, err := again.GetProposal(ctx, p.ID)
	if err != nil || got.SetupKey != "SETUP-1" || got.HandsetKey != "HANDSET-1" {
		t.Fatalf("GetProposal after version 10 = %+v, %v; want both keys", got, err)
	}
}
