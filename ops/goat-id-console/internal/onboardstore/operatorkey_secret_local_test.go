package onboardstore

import (
	"context"
	"errors"
	"slices"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// rawOperatorKeySecret reads the secret column of the replicated row itself.
func rawOperatorKeySecret(t *testing.T, s *Store, id string) string {
	t.Helper()
	var secret string
	if err := s.DB().GetContext(context.Background(), &secret, `SELECT secret FROM operator_keys WHERE id = $1`, id); err != nil {
		t.Fatalf("read operator_keys row %s: %v", id, err)
	}
	return secret
}

// localOperatorKeySecrets counts this site's held secrets for a key.
func localOperatorKeySecrets(t *testing.T, s *Store, id string) int {
	t.Helper()
	var n int
	if err := s.DB().GetContext(context.Background(), &n, `SELECT count(*) FROM operator_key_secrets WHERE key_id = $1`, id); err != nil {
		t.Fatalf("count operator_key_secrets for %s: %v", id, err)
	}
	return n
}

// With a site, an operator key's secret waits in operator_key_secrets at the
// approving site and is never written to the replicated operator_keys row
// (design island-mode-multi-writer.md §3.2, inventory C27). The key reads as
// deliverable there, its one collection returns the secret and removes it,
// and a second collection is refused.
func TestOperatorKeySecretStaysAtTheApprovingSite(t *testing.T) {
	ctx := context.Background()
	if !slices.Contains(LocalTables, "operator_key_secrets") {
		t.Fatalf("LocalTables = %v, want operator_key_secrets", LocalTables)
	}
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := requestedOperatorKey(t, a)
	approved, err := a.ApproveOperatorKey(ctx, k.ID, "admin", nil)
	if err != nil {
		t.Fatalf("approve: %v", err)
	}
	if raw := rawOperatorKeySecret(t, a, k.ID); raw != "" {
		t.Fatal("the replicated operator_keys row holds the secret after approval")
	}
	if n := localOperatorKeySecrets(t, a, k.ID); n != 1 {
		t.Fatalf("operator_key_secrets rows for the key = %d, want 1", n)
	}
	if !approved.Deliverable() || approved.Secret == "" || OperatorKeyFingerprint(approved.Secret) != approved.Fingerprint {
		t.Fatalf("approved key: deliverable=%v, secret set=%v; want deliverable with the fingerprinted secret",
			approved.Deliverable(), approved.Secret != "")
	}
	if waiting, err := a.UncollectedOperatorKeys(ctx, approved.DecidedAt+1); err != nil ||
		!slices.ContainsFunc(waiting, func(x *OperatorKey) bool { return x.ID == k.ID }) {
		t.Fatalf("uncollected keys = %v, %v; want the approved key", waiting, err)
	}

	got, err := a.CollectOperatorKey(ctx, k.ID, k.Handle)
	if err != nil || got != approved.Secret {
		t.Fatalf("collect: secret matches=%v, err=%v; want the approved secret", got == approved.Secret, err)
	}
	if n := localOperatorKeySecrets(t, a, k.ID); n != 0 {
		t.Fatalf("operator_key_secrets rows after collection = %d, want 0", n)
	}
	if raw := rawOperatorKeySecret(t, a, k.ID); raw != "" {
		t.Fatal("the replicated operator_keys row holds the secret after collection")
	}
	if _, err := a.CollectOperatorKey(ctx, k.ID, k.Handle); !errors.Is(err, ErrOperatorKeyAlreadyDelivered) {
		t.Fatalf("second collect: err = %v, want ErrOperatorKeyAlreadyDelivered", err)
	}
}

// A revoke of an approved, uncollected key removes the secret this site holds
// for it, as it cleared the column before.
func TestOperatorKeyRevokeRemovesTheLocalSecret(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := requestedOperatorKey(t, a)
	if _, err := a.ApproveOperatorKey(ctx, k.ID, "admin", nil); err != nil {
		t.Fatal(err)
	}
	if _, err := a.RevokeOperatorKey(ctx, k.ID, "admin", "left"); err != nil {
		t.Fatal(err)
	}
	if n := localOperatorKeySecrets(t, a, k.ID); n != 0 {
		t.Fatalf("operator_key_secrets rows after revoke = %d, want 0", n)
	}
	if row, err := a.OperatorKey(ctx, k.ID); err != nil || row.Secret != "" || row.Deliverable() {
		t.Fatalf("revoked key = %+v, %v; want no secret and not deliverable", row, err)
	}
}

// A secret a version 8 database holds in an operator_keys row moves to this
// site's table when the store reaches version 9, and stays collectable.
func TestVersion9MovesAHeldSecretToTheLocalTable(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	k := requestedOperatorKey(t, a)
	if _, err := a.ApproveOperatorKey(ctx, k.ID, "admin", nil); err != nil {
		t.Fatal(err)
	}
	// Put the database back to version 8 as it stood: the secret in the row.
	db := a.DB()
	for _, q := range []string{
		`UPDATE operator_keys SET secret = (SELECT secret FROM operator_key_secrets WHERE key_id = operator_keys.id)
		  WHERE id IN (SELECT key_id FROM operator_key_secrets)`,
		`DROP TABLE operator_key_secrets CASCADE`,
		`DELETE FROM schema_migrations WHERE version = 9`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	held := rawOperatorKeySecret(t, a, k.ID)
	if held == "" {
		t.Fatal("setup: the version 8 row holds no secret")
	}
	_ = a.Close()

	again := openAt(t, dsn, siteHub)
	if raw := rawOperatorKeySecret(t, again, k.ID); raw != "" {
		t.Fatal("the operator_keys row still holds the secret at version 9")
	}
	if got, err := again.CollectOperatorKey(ctx, k.ID, k.Handle); err != nil || got != held {
		t.Fatalf("collect after version 9: secret matches=%v, err=%v", got == held, err)
	}
}
