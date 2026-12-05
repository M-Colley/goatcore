package registry_test

// An org's display name, sponsorship and labels (inventory rows P3-P5), a
// topic budget (P17) and a probation hold's decision (P32) are changed only at
// the site that owns the record (design island-mode-multi-writer.md §3.1 class
// 2, registry schema version 17). The owner is the site that made the row; a
// row made before version 17 belongs to the hub. One database stands for both
// sites, its site switched with atSite; the hub is site_a.

import (
	"errors"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

func ownerSiteOf(t *testing.T, r *registry.Registry, table, keyCol, key string) string {
	t.Helper()
	var s string
	if err := r.DB().GetContext(t.Context(), &s, `SELECT owner_site FROM `+table+` WHERE `+keyCol+` = $1`, key); err != nil {
		t.Fatal(err)
	}
	return s
}

func wantNotOwner(t *testing.T, what string, err error, owner string) {
	t.Helper()
	if !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("%s at site_b: %v, want ErrNotOwnerSite", what, err)
	}
	if !strings.Contains(err.Error(), "site "+owner) {
		t.Fatalf("%s at site_b: the refusal %q does not name the owner, site %s", what, err, owner)
	}
}

// atHubSite is atSite with the hub, site_a, recorded as the portal records it at start.
func atHubSite(t *testing.T, r *registry.Registry, site string) {
	t.Helper()
	atSite(t, r, site)
	if err := r.SetHub(t.Context(), "site_a"); err != nil {
		t.Fatal(err)
	}
}

func approvedOrg(t *testing.T, r *registry.Registry, prefix string) {
	t.Helper()
	if err := r.CreateVendor(t.Context(), &registry.Vendor{Prefix: prefix, DisplayName: prefix}); err != nil {
		t.Fatalf("create org %s: %v", prefix, err)
	}
}

// Rows P3-P5: the org's edits are its owner's; the columns other paths write
// (approval, bundle, download count) are not.
func TestOrgEditsAreMadeOnlyAtTheOwnerSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	atHubSite(t, r, "site_a")
	approvedOrg(t, r, "orga")
	if got := ownerSiteOf(t, r, "vendors", "prefix", "orga"); got != "site_a" {
		t.Fatalf("org made at site_a has owner_site %q", got)
	}

	atHubSite(t, r, "site_b")
	wantNotOwner(t, "display name", r.UpdateVendorDisplayName(ctx, "orga", "edited at b"), "site_a")
	wantNotOwner(t, "sponsorship", r.UpdateVendorSponsorship(ctx, "orga", true, "browse", ""), "site_a")
	wantNotOwner(t, "labels", r.SetVendorLabels(ctx, "orga", registry.Labels{Fidelity: "notional"}), "site_a")
	if _, err := r.DB().ExecContext(ctx, `UPDATE vendors SET owner_site = 'site_b' WHERE prefix = 'orga'`); !refusedHere(err) {
		t.Fatalf("site_b takes the org's ownership: %v, want the owner-site refusal", err)
	}
	if err := r.ApproveVendor(ctx, "orga", "op-b"); err != nil {
		t.Fatalf("approval at site_b, not an owner's edit: %v", err)
	}
	if err := r.RecordBundleDownload(ctx, "orga"); err != nil {
		t.Fatalf("bundle download count at site_b, not an owner's edit: %v", err)
	}
	approvedOrg(t, r, "orgb")
	if got := ownerSiteOf(t, r, "vendors", "prefix", "orgb"); got != "site_b" {
		t.Fatalf("org made at site_b has owner_site %q", got)
	}
	if err := r.UpdateVendorDisplayName(ctx, "orgb", "b's own"); err != nil {
		t.Fatalf("site_b edits its own org: %v", err)
	}

	atHubSite(t, r, "site_a")
	if err := r.UpdateVendorDisplayName(ctx, "orga", "edited at a"); err != nil {
		t.Fatalf("site_a edits its own org: %v", err)
	}
	if err := r.UpdateVendorSponsorship(ctx, "orga", true, "browse", ""); err != nil {
		t.Fatalf("site_a sets its own org's sponsorship: %v", err)
	}
	if err := r.SetVendorLabels(ctx, "orga", registry.Labels{Fidelity: "notional"}); err != nil {
		t.Fatalf("site_a sets its own org's labels: %v", err)
	}
	v, err := r.GetVendor(ctx, "orga")
	if err != nil {
		t.Fatal(err)
	}
	if v.DisplayName != "edited at a" {
		t.Fatalf("display name %q, want site_a's", v.DisplayName)
	}
	wantNotOwner(t, "site_a edits site_b's org", r.UpdateVendorDisplayName(ctx, "orgb", "edited at a"), "site_b")
}

