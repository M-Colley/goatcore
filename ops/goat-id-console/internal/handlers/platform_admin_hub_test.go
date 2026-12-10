package handlers

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

var (
	d10Hub      = siteid.Identity{Site: "site_a", Hub: "site_a"}
	d10AwaySite = siteid.Identity{Site: "site_b", Hub: "site_a"}
)

const d10Refusal = "a platform admin is made only at the goatnet's hub (site_a)"

func isD10(err error) bool { return err != nil && strings.Contains(err.Error(), d10Refusal) }

// ADR 1205 D10 at the console: away from the hub a group change that adds the
// platform tier is refused naming the hub, whoever asks and whatever their
// tier; nothing reaches Kratos. Removing it is not refused for D10. The hub's
// console and a single-site console are unchanged.
func TestPlatformAdminGrantIsRefusedAwayFromTheHub(t *testing.T) {
	req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/users/id-2/groups", nil)
	pa := Actor{Email: "admin@example.org", IdentityID: "id-9", Groups: []string{"PLATFORM-ADMIN"}}
	for _, grant := range [][]string{{"PLATFORM-ADMIN"}, {"ADMINS"}, {"IAM-ADMIN", "PLATFORM-ADMIN"}} {
		kc, read := fakeKratos(t, "id-2", "new@example.org", "Robin", nil, "active")
		srv := newUsersAPITestServer(t, kc)
		srv.Cfg.Site = d10AwaySite
		_, err := srv.applyGroupChange(httptest.NewRecorder(), req, tenantIdPKey, "id-2", grant, pa, groupChangeOpts{enforceStepUp: true})
		var gce *groupChangeError
		if !errors.As(err, &gce) || gce.status != http.StatusForbidden || !isD10(err) {
			t.Fatalf("grant of %v away from the hub: err=%v, want 403 naming the hub", grant, err)
		}
		if groups, _ := read(); adminTierRank(groups) >= platformTier {
			t.Fatalf("grant of %v landed in Kratos away from the hub: %v", grant, groups)
		}
	}
	// A service key is refused too (here by its own rule first, and D10
	// would refuse it otherwise).
	kc, _ := fakeKratos(t, "id-2", "new@example.org", "Robin", nil, "active")
	srv := newUsersAPITestServer(t, kc)
	srv.Cfg.Site = d10AwaySite
	if msg := srv.platformGrantAwayFromHub(); !strings.Contains(msg, d10Refusal) || !strings.Contains(msg, "site_b") {
		t.Fatalf("refusal = %q; want it to name the hub and this site", msg)
	}
	// IAM-ADMIN, the highest tier away from the hub, is not refused for D10.
	_, err := srv.applyGroupChange(httptest.NewRecorder(), req, tenantIdPKey, "id-2", []string{"IAM-ADMIN"}, pa, groupChangeOpts{enforceStepUp: true})
	if isD10(err) {
		t.Fatalf("IAM-ADMIN away from the hub refused for D10: %v", err)
	}
	// Removing the platform tier is a revocation: not refused for D10.
	kc, _ = fakeKratos(t, "id-2", "old@example.org", "Sam", []string{"PLATFORM-ADMIN"}, "active")
	srv = newUsersAPITestServer(t, kc)
	srv.Cfg.Site = d10AwaySite
	_, err = srv.applyGroupChange(httptest.NewRecorder(), req, tenantIdPKey, "id-2", nil, pa, groupChangeOpts{enforceStepUp: true})
	if isD10(err) {
		t.Fatalf("removal away from the hub refused for D10: %v", err)
	}
	// At the hub, and on a single-site console, D10 refuses nothing.
	for name, site := range map[string]siteid.Identity{"hub": d10Hub, "single site": {}} {
		kc, _ = fakeKratos(t, "id-2", "new@example.org", "Robin", nil, "active")
		srv = newUsersAPITestServer(t, kc)
		srv.Cfg.Site = site
		_, err = srv.applyGroupChange(httptest.NewRecorder(), req, tenantIdPKey, "id-2", []string{"PLATFORM-ADMIN"}, pa, groupChangeOpts{enforceStepUp: true})
		if isD10(err) {
			t.Fatalf("%s: grant refused for D10: %v", name, err)
		}
	}
}

