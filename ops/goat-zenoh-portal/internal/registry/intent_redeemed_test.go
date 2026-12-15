package registry_test

import (
	"context"
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// An intent's nonce is spent once, and only while the slot is still at the
// generation the intent names (phoenix-reenrolment-intents.md §5 checks 5, 6).
func TestRedeemIntent_onceAndOnlyAtItsGeneration(t *testing.T) {
	ctx := context.Background()
	r := open(t)
	if _, err := r.InitializeSlotPool(ctx, "intent-test", 3); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "holder-a")
	if err != nil {
		t.Fatal(err)
	}
	g, err := r.BumpSlotGeneration(ctx, s.SlotID) // the hold advanced it
	if err != nil {
		t.Fatal(err)
	}
	red := registry.IntentRedemption{Nonce: "nonce-1", IntentSHA256: "aa", SlotID: s.SlotID, Generation: g, Custodian: "person-1"}

	if err := r.RedeemIntent(ctx, red); err != nil {
		t.Fatalf("first redemption: %v", err)
	}
	if err := r.RedeemIntent(ctx, red); !errors.Is(err, registry.ErrIntentSpent) {
		t.Fatalf("second redemption of one nonce = %v, want ErrIntentSpent", err)
	}

	stale := red
	stale.Nonce, stale.Generation = "nonce-2", g-1
	if err := r.RedeemIntent(ctx, stale); !errors.Is(err, registry.ErrIntentGenerationMoved) {
		t.Fatalf("an intent for an earlier generation = %v, want ErrIntentGenerationMoved", err)
	}
	moved := red
	moved.Nonce = "nonce-3"
	if _, err := r.BumpSlotGeneration(ctx, s.SlotID); err != nil { // a rotation after the intent was signed
		t.Fatal(err)
	}
	if err := r.RedeemIntent(ctx, moved); !errors.Is(err, registry.ErrIntentGenerationMoved) {
		t.Fatalf("after the slot moved on = %v, want ErrIntentGenerationMoved", err)
	}
	unknown := red
	unknown.Nonce, unknown.SlotID = "nonce-4", "no-such-slot"
	if err := r.RedeemIntent(ctx, unknown); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("an unknown slot = %v, want ErrNotFound", err)
	}
	if err := r.RedeemIntent(ctx, registry.IntentRedemption{Nonce: "x"}); err == nil {
		t.Fatal("a redemption missing its fields was accepted")
	}

	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT count(*) FROM portal_intent_redeemed`); err != nil {
		t.Fatal(err)
	}
	if n != 1 {
		t.Fatalf("rows recorded = %d, want 1 (only the first redemption writes)", n)
	}
}
