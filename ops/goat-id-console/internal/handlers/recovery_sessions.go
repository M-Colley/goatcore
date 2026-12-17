package handlers

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"maps"
	"net/http"
	"slices"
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

// recoveryMethods are the authentication methods that mark a session as opened
// by a recovery code. Kratos signs a recovery link in under another method,
// link_recovery; the ory role does not enable links, so no session can start
// from one. Enabling them adds that method here.
var recoveryMethods = []string{"code_recovery"}

// recoveryCodeUsedAt is when the recovery code that opened the session was
// used, zero when no code did.
func recoveryCodeUsedAt(s kratos.Session) time.Time {
	var t time.Time
	for _, m := range s.AuthenticationMethods {
		if slices.Contains(recoveryMethods, m.Method) && (t.IsZero() || m.CompletedAt.Before(t)) {
			t = m.CompletedAt
		}
	}
	return t
}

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
		t := recoveryCodeUsedAt(s)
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

// endRecoverySessions ends those of an identity's sessions that the rule names,
// and returns how many, with an error naming each it could not end. Each is
// audited twice: recovery_session_ending before the call to Kratos, so a
// console that stops in between still leaves a record of the session and the
// reason, and recovery_session_ended with the result. A record that cannot be
// written does not keep the session open, the greater harm: the audit emitter
// logs the event and stops calling its trail durable. A session Kratos no
// longer has needs nothing: it is not counted and is not an error.
func (s *Server) endRecoverySessions(r *http.Request, idpKey string, id *kratos.Identity, sessions []kratos.Session, by string) (int, error) {
	ended := 0
	var errs []error
	for _, e := range recoverySessionsToEnd(sessions, passwordlessAddedAt(id), time.Now()) {
		what := map[string]interface{}{"session": e.SessionID, "why": e.Why}
		s.emitAudit(r, Actor{Email: by}, "recovery_session_ending", id, idpKey, nil, what, false, "ok", "")
		err := s.Kratos[idpKey].DisableSession(r.Context(), e.SessionID)
		result, msg := "ok", ""
		switch {
		case kratos.IsNotFound(err):
			what = map[string]interface{}{"session": e.SessionID, "why": "already_gone"}
		case err != nil:
			result, msg = "error", err.Error()
			errs = append(errs, fmt.Errorf("session %s: %w", e.SessionID, err))
		default:
			ended++
		}
		s.emitAudit(r, Actor{Email: by}, "recovery_session_ended", id, idpKey, nil, what, false, result, msg)
	}
	return ended, errors.Join(errs...)
}

