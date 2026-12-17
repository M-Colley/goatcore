package handlers

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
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
	if c := post("Bearer hook-token", `{"identity_id":"id-1","idp":"operator"}`); c != http.StatusBadRequest {
		t.Fatalf("another identity provider: %d", c)
	}
	if c := post("Bearer hook-token", `{"identity_id":"nobody"}`); c != http.StatusNotFound {
		t.Fatalf("unknown identity: %d", c)
	}
	if len(deleted) != 0 {
		t.Fatalf("ended before an accepted call: %v", deleted)
	}
	if c := post("Bearer hook-token", `{"identity_id":"id-1","idp":"tenant"}`); c != http.StatusNoContent {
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

// sweepKratos serves the admin API calls the sweep makes, as Kratos v1.3.1 does:
// GET /admin/sessions ignores page and per_page, leaves the identity null, and
// links to the next page by token.
type sweepKratos struct {
	URL         string
	pageSize    int             // rows per page, whatever the caller asks for
	failList    bool            // GET /admin/sessions answers 500
	failDisable map[string]bool // sessions whose DELETE answers 500
	goneAtEnd   map[string]bool // sessions whose DELETE answers 404
	onDisable   func(id string) // runs when a DELETE arrives, before it is answered

	mu       sync.Mutex
	sessions []sweepSession
	passkeys map[string]time.Time // identity id -> added_at of a passwordless key
	ended    []string
}

type sweepSession struct {
	id, identity, method string
	at                   time.Time
}

func newSweepKratos(t *testing.T, sessions ...sweepSession) *sweepKratos {
	t.Helper()
	f := &sweepKratos{pageSize: 250, sessions: sessions, passkeys: map[string]time.Time{}, failDisable: map[string]bool{}}
	srv := httptest.NewServer(http.HandlerFunc(f.serve))
	t.Cleanup(srv.Close)
	f.URL = srv.URL
	return f
}

func (f *sweepKratos) row(x sweepSession, withIdentity bool) map[string]any {
	out := map[string]any{"id": x.id, "active": !slices.Contains(f.ended, x.id), "identity": nil,
		"authentication_methods": []map[string]any{{"method": x.method, "completed_at": x.at.UTC().Format(time.RFC3339Nano)}}}
	if withIdentity {
		out["identity"] = map[string]any{"id": x.identity}
	}
	return out
}

func (f *sweepKratos) serve(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	send := func(v any) { _ = json.NewEncoder(w).Encode(v) }
	path := strings.TrimPrefix(r.URL.Path, "/admin/")
	switch {
	case r.Method == http.MethodGet && path == "sessions":
		if f.failList {
			http.Error(w, "down", http.StatusInternalServerError)
			return
		}
		start, _ := strconv.Atoi(r.URL.Query().Get("page_token"))
		rows := []map[string]any{}
		for i := start; i < len(f.sessions) && len(rows) < f.pageSize; i++ {
			rows = append(rows, f.row(f.sessions[i], false))
		}
		link := `<http://kratos/admin/sessions?active=true&page_token=0>; rel="first"`
		if next := start + len(rows); next < len(f.sessions) {
			link += `,<http://kratos/admin/sessions?active=true&page_token=` + strconv.Itoa(next) + `>; rel="next"`
		}
		w.Header().Set("Link", link)
		send(rows)
	case r.Method == http.MethodGet && strings.HasPrefix(path, "sessions/"):
		for _, x := range f.sessions {
			if x.id == strings.TrimPrefix(path, "sessions/") {
				send(f.row(x, r.URL.Query().Get("expand") == "identity"))
				return
			}
		}
		http.NotFound(w, r)
	case r.Method == http.MethodDelete && strings.HasPrefix(path, "sessions/"):
		id := strings.TrimPrefix(path, "sessions/")
		if f.onDisable != nil {
			f.onDisable(id)
		}
		if f.goneAtEnd[id] {
			http.NotFound(w, r)
			return
		}
		if f.failDisable[id] {
			http.Error(w, "down", http.StatusInternalServerError)
			return
		}
		f.ended = append(f.ended, id)
		w.WriteHeader(http.StatusNoContent)
	case r.Method == http.MethodGet && strings.HasPrefix(path, "identities/"):
		id, list := strings.CutSuffix(strings.TrimPrefix(path, "identities/"), "/sessions")
		rows := []map[string]any{}
		for _, x := range f.sessions {
			if x.identity == id {
				rows = append(rows, f.row(x, true))
			}
		}
		switch {
		case len(rows) == 0:
			http.NotFound(w, r)
		case list:
			send(rows)
		default:
			creds := map[string]any{}
			if at, ok := f.passkeys[id]; ok {
				creds["webauthn"] = map[string]any{"config": map[string]any{"credentials": []map[string]any{
					{"is_passwordless": true, "added_at": at.UTC().Format(time.RFC3339Nano)}}}}
			}
			send(map[string]any{"id": id, "traits": map[string]any{"email": "u@example.org"}, "credentials": creds})
		}
	default:
		http.NotFound(w, r)
	}
}

func (f *sweepKratos) endedIDs() string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return strings.Join(f.ended, ",")
}

