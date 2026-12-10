package onboardstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strconv"
	"time"
)

const (
	ReactivationOpen     = "open"
	ReactivationDeclined = "declined"
	ReactivationClosed   = "closed"
)

// ReactivationRequest is a member's request to review one exact dormancy hold.
// It is an intake record only: this package has no mesh mutation method.
type ReactivationRequest struct {
	ID             string `db:"id"`
	PeerID         string `db:"peer_id"`
	PeerName       string `db:"peer_name"`
	Handle         string `db:"handle"`
	HoldEnteredAt  int64  `db:"hold_entered_at"`
	RequestedAt    int64  `db:"requested_at"`
	Status         string `db:"status"`
	DecidedBy      string `db:"decided_by"`
	DecidedAt      int64  `db:"decided_at"`
	DecisionReason string `db:"decision_reason"`
}

// ReactivationRequestID is the id of the request for one exact hold: derived
// from the peer and the time the hold began, so two sites that each take a
// request for the same hold while cut off write the same row (write class 1,
// inventory C21). In SQL: 'react-' || left(encode(sha256(convert_to(peer_id ||
// E'\n' || hold_entered_at, 'UTF8')), 'hex'), 16).
func ReactivationRequestID(peerID string, enteredAt time.Time) string {
	sum := sha256.Sum256([]byte(peerID + "\n" + strconv.FormatInt(enteredAt.UTC().Unix(), 10)))
	return "react-" + hex.EncodeToString(sum[:])[:16]
}

// RequestReactivation records at most one request for an exact hold. created
// is false when that hold was already requested, so reloads and double-clicks
// are harmless.
func (s *Store) RequestReactivation(ctx context.Context, peerID, peerName, handle string, enteredAt time.Time) (req ReactivationRequest, created bool, err error) {
	req = ReactivationRequest{
		ID:            ReactivationRequestID(peerID, enteredAt),
		PeerID:        peerID,
		PeerName:      peerName,
		Handle:        handle,
		HoldEnteredAt: enteredAt.UTC().Unix(),
		RequestedAt:   time.Now().UTC().Unix(),
		Status:        ReactivationOpen,
	}
	// With a site configured a new row is owned by this site (owner.go). A
	// request that reopens a declined row keeps that row's owner: the conflict
	// arm does not set owner_site.
	ownerCol, ownerVal := "", ""
	var arg any = req
	if !s.site.SingleSite() {
		ownerCol, ownerVal = ", owner_site", ", :owner_site"
		arg = struct {
			ReactivationRequest
			OwnerSite string `db:"owner_site"`
		}{req, s.site.Site}
	}
	res, err := s.db.NamedExecContext(ctx, `INSERT INTO probation_reactivation_requests
		(id, peer_id, peer_name, handle, hold_entered_at, requested_at, status`+ownerCol+`)
		VALUES (:id, :peer_id, :peer_name, :handle, :hold_entered_at, :requested_at, :status`+ownerVal+`)
		ON CONFLICT(peer_id, hold_entered_at) DO UPDATE SET
			peer_name=excluded.peer_name, handle=excluded.handle,
			requested_at=excluded.requested_at, status='open',
			decided_by='', decided_at=0, decision_reason=''
		WHERE probation_reactivation_requests.status='declined'`, arg)
	if err != nil {
		return ReactivationRequest{}, false, fmt.Errorf("insert reactivation request: %w", err)
	}
	n, err := res.RowsAffected()
	if err != nil {
		return ReactivationRequest{}, false, fmt.Errorf("reactivation rows affected: %w", err)
	}
	created = n == 1
	// An upsert that reopens a declined row preserves its original primary key,
	// which differs from the derived one for a row written before ids were
	// derived; always reload so callers receive the durable id.
	if err := s.db.GetContext(ctx, &req, `SELECT id, peer_id, peer_name, handle, hold_entered_at, requested_at, status,
		decided_by, decided_at, decision_reason
		FROM probation_reactivation_requests WHERE peer_id = $1 AND hold_entered_at = $2`, peerID, enteredAt.UTC().Unix()); err != nil {
		return ReactivationRequest{}, false, fmt.Errorf("load reactivation request: %w", err)
	}
	return req, created, nil
}

