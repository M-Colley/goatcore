package handlers

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// The NetBird role is read through the management API with the enrolment
// token; a service user never matches, a person with no NetBird user reads
// as "" (read), and an API that is not configured or fails is unread.
func TestNetbirdUserRole(t *testing.T) {
	nb := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/users" || r.Header.Get("Authorization") != "Token nb-token" {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		_, _ = w.Write([]byte(`[{"email":"owner@example.org","role":"owner"},
			{"id":"kratos-id-7","email":"","role":"admin"},
			{"email":"svc@example.org","role":"admin","is_service_user":true},
			{"email":"user@example.org","role":"user"},
			{"email":"net@example.org","role":"user"},
			{"email":"net@example.org","role":"network_admin"},
			{"email":"net@example.org","role":"admin"},
			{"email":"billing@example.org","role":"billing_admin"}]`))
	}))
	defer nb.Close()
	s := &Server{Cfg: &config.Config{NotifyMgmtURL: nb.URL, EnrollWatchToken: "nb-token"}}
	ctx := context.Background()
	for _, tc := range []struct {
		id, email, role string
		ok              bool
	}{
		{"", "Owner@Example.org", "owner", true},
		{"", "user@example.org", "user", true},
		{"", "svc@example.org", "", true},
		{"", "nobody@example.org", "", true},
		// An admin whose NetBird user has no address is found by its id.
		{"kratos-id-7", "someone@example.org", "admin", true},
		// The highest role of every match counts.
		{"kratos-id-7", "user@example.org", "admin", true},
		// A role outside the four ranks highest: it is never dropped.
		{"", "net@example.org", "network_admin", true},
		{"", "billing@example.org", "billing_admin", true},
	} {
		if role, ok := s.netbirdUserRole(ctx, tc.id, tc.email); role != tc.role || ok != tc.ok {
			t.Fatalf("%s/%s: got %q %v, want %q %v", tc.id, tc.email, role, ok, tc.role, tc.ok)
		}
	}
	// An incomplete answer is unread: a null body, or a matched user with no
	// role; an empty list is read, and names nobody.
	for body, want := range map[string]bool{`null`: false, `[{"id":"id-9"}]`: false, `[{"id":"id-9","role":""}]`: false, `[]`: true} {
		nb2 := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { _, _ = w.Write([]byte(body)) }))
		s2 := &Server{Cfg: &config.Config{NotifyMgmtURL: nb2.URL, EnrollWatchToken: "nb-token"}}
		if role, ok := s2.netbirdUserRole(ctx, "id-9", "x@example.org"); ok != want || role != "" {
			t.Fatalf("%s: got %q %v, want read=%v", body, role, ok, want)
		}
		nb2.Close()
	}
	s.Cfg.EnrollWatchToken = "wrong"
	if _, ok := s.netbirdUserRole(ctx, "", "owner@example.org"); ok {
		t.Fatal("a refused API call was read")
	}
	s.Cfg.EnrollWatchToken = ""
	if _, ok := s.netbirdUserRole(ctx, "", "owner@example.org"); ok {
		t.Fatal("an unconfigured API was read")
	}
}

// With no onboarding store and no NetBird API, every fact beyond the identity
// is unread, so the subject is privileged and needs an approval.
func TestRecoveryFactsUnreadAreFailClosed(t *testing.T) {
	kr := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"id":"id-1","traits":{"email":"user@example.org"},"created_at":"2030-01-01T00:00:00Z"}`))
	}))
	defer kr.Close()
	s := &Server{Cfg: &config.Config{}}
	f := s.readRecoverySubjectFacts(context.Background(), kratos.NewClient(kr.URL), "id-1")
	if f.Identity == nil || f.MintsRead || f.NetBirdRead || f.HandleRead {
		t.Fatalf("facts: %+v", f)
	}
	if c := classifyRecoverySubject(f, f.Identity.CreatedAt, 24*time.Hour); !c.Privileged || !c.NeedsApproval() {
		t.Fatalf("class: %+v", c)
	}
}

// An active operator key recorded with no address leaves the fact unread.
func TestAnyKeyWithoutEmail(t *testing.T) {
	with := []*onboardstore.OperatorKey{{Handle: "a", Email: "a@example.org"}, {Handle: "b"}}
	if !anyKeyWithoutEmail(with) || anyKeyWithoutEmail(with[:1]) {
		t.Fatal("anyKeyWithoutEmail")
	}
	if !operatorKeyHeldBy(with, "A@example.org") || operatorKeyHeldBy(with, "b@example.org") {
		t.Fatal("operatorKeyHeldBy")
	}
}