// Row P17: a budget is set and removed only at the site that set it. The end
// of an anchor's allowances (a slot revoke, hand-over or reissue) removes the
// anchor's budget at any site: it only takes authority away.
func TestBudgetIsSetAndRemovedOnlyAtTheOwnerSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	atHubSite(t, r, "site_a")
	if err := r.UpsertTopicBudget(ctx, "anchor-1", 10, nil, "seeded", "op-a"); err != nil {
		t.Fatal(err)
	}
	if got := ownerSiteOf(t, r, "topic_budgets", "owner", "anchor-1"); got != "site_a" {
		t.Fatalf("budget set at site_a has owner_site %q", got)
	}

	atHubSite(t, r, "site_b")
	wantNotOwner(t, "budget set", r.UpsertTopicBudget(ctx, "anchor-1", 30, nil, "set at b", "op-b"), "site_a")
	wantNotOwner(t, "budget removal", r.DeleteTopicBudget(ctx, "anchor-1"), "site_a")
	var granted int64
	if err := r.DB().GetContext(ctx, &granted, `SELECT granted FROM topic_budgets WHERE owner = 'anchor-1'`); err != nil {
		t.Fatal(err)
	}
	if granted != 10 {
		t.Fatalf("budget after site_b's refused writes is %d, want 10", granted)
	}
	if err := r.UpsertTopicBudget(ctx, "anchor-2", 5, nil, "b's own", "op-b"); err != nil {
		t.Fatalf("site_b sets a budget of its own: %v", err)
	}
	if err := r.UpsertTopicBudget(ctx, "anchor-2", 6, nil, "b's own", "op-b"); err != nil {
		t.Fatalf("site_b changes its own budget: %v", err)
	}

	atHubSite(t, r, "site_a")
	if err := r.UpsertTopicBudget(ctx, "anchor-1", 20, nil, "set at a", "op-a"); err != nil {
		t.Fatalf("site_a changes its own budget: %v", err)
	}
	wantNotOwner(t, "site_a removes site_b's budget", r.DeleteTopicBudget(ctx, "anchor-2"), "site_b")

	// The end of anchor-2's allowances, at site_a.
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT portal_end_budget('anchor-2')`); err != nil {
		t.Fatalf("end of anchor-2's budget at site_a: %v", err)
	}
	if n != 1 {
		t.Fatalf("end of anchor-2's budget removed %d rows, want 1", n)
	}
	if err := r.DeleteTopicBudget(ctx, "anchor-1"); err != nil {
		t.Fatalf("site_a removes its own budget: %v", err)
	}
}

// Row P32: a hold is decided only at the site that made it.
func TestProbationIsDecidedOnlyAtTheOwnerSite(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	atHubSite(t, r, "site_a")
	p := &registry.Probation{Ref: "ref-1", Reason: "test", HeldBy: "op-a"}
	if err := r.HoldProbation(ctx, p); err != nil {
		t.Fatal(err)
	}
	if got := ownerSiteOf(t, r, "probation", "id", p.ID); got != "site_a" {
		t.Fatalf("hold made at site_a has owner_site %q", got)
	}

	atHubSite(t, r, "site_b")
	wantNotOwner(t, "decision", r.DecideProbation(ctx, p.ID, registry.ProbationPurged, "op-b", ""), "site_a")
	got, err := r.GetProbation(ctx, p.ID)
	if err != nil {
		t.Fatal(err)
	}
	if got.Disposition != registry.ProbationOpen {
		t.Fatalf("hold after site_b's refused decision is %q", got.Disposition)
	}
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM probation WHERE id = $1`, p.ID); !refusedHere(err) {
		t.Fatalf("site_b removes site_a's hold: %v, want the owner-site refusal", err)
	}

	atHubSite(t, r, "site_a")
	if err := r.DecideProbation(ctx, p.ID, registry.ProbationRepaired, "op-a", ""); err != nil {
		t.Fatalf("site_a decides its own hold: %v", err)
	}
}

