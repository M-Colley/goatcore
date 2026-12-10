package registry_test

// A pod's local rules at more than one site (schema version 20; design
// island-mode-multi-writer.md §5.3, inventory rows P59 and P60): a ledger line
// recorded at two sites is one row under one id, and the decision on it is one
// insert-only row made at the site that owns the pod's slot. One database
// stands for both sites, its site switched with SetSite.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

func localLine(pod string, seq int64, entry string) registry.NewLocalRule {
	return registry.NewLocalRule{
		PodSlot: pod, Seq: seq, Entry: entry, Action: "allow", SourceSlot: "src-" + pod,
		Until: 4102444800, Reason: "test", AuthorityIdentity: "pod-authority", EntryTS: 1, State: registry.LocalPending,
	}
}

// Inventory row P59: the id is derived from the pod and the seq, so a second
// site that records the same line writes the same row.
func TestALedgerLineTakesAnIdDerivedFromItsPodAndSeq(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	first, dup, err := r.RecordLocalRule(ctx, localLine("pod-one", 1, `{"seq":1}`))
	if err != nil || dup {
		t.Fatalf("record: %v dup=%v", err, dup)
	}
	var want string
	if err := r.DB().GetContext(ctx, &want, `SELECT portal_local_rule_id('pod-one', 1)`); err != nil {
		t.Fatal(err)
	}
	if first.ID != want {
		t.Fatalf("id %q, want the derived %q", first.ID, want)
	}
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM carriage_local_rules WHERE id = $1`, first.ID); err != nil {
		t.Fatal(err)
	}
	again, _, err := r.RecordLocalRule(ctx, localLine("pod-one", 1, `{"seq":1}`))
	if err != nil {
		t.Fatal(err)
	}
	if again.ID != first.ID {
		t.Fatalf("the same line recorded again took id %q, the first %q", again.ID, first.ID)
	}
	other, _, err := r.RecordLocalRule(ctx, localLine("pod-one", 2, `{"seq":2}`))
	if err != nil {
		t.Fatal(err)
	}
	if other.ID == first.ID {
		t.Fatalf("seq 2 took seq 1's id %q", other.ID)
	}
	if _, _, err := r.RecordLocalRule(ctx, localLine("pod-one", 1, `{"seq":1,"other":true}`)); !errors.Is(err, registry.ErrCarriageLedgerConflict) {
		t.Fatalf("a different line at seq 1: %v, want ErrCarriageLedgerConflict", err)
	}
}

// Inventory row P60: only the site that owns the pod's slot decides a line,
// once.
func TestALocalRuleIsDecidedOnlyAtThePodsOwnerSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	pod := ownedSlot(t, r) // slot idx 2, site_b's range; the registry is at site_b
	lr, _, err := r.RecordLocalRule(ctx, localLine(pod.SlotID, 1, `{"seq":1}`))
	if err != nil {
		t.Fatal(err)
	}

	atSite(t, r, "site_a")
	if err := r.RequireLocalRuleOwner(ctx, lr.ID); !refusedHere(err) {
		t.Fatalf("site_a checks it may decide site_b's pod's line: %v, want the owner-site refusal", err)
	}
	if _, err := r.DecideLocalRule(ctx, lr.ID, registry.LocalRatified, "", "hub-lead", ""); !refusedHere(err) {
		t.Fatalf("site_a ratifies site_b's pod's line: %v, want the owner-site refusal", err)
	}

	atSite(t, r, "site_b")
	if err := r.RequireLocalRuleOwner(ctx, lr.ID); err != nil {
		t.Fatalf("site_b checks it may decide its own pod's line: %v", err)
	}
	got, err := r.DecideLocalRule(ctx, lr.ID, registry.LocalLapsed, "let lapse", "owner-lead", "")
	if err != nil {
		t.Fatalf("site_b lets its own pod's line lapse: %v", err)
	}
	if got.State != registry.LocalLapsed || got.DecidedBy == nil || *got.DecidedBy != "owner-lead" {
		t.Fatalf("after the lapse: state %q decided_by %v", got.State, got.DecidedBy)
	}
	if _, err := r.DecideLocalRule(ctx, lr.ID, registry.LocalRatified, "", "owner-lead", ""); !errors.Is(err, registry.ErrCarriageLocalNotPending) {
		t.Fatalf("a second decision: %v, want ErrCarriageLocalNotPending", err)
	}
	counts, err := r.PendingLocalRuleCounts(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if counts[pod.SlotID] != 0 {
		t.Fatalf("pending lines of the pod after the lapse: %d", counts[pod.SlotID])
	}
}

// A line that arrives lapsed is a decision only at the pod's owner site.
// Elsewhere it stays pending with the reason as its note, and the store
// refuses a decision row written there by any path (schema version 20).
func TestALineRecordedLapsedIsDecidedOnlyAtThePodsOwnerSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	pod := ownedSlot(t, r) // slot idx 2, site_b's range
	atSite(t, r, "site_a")
	n := localLine(pod.SlotID, 1, `{"seq":1}`)
	n.State, n.StateNote = registry.LocalLapsed, "past its end date"
	lr, _, err := r.RecordLocalRule(ctx, n)
	if err != nil {
		t.Fatalf("site_a records a lapsed line of site_b's pod: %v", err)
	}
	if lr.State != registry.LocalPending || lr.StateNote != "past its end date" {
		t.Fatalf("at site_a: state %q note %q, want pending with the reason", lr.State, lr.StateNote)
	}
	var decisions int
	if err := r.DB().GetContext(ctx, &decisions, `SELECT count(*) FROM carriage_local_rule_decisions WHERE local_rule_id = $1`, lr.ID); err != nil || decisions != 0 {
		t.Fatalf("decisions at site_a: %d, %v; want none", decisions, err)
	}
	if _, err := r.DB().ExecContext(ctx,
		`INSERT INTO carriage_local_rule_decisions (local_rule_id, state, note, decided_at, decided_by) VALUES ($1, 'lapsed', '', 1, 'portal')`,
		lr.ID); !refusedHere(err) {
		t.Fatalf("site_a writes a decision row on site_b's pod's line: %v, want the refusal", err)
	}

	atSite(t, r, "site_b")
	n2 := localLine(pod.SlotID, 2, `{"seq":2}`)
	n2.State, n2.StateNote = registry.LocalLapsed, "past its end date"
	lr2, _, err := r.RecordLocalRule(ctx, n2)
	if err != nil {
		t.Fatalf("site_b records a lapsed line of its own pod: %v", err)
	}
	if lr2.State != registry.LocalLapsed || lr2.StateNote != "past its end date" {
		t.Fatalf("at site_b: state %q note %q, want lapsed", lr2.State, lr2.StateNote)
	}
	if _, err := r.DecideLocalRule(ctx, lr.ID, registry.LocalRatified, "", "pod-lead", ""); err != nil {
		t.Fatalf("site_b ratifies the line site_a left pending: %v", err)
	}
	got, err := r.LocalRule(ctx, lr.ID)
	if err != nil || got.State != registry.LocalRatified {
		t.Fatalf("the line site_a left pending, after site_b's ratify: %+v, %v", got, err)
	}
}
