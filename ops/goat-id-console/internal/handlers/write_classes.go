package handlers

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// The write-class switch (ADR 1165; docs/design/island-mode-multi-writer.md
// §9.2).
//
// A goatnet opens write classes one at a time, at every site, through
// island_write_classes; the console receives the list as
// GOAT_ISLAND_WRITE_CLASSES. The hub accepts every write. At any other site a
// write whose class is not in the list is refused with HTTP 409
// write_class_closed, before its handler runs, so nothing is written, sent or
// granted. A single-site console (no GOAT_SITE) ignores the setting.
//
// routeWriteClasses is the one table that says which class each write route
// is, taken from the C rows of docs/design/island-mode-write-inventory.md.
// Every mutating route the console registers must be in it:
// TestEveryMutatingRouteHasAWriteClass fails when one is not.

// codeWriteClassClosed is the machine token of the refusal.
const codeWriteClassClosed = "write_class_closed"

// Short names for the classes of design §3.
const (
	cNew     = siteid.ClassNewRows       // 1: new rows
	cOwned   = siteid.ClassOwnedRecord   // 2: changes to an owned record
	cRevoke  = siteid.ClassRevocation    // 3: revocations
	cUnique  = siteid.ClassUniqueByValue // 4: unique by value
	cDerived = siteid.ClassDerivedState  // 5: global derived state
)

// routeClass says what a route writes.
type routeClass struct {
	// classes must ALL be open for the route to be accepted away from the hub.
	// Empty with none set means the entry is incomplete, which the coverage
	// test refuses.
	classes []int
	// none: the route writes no replicated store (it reads, sends mail, or
	// calls a single service that is reached across sites). Accepted at
	// every site.
	none bool
	// hubOnly: no class opens this write; it is made at the hub.
	hubOnly bool
	// byAction replaces classes for a route whose last path segment is the
	// action ({action}); an action not listed is refused away from the hub.
	byAction map[string][]int
	// pick replaces classes for a route whose class depends on the request.
	// A non-empty refusal means the class cannot be read, and the write is
	// refused.
	pick func(s *Server, r *http.Request) (classes []int, refusal string)
	// row names the inventory rows the entry was read from.
	row string
}

func cls(row string, classes ...int) routeClass { return routeClass{classes: classes, row: row} }
func noWrite(why string) routeClass             { return routeClass{none: true, row: why} }

// decisionActions is the action segment of the browser decision routes.
var (
	proposalActions = map[string][]int{
		"approve": {cOwned}, "reject": {cOwned}, "sponsor-approve": {cOwned}, "sponsor-reject": {cOwned},
		"retry": {cOwned}, "offboard": {cRevoke}, "offboard-cut": {cRevoke},
	}
	keyActions = map[string][]int{"approve": {cOwned}, "reject": {cOwned}, "revoke": {cRevoke}}
)

