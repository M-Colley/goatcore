package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

const fixturePins = `components:
  zenoh-router:
    rollback: pin-revert
    mitigation:
      exposure: partner
      switch: firewall-close
      ports: [7447/tcp]
      degrades: Peered goatnets stop receiving this goatnet's data.
  netbird-mgmt:
    rollback: none
    mitigation:
      exposure: mesh
      switch: stop
      service: netbird-mgmt.service
      degrades: No peer can join or change the mesh.
  admit-audit:
    rollback: pin-revert
  ory-hydra:
    rollback: pin-revert
`

const fixtureSources = `upstreams:
  netbird: {ecosystem: Go, package: github.com/netbirdio/netbird, version_prefix: v, components: [netbird-mgmt]}
  ory-hydra: {deps: ory, version_fact: hydra_version, ecosystem: Go, package: github.com/ory/hydra/v2, version_prefix: v, components: [ory-hydra]}
lockfiles:
  crates/: [zenoh-router]
`

const fixtureCargo = `[[package]]
name = "zenoh"
version = "1.10.2"
source = "registry+https://github.com/rust-lang/crates.io-index"
`

// fakes is every outside service the watcher talks to, recording what it is sent.
type fakes struct {
	mu       sync.Mutex
	alerts   []Alert
	created  []map[string]any
	osvFail  bool
	tokenSaw []string
}

