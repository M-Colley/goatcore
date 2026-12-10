package api

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// access_probation_peer.go is the operator-gated HTTP surface for probation
// entries of kind `peer` (ADR 1232 stages 4 and 5): the ingest of a site's
// peer-health reading, which runs the reconcile, and the three operator
// actions (approve the first notice, override the deadline, close by hand).
// Every route is requireOperator, like the identity kind's routes beside it,
// and every state change writes an audit_events row attributed with actorOf.
//
// Nothing here disconnects, blocks, revokes or removes a peer, and nothing
// sends a notice: the rendered text and the notice state are exposed, and a
// sender is a later step.

// jsonInt64 accepts a JSON number or a decimal string: protobuf's JSON form
// writes 64-bit integers as strings.
type jsonInt64 int64

func (n *jsonInt64) UnmarshalJSON(b []byte) error {
	b = bytes.TrimSpace(b)
	if bytes.Equal(b, []byte("null")) {
		return nil
	}
	s := string(b)
	if len(b) > 0 && b[0] == '"' {
		if err := json.Unmarshal(b, &s); err != nil {
			return err
		}
	}
	v, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		return fmt.Errorf("want an integer, got %s", b)
	}
	*n = jsonInt64(v)
	return nil
}

// peerFaultJSON is PeerFaultV1 in protobuf JSON with proto field names.
type peerFaultJSON struct {
	Zid                 string    `json:"zid"`
	Kind                string    `json:"kind"`
	OffsetSeconds       float64   `json:"offset_seconds"`
	RejectionsPerMinute float64   `json:"rejections_per_minute"`
	FirstSeenUnixMs     jsonInt64 `json:"first_seen_unix_ms"`
	LastSeenUnixMs      jsonInt64 `json:"last_seen_unix_ms"`
	ObservedBy          string    `json:"observed_by"`
	AttributionName     *string   `json:"attribution_name"`
	AttributionOwner    *string   `json:"attribution_owner"`
	Grade               string    `json:"grade"`
	LimitSeconds        float64   `json:"limit_seconds"`
}

// peerReadingJSON is EnvHealthV1 of domain `peer` in protobuf JSON with proto
// field names, reduced to the fields the reconcile reads. Other fields are
// accepted and ignored.
type peerReadingJSON struct {
	Domain   string    `json:"domain"`
	Scope    string    `json:"scope"`
	TsUnixMs jsonInt64 `json:"ts_unix_ms"`
	Peer     *struct {
		Peers      []peerFaultJSON `json:"peers"`
		Verdict    string          `json:"verdict"`
		LocalClock string          `json:"local_clock"`
		ObservedBy string          `json:"observed_by"`
		Peering    string          `json:"peering"`
	} `json:"peer"`
}

func (j peerReadingJSON) reading() registry.PeerReading {
	rd := registry.PeerReading{
		Site:     strings.TrimSpace(j.Scope),
		TsUnixMs: int64(j.TsUnixMs),
	}
	if j.Peer == nil {
		return rd
	}
	rd.Verdict, rd.LocalClock = j.Peer.Verdict, j.Peer.LocalClock
	rd.ObservedBy, rd.Peering = j.Peer.ObservedBy, j.Peer.Peering
	for _, p := range j.Peer.Peers {
		row := registry.PeerFaultRow{
			ZID: p.Zid, Kind: p.Kind, OffsetSeconds: p.OffsetSeconds, RejectionsPerMinute: p.RejectionsPerMinute,
			FirstSeenUnixMs: int64(p.FirstSeenUnixMs), LastSeenUnixMs: int64(p.LastSeenUnixMs),
			ObservedBy: p.ObservedBy, Grade: p.Grade, LimitSeconds: p.LimitSeconds,
		}
		if p.AttributionName != nil {
			row.AttributionName = *p.AttributionName
		}
		if p.AttributionOwner != nil {
			row.AttributionOwner = *p.AttributionOwner
		}
		rd.Peers = append(rd.Peers, row)
	}
	return rd
}

// peerPolicy is the configured policy for peer entries.
func (s *Server) peerPolicy() registry.PeerProbationPolicy {
	if s.peerPolicyOverride != nil {
		return *s.peerPolicyOverride
	}
	return registry.PeerProbationPolicy{
		ClosePeriod:      s.cfg.PeerProbationClosePeriod,
		CureWindow:       s.cfg.PeerProbationCureWindow,
		ReminderInterval: s.cfg.PeerProbationReminderInterval,
	}
}

// auditPeerChanges writes one audit row per state change a reconcile made.
func (s *Server) auditPeerChanges(r *http.Request, changes []registry.PeerChange) {
	for _, c := range changes {
		_ = s.reg.LogAuditEvent(r.Context(), actorOf(r), "access.probation.peer."+c.Event, c.Ref,
			fmt.Sprintf(`{"id":%q,"detail":%q}`, c.ProbationID, c.Detail))
	}
}

// handlePeerReadingIngest serves POST /api/access/probation/peer/readings —
// operator-gated. The body is one site's EnvHealthV1 of domain `peer`, as
// protobuf JSON with proto field names. It runs the reconcile and the
// escalation sweep and answers what changed.
func (s *Server) handlePeerReadingIngest(w http.ResponseWriter, r *http.Request) {
	var req peerReadingJSON
	if err := decodeJSON(w, r, &req); err != nil {
		writeBodyError(w, err, "decode", "invalid JSON body")
		return
	}
	if req.Domain != "peer" {
		writeError(w, http.StatusBadRequest, "bad_domain", "the reading must be an EnvHealthV1 of domain `peer`")
		return
	}
	if req.Peer == nil {
		writeError(w, http.StatusBadRequest, "missing_detail", "the reading has no `peer` detail")
		return
	}
	res, err := s.reg.ReconcilePeerReading(r.Context(), req.reading(), actorOf(r), s.peerPolicy())
	if err != nil {
		writeError(w, http.StatusBadRequest, "reconcile_error", err.Error())
		return
	}
	s.auditPeerChanges(r, res.Changes)
	writeJSON(w, http.StatusOK, res)
}