// routeWriteClasses maps a route pattern, exactly as registered in Routes, to
// its class.
var routeWriteClasses = map[string]routeClass{
	// --- public and candidate
	"POST /__goat/probation/request":             cls("C21", cNew),
	"POST /invites/{token}/accept":               cls("C39, C41, C48", cUnique, cNew),
	"POST /public/onboard/submit":                cls("C2", cUnique),
	"POST /api/notify":                           noWrite("sends mail"),
	"POST /internal/recovery/passkey-registered": noWrite("C52 (X11): ends this site's Kratos sessions, which do not replicate"),
	// Registered without a method, so it takes every method.
	"/internal/probation/auth": noWrite("a ForwardAuth decision: reads"),

	// --- machine realm: proposals
	"POST /api/onboard/proposals/{id}/sponsor-approve": cls("C4", cOwned),
	"POST /api/onboard/proposals/{id}/sponsor-reject":  cls("C4", cOwned),
	"POST /api/onboard/proposals/{id}/approve":         cls("C4", cOwned),
	"POST /api/onboard/proposals/{id}/reject":          cls("C4", cOwned),
	"POST /api/onboard/proposals/{id}/onboarded":       cls("C8", cOwned),
	"POST /api/onboard/proposals/{id}/retry":           cls("C9", cOwned),
	"POST /api/onboard/proposals/{id}/archive":         cls("C9", cOwned),
	"POST /api/onboard/proposals/{id}/restore":         cls("C9", cOwned),
	"POST /api/onboard/proposals/{id}/claim":           cls("C7", cOwned),
	// One route carries both legs' results: the onboard leg is C8 (class 2),
	// the offboard leg is C11 (class 3).
	"POST /api/onboard/proposals/{id}/result":         {pick: proposalResultClass, row: "C8, C11"},
	"POST /api/onboard/proposals/{id}/offboard":       cls("C10", cRevoke),
	"POST /api/onboard/proposals/{id}/offboard-claim": cls("C11", cRevoke),
	// The hub closes invitation delivery before workstation GitHub cleanup.
	"POST /api/onboard/proposals/{id}/offboard-github-prepare": {hubOnly: true, row: "C11"},

	// The workstation reports its outcome to the hub (C11).
	"POST /api/onboard/proposals/{id}/offboard-finish": cls("C11", cRevoke),
	"POST /api/onboard/proposals/{id}/fields":          cls("C5", cOwned),
	"POST /api/onboard/register":                       cls("C3", cUnique),
	"POST /api/onboard/intake":                         cls("C1", cUnique),
	"POST /api/onboard/intake/batch":                   cls("C1", cUnique),
	"POST /api/onboard/lint":                           noWrite("lints a manifest"),
	"POST /api/onboard/email-reference":                noWrite("sends mail"),

	// --- machine realm: follow-up actions. A key reissue is C18 (class 2);
	// a hold release is C17 (class 3).
	"POST /api/onboard/actions/{id}/claim":  {pick: actionClass, row: "C18, C17"},
	"POST /api/onboard/actions/{id}/result": {pick: actionClass, row: "C18, C17"},

	// --- machine realm: invites
	"POST /api/onboard/invite":              cls("C12", cNew),
	"POST /api/onboard/invites/{id}/revoke": cls("C14", cRevoke),

	// --- operator keys (collection writes on a GET)
	"POST /operator-key":                           cls("C26", cUnique),
	"GET /operator-key/collect/{id}":               cls("C27", cOwned),
	"POST /operator-keys/{id}/{action}":            {byAction: keyActions, row: "C27, C28"},
	"POST /api/onboard/operator-keys":              cls("C26", cUnique),
	"GET /api/onboard/operator-keys/{id}/collect":  cls("C27", cOwned),
	"POST /api/onboard/operator-keys/{id}/approve": cls("C27", cOwned),
	"POST /api/onboard/operator-keys/{id}/reject":  cls("C27", cOwned),
	"POST /api/onboard/operator-keys/{id}/revoke":  cls("C28", cRevoke),
	"POST /api/onboard/operator-keys/reconcile":    cls("C29", cDerived),

	// --- ssh keys. An installer's report (C24, shape X9) writes the row a
	// decision owns, so it is gated as class 2 until reports have a table of
	// their own.
	"POST /ssh-key":                               cls("C23", cUnique),
	"POST /ssh-keys/{id}/{action}":                {byAction: keyActions, row: "C24, C25"},
	"POST /api/onboard/ssh-keys":                  cls("C23", cUnique),
	"POST /api/onboard/ssh-keys/{id}/approve":     cls("C24", cOwned),
	"POST /api/onboard/ssh-keys/{id}/reject":      cls("C24", cOwned),
	"POST /api/onboard/ssh-keys/{id}/revoke":      cls("C25", cRevoke),
	"POST /api/onboard/ssh-keys/{id}/installed":   cls("C24 (X9)", cOwned),
	"POST /api/onboard/ssh-keys/{id}/skip-report": cls("C24 (X9)", cOwned),

	// --- self-service
	"POST /setup-code":        noWrite("asks the identity door, one instance reached across sites"),
	"POST /fabric-credential": noWrite("collects from the portal, which decides"),

	// --- identities (Kratos admin writes). A group change (C43, shape X6)
	// can grant, which edits an owned identity, and remove, which revokes: it
	// needs both classes.
	"POST /api/users/groups":               cls("C43 (X6)", cOwned, cRevoke),
	"POST /api/users/state":                cls("C44", cRevoke),
	"POST /api/users/reinstatement-check":  noWrite("reads"),
	"POST /users/new":                      cls("C41, C48", cUnique, cNew),
	"POST /users/{id}/groups":              cls("C43 (X6)", cOwned, cRevoke),
	"POST /users/{id}/revoke-sessions":     cls("C47 (X11)", cRevoke),
	"POST /users/{id}/reset-2fa":           cls("C46", cOwned),
	"POST /users/{id}/rotate-credential":   noWrite("rotates at the portal, which decides"),
	"POST /users/{id}/delete":              cls("C45", cRevoke),
	"POST /users/{id}/recovery-link":       cls("C48, C49 (the Kratos recovery tables are C42, X13: they do not replicate)", cNew),
	"POST /users/{id}/email-reference":     noWrite("sends mail"),
	"POST /users/{id}/state":               cls("C44", cRevoke),
	"POST /invites":                        cls("C38", cNew),
	"POST /recovery-requests/{id}/approve": cls("C50", cNew),
	"POST /recovery-requests/{id}/mint":    cls("C48, C51", cNew),
	"POST /invites/{token}/revoke":         cls("C40", cRevoke),
	"POST /step-up/lock":                   noWrite("ends this session's step-up"),

	// --- org registry. A parent edge (C33, shape X3) and a new org are
	// values two sites can both write: class 4. Merge and unmerge (C35, shape
	// X12) are the one write a site away from the hub never makes.
	"POST /api/org-registry/orgs":              cls("C31, C33", cUnique),
	"POST /api/org-registry/orgs/{id}/parent":  cls("C33 (X3)", cUnique),
	"POST /api/org-registry/orgs/{id}/update":  cls("C32", cOwned),
	"POST /api/org-registry/orgs/{id}/aliases": cls("C34", cUnique),
	"POST /api/org-registry/orgs/{id}/merge":   {hubOnly: true, row: "C35 (X12)"},
	"POST /api/org-registry/orgs/{id}/unmerge": {hubOnly: true, row: "C35 (X12)"},

	// --- holds
	"POST /reactivation-requests/{id}/decline": cls("C22", cOwned),
	"POST /holds/{peer}/release":               cls("C17", cRevoke),

	// --- browser: onboarding
	"POST /onboarding":                     noWrite("previews a GitHub account"),
	"POST /onboarding/invite":              cls("C12", cNew),
	"POST /onboarding/invite/email/verify": cls("C13", cOwned),
	"POST /onboarding/invite/email/send":   cls("C13", cOwned),
	"POST /onboarding/invite/email/eml":    cls("C13", cOwned),
	"POST /onboarding/invite/{id}/revoke":  cls("C14", cRevoke),
	// An org attach edits the proposal (C5) and adds an alias (C34); an org
	// create edits the proposal and registers the org (C31, C33).
	"POST /onboarding/{id}/org-attach":       cls("C5, C34", cOwned, cUnique),
	"POST /onboarding/{id}/org-new":          cls("C5, C31, C33", cOwned, cUnique),
	"POST /onboarding/{id}/fields":           cls("C5", cOwned),
	"POST /onboarding/{id}/{action}":         {byAction: proposalActions, row: "C4, C9, C10"},
	"POST /onboarding/{id}/security-advance": cls("C6", cOwned),
	"POST /onboarding/{id}/restore":          cls("C9", cOwned),
	"POST /onboarding/{id}/welcome/resend":   cls("C8, C48", cOwned, cNew),
	// A reissue queues an action under a one-pending-per-proposal rule each
	// site checks alone (C16, shape X3): class 4.
	"POST /onboarding/{id}/handset-key/reissue": cls("C16 (X3)", cUnique),
	"POST /onboarding/{id}/device-key/reissue":  cls("C16 (X3)", cUnique),
}