func (f *fakes) server(t *testing.T) *httptest.Server {
	mux := http.NewServeMux()
	files := map[string]string{
		"crates/Cargo.lock":               fixtureCargo,
		"ops/serve/requirements.txt":      "pyyaml==6.0.4\n",
		"ops/pins/fleet-pins.yaml":        fixturePins,
		"ops/advisory-watch/sources.yaml": fixtureSources,
		"ops/upstream/deps/netbird.yaml":  "name: netbird\nversion: \"0.85.0\"\n",
		"ops/upstream/deps/ory.yaml":      "name: ory\nversion: \"1.3.1\"\nfacts:\n  hydra_version: \"2.3.0\"\n",
		"ops/fuzz/requirements.txt":       "jinja2==2.0\n",
	}
	mux.HandleFunc("GET /gh/repos/zagros/goatcore/git/trees/main", func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		f.tokenSaw = append(f.tokenSaw, r.Header.Get("Authorization"))
		f.mu.Unlock()
		var tree []map[string]string
		for p := range files {
			tree = append(tree, map[string]string{"path": p, "type": "blob"})
		}
		tree = append(tree, map[string]string{"path": "ops/serve", "type": "tree"})
		_ = json.NewEncoder(w).Encode(map[string]any{"tree": tree, "truncated": false})
	})
	mux.HandleFunc("GET /gh/repos/zagros/goatcore/contents/", func(w http.ResponseWriter, r *http.Request) {
		p := strings.TrimPrefix(r.URL.Path, "/gh/repos/zagros/goatcore/contents/")
		if r.URL.Query().Get("ref") != "main" {
			http.Error(w, "ref", 400)
			return
		}
		body, ok := files[p]
		if !ok {
			http.NotFound(w, r)
			return
		}
		_, _ = io.WriteString(w, body)
	})
	mux.HandleFunc("GET /gh/repos/zagros/goatcore/issues", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("labels") != "advisory-watch" || r.URL.Query().Get("state") != "all" {
			http.Error(w, "query", 400)
			return
		}
		// GHSA-old was seen before; GHSA-ren was seen by its CVE id, before its GHSA was published.
		_ = json.NewEncoder(w).Encode([]map[string]any{{"title": issueTitle("GHSA-old", "")}, {"title": issueTitle("CVE-2026-0004", "")}})
	})
	mux.HandleFunc("POST /gh/repos/zagros/goatcore/issues", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		f.mu.Lock()
		f.created = append(f.created, body)
		f.mu.Unlock()
		w.WriteHeader(201)
		_, _ = io.WriteString(w, `{}`)
	})
	mux.HandleFunc("GET /gh/repos/zagros/goatcore/security-advisories", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("state") != "triage" {
			http.Error(w, "state", 400)
			return
		}
		_ = json.NewEncoder(w).Encode([]map[string]any{{"ghsa_id": "GHSA-tri", "summary": "never shown"}})
	})
	mux.HandleFunc("POST /osv/v1/querybatch", func(w http.ResponseWriter, r *http.Request) {
		if f.osvFail {
			http.Error(w, "down", http.StatusServiceUnavailable)
			return
		}
		var q struct {
			Queries []struct {
				Package struct{ Name, Ecosystem string }
				Version string
			}
		}
		_ = json.NewDecoder(r.Body).Decode(&q)
		var results []map[string]any
		for _, x := range q.Queries {
			var ids []map[string]string
			switch x.Package.Name + "@" + x.Version {
			case "zenoh@1.10.2":
				ids = append(ids, map[string]string{"id": "RUSTSEC-1"}, map[string]string{"id": "RUSTSEC-2"})
			case "pyyaml@6.0.4":
				ids = append(ids, map[string]string{"id": "GHSA-mod"}, map[string]string{"id": "GHSA-old"}, map[string]string{"id": "GHSA-ren"})
			case "github.com/netbirdio/netbird@v0.85.0":
				ids = append(ids, map[string]string{"id": "GHSA-kev"})
			case "github.com/ory/hydra/v2@v2.3.0":
				ids = append(ids, map[string]string{"id": "GHSA-hyd"}, map[string]string{"id": "GO-hyd"})
			case "jinja2@2.0":
				ids = append(ids, map[string]string{"id": "GHSA-crit"})
			}
			results = append(results, map[string]any{"vulns": ids})
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"results": results})
	})
	vulns := map[string]string{
		"RUSTSEC-1": `{"id":"RUSTSEC-1","summary":"router crash","severity":[{"type":"CVSS_V3","score":"CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}]}`,
		"GHSA-mod":  `{"id":"GHSA-mod","summary":"yaml thing","database_specific":{"severity":"MODERATE"}}`,
		"GHSA-old":  `{"id":"GHSA-old","summary":"old","database_specific":{"severity":"LOW"}}`,
		"GHSA-ren":  `{"id":"GHSA-ren","aliases":["CVE-2026-0004"],"summary":"renamed","database_specific":{"severity":"LOW"}}`,
		"GHSA-hyd":  `{"id":"GHSA-hyd","summary":"issuer bug","database_specific":{"severity":"HIGH"}}`,
		// The Go database's twin of GHSA-hyd: no severity of its own.
		"GO-hyd": `{"id":"GO-hyd","aliases":["GHSA-hyd","CVE-2026-0003"],"summary":"issuer bug"}`,
		// Rated by no record, and its alias is not in OSV.
		"RUSTSEC-2": `{"id":"RUSTSEC-2","aliases":["CVE-2026-0002"],"summary":"router leak"}`,
		"GHSA-crit": `{"id":"GHSA-crit","summary":"template escape","database_specific":{"severity":"CRITICAL"}}`,
		"GHSA-kev":  `{"id":"GHSA-kev","aliases":["CVE-2026-0001"],"summary":"mgmt bypass","database_specific":{"severity":"LOW"}}`,
	}
	mux.HandleFunc("GET /osv/v1/vulns/{id}", func(w http.ResponseWriter, r *http.Request) {
		body, ok := vulns[r.PathValue("id")]
		if !ok {
			http.NotFound(w, r)
			return
		}
		_, _ = io.WriteString(w, body)
	})
	mux.HandleFunc("GET /kev.json", func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.WriteString(w, `{"vulnerabilities":[{"cveID":"CVE-2026-0001"},{"cveID":"CVE-1999-0001"}]}`)
	})
	mux.HandleFunc("POST /am/api/v2/alerts", func(w http.ResponseWriter, r *http.Request) {
		var a []Alert
		if err := json.NewDecoder(r.Body).Decode(&a); err != nil {
			http.Error(w, err.Error(), 400)
			return
		}
		f.mu.Lock()
		f.alerts = append(f.alerts, a...)
		f.mu.Unlock()
	})
	srv := httptest.NewServer(mux)
	t.Cleanup(srv.Close)
	return srv
}

func cfgFor(srv *httptest.Server) Config {
	return Config{
		Repo: "zagros/goatcore", Ref: "main", Token: "t0ken",
		GitHubAPI: srv.URL + "/gh", OSVAPI: srv.URL + "/osv", KEVURL: srv.URL + "/kev.json",
		AlertmanagerURL: srv.URL + "/am", AlertTTL: 15 * time.Minute, IssueLabel: "advisory-watch",
	}
}

var now = time.Date(2026, 12, 16, 10, 0, 0, 0, time.UTC)

func byAdvisory(alerts []Alert) map[string]Alert {
	out := map[string]Alert{}
	for _, a := range alerts {
		out[a.Labels["advisory"]+"/"+a.Labels["component"]] = a
	}
	return out
}

