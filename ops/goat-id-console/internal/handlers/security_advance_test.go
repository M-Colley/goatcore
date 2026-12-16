package handlers

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"regexp"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/securityadvance"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

type advanceTransport func(*http.Request) (*http.Response, error)

func (f advanceTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestSecurityAdvanceCredentialIsHubOnly(t *testing.T) {
	base := newUsersAPITestServer(t, nil)
	for _, tc := range []struct {
		name, site, repo, token string
		wantGrant, wantError    bool
	}{
		{name: "disabled"},
		{name: "single site", repo: "example-org/notice", token: "grant-fixture", wantGrant: true},
		{name: "hub", site: "hub", repo: "example-org/notice", token: "grant-fixture", wantGrant: true},
		{name: "missing token", site: "hub", repo: "example-org/notice", wantError: true},
		{name: "missing repository", site: "hub", token: "grant-fixture", wantError: true},
		{name: "spoke", site: "site_b", repo: "example-org/notice"},
		{name: "spoke with token", site: "site_b", repo: "example-org/notice", token: "grant-fixture", wantError: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cfg := *base.Cfg
			cfg.SecurityAdvanceRepo, cfg.SecurityAdvanceToken = tc.repo, tc.token
			if tc.site != "" {
				cfg.Site = siteid.Identity{Site: tc.site, Hub: "hub"}
			}
			s, err := NewServer(&cfg, base.Kratos, base.Hydra, base.Invites, base.Audit, base.Permissions, base.Onboard)
			if (err != nil) != tc.wantError {
				t.Fatalf("configuration: %v", err)
			}
			if err == nil && (s.SecurityAdvance != nil) != tc.wantGrant {
				t.Fatal("wrong GitHub grant authority for this configuration")
			}
		})
	}
}

func advanceClient(t *testing.T, calls, writes *atomic.Int64, failure bool) *securityadvance.Client {
	t.Helper()
	client, err := securityadvance.New("example-org/advance-notices", "test-credential", advanceTransport(func(r *http.Request) (*http.Response, error) {
		calls.Add(1)
		status, body := 200, ""
		switch r.Method + " " + r.URL.Path {
		case "GET /users/example-person":
			body = `{"id":42,"login":"example-person","name":"Example Person","type":"User"}`
		case "GET /users/example-peson":
			status, body = 404, `{}`
		case "GET /repos/example-org/advance-notices":
			body = `{"full_name":"example-org/advance-notices","private":true,"owner":{"type":"Organization"}}`
		case "GET /repos/example-org/advance-notices/collaborators/example-person/permission":
			status, body = 404, `{}`
		case "PUT /repos/example-org/advance-notices/collaborators/example-person":
			writes.Add(1)
			var grant map[string]string
			if err := json.NewDecoder(r.Body).Decode(&grant); err != nil || len(grant) != 1 || grant["permission"] != "pull" {
				t.Fatalf("unsafe grant body: %v, %v", grant, err)
			}
			status, body = 201, `{"id":99}`
			if failure {
				status, body = 403, `{"message":"test-credential must never reach the page"}`
			}
		default:
			t.Fatalf("unexpected GitHub request: %s %s", r.Method, r.URL.Path)
		}
		return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body)), Header: make(http.Header)}, nil
	}))
	if err != nil {
		t.Fatal(err)
	}
	return client
}

func advanceFixture(t *testing.T, status string, failure bool) (*Server, *onboardstore.Proposal, *atomic.Int64, *atomic.Int64) {
	t.Helper()
	s := newOnboardTestServer(t)
	calls, writes := &atomic.Int64{}, &atomic.Int64{}
	s.SecurityAdvance = advanceClient(t, calls, writes, failure)
	p := &onboardstore.Proposal{Sponsor: "sponsor@example.org", Env: "zagros", Handle: "example-person",
		Email: "person@example.org", Tier: "developer", Status: status,
		ManifestJSON: `{"identity":{"name":"Example Person","handle":"example-person","email":"person@example.org","github":"historical-unverified"}}`}
	if err := s.Onboard.CreateProposal(t.Context(), p); err != nil {
		t.Fatal(err)
	}
	return s, p, calls, writes
}

