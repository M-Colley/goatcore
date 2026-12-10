package registry_test

// A slot's enrolment record is an owner-site column class, the local half
// (schema version 10, design island-mode-multi-writer.md §5.2): written by an
// enrolment only at the site that owns the slot, re-stamped only at the hub
// (captured for the slot's assignment), and, within that assignment, never
// enrolled again by the owner after a re-stamp. The custody of an anchor's
// machines ends wherever the anchor ends. One database stands for both sites,
// its site switched with SetSite.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// testEpoch is 128 bits of hex, as goat.hub_epoch must be.
const testEpoch = "0123456789abcdef0123456789abcdef"

// ownedSlot sets up ranges site_a:0-1, site_b:2-3 at the hub (site_a), a grant
// for the custodians, and has site_b claim its first slot. It returns the
// slot, with the registry at site_b.
func ownedSlot(t *testing.T, r *registry.Registry) registry.Slot {
	t.Helper()
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "owner-site-test", 4); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	for _, c := range []string{"cust-owner", "cust-hub", "cust-two"} {
		if err := r.SetMachineGrant(ctx, c, 5, "unit-x", "", "operator"); err != nil {
			t.Fatal(err)
		}
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "sys-b")
	if err != nil || s.Idx != 2 {
		t.Fatalf("claim at site_b = %+v, %v", s, err)
	}
	return *s
}

func enrolledBy(t *testing.T, r *registry.Registry, slot string) string {
	t.Helper()
	var by *string
	if err := r.DB().GetContext(t.Context(), &by, `SELECT enrolled_by FROM slots WHERE slot_id = $1`, slot); err != nil {
		t.Fatal(err)
	}
	if by == nil {
		return ""
	}
	return *by
}

func TestEnrolmentOnlyAtTheOwningSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-hub", "SENSOR", "manual", "unit-x", nil); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("enrolment of site_b's slot at the hub: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-owner", "SENSOR", "manual", "unit-x", nil); err != nil {
		t.Fatalf("enrolment at the owning site: %v", err)
	}
	if got := enrolledBy(t, r, s.SlotID); got != "cust-owner" {
		t.Fatalf("custody = %q, want cust-owner", got)
	}
	// A write of the record outside the enrolment and the re-stamp is refused.
	if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET enrolled_by = 'someone' WHERE slot_id = $1`, s.SlotID); err == nil {
		t.Fatal("a raw write of the enrolment record was accepted")
	}
}

func TestRestampOnlyAtTheHubOverridesTheOwner(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-owner", "SENSOR", "manual", "unit-x", nil); err != nil {
		t.Fatal(err)
	}
	// Not at site_b, which is not the hub.
	if err := r.RestampMachineCustody(ctx, s.SlotID, "cust-two", "SENSOR", "manual", "unit-x", nil, "op"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("re-stamp at site_b: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RestampMachineCustody(ctx, s.SlotID, "cust-hub", "SENSOR", "manual", "unit-x", nil, "op"); err != nil {
		t.Fatalf("re-stamp at the hub: %v", err)
	}
	if got := enrolledBy(t, r, s.SlotID); got != "cust-hub" {
		t.Fatalf("custody after the re-stamp = %q", got)
	}
	var captured int
	if err := r.DB().GetContext(ctx, &captured,
		`SELECT count(*) FROM portal_slot_restamps WHERE slot_id = $1 AND enrolled_by = 'cust-hub' AND epoch = $2 AND made_site = 'site_a'`,
		s.SlotID, testEpoch); err != nil || captured != 1 {
		t.Fatalf("captured re-stamps = %d, %v; want 1", captured, err)
	}
	// Within this assignment the owner may not enrol again.
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-owner", "SENSOR", "manual", "unit-x", nil); !errors.Is(err, registry.ErrSlotRestamped) {
		t.Fatalf("owner's enrolment after the hub's re-stamp: %v, want ErrSlotRestamped", err)
	}
	// A new assignment starts a new record.
	if err := r.RevokeSlot(ctx, s.SlotID); err != nil {
		t.Fatal(err)
	}
	n, err := r.AllocateSlot(ctx, "sys-b2")
	if err != nil || n.SlotID != s.SlotID {
		t.Fatalf("re-allocation = %+v, %v; want the same slot", n, err)
	}
	if got := enrolledBy(t, r, s.SlotID); got != "" {
		t.Fatalf("custody of the new assignment before enrolment = %q, want none", got)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-owner", "SENSOR", "manual", "unit-x", nil); err != nil {
		t.Fatalf("enrolment of the new assignment at the owner: %v", err)
	}
}

func TestRestampNeedsTheHubEpoch(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	s := ownedSlot(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RestampMachineCustody(ctx, s.SlotID, "cust-hub", "SENSOR", "manual", "unit-x", nil, "op"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("re-stamp at a hub with no epoch: %v, want a refusal", err)
	}
}

// The custody of an anchor's machines ends with the anchor, at whichever site
// ends it, even for a machine slot another site owns (GHSA-fghv): ending
// authority is never refused.
func TestCustodyEndsAtTheSiteThatEndsTheAnchor(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	custodian, err := r.AllocateSlot(ctx, "person-a")
	if err != nil || custodian.Idx > 1 {
		t.Fatalf("custodian claim at site_a = %+v, %v", custodian, err)
	}
	if err := r.SetMachineGrant(ctx, custodian.SlotID, 5, "unit-x", "", "operator"); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, custodian.SlotID, "SENSOR", "manual", "unit-x", nil); err != nil {
		t.Fatalf("site_b enrols its machine under site_a's custodian: %v", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if freed, err := r.RevokeAssignedSlot(ctx, custodian.SlotID); err != nil || !freed {
		t.Fatalf("site_a offboards its custodian: %v, %v", freed, err)
	}
	if got := enrolledBy(t, r, s.SlotID); got != "" {
		t.Fatalf("custody of site_b's machine after its custodian ended = %q, want none", got)
	}
}
