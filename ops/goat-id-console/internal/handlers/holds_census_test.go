package handlers

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The census band on /holds names each live machine the inventory on main does
// not declare, says which commit the declared set came from, and never reads a
// missing or unread report as "every machine is declared".
func TestHoldsPage_CensusBand(t *testing.T) {
	report := func(t *testing.T, body string) string {
		t.Helper()
		p := filepath.Join(t.TempDir(), "census.json")
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
		return p
	}
	findings := `{"schema":"goat.census-report/v1","goatnet":"zagros","checked_at":"2099-01-01T00:00:00Z","read":true,
	  "declared_from":{"commit":"0123456789abcdef0123","ref":"origin/main","rendered_at":"2026-12-04T09:00:00Z"},
	  "infra_group":"ZAGROS-INFRA","peers_judged":4,"peers_not_judged":31,
	  "undeclared_mesh_peers":[{"name":"mgmt-zagros-c-01","ip":"100.127.3.10","id":"p-c-01","reason":"no inventory record"}],
	  "spock_read":true,"spock_databases":["netbird"],
	  "undeclared_spock_nodes":[{"node":"zagros_c","databases":["netbird"]}]}`
	clean := `{"schema":"goat.census-report/v1","goatnet":"zagros","checked_at":"2099-01-01T00:00:00Z","read":true,
	  "declared_from":{"commit":"0123456789abcdef0123","ref":"origin/main","rendered_at":"2026-12-04T09:00:00Z"},
	  "infra_group":"ZAGROS-INFRA","peers_judged":4,"peers_not_judged":31,"spock_read":false}`
	staleClean := strings.Replace(clean, "2099-01-01T00:00:00Z", "2020-01-01T00:00:00Z", 1)
	staleFindings := strings.Replace(findings, "2099-01-01T00:00:00Z", "2020-01-01T00:00:00Z", 1)
	unread := `{"schema":"goat.census-report/v1","goatnet":"zagros","checked_at":"2099-01-01T00:00:00Z","read":false,
	  "unread_reason":"the mesh could not be read at https://netbird.zagros.example.org: timed out"}`

	for _, tc := range []struct {
		name    string
		path    func(t *testing.T) string
		want    []string
		notWant []string
	}{
		{"findings", func(t *testing.T) string { return report(t, findings) },
			[]string{`id="census-findings"`, "2 live machines are on this goatnet that no record in the inventory on main accounts for", "no inventory record",
				"mgmt-zagros-c-01", "100.127.3.10", "<code>zagros_c</code>", "<code>0123456789ab</code> on origin/main at 2026-12-04T09:00:00Z",
				"31 peers outside it not judged"},
			[]string{`id="census-clean"`, `id="census-stale"`}},
		{"clean", func(t *testing.T) string { return report(t, clean) },
			[]string{`id="census-clean"`, "Every judged peer is declared", "no Spock node read on this host", "<code>0123456789ab</code>"},
			[]string{`id="census-findings"`}},
		{"stale and clean is stale, never clean", func(t *testing.T) string { return report(t, staleClean) },
			[]string{`id="census-stale-result"`, "The last census ran at 2020-01-01T00:00:00Z", "is not a current result"},
			[]string{`id="census-clean"`, "Every judged peer", `id="census-findings"`}},
		{"stale findings stay listed, marked as of their time", func(t *testing.T) string { return report(t, staleFindings) },
			[]string{`id="census-findings"`, "As of 2020-01-01T00:00:00Z: 2 live machines", "mgmt-zagros-c-01", `id="census-stale"`},
			[]string{`id="census-clean"`}},
		{"garbled time is broken, never clean", func(t *testing.T) string {
			return report(t, strings.Replace(clean, "2099-01-01T00:00:00Z", "yesterday", 1))
		},
			[]string{`id="census-broken"`, `checked_at &#34;yesterday&#34;`},
			[]string{`id="census-clean"`}},
		{"unread is not clean", func(t *testing.T) string { return report(t, unread) },
			[]string{`id="census-unread"`, "the mesh could not be read", "it is not a clean result"},
			[]string{`id="census-clean"`, `id="census-findings"`}},
		{"no report on this host", func(t *testing.T) string { return filepath.Join(t.TempDir(), "census.json") },
			[]string{`id="census-noreport"`, "is not known"},
			[]string{`id="census-clean"`}},
		{"unset", func(*testing.T) string { return "" },
			[]string{`id="census-unset"`},
			[]string{`id="census-clean"`}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := holdsFixtureServer(t)
			s.Cfg.HoldRecordsPath = filepath.Clean(holdRecordsFixturePath)
			holdsFakeNetBird(t, s, holdsFixturePeers())
			s.Cfg.CensusReportPath = tc.path(t)
			code, body := getHolds(t, s, "/holds", "ADMINS")
			if code != 200 {
				t.Fatalf("GET /holds = %d", code)
			}
			for _, w := range tc.want {
				if !strings.Contains(body, w) {
					t.Errorf("band missing %q", w)
				}
			}
			for _, w := range tc.notWant {
				if strings.Contains(body, w) {
					t.Errorf("band holds %q", w)
				}
			}
		})
	}
}
