package handlers

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/securityadvance"
)

const securityAdvanceSource = onboardstore.SecurityAdvanceSource

type securityAdvanceRecord struct {
	Source       string `json:"source"`
	Repository   string `json:"repository"`
	GitHubID     int64  `json:"github_id"`
	Login        string `json:"login"`
	Permission   string `json:"permission"`
	Actor        string `json:"actor"`
	At           int64  `json:"at"`
	State        string `json:"state"`
	InvitationID int64  `json:"invitation_id,omitempty"`
	Error        string `json:"error,omitempty"`
}

type securityAdvanceView struct {
	Proposal        *onboardstore.Proposal
	Name            string
	Username        string
	Repository      string
	InvitationOpen  bool
	Account         *securityadvance.Account
	Confirmation    string
	Record          *securityAdvanceRecord
	PreviousFailure *securityAdvanceRecord
	Unavailable     string
	Error           string
}

func (v *securityAdvanceView) RepositoryAccessTitle() string {
	owner, _, _ := strings.Cut(v.Repository, "/")
	return "Private " + strings.ToUpper(owner) + " Repository Access"
}

func (v *securityAdvanceView) RepositoryName() string {
	_, name, _ := strings.Cut(v.Repository, "/")
	return name
}

func (v *securityAdvanceView) CanGrant() bool {
	return v.Unavailable == "" && (v.Proposal.Status == onboardstore.ProposalOnboarded || v.Proposal.Status == onboardstore.ProposalEnrolled)
}

func (s *Server) confirmedGitHubID(r *http.Request, v *securityAdvanceView, actor Actor) int64 {
	id, err := strconv.ParseInt(r.PostForm.Get("github_id"), 10, 64)
	proof := r.PostForm.Get("confirmation")
	deadline, _, _ := strings.Cut(proof, ".")
	expires, expiryErr := strconv.ParseInt(deadline, 10, 64)
	login := r.PostForm.Get("login")
	if err != nil || id <= 0 || expiryErr != nil || expires <= time.Now().Unix() ||
		r.PostForm.Get("verified") != "yes" ||
		!hmac.Equal([]byte(proof), []byte(s.advanceConfirmation(v, actor.Email, login, id, expires))) {
		return 0
	}
	return id
}

// Bind the confirmation to what this admin previewed, including the numeric
// account ID. The signing key stays server-side and rotates on restart.
func (s *Server) advanceConfirmation(v *securityAdvanceView, actor, login string, id, expires int64) string {
	mac := hmac.New(sha256.New, []byte(s.securityAdvanceKey))
	_, _ = fmt.Fprintf(mac, "%q|%q|%q|%q|%q|%q|%q|%d|%d|%q|%q",
		v.Proposal.ID, v.Proposal.Email, v.Proposal.Handle, advanceUsernameHint(v.Proposal), v.Repository, actor, login, id, expires,
		v.Proposal.RepoGrantsJSON, v.Proposal.SecurityAdvanceHistory)
	return strconv.FormatInt(expires, 10) + "." + hex.EncodeToString(mac.Sum(nil))
}

func advanceUsernameHint(p *onboardstore.Proposal) string {
	_, legacy, hint := proposalIdentity(p.ManifestJSON)
	if p.Status == onboardstore.ProposalOnboarded || p.Status == onboardstore.ProposalEnrolled {
		hint = firstNonEmpty(hint, legacy)
	}
	username, err := securityadvance.NormalizeLogin(hint)
	if err != nil {
		return ""
	}
	return username
}

