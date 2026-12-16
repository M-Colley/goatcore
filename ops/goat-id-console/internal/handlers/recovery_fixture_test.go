package handlers

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
)

// withRecoveryFacts gives a test console every fact readRecoverySubjectFacts
// reads: a NetBird management API that knows no users, and a configured
// rebuild approver list. Without them every recovery subject is privileged.
func withRecoveryFacts(t *testing.T, s *Server, approvers ...config.RebuildApprover) {
	t.Helper()
	nb := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`[]`))
	}))
	t.Cleanup(nb.Close)
	s.Cfg.NotifyMgmtURL = nb.URL
	s.Cfg.EnrollWatchToken = "nb-token"
	s.Cfg.RebuildApprovers = approvers
	s.Cfg.RebuildApproversSet = true
}