func sweepServer(realms map[string]*sweepKratos) *Server {
	s := &Server{Cfg: &config.Config{}, Audit: audit.NewStderrEmitter(16), Kratos: map[string]*kratos.Client{}}
	for key, f := range realms {
		s.Kratos[key] = kratos.NewClient(f.URL)
	}
	return s
}

// sweepOnce runs one pass and returns how many sessions it ended.
func sweepOnce(s *Server) (int, error) {
	pass, err := s.SweepRecoverySessions(context.Background())
	return pass.Ended, err
}

func recordMint(t *testing.T, s *Server, subject string, minted, expires time.Time) {
	t.Helper()
	if _, err := s.Onboard.RecordRecoveryMint(context.Background(), onboardstore.RecoveryMint{Subject: subject, Minter: "m",
		MintedAt: minted.Unix(), ExpiresAt: expires.Unix(), Reason: "r"}); err != nil {
		t.Fatal(err)
	}
}

// One pass ends the code sessions the rule names and leaves every other one.
func TestSweepRecoverySessions(t *testing.T) {
	now := time.Now()
	f := newSweepKratos(t,
		sweepSession{"hour-passed", "a", "code_recovery", now.Add(-61 * time.Minute)},
		sweepSession{"within-hour", "b", "code_recovery", now.Add(-10 * time.Minute)},
		sweepSession{"passkey-added", "c", "code_recovery", now.Add(-10 * time.Minute)},
		sweepSession{"passkey-sign-in", "d", "webauthn", now.Add(-5 * time.Hour)},
		// Links are not enabled, so link_recovery is not in recoveryMethods.
		sweepSession{"link", "e", "link_recovery", now.Add(-5 * time.Hour)})
	f.passkeys["c"] = now.Add(-time.Minute)
	n, err := sweepOnce(sweepServer(map[string]*sweepKratos{"tenant": f}))
	if err != nil || n != 2 || f.endedIDs() != "hour-passed,passkey-added" {
		t.Fatalf("ended %d (%v): %s", n, err, f.endedIDs())
	}
}

// The operator provider's sessions are swept in the operator's Kratos.
func TestSweepRecoverySessionsInTheOperatorRealm(t *testing.T) {
	now := time.Now()
	tenant := newSweepKratos(t)
	operator := newSweepKratos(t, sweepSession{"op-code", "op", "code_recovery", now.Add(-2 * time.Hour)})
	s := newOnboardTestServer(t)
	s.Kratos = sweepServer(map[string]*sweepKratos{"tenant": tenant, "operator": operator}).Kratos
	recordMint(t, s, "op", now.Add(-3*time.Hour), now.Add(21*time.Hour))
	n, err := sweepOnce(s)
	if err != nil || n != 1 || operator.endedIDs() != "op-code" || tenant.endedIDs() != "" {
		t.Fatalf("ended %d (%v): operator %q, tenant %q", n, err, operator.endedIDs(), tenant.endedIDs())
	}
}

