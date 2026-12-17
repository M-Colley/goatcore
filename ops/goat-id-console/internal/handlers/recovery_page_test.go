package handlers

import (
	"io/fs"
	"strings"
	"testing"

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
		{Request: onboardstore.RecoveryRequest{ID: "req-2", SubjectEmail: "v@example.org", Requester: "iam@example.org", IdP: "tenant", Approver: "pa2@example.org"}},
	}
	if err := tm.ExecuteTemplate(&b, "layout", &pageVars{RecoveryRequestRows: rows}); err != nil {
		t.Fatal(err)
	}
	page := b.String()
	for _, want := range []string{"/recovery-requests/req-1?idp=tenant", "Review and approve", "a rebuild approver", "approved by pa2@example.org", "an identity administrator", "Recovery requests"} {
		if !strings.Contains(page, want) {
			t.Fatalf("queue page lacks %q", want)
		}
	}
	b.Reset()
	if err := tm.ExecuteTemplate(&b, "layout", &pageVars{}); err != nil || !strings.Contains(b.String(), "No request is waiting") {
		t.Fatalf("empty queue: %v", err)
	}
}
