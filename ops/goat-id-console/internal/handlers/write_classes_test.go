package handlers

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"sort"
	"strings"
	"testing"

	"sync/atomic"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// A route that writes cannot be added without saying which write class it is.
// Every mutating route the console registers must have an entry in
// routeWriteClasses, every entry must name a registered route, and every
// entry must say something: classes, none, hub-only, or a way to decide.
func TestEveryMutatingRouteHasAWriteClass(t *testing.T) {
	s := newOnboardTestServer(t)
	registered := map[string]bool{}
	var missing []string
	s.Routes()
	for _, e := range s.registeredRoutes() {
		p := e.pattern
		registered[p] = true
		if _, ok := routeWriteClasses[p]; !ok && mutatingPattern(p) {
			missing = append(missing, p)
		}
	}
	sort.Strings(missing)
	if len(missing) > 0 {
		t.Fatalf("mutating route(s) with no write class in routeWriteClasses (write_classes.go):\n  %s\n"+
			"give each the class its row has in docs/design/island-mode-write-inventory.md, or noWrite(...) when it writes no replicated store",
			strings.Join(missing, "\n  "))
	}
	for p, rc := range routeWriteClasses {
		if !registered[p] {
			t.Errorf("routeWriteClasses names %q, which Routes does not register", p)
		}
		ways := 0
		for _, set := range []bool{len(rc.classes) > 0, rc.none, rc.hubOnly, rc.byAction != nil, rc.pick != nil} {
			if set {
				ways++
			}
		}
		if ways != 1 {
			t.Errorf("%q: an entry says exactly one of classes, none, hub-only, by-action or pick; this one says %d", p, ways)
		}
		if rc.row == "" {
			t.Errorf("%q: no inventory row or reason", p)
		}
		for _, c := range rc.classes {
			if c < 1 || c > 5 {
				t.Errorf("%q: class %d is not 1 to 5", p, c)
			}
		}
	}
	// The decision routes list every action their handlers accept.
	for _, a := range []string{"approve", "reject", "sponsor-approve", "sponsor-reject", "retry", "offboard", "offboard-cut"} {
		if _, ok := proposalActions[a]; !ok {
			t.Errorf("proposalActions has no class for %q", a)
		}
	}
	for _, a := range []string{"approve", "reject", "revoke"} {
		if _, ok := keyActions[a]; !ok {
			t.Errorf("keyActions has no class for %q", a)
		}
	}
}

// gateProbe is one request per kind of table entry, with the classes it needs.
type gateProbe struct {
	name, method, path string
	body               any
	form               url.Values
	classes            []int // the classes that must all be open
	hubOnly, none      bool
}

func gateProbes(t *testing.T, at *Server) []gateProbe {
	t.Helper()
	ctx := context.Background()
	mk := func(handle, status string) string {
		p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: handle, Email: handle + "@example.org",
			ManifestJSON: ownedDeveloperManifest, Status: status, Complete: true}
		if err := at.Onboard.CreateProposal(ctx, p); err != nil {
			t.Fatal(err)
		}
		return p.ID
	}
	approved, onboarding, offboarding, onboarded := mk("gp-approved", onboardstore.ProposalApproved),
		mk("gp-onboarding", onboardstore.ProposalOnboarding), mk("gp-offboarding", onboardstore.ProposalOffboarding),
		mk("gp-onboarded", onboardstore.ProposalOnboarded)
	inv := &onboardstore.Invite{Sponsor: "op", Env: "zagros", ExpiresAt: 1 << 40}
	if _, err := at.Onboard.MintInvite(ctx, inv); err != nil {
		t.Fatal(err)
	}
	return []gateProbe{
		{name: "class 1: mint an invite", method: "POST", path: "/api/onboard/invite", body: map[string]any{"env": "zagros"}, classes: []int{1}},
		{name: "class 2: claim a proposal", method: "POST", path: "/api/onboard/proposals/" + approved + "/claim", classes: []int{2}},
		{name: "class 2: an onboard result", method: "POST", path: "/api/onboard/proposals/" + onboarding + "/result",
			body: map[string]any{"status": "failed", "error": "x"}, classes: []int{2}},
		{name: "class 3: an offboard result on the same route", method: "POST", path: "/api/onboard/proposals/" + offboarding + "/result",
			body: map[string]any{"status": "offboard-failed", "error": "x"}, classes: []int{3}},
		{name: "class 3: revoke an invite", method: "POST", path: "/api/onboard/invites/" + inv.ID + "/revoke", classes: []int{3}},
		{name: "class 3: an offboard through the decision page", method: "POST", path: "/onboarding/" + onboarded + "/offboard-cut",
			form: url.Values{}, classes: []int{3}},
		{name: "class 2: a retry through the decision page", method: "POST", path: "/onboarding/" + approved + "/retry",
			form: url.Values{}, classes: []int{2}},
		{name: "class 4: intake", method: "POST", path: "/api/onboard/intake", body: map[string]any{}, classes: []int{4}},
		{name: "class 5: reconcile the key directory", method: "POST", path: "/api/onboard/operator-keys/reconcile", classes: []int{5}},
		{name: "classes 2 and 3: a group change", method: "POST", path: "/api/users/groups", body: map[string]any{}, classes: []int{2, 3}},
		{name: "class 2 on a GET: collect an operator key", method: "GET", path: "/api/onboard/operator-keys/opk-none/collect", classes: []int{2}},
		{name: "hub only: an org merge", method: "POST", path: "/api/org-registry/orgs/x/merge", body: map[string]any{}, hubOnly: true},
		{name: "no replicated write: lint", method: "POST", path: "/api/onboard/lint", body: map[string]any{}, none: true},
	}
}

