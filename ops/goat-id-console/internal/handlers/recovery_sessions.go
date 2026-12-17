package handlers

import (
	"crypto/subtle"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
)

// Ending the sessions a recovery code opened (docs/design/recovery-code-approval.md
// §4b): the Kratos settings hook calls the console once a passkey is
// registered, and a sweeper ends what the hook did not.

// recoverySessionHour is how long a code's session may live without a passkey
// added after it (ADR 1319 decision 11).
const recoverySessionHour = time.Hour

// recoverySessionEnd is one session the rule ends, and why.
type recoverySessionEnd struct {
	SessionID string
	Why       string // "passkey_added" or "hour_passed"
}

// recoverySessionsToEnd applies §4b item 4 to an identity's sessions: a session
// whose code_recovery method completed at t ends when a passwordless
// credential was added after t, or when an hour has passed since t. A
// credential added before t never keeps the session open.
func recoverySessionsToEnd(sessions []kratos.Session, passwordlessAdded []time.Time, now time.Time) []recoverySessionEnd {
	var out []recoverySessionEnd
	for _, s := range sessions {
		if !s.Active {
			continue
		}
		var t time.Time
		for _, m := range s.AuthenticationMethods {
			if m.Method == "code_recovery" && (t.IsZero() || m.CompletedAt.Before(t)) {
				t = m.CompletedAt
			}
		}
		if t.IsZero() {
			continue
		}
		switch {
		case anyAfter(passwordlessAdded, t):
			out = append(out, recoverySessionEnd{SessionID: s.ID, Why: "passkey_added"})
		case !now.Before(t.Add(recoverySessionHour)):
			out = append(out, recoverySessionEnd{SessionID: s.ID, Why: "hour_passed"})
		}
	}
	return out
}

func anyAfter(ts []time.Time, t time.Time) bool {
	for _, x := range ts {
		if x.After(t) {
			return true
		}
	}
	return false
}

// passwordlessAddedAt is when each of the identity's passwordless WebAuthn
// keys was added.
func passwordlessAddedAt(id *kratos.Identity) []time.Time {
	if id == nil {
		return nil
	}
	return id.Credentials["webauthn"].PasswordlessAddedAt
}

// endRecoverySessions reads the identity and its sessions from Kratos and ends
// the ones the rule names, auditing each. It returns how many it ended.
func (s *Server) endRecoverySessions(r *http.Request, cli *kratos.Client, identityID, by string) (int, error) {
	id, err := cli.GetIdentity(r.Context(), identityID)
	if err != nil {
		return 0, err
	}
	sessions, err := cli.ListIdentitySessions(r.Context(), identityID)
	if err != nil {
		return 0, err
	}
	ended := 0
	for _, e := range recoverySessionsToEnd(sessions, passwordlessAddedAt(id), time.Now()) {
		err := cli.DisableSession(r.Context(), e.SessionID)
		result, msg := "ok", ""
		if err != nil {
			result, msg = "error", err.Error()
		} else {
			ended++
		}
		s.emitAuditWithInviteToken(r, Actor{Email: by}, "recovery_session_ended", identityID, "", nil,
			map[string]interface{}{"session": e.SessionID, "why": e.Why}, false, result, msg)
	}
	return ended, nil
}

// handlePasskeyRegistered is the Kratos settings after-webauthn hook. It takes
// only the identity id from the body; what it ends is decided from Kratos's
// own records. Token-gated: RECOVERY_HOOK_TOKEN, compared in constant time.
// Served on the console's listener until the two-member network (step 4b2 of
// docs/design/recovery-code-approval.md) is built.
func (s *Server) handlePasskeyRegistered(w http.ResponseWriter, r *http.Request) {
	token := ""
	if s.Cfg != nil {
		token = strings.TrimSpace(s.Cfg.RecoveryHookToken)
	}
	if token == "" {
		http.Error(w, "recovery hook not configured", http.StatusServiceUnavailable)
		return
	}
	got := strings.TrimSpace(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))
	if subtle.ConstantTimeCompare([]byte(got), []byte(token)) != 1 {
		http.Error(w, "unauthorized", http.StatusUnauthorized)
		return
	}
	var body struct {
		IdentityID string `json:"identity_id"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, 4096)).Decode(&body); err != nil || strings.TrimSpace(body.IdentityID) == "" {
		http.Error(w, "body must be {\"identity_id\": \"...\"}", http.StatusBadRequest)
		return
	}
	cli := s.Kratos["tenant"]
	if cli == nil {
		http.Error(w, "no tenant identity provider", http.StatusServiceUnavailable)
		return
	}
	if _, err := s.endRecoverySessions(r, cli, body.IdentityID, "<kratos-settings-hook>"); err != nil {
		http.Error(w, "kratos: "+err.Error(), http.StatusBadGateway)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}