// A live code session ends however long ago its code was minted: a later
// sign-in in the same session moves its expiry.
func TestSweepRecoverySessionsWithAnOldMint(t *testing.T) {
	now := time.Now()
	f := newSweepKratos(t, sweepSession{"old-mint", "a", "code_recovery", now.Add(-70 * time.Hour)})
	s := newOnboardTestServer(t)
	s.Kratos = sweepServer(map[string]*sweepKratos{"tenant": f}).Kratos
	recordMint(t, s, "a", now.Add(-72*time.Hour), now.Add(-48*time.Hour))
	if n, err := sweepOnce(s); err != nil || n != 1 || f.endedIDs() != "old-mint" {
		t.Fatalf("ended %d (%v): %s", n, err, f.endedIDs())
	}
}

// Lowering RECOVERY_LIFESPAN does not take a code minted under the longer one
// out of the sweep.
func TestSweepRecoverySessionsAfterTheLifespanIsLowered(t *testing.T) {
	now := time.Now()
	f := newSweepKratos(t, sweepSession{"long-code", "a", "code_recovery", now.Add(-2 * time.Hour)})
	s := newOnboardTestServer(t)
	s.Kratos = sweepServer(map[string]*sweepKratos{"tenant": f}).Kratos
	recordMint(t, s, "a", now.Add(-70*time.Hour), now.Add(2*time.Hour))
	s.Cfg.RecoveryLifespan = time.Hour
	if n, err := sweepOnce(s); err != nil || n != 1 || f.endedIDs() != "long-code" {
		t.Fatalf("ended %d (%v): %s", n, err, f.endedIDs())
	}
}

// Every page of the session list is read.
func TestSweepRecoverySessionsReadsEveryPage(t *testing.T) {
	old := time.Now().Add(-2 * time.Hour)
	f := newSweepKratos(t, sweepSession{"s1", "a", "code_recovery", old}, sweepSession{"s2", "b", "webauthn", old},
		sweepSession{"s3", "c", "code_recovery", old}, sweepSession{"s4", "d", "webauthn", old}, sweepSession{"s5", "e", "code_recovery", old})
	f.pageSize = 2
	if n, err := sweepOnce(sweepServer(map[string]*sweepKratos{"tenant": f})); err != nil || n != 3 || f.endedIDs() != "s1,s3,s5" {
		t.Fatalf("ended %d (%v): %s", n, err, f.endedIDs())
	}
}

// A provider that cannot be listed does not stop the other, and the pass is
// counted and logged as incomplete.
func TestSweepRecoverySessionsWithOneRealmDown(t *testing.T) {
	now := time.Now()
	operator := newSweepKratos(t)
	operator.failList = true
	tenant := newSweepKratos(t, sweepSession{"t-code", "a", "code_recovery", now.Add(-2 * time.Hour)})
	s := sweepServer(map[string]*sweepKratos{"operator": operator, "tenant": tenant})
	pass, err := s.SweepRecoverySessions(context.Background())
	if err == nil || !strings.Contains(err.Error(), "identity provider operator") {
		t.Fatalf("the pass does not name the provider it could not read: %v", err)
	}
	if pass != (recoverySweep{Ended: 1, RealmsUnread: 1}) || tenant.endedIDs() != "t-code" {
		t.Fatalf("%+v, tenant %q", pass, tenant.endedIDs())
	}
	var buf bytes.Buffer
	saved := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(saved) })
	logRecoverySweep(context.Background(), pass, err)
	if got := buf.String(); !strings.Contains(got, "level=WARN") || !strings.Contains(got, "incomplete") || !strings.Contains(got, "realms_unread=1") {
		t.Fatalf("logged %s", got)
	}
}

// A session Kratos refuses to end does not stop the next one, and is counted.
func TestSweepRecoverySessionsCountsWhatItCouldNotEnd(t *testing.T) {
	old := time.Now().Add(-2 * time.Hour)
	f := newSweepKratos(t, sweepSession{"stuck", "a", "code_recovery", old}, sweepSession{"next", "b", "code_recovery", old})
	f.failDisable["stuck"] = true
	pass, err := sweepServer(map[string]*sweepKratos{"tenant": f}).SweepRecoverySessions(context.Background())
	if err == nil || pass != (recoverySweep{Ended: 1, SessionsSkipped: 1}) || f.endedIDs() != "next" {
		t.Fatalf("%+v (%v): %s", pass, err, f.endedIDs())
	}
}

