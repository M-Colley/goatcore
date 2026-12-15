package registry

// The re-enrolment intents this site redeemed (ADR 1319 decision 7,
// docs/design/phoenix-reenrolment-intents.md §5 checks 5 and 6). The intent
// itself is verified and checked by package intent; what needs the database is
// here: the nonce is spent once, and only while the slot is still at the
// generation the intent names.

import (
	"context"
	"errors"
	"fmt"
	"time"
)

// ErrIntentSpent: this intent's nonce was redeemed already.
var ErrIntentSpent = errors.New("the intent was redeemed already")

// ErrIntentGenerationMoved: the slot is no longer at the generation the
// intent names (a rotation, a collection or a later hold since it was signed).
var ErrIntentGenerationMoved = errors.New("the slot has moved past the intent's generation")

// IntentRedemption is one redemption, from a verified and checked intent.
type IntentRedemption struct {
	Nonce        string
	IntentSHA256 string
	SlotID       string
	Generation   int64
	Custodian    string
}

// RedeemIntent spends the intent's nonce, in one transaction under the
// registry write lock, after checking that the slot is still at the intent's
// generation. It fails with ErrNotFound for an unknown or free slot,
// ErrIntentGenerationMoved, or ErrIntentSpent; on any failure nothing is
// written. The caller mints the leaf only after it returns nil, at r.Generation;
// a mint that then fails leaves the intent spent, and the custodian asks for a
// new one (fail closed).
func (r *Registry) RedeemIntent(ctx context.Context, red IntentRedemption) error {
	if red.Nonce == "" || red.SlotID == "" || red.Custodian == "" || red.IntentSHA256 == "" || red.Generation < 1 {
		return errors.New("redeem intent: nonce, intent digest, slot, custodian and generation are required")
	}
	tx, err := r.beginLocked(ctx)
	if err != nil {
		return fmt.Errorf("redeem intent: begin: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	var gen int64
	err = tx.GetContext(ctx, &gen,
		`SELECT generation FROM slots
		  WHERE slot_id = $1 AND assigned_to IS NOT NULL AND revoked_at IS NULL`, red.SlotID)
	if errors.Is(err, sqlErrNoRows()) {
		return ErrNotFound
	}
	if err != nil {
		return fmt.Errorf("redeem intent: read slot: %w", err)
	}
	if gen != red.Generation {
		return ErrIntentGenerationMoved
	}
	res, err := tx.ExecContext(ctx,
		`INSERT INTO portal_intent_redeemed (nonce, intent_sha256, slot_id, generation, custodian, redeemed_at)
		 VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (nonce) DO NOTHING`,
		red.Nonce, red.IntentSHA256, red.SlotID, red.Generation, red.Custodian, time.Now().Unix())
	if err != nil {
		return fmt.Errorf("redeem intent: record: %w", err)
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return ErrIntentSpent
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("redeem intent: commit: %w", err)
	}
	return nil
}
