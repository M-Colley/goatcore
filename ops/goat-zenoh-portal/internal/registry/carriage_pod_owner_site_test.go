package registry_test

// A carriage pod's record and its generation number belong to the site that
// owns the pod's slot (inventory rows P47, P48; design
// island-mode-multi-writer.md §5.3, class 2). Only that site registers the pod
// or changes its local authority, and only that site numbers a new
// generation; another site serves the stored number when its rendering has the
// stored hash, and records that the pod pulled it. The owner is always the
// slot's current owner, so a pod moves with its slot's range. One database
// stands for both sites, its site switched with atHubSite; the hub is site_a.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// podSlots sets up ranges site_a:0-1, site_b:2-3 at the hub and claims one
// slot at each site. It returns A's slot and B's, with the registry at site_a.
func podSlots(t *testing.T, r *registry.Registry) (string, string) {
	t.Helper()
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "carriage-owner-test", 4); err != nil {
		t.Fatal(err)
	}
	atHubSite(t, r, "site_a")
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	atHubSite(t, r, "site_b")
	b, err := r.AllocateSlot(ctx, "pod-b")
	if err != nil || b.Idx != 2 {
		t.Fatalf("claim at site_b = %+v, %v", b, err)
	}
	atHubSite(t, r, "site_a")
	a, err := r.AllocateSlot(ctx, "pod-a")
	if err != nil || a.Idx != 0 {
		t.Fatalf("claim at site_a = %+v, %v", a, err)
	}
	return a.SlotID, b.SlotID
}

func podOwner(t *testing.T, r *registry.Registry, pod string) string {
	t.Helper()
	var s *string
	if err := r.DB().GetContext(t.Context(), &s, `SELECT portal_carriage_pod_owner($1)`, pod); err != nil {
		t.Fatal(err)
	}
	if s == nil {
		return ""
	}
	return *s
}

func authority(cn string) []registry.PodAuthority {
	return []registry.PodAuthority{{Identity: "x509:operator", CertCN: cn}}
}

