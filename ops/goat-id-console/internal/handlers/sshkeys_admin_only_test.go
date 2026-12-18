package handlers

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// The SSH-key queue and its decisions are behind adminGate. A session the
// portal resolves as a sponsor, with no admin group, is refused the page and
// every decision with 403, and the rows stay as they were. An admin still
// decides.
func TestSSHKeyQueue_adminOnly(t *testing.T) {
	s := newOnboardTestServer(t)
	s.Cfg.DevBypassAuth = false
	// A portal that WOULD resolve this login as a sponsor: sponsorship buys
	// no entry here.
	portalURL, _ := fakeSponsorPortal(t, nil, map[string]sponsorLookupResponse{
		"sponsor@example.org": {Org: "0ff404dd", SponsorAuthorized: true, SponsorMaxTier: "developer"},
	})
	s.Cfg.PortalInternalURL = portalURL
	s.Cfg.PortalLookupToken = "svc-token"
	h := s.Routes()
	ctx := context.Background()

	submitted := submitKey(t, s, "cand-submitted")
	approved := submitKey(t, s, "cand-approved")
	if err := s.Onboard.ApproveSSHKey(ctx, approved, "setup"); err != nil {
		t.Fatalf("seed approved key: %v", err)
	}
	status := func(id string) string {
		t.Helper()
		k, err := s.Onboard.SSHKeyByID(ctx, id)
		if err != nil {
			t.Fatalf("read key %s: %v", id, err)
		}
		return k.Status
	}

	get := func(email, groups string) *httptest.ResponseRecorder {
		r := httptest.NewRequestWithContext(ctx, "GET", "/onboarding/ssh-keys?status=all", nil)
		r.Header.Set("X-Forwarded-Email", email)
		r.Header.Set("X-Forwarded-Groups", groups)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}
	if w := get("sponsor@example.org", "DEVELOPER"); w.Code != http.StatusForbidden {
		t.Fatalf("sponsor queue GET = %d, want 403", w.Code)
	}
	if w := get("admin@example.org", "ADMINS"); w.Code != http.StatusOK {
		t.Fatalf("admin queue GET = %d, want 200; %s", w.Code, w.Body.String())
	}
	// The matrix drives the gate (ADR 1073): IAM-ADMIN passes too.
	if w := get("iam@example.org", "IAM-ADMIN"); w.Code != http.StatusOK {
		t.Fatalf("iam-admin queue GET = %d, want 200", w.Code)
	}

	form := url.Values{"csrf": {s.csrfNonce}}
	for _, tc := range []struct{ id, action, want string }{
		{submitted, "approve", onboardstore.SSHKeySubmitted},
		{submitted, "reject", onboardstore.SSHKeySubmitted},
		{submitted, "revoke", onboardstore.SSHKeySubmitted},
		{approved, "revoke", onboardstore.SSHKeyApproved},
		{approved, "reject", onboardstore.SSHKeyApproved},
	} {
		w := browserForm(t, h, "sponsor@example.org", "DEVELOPER", "/ssh-keys/"+tc.id+"/"+tc.action, form)
		if w.Code != http.StatusForbidden {
			t.Fatalf("sponsor %s = %d, want 403", tc.action, w.Code)
		}
		if got := status(tc.id); got != tc.want {
			t.Fatalf("row after sponsor %s = %q, want untouched %q", tc.action, got, tc.want)
		}
	}
	for _, event := range s.Audit.Recent(50) {
		if len(event.Action) >= 8 && event.Action[:8] == "ssh_key_" {
			t.Fatalf("sponsor attempts recorded a decision: %s", event.Action)
		}
	}

	// An admin decides both rows.
	if w := browserForm(t, h, "admin@example.org", "ADMINS", "/ssh-keys/"+submitted+"/approve", form); w.Code != http.StatusOK {
		t.Fatalf("admin approve = %d, want 200; %s", w.Code, w.Body.String())
	}
	if got := status(submitted); got != onboardstore.SSHKeyApproved {
		t.Fatalf("row after admin approve = %q, want approved", got)
	}
	if w := browserForm(t, h, "admin@example.org", "ADMINS", "/ssh-keys/"+approved+"/revoke", form); w.Code != http.StatusOK {
		t.Fatalf("admin revoke = %d, want 200; %s", w.Code, w.Body.String())
	}
	if got := status(approved); got != onboardstore.SSHKeyRevoked {
		t.Fatalf("row after admin revoke = %q, want revoked", got)
	}
}