var advanceConfirmationField = regexp.MustCompile(`name="confirmation" value="([^"]+)"`)

func advancePreview(t *testing.T, s *Server, id string) *httptest.ResponseRecorder {
	t.Helper()
	return getOnboarding(t, s, "/onboarding/"+id+"/security-advance?login=example-person", map[string]string{
		"X-Forwarded-Email": "admin@example.org",
	})
}

func advanceForm(t *testing.T, s *Server, preview *httptest.ResponseRecorder) url.Values {
	t.Helper()
	match := advanceConfirmationField.FindStringSubmatch(preview.Body.String())
	if preview.Code != 200 || len(match) != 2 {
		t.Fatalf("no preview confirmation: status=%d body=%s", preview.Code, preview.Body.String())
	}
	return url.Values{"csrf": {s.csrfNonce}, "login": {"example-person"}, "github_id": {"42"},
		"confirmation": {match[1]}, "verified": {"yes"}}
}

func advancePost(t *testing.T, s *Server, id string, form url.Values) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/onboarding/"+id+"/security-advance", strings.NewReader(form.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	r.Header.Set("X-Forwarded-Email", "admin@example.org")
	w := httptest.NewRecorder()
	s.Routes().ServeHTTP(w, r)
	return w
}

func TestSecurityAdvance_ExplicitRetroactiveGrantAndAudit(t *testing.T) {
	for _, status := range []string{onboardstore.ProposalOnboarded, onboardstore.ProposalEnrolled} {
		t.Run(status, func(t *testing.T) {
			s, p, calls, writes := advanceFixture(t, status, false)
			card := getOnboarding(t, s, "/onboarding?status="+status+"&id="+p.ID, nil)
			if card.Code != 200 || !strings.Contains(card.Body.String(), "Private EXAMPLE-ORG Repository Access") ||
				!strings.Contains(card.Body.String(), `<summary class="btn">advance-notices</summary>`) ||
				!strings.Contains(card.Body.String(), `value="historical-unverified"`) ||
				strings.Contains(card.Body.String(), `<details class="ob-repo-details" open>`) || calls.Load() != 0 {
				t.Fatalf("admin action missing from %s card: status=%d", status, card.Code)
			}
			page := getOnboarding(t, s, "/onboarding/"+p.ID+"/security-advance", nil)
			if page.Code != 200 || calls.Load() != 0 ||
				!strings.Contains(page.Body.String(), `<details class="ob-repo-details" open>`) ||
				strings.Contains(page.Body.String(), "<html") {
				t.Fatalf("opening the option must not contact GitHub: status=%d calls=%d", page.Code, calls.Load())
			}
			preview := advancePreview(t, s, p.ID)
			if preview.Code != 200 || writes.Load() != 0 || !strings.Contains(preview.Body.String(), "account ID 42") ||
				!strings.Contains(preview.Body.String(), ">Grant read access</button>") ||
				strings.Contains(preview.Body.String(), `type="checkbox"`) || strings.Contains(preview.Body.String(), "does not prove ownership") {
				t.Fatalf("preview: %d %s", preview.Code, preview.Body.String())
			}
			result := advancePost(t, s, p.ID, advanceForm(t, s, preview))
			if result.Code != 200 || result.Header().Get("Location") != "" || writes.Load() != 1 {
				t.Fatalf("explicit grant: %d writes=%d %s", result.Code, writes.Load(), result.Body.String())
			}
			if !strings.Contains(result.Body.String(), "Invitation pending acceptance") || strings.Contains(result.Body.String(), "<html") {
				t.Fatalf("result did not return the updated inline controls: %s", result.Body.String())
			}
			stored, err := s.Onboard.GetProposal(t.Context(), p.ID)
			if err != nil || stored.ManifestJSON != p.ManifestJSON || !strings.Contains(stored.SecurityAdvanceHistory, `"github_id":42`) {
				t.Fatalf("grant record or historical manifest changed: %+v %v", stored, err)
			}
			events := s.Audit.Recent(1)
			if len(events) != 1 || events[0].Action != "security_advance_grant" || events[0].Actor.Email != "admin@example.org" || events[0].After["person_email"] != p.Email {
				t.Fatalf("missing attributed audit: %+v", events)
			}
			s.SecurityAdvance = nil
			card = getOnboarding(t, s, "/onboarding?status="+status+"&id="+p.ID, nil)
			if card.Code != 200 || strings.Contains(card.Body.String(), `/security-advance"`) {
				t.Fatalf("disabled action still on %s card: status=%d", status, card.Code)
			}
		})
	}
}