func (p gateProbe) do(t *testing.T, s *Server) (int, string) {
	t.Helper()
	if p.form != nil {
		rr := webForm(t, s, p.path, p.form)
		return rr.Code, rr.Body.String()
	}
	if p.method == "GET" {
		res := getMachine(t, s.Routes(), p.path)
		return res.code, res.body
	}
	res := postMachine(t, s.Routes(), p.path, p.body)
	return res.code, res.body
}

func closed(code int, body string) bool {
	return code == http.StatusConflict && strings.Contains(body, codeWriteClassClosed)
}

// The gate, at each kind of site:
//   - away from the hub with no class open, every classed write is refused;
//   - with one class open, the writes of that class get past the gate and
//     the rest are still refused; a write that needs two classes needs both;
//   - the hub accepts every write, whatever the list holds;
//   - a single-site console ignores the setting.
//
// "Accepted" here means the request got past the gate: the handler may still
// answer something else for its own reasons, and never write_class_closed.
func TestWriteClassGate(t *testing.T) {
	site := func(t *testing.T, id siteid.Identity, classes ...int) *Server {
		return siteServerWithClasses(t, pgtest.DSN(t), id, siteid.OpenClasses(classes...))
	}
	hub := siteid.Identity{Site: "site_a", Hub: "site_a"}
	other := siteid.Identity{Site: "site_b", Hub: "site_a"}
	has := func(open []int, c int) bool {
		for _, o := range open {
			if o == c {
				return true
			}
		}
		return false
	}
	wantOpen := func(p gateProbe, open []int) bool {
		if p.none {
			return true
		}
		if p.hubOnly {
			return false
		}
		for _, c := range p.classes {
			if !has(open, c) {
				return false
			}
		}
		return true
	}

	for _, tc := range []struct {
		name string
		open []int
	}{
		{"no class open", nil}, {"class 1", []int{1}}, {"class 2", []int{2}}, {"class 3", []int{3}},
		{"class 4", []int{4}}, {"class 5", []int{5}}, {"classes 2 and 3", []int{2, 3}}, {"every class", []int{1, 2, 3, 4, 5}},
	} {
		t.Run("away from the hub, "+tc.name, func(t *testing.T) {
			s := site(t, other, tc.open...)
			for _, p := range gateProbes(t, s) {
				code, body := p.do(t, s)
				if got, want := !closed(code, body), wantOpen(p, tc.open); got != want {
					t.Errorf("%s: %d %s; accepted=%v, want %v", p.name, code, strings.TrimSpace(body), got, want)
				}
				if closed(code, body) && !p.hubOnly {
					for _, c := range p.classes {
						if !has(tc.open, c) && !strings.Contains(body, "class") {
							t.Errorf("%s: the refusal does not name the class: %s", p.name, body)
						}
					}
				}
			}
		})
	}
	t.Run("the hub accepts every write with no class open", func(t *testing.T) {
		s := site(t, hub)
		for _, p := range gateProbes(t, s) {
			if code, body := p.do(t, s); closed(code, body) {
				t.Errorf("%s at the hub: %d %s", p.name, code, body)
			}
		}
	})
	t.Run("single-site ignores the setting", func(t *testing.T) {
		s := newOnboardTestServer(t) // no site; no class open
		for _, p := range gateProbes(t, s) {
			if code, body := p.do(t, s); closed(code, body) {
				t.Errorf("%s single-site: %d %s", p.name, code, body)
			}
		}
	})
}

