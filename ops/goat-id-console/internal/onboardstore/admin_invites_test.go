package onboardstore

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/store"
)

// The tests below cover the console's admin invites, POST /invites
// (inventory C38, class 1): they are rows of admin_invites in the onboarding
// store, so an invite outlives a restart and replicates to every site. A
// revoke (C40, class 3) is a goat_revocations row of kind console.invite where
// the database holds the ledger.

var _ store.InviteStore = (*AdminInvites)(nil)

func TestAdminInviteOutlivesAReopen(t *testing.T) {
	dsn := pgtest.DSN(t)
	for _, site := range []siteid.Identity{{}, siteHub} {
		s := openAt(t, dsn, site)
		inv, err := s.AdminInvites().Create("tenant", "admin@example.org", "pat@example.org", []string{"OBSERVERS"}, time.Hour)
		if err != nil {
			t.Fatalf("create at %+v: %v", site, err)
		}
		if !strings.HasPrefix(inv.ID, "ainv-") || inv.Token == "" {
			t.Fatalf("minted invite id %q token %q", inv.ID, inv.Token)
		}
		_ = s.Close()

		again := openAt(t, dsn, site)
		got, err := again.AdminInvites().GetForAccept(inv.Token)
		if err != nil {
			t.Fatalf("after reopen at %+v: %v", site, err)
		}
		if got.ID != inv.ID || got.Email != "pat@example.org" || got.IdPKey != "tenant" ||
			len(got.PresetGroups) != 1 || got.PresetGroups[0] != "OBSERVERS" || got.CreatedBy != "admin@example.org" {
			t.Fatalf("after reopen at %+v: %+v, want the minted invite %+v", site, got, inv)
		}
	}
}

func TestAdminInviteStoresOnlyTheTokensHash(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteHub)
	inv, err := s.AdminInvites().Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	var n int
	if err := s.DB().GetContext(context.Background(), &n,
		`SELECT count(*) FROM admin_invites WHERE strpos(admin_invites::text, $1) > 0`, inv.Token); err != nil {
		t.Fatal(err)
	}
	if n != 0 {
		t.Fatalf("the plaintext token is in admin_invites")
	}
	all, err := s.AdminInvites().List()
	if err != nil || len(all) != 1 || all[0].ID != inv.ID || all[0].Token != "" {
		t.Fatalf("list = %+v, %v; want the one invite, with no token", all, err)
	}
}

func TestAdminInviteAcceptsOnce(t *testing.T) {
	ai := openAt(t, pgtest.DSN(t), siteHub).AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	taken, err := ai.MarkUsed(inv.Token, "pat@example.org")
	if err != nil {
		t.Fatalf("first accept: %v", err)
	}
	if taken.ID != inv.ID || taken.IdPKey != "tenant" || len(taken.PresetGroups) != 1 || taken.UsedAt == nil {
		t.Fatalf("first accept returned %+v, want the invite as taken", taken)
	}
	if _, err := ai.MarkUsed(inv.Token, "sam@example.org"); !errors.Is(err, store.ErrInviteUsed) {
		t.Fatalf("second accept = %v, want ErrInviteUsed", err)
	}
	if _, err := ai.GetForAccept(inv.Token); !errors.Is(err, store.ErrInviteUsed) {
		t.Fatalf("read after accept = %v, want ErrInviteUsed", err)
	}
	got, _ := ai.Get(inv.Token)
	if got == nil || got.UsedByEmail != "pat@example.org" || got.Status() != "used" {
		t.Fatalf("after accept: %+v", got)
	}
	if err := ai.Revoke(inv.ID, "admin@example.org"); !errors.Is(err, store.ErrInviteUsed) {
		t.Fatalf("revoke of a used invite = %v, want ErrInviteUsed", err)
	}
}

func TestAdminInviteRefusesAnExpiredOrUnknownToken(t *testing.T) {
	ai := openAt(t, pgtest.DSN(t), siteHub).AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, -time.Minute)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); !errors.Is(err, store.ErrInviteExpired) {
		t.Fatalf("accept of an expired invite = %v, want ErrInviteExpired", err)
	}
	if _, err := ai.GetForAccept("no-such-token"); !errors.Is(err, store.ErrInviteNotFound) {
		t.Fatalf("unknown token = %v, want ErrInviteNotFound", err)
	}
	if err := ai.Revoke("ainv-0000", "admin@example.org"); !errors.Is(err, store.ErrInviteNotFound) {
		t.Fatalf("revoke of an unknown id = %v, want ErrInviteNotFound", err)
	}
}

func TestAdminInviteRevokeWritesOneLedgerRow(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteHub)
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := ai.Revoke(inv.ID, "admin@example.org"); err != nil {
			t.Fatalf("revoke %d: %v", i+1, err)
		}
	}
	if n := ledgerRows(t, s, LedgerInvite, inv.ID); n != 1 {
		t.Fatalf("ledger rows after two revokes = %d, want 1", n)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); !errors.Is(err, store.ErrInviteRevoked) {
		t.Fatalf("accept of a revoked invite = %v, want ErrInviteRevoked", err)
	}
}

