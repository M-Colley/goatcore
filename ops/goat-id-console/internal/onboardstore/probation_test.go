package onboardstore

import (
	"context"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

func TestHasOpenReactivationRequest(t *testing.T) {
	s := openTest(t)
	ctx := context.Background()
	enteredAt := time.Date(2026, time.October, 10, 12, 0, 0, 0, time.UTC)

	if got, err := s.HasOpenReactivationRequest(ctx, "peer-1", enteredAt); err != nil || got {
		t.Fatalf("before request: got=%v err=%v, want false", got, err)
	}
	if _, _, err := s.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt); err != nil {
		t.Fatalf("request reactivation: %v", err)
	}
	if got, err := s.HasOpenReactivationRequest(ctx, "peer-1", enteredAt); err != nil || !got {
		t.Fatalf("open request: got=%v err=%v, want true", got, err)
	}
	if got, err := s.HasOpenReactivationRequest(ctx, "peer-1", enteredAt.Add(time.Second)); err != nil || got {
		t.Fatalf("different hold: got=%v err=%v, want false", got, err)
	}
	if _, err := s.db.ExecContext(ctx, `UPDATE probation_reactivation_requests SET status = 'closed'`); err != nil {
		t.Fatalf("close request: %v", err)
	}
	if got, err := s.HasOpenReactivationRequest(ctx, "peer-1", enteredAt); err != nil || got {
		t.Fatalf("closed request: got=%v err=%v, want false", got, err)
	}
}

func TestDeclinedReactivationRequestCanReopenButClosedCannot(t *testing.T) {
	s := openTest(t)
	ctx := context.Background()
	enteredAt := time.Date(2026, time.October, 10, 12, 0, 0, 0, time.UTC)
	req, created, err := s.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt)
	if err != nil || !created {
		t.Fatalf("initial request: created=%v err=%v", created, err)
	}
	if ok, err := s.DeclineReactivationRequest(ctx, req.ID, "admin@example.invalid", "not yet"); err != nil || !ok {
		t.Fatalf("decline: ok=%v err=%v", ok, err)
	}
	got, err := s.GetReactivationRequest(ctx, req.ID)
	if err != nil || got.Status != ReactivationDeclined || got.DecidedBy != "admin@example.invalid" || got.DecisionReason != "not yet" || got.DecidedAt == 0 {
		t.Fatalf("declined row = %+v err=%v", got, err)
	}
	reopened, created, err := s.RequestReactivation(ctx, "peer-1", "peer-renamed", "one", enteredAt)
	if err != nil || !created || reopened.ID != req.ID || reopened.Status != ReactivationOpen || reopened.DecidedBy != "" || reopened.DecidedAt != 0 || reopened.DecisionReason != "" {
		t.Fatalf("reopened row = %+v created=%v err=%v", reopened, created, err)
	}
	if ok, err := s.CloseReactivationRequest(ctx, "peer-1", enteredAt, "release-runner"); err != nil || !ok {
		t.Fatalf("close: ok=%v err=%v", ok, err)
	}
	closed, created, err := s.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt)
	if err != nil || created || closed.Status != ReactivationClosed {
		t.Fatalf("closed request reopened: row=%+v created=%v err=%v", closed, created, err)
	}
}

// Inventory C21: two sites cut off from each other each take a request for the
// same hold. The request id is derived from the hold, so both sites write the
// same row and replication finds one request after heal, not two rows that
// collide on (peer_id, hold_entered_at).
func TestReactivationRequestIDIsTheSameAtEverySite(t *testing.T) {
	ctx := context.Background()
	enteredAt := time.Date(2026, time.October, 10, 12, 0, 0, 0, time.UTC)
	atA := openAt(t, pgtest.DSN(t), siteHub)
	atB := openAt(t, pgtest.DSN(t), siteOther)

	a, created, err := atA.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt)
	if err != nil || !created {
		t.Fatalf("request at A: created=%v err=%v", created, err)
	}
	b, created, err := atB.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt)
	if err != nil || !created {
		t.Fatalf("request at B: created=%v err=%v", created, err)
	}
	if a.ID != b.ID {
		t.Fatalf("one hold, two request ids: A %q, B %q", a.ID, b.ID)
	}
	if a.ID != ReactivationRequestID("peer-1", enteredAt) {
		t.Fatalf("request id %q, want ReactivationRequestID's %q", a.ID, ReactivationRequestID("peer-1", enteredAt))
	}

	later, _, err := atA.RequestReactivation(ctx, "peer-1", "peer-one", "one", enteredAt.Add(time.Second))
	if err != nil {
		t.Fatalf("request for a later hold: %v", err)
	}
	other, _, err := atA.RequestReactivation(ctx, "peer-2", "peer-two", "two", enteredAt)
	if err != nil {
		t.Fatalf("request for another peer: %v", err)
	}
	if later.ID == a.ID || other.ID == a.ID || later.ID == other.ID {
		t.Fatalf("distinct holds share an id: %q %q %q", a.ID, later.ID, other.ID)
	}
}

// The id can be written in SQL too, for a tool or a test that inserts a request
// row by hand: 'react-' || left(encode(sha256(convert_to(peer_id || E'\n' ||
// hold_entered_at, 'UTF8')), 'hex'), 16).
func TestReactivationRequestIDMatchesItsSQLForm(t *testing.T) {
	s := openTest(t)
	enteredAt := time.Unix(1_760_000_000, 0)
	var got string
	if err := s.db.GetContext(context.Background(), &got,
		`SELECT 'react-' || left(encode(sha256(convert_to($1 || E'\n' || $2::bigint::text, 'UTF8')), 'hex'), 16)`,
		"peer-ä-1", enteredAt.Unix()); err != nil {
		t.Fatalf("sql form: %v", err)
	}
	if want := ReactivationRequestID("peer-ä-1", enteredAt); got != want {
		t.Fatalf("SQL form %q, Go %q", got, want)
	}
}
