package api_test

// At a site that does not own the record, an org's display name, sponsorship
// and labels (inventory rows P3-P5), a topic budget's set and removal (P17)
// and a probation hold's decision (P32) answer 409 not_owner_site, naming the
// owner; at the owner they go through (registry schema version 17). The hub
// is site_a, recorded as the installer records it; every record here is made
// at site_a.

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

func TestOwnedRecordEditsAnswerNotOwnerSite(t *testing.T) {
	ts, reg := newMachineServer(t)
	ctx := t.Context()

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
	if err := reg.CreateVendor(ctx, &registry.Vendor{Prefix: "orga", DisplayName: "orga"}); err != nil {
		t.Fatal(err)
	}
	if err := reg.UpdateVendorSponsorship(ctx, "orga", true, "browse", ""); err != nil {
		t.Fatal(err)
	}
	if err := reg.UpsertTopicBudget(ctx, "anchor-1", 10, nil, "seeded", "op-a"); err != nil {
		t.Fatal(err)
	}
	hold := &registry.Probation{Ref: "ref-1", Reason: "test", HeldBy: "op-a"}
	if err := reg.HoldProbation(ctx, hold); err != nil {
		t.Fatal(err)
	}

	c := ts.Client()
	type call struct {
		what, method, path string
		body               any
	}
	calls := []call{
		{"display name", "PATCH", "/api/orgs/orga", map[string]any{"display_name": "edited"}},
		{"sponsorship", "POST", "/api/orgs/orga/sponsorship", map[string]any{"authorized": false}},
		{"labels", "PUT", "/api/orgs/orga/labels", map[string]any{"fidelity": "notional"}},
		{"budget set", "PUT", "/api/budget-grants/anchor-1", map[string]any{"granted": 30}},
		{"probation decision", "POST", "/api/access/probation/" + hold.ID + "/decide", map[string]any{"disposition": "repaired"}},
		{"budget removal", "DELETE", "/api/budget-grants/anchor-1", nil},
	}
	do := func(k call, want int, wantBody string) {
		t.Helper()
		resp := doJSON(t, c, k.method, ts.URL+k.path, "dev-operator-key", k.body)
		if body := mustReadBody(t, resp); resp.StatusCode != want || !strings.Contains(body, wantBody) {
			t.Fatalf("%s: %d %s, want %d %s", k.what, resp.StatusCode, body, want, wantBody)
		}
	}

	at("site_b")
	for _, k := range calls {
		do(k, http.StatusConflict, "not_owner_site")
	}
	at("site_a")
	for _, k := range calls {
		do(k, http.StatusOK, "")
	}
}

// An access request is decided at the site that received it; elsewhere the
// refusal names that site.
func TestAccessRequestDecisionNamesTheOwnerSite(t *testing.T) {
	ts, reg := newMachineServer(t)
	ctx := t.Context()
	at := func(site string) {
		t.Helper()
		registrytest.RecordSite(t, reg.DB(), site)
		if err := reg.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
	}
	at("site_a")
	if err := reg.CreateVendor(ctx, &registry.Vendor{Prefix: "orga", DisplayName: "orga"}); err != nil {
		t.Fatal(err)
	}
	c := ts.Client()
	resp := doJSON(t, c, "POST", ts.URL+"/api/access/requests", "dev-operator-key",
		map[string]any{"producer": "orga", "grantee_kind": "org", "grantee_id": "acme"})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("create request: %d %s", resp.StatusCode, mustReadBody(t, resp))
	}
	id, _ := mustReadJSON(t, resp)["id"].(string)

	at("site_b")
	for _, action := range []string{"approve", "decline"} {
		resp := doJSON(t, c, "POST", ts.URL+"/api/access/requests/"+id+"/"+action, "dev-operator-key", map[string]any{})
		body := mustReadBody(t, resp)
		if resp.StatusCode != http.StatusConflict || !strings.Contains(body, "not_owner_site") ||
			!strings.Contains(body, "must record its decision") || !strings.Contains(body, "belongs to site site_a") {
			t.Errorf("%s at site_b: %d %s, want 409 not_owner_site naming site_a", action, resp.StatusCode, body)
		}
	}
}