// A refused write changes nothing and names the class, the site and the hub.
func TestClosedWriteClassRefusesBeforeAnySideEffect(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	b := siteServerWithClasses(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"}, siteid.OpenClasses(1))
	var calls, writes atomic.Int64
	b.SecurityAdvance = advanceClient(t, &calls, &writes, false)
	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "gated", Email: "gated@example.org",
		ManifestJSON: ownedDeveloperManifest, Status: onboardstore.ProposalOnboarded, Complete: true}
	if err := b.Onboard.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	before, _ := b.Onboard.GetProposal(ctx, p.ID)

	// Use a real preview and check that refusing delivery also leaves no queued intent.
	form := advanceForm(t, b, advancePreview(t, b, p.ID))
	callsBefore := calls.Load()
	res := advancePost(t, b, p.ID, form)
	if res.Code != http.StatusConflict || !strings.Contains(res.Body.String(), "write_class_closed") {
		t.Fatalf("security-notice grant with class 2 closed = %d %s; want 409 write_class_closed", res.Code, res.Body.String())
	}
	for _, want := range []string{"write class 2", "site_b", "site_a", "C6"} {
		if !strings.Contains(res.Body.String(), want) {
			t.Errorf("refusal %s does not name %q", res.Body.String(), want)
		}
	}
	sameRow(t, b, before, "the refused write")
	if calls.Load() != callsBefore {
		t.Fatalf("the refused write called GitHub %d times", calls.Load()-callsBefore)
	}

	// A browser route answers with the error page, not JSON.
	rr := webForm(t, b, "/onboarding/"+p.ID+"/welcome/resend", url.Values{"setup_key": {"K"}})
	if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), "write_class_closed") || strings.HasPrefix(strings.TrimSpace(rr.Body.String()), "{") {
		t.Fatalf("browser write with class 2 closed = %d %s; want the 409 error page", rr.Code, rr.Body.String())
	}

	// A read is never gated.
	if got := getMachine(t, b.Routes(), "/api/onboard/proposals?status=onboarded"); got.code != http.StatusOK {
		t.Fatalf("a read away from the hub = %d %s; want 200", got.code, got.body)
	}

	// An unknown action on a decision route never reaches its handler: the
	// route's listed actions (wildcardActionsVr6w) answer it 404 before the
	// write-class gate, at every site.
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/onboarding/"+p.ID+"/no-such-action", strings.NewReader("csrf="+b.csrfNonce))
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	rec := httptest.NewRecorder()
	b.Routes().ServeHTTP(rec, req)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("unknown action away from the hub = %d %s; want 404", rec.Code, rec.Body.String())
	}
}

