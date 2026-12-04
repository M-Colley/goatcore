package registry_test

// A probation hold is restrictive state, so two sites holding the same entity
// keep both holds (design island-mode-multi-writer.md §5.2, schema version 9): one
// open hold per entity per site, the entity on probation while any hold is
// open, and the pair in the resolution queue for the operator to close one
// with a record.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestASecondSitesHoldIsKept(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	const ref = "ident-p31"
	for _, site := range []string{"site_a", "site_b"} {
		registrytest.RecordSite(t, r.DB(), site)
		if err := r.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
		if err := r.HoldProbation(ctx, &registry.Probation{Ref: ref, Reason: "seen at " + site, HeldBy: "op-" + site}); err != nil {
			t.Fatalf("hold at %s: %v", site, err)
		}
	}
	// One open hold per entity per site: a second hold at site_b is refused.
	if err := r.HoldProbation(ctx, &registry.Probation{Ref: ref, HeldBy: "op-site_b"}); !errors.Is(err, registry.ErrProbationOpen) {
		t.Fatalf("second hold at site_b: %v, want ErrProbationOpen", err)
	}
	open, err := r.ListProbation(ctx, true)
	if err != nil {
		t.Fatal(err)
	}
	sites := map[string]bool{}
	for _, p := range open {
		if p.Ref == ref {
			sites[p.HeldSite] = true
		}
	}
	if !sites["site_a"] || !sites["site_b"] || len(sites) != 2 {
		t.Fatalf("open holds for %s by site = %v, want site_a and site_b", ref, sites)
	}
	q, err := r.ValueCollisions(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range q {
		if c.Kind == "invariant" && c.Table == "probation" && c.Value == ref {
			return
		}
	}
	t.Fatalf("two open holds for %s are not in the queue: %+v", ref, q)
}
