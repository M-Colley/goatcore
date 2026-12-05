package api

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/siteid"
)

// registeredPatterns reads every route pattern the api package registers, from
// its source: mux.HandleFunc and mux.Handle with a literal pattern, and
// dualRoute, which registers the /api/vendors path and its /api/orgs alias.
// Each pattern is then checked against the real mux, so a registration this
// reading misses, or one it invents, fails the test that uses it.
func registeredPatterns(t *testing.T) []string {
	t.Helper()
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	direct := regexp.MustCompile(`mux\.Handle(?:Func)?\("([^"]+)"`)
	dual := regexp.MustCompile(`dualRoute\(mux, "([A-Z]+)", "([^"]+)"`)
	seen := map[string]bool{}
	for _, f := range files {
		if strings.HasSuffix(f, "_test.go") {
			continue
		}
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		for _, m := range direct.FindAllStringSubmatch(string(b), -1) {
			if strings.HasPrefix(m[1], "method+") {
				continue
			}
			seen[m[1]] = true
		}
		for _, m := range dual.FindAllStringSubmatch(string(b), -1) {
			seen[m[1]+" "+m[2]] = true
			seen[m[1]+" "+strings.Replace(m[2], "/api/vendors", "/api/orgs", 1)] = true
		}
	}
	var out []string
	for p := range seen {
		out = append(out, p)
	}
	sort.Strings(out)
	return out
}

// requestFor builds a request that the pattern matches, with each {wildcard}
// filled in.
func requestFor(pattern string) *http.Request {
	method, path, ok := strings.Cut(pattern, " ")
	if !ok {
		method, path = http.MethodPost, pattern
	}
	path = regexp.MustCompile(`\{[^}]+\}`).ReplaceAllString(path, "x1")
	return httptest.NewRequest(method, path, nil)
}

func TestEveryMutatingRouteHasAWriteClass(t *testing.T) {
	mux := (&Server{cfg: &config.Config{}}).mux()
	patterns := registeredPatterns(t)
	if len(patterns) < 100 {
		t.Fatalf("read only %d route patterns from the source; the reading is broken", len(patterns))
	}
	registered := map[string]bool{}
	for _, p := range patterns {
		if _, got := mux.Handler(requestFor(p)); got != p {
			t.Errorf("the source registers %q, but the mux resolves it to %q", p, got)
		}
		registered[writeClassKey(p)] = true
		if _, listed := routeWriteClasses[writeClassKey(p)]; !listed && mutatingPattern(p) {
			t.Errorf("%s writes and has no entry in routeWriteClasses: give it the class of its inventory row", p)
		}
	}
	for p, rc := range routeWriteClasses {
		if !registered[p] {
			t.Errorf("routeWriteClasses names %s, which the portal does not register", p)
		}
		if len(rc.classes) == 0 && !rc.none && !rc.hubOnly {
			t.Errorf("%s: the entry names no class, and is neither no-write nor hub-only", p)
		}
		if rc.row == "" {
			t.Errorf("%s: the entry names no inventory row", p)
		}
		for _, c := range rc.classes {
			if c == siteid.ClassDerivedState {
				t.Errorf("%s: a class 5 write is made only at the hub; mark it hubOnly", p)
			}
		}
	}
}

