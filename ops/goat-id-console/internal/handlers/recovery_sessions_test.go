package handlers

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
)

func TestRecoverySessionsToEnd(t *testing.T) {
	t0 := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	code := func(id string, at time.Time) kratos.Session {
		return kratos.Session{ID: id, Active: true, AuthenticationMethods: []kratos.AuthenticationMethod{{Method: "code_recovery", CompletedAt: at}}}
	}
	other := kratos.Session{ID: "pw", Active: true, AuthenticationMethods: []kratos.AuthenticationMethod{{Method: "webauthn", CompletedAt: t0}}}
	for _, tc := range []struct {
		name  string
		added []time.Time
		now   time.Time
		want  string
	}{
		{"a passkey added after the code", []time.Time{t0.Add(5 * time.Minute)}, t0.Add(6 * time.Minute), "s1:passkey_added"},
		{"no passkey, within the hour", nil, t0.Add(59 * time.Minute), ""},
		{"no passkey, the hour passed", nil, t0.Add(time.Hour), "s1:hour_passed"},
		{"only a passkey older than the code, within the hour", []time.Time{t0.Add(-time.Hour)}, t0.Add(10 * time.Minute), ""},
		{"only a passkey older than the code, the hour passed", []time.Time{t0.Add(-time.Hour)}, t0.Add(61 * time.Minute), "s1:hour_passed"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var got []string
			for _, e := range recoverySessionsToEnd([]kratos.Session{code("s1", t0), other}, tc.added, tc.now) {
				got = append(got, e.SessionID+":"+e.Why)
			}
			if strings.Join(got, ",") != tc.want {
				t.Fatalf("got %v, want %q", got, tc.want)
			}
		})
	}
}

// The hook refuses without the token, takes only the id from the body, and
// ends only the code's session once a passkey was added after it.
func TestPasskeyRegisteredHook(t *testing.T) {
	codeAt := time.Now().Add(-10 * time.Minute).UTC().Format(time.RFC3339)
	addedAt := time.Now().Add(-1 * time.Minute).UTC().Format(time.RFC3339)
	var mu sync.Mutex
	var deleted []string
	kr := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodGet && r.URL.Path == "/admin/identities/id-1":
			_, _ = w.Write([]byte(`{"id":"id-1","traits":{"email":"u@example.org"},"credentials":{"webauthn":{"config":{"credentials":[{"is_passwordless":true,"added_at":"` + addedAt + `"}]}}}}`))
		case r.Method == http.MethodGet && r.URL.Path == "/admin/identities/id-1/sessions":
			_, _ = w.Write([]byte(`[{"id":"code-s","active":true,"authentication_methods":[{"method":"code_recovery","completed_at":"` + codeAt + `"}]},
				{"id":"other-s","active":true,"authentication_methods":[{"method":"webauthn","completed_at":"` + addedAt + `"}]}]`))
		case r.Method == http.MethodDelete && strings.HasPrefix(r.URL.Path, "/admin/sessions/"):
			mu.Lock()
			deleted = append(deleted, strings.TrimPrefix(r.URL.Path, "/admin/sessions/"))
			mu.Unlock()
			w.WriteHeader(http.StatusNoContent)
		default:
			http.NotFound(w, r)
		}
	}))
	defer kr.Close()
	s := &Server{Cfg: &config.Config{RecoveryHookToken: "hook-token"}, Kratos: map[string]*kratos.Client{"tenant": kratos.NewClient(kr.URL)}, Audit: audit.NewStderrEmitter(16)}
	post := func(auth, body string) int {
		req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/internal/recovery/passkey-registered", strings.NewReader(body))
		if auth != "" {
			req.Header.Set("Authorization", auth)
		}
		rec := httptest.NewRecorder()
		s.handlePasskeyRegistered(rec, req)
		return rec.Code
	}
	if c := post("", `{"identity_id":"id-1"}`); c != http.StatusUnauthorized {
		t.Fatalf("no token: %d", c)
	}
	if c := post("Bearer wrong", `{"identity_id":"id-1"}`); c != http.StatusUnauthorized {
		t.Fatalf("wrong token: %d", c)
	}
	if c := post("Bearer hook-token", `{}`); c != http.StatusBadRequest {
		t.Fatalf("no id: %d", c)
	}
	if len(deleted) != 0 {
		t.Fatalf("ended before an accepted call: %v", deleted)
	}
	if c := post("Bearer hook-token", `{"identity_id":"id-1"}`); c != http.StatusNoContent {
		t.Fatalf("accepted call: %d", c)
	}
	if strings.Join(deleted, ",") != "code-s" {
		t.Fatalf("ended %v, want only code-s", deleted)
	}
	s.Cfg.RecoveryHookToken = ""
	if c := post("Bearer hook-token", `{"identity_id":"id-1"}`); c != http.StatusServiceUnavailable {
		t.Fatalf("unconfigured: %d", c)
	}
}
