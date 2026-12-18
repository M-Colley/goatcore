package handlers

// A key under onboard-runner, onboard-runner-<anything> or a configured
// service handle is a service key to the machine realm: no live owner check
// and no per-person tier ceiling (isServiceKeyHandle). So no person is filed
// under such a handle, no door issues a person's key under one, and a
// machine request under one is refused while this console has an issued key
// active under it.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

func operatorKeyRowCount(t *testing.T, s *Server) int {
	t.Helper()
	rows, err := s.Onboard.ListOperatorKeys(context.Background(), "")
	if err != nil {
		t.Fatal(err)
	}
	return len(rows)
}

// The operator door: a request that names the person by address resolves to
// the roster handle, and that handle is the one checked.
func TestOperatorKeyAPI_refusesEmailAliasOfServiceShapedHandle(t *testing.T) {
	s := newOnboardTestServer(t)
	s.Cfg.ServiceOperatorHandles = []string{"e2e-operator"}
	h := s.Routes()
	seedRosterPerson(t, s, "onboard-runner-person", "pat@example.test")
	seedRosterPerson(t, s, "Onboard-Runner-Upper", "uma@example.test")
	seedRosterPerson(t, s, "e2e-operator", "eve@example.test")
	for _, body := range []string{
		`{"handle":"pat@example.test","env":"zagros"}`,
		`{"handle":"onboard-runner-person","env":"zagros"}`,
		`{"handle":"uma@example.test","env":"zagros"}`,
		`{"handle":"Onboard-Runner-Upper","env":"zagros"}`,
		`{"handle":"eve@example.test","env":"zagros"}`,
	} {
		w := machineReq(t, h, "runner-key", "POST", "/api/onboard/operator-keys", body)
		if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "reserved_handle") {
			t.Errorf("request %s = %d %s, want 400 reserved_handle", body, w.Code, w.Body.String())
		}
	}
	if n := operatorKeyRowCount(t, s); n != 0 {
		t.Fatalf("refused requests left %d operator key rows", n)
	}
	if _, _, err := s.operatorKeyRosterPerson(context.Background(), "pat@example.test", ""); !errors.Is(err, errReservedOperatorHandle) {
		t.Fatalf("operatorKeyRosterPerson by address: %v, want errReservedOperatorHandle", err)
	}
	// A person whose handle only resembles the runner's still gets a request.
	seedRosterPerson(t, s, "onboard-runnerx", "rex@example.test")
	if w := machineReq(t, h, "runner-key", "POST", "/api/onboard/operator-keys",
		`{"handle":"rex@example.test","env":"zagros"}`); w.Code != http.StatusOK {
		t.Fatalf("request for onboard-runnerx = %d %s", w.Code, w.Body.String())
	}
}

// The participant self door files under the caller's roster handle.
func TestOperatorKeyAPI_selfDoorRefusesServiceShapedRosterHandle(t *testing.T) {
	s := newOnboardTestServer(t)
	portalURL, rt := fakeSponsorPortal(t, nil, nil)
	rt.keys["pat-key"] = portalWhoami{
		Org: "00440044", Alias: "pat-operator",
		SponsorAuthorized: true, SponsorMaxTier: "platform-admin", SponsorEmail: "pat@example.org",
	}
	s.Cfg.PortalInternalURL = portalURL
	seedPlatformAdminPerson(t, s, "onboard-runner-person", "pat@example.org")
	w := machineReq(t, s.Routes(), "pat-key", "POST", "/api/onboard/operator-keys", `{"reason":"admin CLI use"}`)
	if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "reserved_handle") {
		t.Fatalf("self request under a runner-shaped handle = %d %s, want 400 reserved_handle", w.Code, w.Body.String())
	}
	if n := operatorKeyRowCount(t, s); n != 0 {
		t.Fatalf("refused self request left %d operator key rows", n)
	}
}

