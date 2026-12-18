package handlers

import (
	"context"
	"log/slog"
	"net/http"
	"sort"
	"strings"
)

// Per-person keys pinned in ONBOARD_OPERATOR_API_KEYS are tied to their
// holder through the roster like any other per-person key. One whose handle
// no key row and no settled onboarding record names is refused by the live
// machine-realm gate (operatorOwnerGate), so a key that worked before the
// gate stops working on upgrade. The console says so at startup and on
// /healthz/operator-keys rather than leaving the refusal to be found in the
// audit log. Service keys (isServiceKeyHandle) are not checked and not listed.

// UnrosteredOperatorKeys returns the handles of the configured per-person
// operator keys that resolve to no person, sorted. Empty when the live
// identity check is off (the gate is off too) or nothing is configured. A
// store error is returned; the handle list is then incomplete.
func (s *Server) UnrosteredOperatorKeys(ctx context.Context) ([]string, error) {
	if s.Cfg == nil || !s.Cfg.LiveIdentityCheck || s.Cfg.DevBypassAuth {
		return nil, nil
	}
	seen := map[string]bool{}
	var out []string
	for _, handle := range s.Cfg.OnboardOperatorAPIKeys {
		h := strings.TrimSpace(handle)
		if h == "" || seen[h] || s.isServiceOperatorPrincipal(h) {
			continue
		}
		seen[h] = true
		ev, err := s.operatorOwnerEvidenceFor(ctx, h)
		if err != nil {
			return out, err
		}
		if ev.empty() {
			out = append(out, h)
		}
	}
	sort.Strings(out)
	return out, nil
}

// WarnUnrosteredOperatorKeys logs, once at startup, each configured
// per-person operator key the machine-realm gate will refuse.
func (s *Server) WarnUnrosteredOperatorKeys(ctx context.Context) {
	hs, err := s.UnrosteredOperatorKeys(ctx)
	if err != nil {
		slog.Warn("could not check ONBOARD_OPERATOR_API_KEYS against the onboarding roster", "err", err)
	}
	for _, h := range hs {
		slog.Warn("operator key in ONBOARD_OPERATOR_API_KEYS names no person on the onboarding roster; the machine realm refuses it",
			"handle", h,
			"fix", "file it under the holder's roster handle, or list it in ONBOARD_SERVICE_OPERATOR_HANDLES if it belongs to a service")
	}
}

// ServiceShapedPersonKeys returns the handles of the requested and active
// operator key rows filed under a service label, sorted: rows from before
// the console refused that shape. The machine realm refuses every request
// under such a handle while its key is active (operatorOwnerGate), and no
// such request can be approved; each is revoked or rejected by an admin.
func (s *Server) ServiceShapedPersonKeys(ctx context.Context) ([]string, error) {
	if s.Onboard == nil {
		return nil, nil
	}
	rows, err := s.Onboard.ServiceShapedOperatorKeys(ctx)
	if err != nil {
		return nil, err
	}
	seen := map[string]bool{}
	var out []string
	for _, r := range rows {
		if h := strings.TrimSpace(r.Handle); h != "" && !seen[h] {
			seen[h] = true
			out = append(out, h)
		}
	}
	sort.Strings(out)
	return out, nil
}

// WarnServiceShapedPersonKeys logs, once at startup, each such handle.
func (s *Server) WarnServiceShapedPersonKeys(ctx context.Context) {
	hs, err := s.ServiceShapedPersonKeys(ctx)
	if err != nil {
		slog.Warn("could not check the issued operator keys for service-label handles", "err", err)
	}
	for _, h := range hs {
		slog.Warn("a person's operator key or key request is filed under a service label; the machine realm refuses that handle while the key is active",
			"handle", h,
			"fix", "revoke the key or reject the request on the operator-keys page; the person needs a handle of their own to hold a key")
	}
}

// handleHealthzOperatorKeys (GET /healthz/operator-keys) reports the same
// lists. Unauthenticated like /healthz: it names operator handles, which are
// roster names, never key material.
func (s *Server) handleHealthzOperatorKeys(w http.ResponseWriter, r *http.Request) {
	hs, err := s.UnrosteredOperatorKeys(r.Context())
	body := map[string]any{
		"live_identity_check":      s.Cfg != nil && s.Cfg.LiveIdentityCheck,
		"unrostered_operator_keys": hs,
		"count":                    len(hs),
	}
	if hs == nil {
		body["unrostered_operator_keys"] = []string{}
	}
	if err != nil {
		body["error"] = "the roster could not be read; the list may be incomplete"
	}
	shaped, serr := s.ServiceShapedPersonKeys(r.Context())
	if shaped == nil {
		shaped = []string{}
	}
	body["person_keys_under_service_handles"] = shaped
	if serr != nil {
		body["error"] = "the operator keys could not be read; the lists may be incomplete"
	}
	onboardJSON(w, http.StatusOK, body)
}
