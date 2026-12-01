package handlers

import (
	"context"
	"net/http"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/permissions"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/store"
)

// siteServer is newOnboardTestServer for one site of a goatnet, on a database
// shared with the other site's server.
func siteServer(t *testing.T, dsn string, site siteid.Identity) *Server {
	t.Helper()
	ob, err := onboardstore.Open(dsn, onboardstore.WithSite(site))
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	t.Cleanup(func() { _ = ob.Close() })
	cfg := &config.Config{
		DevBypassAuth:          true,
		NotifyGoatnet:          "zagros",
		OnboardOperatorAPIKeys: map[string]string{"runner-key": "onboard-runner"},
		IdPs:                   map[string]config.IdP{"tenant": {Key: "tenant", Label: "Tenant"}},
		IdPOrder:               []string{"tenant"},
		DefaultIdP:             "tenant",
		Site:                   site,
	}
	perms := &permissions.Matrix{
		SchemaVersion: 1,
		Groups: []permissions.Group{
			{Name: "ADMINS", Grants: []permissions.Grant{{Service: "id-admin-console", Access: "admin"}}},
		},
	}
	srv, err := NewServer(cfg, nil, nil, store.NewMemory(), audit.NewStderrEmitter(50), perms, ob)
	if err != nil {
		t.Fatalf("NewServer: %v", err)
	}
	return srv
}

// A runner at each site asks its own console to claim the one approved
// proposal. The console at the owner site answers 200; the other answers 409
// not_owner, which the runner already reads as a lost claim.
func TestClaimAPIRefusesNonOwnerSite(t *testing.T) {
	dsn := pgtest.DSN(t)
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})

	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "shared", Email: "shared@example.org",
		ManifestJSON: "{}", Status: onboardstore.ProposalApproved}
	if err := a.Onboard.CreateProposal(context.Background(), p); err != nil {
		t.Fatal(err)
	}

	refused := postMachine(t, b.Routes(), "/api/onboard/proposals/"+p.ID+"/claim", nil)
	if refused.code != http.StatusConflict || !strings.Contains(refused.body, `"not_owner"`) || !strings.Contains(refused.body, "site_a") {
		t.Fatalf("claim at site_b = %d %s; want 409 not_owner naming site_a", refused.code, refused.body)
	}
	won := postMachine(t, a.Routes(), "/api/onboard/proposals/"+p.ID+"/claim", nil)
	if won.code != http.StatusOK {
		t.Fatalf("claim at site_a = %d %s; want 200", won.code, won.body)
	}
}