// HasOpenReactivationRequest reports whether the exact hold already has a
// request awaiting review.
func (s *Store) HasOpenReactivationRequest(ctx context.Context, peerID string, enteredAt time.Time) (bool, error) {
	var exists bool
	if err := s.db.GetContext(ctx, &exists, `SELECT EXISTS(
		SELECT 1 FROM probation_reactivation_requests
		WHERE peer_id = $1 AND hold_entered_at = $2 AND status = 'open'
	)`, peerID, enteredAt.UTC().Unix()); err != nil {
		return false, fmt.Errorf("check open reactivation request: %w", err)
	}
	return exists, nil
}

// ListOpenReactivationRequests returns the dedicated admin queue, oldest ask
// first. There is intentionally no approve/release method in this increment.
func (s *Store) ListOpenReactivationRequests(ctx context.Context) ([]ReactivationRequest, error) {
	var out []ReactivationRequest
	if err := s.db.SelectContext(ctx, &out, `SELECT id, peer_id, peer_name, handle, hold_entered_at, requested_at, status,
		decided_by, decided_at, decision_reason
		FROM probation_reactivation_requests WHERE status = $1 ORDER BY requested_at ASC, id ASC`, ReactivationOpen); err != nil {
		return nil, fmt.Errorf("list reactivation requests: %w", err)
	}
	return out, nil
}

// GetReactivationRequest loads a request by opaque id.
func (s *Store) GetReactivationRequest(ctx context.Context, id string) (ReactivationRequest, error) {
	var out ReactivationRequest
	if err := s.db.GetContext(ctx, &out, `SELECT id, peer_id, peer_name, handle, hold_entered_at, requested_at, status,
		decided_by, decided_at, decision_reason FROM probation_reactivation_requests WHERE id = $1`, id); err != nil {
		if errors.Is(err, sqlErrNoRows()) {
			return out, ErrNotFound
		}
		return out, fmt.Errorf("get reactivation request: %w", err)
	}
	return out, nil
}

// DeclineReactivationRequest changes only an open request row. It deliberately
// has no mesh dependency or side effect. With a site configured only the
// owner site declines (owner.go); any other site gets ErrNotOwnerSite.
func (s *Store) DeclineReactivationRequest(ctx context.Context, id, actor, reason string) (bool, error) {
	owned, args := s.ownerFilter("owner_site", []any{ReactivationDeclined, actor, time.Now().UTC().Unix(), reason, id, ReactivationOpen})
	res, err := s.db.ExecContext(ctx, `UPDATE probation_reactivation_requests
		SET status=$1, decided_by=$2, decided_at=$3, decision_reason=$4
		WHERE id=$5 AND status=$6`+owned, args...)
	if err != nil {
		return false, fmt.Errorf("decline reactivation request: %w", err)
	}
	n, err := res.RowsAffected()
	if err != nil {
		return false, fmt.Errorf("decline reactivation rows affected: %w", err)
	}
	if n == 1 {
		return true, nil
	}
	return false, s.noRowErr(ctx, "probation_reactivation_requests", id, nil)
}

// CloseReactivationRequest closes the request for one exact hold. It is used
// only after the release is verified, or while reading the queue when the hold
// is provably gone.
//
// With a site configured only the owner site stores the close (owner.go). At
// any other site it matches no row and reports false without an error: this
// runs on a read of the queue, and a read there must not write a row that site
// does not own. The request stays in that site's queue until the owner's read
// closes it.
func (s *Store) CloseReactivationRequest(ctx context.Context, peerID string, enteredAt time.Time, actor string) (bool, error) {
	owned, args := s.ownerFilter("owner_site", []any{ReactivationClosed, actor,
		time.Now().UTC().Unix(), peerID, enteredAt.UTC().Unix(), ReactivationOpen})
	res, err := s.db.ExecContext(ctx, `UPDATE probation_reactivation_requests
		SET status=$1, decided_by=$2, decided_at=$3
		WHERE peer_id=$4 AND hold_entered_at=$5 AND status=$6`+owned, args...)
	if err != nil {
		return false, fmt.Errorf("close reactivation request: %w", err)
	}
	n, err := res.RowsAffected()
	if err != nil {
		return false, fmt.Errorf("close reactivation rows affected: %w", err)
	}
	return n == 1, nil
}