func TestSecurityAdvance_TamperingAndMissingConfirmationDoNotWrite(t *testing.T) {
	for _, tc := range []struct{ field, value string }{
		{"csrf", "wrong"}, {"verified", ""}, {"github_id", "43"}, {"confirmation", ""}, {"login", "other-person"},
		{"repository", "example-org/other"}, {"permission", "admin"},
	} {
		t.Run(tc.field, func(t *testing.T) {
			s, p, _, writes := advanceFixture(t, onboardstore.ProposalOnboarded, false)
			form := advanceForm(t, s, advancePreview(t, s, p.ID))
			form.Set(tc.field, tc.value)
			result := advancePost(t, s, p.ID, form)
			if writes.Load() != 0 {
				t.Fatalf("%s tampering wrote to GitHub", tc.field)
			}
			if result.Code != 400 {
				t.Fatalf("tampered request returned %d", result.Code)
			}
		})
	}
}

func TestSecurityAdvance_InactiveStagesCannotGrant(t *testing.T) {
	for _, status := range []string{onboardstore.ProposalProposed, onboardstore.ProposalSponsorApproved,
		onboardstore.ProposalApproved, onboardstore.ProposalOnboarding, onboardstore.ProposalOffboarded, onboardstore.ProposalArchived} {
		t.Run(status, func(t *testing.T) {
			s, p, calls, _ := advanceFixture(t, status, false)
			if w := advancePost(t, s, p.ID, url.Values{"csrf": {s.csrfNonce}}); w.Code != 409 || calls.Load() != 0 {
				t.Fatalf("inactive grant: status=%d calls=%d", w.Code, calls.Load())
			}
		})
	}
}

func TestSecurityAdvance_GitHubFailureIsVisibleAndDoesNotUndoOnboarding(t *testing.T) {
	s, p, _, writes := advanceFixture(t, onboardstore.ProposalOnboarded, true)
	w := advancePost(t, s, p.ID, advanceForm(t, s, advancePreview(t, s, p.ID)))
	if w.Code != 200 || writes.Load() != 1 || !strings.Contains(w.Body.String(), "HTTP 403") || strings.Contains(w.Body.String(), "test-credential") {
		t.Fatalf("failure result: status=%d %s", w.Code, w.Body.String())
	}
	stored, err := s.Onboard.GetProposal(t.Context(), p.ID)
	if err != nil || stored.Status != onboardstore.ProposalOnboarded || !strings.Contains(stored.SecurityAdvanceHistory, `"state":"failed"`) {
		t.Fatalf("failure changed onboarding: %+v %v", stored, err)
	}
}

func TestSecurityAdvance_OnboardingResultDoesNotContactGitHub(t *testing.T) {
	s, p, calls, _ := advanceFixture(t, onboardstore.ProposalOnboarding, false)
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/api/onboard/proposals/"+p.ID+"/result", strings.NewReader(`{"status":"onboarded"}`))
	r.Header.Set("Authorization", "Bearer runner-key")
	w := httptest.NewRecorder()
	s.Routes().ServeHTTP(w, r)
	if w.Code != 200 || calls.Load() != 0 {
		t.Fatalf("automatic result touched GitHub: status=%d calls=%d body=%s", w.Code, calls.Load(), w.Body.String())
	}
}

