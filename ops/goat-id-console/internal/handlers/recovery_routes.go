package handlers

import (
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// The recovery code request routes (docs/design/recovery-code-approval.md §3):
// an administrator's recovery link for a subject that needs a second person
// becomes a request; a second person approves it; the requester releases the
// code once.

// recoveryLifespan is ory_recovery_lifespan.
func (s *Server) recoveryLifespan() time.Duration {
	if s.Cfg != nil && s.Cfg.RecoveryLifespan > 0 {
		return s.Cfg.RecoveryLifespan
	}
	return 24 * time.Hour
}

// recoveryApproverFor is who actor is to RecoveryApprovalCheck.
func (s *Server) recoveryApproverFor(actor Actor) onboardstore.RecoveryApprover {
	a := onboardstore.RecoveryApprover{IDs: []string{actor.Email, actor.IdentityID}, IdentityID: actor.IdentityID, Groups: actor.Groups}
	if s.Cfg != nil && s.Cfg.RebuildApproversSet {
		a.RebuildApproversSet = true
		for _, ra := range s.Cfg.RebuildApprovers {
			a.RebuildApprovers = append(a.RebuildApprovers, ra.Email)
		}
	}
	return a
}

// requestRecoveryIfNeeded applies §2 before an administrator's mint: when the
// subject needs a second person it writes a request, redirects to it and
// returns true; otherwise the caller mints as before.
func (s *Server) requestRecoveryIfNeeded(w http.ResponseWriter, r *http.Request, cli *kratos.Client, target *kratos.Identity, actor Actor, idpKey, reason string) bool {
	now := time.Now()
	facts := s.readRecoverySubjectFacts(r.Context(), cli, target.ID)
	class := classifyRecoverySubject(facts, now, s.recoveryLifespan())
	if !class.NeedsApproval() {
		return false
	}
	if s.Onboard == nil {
		s.renderError(w, r, 503, errNoMintRecord.Error())
		return true
	}
	id, err := s.Onboard.CreateRecoveryRequest(r.Context(), onboardstore.RecoveryRequest{
		Subject:      target.ID,
		SubjectEmail: target.Email(),
		IdP:          idpKey,
		Requester:    actor.Email,
		RequesterID:  actor.IdentityID,
		Reason:       reason,
		Privileged:   class.Privileged,
		RequestedAt:  now.Unix(),
		ExpiresAt:    now.Add(s.recoveryLifespan()).Unix(),
	})
	if errors.Is(err, onboardstore.ErrRecoveryRequesterUnknown) {
		s.emitAudit(r, actor, "request_recovery_code", target, idpKey, nil, nil, false, "refused", err.Error())
		s.renderError(w, r, http.StatusForbidden, err.Error())
		return true
	}
	if err != nil {
		s.emitAudit(r, actor, "request_recovery_code", target, idpKey, nil, nil, false, "error", err.Error())
		s.renderError(w, r, 500, err.Error())
		return true
	}
	s.emitAudit(r, actor, "request_recovery_code", target, idpKey, nil, map[string]interface{}{"request": id, "privileged": class.Privileged}, false, "ok", "")
	http.Redirect(w, r, "/recovery-requests/"+url.PathEscape(id)+"?idp="+url.QueryEscape(idpKey), http.StatusSeeOther)
	return true
}

// handleRecoveryRequest shows a request, with the action this session may take.
func (s *Server) handleRecoveryRequest(w http.ResponseWriter, r *http.Request) {
	if s.Onboard == nil {
		s.renderError(w, r, 503, errNoMintRecord.Error())
		return
	}
	req, err := s.Onboard.GetRecoveryRequest(r.Context(), r.PathValue("id"))
	if errors.Is(err, onboardstore.ErrRecoveryRequestNotFound) {
		s.renderError(w, r, 404, err.Error())
		return
	}
	if err != nil {
		s.renderError(w, r, 500, err.Error())
		return
	}
	actor := actorFromCtx(r.Context())
	now := time.Now().Unix()
	live := req.ExpiresAt > now
	approveBy := "an identity administrator (IAM-ADMIN or PLATFORM-ADMIN)"
	if req.Privileged {
		approveBy = "a person on goatnet_rebuild_approvers"
	}
	s.render(w, r, "recovery_request", &pageVars{
		Title:             "Recovery code request",
		RecoveryRequest:   req,
		RecoveryApproveBy: approveBy,
		ExpiresAt:         recoveryRequestExpiry(req),
		CanApprove:        live && req.Approver == "" && onboardstore.RecoveryApprovalCheck(req, s.recoveryApproverFor(actor)) == nil,
		CanRelease:        live && req.Approver != "" && !req.UsedHere && onboardstore.IsRecoveryRequester(req, recoveryRequesterOf(actor)),
	})
}

// recoveryRequesterOf is the session as the release check reads it.
func recoveryRequesterOf(actor Actor) onboardstore.RecoveryRequester {
	return onboardstore.RecoveryRequester{IdentityID: actor.IdentityID, Email: actor.Email}
}

// handleRecoveryRequestApprove records a second person's approval, behind the
// same step-up as a mint.
func (s *Server) handleRecoveryRequestApprove(w http.ResponseWriter, r *http.Request) {
	if err := s.validateCSRF(r); err != nil {
		s.renderError(w, r, 400, err.Error())
		return
	}
	if s.Onboard == nil {
		s.renderError(w, r, 503, errNoMintRecord.Error())
		return
	}
	id := r.PathValue("id")
	idp := idpFromCtx(r.Context())
	actor := actorFromCtx(r.Context())
	if s.stepUpRequired("mint_recovery_link") {
		out := s.requireStepUp(w, r, actor, "mint_recovery_link")
		if out.Handled {
			s.emitAudit(r, actor, "approve_recovery_code", nil, idp.Key, nil, nil, false, "refused", stepUpChallengeAudit)
			return
		}
	}
	err := s.Onboard.ApproveRecoveryRequest(r.Context(), id, actor.Email, s.recoveryApproverFor(actor), time.Now().Unix())
	if err != nil {
		status := http.StatusForbidden
		if errors.Is(err, onboardstore.ErrRecoveryRequestNotFound) {
			status = http.StatusNotFound
		}
		s.emitAudit(r, actor, "approve_recovery_code", nil, idp.Key, nil, map[string]interface{}{"request": id}, false, "refused", err.Error())
		s.renderError(w, r, status, err.Error())
		return
	}
	s.emitAudit(r, actor, "approve_recovery_code", nil, idp.Key, nil, map[string]interface{}{"request": id}, false, "ok", "")
	http.Redirect(w, r, "/recovery-requests/"+url.PathEscape(id)+"?idp="+url.QueryEscape(idp.Key), http.StatusSeeOther)
}

// handleRecoveryRequestMint releases an approved code to its requester, once
// at this site, for an identity this site owns, in the identity provider the
// request was made against. It takes step-up every time, as a direct mint
// does: the release is when the code is handed over, which can be up to a
// day after the request's own step-up.
func (s *Server) handleRecoveryRequestMint(w http.ResponseWriter, r *http.Request) {
	if err := s.validateCSRF(r); err != nil {
		s.renderError(w, r, 400, err.Error())
		return
	}
	if s.Onboard == nil {
		s.renderError(w, r, 503, errNoMintRecord.Error())
		return
	}
	id := r.PathValue("id")
	idp := idpFromCtx(r.Context())
	actor := actorFromCtx(r.Context())
	cli := s.Kratos[idp.Key]
	if cli == nil {
		s.renderError(w, r, 400, "unknown identity provider")
		return
	}
	req, err := s.Onboard.GetRecoveryRequest(r.Context(), id)
	if errors.Is(err, onboardstore.ErrRecoveryRequestNotFound) {
		s.renderError(w, r, 404, err.Error())
		return
	}
	if err != nil {
		s.renderError(w, r, 500, err.Error())
		return
	}
	if req.IdP != idp.Key {
		s.renderError(w, r, http.StatusConflict, fmt.Sprintf("this request was made against identity provider %q; release it there", req.IdP))
		return
	}
	// Unconditional, as for the direct mint (adminTargetGate's
	// mint_recovery_link): no policy entry turns it off.
	if out := s.requireStepUp(w, r, actor, "mint_recovery_link"); out.Handled {
		s.emitAudit(r, actor, "release_recovery_code", nil, idp.Key, nil, map[string]interface{}{"request": id}, false, "refused", stepUpChallengeAudit)
		return
	}
	target, err := cli.GetIdentity(r.Context(), req.Subject)
	if err != nil {
		s.renderError(w, r, 502, fmt.Sprintf("Kratos get failed: %v", err))
		return
	}
	// The owner's console mints (ADR 1205 D6), as adminTargetGate holds for a
	// direct mint.
	if refusal := s.identityOwnerRefusal(target); refusal != "" {
		s.emitAudit(r, actor, "release_recovery_code", target, idp.Key, nil, map[string]interface{}{"request": id}, false, "refused", refusal)
		s.renderError(w, r, http.StatusConflict, refusal)
		return
	}
	// The subject may have been promoted since the request, which can be up to
	// RECOVERY_LIFESPAN old: the release checks the tier ceiling again, as
	// adminTargetGate does for a direct mint, and classifies the subject again.
	if refusal := s.recoveryReleaseTierRefusal(r, cli, actor, target, req); refusal != "" {
		s.emitAudit(r, actor, "release_recovery_code", target, idp.Key, nil, map[string]interface{}{"request": id}, false, "refused", refusal)
		s.renderError(w, r, http.StatusForbidden, refusal)
		return
	}
	req, err = s.Onboard.UseRecoveryRequest(r.Context(), id, recoveryRequesterOf(actor), time.Now().Unix())
	if err != nil {
		s.emitAudit(r, actor, "release_recovery_code", target, idp.Key, nil, map[string]interface{}{"request": id}, false, "refused", err.Error())
		s.renderError(w, r, http.StatusForbidden, err.Error())
		return
	}
	rl, err := s.mintRecoveryApproved(r, cli, req.Subject, actor.Email, req.Reason, req.Approver)
	if err != nil {
		s.emitAudit(r, actor, "release_recovery_code", target, idp.Key, nil, map[string]interface{}{"request": id}, false, "error", err.Error())
		s.renderError(w, r, 502, fmt.Sprintf("Kratos recovery-link failed: %v", err))
		return
	}
	s.emitAudit(r, actor, "release_recovery_code", target, idp.Key, nil, map[string]interface{}{"request": id, "approver": req.Approver}, false, "ok", "")
	s.render(w, r, "recovery_link", &pageVars{
		Title:        "Recovery link minted",
		Email:        target.Email(),
		IdentityID:   target.ID,
		RecoveryLink: rl.RecoveryLink,
		RecoveryCode: rl.RecoveryCode,
		ExpiresAt:    rl.ExpiresAt.UTC().Format(time.RFC3339),
	})
}

// recoveryPromotedRefusal is the refusal for releasing a code whose subject
// became privileged after a routine request was approved.
const recoveryPromotedRefusal = "refused: this person is now privileged, so a person on goatnet_rebuild_approvers must approve their recovery code; ask for a new code"

// recoveryReleaseTierRefusal is the refusal for releasing req's code to actor
// now, or "": the tier ceiling adminTargetGate holds for a direct mint, and a
// subject classified privileged now whose request was approved as routine.
func (s *Server) recoveryReleaseTierRefusal(r *http.Request, cli *kratos.Client, actor Actor, target *kratos.Identity, req *onboardstore.RecoveryRequest) string {
	if s.targetAdminBearing7788(target) {
		self := actor.IdentityID != "" && actorIsTarget(actor, target)
		if !self && s.targetAdminRank7788(target) > s.adminBearingRank(actor.Groups) {
			return adminTierRefusal
		}
	}
	// The direct mint's own ceiling (handleUserMintRecovery), which ranks a
	// configured admin-bearing group below IAM-ADMIN; the check above ranks it
	// level with it, so alone it allows what the direct mint refuses.
	if targetOutranksActor(actor, target) {
		return tierCeilingRefusal
	}
	if !req.Privileged && classifyRecoverySubject(s.readRecoverySubjectFacts(r.Context(), cli, target.ID), time.Now(), s.recoveryLifespan()).Privileged {
		return recoveryPromotedRefusal
	}
	return ""
}

// recoveryRequestExpiry is when a request stops being usable, as the pages
// show it.
func recoveryRequestExpiry(req *onboardstore.RecoveryRequest) string {
	return time.Unix(req.ExpiresAt, 0).UTC().Format(time.RFC3339)
}

// recoveryRequestRow is one line of the queue page.
type recoveryRequestRow struct {
	Request    onboardstore.RecoveryRequest
	ExpiresAt  string
	CanApprove bool
}

// handleRecoveryRequests lists the requests not yet expired, newest first,
// marking those this session may approve (RecoveryApprovalCheck).
func (s *Server) handleRecoveryRequests(w http.ResponseWriter, r *http.Request) {
	if s.Onboard == nil {
		s.renderError(w, r, 503, errNoMintRecord.Error())
		return
	}
	reqs, err := s.Onboard.PendingRecoveryRequests(r.Context(), time.Now().Unix())
	if err != nil {
		s.renderError(w, r, 500, err.Error())
		return
	}
	approver := s.recoveryApproverFor(actorFromCtx(r.Context()))
	rows := make([]recoveryRequestRow, 0, len(reqs))
	for i := range reqs {
		rows = append(rows, recoveryRequestRow{
			Request:    reqs[i],
			ExpiresAt:  recoveryRequestExpiry(&reqs[i]),
			CanApprove: reqs[i].Approver == "" && onboardstore.RecoveryApprovalCheck(&reqs[i], approver) == nil,
		})
	}
	s.render(w, r, "recovery_requests", &pageVars{Title: "Recovery code requests", RecoveryRequestRows: rows})
}