// The browser self door files under the signed-in person's roster handle.
func TestOperatorKeyPage_selfRequestRefusesServiceShapedRosterHandle(t *testing.T) {
	const id = "0b1f0000-0000-4000-8000-0000000003c1"
	forgetIdentity(id)
	kc, _ := fakeKratosMulti(t,
		fakeIdent{id: id, email: "pat@example.test", name: "Pat", state: "active", groups: []string{"PLATFORM-ADMIN"}})
	s := newUsersAPITestServer(t, kc)
	s.Cfg.LiveIdentityCheck = true
	s.Cfg.NotifyGoatnet = "zagros"
	seedRosterPerson(t, s, "onboard-runner-person", "pat@example.test")
	form := url.Values{"reason": {"admin task"}, "csrf": {s.csrfNonce}}
	req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/operator-key", strings.NewReader(form.Encode()))
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("X-Forwarded-Email", "pat@example.test")
	req.Header.Set("X-Forwarded-User", id)
	req.Header.Set("X-Forwarded-Groups", "PLATFORM-ADMIN")
	rec := httptest.NewRecorder()
	s.Routes().ServeHTTP(rec, req)
	if !strings.Contains(rec.Body.String(), "reserved service label") {
		t.Fatalf("browser self request: %d, the page does not say the handle is a reserved service label", rec.Code)
	}
	if n := operatorKeyRowCount(t, s); n != 0 {
		t.Fatalf("refused browser self request left %d operator key rows", n)
	}
}

// A key issued under a runner-shaped handle before the doors refused it: the
// machine realm refuses the handle while the key is active, the legitimate
// runner under its own handle is untouched, and the health endpoint names
// the handle.
func TestOperatorOwnerGate_refusesServiceHandleWithIssuedPersonKey(t *testing.T) {
	ctx := context.Background()
	for _, live := range []bool{true, false} {
		const id = "0b1f0000-0000-4000-8000-0000000003d2"
		forgetIdentity(id)
		kc, _ := fakeKratosMeta(t, id, "pat@example.test", "Pat", []string{"PLATFORM-ADMIN"}, "active")
		s := newUsersAPITestServer(t, kc)
		s.Cfg.LiveIdentityCheck = live
		s.Cfg.NotifyGoatnet = "zagros"
		s.Cfg.OnboardOperatorAPIKeys["pat-key"] = "onboard-runner-person"
		get := func(key string) *httptest.ResponseRecorder {
			return machineReq(t, s.Routes(), key, http.MethodGet, "/api/onboard/proposals", "")
		}
		if w := get("pat-key"); w.Code != http.StatusOK {
			t.Fatalf("live=%v: runner-shaped handle with no issued key: %d %s", live, w.Code, w.Body.String())
		}
		if _, err := s.Onboard.DB().ExecContext(ctx, `
			INSERT INTO operator_keys (id, created_at, handle, email, env, reason, status)
			VALUES ($1, $2, $3, $4, $5, $6, $7)`,
			"legacy-active", int64(1), "onboard-runner-person", "pat@example.test", "zagros", "", onboardstore.OperatorKeyActive); err != nil {
			t.Fatalf("seed issued key: %v", err)
		}
		w := get("pat-key")
		if w.Code != http.StatusForbidden || !strings.Contains(w.Body.String(), "person's operator key") {
			t.Fatalf("live=%v: service handle with an issued person key: %d %s, want 403", live, w.Code, w.Body.String())
		}
		if after := auditAfter(t, s, "operator_key_owner_refused"); after["handle"] != "onboard-runner-person" {
			t.Fatalf("live=%v: refusal audit = %v", live, after)
		}
		if w := get("runner-key"); w.Code != http.StatusOK {
			t.Fatalf("live=%v: the runner under its own handle: %d %s", live, w.Code, w.Body.String())
		}
		hs, err := s.ServiceShapedPersonKeys(ctx)
		if err != nil || len(hs) != 1 || hs[0] != "onboard-runner-person" {
			t.Fatalf("ServiceShapedPersonKeys = %v %v", hs, err)
		}
		s.WarnServiceShapedPersonKeys(ctx)
		req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/healthz/operator-keys", nil)
		rec := httptest.NewRecorder()
		s.Routes().ServeHTTP(rec, req)
		var body struct {
			Shaped []string `json:"person_keys_under_service_handles"`
		}
		_ = json.Unmarshal(rec.Body.Bytes(), &body)
		if rec.Code != http.StatusOK || len(body.Shaped) != 1 || body.Shaped[0] != "onboard-runner-person" {
			t.Fatalf("/healthz/operator-keys: %d %s", rec.Code, rec.Body.String())
		}
		// Revoked: the handle is only the service's again.
		if _, err := s.Onboard.DB().ExecContext(ctx, `UPDATE operator_keys SET status = $1 WHERE id = $2`,
			onboardstore.OperatorKeyRevoked, "legacy-active"); err != nil {
			t.Fatal(err)
		}
		if w := get("pat-key"); w.Code != http.StatusOK {
			t.Fatalf("live=%v: after the issued key is revoked: %d %s", live, w.Code, w.Body.String())
		}
	}
}