func (s *Server) securityAdvancePerson(w http.ResponseWriter, r *http.Request) (*securityAdvanceView, bool) {
	if s.Onboard == nil || s.SecurityAdvance == nil {
		s.renderError(w, r, http.StatusServiceUnavailable, "Advance security-notice access is not configured.")
		return nil, false
	}
	p, err := s.Onboard.GetProposal(r.Context(), r.PathValue("id"))
	if errors.Is(err, onboardstore.ErrNotFound) {
		s.renderError(w, r, http.StatusNotFound, "Onboarding record not found.")
		return nil, false
	}
	if err != nil {
		s.renderError(w, r, http.StatusServiceUnavailable, "Could not read the onboarding record.")
		return nil, false
	}
	v := &securityAdvanceView{Proposal: p, Username: advanceUsernameHint(p), Repository: s.SecurityAdvance.Repo(), InvitationOpen: true}
	if !v.CanGrant() {
		s.renderError(w, r, http.StatusConflict, "Complete onboarding before granting advance security-notice access.")
		return nil, false
	}
	s.setSecurityAdvanceAvailability(v)
	v.readGrantHistory()
	return v, true
}

func (s *Server) setSecurityAdvanceAvailability(v *securityAdvanceView) {
	if !s.Onboard.Owns(v.Proposal.OwnerSite) {
		v.Unavailable = "Security-notice invitations are available only for records owned by the hub. You can continue ordinary onboarding at the owner site."
	} else if v.Proposal.SecurityAdvanceClosed {
		v.Unavailable = "This record's invitation queue is closed for departure."
	}
}

func (v *securityAdvanceView) readGrantHistory() {
	v.Record, v.PreviousFailure = nil, nil
	for _, raw := range []string{v.Proposal.RepoGrantsJSON, v.Proposal.SecurityAdvanceHistory} {
		if raw == "" {
			continue
		}
		var records []securityAdvanceRecord
		if err := json.Unmarshal([]byte(raw), &records); err != nil {
			v.Error = "The previous grant history is unreadable; no grant will be attempted."
			return
		}
		for i := range records {
			record := &records[i]
			if record.Source != securityAdvanceSource {
				continue
			}
			if record.Repository == v.Repository {
				v.Record = record
			} else if record.State == "failed" {
				v.PreviousFailure = record
			}
		}
	}
}

func (s *Server) handleSecurityAdvance(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	v, ok := s.securityAdvancePerson(w, r)
	if !ok {
		return
	}
	if v.Unavailable == "" && v.Proposal.SecurityAdvancePending == "" {
		s.previewSecurityAdvance(r, v, r.URL.Query().Get("login"))
	}
	s.renderSecurityAdvanceControls(w, r, v, http.StatusOK)
}

func (s *Server) renderSecurityAdvanceControls(w http.ResponseWriter, r *http.Request, v *securityAdvanceView, status int) {
	s.renderFragment(w, r, "private_repository_controls", &pageVars{CSRFToken: s.csrfNonce, SecurityAdvance: v}, status)
}

func (s *Server) previewSecurityAdvance(r *http.Request, v *securityAdvanceView, login string) {
	if login == "" || v.Error != "" {
		return
	}
	v.Username = login
	account, err := s.SecurityAdvance.Lookup(r.Context(), login)
	if err != nil {
		v.Error = err.Error()
		return
	}
	v.Account = &account
	v.Username = account.Login
	v.Confirmation = s.advanceConfirmation(v, auditActor(r).Email, account.Login, account.ID, time.Now().Add(10*time.Minute).Unix())
}

// Require a form submission before the approval page can carry an invitation.
// Visiting a link must never select an account for approval.
func (s *Server) handleOnboardingAdvancePreview(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 8192)
	if err := s.validateCSRF(r); err != nil {
		s.renderError(w, r, http.StatusBadRequest, err.Error())
		return
	}
	s.handleOnboarding(w, r)
}

func (s *Server) fillSecurityAdvancePanel(w http.ResponseWriter, r *http.Request, vars *pageVars, p *onboardstore.Proposal) {
	if s.SecurityAdvance == nil {
		return
	}
	switch p.Status {
	case onboardstore.ProposalSponsorApproved, onboardstore.ProposalApproved, onboardstore.ProposalOnboarding,
		onboardstore.ProposalFailed, onboardstore.ProposalOnboarded, onboardstore.ProposalEnrolled:
	default:
		return
	}
	v := &securityAdvanceView{Proposal: p, Username: advanceUsernameHint(p), Repository: s.SecurityAdvance.Repo()}
	s.setSecurityAdvanceAvailability(v)
	v.readGrantHistory()
	if p.Status == onboardstore.ProposalSponsorApproved && v.Unavailable == "" {
		w.Header().Set("Cache-Control", "no-store")
		v.InvitationOpen = r.Method == http.MethodPost || r.URL.Query().Get("advance") == "add"
		if r.Method == http.MethodPost {
			s.previewSecurityAdvance(r, v, r.PostForm.Get("advance_login"))
		}
	}
	vars.SecurityAdvance = v
}