// The write-class check runs after authentication, on every write route that
// has an authentication gate, and before the handler on the few that have
// none (unauthenticatedWriteRoutes). Away from the hub with no class open:
//   - with authentication passed (DevBypassAuth, the runner's key), every
//     route that writes a class is refused write_class_closed: a route with no
//     authentication gate that is missing from unauthenticatedWriteRoutes
//     would reach its handler instead, and fail here;
//   - with no credentials, only the routes with no authentication gate are
//     refused write_class_closed: the rest refuse the caller first, so an
//     unauthenticated caller learns nothing of the site and costs no store
//     read or body read.
func TestWriteClassCheckRunsAfterAuthentication(t *testing.T) {
	other := siteid.Identity{Site: "site_b", Hub: "site_a"}
	s := siteServerWithClasses(t, pgtest.DSN(t), other, siteid.OpenClasses())
	s.Routes()
	type probe struct{ pattern, method, path string }
	var probes []probe
	for _, e := range s.registeredRoutes() {
		rc, listed := routeWriteClasses[e.pattern]
		if (!listed && !mutatingPattern(e.pattern)) || rc.none {
			continue
		}
		method, path, ok := strings.Cut(e.pattern, " ")
		if !ok {
			method, path = http.MethodPost, e.pattern
		}
		actions := []string{}
		for a := range rc.byAction {
			actions = append(actions, a)
		}
		sort.Strings(actions)
		if len(actions) > 0 {
			path = strings.ReplaceAll(path, "{action}", actions[0])
		}
		for strings.Contains(path, "{") {
			i, j := strings.Index(path, "{"), strings.Index(path, "}")
			path = path[:i] + "x" + path[j+1:]
		}
		probes = append(probes, probe{e.pattern, method, path})
	}
	if len(probes) < 50 {
		t.Fatalf("only %d write routes probed; the route registry was not read", len(probes))
	}
	send := func(p probe, authed bool) *httptest.ResponseRecorder {
		var body io.Reader = strings.NewReader("{}")
		ctype := "application/json"
		if !strings.HasPrefix(p.path, "/api/") {
			body = strings.NewReader(url.Values{"csrf": {s.csrfNonce}}.Encode())
			ctype = "application/x-www-form-urlencoded"
		}
		req := httptest.NewRequestWithContext(context.Background(), p.method, p.path, body)
		req.Header.Set("Content-Type", ctype)
		if authed {
			req.Header.Set("Authorization", "Bearer runner-key")
		}
		rec := httptest.NewRecorder()
		s.Routes().ServeHTTP(rec, req)
		return rec
	}
	s.Cfg.DevBypassAuth = true
	for _, p := range probes {
		if rec := send(p, true); !closed(rec.Code, rec.Body.String()) {
			t.Errorf("%s, authenticated, away from the hub with no class open = %d %s; want write_class_closed",
				p.pattern, rec.Code, strings.TrimSpace(rec.Body.String()))
		}
	}
	s.Cfg.DevBypassAuth = false
	for _, p := range probes {
		rec := send(p, false)
		if got, want := closed(rec.Code, rec.Body.String()), unauthenticatedWriteRoutes[p.pattern]; got != want {
			t.Errorf("%s, no credentials: write_class_closed=%v, want %v (%d %s)",
				p.pattern, got, want, rec.Code, strings.TrimSpace(rec.Body.String()))
		}
	}
}

// The gate reads a result's class as the handler reads the result: the first
// JSON value of the body. A body the gate cannot read that way, or one over
// 1 MiB, is refused rather than taken as the onboard leg's class 2; so is an
// action the gate cannot look up. Here class 2 is open and class 3 is not.
func TestWriteClassOfAnUnreadableBodyOrActionIsRefused(t *testing.T) {
	other := siteid.Identity{Site: "site_b", Hub: "site_a"}
	s := siteServerWithClasses(t, pgtest.DSN(t), other, siteid.OpenClasses(2))
	post := func(path, body string) (int, string) {
		req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer runner-key")
		req.Header.Set("Content-Type", "application/json")
		rec := httptest.NewRecorder()
		s.Routes().ServeHTTP(rec, req)
		return rec.Code, rec.Body.String()
	}
	for name, body := range map[string]string{
		"an offboard result with trailing bytes": `{"status":"offboarded"}x`,
		"a result over 1 MiB":                    `{"status":"offboarded","error":"` + strings.Repeat("a", classBodyLimit) + `"}`,
		"a result that is not JSON":              `status=offboarded`,
	} {
		if code, b := post("/api/onboard/proposals/x/result", body); !closed(code, b) {
			t.Errorf("%s: %d %s; want write_class_closed", name, code, strings.TrimSpace(b))
		}
	}
	// The handler reads the first value: an offboard result is class 3, closed.
	if code, b := post("/api/onboard/proposals/x/result", `{"status":"offboarded"} {"status":"onboarded"}`); !closed(code, b) || !strings.Contains(b, "class 3") {
		t.Errorf("an offboard result followed by another value: %d %s; want class 3 refused", code, strings.TrimSpace(b))
	}
	if code, b := post("/api/onboard/actions/no-such-action/claim", `{}`); !closed(code, b) || !strings.Contains(b, "could not be read") {
		t.Errorf("an action that cannot be read: %d %s; want write_class_closed naming the read", code, strings.TrimSpace(b))
	}
}
