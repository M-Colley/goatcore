package handlers

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/selfcheck"
)

// readRecoverySubjectFacts reads what classifyRecoverySubject decides from
// (docs/design/recovery-code-approval.md §2). Every read that fails is
// marked unread rather than returned as an error, because an unread fact
// makes the subject privileged: the caller always gets an answer, and it
// never lowers the rule.
func (s *Server) readRecoverySubjectFacts(ctx context.Context, cli *kratos.Client, identityID string) recoverySubjectFacts {
	var f recoverySubjectFacts
	if id, err := cli.GetIdentity(ctx, identityID); err == nil {
		f.Identity = id
	}
	if s.Onboard != nil {
		if mints, err := s.Onboard.RecoveryMintsFor(ctx, identityID); err == nil {
			f.PriorMints, f.MintsRead = len(mints), true
		}
	}
	email := ""
	if f.Identity != nil {
		email = f.Identity.Email()
	}
	if email == "" {
		return f
	}
	if s.Cfg != nil && s.Cfg.RebuildApproversSet && s.Onboard != nil {
		// An active key recorded with no address cannot be attributed to
		// anyone, so its holder might be this person: the fact stays unread.
		if keys, err := s.Onboard.ActiveOperatorKeys(ctx, ""); err == nil && !anyKeyWithoutEmail(keys) {
			f.HandleRead = true
			for _, a := range s.Cfg.RebuildApprovers {
				if selfcheck.Same(a.Email, email) {
					f.RebuildApprover = true
				}
			}
			f.OperatorKey = operatorKeyHeldBy(keys, email)
		}
	}
	if role, ok := s.netbirdUserRole(ctx, f.Identity.ID, email); ok {
		f.NetBirdRole, f.NetBirdRead = role, true
	}
	return f
}

func anyKeyWithoutEmail(keys []*onboardstore.OperatorKey) bool {
	for _, k := range keys {
		if strings.TrimSpace(k.Email) == "" {
			return true
		}
	}
	return false
}

func operatorKeyHeldBy(keys []*onboardstore.OperatorKey, email string) bool {
	for _, k := range keys {
		if selfcheck.Same(k.Email, email) {
			return true
		}
	}
	return false
}

// netbirdUserRole is the role of the person's NetBird user ("" when they have
// none), through the NetBird management API the console holds for enrolment
// watching. The user is matched by its id, which is the Kratos identity id
// (as netbird-admin-reconcile matches it), or else by its address; the
// highest role of every match counts. ok is false when the API is not
// configured, did not answer, answered null, or gave a matched user no role.
func (s *Server) netbirdUserRole(ctx context.Context, identityID, email string) (role string, ok bool) {
	if s.Cfg == nil || s.Cfg.NotifyMgmtURL == "" || s.Cfg.EnrollWatchToken == "" {
		return "", false
	}
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, strings.TrimSuffix(s.Cfg.NotifyMgmtURL, "/")+"/api/users", nil)
	if err != nil {
		return "", false
	}
	req.Header.Set("Authorization", "Token "+s.Cfg.EnrollWatchToken)
	req.Header.Set("Accept", "application/json")
	resp, err := s.netbirdHTTP().Do(req)
	if err != nil {
		return "", false
	}
	defer func() { _ = resp.Body.Close() }()
	if resp.StatusCode != http.StatusOK {
		return "", false
	}
	var users []struct {
		ID            string `json:"id"`
		Email         string `json:"email"`
		Role          string `json:"role"`
		IsServiceUser bool   `json:"is_service_user"`
	}
	// A null body is not an answer; [] is: nobody has a NetBird user.
	if err := json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(&users); err != nil || users == nil {
		return "", false
	}
	for _, u := range users {
		if u.IsServiceUser {
			continue
		}
		if (identityID != "" && u.ID == identityID) || selfcheck.Same(u.Email, email) {
			// A matched user with no role is an incomplete answer.
			if strings.TrimSpace(u.Role) == "" {
				return "", false
			}
			if netbirdRoleRank(u.Role) > netbirdRoleRank(role) {
				role = u.Role
			}
		}
	}
	return role, true
}

// netbirdHTTP is the client for the NetBird management API; tests replace it.
func (s *Server) netbirdHTTP() *http.Client {
	if s.NetBirdHTTP != nil {
		return s.NetBirdHTTP
	}
	return &http.Client{Timeout: 15 * time.Second}
}

// netbirdRoleRank orders NetBird roles, so the highest match counts. A role
// other than these four (network_admin, billing_admin, or one NetBird adds
// later) ranks highest, so it is never dropped for a lower one.
func netbirdRoleRank(r string) int {
	switch r {
	case "":
		return 0
	case "user":
		return 1
	case "auditor":
		return 2
	case "admin":
		return 3
	case "owner":
		return 4
	}
	return 5
}
