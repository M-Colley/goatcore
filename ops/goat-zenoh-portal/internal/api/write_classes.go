package api

import (
	"encoding/json"
	"net/http"
	"strconv"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/siteid"
)

// The write-class switch (ADR 1165; docs/design/island-mode-multi-writer.md
// §9.2).
//
// A goatnet opens write classes one at a time, at every site, through
// island_write_classes; the portal receives the list as
// GOAT_ISLAND_WRITE_CLASSES. The deploy refuses a class that has not passed
// gate G3 (ops/ansible/tasks/assert-island-write-class-g3.yml). The hub
// accepts every write. At any other site a write route is accepted only when
// every class its entry names is open; a class 5 route, and a route with no
// entry, are refused whatever the list holds. A refusal is HTTP 409
// write_class_closed, made before the handler runs, so nothing is written.
// A single-site portal (no GOAT_SITE) ignores the setting.
//
// routeWriteClasses is the one table that says which class each write route
// is, taken from the P rows of docs/design/island-mode-write-inventory.md.
// Every mutating route the portal registers must be in it:
// TestEveryMutatingRouteHasAWriteClass fails when one is not. Reads are not
// gated: the two reads that can write (P48, P55) are guarded in the registry,
// which numbers a generation and archives a rule only at the owner site.

// Short names for the classes of design §3.
const (
	cNew    = siteid.ClassNewRows       // 1: new rows
	cOwned  = siteid.ClassOwnedRecord   // 2: changes to an owned record
	cRevoke = siteid.ClassRevocation    // 3: revocations
	cUnique = siteid.ClassUniqueByValue // 4: unique by value
)

// routeClass says what a route writes.
type routeClass struct {
	// classes must ALL be open for the route to be accepted away from the hub.
	classes []int
	// none: the route writes no replicated store. Accepted at every site.
	none bool
	// hubOnly: no class opens this write; it is made at the hub (class 5,
	// global derived state, and writes not yet moved off the replicated
	// registry).
	hubOnly bool
	// row names the inventory rows the entry was read from.
	row string
}

func cls(row string, classes ...int) routeClass { return routeClass{classes: classes, row: row} }
func noWrite(why string) routeClass             { return routeClass{none: true, row: why} }
func hubOnly(row string) routeClass             { return routeClass{hubOnly: true, row: row} }