func TestARunPagesOpensIssuesAndReportsTriage(t *testing.T) {
	f := &fakes{}
	srv := f.server(t)
	rep, err := Run(context.Background(), cfgFor(srv), srv.Client(), now)
	if err != nil {
		t.Fatal(err)
	}

	got := byAdvisory(f.alerts)
	keys := make([]string, 0, len(got))
	for k := range got {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	// GHSA-crit is critical but no component ships ops/fuzz: an issue, not a page.
	// GO-hyd is GHSA-hyd's twin: one page, by the GHSA id. RUSTSEC-2 (alias CVE-2026-0002, which
	// OSV does not hold) has no rating anywhere
	// and zenoh-router ships it: it pages by its CVE id, and says its severity is unknown.
	want := []string{"CVE-2026-0002/zenoh-router", "GHSA-hyd/ory-hydra", "GHSA-kev/netbird-mgmt", "GHSA-tri/", "RUSTSEC-1/zenoh-router"}
	if strings.Join(keys, " ") != strings.Join(want, " ") {
		t.Fatalf("alerts %v, want %v", keys, want)
	}

	r := got["RUSTSEC-1/zenoh-router"]
	if r.Labels["severity"] != "critical" || r.Labels["alertname"] != "AdvisoryAffectsShippedComponent" {
		t.Errorf("labels %v", r.Labels)
	}
	for k, w := range map[string]string{
		"switch":   "firewall-close",
		"degrades": "Peered goatnets stop receiving this goatnet's data.",
		"mitigate": "goatbuilder mitigate zenoh-router --reason RUSTSEC-1 --ack <you>",
	} {
		if r.Annotations[k] != w {
			t.Errorf("annotation %s = %q, want %q", k, r.Annotations[k], w)
		}
	}
	if !strings.Contains(r.Annotations["summary"], "zenoh 1.10.2") || !strings.Contains(r.Annotations["summary"], "crates/Cargo.lock") {
		t.Errorf("summary %q names neither the package nor its source", r.Annotations["summary"])
	}
	if !r.EndsAt.Equal(now.Add(15 * time.Minute)) {
		t.Errorf("endsAt %v", r.EndsAt)
	}

	if k := got["GHSA-kev/netbird-mgmt"]; k.Annotations["exploited"] != "yes" || k.Annotations["switch"] != "stop" {
		t.Errorf("exploited low advisory: %v", k.Annotations)
	}
	if h := got["GHSA-hyd/ory-hydra"]; h.Annotations["switch"] != "" || !strings.Contains(h.Annotations["mitigate"], "no mitigation stanza") || !strings.Contains(h.Annotations["summary"], "v2.3.0") {
		t.Errorf("a component with no stanza: %v", h.Annotations)
	}
	hyd := 0
	for _, a := range f.alerts {
		if a.Labels["advisory"] == "GO-hyd" {
			t.Errorf("GO-hyd paged on its own: %v", a.Labels)
		}
		if a.Labels["advisory"] == "GHSA-hyd" {
			hyd++
		}
	}
	if h := got["GHSA-hyd/ory-hydra"]; hyd != 1 || h.Annotations["aliases"] != "CVE-2026-0003, GO-hyd" || strings.Count(h.Annotations["summary"], "v2.3.0") != 1 {
		t.Errorf("GHSA-hyd and its twin: %d pages, %v", hyd, h.Annotations)
	}
	if u := got["CVE-2026-0002/zenoh-router"]; u.Annotations["aliases"] != "RUSTSEC-2" || u.Annotations["advisory_severity"] != "unknown" || !strings.Contains(u.Annotations["summary"], "severity unknown") {
		t.Errorf("an unrated flaw in a shipped component: %v", u.Annotations)
	}

	tri := got["GHSA-tri/"]
	if tri.Labels["alertname"] != "SecurityReportInTriage" {
		t.Errorf("triage labels %v", tri.Labels)
	}
	for k, v := range tri.Annotations {
		if strings.Contains(v, "never shown") {
			t.Errorf("triage annotation %s carries the report's text", k)
		}
	}

	if len(f.created) != 2 {
		t.Fatalf("issues created %v, want two (GHSA-crit, GHSA-mod; GHSA-old exists, GHSA-ren exists by its CVE id)", f.created)
	}
	if t0, t1 := f.created[0]["title"], f.created[1]["title"]; t0 != issueTitle("GHSA-crit", "") || t1 != issueTitle("GHSA-mod", "") {
		t.Errorf("issue titles %v, %v", t0, t1)
	}
	if body, _ := f.created[1]["body"].(string); !strings.Contains(body, "ops/serve/requirements.txt") || !strings.Contains(body, "https://osv.dev/vulnerability/GHSA-mod") {
		t.Errorf("issue body %q", body)
	}
	for _, is := range f.created {
		if body, _ := is["body"].(string); strings.Contains(body, "not critical") || !strings.Contains(body, "No page was sent: ") {
			t.Errorf("issue body says why no page went only as the case holds: %q", body)
		}
	}
	if body, _ := f.created[0]["body"].(string); !strings.Contains(body, "no fleet-pins component ships the package") {
		t.Errorf("GHSA-crit issue %q", body)
	}

	if rep.Paged != 5 || rep.IssuesOpened != 2 {
		t.Errorf("report %+v", rep)
	}
	for _, a := range f.tokenSaw {
		if a != "Bearer t0ken" {
			t.Errorf("GitHub saw Authorization %q", a)
		}
	}
}

func TestADryRunPostsNothing(t *testing.T) {
	f := &fakes{}
	srv := f.server(t)
	c := cfgFor(srv)
	c.DryRun = true
	rep, err := Run(context.Background(), c, srv.Client(), now)
	if err != nil {
		t.Fatal(err)
	}
	if len(f.alerts) != 0 || len(f.created) != 0 {
		t.Fatalf("dry run posted %d alerts and %d issues", len(f.alerts), len(f.created))
	}
	if rep.Paged != 5 || rep.IssuesOpened != 2 {
		t.Errorf("dry run report %+v", rep)
	}
}

func TestAnUnreachableAdvisorySourceFailsTheRunAndPagesNothing(t *testing.T) {
	f := &fakes{osvFail: true}
	srv := f.server(t)
	_, err := Run(context.Background(), cfgFor(srv), srv.Client(), now)
	if err == nil || !strings.Contains(err.Error(), "osv") {
		t.Fatalf("err %v, want an OSV error", err)
	}
	if len(f.alerts) != 0 || len(f.created) != 0 {
		t.Fatal("a failed run posted")
	}
}

func TestConfigNamesWhatIsMissing(t *testing.T) {
	env := map[string]string{}
	_, err := configFrom(func(k string) string { return env[k] })
	for _, k := range []string{"ADVISORY_WATCH_REPO", "ADVISORY_WATCH_TOKEN_FILE", "ADVISORY_WATCH_ALERTMANAGER_URL"} {
		if err == nil || !strings.Contains(err.Error(), k) {
			t.Errorf("error %v does not name %s", err, k)
		}
	}
	env = map[string]string{"ADVISORY_WATCH_REPO": "zagros/goatcore", "ADVISORY_WATCH_TOKEN_FILE": "/nonexistent/token", "ADVISORY_WATCH_ALERTMANAGER_URL": "http://192.0.2.1:9093"}
	if _, err = configFrom(func(k string) string { return env[k] }); err == nil || !strings.Contains(err.Error(), "/nonexistent/token") {
		t.Errorf("an unreadable token file: %v", err)
	}
}

func TestAliasesFoldIntoOneFlawRatedByItsHighestRecord(t *testing.T) {
	vulns := map[string]Vuln{
		// GO-x names only the CVE; GHSA-x names the CVE: all three are one flaw.
		"GO-x":   {ID: "GO-x", Aliases: []string{"CVE-2026-0009"}},
		"GHSA-x": {ID: "GHSA-x", Aliases: []string{"CVE-2026-0009"}, DatabaseSpecific: map[string]any{"severity": "MODERATE"}},
		"CVE-2026-0009": {ID: "CVE-2026-0009", Severity: []Sev{{Type: "CVSS_V3",
			Score: "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}}},
		"GO-y": {ID: "GO-y"},
	}
	g := foldAliases(vulns)
	if g["GO-x"] != g["GHSA-x"] || g["GO-x"] != g["CVE-2026-0009"] || g["GO-y"] == g["GO-x"] {
		t.Fatalf("groups: GO-x %p GHSA-x %p CVE %p GO-y %p", g["GO-x"], g["GHSA-x"], g["CVE-2026-0009"], g["GO-y"])
	}
	x := g["GO-x"]
	if x.ID != "GHSA-x" || x.severity() != "high" || strings.Join(x.aliases(), " ") != "CVE-2026-0009 GO-x" {
		t.Errorf("flaw %s, severity %s, aliases %v", x.ID, x.severity(), x.aliases())
	}
	if !x.exploited(map[string]bool{"CVE-2026-0009": true}) {
		t.Error("a KEV entry for any id of the flaw marks it exploited")
	}
	if y := g["GO-y"]; y.ID != "GO-y" || y.severity() != "unknown" {
		t.Errorf("an unrated flaw: %s %s", y.ID, y.severity())
	}
}