func TestOrdinaryOnboardingDoesNotContactGitHub(t *testing.T) {
	s := newOnboardTestServer(t)
	calls, writes := &atomic.Int64{}, &atomic.Int64{}
	s.SecurityAdvance = advanceClient(t, calls, writes, false)
	h := s.Routes()
	id := submit(t, h, mintTokenViaStore(t, s), map[string]any{
		"name": "Example Person", "email": "person@example.org", "organization": "Example Org",
		"nationality": "CAN", "github_username": "example-person",
	})
	decideMachine(t, h, id, "sponsor-approve")
	form := url.Values{"csrf": {s.csrfNonce}}
	approval := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/onboarding/"+id+"/approve", strings.NewReader(form.Encode()))
	approval.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	approval.Header.Set("X-Forwarded-Email", "admin@example.org")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, approval)
	if w.Code != http.StatusSeeOther {
		t.Fatalf("ordinary approval: %d %s", w.Code, w.Body.String())
	}
	if err := s.Onboard.ClaimProposal(t.Context(), id); err != nil {
		t.Fatal(err)
	}
	result := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/api/onboard/proposals/"+id+"/result", strings.NewReader(`{"status":"onboarded"}`))
	result.Header.Set("Authorization", "Bearer runner-key")
	w = httptest.NewRecorder()
	h.ServeHTTP(w, result)
	if w.Code != http.StatusOK {
		t.Fatalf("ordinary provisioning: %d %s", w.Code, w.Body.String())
	}
	if sent, err := s.processSecurityAdvance(t.Context(), ""); err != nil || sent || calls.Load() != 0 {
		t.Fatalf("ordinary onboarding called GitHub: sent=%v calls=%d error=%v", sent, calls.Load(), err)
	}
}

func TestSecurityAdvance_NonAdminSessionsAreRefused(t *testing.T) {
	const sub = "0b1f0000-0000-4000-8000-000000000022"
	kc, _ := fakeKratosMeta(t, sub, "sponsor@example.org", "Sponsor", []string{"VIEWER"}, "active")
	s := newUsersAPITestServer(t, kc)
	s.Cfg.LiveIdentityCheck = true
	calls, writes := &atomic.Int64{}, &atomic.Int64{}
	s.SecurityAdvance = advanceClient(t, calls, writes, false)
	for _, method := range []string{http.MethodGet, http.MethodPost} {
		r := httptest.NewRequestWithContext(t.Context(), method, "/onboarding/foreign/security-advance", nil)
		r.Header.Set("X-Forwarded-Email", "sponsor@example.org")
		r.Header.Set("X-Forwarded-User", sub)
		r.Header.Set("X-Forwarded-Groups", "VIEWER")
		w := httptest.NewRecorder()
		s.Routes().ServeHTTP(w, r)
		if w.Code != 403 || calls.Load() != 0 {
			t.Fatalf("non-admin request: %s status=%d calls=%d", method, w.Code, calls.Load())
		}
	}
}

