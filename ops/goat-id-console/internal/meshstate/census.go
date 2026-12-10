package meshstate

// The census band on /holds: machine-provenance-guard's census report
// (ops/scripts/host-census-reconcile.py, census.json in the guard's report
// directory), which names every live machine, an infra-group mesh peer or a
// node in spock.node, that the inventory on main does not declare. The guard
// writes it hourly on the management host; the console only reads it.

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"time"
)

// CensusStaleAfter is how old a census report may be before the band says the
// guard has not completed a run since. The guard runs hourly; three missed
// runs is the same bound as its MachineProvenanceGuardStale alert.
const CensusStaleAfter = 3 * time.Hour

// CensusPeer is one undeclared mesh peer.
type CensusPeer struct {
	Name string `json:"name"`
	IP   string `json:"ip"`
	ID   string `json:"id"`
	// Reason says why the peer is not the declared host: no inventory
	// record, a declared name at another mesh address, or one of several
	// live peers matching one declared host.
	Reason string `json:"reason"`
}

// CensusNode is one undeclared Spock node and the databases it is in.
type CensusNode struct {
	Node      string   `json:"node"`
	Databases []string `json:"databases"`
}

// CensusDeclaredFrom is where the declared set was read: the commit of the
// inventory on main, and when.
type CensusDeclaredFrom struct {
	Commit     string `json:"commit"`
	Ref        string `json:"ref"`
	RenderedAt string `json:"rendered_at"`
}

// CensusReport is census.json (schema goat.census-report/v1).
type CensusReport struct {
	Schema       string             `json:"schema"`
	Goatnet      string             `json:"goatnet"`
	CheckedAt    string             `json:"checked_at"`
	Read         bool               `json:"read"`
	UnreadReason string             `json:"unread_reason"`
	DeclaredFrom CensusDeclaredFrom `json:"declared_from"`
	InfraGroup   string             `json:"infra_group"`
	PeersJudged  int                `json:"peers_judged"`
	NotJudged    int                `json:"peers_not_judged"`
	Peers        []CensusPeer       `json:"undeclared_mesh_peers"`
	SpockRead    bool               `json:"spock_read"`
	SpockDBs     []string           `json:"spock_databases"`
	Nodes        []CensusNode       `json:"undeclared_spock_nodes"`
	OffMesh      []string           `json:"declared_off_mesh"`
}

// The band's states. Each renders differently; none of them reads as "every
// machine is declared" except CensusClean.
const (
	CensusUnset    = "unset"    // this console is given no report path
	CensusNoReport = "noreport" // no report on this host: the guard has not run here
	CensusBroken   = "broken"   // the file is there and cannot be parsed
	CensusUnread   = "unread"   // the guard ran and could not read a source
	CensusFindings = "findings" // undeclared machines
	CensusStale    = "stale"    // read, nothing undeclared, but older than CensusStaleAfter: not a current result
	CensusClean    = "clean"    // read recently, and nothing undeclared
)

// CensusView is the template-facing band.
type CensusView struct {
	State  string
	Detail string
	Report CensusReport
	// CheckedAtText / DeclaredAtText are the report's times as written, UTC.
	CheckedAtText  string
	DeclaredAtText string
	// CommitShort is the declared set's commit, 12 characters.
	CommitShort string
	// Stale says the report is older than CensusStaleAfter.
	Stale    bool
	AgeHours int
}

// Undeclared is the number of undeclared machines in the report.
func (v CensusView) Undeclared() int { return len(v.Report.Peers) + len(v.Report.Nodes) }

// ReadCensus loads the census report at path and grades it for the band.
// It never returns an error: each failure is a state the band names.
func ReadCensus(path string, now time.Time) CensusView {
	if path == "" {
		return CensusView{State: CensusUnset, Detail: "CENSUS_REPORT_PATH is unset"}
	}
	raw, err := os.ReadFile(path)
	if errors.Is(err, fs.ErrNotExist) {
		return CensusView{State: CensusNoReport, Detail: fmt.Sprintf("%s does not exist", path)}
	}
	if err != nil {
		return CensusView{State: CensusBroken, Detail: err.Error()}
	}
	var r CensusReport
	if err := json.Unmarshal(raw, &r); err != nil {
		return CensusView{State: CensusBroken, Detail: fmt.Sprintf("census report unreadable: %v", err)}
	}
	if r.Schema != "goat.census-report/v1" {
		return CensusView{State: CensusBroken, Detail: fmt.Sprintf("census report has schema %q, not goat.census-report/v1", r.Schema)}
	}
	v := CensusView{Report: r, CheckedAtText: r.CheckedAt, DeclaredAtText: r.DeclaredFrom.RenderedAt}
	if c := r.DeclaredFrom.Commit; len(c) > 12 {
		v.CommitShort = c[:12]
	} else {
		v.CommitShort = c
	}
	// A report whose time cannot be read cannot be shown as current.
	t, err := time.Parse(time.RFC3339, r.CheckedAt)
	if err != nil {
		return CensusView{State: CensusBroken, Detail: fmt.Sprintf("census report checked_at %q is not an RFC 3339 time", r.CheckedAt)}
	}
	if age := now.Sub(t); age > CensusStaleAfter {
		v.Stale = true
		v.AgeHours = int(age.Hours())
	}
	switch {
	case !r.Read:
		v.State = CensusUnread
		v.Detail = r.UnreadReason
	case v.Undeclared() > 0:
		// Findings stay listed when the report is old; the band marks them
		// as of CheckedAtText.
		v.State = CensusFindings
	case v.Stale:
		v.State = CensusStale
	default:
		v.State = CensusClean
	}
	return v
}