// handlePasskeyRegistered is the Kratos settings after-webauthn hook. It takes
// only the identity id, and optionally the identity provider's key, from the
// body; what it ends is decided from Kratos's own records. Only the tenant
// provider is served: no other Kratos has the hook in the design, so a call
// naming another is refused. Token-gated: RECOVERY_HOOK_TOKEN, compared in constant time.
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
		IdP        string `json:"idp"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, 4096)).Decode(&body); err != nil || strings.TrimSpace(body.IdentityID) == "" {
		http.Error(w, "body must be {\"identity_id\": \"...\"}", http.StatusBadRequest)
		return
	}
	if body.IdP != "" && body.IdP != tenantIdPKey {
		http.Error(w, fmt.Sprintf("idp %q is not served by this hook, only %q", body.IdP, tenantIdPKey), http.StatusBadRequest)
		return
	}
	cli := s.Kratos[tenantIdPKey]
	if cli == nil {
		http.Error(w, "no tenant identity provider", http.StatusServiceUnavailable)
		return
	}
	id, err := cli.GetIdentity(r.Context(), body.IdentityID)
	if kratos.IsNotFound(err) {
		http.Error(w, "no such identity in the tenant identity provider", http.StatusNotFound)
		return
	}
	if err != nil {
		http.Error(w, "kratos: "+err.Error(), http.StatusBadGateway)
		return
	}
	sessions, err := cli.ListIdentitySessions(r.Context(), id.ID)
	if err != nil {
		http.Error(w, "kratos: "+err.Error(), http.StatusBadGateway)
		return
	}
	if _, err := s.endRecoverySessions(r, tenantIdPKey, id, sessions, "<kratos-settings-hook>"); err != nil {
		http.Error(w, "kratos: "+err.Error(), http.StatusBadGateway)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

// recoverySweep is what one pass did and what it could not do.
type recoverySweep struct {
	Ended           int // sessions ended
	RealmsUnread    int // identity providers whose sessions could not all be listed
	SessionsSkipped int // recovery sessions that could not be judged or ended
}

// SweepRecoverySessions is §4b item 3: it lists the active sessions of every
// configured Kratos and applies the rule to each one a recovery code opened.
// It reads no record of who was given a code, so how or when the code was
// minted does not matter. It keeps no state.
//
// What cannot be read or ended does not stop the rest. The error is then not
// nil, names each failure, and means the pass is incomplete; the counts still
// hold. The next pass tries again.
func (s *Server) SweepRecoverySessions(ctx context.Context) (recoverySweep, error) {
	var pass recoverySweep
	if err := s.recoverySweepReady(); err != nil {
		return pass, err
	}
	// The audit trail keys events to a request; the sweep has none of its own.
	r := (&http.Request{Header: http.Header{}}).WithContext(ctx)
	var errs []error
	for _, key := range slices.Sorted(maps.Keys(s.Kratos)) {
		cli := s.Kratos[key]
		if cli == nil {
			continue
		}
		sessions, err := cli.ListActiveSessions(ctx)
		if err != nil {
			pass.RealmsUnread++
			errs = append(errs, fmt.Errorf("identity provider %s: list sessions: %w", key, err))
		}
		for _, sess := range sessions {
			if recoveryCodeUsedAt(sess).IsZero() {
				continue
			}
			n, err := s.sweepRecoverySession(r, key, sess)
			pass.Ended += n
			if err != nil {
				pass.SessionsSkipped++
				errs = append(errs, fmt.Errorf("identity provider %s: session %s: %w", key, sess.ID, err))
			}
		}
	}
	return pass, errors.Join(errs...)
}

// sweepRecoverySession applies the rule to one listed session. A session or an
// identity Kratos no longer has needs nothing.
func (s *Server) sweepRecoverySession(r *http.Request, idpKey string, sess kratos.Session) (int, error) {
	cli := s.Kratos[idpKey]
	identityID, err := cli.GetSessionIdentityID(r.Context(), sess.ID)
	if kratos.IsNotFound(err) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	id, err := cli.GetIdentity(r.Context(), identityID)
	if kratos.IsNotFound(err) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	return s.endRecoverySessions(r, idpKey, id, []kratos.Session{sess}, "<recovery-session-sweeper>")
}

var errNoKratos = errors.New("no identity provider configured")

// recoverySweepReady says whether there is a Kratos to sweep. The clients are
// fixed when the console starts, so having none is reported once, not every
// pass.
func (s *Server) recoverySweepReady() error {
	for _, cli := range s.Kratos {
		if cli != nil {
			return nil
		}
	}
	return errNoKratos
}

// RunRecoverySweep runs SweepRecoverySessions every interval until ctx ends.
// With no Kratos configured it logs one warning and returns, since none can
// appear while the console runs.
func (s *Server) RunRecoverySweep(ctx context.Context, every time.Duration) {
	if err := s.recoverySweepReady(); err != nil {
		slog.WarnContext(ctx, "recovery session sweep not started", slog.Any("error", err))
		return
	}
	slog.InfoContext(ctx, "recovery session sweep armed", slog.Duration("every", every))
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			pass, err := s.SweepRecoverySessions(ctx)
			logRecoverySweep(ctx, pass, err)
		}
	}
}

// logRecoverySweep reports a pass: an incomplete one always, as a warning with
// its counts, and a complete one when it ended something.
func logRecoverySweep(ctx context.Context, pass recoverySweep, err error) {
	switch {
	case err != nil:
		slog.WarnContext(ctx, "recovery session sweep incomplete", slog.Int("ended", pass.Ended),
			slog.Int("realms_unread", pass.RealmsUnread), slog.Int("sessions_skipped", pass.SessionsSkipped), slog.Any("error", err))
	case pass.Ended > 0:
		slog.InfoContext(ctx, "recovery session sweep pass", slog.Int("ended", pass.Ended))
	}
}
