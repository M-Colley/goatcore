package handlers

import (
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// departures_api.go — the machine side of the departures register (ADR 1272
// section 6, the split executor). The goatnet's runner cuts the planes it
// holds credentials for at the click; the rest (host SSH keys, the
// directories, the team-wide planes, the declared accounts and every other
// goatnet) is the finish step an admin runs on their own computer with their
// own logins: `ops/scripts/offboard.sh <handle> --finish`. That run reads the
// departure from here and reports its outcome back here, so the register
// shows one departure from the click to the end.

// departureAPIRow is one departure as the machine API states it.
type departureAPIRow struct {
	ID            string `json:"id"`
	Handle        string `json:"handle"`
	Env           string `json:"env"`
	Status        string `json:"status"`
	ReasonClass   string `json:"reason_class"`
	ReasonText    string `json:"reason_text"`
	Effective     string `json:"effective"`
	RequestedBy   string `json:"requested_by"`
	RequestedAt   int64  `json:"requested_at"`
	FinishedAt    int64  `json:"finished_at"`
	FinishedBy    string `json:"finished_by"`
	FinishOutcome string `json:"finish_outcome"`
	FinishSummary string `json:"finish_summary"`
	// Finish is the command that completes this departure, or "" once a
	// finish reported success.
	Finish string `json:"finish"`
}

// finishCommand is the one command an admin runs to complete a departure.
func finishCommand(p onboardstore.Proposal) string {
	if p.OffboardFinishOutcome == "success" {
		return ""
	}
	return "ops/scripts/offboard.sh " + p.Handle + " --finish"
}

func departureAPIRows(ps []onboardstore.Proposal) []departureAPIRow {
	rows := make([]departureAPIRow, 0, len(ps))
	for _, p := range ps {
		rows = append(rows, departureAPIRow{
			ID: p.ID, Handle: p.Handle, Env: p.Env, Status: p.Status,
			ReasonClass: p.OffboardReasonClass, ReasonText: p.OffboardReasonText,
			Effective: p.OffboardEffective, RequestedBy: p.OffboardRequestedBy,
			RequestedAt: p.OffboardRequestedAt, FinishedAt: p.OffboardFinishedAt,
			FinishedBy: p.OffboardFinishedBy, FinishOutcome: p.OffboardFinishOutcome,
			FinishSummary: p.OffboardFinishSummary, Finish: finishCommand(p),
		})
	}
	return rows
}

// apiListDepartures serves GET /api/onboard/departures[?handle=<handle>]:
// every departure on this goatnet, or one person's. Operator-only.
func (s *Server) apiListDepartures(w http.ResponseWriter, r *http.Request) {
	if !requireOperatorPrincipal(w, r) {
		return
	}
	ps, err := s.Onboard.ListDepartures(r.Context())
	if err != nil {
		onboardError(w, http.StatusInternalServerError, "list_error", "could not read the departures register")
		return
	}
	if handle := strings.TrimSpace(r.URL.Query().Get("handle")); handle != "" {
		kept := ps[:0]
		for _, p := range ps {
			if p.Handle == handle {
				kept = append(kept, p)
			}
		}
		ps = kept
	}
	onboardJSON(w, http.StatusOK, map[string]any{"departures": departureAPIRows(ps)})
}

type offboardFinishRequest struct {
	Outcome string `json:"outcome"`
	Summary string `json:"summary,omitempty"`
}

// apiOffboardFinish serves POST /api/onboard/proposals/{id}/offboard-finish:
// the finish step reports its outcome on the departure. Operator-only; the
// operator key's holder is recorded as the person who ran it.
func (s *Server) apiOffboardFinish(w http.ResponseWriter, r *http.Request) {
	if !requireOperatorPrincipal(w, r) {
		return
	}
	var req offboardFinishRequest
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 8192)).Decode(&req); err != nil {
		onboardError(w, http.StatusBadRequest, "bad_request", "request body must be JSON with outcome and summary")
		return
	}
	summary := strings.TrimSpace(req.Summary)
	if len(summary) > 500 {
		summary = summary[:500]
	}
	by := onboardPrincipalFromCtx(r.Context()).Handle
	err := s.Onboard.RecordOffboardFinish(r.Context(), r.PathValue("id"), by, req.Outcome, summary)
	switch {
	case errors.Is(err, onboardstore.ErrFinishNotDeparted):
		onboardError(w, http.StatusConflict, "not_departed", err.Error())
		return
	case err != nil && strings.Contains(err.Error(), "is not one of"):
		onboardError(w, http.StatusBadRequest, "bad_outcome", err.Error())
		return
	case err != nil:
		onboardError(w, http.StatusInternalServerError, "finish_error", "could not record the finish step")
		return
	}
	onboardJSON(w, http.StatusOK, map[string]any{"id": r.PathValue("id"), "outcome": req.Outcome, "finished_by": by})
}
