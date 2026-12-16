package handlers

import (
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

// Only the explicit, single-repository client may build collaborator URLs.
// No lifecycle handler may invoke that client or restore the old policy/token.
func TestGitHubGrantsRequireTheExplicitSecurityNoticeAction(t *testing.T) {
	_, source, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("locate console source")
	}
	internal := filepath.Dir(filepath.Dir(source))
	sourceRoot, err := os.OpenRoot(internal)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := sourceRoot.Close(); err != nil {
			t.Error(err)
		}
	})
	err = fs.WalkDir(sourceRoot.FS(), ".", func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return nil
		}
		contents, err := sourceRoot.ReadFile(path)
		if err != nil {
			return err
		}
		for _, retired := range []string{"collaborators", "GITHUB_ONBOARD_TOKEN", "REPO_ACCESS_CONFIG"} {
			if retired == "collaborators" && (path == "securityadvance/client.go" || path == "securityadvance/offboard.go") {
				continue
			}
			if strings.Contains(string(contents), retired) {
				t.Errorf("%s contains retired GitHub integration %q", path, retired)
			}
		}
		if path != "handlers/security_advance.go" && strings.Contains(string(contents), "s.SecurityAdvance.Grant(") {
			t.Errorf("%s invokes the explicit grant outside its admin action", path)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestGitHubRoutesAreRetired(t *testing.T) {
	s := newOnboardTestServer(t)
	h := s.Routes()
	for _, endpoint := range []string{
		"GET /github", "POST /github",
		"GET /onboarding/old/repo-access", "POST /onboarding/old/repo-access",
		"POST /onboarding/old/github", "POST /onboarding/old/github-request",
		"GET /api/onboard/proposals/old/repo-access", "POST /api/onboard/proposals/old/repo-access",
		"GET /api/onboard/repo-access/policy", "POST /api/onboard/proposals/old/github",
		"POST /api/onboard/proposals/old/github-request", "POST /api/onboard/github-requests",
	} {
		t.Run(endpoint, func(t *testing.T) {
			method, path, _ := strings.Cut(endpoint, " ")
			req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
			req.Header.Set("Authorization", "Bearer runner-key")
			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, req)
			if rec.Code != http.StatusNotFound && rec.Code != http.StatusMethodNotAllowed {
				t.Fatalf("retired endpoint returned %d: %s", rec.Code, rec.Body.String())
			}
		})
	}
}