// A row made before version 17 has no owner site and belongs to the hub; a
// hold of that age belongs to the site that made it, where it records one.
// A row inserted naming another site as its owner is refused away from the hub.
func TestOwnedRecordsWithoutAnOwnerBelongToTheHub(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	atHubSite(t, r, "site_b")
	// Rows as an earlier version, or replication, leaves them: no trigger fires.
	tx := r.DB().MustBeginTx(ctx, nil)
	for _, q := range []string{
		`SET LOCAL session_replication_role = replica`,
		`INSERT INTO vendors (id, prefix, display_name, created_at, owner_site) VALUES ('old-org', 'oldorg', 'old', 1, '')`,
		`INSERT INTO topic_budgets (owner, granted, note, updated_at, updated_by, owner_site) VALUES ('old-anchor', 1, '', 1, '', '')`,
		`INSERT INTO probation (id, ref, held_at, held_by, cure_by, held_site, owner_site) VALUES ('prob-old-b', 'ref-old', 1, 'op', 2, 'site_b', '')`,
		`INSERT INTO probation (id, ref, held_at, held_by, cure_by, held_site, owner_site) VALUES ('prob-old-x', 'ref-old-x', 1, 'op', 2, '', '')`,
	} {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	wantNotOwner(t, "old org's display name", r.UpdateVendorDisplayName(ctx, "oldorg", "b"), "site_a")
	wantNotOwner(t, "old budget", r.UpsertTopicBudget(ctx, "old-anchor", 2, nil, "", "op-b"), "site_a")
	wantNotOwner(t, "old hold no site recorded", r.DecideProbation(ctx, "prob-old-x", registry.ProbationPurged, "op-b", ""), "site_a")
	if err := r.DecideProbation(ctx, "prob-old-b", registry.ProbationPurged, "op-b", ""); err != nil {
		t.Fatalf("site_b decides the old hold it made: %v", err)
	}
	if _, err := r.DB().ExecContext(ctx,
		`INSERT INTO topic_budgets (owner, granted, note, updated_at, updated_by, owner_site) VALUES ('anchor-x', 1, '', 1, '', 'site_a')`); !refusedHere(err) {
		t.Fatalf("site_b inserts a budget naming site_a as its owner: %v, want the owner-site refusal", err)
	}

	atHubSite(t, r, "site_a")
	if err := r.UpdateVendorDisplayName(ctx, "oldorg", "edited at the hub"); err != nil {
		t.Fatalf("the hub edits an org with no owner site: %v", err)
	}
	if err := r.UpsertTopicBudget(ctx, "old-anchor", 2, nil, "", "op-a"); err != nil {
		t.Fatalf("the hub sets a budget with no owner site: %v", err)
	}
}

// A slot's revoke at its owner site ends the budget of its anchor that the hub
// set: the end of an anchor's allowances takes authority away at any site
// (portal_end_budget), while site_b's own removal of that budget is refused.
func TestSlotRevokeEndsABudgetAnotherSiteSet(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // site_b's slot; the registry is at site_b
	atHubSite(t, r, "site_a")
	if err := r.UpsertTopicBudget(ctx, s.SlotID, 10, nil, "set at the hub", "op-a"); err != nil {
		t.Fatal(err)
	}
	atHubSite(t, r, "site_b")
	wantNotOwner(t, "budget removal", r.DeleteTopicBudget(ctx, s.SlotID), "site_a")
	if freed, err := r.RevokeAssignedSlot(ctx, s.SlotID); err != nil || !freed {
		t.Fatalf("site_b revokes its own slot, whose budget the hub set: freed %t, %v", freed, err)
	}
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT count(*) FROM topic_budgets WHERE owner = $1`, s.SlotID); err != nil {
		t.Fatal(err)
	}
	if n != 0 {
		t.Fatalf("the revoked anchor's budget is still there (%d rows)", n)
	}
}

// The hub's start fill (schema version 7) labels every synthetic org with no
// fidelity label as notional, another site's org included: the fill is the
// hub's, and the org's owner never runs it. Its write passes the owner guard,
// so the hub starts; any other label change of that org at the hub is refused.
func TestHubStartFillLabelsAnotherSitesSyntheticOrg(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	atHubSite(t, r, "site_b")
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "synb", DisplayName: "synb", Synthetic: true}); err != nil {
		t.Fatal(err)
	}
	atHubSite(t, r, "site_a")
	fills, err := r.RunStartFills(ctx)
	if err != nil {
		t.Fatalf("the hub's start fill with site_b's synthetic org: %v", err)
	}
	if fills.Labels != 1 {
		t.Fatalf("start fill labelled %d orgs, want 1", fills.Labels)
	}
	v, err := r.GetVendor(ctx, "synb")
	if err != nil {
		t.Fatal(err)
	}
	if v.LabelFidelity != "notional" || v.OwnerSite != "site_b" {
		t.Fatalf("site_b's synthetic org after the fill: fidelity %q, owner %q; want notional, site_b", v.LabelFidelity, v.OwnerSite)
	}
	wantNotOwner(t, "the hub's label edit of site_b's org", r.SetVendorLabels(ctx, "synb", registry.Labels{Fidelity: "real"}), "site_b")
	if _, err := r.DB().ExecContext(ctx, `UPDATE vendors SET label_fidelity = '' WHERE prefix = 'synb'`); !refusedHere(err) {
		t.Fatalf("the hub empties site_b's org's label: %v, want the owner-site refusal", err)
	}
}
