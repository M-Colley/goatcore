package api

// At a site that does not own a pod's slot, the pod's registration answers
// 409 not_owner_site, naming the owner, and so does a generation request whose
// rendering does not have the stored hash; a request whose rendering has it is
// served the stored number (inventory rows P47, P48). The pod's slot is in
// site_a's range.

import (
	"net/http"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/carriage"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestCarriage_PodAnswersNotOwnerSiteAwayFromItsSlotsOwner(t *testing.T) {
	// A database of its own, as the installer's record is the database's:
	// the installer records the hub, site_a, before the registry opens.
	dsn := registrytest.DSN(t)
	registrytest.InstallHub(t, dsn, "site_a", "0123456789abcdef0123456789abcdef", "")
	r0, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r0.DB(), "site_a")
	_ = r0.Close()
	f := newCarriageFixtureAt(t, dsn)
	ctx := t.Context()
	at := func(site string) {
		t.Helper()
		registrytest.RecordSite(t, f.reg.DB(), site)
		if err := f.reg.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
		if err := f.reg.SetHub(ctx, "site_a"); err != nil {
			t.Fatal(err)
		}
	}

	at("site_a")
	ranges, err := registry.ParseSlotRanges("site_a:0-7,site_b:8-15")
	if err != nil {
		t.Fatal(err)
	}
	if err := f.reg.ApplySlotRanges(ctx, ranges, "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	pod, podKey, _ := f.enroll("pod-1", "alice", nil)
	authority := []map[string]any{{"identity": "us-dod:1234567890", "cert_cn": "lead-a"}}
	f.registerPod(pod, "org-a", authority)
	if g := f.generation(pod, podKey); g.Generation != 1 {
		t.Fatalf("first generation at site_a = %d", g.Generation)
	}

	at("site_b")
	code, _, raw := f.call("POST", "/api/carriage/pods", carriageOpKey,
		map[string]any{"pod_slot": pod, "org": "org-a", "local_authority": []map[string]any{{"identity": "us-dod:1234567890", "cert_cn": "lead-b"}}})
	if code != http.StatusConflict || !strings.Contains(string(raw), "not_owner_site") || !strings.Contains(string(raw), "site site_a") {
		t.Fatalf("re-registration at site_b: %d %s, want 409 not_owner_site naming site_a", code, raw)
	}
	if g := f.generation(pod, podKey); g.Generation != 1 {
		t.Fatalf("the unchanged rendering at site_b = generation %d, want the stored 1", g.Generation)
	}

	// The owner's newer generation reaches site_b, with a hash site_b's
	// rendering does not have: replication applies it, so no trigger fires.
	tx, err := f.reg.DB().BeginTxx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `UPDATE carriage_pods SET generation = 2, content_hash = 'from-site-a' WHERE pod_slot = $1`, pod); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	code, _, raw = f.call("GET", "/api/carriage/pods/"+pod+"/generation", podKey, nil)
	if code != http.StatusConflict || !strings.Contains(string(raw), "not_owner_site") {
		t.Fatalf("a rendering without the stored hash at site_b: %d %s, want 409 not_owner_site", code, raw)
	}

	at("site_a")
	if g := f.generation(pod, podKey); g.Generation != 3 {
		t.Fatalf("site_a's rendering after its generation 2 = generation %d, want 3", g.Generation)
	}

	// A waiting pod change names the site that decides it.
	dev, _, _ := f.enroll("bob-dev", "bob", nil)
	res := f.mustCall(http.StatusOK, "POST", "/api/carriage/pods/"+pod+"/ledger", podKey,
		f.podIdentity(pod).upload(t, carriage.LedgerEntry{Seq: 1, Action: "allow", RuleID: "lr_a", SourceSlot: dev, Until: days(1)}))
	lid := res["entries"].([]any)[0].(map[string]any)["local_rule_id"].(string)
	at("site_b")
	code, m, raw := f.call("POST", "/api/carriage/local-rules/"+lid+"/lapse", f.alice, nil)
	detail, _ := m["detail"].(string)
	if code != http.StatusConflict || codeOf(m) != "not_owner_site" ||
		!strings.Contains(detail, "must record its decision") || !strings.Contains(detail, "make this change at site site_a") {
		t.Fatalf("a decision on a pod change at site_b: %d %s, want 409 not_owner_site naming site_a", code, raw)
	}
}