func TestCarriagePodIsRegisteredAndNumberedOnlyAtItsSlotsOwner(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	podA, podB := podSlots(t, r)

	if _, _, err := r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-a"), "op-a"); err != nil {
		t.Fatalf("register A's pod at site_a: %v", err)
	}
	if got := podOwner(t, r, podA); got != "site_a" {
		t.Fatalf("A's pod is owned by %q", got)
	}
	if gen, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-1"); err != nil || gen != 1 {
		t.Fatalf("first generation at site_a = %d, %v", gen, err)
	}

	atHubSite(t, r, "site_b")
	_, _, err := r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-b"), "op-b")
	wantNotOwner(t, "re-registration", err, "site_a")
	if gen, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-1"); err != nil || gen != 1 {
		t.Fatalf("the stored hash at site_b = %d, %v, want the stored number 1", gen, err)
	}
	_, _, err = r.IssueCarriageGeneration(ctx, podA, "hash-b")
	wantNotOwner(t, "a new generation", err, "site_a")
	if err := r.RecordCarriagePull(ctx, podA, 1); err != nil {
		t.Fatalf("the pod's pull at site_b, not an owner's write: %v", err)
	}
	if err := r.RecordCarriageLedger(ctx, podA); err != nil {
		t.Fatalf("the pod's ledger upload at site_b, not an owner's write: %v", err)
	}
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM carriage_pods WHERE pod_slot = $1`, podA); !refusedHere(err) {
		t.Fatalf("site_b removes A's pod: %v, want the owner-site refusal", err)
	}
	p, err := r.CarriagePod(ctx, podA)
	if err != nil || p.Generation != 1 || p.ContentHash != "hash-1" || p.Authorities()[0].CertCN != "pod-a" {
		t.Fatalf("A's pod after site_b's writes = %+v, %v", p, err)
	}

	// B registers and numbers the pod on its own slot; A may not make one there.
	if _, _, err := r.RegisterCarriagePod(ctx, podB, "orgb", authority("pod-b"), "op-b"); err != nil {
		t.Fatalf("register B's pod at site_b: %v", err)
	}
	if got := podOwner(t, r, podB); got != "site_b" {
		t.Fatalf("B's pod is owned by %q", got)
	}
	atHubSite(t, r, "site_a")
	_, _, err = r.IssueCarriageGeneration(ctx, podB, "hash-a")
	wantNotOwner(t, "a generation of B's pod at site_a", err, "site_b")
}

func TestCarriagePodIsMadeOnlyAtItsSlotsOwner(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	podA, podB := podSlots(t, r)
	_, _, err := r.RegisterCarriagePod(ctx, podB, "orgb", authority("pod-b"), "op-a")
	wantNotOwner(t, "a pod on site_b's slot made at site_a", err, "site_b")
	atHubSite(t, r, "site_b")
	_, _, err = r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-a"), "op-b")
	wantNotOwner(t, "a pod on site_a's slot made at site_b", err, "site_a")
	if _, err := r.CarriagePod(ctx, podA); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("A's slot after site_b's refused registration: %v, want no pod", err)
	}
}

// A pod's record replicates; what each site saw of the pod's visits (its
// last pull and ledger upload) is that site's own (design §5.3: the three
// columns of class L), so a pull served at a site that does not own the pod
// writes nothing to the replicated row.
func TestCarriagePodReplicatesAndItsVisitsAreEachSitesOwn(t *testing.T) {
	has := func(list []string, name string) bool {
		for _, s := range list {
			if s == name {
				return true
			}
		}
		return false
	}
	if !has(registry.ReplicatedTables, "carriage_pods") || has(registry.TablesSince1, "carriage_pods") {
		t.Fatalf("carriage_pods is not in ReplicatedTables alone: replicated %v, since 1 %v", registry.ReplicatedTables, registry.TablesSince1)
	}
	if !has(registry.LocalTables, "carriage_pod_visits") {
		t.Fatalf("carriage_pod_visits is not in LocalTables: %v", registry.LocalTables)
	}

	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	podA, _ := podSlots(t, r)
	var visitCols int
	if err := r.DB().GetContext(ctx, &visitCols, `SELECT count(*) FROM information_schema.columns
		WHERE table_schema = current_schema() AND table_name = 'carriage_pods'
		  AND column_name IN ('last_pulled_at', 'last_pulled_generation', 'last_ledger_at')`); err != nil {
		t.Fatal(err)
	}
	if visitCols != 0 {
		t.Fatalf("carriage_pods still has %d visit columns", visitCols)
	}
	if _, _, err := r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-a"), "op-a"); err != nil {
		t.Fatal(err)
	}
	if gen, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-1"); err != nil || gen != 1 {
		t.Fatalf("first generation at site_a = %d, %v", gen, err)
	}
	row := func() string {
		t.Helper()
		var s string
		if err := r.DB().GetContext(ctx, &s, `SELECT to_jsonb(p)::text FROM carriage_pods p WHERE pod_slot = $1`, podA); err != nil {
			t.Fatal(err)
		}
		return s
	}
	before := row()

	atHubSite(t, r, "site_b")
	if err := r.RecordCarriagePull(ctx, podA, 1); err != nil {
		t.Fatalf("the pod's pull at site_b: %v", err)
	}
	if err := r.RecordCarriageLedger(ctx, podA); err != nil {
		t.Fatalf("the pod's ledger upload at site_b: %v", err)
	}
	if after := row(); after != before {
		t.Fatalf("a pull at site_b changed the replicated row:\n before %s\n after  %s", before, after)
	}
	p, err := r.CarriagePod(ctx, podA)
	if err != nil || p.LastPulledGeneration == nil || *p.LastPulledGeneration != 1 || p.LastPulledAt == nil || p.LastLedgerAt == nil {
		t.Fatalf("the pod as site_b saw it = %+v, %v", p, err)
	}
	pods, err := r.CarriagePods(ctx)
	if err != nil || len(pods) != 1 || pods[0].LastPulledGeneration == nil {
		t.Fatalf("the pod list at site_b = %+v, %v", pods, err)
	}
}

// The hub moves the range that holds A's pod to site_b: the pod moves with its
// slot, so site_b re-registers it and numbers its next generation, and site_a
// no longer can.
func TestCarriagePodMovesWithItsSlotsRange(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	podA, _ := podSlots(t, r)
	if _, _, err := r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-a"), "op-a"); err != nil {
		t.Fatal(err)
	}
	if gen, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-1"); err != nil || gen != 1 {
		t.Fatalf("first generation at site_a = %d, %v", gen, err)
	}

	// At the hub: the first step of changing the list removes A's range, and
	// the new list gives its slots to site_b.
	if err := r.RemoveSlotRange(ctx, mustRanges(t, "site_a:0-1")[0]); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_b:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	if got := podOwner(t, r, podA); got != "site_b" {
		t.Fatalf("the pod's owner after the range moved = %q, want site_b", got)
	}
	_, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-a")
	wantNotOwner(t, "a generation at site_a after the move", err, "site_b")

	atHubSite(t, r, "site_b")
	if _, _, err := r.RegisterCarriagePod(ctx, podA, "orga", authority("pod-b"), "op-b"); err != nil {
		t.Fatalf("re-registration at the slot's new owner: %v", err)
	}
	if gen, _, err := r.IssueCarriageGeneration(ctx, podA, "hash-b"); err != nil || gen != 2 {
		t.Fatalf("the next generation at the slot's new owner = %d, %v, want 2", gen, err)
	}
}