// handlePeerProbationList serves GET /api/access/probation/peer —
// operator-gated. Open entries by default; ?all=true for the history.
func (s *Server) handlePeerProbationList(w http.ResponseWriter, r *http.Request) {
	rows, err := s.reg.ListPeerProbation(r.Context(), r.URL.Query().Get("all") != "true")
	if err != nil {
		writeError(w, http.StatusInternalServerError, "list_error", "could not list peer probation")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"peer_probation": rows})
}

// handlePeerProbationGet serves GET /api/access/probation/peer/{id} —
// operator-gated: the entry, its history and the notice text for its current
// state (rendered, never sent).
func (s *Server) handlePeerProbationGet(w http.ResponseWriter, r *http.Request) {
	e, err := s.reg.GetPeerProbation(r.Context(), r.PathValue("id"))
	if errors.Is(err, registry.ErrNotFound) {
		writeError(w, http.StatusNotFound, "not_found", "peer probation entry not found")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "get_error", "could not load peer probation entry")
		return
	}
	events, err := s.reg.PeerProbationEvents(r.Context(), e.ID)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "get_error", "could not load entry history")
		return
	}
	notices := map[string]registry.PeerNotice{}
	for _, k := range []string{registry.NoticeKindFirst, registry.NoticeKindReminder, registry.NoticeKindClosing} {
		if n, err := registry.RenderPeerNotice(e, k); err == nil {
			notices[k] = n
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{"entry": e, "events": events, "notices": notices})
}

func writePeerActionError(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, registry.ErrNotFound):
		writeError(w, http.StatusNotFound, "not_found", "peer probation entry not found")
	case errors.Is(err, registry.ErrPeerEntryNotOpen):
		writeError(w, http.StatusConflict, "not_open", err.Error())
	case errors.Is(err, registry.ErrPeerNoticeState), errors.Is(err, registry.ErrPeerNoticeNotApproved):
		writeError(w, http.StatusConflict, "notice_state", err.Error())
	default:
		writeError(w, http.StatusBadRequest, "action_error", err.Error())
	}
}

// handlePeerApproveFirstNotice serves POST
// /api/access/probation/peer/{id}/approve-first-notice — operator-gated. It
// records the operator's approval of the drafted first notice. It sends
// nothing.
func (s *Server) handlePeerApproveFirstNotice(w http.ResponseWriter, r *http.Request) {
	e, err := s.reg.ApprovePeerFirstNotice(r.Context(), r.PathValue("id"), actorOf(r), s.peerPolicy())
	if err != nil {
		writePeerActionError(w, err)
		return
	}
	_ = s.reg.LogAuditEvent(r.Context(), actorOf(r), "access.probation.peer.approve_first_notice", e.Ref,
		fmt.Sprintf(`{"id":%q,"owner":%q}`, e.ID, e.Peer.AttributionOwner))
	writeJSON(w, http.StatusOK, e)
}

type peerCureByRequest struct {
	CureBy int64  `json:"cure_by"`
	Reason string `json:"reason"`
}

// handlePeerOverrideCureBy serves POST /api/access/probation/peer/{id}/cure-by
// — operator-gated. It sets an open entry's deadline by hand.
func (s *Server) handlePeerOverrideCureBy(w http.ResponseWriter, r *http.Request) {
	var req peerCureByRequest
	if err := decodeJSON(w, r, &req); err != nil {
		writeBodyError(w, err, "decode", "invalid JSON body")
		return
	}
	if strings.TrimSpace(req.Reason) == "" {
		writeError(w, http.StatusBadRequest, "missing_reason", "a `reason` is required to change a deadline")
		return
	}
	e, err := s.reg.OverridePeerCureBy(r.Context(), r.PathValue("id"), req.CureBy, actorOf(r), req.Reason, s.peerPolicy())
	if err != nil {
		writePeerActionError(w, err)
		return
	}
	_ = s.reg.LogAuditEvent(r.Context(), actorOf(r), "access.probation.peer.cure_by", e.Ref,
		fmt.Sprintf(`{"id":%q,"cure_by":%d,"reason":%q}`, e.ID, e.CureBy, req.Reason))
	writeJSON(w, http.StatusOK, e)
}

type peerCloseRequest struct {
	Reason string `json:"reason"`
}

// handlePeerCloseByHand serves POST /api/access/probation/peer/{id}/close —
// operator-gated. It closes an open entry with a reason and changes nothing on
// the peer.
func (s *Server) handlePeerCloseByHand(w http.ResponseWriter, r *http.Request) {
	var req peerCloseRequest
	if err := decodeJSON(w, r, &req); err != nil {
		writeBodyError(w, err, "decode", "invalid JSON body")
		return
	}
	if strings.TrimSpace(req.Reason) == "" {
		writeError(w, http.StatusBadRequest, "missing_reason", "a `reason` is required to close an entry by hand")
		return
	}
	e, err := s.reg.ClosePeerByHand(r.Context(), r.PathValue("id"), actorOf(r), req.Reason, s.peerPolicy())
	if err != nil {
		writePeerActionError(w, err)
		return
	}
	_ = s.reg.LogAuditEvent(r.Context(), actorOf(r), "access.probation.peer.close", e.Ref,
		fmt.Sprintf(`{"id":%q,"reason":%q}`, e.ID, req.Reason))
	writeJSON(w, http.StatusOK, e)
}
