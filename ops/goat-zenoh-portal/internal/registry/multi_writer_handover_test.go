package registry_test

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

const (
	handOverFrom = "1a2b3c4d-0000-4000-8000-00000000000a"
	handOverTo   = "1a2b3c4d-0000-4000-8000-00000000000b"
)

// A hand-over ends every key of the slot's previous holder at every site, not
// only the keys the handing-over site holds: a key another site made for the
// slot under the earlier assignment round does not authenticate once the
// hand-over's round is there, whatever the ledger says about it. And the slot's
// org is rekeyed and relinked only at the site that owns the slot.
func TestHandOverEndsKeysAnotherSiteMintedUnderTheOldRound(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "salt", 4); err != nil {
		t.Fatal(err)
	}
	ranges, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "sys-a")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.StampSlotIdentity(ctx, s.SlotID, handOverFrom); err != nil {
		t.Fatal(err)
	}
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: s.SlotID, DisplayName: "sys-a", APIKeyHash: "h0", APIKeySHA256: "d0"}); err != nil {
		t.Fatal(err)
	}
	var before struct {
		Assignment string `db:"assignment_id"`
		Round      int64  `db:"collect_round"`
	}
	if err := r.DB().GetContext(ctx, &before, `SELECT assignment_id, collect_round FROM slots WHERE slot_id = $1`, s.SlotID); err != nil {
		t.Fatal(err)
	}

	// Away from the owner, the slot's org is neither rekeyed nor relinked.
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.UpdateVendorAPIKey(ctx, s.SlotID, "hx", "dx"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("rekey of site_a's slot at site_b: %v, want ErrNotOwnerSite", err)
	}
	if _, err := r.RelinkSlotIdentity(ctx, s.SlotID, handOverTo); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("relink of site_a's slot at site_b: %v, want ErrNotOwnerSite", err)
	}

	// The owner hands the slot over.
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	rl, err := r.RelinkSlotIdentity(ctx, s.SlotID, handOverTo)
	if err != nil || !rl.HandedOver {
		t.Fatalf("relink at the owner = %+v, %v; want a hand-over", rl, err)
	}
	// A key made at another site for the previous holder, under the round
	// before the hand-over, arrives afterwards as replication delivers it.
	if _, err := r.DB().ExecContext(ctx,
		`INSERT INTO vendor_api_keys (vendor_id, api_key_sha256, created_at, site, assignment_id, collect_round)
		 SELECT id, 'dB', 0, 'site_b', $2, $3 FROM vendors WHERE prefix = $1`,
		s.SlotID, before.Assignment, before.Round); err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{"d0", "dB"} {
		if v, err := r.VendorByAPIKeySHA256(ctx, d); !errors.Is(err, registry.ErrNotFound) {
			t.Fatalf("previous holder's key %s after the hand-over = %+v, %v; want ErrNotFound", d, v, err)
		}
	}
	// The new holder's key, made at the owner after the hand-over, works.
	if err := r.UpdateVendorAPIKey(ctx, s.SlotID, "h2", "d2"); err != nil {
		t.Fatal(err)
	}
	if v, err := r.VendorByAPIKeySHA256(ctx, "d2"); err != nil || v.Prefix != s.SlotID {
		t.Fatalf("new holder's key = %+v, %v", v, err)
	}
}
