package onboardstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The tests below cover the revocation ledger, goat_revocations (design
// island-mode-multi-writer.md §3.1, class 3): a store opened with a site
// records each invite and operator-key revocation as a ledger row, and reads
// the revocation from the ledger, whatever the row's status column says.

func ledgerRows(t *testing.T, s *Store, kind, subject string) int {
	t.Helper()
	var n int
	if err := s.DB().GetContext(context.Background(), &n,
		`SELECT count(*) FROM goat_revocations WHERE kind = $1 AND subject_id = $2`, kind, subject); err != nil {
		t.Fatalf("count ledger rows: %v", err)
	}
	return n
}

func setColumn(t *testing.T, s *Store, table, column, value, id string) {
	t.Helper()
	if _, err := s.DB().ExecContext(context.Background(),
		`UPDATE `+table+` SET `+column+` = $1 WHERE id = $2`, value, id); err != nil {
		t.Fatalf("set %s.%s: %v", table, column, err)
	}
}

func mintOpenInvite(t *testing.T, s *Store) (id, token string) {
	t.Helper()
	inv := &Invite{Sponsor: "jane-admin", Env: "zagros", ExpiresAt: time.Now().Add(time.Hour).Unix()}
	tok, err := s.MintInvite(context.Background(), inv)
	if err != nil {
		t.Fatal(err)
	}
	return inv.ID, tok
}

func submitInvite(s *Store, token string) error {
	_, err := s.ConsumeInvite(context.Background(), token, func(_ *Invite, _ string) (*Proposal, error) {
		return &Proposal{Handle: "pat", Email: "pat@example.test", ManifestJSON: "{}"}, nil
	})
	return err
}

func TestRevokeInviteWritesOneLedgerRow(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	id, _ := mintOpenInvite(t, s)
	if err := s.RevokeInvite(ctx, id); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	if n := ledgerRows(t, s, "console.invite", id); n != 1 {
		t.Fatalf("ledger rows after a revoke = %d, want 1", n)
	}
	if err := s.RevokeInvite(ctx, id); !errors.Is(err, ErrInviteConsumed) {
		t.Fatalf("second revoke = %v, want ErrInviteConsumed", err)
	}
	if n := ledgerRows(t, s, "console.invite", id); n != 1 {
		t.Fatalf("ledger rows after a second revoke = %d, want 1", n)
	}
}

// Another site's later write to the invite row (a consume, or the row put
// back) does not bring a revoked invite back: its token stays refused.
func TestARevokedInviteStaysRevokedWhateverItsRowSays(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	id, tok := mintOpenInvite(t, s)
	if err := s.RevokeInvite(ctx, id); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	for _, status := range []string{InviteSubmitted, InviteInvited} {
		setColumn(t, s, "onboard_invites", "status", status, id)
		inv, err := s.GetInvite(ctx, id)
		if err != nil {
			t.Fatal(err)
		}
		if inv.Status != InviteRevoked {
			t.Errorf("row status %s: invite reads %s, want revoked", status, inv.Status)
		}
		byTok, err := s.GetInviteByToken(ctx, tok)
		if err != nil {
			t.Fatal(err)
		}
		if byTok.Status != InviteRevoked {
			t.Errorf("row status %s: invite by token reads %s, want revoked", status, byTok.Status)
		}
		listed, err := s.ListInvites(ctx, InviteRevoked)
		if err != nil {
			t.Fatal(err)
		}
		if len(listed) != 1 || listed[0].ID != id {
			t.Errorf("row status %s: revoked invites listed = %v, want the one", status, listed)
		}
		if err := submitInvite(s, tok); !errors.Is(err, ErrInviteConsumed) {
			t.Errorf("row status %s: submit = %v, want ErrInviteConsumed", status, err)
		}
	}
	ps, err := s.ListProposals(ctx, "")
	if err != nil {
		t.Fatal(err)
	}
	if len(ps) != 0 {
		t.Fatalf("%d proposals from a revoked invite, want 0", len(ps))
	}
}

// A ledger row is never changed or removed.
func TestTheLedgerIsInsertOnly(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	id, _ := mintOpenInvite(t, s)
	if err := s.RevokeInvite(ctx, id); err != nil {
		t.Fatal(err)
	}
	for _, q := range []string{
		`UPDATE goat_revocations SET subject_id = 'other' WHERE subject_id = $1`,
		`UPDATE goat_revocations SET actor = 'someone' WHERE subject_id = $1`,
		`DELETE FROM goat_revocations WHERE subject_id = $1`,
	} {
		if _, err := s.DB().ExecContext(ctx, q, id); err == nil {
			t.Errorf("%s: accepted, want refused", q)
		}
	}
	if n := ledgerRows(t, s, "console.invite", id); n != 1 {
		t.Fatalf("ledger rows = %d, want 1", n)
	}
}

func approvedOperatorKey(t *testing.T, s *Store, handle string) *OperatorKey {
	t.Helper()
	ctx := context.Background()
	row, err := s.RequestOperatorKey(ctx, &OperatorKey{Handle: handle, Env: "zagros"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.ApproveOperatorKey(ctx, row.ID, "admin", nil); err != nil {
		t.Fatal(err)
	}
	return row
}

func TestRevokeOperatorKeyWritesOneLedgerRow(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	row := approvedOperatorKey(t, s, "ada")
	for i := 0; i < 2; i++ {
		if _, err := s.RevokeOperatorKey(ctx, row.ID, "admin", ""); err != nil {
			t.Fatalf("revoke %d: %v", i+1, err)
		}
		if n := ledgerRows(t, s, "console.operator_key", row.ID); n != 1 {
			t.Fatalf("ledger rows after revoke %d = %d, want 1", i+1, n)
		}
	}
}

// A key with a ledger row is revoked wherever it is read, even when another
// site's later write left its row active.
func TestARevokedOperatorKeyIsNotActiveWhateverItsRowSays(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	row := approvedOperatorKey(t, s, "ada")
	if _, err := s.RevokeOperatorKey(ctx, row.ID, "admin", ""); err != nil {
		t.Fatal(err)
	}
	setColumn(t, s, "operator_keys", "status", OperatorKeyActive, row.ID)
	setColumn(t, s, "operator_keys", "secret", "still-here", row.ID)

	k, err := s.OperatorKey(ctx, row.ID)
	if err != nil {
		t.Fatal(err)
	}
	if k.Status != OperatorKeyRevoked || k.Secret != "" {
		t.Errorf("key reads status %q secret %q, want revoked and no secret", k.Status, k.Secret)
	}
	if hs, err := s.ActiveHandles(ctx, "zagros"); err != nil || len(hs) != 0 {
		t.Errorf("active handles = %v (%v), want none", hs, err)
	}
	if ks, err := s.ActiveOperatorKeys(ctx, ""); err != nil || len(ks) != 0 {
		t.Errorf("active keys = %d (%v), want none", len(ks), err)
	}
	if ks, err := s.ListOperatorKeys(ctx, OperatorKeyActive); err != nil || len(ks) != 0 {
		t.Errorf("keys listed active = %d (%v), want none", len(ks), err)
	}
	if hs, err := s.RevokedHandles(ctx, "zagros"); err != nil || len(hs) != 1 || hs[0] != "ada" {
		t.Errorf("revoked handles = %v (%v), want [ada]", hs, err)
	}
	if ks, err := s.UncollectedOperatorKeys(ctx, time.Now().Add(time.Hour).Unix()); err != nil || len(ks) != 0 {
		t.Errorf("uncollected keys = %d (%v), want none", len(ks), err)
	}
	if live, err := s.LiveOperatorKeyFor(ctx, "ada", "zagros"); err != nil || live != nil {
		t.Errorf("live key for ada = %v (%v), want none", live, err)
	}
	if _, err := s.CollectOperatorKey(ctx, row.ID, "ada"); err == nil {
		t.Error("a revoked key was collected")
	}
	// A request row put back as requested cannot be approved into a key.
	setColumn(t, s, "operator_keys", "status", OperatorKeyRequested, row.ID)
	if _, err := s.ApproveOperatorKey(ctx, row.ID, "admin2", nil); !errors.Is(err, ErrOperatorKeyWrongState) {
		t.Errorf("approve of a revoked key = %v, want ErrOperatorKeyWrongState", err)
	}
}

// A single-site store has no ledger and revokes as before.
func TestASingleSiteStoreRevokesWithoutALedger(t *testing.T) {
	ctx := context.Background()
	s := opStore(t)
	id, tok := mintOpenInvite(t, s)
	if err := s.RevokeInvite(ctx, id); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	if err := submitInvite(s, tok); !errors.Is(err, ErrInviteConsumed) {
		t.Fatalf("submit of a revoked invite = %v, want ErrInviteConsumed", err)
	}
	var reg *string
	if err := s.DB().GetContext(ctx, &reg, `SELECT to_regclass('goat_revocations')::text`); err != nil {
		t.Fatal(err)
	}
	if reg != nil {
		t.Fatalf("a single-site store has goat_revocations")
	}
}

// Two sites that revoke one key while cut off write one ledger row (its id is
// derived from the kind and the key); Spock's apply of the other site's copy
// is an UPDATE in replica mode that changes no field of the event, which the
// ledger takes. In replica mode too, a change to the event is refused.
func TestTheLedgerTakesReplicationsCopyOfTheSameRevocation(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	row := approvedOperatorKey(t, s, "ada")
	if _, err := s.RevokeOperatorKey(ctx, row.ID, "admin", ""); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		set  string
		want bool
	}{
		{`actor = 'admin-at-b', site = 'site_b', at = clock_timestamp()`, true},
		{`subject_id = 'other'`, false},
		{`action = 'reinstate', cancels = '{}'`, false},
	} {
		tx, err := s.DB().BeginTxx(ctx, nil)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
			t.Fatal(err)
		}
		_, err = tx.ExecContext(ctx, `UPDATE goat_revocations SET `+c.set+` WHERE subject_id = $1`, row.ID)
		_ = tx.Rollback()
		if (err == nil) != c.want {
			t.Errorf("replica UPDATE SET %s: err %v, want accepted=%v", c.set, err, c.want)
		}
	}
}

// A database that holds the ledger is read through it by every console that
// opens it, with a site or without one: a goatnet back to one site keeps
// what the ledger revoked, even where a later write left the row live.
func TestALedgerRevocationHoldsForAConsoleWithNoSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	key := approvedOperatorKey(t, a, "ada")
	if _, err := a.RevokeOperatorKey(ctx, key.ID, "admin", ""); err != nil {
		t.Fatal(err)
	}
	invID, tok := mintOpenInvite(t, a)
	if err := a.RevokeInvite(ctx, invID); err != nil {
		t.Fatal(err)
	}
	// The rows as another site's later write leaves them: live again, and
	// only the ledger records the revocations.
	setColumn(t, a, "operator_keys", "status", OperatorKeyActive, key.ID)
	setColumn(t, a, "operator_keys", "secret", "still-here", key.ID)
	setColumn(t, a, "onboard_invites", "status", InviteInvited, invID)

	s, err := Open(dsn)
	if err != nil {
		t.Fatalf("open with no site: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })

	k, err := s.OperatorKey(ctx, key.ID)
	if err != nil {
		t.Fatal(err)
	}
	if k.Status != OperatorKeyRevoked || k.Secret != "" {
		t.Errorf("key reads status %q secret %q, want revoked and no secret", k.Status, k.Secret)
	}
	if hs, err := s.ActiveHandles(ctx, "zagros"); err != nil || len(hs) != 0 {
		t.Errorf("active handles = %v (%v), want none", hs, err)
	}
	if ks, err := s.ListOperatorKeys(ctx, OperatorKeyActive); err != nil || len(ks) != 0 {
		t.Errorf("keys listed active = %d (%v), want none", len(ks), err)
	}
	if hs, err := s.RevokedHandles(ctx, "zagros"); err != nil || len(hs) != 1 {
		t.Errorf("revoked handles = %v (%v), want [ada]", hs, err)
	}
	if _, err := s.CollectOperatorKey(ctx, key.ID, "ada"); err == nil {
		t.Error("a revoked key was collected")
	}
	inv, err := s.GetInviteByToken(ctx, tok)
	if err != nil {
		t.Fatal(err)
	}
	if inv.Status != InviteRevoked {
		t.Errorf("invite reads %s, want revoked", inv.Status)
	}
	if err := submitInvite(s, tok); !errors.Is(err, ErrInviteConsumed) {
		t.Errorf("submit = %v, want ErrInviteConsumed", err)
	}
	// A revoke made with no site is a ledger row too.
	key2 := approvedOperatorKey(t, s, "bea")
	if _, err := s.RevokeOperatorKey(ctx, key2.ID, "admin", ""); err != nil {
		t.Fatal(err)
	}
	if n := ledgerRows(t, s, LedgerOperatorKey, key2.ID); n != 1 {
		t.Errorf("ledger rows for a key revoked with no site = %d, want 1", n)
	}
}

// No reinstatement exists for the console's kinds, so the ledger takes none:
// a reinstate row, which would cancel a revoke before or after it is made,
// is refused.
func TestTheLedgerRefusesAReinstateForTheConsolesKinds(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	for _, kind := range []string{LedgerInvite, LedgerOperatorKey} {
		_, err := s.DB().ExecContext(ctx, `
			INSERT INTO goat_revocations (kind, subject_id, action, cancels)
			VALUES ($1, 'x', 'reinstate', ARRAY[md5($1 || ':x:revoke')::uuid])`, kind)
		if err == nil {
			t.Errorf("%s: a reinstate row was accepted", kind)
		}
	}
}

// The ledger's schema applies again over itself, and each Open gives the two
// views every column their tables have, a column added later included.
func TestTheLedgerSchemaReappliesAndItsViewsFollowTheirTables(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	if _, err := a.DB().ExecContext(ctx, revocationLedgerSQL); err != nil {
		t.Fatalf("ledger schema applied a second time: %v", err)
	}
	for _, tbl := range []string{"onboard_invites", "operator_keys"} {
		if _, err := a.DB().ExecContext(ctx, `ALTER TABLE `+tbl+` ADD COLUMN later_col TEXT NOT NULL DEFAULT ''`); err != nil {
			t.Fatal(err)
		}
	}
	b := openAt(t, dsn, siteHub)
	for _, tbl := range []string{"onboard_invites", "operator_keys"} {
		var missing []string
		if err := b.DB().SelectContext(ctx, &missing, `
			SELECT t.attname::text FROM pg_attribute t
			 WHERE t.attrelid = $1::regclass AND t.attnum > 0 AND NOT t.attisdropped
			   AND NOT EXISTS (SELECT 1 FROM pg_attribute v
			                    WHERE v.attrelid = ($1 || '_effective')::regclass AND v.attname = t.attname)
			 ORDER BY t.attnum`, tbl); err != nil {
			t.Fatal(err)
		}
		if len(missing) != 0 {
			t.Errorf("%s_effective lacks %v", tbl, missing)
		}
	}
}