func TestWriteClassGate(t *testing.T) {
	reached := map[string]int{}
	stub := http.NewServeMux()
	for _, p := range []string{
		"POST /api/machines/enroll",                    // P9, class 2
		"POST /api/vendors/{vendor}/topics",            // P19, class 1, legacy path
		"POST /api/orgs/{vendor}/topics",               // P19, class 1
		"POST /api/machines/affiliation/repair",        // P13, class 5: hub only
		"POST /api/peering/lint",                       // writes nothing
		"GET /api/carriage/pods/{pod_slot}/generation", // P48: a read the store guards
		"GET /api/health",
		"POST /api/not-in-the-table",
	} {
		stub.HandleFunc(p, func(w http.ResponseWriter, _ *http.Request) {
			reached[p]++
			w.WriteHeader(http.StatusNoContent)
		})
	}
	do := func(id siteid.Identity, open siteid.WriteClasses, pattern string) *httptest.ResponseRecorder {
		s := &Server{cfg: &config.Config{}}
		s.SetWriteClasses(id, open)
		rr := httptest.NewRecorder()
		s.writeClassGate(stub).ServeHTTP(rr, requestFor(pattern))
		return rr
	}
	refused := func(t *testing.T, rr *httptest.ResponseRecorder, what string) {
		t.Helper()
		if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), `"error":"`+siteid.CodeWriteClassClosed+`"`) || !strings.Contains(rr.Body.String(), "site_b") {
			t.Fatalf("%s = %d %s; want 409 %s naming the site", what, rr.Code, rr.Body.String(), siteid.CodeWriteClassClosed)
		}
	}
	all := siteid.OpenClasses(1, 2, 3, 4, 5)
	b := siteid.Identity{Site: "site_b", Hub: "site_a"}

	t.Run("single-site and the hub accept every route", func(t *testing.T) {
		for _, id := range []siteid.Identity{{}, {Site: "site_a", Hub: "site_a"}} {
			for _, p := range []string{"POST /api/machines/affiliation/repair", "POST /api/not-in-the-table", "POST /api/orgs/{vendor}/topics"} {
				if rr := do(id, siteid.WriteClasses{}, p); rr.Code != http.StatusNoContent {
					t.Fatalf("%+v %s = %d, want it to reach the handler", id, p, rr.Code)
				}
			}
		}
	})
	t.Run("at another site a route of an open class writes", func(t *testing.T) {
		before := reached["POST /api/machines/enroll"]
		if rr := do(b, siteid.OpenClasses(2), "POST /api/machines/enroll"); rr.Code != http.StatusNoContent {
			t.Fatalf("site_b enroll with class 2 open = %d %s, want it to reach the handler", rr.Code, rr.Body.String())
		}
		if reached["POST /api/machines/enroll"] != before+1 {
			t.Fatal("the enrolment did not reach its handler")
		}
		for _, p := range []string{"POST /api/orgs/{vendor}/topics", "POST /api/vendors/{vendor}/topics"} {
			if rr := do(b, siteid.OpenClasses(1), p); rr.Code != http.StatusNoContent {
				t.Fatalf("site_b %s with class 1 open = %d, want it to reach the handler", p, rr.Code)
			}
		}
	})
	t.Run("at another site a closed class, class 5 and an unnamed route are refused alike", func(t *testing.T) {
		before := len(reached)
		counts := map[string]int{}
		for k, v := range reached {
			counts[k] = v
		}
		refused(t, do(b, siteid.OpenClasses(2), "POST /api/orgs/{vendor}/topics"), "site_b topics with only class 2 open")
		refused(t, do(b, siteid.WriteClasses{}, "POST /api/machines/enroll"), "site_b enroll with no class open")
		refused(t, do(b, all, "POST /api/machines/affiliation/repair"), "site_b affiliation repair with every class open")
		refused(t, do(b, all, "POST /api/not-in-the-table"), "site_b unnamed route with every class open")
		for k, v := range reached {
			if counts[k] != v {
				t.Fatalf("a refused write reached %s", k)
			}
		}
		if len(reached) != before {
			t.Fatal("a refused write reached a handler")
		}
	})
	t.Run("at another site reads and routes that write nothing pass", func(t *testing.T) {
		for _, p := range []string{"GET /api/health", "POST /api/peering/lint"} {
			if rr := do(b, siteid.WriteClasses{}, p); rr.Code != http.StatusNoContent {
				t.Fatalf("site_b %s = %d, want it to reach the handler", p, rr.Code)
			}
		}
		// P48 and P55 are reads that can write; the registry guards them
		// (owner site only, schema versions 23 and 16), so the gate leaves
		// every read to them, as before.
		if rr := do(b, siteid.WriteClasses{}, "GET /api/carriage/pods/{pod_slot}/generation"); rr.Code != http.StatusNoContent {
			t.Fatalf("site_b carriage generation with no class open = %d, want it to reach the handler", rr.Code)
		}
	})
}