func (s *Server) approveSecurityAdvance(r *http.Request, p *onboardstore.Proposal, decidedBy, note string) error {
	if s.SecurityAdvance == nil || sponsorFromCtx(r.Context()) != nil {
		return &decideError{status: http.StatusForbidden, msg: "security-notice invitations require an admin and a configured repository"}
	}
	v := &securityAdvanceView{Proposal: p, Repository: s.SecurityAdvance.Repo()}
	s.setSecurityAdvanceAvailability(v)
	if v.Unavailable != "" {
		return &decideError{status: http.StatusConflict, msg: v.Unavailable}
	}
	v.readGrantHistory()
	if v.Error != "" {
		return &decideError{status: http.StatusConflict, msg: v.Error}
	}
	accountID := s.confirmedGitHubID(r, v, auditActor(r))
	if accountID == 0 {
		return &decideError{status: http.StatusBadRequest, msg: "preview the GitHub account again before approving the read invitation"}
	}
	intent := securityAdvanceRecord{
		Source: securityAdvanceSource, Repository: v.Repository, GitHubID: accountID,
		Login: r.PostForm.Get("login"), Permission: "pull", Actor: decidedBy,
		At: time.Now().Unix(), State: "queued",
	}
	raw, err := json.Marshal(intent)
	if err != nil {
		return err
	}
	if err := s.Onboard.ApproveReviewedProposal(r.Context(), p, decidedBy, note, string(raw)); err != nil {
		if errors.Is(err, onboardstore.ErrNotFound) {
			return &decideError{status: http.StatusConflict, msg: "the onboarding record changed; reload and review the invitation"}
		}
		return err
	}
	s.emitAuditWithInviteToken(r, auditActor(r), "security_advance_approved", p.ID, "", nil,
		map[string]any{"repository": intent.Repository, "github_id": accountID, "permission": intent.Permission}, false, "ok", "")
	return nil
}

func (s *Server) deliverSecurityAdvance(ctx context.Context, record *securityAdvanceRecord) {
	record.State, record.At = "failed", time.Now().Unix()
	if record.Repository != s.SecurityAdvance.Repo() {
		record.Error = "The configured repository changed. Review access again."
		return
	}
	result, err := s.SecurityAdvance.Grant(ctx, securityadvance.Account{ID: record.GitHubID, Login: record.Login})
	if err != nil {
		if result.State == "unresolved" {
			record.State = result.State
		}
		record.Error = err.Error()
		return
	}
	record.State, record.InvitationID = result.State, result.InvitationID
}

func (s *Server) processSecurityAdvance(ctx context.Context, id string) (bool, error) {
	if s.SecurityAdvance == nil {
		return false, nil
	}
	var record securityAdvanceRecord
	p, err := s.Onboard.ProcessSecurityAdvance(ctx, id, func(ctx context.Context, p *onboardstore.Proposal, _ []json.RawMessage) (json.RawMessage, error) {
		if err := json.Unmarshal([]byte(p.SecurityAdvancePending), &record); err != nil ||
			record.Source != securityAdvanceSource || record.State != "queued" || record.GitHubID <= 0 ||
			record.Permission != "pull" || record.Actor == "" {
			return nil, errors.New("unreadable approved security-notice invitation")
		}
		remote, cancel := context.WithTimeout(ctx, 30*time.Second)
		defer cancel()
		s.deliverSecurityAdvance(remote, &record)
		return json.Marshal(record)
	})
	if err != nil || p == nil {
		return false, err
	}
	result := "ok"
	if record.Error != "" {
		result = "error"
	}
	actor := "security-advance-worker"
	if id != "" {
		actor = record.Actor
	}
	s.Audit.Emit(ctx, audit.Event{Actor: audit.Actor{Email: actor},
		Action: "security_advance_grant", Target: audit.Target{Email: p.Email},
		Result: result, ErrorMessage: record.Error,
		After: map[string]any{"proposal_id": p.ID, "person_email": p.Email, "approved_by": record.Actor, "repository": record.Repository,
			"github_id": record.GitHubID, "github_login": record.Login, "permission": record.Permission, "state": record.State, "invitation_id": record.InvitationID}})
	return true, nil
}