// routeWriteClasses maps a route pattern, as registered in mux, to its class.
// A route registered under both /api/vendors and /api/orgs (dualRoute) is
// listed once, by its /api/orgs pattern. A path the inventory marks with a
// shape rather than a class takes the class design §9.2 gives the shape, or
// all the classes it touches.
var routeWriteClasses = map[string]routeClass{
	// --- sessions and the peering workbench: nothing replicated
	"POST /api/browser-session":      noWrite("a browser session, held in this process"),
	"DELETE /api/browser-session":    noWrite("a browser session, held in this process"),
	"POST /api/peering/lint":         noWrite("lints a pasted config"),
	"POST /api/peering/diagnose-log": noWrite("reads a pasted log"),
	"POST /api/peering/probe-result": noWrite("reads a pasted probe result"),
	"POST /api/access/peers":         noWrite("reads a batch of peers"),

	// --- orgs. A new org takes a slot (P1, class 2); on a goatnet with no
	// slot pool it is unique by name (P2, class 4): both must be open.
	"POST /api/orgs":                      cls("P1, P2", cOwned, cUnique),
	"PATCH /api/orgs/{vendor}":            cls("P3", cOwned),
	"POST /api/orgs/{vendor}/sponsorship": cls("P4", cOwned),
	"PUT /api/orgs/{vendor}/labels":       cls("P5", cOwned),
	"DELETE /api/orgs/{vendor}":           cls("P8", cRevoke),
	"POST /api/orgs/collect":              cls("P7", cOwned),
	// A rotation (shape X1) writes a new key row and retires the old ones
	// with a revocation row, in one transaction.
	"POST /api/orgs/{vendor}/rotate": cls("P6 (X1)", cNew, cRevoke),
	"POST /api/orgs/{vendor}/rekey":  cls("P6 (X1)", cNew, cRevoke),
	"POST /api/orgs/rotate":          cls("P6 (X1)", cNew, cRevoke),
	// The org's own edits (shape X7) are class 2, owned by the org's key.
	"PUT /api/orgs/{vendor}/envelope": cls("P18 (X7)", cOwned),

	// --- topics. An import creates topics (P19) and edits existing ones
	// (P20, P21).
	"POST /api/orgs/{vendor}/topics":                        cls("P19", cNew),
	"POST /api/orgs/{vendor}/topics/import":                 cls("P19, P20, P21 (X7)", cNew, cOwned),
	"PATCH /api/orgs/{vendor}/topics/{id}":                  cls("P20 (X7)", cOwned),
	"DELETE /api/orgs/{vendor}/topics/{id}":                 cls("P21 (X7)", cOwned),
	"POST /api/orgs/{vendor}/topics/{id}/schemas":           cls("P22", cNew),
	"PUT /api/orgs/{vendor}/topics/{id}/examples/{lang}":    cls("P23 (X7)", cOwned),
	"DELETE /api/orgs/{vendor}/topics/{id}/examples/{lang}": cls("P23 (X7)", cOwned),

	// --- machines
	"POST /api/machines/enroll":            cls("P9", cOwned),
	"POST /api/machines/enroll-bulk":       cls("P9", cOwned),
	"POST /api/machines/{anchor}/mesh-key": cls("P10", cNew),
	// A revoke that acts only on what this site can list (shape X5).
	"DELETE /api/machines/{anchor}": cls("P11 (X5)", cRevoke),
	// A quota grant can raise and lower (shape X6): classes 2 and 3.
	"POST /api/machines/grant":              cls("P12 (X6)", cOwned, cRevoke),
	"POST /api/machines/affiliation/repair": hubOnly("P13, class 5"),

	// --- slots and budgets
	"PUT /api/slots/{anchor}/identity":  cls("P14", cOwned),
	"PUT /api/slots/{anchor}/custody":   cls("P15", cOwned),
	"PUT /api/slots/{anchor}/lifecycle": cls("P16", cOwned),
	"PUT /api/budget-grants/{owner}":    cls("P17", cOwned),
	"DELETE /api/budget-grants/{owner}": cls("P17", cOwned),

	// --- data access
	"POST /api/access/requests":              cls("P24", cNew),
	"POST /api/access/requests/{id}/approve": cls("P25", cOwned),
	"POST /api/access/requests/{id}/decline": cls("P25", cOwned),
	"POST /api/access/grants":                cls("P26", cNew),
	"POST /api/access/co-publish":            cls("P26", cNew),
	"POST /api/access/grants/{id}/revoke":    cls("P27", cRevoke),
	// The first pool's handle is derived from the org (shape X8, built).
	"POST /api/access/multipub-topics": cls("P28 (X8)", cNew),
	"POST /api/access/govern-admins":   cls("P29", cNew),
	// The last-admin check is an invariant across rows (shape X3): class 4.
	"POST /api/access/govern-admins/{id}/remove": cls("P30 (X3)", cUnique),
	"POST /api/access/probation":                 cls("P31", cUnique),
	"POST /api/access/probation/{id}/decide":     cls("P32", cOwned),

	// --- trashgoat specs: kept at the hub until the table moves to
	// portal_local (design §3.2).
	"POST /api/admin/trashgoat/specs":               hubOnly("P33"),
	"PATCH /api/admin/trashgoat/specs/{id}":         hubOnly("P33"),
	"DELETE /api/admin/trashgoat/specs/{id}":        hubOnly("P33"),
	"POST /api/admin/trashgoat/specs/{id}/activate": hubOnly("P33"),
	"POST /api/admin/trashgoat/specs/{id}/pause":    hubOnly("P33"),
	"POST /api/admin/trashgoat/specs/{id}/retire":   hubOnly("P33"),
	"POST /api/admin/trashgoat/specs/{id}/cleanse":  hubOnly("P33"),

	// --- carriage. A pod's registration also writes its org rule (P51,
	// class 4); a rule of kind org is class 4 too.
	"POST /api/carriage/pods":                   cls("P47, P51", cOwned, cUnique),
	"POST /api/carriage/pods/{pod_slot}/ledger": cls("P59", cNew),
	"POST /api/carriage/rules":                  cls("P50, P51", cNew, cUnique),
	"POST /api/carriage/rules/{id}/accept":      cls("P52", cOwned),
	"POST /api/carriage/rules/{id}/extend":      cls("P52", cOwned),
	"POST /api/carriage/rules/{id}/revoke":      cls("P53", cRevoke),
	"POST /api/carriage/rules/{id}/reactivate":  cls("P54", cNew),
	"PUT /api/carriage/sources/{slot}/org-rule": cls("P57", cOwned),
	// Ratifying a local rule's decision; a ratified revoke is class 3 (P53),
	// a ratified allow class 1 (P50, P56).
	"POST /api/carriage/local-rules/{id}/ratify": cls("P60, P50, P53, P56", cNew, cOwned, cRevoke),
	"POST /api/carriage/local-rules/{id}/lapse":  cls("P60", cOwned),
	// Probation entries of kind peer: site-local tables (schema version 29),
	// in no replication set, so accepted at every site.
	"POST /api/access/probation/peer/readings":                  noWrite("P61: site-local probation_peer"),
	"POST /api/access/probation/peer/{id}/approve-first-notice": noWrite("P62: site-local probation_peer"),
	"POST /api/access/probation/peer/{id}/cure-by":              noWrite("P62: site-local probation_peer"),
	"POST /api/access/probation/peer/{id}/close":                noWrite("P62: site-local probation_peer"),
}