// No onboarding record is filed under a service label, at any intake door.
func TestIntake_refusesServiceShapedHandle(t *testing.T) {
	s := newOnboardTestServer(t)
	s.Cfg.ServiceOperatorHandles = []string{"e2e-operator"}
	h := s.Routes()
	ctx := context.Background()
	for _, handle := range []string{"onboard-runner-person", "onboard-runner", "e2e-operator", "operator"} {
		rec := runnerPost(t, h, "/api/onboard/intake", map[string]any{"manifest": intakeManifest(handle, "pat@example.org"), "env": "zagros"})
		if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), "reserved_handle") {
			t.Errorf("intake under %q: %d %s, want 400 reserved_handle", handle, rec.Code, rec.Body.String())
		}
		if ps, err := s.Onboard.ProposalsUnderHandle(ctx, handle); err != nil || len(ps) != 0 {
			t.Errorf("records under %q = %d (%v), want 0", handle, len(ps), err)
		}
	}
	content, _ := json.Marshal([]any{intakeManifest("onboard-runner-person", "pat@example.org")})
	rec := runnerPost(t, h, "/api/onboard/intake/batch", map[string]any{"content": string(content), "format": "json", "env": "zagros"})
	var resp onboardBatchResponse
	_ = json.Unmarshal(rec.Body.Bytes(), &resp)
	if rec.Code != http.StatusOK || resp.Summary.Created != 0 || resp.Summary.Rejected != 1 {
		t.Fatalf("batch intake under a service label: %d %+v", rec.Code, resp.Summary)
	}

	// The public door derives the handle from the address; the invite is not
	// spent by the refusal.
	tok := mintPrebound(t, s, onboardstore.Prebound{Tier: "browse"})
	body, _ := json.Marshal(map[string]any{"token": tok, "submission": withPersonDefaults(map[string]any{
		"name": "Pat", "email": "onboard-runner-person@example.org", "organization": "Org", "nationality": "CAN"})})
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/public/onboard/submit", bytes.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	prec := httptest.NewRecorder()
	h.ServeHTTP(prec, req)
	if prec.Code < 400 || prec.Code >= 500 || !strings.Contains(prec.Body.String(), "reserved for a service") {
		t.Fatalf("public submit with a runner-shaped address: %d %s, want a refusal naming the reserved account name", prec.Code, prec.Body.String())
	}
	if ps, _ := s.Onboard.ProposalsUnderHandle(ctx, "onboard-runner-person"); len(ps) != 0 {
		t.Fatalf("records under onboard-runner-person = %d, want 0", len(ps))
	}
	submit(t, h, tok, map[string]any{"name": "Pat", "email": "pat.person@example.org", "organization": "Org", "nationality": "CAN"})
}