func TestAdminApprovalQueuesOnlyAnExplicitSecurityNoticeInvitation(t *testing.T) {
	for _, tc := range []struct {
		name, decision     string
		optIn, githubFails bool
		wantWrites         int64
	}{
		{name: "preview canceled", decision: "onboarded"},
		{name: "approved and provisioned", optIn: true, decision: "onboarded", wantWrites: 1},
		{name: "failed mint", optIn: true, decision: "failed"},
		{name: "GitHub failure", optIn: true, decision: "onboarded", githubFails: true, wantWrites: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := newOnboardTestServer(t)
			calls, writes := &atomic.Int64{}, &atomic.Int64{}
			s.SecurityAdvance = advanceClient(t, calls, writes, tc.githubFails)
			h := s.Routes()
			id := submit(t, h, mintTokenViaStore(t, s), map[string]any{
				"name": "Example Person", "email": "person@example.org", "organization": "Example Org", "nationality": "CAN",
				"github_username": " @example-peson ",
			})
			decideMachine(t, h, id, "sponsor-approve")
			hdr := map[string]string{"X-Forwarded-Email": "admin@example.org"}
			path := "/onboarding?status=sponsor_approved&id=" + id
			page := getOnboarding(t, s, path, hdr)
			if page.Code != 200 || !strings.Contains(page.Body.String(), `id="repoaccess-heading" class="lab">Private Repo Access</h4>`) ||
				strings.Count(page.Body.String(), `aria-label="Add read access to example-org/advance-notices"`) != 1 ||
				strings.Contains(page.Body.String(), `id="advance-login"`) || calls.Load() != 0 {
				t.Fatalf("admin view did not offer just the configured repository: %d %s", page.Code, page.Body.String())
			}
			page = getOnboarding(t, s, path+"&advance=add&advance_login=example-person", hdr)
			if page.Code != 200 || !strings.Contains(page.Body.String(), `id="advance-login"`) ||
				!strings.Contains(page.Body.String(), `value="example-peson"`) ||
				strings.Contains(page.Body.String(), `name="advance_invite"`) || calls.Load() != 0 {
				t.Fatalf("Add did not open the prefilled form without a lookup: %d %s", page.Code, page.Body.String())
			}
			preview := func(login, csrf string) *httptest.ResponseRecorder {
				form := url.Values{"advance_login": {login}, "csrf": {csrf}}
				r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, path, strings.NewReader(form.Encode()))
				r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
				r.Header.Set("X-Forwarded-Email", "admin@example.org")
				w := httptest.NewRecorder()
				h.ServeHTTP(w, r)
				return w
			}
			if w := preview("example-person", ""); w.Code != 400 || calls.Load() != 0 {
				t.Fatalf("preview without CSRF token: %d %s", w.Code, w.Body.String())
			}
			missing := preview("example-peson", s.csrfNonce)
			if !strings.Contains(missing.Body.String(), "GitHub account not found") || strings.Contains(missing.Body.String(), `name="advance_invite"`) {
				t.Fatalf("missing account showed no usable error or offered an invitation: %d %s", missing.Code, missing.Body.String())
			}
			page = preview("example-person", s.csrfNonce)
			if page.Code != 200 || !strings.Contains(page.Body.String(), "GitHub account found") ||
				strings.Contains(page.Body.String(), "Confirm this account belongs to") ||
				!strings.Contains(page.Body.String(), `type="hidden" name="advance_invite" value="yes">`) || writes.Load() != 0 {
				t.Fatalf("preview did not select the invitation for approval: %d %s", page.Code, page.Body.String())
			}
			form := url.Values{"csrf": {s.csrfNonce}}
			approve := func() *httptest.ResponseRecorder {
				r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/onboarding/"+id+"/approve", strings.NewReader(form.Encode()))
				r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
				r.Header.Set("X-Forwarded-Email", "admin@example.org")
				w := httptest.NewRecorder()
				h.ServeHTTP(w, r)
				return w
			}
			if tc.optIn {
				form = advanceForm(t, s, page)
				form.Set("advance_invite", "yes")
				proof := form.Get("confirmation")
				form.Set("confirmation", "forged")
				if w := approve(); w.Code != 400 {
					t.Fatalf("forged invitation approval: %d %s", w.Code, w.Body.String())
				}
				form.Set("confirmation", proof)
			} else {
				canceled := getOnboarding(t, s, path, hdr)
				if canceled.Code != 200 || strings.Contains(canceled.Body.String(), `name="advance_invite"`) {
					t.Fatalf("canceling kept an invitation selected: %d %s", canceled.Code, canceled.Body.String())
				}
			}
			if w := approve(); w.Code != 303 {
				t.Fatalf("approval: %d %s", w.Code, w.Body.String())
			}
			p := mustGetProposal(t, s, id)
			if (p.SecurityAdvancePending != "") != tc.optIn {
				t.Fatalf("queued invitation disagrees with selection: %q", p.SecurityAdvancePending)
			}
			if ran, err := s.processSecurityAdvance(t.Context(), ""); ran || err != nil || writes.Load() != 0 {
				t.Fatalf("invitation ran before provisioning: %v %v", ran, err)
			}
			if err := s.Onboard.ClaimProposal(t.Context(), id); err != nil {
				t.Fatal(err)
			}
			r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/api/onboard/proposals/"+id+"/result",
				strings.NewReader(`{"status":"`+tc.decision+`"}`))
			r.Header.Set("Authorization", "Bearer runner-key")
			w := httptest.NewRecorder()
			h.ServeHTTP(w, r)
			if w.Code != 200 || writes.Load() != 0 {
				t.Fatalf("runner result touched GitHub: %d %s", w.Code, w.Body.String())
			}
			if ran, err := s.processSecurityAdvance(t.Context(), ""); ran != (tc.wantWrites != 0) || err != nil || writes.Load() != tc.wantWrites {
				t.Fatalf("invitation worker ran=%v writes=%d error=%v", ran, writes.Load(), err)
			}
			p = mustGetProposal(t, s, id)
			if p.Status != tc.decision || (tc.wantWrites != 0 && p.SecurityAdvancePending != "") {
				t.Fatalf("unexpected status/queue after invitation: %s %q", p.Status, p.SecurityAdvancePending)
			}
			if p.Status == onboardstore.ProposalOnboarded {
				card := getOnboarding(t, s, "/onboarding?status=onboarded&id="+id, hdr)
				if card.Code != 200 || !strings.Contains(card.Body.String(), `id="repo-preview-login"`) ||
					!strings.Contains(card.Body.String(), `value="example-peson"`) {
					t.Fatalf("onboarded card lost the intake username: %d %s", card.Code, card.Body.String())
				}
			}
			if tc.wantWrites != 0 {
				outcome := "invited"
				if tc.githubFails {
					outcome = "failed"
				}
				if !strings.Contains(p.SecurityAdvanceHistory, `"state":"`+outcome+`"`) ||
					!strings.Contains(p.SecurityAdvanceHistory, `"actor":"admin@example.org"`) {
					t.Fatalf("missing invitation audit: %s", p.SecurityAdvanceHistory)
				}
				if ran, err := s.processSecurityAdvance(t.Context(), ""); ran || err != nil || writes.Load() != 1 {
					t.Fatalf("invitation processed twice: %v %v", ran, err)
				}
			}
		})
	}
}