// classBodyLimit is the most of a request body the gate reads to learn a
// route's class. A larger body is refused.
const classBodyLimit = 1 << 20

// proposalResultClass reads the result's status from the body as the handler
// does (apiProposalResult: the first JSON value) and puts the body back for
// the handler: an offboard result is a revocation, anything else is the
// onboard leg's write on an owned row. A body the gate cannot read, or one
// over classBodyLimit, is refused: the class it would be cannot be known.
func proposalResultClass(_ *Server, r *http.Request) ([]int, string) {
	body, err := io.ReadAll(io.LimitReader(r.Body, classBodyLimit+1))
	if err != nil {
		return nil, "the result's body could not be read to learn its write class"
	}
	if len(body) > classBodyLimit {
		return nil, "the result's body is over 1 MiB, so its write class is not read"
	}
	r.Body = io.NopCloser(io.MultiReader(bytes.NewReader(body), r.Body))
	var req struct {
		Status string `json:"status"`
	}
	if err := json.NewDecoder(bytes.NewReader(body)).Decode(&req); err != nil {
		return nil, "the result's body is not JSON, so its write class is not known"
	}
	if req.Status == onboardstore.ProposalOffboarded || req.Status == onboardstore.ProposalOffboardFailed {
		return []int{cRevoke}, ""
	}
	return []int{cOwned}, ""
}

// actionClass is the class of the action in the path: a hold release is a
// revocation's counterpart (C17), anything else a key reissue (C18). An
// action that cannot be read is refused: its class is not known.
func actionClass(s *Server, r *http.Request) ([]int, string) {
	if s.Onboard == nil {
		return nil, "this console has no onboarding store, so the action's write class is not known"
	}
	a, err := s.Onboard.GetAction(r.Context(), r.PathValue("id"))
	if err != nil {
		return nil, "the action could not be read, so its write class is not known"
	}
	if a.Kind == onboardstore.ActionReleaseHold {
		return []int{cRevoke}, ""
	}
	return []int{cOwned}, ""
}

