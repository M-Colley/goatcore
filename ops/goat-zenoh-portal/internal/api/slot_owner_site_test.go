package api_test

// At a site that does not own a slot, the slot's lifecycle route and a
// machine affiliation repair answer 409 not_owner_site; at the owner and at
// the hub they go through (registry schema version 12; gate row I6, inventory
// rows P13 and P16). The hub is site_a, recorded as the installer records it;
// site_a's range holds slot 0 and site_b's slots 1 and 2.

import (
	"net/http"
	"net/url"
	"os"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestSlotOwnerRefusalsAnswerNotOwnerSite(t *testing.T) {
	ts, reg := newMachineServer(t)
	ctx := t.Context()

	// The server's own database, to record the hub in as the installer does.
	var db string
	if err := reg.DB().GetContext(ctx, &db, `SELECT current_database()`); err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(os.Getenv(pgtest.EnvDSN))
	if err != nil {
		t.Fatal(err)
	}
	u.Path = "/" + db
	registrytest.InstallHub(t, u.String(), "site_a", "0123456789abcdef0123456789abcdef", "")

	at := func(site string) {
		t.Helper()
		registrytest.RecordSite(t, reg.DB(), site)
		if err := reg.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
		if err := reg.SetHub(ctx, "site_a"); err != nil {
			t.Fatal(err)
		}
	}
	at("site_a")
	ranges, err := registry.ParseSlotRanges("site_a:0-0,site_b:1-2")
	if err != nil {
		t.Fatal(err)
	}
	if err := reg.ApplySlotRanges(ctx, ranges, "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := reg.SetMachineGrant(ctx, "fixture-custodian", 3, "Unit Alpha", "", "fixture-op"); err != nil {
		t.Fatal(err)
	}
	var anchorB string
	if err := reg.DB().GetContext(ctx, &anchorB, `SELECT slot_id FROM slots WHERE idx = 1`); err != nil {
		t.Fatal(err)
	}
	c := ts.Client()
	lifecycle := func(want int, wantBody string) {
		t.Helper()
		resp := doJSON(t, c, "PUT", ts.URL+"/api/slots/"+anchorB+"/lifecycle", "dev-operator-key", map[string]any{"class": "test"})
		if body := mustReadBody(t, resp); resp.StatusCode != want || !strings.Contains(body, wantBody) {
			t.Fatalf("lifecycle of site_b's slot: %d %s, want %d %s", resp.StatusCode, body, want, wantBody)
		}
	}
	repairURL := ts.URL + "/api/machines/affiliation/repair"
	repair := func(want int, wantBody string) {
		t.Helper()
		payload := map[string]any{"from": []string{"Unit Alpha"}, "to": "unit-alpha", "reason": "Owner verified same organization"}
		preview := doJSON(t, c, "POST", repairURL, "dev-operator-key", payload)
		if preview.StatusCode != http.StatusOK {
			t.Fatalf("preview: %d %s", preview.StatusCode, mustReadBody(t, preview))
		}
		p := mustReadJSON(t, preview)
		payload["apply"], payload["expected_revision"] = true, p["revision"]
		resp := doJSON(t, c, "POST", repairURL, "dev-operator-key", payload)
		if body := mustReadBody(t, resp); resp.StatusCode != want || !strings.Contains(body, wantBody) {
			t.Fatalf("affiliation repair: %d %s, want %d %s", resp.StatusCode, body, want, wantBody)
		}
	}

	// site_a, the hub, does not own site_b's slot.
	lifecycle(http.StatusConflict, "not_owner_site")
	// site_b owns it, and is not the hub.
	at("site_b")
	lifecycle(http.StatusOK, "lifecycle_class")
	repair(http.StatusConflict, "not_owner_site")
	// The hub repairs.
	at("site_a")
	repair(http.StatusOK, "applied")
}