// writeClassKey is the table key of a registered pattern: the /api/orgs form
// of a legacy /api/vendors pattern.
func writeClassKey(pattern string) string {
	return strings.Replace(pattern, " /api/vendors", " /api/orgs", 1)
}

// mutatingPattern reports whether a route pattern names a method that writes.
func mutatingPattern(pattern string) bool {
	method, _, ok := strings.Cut(pattern, " ")
	if !ok {
		return true // no method: the route takes every method
	}
	switch method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
		return false
	}
	return true
}

// SetWriteClasses records this portal's site and the classes open at every
// site, for the gate Routes puts in front of the route table. Call it before
// Routes. Unset, the portal runs as a single site and accepts every write.
func (s *Server) SetWriteClasses(site siteid.Identity, open siteid.WriteClasses) {
	s.site, s.openClasses = site, open
}

// writeClassGate refuses, at a site that is not the hub, a write whose class
// is not open, before mux runs its handler.
func (s *Server) writeClassGate(mux *http.ServeMux) http.Handler {
	if s.site.SingleSite() || s.site.IsHub() {
		return mux
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, pattern := mux.Handler(r)
		if pattern != "" {
			if reason := s.writeClassRefusal(pattern); reason != "" {
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(http.StatusConflict)
				_ = json.NewEncoder(w).Encode(map[string]string{ //nolint:errcheck // response delivery is best-effort
					"error":   siteid.CodeWriteClassClosed,
					"message": reason,
				})
				return
			}
		}
		mux.ServeHTTP(w, r)
	})
}

// writeClassRefusal returns why a request to pattern is refused at this site,
// or "" when it is accepted.
func (s *Server) writeClassRefusal(pattern string) string {
	rc, listed := routeWriteClasses[writeClassKey(pattern)]
	if !listed && !mutatingPattern(pattern) {
		return ""
	}
	where := "this portal runs at site " + s.site.Site + ", which is not the hub (" + s.site.Hub + ")"
	switch {
	case !listed:
		return where + ", and " + pattern + " has no write class, so it is accepted only at the hub"
	case rc.none:
		return ""
	case rc.hubOnly:
		return where + ": this write (inventory " + rc.row + ") is made only at the hub"
	}
	var closed []string
	for _, c := range rc.classes {
		if !s.openClasses.Open(c) {
			closed = append(closed, strconv.Itoa(c))
		}
	}
	if len(closed) == 0 {
		return ""
	}
	noun := "write class " + closed[0] + " is"
	if len(closed) > 1 {
		noun = "write classes " + strings.Join(closed, " and ") + " are"
	}
	return where + ": " + noun + " not open at this site (open at every site: " + s.openClasses.String() +
		"; inventory " + rc.row + "). Make this change at the hub"
}
