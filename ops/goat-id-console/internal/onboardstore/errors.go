package onboardstore

import (
	"database/sql"
	"errors"
	"fmt"
	"strings"

	"github.com/jackc/pgx/v5/pgconn"
)

// Domain errors. Callers should errors.Is against these.
var (
	ErrNotFound       = errors.New("not found")
	ErrInviteExpired  = errors.New("onboarding invite has expired")
	ErrInviteConsumed = errors.New("onboarding invite is no longer open (already submitted, revoked, or expired)")
	// ErrProposalNotApproved is returned by ClaimProposal when the proposal
	// exists but is not in the approved state (already claimed/onboarded/etc).
	// Callers map it to HTTP 409.
	ErrProposalNotApproved = errors.New("proposal is not in approved state")
	// ErrNotOwnerSite is returned by a claim, a decision, a result or an invite
	// edit when another site owns the row (owner.go). Callers map it to HTTP
	// 409 not_owner.
	ErrNotOwnerSite = errors.New("another site owns this record")
	// ErrProposalNotOffboardRequested is returned by ClaimOffboard when the
	// proposal exists but no cut is queued (never requested, already claimed,
	// or already terminal). Callers map it to HTTP 409.
	ErrReissueRunning               = errors.New("offboarding is waiting for a running key reissue or notification to finish")
	ErrProposalNotOffboardRequested = errors.New("proposal is not in offboard-requested state")
	// ErrWriteUnconfirmed marks a write whose reply was lost: the database may
	// have committed it.
	ErrWriteUnconfirmed = errors.New("the database did not confirm the write")
)

// commitError marks err, returned by a commit or by a statement that commits
// on its own, with ErrWriteUnconfirmed when its outcome is unknown. An error
// the server reports means it rolled the write back, except a lost connection
// (class 08), a session it ended (class 57P) and 40003,
// statement_completion_unknown.
func commitError(err error) error {
	if err == nil {
		return nil
	}
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) &&
		!strings.HasPrefix(pgErr.Code, "08") && !strings.HasPrefix(pgErr.Code, "57P") && pgErr.Code != "40003" {
		return err
	}
	return fmt.Errorf("%w: %w", ErrWriteUnconfirmed, err)
}

// sqlErrNoRows returns the sentinel for "no rows" so callers can compare
// portably even if we swap drivers later.
func sqlErrNoRows() error { return sql.ErrNoRows }
