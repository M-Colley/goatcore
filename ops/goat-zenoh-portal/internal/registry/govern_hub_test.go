package registry_test

// Removing a governance admin is hub-only, with the last-admin count checked
// at the hub (design island-mode-multi-writer.md §5.2, schema version 8): two sites can no longer each remove one of an org's last two
// admins. An org left with no active admin anyway (rows from before the rule,
// a restore) is in the resolution queue for the operator.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func nominate(t *testing.T, r *registry.Registry, org, identity string) string {
	t.Helper()
	g := &registry.GovernAdmin{Org: org, IdentityID: identity, NominatedBy: "governor"}
	if err := r.NominateGovernAdmin(t.Context(), g); err != nil {
		t.Fatal(err)
	}
	return g.ID
}

func TestGovernAdminRemovalIsHubOnly(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	g1 := nominate(t, r, "org-hub", "11111111-1111-4111-8111-111111111111")
	g2 := nominate(t, r, "org-hub", "22222222-2222-4222-8222-222222222222")

	registrytest.RecordSite(t, r.DB(), "site_b")

	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.RemoveGovernAdmin(ctx, g1, "governor"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("removal at site_b: %v, want ErrNotOwnerSite", err)
	}
	if got, _ := r.GetGovernAdmin(ctx, g1); got.Status != registry.GovernAdminActive {
		t.Fatalf("site_b's refused removal changed the row: %+v", got)
	}

	registrytest.RecordSite(t, r.DB(), "site_a")

	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RemoveGovernAdmin(ctx, g1, "governor"); err != nil {
		t.Fatalf("removal at the hub: %v", err)
	}
	if err := r.RemoveGovernAdmin(ctx, g2, "governor"); !errors.Is(err, registry.ErrLastGovernAdmin) {
		t.Fatalf("removing the last admin at the hub: %v, want ErrLastGovernAdmin", err)
	}
}

func TestAnOrgWithNoActiveAdminIsInTheQueue(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	g := nominate(t, r, "org-empty", "33333333-3333-4333-8333-333333333333")
	// As a removal replicated from another site would leave it: no active admin.
	if _, err := r.DB().ExecContext(ctx, `UPDATE govern_admins SET status = 'removed' WHERE id = $1`, g); err != nil {
		t.Fatal(err)
	}
	q, err := r.ValueCollisions(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range q {
		if c.Table == "govern_admins" && c.Value == "org-empty" && c.Kind == "invariant" {
			return
		}
	}
	t.Fatalf("an org with no active govern admin is not in the queue: %+v", q)
}