// Away from the hub nobody puts a platform-tier mint into the queue: not a
// platform admin's approval, not a sponsor's vouch, not a service key. An
// IAM-ADMIN proposal is not refused for D10, and taking a proposal out of
// the queue never is.
func TestPlatformTierApprovalIsRefusedAwayFromTheHub(t *testing.T) {
	kc, _ := fakeKratos(t, "id-2", "new@example.org", "Robin", nil, "active")
	srv := newUsersAPITestServer(t, kc)
	mk := func(groups string) *onboardstore.Proposal {
		return &onboardstore.Proposal{Complete: true, ManifestJSON: `{"ory_site":{"groups":[` + groups + `]}}`}
	}
	platform, iam := mk(`"PLATFORM-ADMIN"`), mk(`"IAM-ADMIN"`)
	base := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/onboarding/x/approve", nil)
	as := map[string]*http.Request{
		"platform admin": base.WithContext(context.WithValue(base.Context(), ctxKeyActor, Actor{Email: "pa@example.org", Groups: []string{"PLATFORM-ADMIN"}})),
		"sponsor": base.WithContext(context.WithValue(context.WithValue(base.Context(), ctxKeyActor, Actor{Email: "sp@example.org"}),
			ctxKeySponsor, &sponsorSession{Email: "sp@example.org"})),
		"service key": base.WithContext(context.WithValue(base.Context(), ctxKeyOnboardPrincipal, onboardPrincipal{IsOperator: true, Handle: "onboard-runner"})),
	}
	for who, r := range as {
		srv.Cfg.Site = d10AwaySite
		if derr, _ := srv.grantCeilingVr6w(r, platform, nil, true); derr == nil || !strings.Contains(derr.msg, d10Refusal) {
			t.Errorf("%s queues a platform-tier mint away from the hub: %v; want the D10 refusal", who, derr)
		}
		if derr, _ := srv.grantCeilingVr6w(r, platform, nil, false); derr != nil && strings.Contains(derr.msg, d10Refusal) {
			t.Errorf("%s: an action that does not enter the queue refused for D10", who)
		}
		if derr, _ := srv.grantCeilingVr6w(r, iam, nil, true); derr != nil && strings.Contains(derr.msg, d10Refusal) {
			t.Errorf("%s: an IAM-ADMIN proposal refused for D10", who)
		}
		srv.Cfg.Site = d10Hub
		if derr, _ := srv.grantCeilingVr6w(r, platform, nil, true); derr != nil && strings.Contains(derr.msg, d10Refusal) {
			t.Errorf("%s at the hub refused for D10", who)
		}
	}
}

// d10Body is the part of the D10 refusal a rendered page or a JSON error
// carries whatever it escapes.
const d10Body = "a platform admin is made only at the goatnet"

// d10Sites are the consoles D10 leaves alone: the hub's and a single-site one.
var d10Sites = map[string]siteid.Identity{"hub": d10Hub, "single site": {}}

