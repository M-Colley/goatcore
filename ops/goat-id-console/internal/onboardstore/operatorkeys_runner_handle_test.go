package onboardstore

import (
	"context"
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The console treats a key under onboard-runner, onboard-runner-<anything>
// or a configured service handle as a service key: no live owner check, no
// per-person tier ceiling. No person's key is filed under that shape.
func TestIsReservedOperatorKeyHandle(t *testing.T) {
	configured := []string{"e2e-operator", "  "}
	for _, tc := range []struct {
		h    string
		want bool
	}{
		{"", false}, {"  ", false},
		{"operator", true}, {"ID-Console", true}, {"onboard-api", true},
		{"onboard-runner", true}, {"Onboard-Runner", true},
		{"onboard-runner-zagros", true}, {" onboard-runner-person ", true}, {"ONBOARD-RUNNER-x", true},
		{"onboard-runner-", true},
		{"e2e-operator", true}, {"E2E-Operator", true},
		{"onboard-runnerx", false}, {"onboard-run", false}, {"my-onboard-runner-x", false},
		{"jane-operator", false}, {"e2e-operator-2", false},
	} {
		if got := IsReservedOperatorKeyHandle(tc.h, configured...); got != tc.want {
			t.Errorf("IsReservedOperatorKeyHandle(%q) = %v, want %v", tc.h, got, tc.want)
		}
	}
	if IsReservedOperatorKeyHandle("e2e-operator") {
		t.Error("a handle that is only configured is reserved with no configured list")
	}
}

func TestRequestOperatorKey_refusesRunnerAndConfiguredServiceHandles(t *testing.T) {
	ctx := context.Background()
	s, err := Open(pgtest.DSN(t), WithServiceOperatorHandles([]string{"e2e-operator"}))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })
	for _, h := range []string{"onboard-runner", "onboard-runner-person", "Onboard-Runner-Person", "e2e-operator", "E2E-Operator"} {
		if row, err := s.RequestOperatorKey(ctx, &OperatorKey{Handle: h, Env: "zagros"}); !errors.Is(err, ErrOperatorKeyReservedHandle) {
			t.Errorf("request for %q: row=%v err=%v, want ErrOperatorKeyReservedHandle", h, row, err)
		}
	}
	if rows, err := s.ListOperatorKeys(ctx, ""); err != nil || len(rows) != 0 {
		t.Fatalf("refused requests left %d rows (%v)", len(rows), err)
	}
	if _, err := s.RequestOperatorKey(ctx, &OperatorKey{Handle: "onboard-runnerx", Env: "zagros"}); err != nil {
		t.Errorf("request for a person's handle: %v", err)
	}
}

// Rows filed before the refusal covered the runner shape: a request is not
// approvable, and both it and an issued key are listed for an admin.
func TestServiceShapedOperatorKeys_legacyRows(t *testing.T) {
	ctx := context.Background()
	s := opStore(t)
	seed := func(id, handle, status string) {
		t.Helper()
		if _, err := s.db.ExecContext(ctx, `
			INSERT INTO operator_keys (id, created_at, handle, email, env, reason, status)
			VALUES ($1, $2, $3, $4, $5, $6, $7)`,
			id, int64(1), handle, "pat@example.org", "zagros", "", status); err != nil {
			t.Fatalf("seed %s: %v", id, err)
		}
	}
	seed("legacy-req", "onboard-runner-person", OperatorKeyRequested)
	seed("legacy-active", "onboard-runner-other", OperatorKeyActive)
	seed("legacy-revoked", "onboard-runner-gone", OperatorKeyRevoked)
	seed("person", "jane-operator", OperatorKeyActive)

	if _, err := s.ApproveOperatorKey(ctx, "legacy-req", "bob@example.org", nil); !errors.Is(err, ErrOperatorKeyReservedHandle) {
		t.Fatalf("approve legacy runner-shaped row: err=%v, want ErrOperatorKeyReservedHandle", err)
	}
	if row, err := s.OperatorKey(ctx, "legacy-req"); err != nil || row.Status != OperatorKeyRequested || row.Fingerprint != "" {
		t.Fatalf("legacy row after refused approve: %+v %v, want requested and no key", row, err)
	}
	rows, err := s.ServiceShapedOperatorKeys(ctx)
	if err != nil || len(rows) != 2 {
		t.Fatalf("ServiceShapedOperatorKeys = %d rows (%v), want the requested and the active one", len(rows), err)
	}
	for _, tc := range []struct {
		h    string
		want bool
	}{
		{"onboard-runner-other", true},
		{"onboard-runner-person", false}, // requested: no key was issued
		{"onboard-runner-gone", false},
		{"onboard-runner-zagros", false},
		{"jane-operator", true},
	} {
		if got, err := s.ActivePersonOperatorKeyUnder(ctx, tc.h); err != nil || got != tc.want {
			t.Errorf("ActivePersonOperatorKeyUnder(%q) = %v %v, want %v", tc.h, got, err, tc.want)
		}
	}
}
