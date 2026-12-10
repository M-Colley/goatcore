package onboardstore

import (
	"context"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// Every mint is a row that stays: it reads back per subject, oldest first,
// and neither an UPDATE nor a DELETE of it is accepted.
func TestRecoveryMintIsRecordedAndKept(t *testing.T) {
	ctx := context.Background()
	s, err := Open(pgtest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	for i, reason := range []string{"first", "second"} {
		if _, err := s.RecordRecoveryMint(ctx, RecoveryMint{Subject: "id-1", Minter: "sponsor@example.org",
			MintedAt: int64(100 + i), ExpiresAt: int64(200 + i), Reason: reason}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.RecordRecoveryMint(ctx, RecoveryMint{Subject: "id-2", Minter: "m", MintedAt: 1, ExpiresAt: 2, Reason: "r"}); err != nil {
		t.Fatal(err)
	}
	got, err := s.RecoveryMintsFor(ctx, "id-1")
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 2 || got[0].Reason != "first" || got[1].Reason != "second" || got[0].Minter != "sponsor@example.org" || got[1].ExpiresAt != 201 {
		t.Fatalf("mints for id-1: %+v", got)
	}
	for _, q := range []string{`UPDATE recovery_code_mints SET reason = 'x'`, `DELETE FROM recovery_code_mints`} {
		_, err := s.db.ExecContext(ctx, q)
		if err == nil || !strings.Contains(err.Error(), "insert-only") {
			t.Fatalf("%s: want the insert-only refusal, got %v", q, err)
		}
	}
}

// A mint with no subject, minter or reason is refused before it is written.
func TestRecoveryMintNeedsSubjectMinterAndReason(t *testing.T) {
	s, err := Open(pgtest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	for _, m := range []RecoveryMint{{Minter: "m", Reason: "r"}, {Subject: "s", Reason: "r"}, {Subject: "s", Minter: "m"}} {
		if _, err := s.RecordRecoveryMint(context.Background(), m); err == nil {
			t.Fatalf("recorded %+v", m)
		}
	}
}
