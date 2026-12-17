package handlers

import (
	"context"
	"net/http"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/permissions"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/store"
)

// siteServer is newOnboardTestServer for one site of a goatnet, on a database
// shared with the other site's server. Every write class is open, so a test
// of the owner rule meets the owner rule and not the write-class gate.
func siteServer(t *testing.T, dsn string, site siteid.Identity) *Server {
	t.Helper()
	return siteServerWithClasses(t, dsn, site, siteid.OpenClasses(1, 2, 3, 4, 5))
}

// siteServerWithClasses is siteServer with a chosen set of open write classes.
func siteServerWithClasses(t *testing.T, dsn string, site siteid.Identity, classes siteid.WriteClasses) *Server {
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
		WriteClasses:           classes,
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

// Decisions and runner results are written at the owner site. The console at
// any other site answers 409 not_owner and leaves the proposal as it was.
func TestDecisionAndResultAPIsRefuseNonOwnerSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})

	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "decided", Email: "decided@example.org",
		ManifestJSON: "{}", Status: onboardstore.ProposalProposed}
	if err := a.Onboard.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	for _, action := range []string{"sponsor-approve", "sponsor-reject", "approve", "reject"} {
		got := postMachine(t, b.Routes(), "/api/onboard/proposals/"+p.ID+"/"+action, map[string]any{})
		if got.code != http.StatusConflict || !strings.Contains(got.body, `"not_owner"`) ||
			!strings.Contains(got.body, `"use_owning_site"`) ||
			!strings.Contains(got.body, "Open the request at the owning site and record the decision there.") {
			t.Fatalf("%s at site_b = %d %s; want 409 not_owner with recovery", action, got.code, got.body)
		}
	}
	form := url.Values{"csrf": {b.csrfNonce}}
	web := postForm(t, b, "/onboarding/"+p.ID+"/approve", form)
	if web.Code != http.StatusConflict ||
		!strings.Contains(web.Body.String(), "The site that owns this request must record its decision.") ||
		!strings.Contains(web.Body.String(), "Open the request at the owning site and record the decision there.") ||
		!strings.Contains(web.Body.String(), "<code>not_owner</code>") {
		t.Fatalf("browser approve at site_b = %d %s; want the same owner recovery", web.Code, web.Body.String())
	}
	if got, err := a.Onboard.GetProposal(ctx, p.ID); err != nil || got.Status != onboardstore.ProposalProposed {
		t.Fatalf("proposal after the refused decisions = %+v, %v; want still proposed", got, err)
	}
	// The owner rejects it: a reject needs nothing but the status.
	if got := postMachine(t, a.Routes(), "/api/onboard/proposals/"+p.ID+"/reject", map[string]any{}); got.code != http.StatusOK {
		t.Fatalf("reject at the owner = %d %s; want 200", got.code, got.body)
	}

	// A proposal site_a's runner claimed: site_b's console refuses its result.
	q := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "minted", Email: "minted@example.org",
		ManifestJSON: "{}", Status: onboardstore.ProposalOnboarding}
	if err := a.Onboard.CreateProposal(ctx, q); err != nil {
		t.Fatal(err)
	}
	res := postMachine(t, b.Routes(), "/api/onboard/proposals/"+q.ID+"/result", map[string]any{"status": "failed", "error": "x"})
	if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
		t.Fatalf("result at site_b = %d %s; want 409 not_owner", res.code, res.body)
	}
	if res := postMachine(t, a.Routes(), "/api/onboard/proposals/"+q.ID+"/result", map[string]any{"status": "failed", "error": "x"}); res.code != http.StatusOK {
		t.Fatalf("result at the owner = %d %s; want 200", res.code, res.body)
	}
}

// The welcome-resend page stores a supplied key on the proposal. At a site
// that does not own the proposal it answers 409 and stores nothing.
func TestWelcomeResendRefusesNonOwnerSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})
	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "welcomed", Email: "welcomed@example.org",
		ManifestJSON: "{}", Status: onboardstore.ProposalOnboarded}
	if err := a.Onboard.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}

	form := url.Values{"csrf": {b.csrfNonce}, "setup_key": {"NEW-DEVICE-KEY"}}
	w := postForm(t, b, "/onboarding/"+p.ID+"/welcome/resend", form)
	if w.Code != http.StatusConflict || !strings.Contains(w.Body.String(), "another site owns this proposal") {
		t.Fatalf("resend with a new key at site_b = %d %s; want 409 naming the owner rule", w.Code, w.Body.String())
	}
	got, err := a.Onboard.GetProposal(ctx, p.ID)
	if err != nil || got.SetupKey != "" {
		t.Fatalf("proposal after the refused resend = %+v, %v; want no setup key stored", got, err)
	}
}

// A runner reports an action's result to its own console. The console at a
// site that does not own the action answers 409 not_owner for both kinds of
// action, and the action stays claimed for the owner's runner.
func TestActionResultAPIRefusesNonOwnerSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})

	// A key reissue for a proposal site_b owns, claimed by site_b's runner.
	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "reissued", Email: "reissued@example.org",
		ManifestJSON: "{}", Status: onboardstore.ProposalOnboarded}
	if err := b.Onboard.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	reissue, err := b.Onboard.EnqueueAction(ctx, p.ID, onboardstore.ActionReissueHandset, "admin@example.org")
	if err != nil {
		t.Fatal(err)
	}
	token := claimMachineAction(t, b.Routes(), reissue.ID)
	body := map[string]any{"status": "done", "claim_token": token, "handset_key": "NEW-HANDSET"}
	res := postMachine(t, a.Routes(), "/api/onboard/actions/"+reissue.ID+"/result", body)
	if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
		t.Fatalf("reissue result at site_a = %d %s; want 409 not_owner", res.code, res.body)
	}
	if got, err := b.Onboard.GetAction(ctx, reissue.ID); err != nil || got.Status != onboardstore.ActionClaimed {
		t.Fatalf("reissue action after the refused result = %+v, %v; want still claimed", got, err)
	}
	if got, err := b.Onboard.GetProposal(ctx, p.ID); err != nil || got.HandsetKey != "" {
		t.Fatalf("proposal after the refused result = %+v, %v; want no handset key", got, err)
	}
	if res := postMachine(t, b.Routes(), "/api/onboard/actions/"+reissue.ID+"/result", body); res.code != http.StatusOK {
		t.Fatalf("reissue result at the owner = %d %s; want 200", res.code, res.body)
	}

	// A hold release queued and claimed at site_b.
	entered := time.Date(2026, time.October, 21, 12, 0, 0, 0, time.UTC)
	params := `{"site":"zagros","peer_id":"peer-1","hold_entered_at":"` + entered.Format(time.RFC3339) + `"}`
	release, err := b.Onboard.EnqueueHoldAction(ctx, "zagros", "peer-1", entered, "handle", "admin@example.org", params)
	if err != nil {
		t.Fatal(err)
	}
	token = claimMachineAction(t, b.Routes(), release.ID)
	body = map[string]any{"status": "done", "claim_token": token,
		"release": map[string]any{"outcome": "released", "audit_outcome": "recorded"}}
	res = postMachine(t, a.Routes(), "/api/onboard/actions/"+release.ID+"/result", body)
	if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
		t.Fatalf("release result at site_a = %d %s; want 409 not_owner", res.code, res.body)
	}
	if res := postMachine(t, b.Routes(), "/api/onboard/actions/"+release.ID+"/result", body); res.code != http.StatusOK {
		t.Fatalf("release result at the owner = %d %s; want 200", res.code, res.body)
	}
}