// auditTrail lists the events the sweep and the hook wrote, oldest first.
func auditTrail(s *Server) []string {
	events := s.Audit.Recent(0)
	var out []string
	for i := len(events) - 1; i >= 0; i-- {
		e := events[i]
		out = append(out, strings.Join([]string{e.Action, e.Target.IdPKey, e.Target.IdentityID, e.Target.InviteTokenPrefix,
			fmt.Sprint(e.After["session"]), fmt.Sprint(e.After["why"]), e.Result}, " "))
	}
	return out
}

// The record that a session is being ended is written before Kratos is asked,
// and names the identity as the target.
func TestEndingARecoverySessionIsAuditedBeforeKratosIsAsked(t *testing.T) {
	f := newSweepKratos(t, sweepSession{"s", "a", "code_recovery", time.Now().Add(-2 * time.Hour)})
	s := sweepServer(map[string]*sweepKratos{"tenant": f})
	var atDelete []string
	f.onDisable = func(string) { atDelete = auditTrail(s) }
	if n, err := sweepOnce(s); err != nil || n != 1 {
		t.Fatalf("ended %d (%v)", n, err)
	}
	ending := "recovery_session_ending tenant a  s hour_passed ok"
	if !slices.Equal(atDelete, []string{ending}) {
		t.Fatalf("audit trail when Kratos was asked: %q", atDelete)
	}
	if got := auditTrail(s); !slices.Equal(got, []string{ending, "recovery_session_ended tenant a  s hour_passed ok"}) {
		t.Fatalf("audit trail: %q", got)
	}
}

// lostAudit is an audit trail that cannot be written.
type lostAudit struct {
	*audit.StderrEmitter
	lost []string
}

func (l *lostAudit) Emit(_ context.Context, e audit.Event) { l.lost = append(l.lost, e.Action) }

// A failed audit write does not leave the session open.
func TestARecoverySessionEndsWhenItsAuditRecordCannotBeWritten(t *testing.T) {
	f := newSweepKratos(t, sweepSession{"s", "a", "code_recovery", time.Now().Add(-2 * time.Hour)})
	s := sweepServer(map[string]*sweepKratos{"tenant": f})
	trail := &lostAudit{StderrEmitter: audit.NewStderrEmitter(1)}
	s.Audit = trail
	var lostAtDelete []string
	f.onDisable = func(string) { lostAtDelete = slices.Clone(trail.lost) }
	if n, err := sweepOnce(s); err != nil || n != 1 {
		t.Fatalf("ended %d (%v)", n, err)
	}
	if !slices.Equal(lostAtDelete, []string{"recovery_session_ending"}) {
		t.Fatalf("records lost when Kratos was asked: %q", lostAtDelete)
	}
}

// A session that ends by itself before the delete leaves the pass complete.
func TestSweepRecoverySessionsTakesAGoneSessionAsDone(t *testing.T) {
	f := newSweepKratos(t, sweepSession{"s", "a", "code_recovery", time.Now().Add(-2 * time.Hour)})
	f.goneAtEnd = map[string]bool{"s": true}
	s := sweepServer(map[string]*sweepKratos{"tenant": f})
	pass, err := s.SweepRecoverySessions(context.Background())
	if err != nil || pass != (recoverySweep{}) {
		t.Fatalf("%+v (%v)", pass, err)
	}
	if got := auditTrail(s); len(got) != 2 || got[1] != "recovery_session_ended tenant a  s already_gone ok" {
		t.Fatalf("audit trail: %q", got)
	}
}

// With no Kratos the sweep warns once and does not start, rather than
// warning on every pass.
func TestRunRecoverySweepWarnsOnceWithoutKratos(t *testing.T) {
	var buf bytes.Buffer
	saved := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(saved) })

	s := &Server{Cfg: &config.Config{}}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	done := make(chan struct{})
	go func() { s.RunRecoverySweep(ctx, time.Millisecond); close(done) }()
	select {
	case <-done:
	case <-ctx.Done():
		t.Fatal("the sweep kept running with no identity provider")
	}
	if got := strings.Count(buf.String(), "level=WARN"); got != 1 || !strings.Contains(buf.String(), "no identity provider configured") {
		t.Fatalf("want one warning naming the missing provider, got %d:\n%s", got, buf.String())
	}
}