// ADR 1205 D10 at user create: away from the hub a new identity with the
// platform tier is refused naming the hub, before Kratos is asked; at the hub
// and on a single-site console D10 refuses nothing.
func TestPlatformAdminUserCreateIsRefusedAwayFromTheHub(t *testing.T) {
	create := func(site siteid.Identity) (int, string, *tcKratos) {
		s, rt := tcServer(t)
		s.Cfg.Site = site
		// Every write class open: D10 refuses even then, while a closed class
		// would refuse the route first (write_classes.go).
		s.Cfg.WriteClasses = siteid.OpenClasses(1, 2, 3, 4, 5)
		rec := tcPost(t, s, tcAsPA, "/users/new?idp=tenant", url.Values{
			"email": {"new@example.org"}, "name": {"Robin"}, "groups": {"PLATFORM-ADMIN"}})
		return rec.Code, rec.Body.String(), rt
	}
	code, body, rt := create(d10AwaySite)
	if code != http.StatusForbidden || !strings.Contains(body, d10Body) {
		t.Fatalf("user create with PLATFORM-ADMIN away from the hub: %d %q, want 403 naming the hub", code, body)
	}
	if len(rt.ids) != 4 {
		t.Fatalf("an identity reached Kratos away from the hub: %d identities", len(rt.ids))
	}
	for name, site := range d10Sites {
		if _, body, _ := create(site); strings.Contains(body, d10Body) {
			t.Fatalf("%s: user create with PLATFORM-ADMIN refused for D10: %q", name, body)
		}
	}
}

// ADR 1205 D10 at the browser invite form: away from the hub an invite whose
// preset groups hold the platform tier is refused naming the hub; at the hub
// and on a single-site console D10 refuses nothing.
func TestPlatformAdminInviteFormIsRefusedAwayFromTheHub(t *testing.T) {
	mint := func(site siteid.Identity) (int, string) {
		s, _ := tcServer(t)
		s.Cfg.Site = site
		// Every write class open: D10 refuses even then, while a closed class
		// would refuse the route first (write_classes.go).
		s.Cfg.WriteClasses = siteid.OpenClasses(1, 2, 3, 4, 5)
		rec := tcPost(t, s, tcAsPA, "/invites?idp=tenant", url.Values{
			"preset_groups": {"PLATFORM-ADMIN"}, "ttl_hours": {"24"}})
		return rec.Code, rec.Body.String()
	}
	if code, body := mint(d10AwaySite); code != http.StatusForbidden || !strings.Contains(body, d10Body) {
		t.Fatalf("invite form at PLATFORM-ADMIN away from the hub: %d %q, want 403 naming the hub", code, body)
	}
	for name, site := range d10Sites {
		if _, body := mint(site); strings.Contains(body, d10Body) {
			t.Fatalf("%s: invite form at PLATFORM-ADMIN refused for D10: %q", name, body)
		}
	}
}

// ADR 1205 D10 at the machine invite door: an operator key is refused the
// platform tier everywhere by its own rule (GHSA-7788), so the principal here
// is a participant whose sponsorship reaches the platform tier. Away from the
// hub its platform-tier invite is refused naming the hub; at the hub and on a
// single-site console it is minted.
func TestPlatformAdminAPIInviteIsRefusedAwayFromTheHub(t *testing.T) {
	mint := func(site siteid.Identity) *httptest.ResponseRecorder {
		s, _ := tcServer(t)
		s.Cfg.Site = site
		req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/api/onboard/invite",
			strings.NewReader(`{"env":"zagros","tier":"platform-admin","ttl_hours":24}`))
		req.Header.Set("Content-Type", "application/json")
		req = req.WithContext(context.WithValue(req.Context(), ctxKeyOnboardPrincipal,
			onboardPrincipal{Handle: "partner-sponsor", MaxTier: "platform-admin"}))
		rec := httptest.NewRecorder()
		s.apiMintInvite(rec, req)
		return rec
	}
	if rec := mint(d10AwaySite); rec.Code != http.StatusForbidden || !strings.Contains(rec.Body.String(), d10Body) {
		t.Fatalf("API invite at platform-admin away from the hub: %d %q, want 403 naming the hub", rec.Code, rec.Body.String())
	}
	for name, site := range d10Sites {
		if rec := mint(site); rec.Code != http.StatusCreated || strings.Contains(rec.Body.String(), d10Body) {
			t.Fatalf("%s: API invite at platform-admin: %d %q, want 201", name, rec.Code, rec.Body.String())
		}
	}
}
