package handlers

import (
	"context"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/web"
)

// The request page offers approval to a second person and release to the
// requester once approved, and nothing to anyone else.
func TestRecoveryRequestPage(t *testing.T) {
	base, err := loadTemplates()
	if err != nil {
		t.Fatal(err)
	}
	data, err := fs.ReadFile(web.FS, "templates/recovery_request.html")
	if err != nil {
		t.Fatal(err)
	}
	render := func(v *pageVars) string {
		tm, _ := base.Clone()
		if _, err := tm.New("recovery_request").Parse(string(data)); err != nil {
			t.Fatal(err)
		}
		var b strings.Builder
		if err := tm.ExecuteTemplate(&b, "layout", v); err != nil {
			t.Fatal(err)
		}
		return b.String()
	}
	req := &onboardstore.RecoveryRequest{ID: "req-1", Subject: "id-1", SubjectEmail: "u@example.org", Requester: "pa@example.org", Reason: "r", Privileged: true}
	page := render(&pageVars{RecoveryRequest: req, RecoveryApproveBy: "a person on goatnet_rebuild_approvers", CanApprove: true})
	for _, want := range []string{"u@example.org", "a privileged person", "pa@example.org", "goatnet_rebuild_approvers", "/recovery-requests/req-1/approve", "Not approved yet"} {
		if !strings.Contains(page, want) {
			t.Fatalf("approval view lacks %q", want)
		}
	}
	if strings.Contains(page, "/mint") {
		t.Fatal("approval view offers the release")
	}
	req.Approver = "pa2@example.org"
	page = render(&pageVars{RecoveryRequest: req, CanRelease: true})
	if !strings.Contains(page, "/recovery-requests/req-1/mint") || strings.Contains(page, "/approve") || !strings.Contains(page, "pa2@example.org") {
		t.Fatal("release view wrong")
	}
	if page := render(&pageVars{RecoveryRequest: req}); strings.Contains(page, "<form method=\"post\" action=\"/recovery-requests/") {
		t.Fatal("a view with no action offers one")
	}
}

// The queue lists each waiting request, links it in its own identity
// provider, and says when this session may approve it.
func TestRecoveryRequestsQueuePage(t *testing.T) {
	base, err := loadTemplates()
	if err != nil {
		t.Fatal(err)
	}
	data, err := fs.ReadFile(web.FS, "templates/recovery_requests.html")
	if err != nil {
		t.Fatal(err)
	}
	tm, _ := base.Clone()
	if _, err := tm.New("recovery_requests").Parse(string(data)); err != nil {
		t.Fatal(err)
	}
	var b strings.Builder
	rows := []recoveryRequestRow{
		{Request: onboardstore.RecoveryRequest{ID: "req-1", SubjectEmail: "u@example.org", Requester: "pa@example.org", IdP: "tenant", Privileged: true}, CanApprove: true},
		{Request: onboardstore.RecoveryRequest{ID: "req-2", SubjectEmail: "v@example.org", Requester: "iam@example.org", IdP: "tenant", Approver: "pa2@example.org"}, ExpiresAt: "2026-01-02T04:04:05Z"},
		{Request: onboardstore.RecoveryRequest{ID: "req-3", SubjectEmail: "w@example.org", Requester: "iam@example.org", IdP: "tenant", Approver: "pa2@example.org", UsedHere: true}},
	}
	if err := tm.ExecuteTemplate(&b, "layout", &pageVars{RecoveryRequestRows: rows}); err != nil {
		t.Fatal(err)
	}
	page := b.String()
	for _, want := range []string{"/recovery-requests/req-1?idp=tenant", "Review and approve", "a rebuild approver", "approved by pa2@example.org", "an identity administrator", "Recovery requests", "2026-01-02T04:04:05Z", "used for release"} {
		if !strings.Contains(page, want) {
			t.Fatalf("queue page lacks %q", want)
		}
	}
	// A request is used before its code is minted, so the page cannot say the
	// code was released, nor when a request expires except from the request.
	for _, wrong := range []string{"released<", "after a day"} {
		if strings.Contains(page, wrong) {
			t.Fatalf("queue page says %q", wrong)
		}
	}
	b.Reset()
	if err := tm.ExecuteTemplate(&b, "layout", &pageVars{}); err != nil || !strings.Contains(b.String(), "No request is waiting") {
		t.Fatalf("empty queue: %v", err)
	}
}

// With a one-hour RECOVERY_LIFESPAN the queue shows that a request expires in
// an hour.
func TestRecoveryRequestsQueueShowsEachRequestsOwnExpiry(t *testing.T) {
	s, _ := tcServer(t)
	s.Cfg.RecoveryLifespan = time.Hour
	asked := time.Now()
	if _, err := s.Onboard.CreateRecoveryRequest(context.Background(), onboardstore.RecoveryRequest{
		Subject: tcU, SubjectEmail: "u@example.org", IdP: "tenant", Requester: "iam@example.org", RequesterID: tcIAM, Reason: "r",
		RequestedAt: asked.Unix(), ExpiresAt: asked.Add(s.recoveryLifespan()).Unix(),
	}); err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(context.Background(), http.MethodGet, "/recovery-requests", nil)
	w := httptest.NewRecorder()
	s.handleRecoveryRequests(w, r)
	if want := asked.Add(time.Hour).UTC().Format(time.RFC3339); w.Code != http.StatusOK || !strings.Contains(w.Body.String(), want) {
		t.Fatalf("status %d, page lacks %s", w.Code, want)
	}
}
