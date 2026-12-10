package meshstate

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// writeCensus writes body as census.json in a fresh directory.
func writeCensus(t *testing.T, body string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "census.json")
	if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	return p
}

var censusNow = time.Date(2026, time.December, 10, 12, 0, 0, 0, time.UTC)

// The measured case: a joiner site live on the mesh and in spock.node while
// the inventory on main does not declare it.
const censusFindings = `{
  "schema": "goat.census-report/v1", "goatnet": "zagros",
  "checked_at": "2026-12-10T11:17:00Z", "read": true,
  "declared_from": {"commit": "0123456789abcdef0123", "ref": "origin/main", "rendered_at": "2026-12-04T09:00:00Z"},
  "infra_group": "ZAGROS-INFRA", "peers_judged": 4, "peers_not_judged": 31,
  "undeclared_mesh_peers": [{"name": "mgmt-zagros-c-01", "ip": "100.127.3.10", "id": "p-c-01"}],
  "declared_off_mesh": [],
  "spock_read": true, "spock_databases": ["netbird"],
  "undeclared_spock_nodes": [{"node": "zagros_c", "databases": ["netbird"]}]
}`

func TestReadCensus(t *testing.T) {
	for _, tc := range []struct {
		name   string
		path   func(t *testing.T) string
		state  string
		count  int
		stale  bool
		commit string
	}{
		{"unset", func(*testing.T) string { return "" }, CensusUnset, 0, false, ""},
		{"no report on this host", func(t *testing.T) string { return filepath.Join(t.TempDir(), "census.json") }, CensusNoReport, 0, false, ""},
		{"not JSON", func(t *testing.T) string { return writeCensus(t, "{") }, CensusBroken, 0, false, ""},
		{"another schema", func(t *testing.T) string { return writeCensus(t, `{"schema":"x","read":true}`) }, CensusBroken, 0, false, ""},
		{"unread", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","checked_at":"2026-12-10T11:17:00Z","read":false,"unread_reason":"the mesh could not be read"}`)
		}, CensusUnread, 0, false, ""},
		{"findings", func(t *testing.T) string { return writeCensus(t, censusFindings) }, CensusFindings, 2, false, "0123456789ab"},
		{"clean", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","checked_at":"2026-12-10T11:17:00Z","read":true,
			  "declared_from":{"commit":"abc","ref":"origin/main","rendered_at":"2026-12-04T09:00:00Z"},
			  "infra_group":"ZAGROS-INFRA","peers_judged":3,"peers_not_judged":2}`)
		}, CensusClean, 0, false, "abc"},
		{"a garbled checked_at is broken, never fresh", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","checked_at":"yesterday","read":true}`)
		}, CensusBroken, 0, false, ""},
		{"an empty checked_at is broken", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","read":true}`)
		}, CensusBroken, 0, false, ""},
		{"an old clean report is stale, never clean", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","checked_at":"2026-12-10T05:00:00Z","read":true}`)
		}, CensusStale, 0, true, ""},
		{"old report keeps its findings and says it is old", func(t *testing.T) string {
			return writeCensus(t, `{"schema":"goat.census-report/v1","checked_at":"2026-12-10T05:00:00Z","read":true,
			  "undeclared_mesh_peers":[{"name":"mgmt-zagros-c-01"}]}`)
		}, CensusFindings, 1, true, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			v := ReadCensus(tc.path(t), censusNow)
			if v.State != tc.state || v.Undeclared() != tc.count || v.Stale != tc.stale || v.CommitShort != tc.commit {
				t.Fatalf("ReadCensus = state %q, %d undeclared, stale %v, commit %q; want %q, %d, %v, %q (detail %q)",
					v.State, v.Undeclared(), v.Stale, v.CommitShort, tc.state, tc.count, tc.stale, tc.commit, v.Detail)
			}
			if tc.state == CensusBroken && tc.name == "a garbled checked_at is broken, never fresh" && !strings.Contains(v.Detail, `"yesterday"`) {
				t.Fatalf("detail %q does not name the bad checked_at", v.Detail)
			}
			if (tc.state == CensusUnset || tc.state == CensusNoReport || tc.state == CensusBroken || tc.state == CensusUnread) && v.Detail == "" {
				t.Fatalf("state %q carries no detail for the band", v.State)
			}
		})
	}
}
