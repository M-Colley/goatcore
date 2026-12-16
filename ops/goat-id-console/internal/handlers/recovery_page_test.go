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