func TestAdminCanSaveAndClearTheGitHubUsernameHint(t *testing.T) {
	s := newOnboardTestServer(t)
	calls, writes := &atomic.Int64{}, &atomic.Int64{}
	s.SecurityAdvance = advanceClient(t, calls, writes, false)
	h := s.Routes()
	id := submit(t, h, mintTokenViaStore(t, s), map[string]any{
		"name": "Example Person", "email": "person@example.org", "organization": "Example Org", "nationality": "CAN",
		"github_username": "example-peson",
	})
	decideMachine(t, h, id, "sponsor-approve")
	for _, tc := range []struct {
		input, want string
		status      int
	}{
		{input: "https://github.com/example-person", want: "example-peson", status: 400},
		{input: " @example-person ", want: "example-person", status: 303},
		{input: "", want: "", status: 303},
	} {
		form := url.Values{"csrf": {s.csrfNonce}, FieldGitHubUsernameHint: {tc.input}}
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/onboarding/"+id+"/fields", strings.NewReader(form.Encode()))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		r.Header.Set("X-Forwarded-Email", "admin@example.org")
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, r)
		if rec.Code != tc.status {
			t.Fatalf("correction %q: %d %s", tc.input, rec.Code, rec.Body.String())
		}
		p := mustGetProposal(t, s, id)
		_, legacy, hint := proposalIdentity(p.ManifestJSON)
		if hint != tc.want || legacy != "" || calls.Load() != 0 {
			t.Fatalf("correction %q left hint=%q legacy=%q GitHub calls=%d", tc.input, hint, legacy, calls.Load())
		}
	}
}