// unauthenticatedWriteRoutes are the write routes registered with no
// authentication gate: a candidate's or a person's own public request. The
// write-class check runs for them before the handler. Every other gated route
// is checked inside its authentication gate, after the caller is known
// (writeClassAfterAuth), so an unauthenticated caller learns nothing of the
// site and costs no store read. TestWriteClassCheckRunsAfterAuthentication
// holds every listed route to one of the two.
var unauthenticatedWriteRoutes = map[string]bool{
	"POST /__goat/probation/request":             true,
	"POST /invites/{token}/accept":               true,
	"POST /public/onboard/submit":                true,
	"POST /api/notify":                           true,
	"POST /internal/recovery/passkey-registered": true,
	"/internal/probation/auth":                   true,
}

// writeClassPending is what routeMux leaves on a request for the
// authentication gate to check: the route and its class.
type writeClassPending struct {
	pattern string
	rc      routeClass
	listed  bool
	done    bool
}

type ctxKeyWriteClassT struct{}

var ctxKeyWriteClass ctxKeyWriteClassT

// writeClassGate wraps a route's handler for the write-class check. routeMux
// (target_gate.go) applies it to every route Routes registers: a route that
// reads, and is not listed, is returned as is. A route with no
// authentication gate is checked here; every other one is marked, and its
// authentication gate checks it once the caller is known.
func (s *Server) writeClassGate(pattern string, h http.Handler) http.Handler {
	rc, listed := routeWriteClasses[pattern]
	if !listed && !mutatingPattern(pattern) {
		return h
	}
	if unauthenticatedWriteRoutes[pattern] {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if reason := s.writeClassRefusal(pattern, rc, listed, r); reason != "" {
				s.refuseClosedWriteClass(w, r, reason)
				return
			}
			h.ServeHTTP(w, r)
		})
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p := &writeClassPending{pattern: pattern, rc: rc, listed: listed}
		h.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), ctxKeyWriteClass, p)))
	})
}

// writeClassAfterAuth runs the write-class check that routeMux left on the
// request, once, before next. Each authentication gate wraps its next in it,
// so the check runs after the caller is authenticated and before any later
// gate or the handler.
func (s *Server) writeClassAfterAuth(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if p, ok := r.Context().Value(ctxKeyWriteClass).(*writeClassPending); ok && !p.done {
			p.done = true
			if reason := s.writeClassRefusal(p.pattern, p.rc, p.listed, r); reason != "" {
				s.refuseClosedWriteClass(w, r, reason)
				return
			}
		}
		next(w, r)
	}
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

// writeClassRefusal returns why the request is refused, or "" when it is
// accepted. Single-site and at the hub every request is accepted.
func (s *Server) writeClassRefusal(pattern string, rc routeClass, listed bool, r *http.Request) string {
	site := s.Cfg.Site
	if site.SingleSite() || site.IsHub() {
		return ""
	}
	where := "this console runs at site " + site.Site + ", which is not the hub (" + site.Hub + ")"
	if !listed {
		return where + ", and " + pattern + " has no write class, so it is accepted only at the hub"
	}
	if rc.none {
		return ""
	}
	if rc.hubOnly {
		return where + ": this write (inventory " + rc.row + ") is made only at the hub"
	}
	need := rc.classes
	switch {
	case rc.byAction != nil:
		action := r.PathValue("action")
		var known bool
		if need, known = rc.byAction[action]; !known {
			return where + ": the action " + strconv.Quote(action) + " has no write class, so it is accepted only at the hub"
		}
	case rc.pick != nil:
		var refusal string
		if need, refusal = rc.pick(s, r); refusal != "" {
			return where + ": " + refusal + " (inventory " + rc.row + "). Make this change at the hub"
		}
	}
	var closed []string
	for _, c := range need {
		if !s.Cfg.WriteClasses.Open(c) {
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
	return where + ": " + noun + " not open at this site (open at every site: " + s.Cfg.WriteClasses.String() +
		"; inventory " + rc.row + "). Make this change at the hub"
}

// refuseClosedWriteClass answers 409 write_class_closed: JSON on the machine
// and public APIs, the error page everywhere else.
func (s *Server) refuseClosedWriteClass(w http.ResponseWriter, r *http.Request, reason string) {
	if strings.HasPrefix(r.URL.Path, "/api/") || strings.HasPrefix(r.URL.Path, "/public/") || strings.HasPrefix(r.URL.Path, "/__goat/") {
		onboardError(w, http.StatusConflict, codeWriteClassClosed, reason)
		return
	}
	s.renderError(w, r, http.StatusConflict, codeWriteClassClosed+": "+reason)
}