// A revoke made at another site arrives as its ledger row; a write to the
// invite's row that arrives after it (the row's revoked_at cleared, as a
// conflicting update from a site that had not seen the revoke would) does not
// reopen the token.
func TestAdminInviteRevokedInTheLedgerStaysRevoked(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteHub)
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	if err := ai.Revoke(inv.ID, "admin@example.org"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.DB().ExecContext(context.Background(),
		`UPDATE admin_invites SET revoked_at = NULL WHERE id = $1`, inv.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := ai.GetForAccept(inv.Token); !errors.Is(err, store.ErrInviteRevoked) {
		t.Fatalf("read = %v, want ErrInviteRevoked from the ledger", err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); !errors.Is(err, store.ErrInviteRevoked) {
		t.Fatalf("accept = %v, want ErrInviteRevoked from the ledger", err)
	}
	all, _ := ai.List()
	if len(all) != 1 || all[0].Status() != "revoked" {
		t.Fatalf("list = %+v, want the invite revoked", all)
	}
}

// A single-site console's database has no ledger: the row's revoked_at is the
// revocation.
func TestAdminInviteRevokeWithoutALedger(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteid.Identity{})
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	if err := ai.Revoke(inv.ID, "admin@example.org"); err != nil {
		t.Fatal(err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); !errors.Is(err, store.ErrInviteRevoked) {
		t.Fatalf("accept = %v, want ErrInviteRevoked", err)
	}
}

// C39 (class 4): two sites that each accepted one admin invite while cut off
// each created an identity. Each accept writes an admin_invite_uses row for
// its site, in MarkUsed's transaction; the rows replicate, so after heal
// every site holds both, and the invite is one queue entry under its id at
// whichever site reads it (design island-mode-multi-writer.md §3.1, class 4).
func TestAdminInviteAcceptedAtBothSitesIsAQueueEntry(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteHub)
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); err != nil {
		t.Fatal(err)
	}
	var uses []string
	if err := s.DB().SelectContext(context.Background(), &uses,
		`SELECT site || ' ' || used_by_email FROM admin_invite_uses WHERE invite_id = $1`, inv.ID); err != nil {
		t.Fatal(err)
	}
	if len(uses) != 1 || uses[0] != siteHub.Site+" pat@example.org" {
		t.Fatalf("uses after one accept = %v, want this site's one", uses)
	}
	if got := collisionsFor(t, s, "admin_invites", inv.ID); len(got) != 0 {
		t.Fatalf("one accept: queue = %v, want no entry", got)
	}
	// The other site's use, as replication brings it after heal.
	if _, err := s.DB().ExecContext(context.Background(),
		`INSERT INTO admin_invite_uses (invite_id, site, used_at, used_by_email) VALUES ($1, $2, 1700000001, 'sam@example.org')`,
		inv.ID, siteOther.Site); err != nil {
		t.Fatal(err)
	}
	if got := collisionsFor(t, s, "admin_invites", inv.ID); len(got) != 1 || got[0] != "collision accepted at two sites" {
		t.Fatalf("accepted at both sites: queue = %v, want one collision entry", got)
	}
}

// An accept at one site while another site revoked the invite, cut off from
// it (inventory C40): the ledger makes the invite revoked at both, and the
// identity the accept created is a queue entry at both, for an admin to
// review (keep and queue). The entry names the site and the address of the
// accept, so the reviewer finds the identity.
func TestAdminInviteAcceptedAndRevokedIsAQueueEntry(t *testing.T) {
	ctx := context.Background()
	s := openAt(t, pgtest.DSN(t), siteHub)
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); err != nil {
		t.Fatal(err)
	}
	if got := collisionsFor(t, s, "admin_invites", inv.ID); len(got) != 0 {
		t.Fatalf("accepted, not revoked: queue = %v, want no entry", got)
	}
	// The other site's revoke, as replication brings its ledger row after heal.
	tx, err := s.DB().BeginTxx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := s.writeRevocation(ctx, tx, LedgerInvite, inv.ID, "admin@example.org"); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	want := "collision accepted at " + siteHub.Site + " by pat@example.org; the invite is revoked"
	if got := collisionsFor(t, s, "admin_invites", inv.ID); len(got) != 1 || got[0] != want {
		t.Fatalf("accepted and revoked: queue = %v, want [%s]", got, want)
	}
}

// A use is insert-only: it is the record that an identity was created, so a
// later write cannot erase it, also when replication applies it.
func TestAdminInviteUseIsInsertOnly(t *testing.T) {
	s := openAt(t, pgtest.DSN(t), siteHub)
	ai := s.AdminInvites()
	inv, err := ai.Create("tenant", "admin@example.org", "", []string{"OBSERVERS"}, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ai.MarkUsed(inv.Token, "pat@example.org"); err != nil {
		t.Fatal(err)
	}
	for _, q := range []string{
		`UPDATE admin_invite_uses SET used_by_email = 'x@example.org' WHERE invite_id = $1`,
		`DELETE FROM admin_invite_uses WHERE invite_id = $1`,
	} {
		if _, err := s.DB().ExecContext(context.Background(), q, inv.ID); err == nil {
			t.Fatalf("%s: accepted, want refused", q)
		}
	}
}