// RunSecurityAdvance sends durable, explicitly approved invitations after the
// runner has reported successful provisioning. Failures are shown for review.
func (s *Server) RunSecurityAdvance(ctx context.Context) {
	tick := time.NewTicker(5 * time.Second)
	defer tick.Stop()
	for ctx.Err() == nil {
		attempt, cancel := context.WithTimeout(ctx, time.Minute)
		more, err := s.processSecurityAdvance(attempt, "")
		cancel()
		if err != nil && ctx.Err() == nil {
			slog.WarnContext(ctx, "could not record security-notice invitation", "err", err)
		}
		if more {
			continue
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}

func (s *Server) handleSecurityAdvanceGrant(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	r.Body = http.MaxBytesReader(w, r.Body, 8192)
	if err := s.validateCSRF(r); err != nil {
		s.renderError(w, r, http.StatusBadRequest, "The confirmation expired; reload the person's record.")
		return
	}
	v, ok := s.securityAdvancePerson(w, r)
	if !ok {
		return
	}
	if v.Unavailable != "" {
		s.renderSecurityAdvanceControls(w, r, v, http.StatusConflict)
		return
	}
	if v.Error != "" {
		s.renderSecurityAdvanceControls(w, r, v, http.StatusConflict)
		return
	}
	for key := range r.PostForm {
		switch key {
		case "csrf", "login", "github_id", "confirmation", "verified":
		default:
			v.Error = "Unexpected grant option. Preview the GitHub account again."
			s.renderSecurityAdvanceControls(w, r, v, http.StatusBadRequest)
			return
		}
	}
	actor := auditActor(r)
	login := r.PostForm.Get("login")
	accountID := s.confirmedGitHubID(r, v, actor)
	if accountID == 0 {
		v.Error = "Preview the GitHub account again before granting read access."
		s.renderSecurityAdvanceControls(w, r, v, http.StatusBadRequest)
		return
	}
	intent := securityAdvanceRecord{
		Source: securityAdvanceSource, Repository: v.Repository, GitHubID: accountID,
		Login: login, Permission: "pull", Actor: actor.Email,
		At: time.Now().Unix(), State: "queued",
	}
	raw, err := json.Marshal(intent)
	if err != nil {
		v.Error = "The invitation could not be recorded."
		s.renderSecurityAdvanceControls(w, r, v, http.StatusInternalServerError)
		return
	}
	if err := s.Onboard.QueueSecurityAdvance(r.Context(), v.Proposal, string(raw)); err != nil {
		v.Error = "The record changed or already has a queued invitation. Reload to review it."
		s.renderSecurityAdvanceControls(w, r, v, http.StatusConflict)
		return
	}
	s.emitAuditWithInviteToken(r, actor, "security_advance_approved", v.Proposal.ID, "", nil,
		map[string]any{"repository": intent.Repository, "github_id": accountID, "permission": intent.Permission}, false, "ok", "")
	v.Proposal.SecurityAdvancePending = string(raw)
	if _, err := s.processSecurityAdvance(r.Context(), v.Proposal.ID); err != nil {
		slog.WarnContext(r.Context(), "could not record security-notice invitation result", "err", err)
	}
	if p, err := s.Onboard.GetProposal(r.Context(), v.Proposal.ID); err == nil {
		v.Proposal = p
		v.readGrantHistory()
	}
	v.Username = login
	s.renderSecurityAdvanceControls(w, r, v, http.StatusOK)
}
