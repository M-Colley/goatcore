package handlers

import (
	"encoding/json"
	"errors"

	"os"
	"sync/atomic"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// Invoked by the two-site Spock harness. The databases are real and the
// GitHub transports are local fixtures, so no deployed credentials are used.
func TestGitHubLifecyclePartition(t *testing.T) {
	phase := os.Getenv("TEST_GITHUB_PARTITION_PHASE")
	if phase == "" {
		t.Skip("run through the Spock partition harness")
	}
	ctx := t.Context()
	site := siteid.Identity{Site: os.Getenv("TEST_GITHUB_PARTITION_SITE"), Hub: "site_a"}
	store, err := onboardstore.Open(os.Getenv("TEST_GITHUB_PARTITION_DSN"), onboardstore.WithSite(site))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = store.Close() })
	cfg := &config.Config{
		Site: site, SecurityAdvanceRepo: "example-org/advance-notices",
	}
	if site.IsHub() {
		cfg.SecurityAdvanceToken = "fixture-grant"
	}
	s, err := NewServer(cfg, nil, nil, nil, audit.NewStderrEmitter(10), nil, store)
	if err != nil {
		t.Fatal(err)
	}
	var calls, grants atomic.Int64
	if (s.SecurityAdvance != nil) != site.IsHub() {
		t.Fatalf("wrong invitation authority for site %s", site.Site)
	}
	if s.SecurityAdvance != nil {
		s.SecurityAdvance = advanceClient(t, &calls, &grants, false)
	}
	id := os.Getenv("TEST_GITHUB_PARTITION_ID")
	intent, err := json.Marshal(securityAdvanceRecord{
		Source: securityAdvanceSource, Repository: cfg.SecurityAdvanceRepo, GitHubID: 42, Login: "example-person",
		Permission: "pull", Actor: "admin@example.org", State: "queued",
	})
	if err != nil {
		t.Fatal(err)
	}
	switch phase {
	case "grant":
		p := mustGetProposal(t, s, id)
		if err := store.QueueSecurityAdvance(ctx, p, string(intent)); err != nil {
			t.Fatal(err)
		}
		if sent, err := s.processSecurityAdvance(ctx, id); err != nil || !sent || grants.Load() != 1 {
			t.Fatalf("hub grant: sent=%v writes=%d error=%v", sent, grants.Load(), err)
		}
		if _, _, err := store.PrepareSecurityAdvanceFinish(ctx, id); !errors.Is(err, onboardstore.ErrFinishNotDeparted) {
			t.Fatalf("a departure is required for GitHub finish preparation: %v", err)
		}
	case "prepare":
		p, scope, err := store.PrepareSecurityAdvanceFinish(ctx, id)
		if err != nil || p.Status != onboardstore.ProposalOffboardRequested ||
			len(scope) != 1 || scope[0].GitHubID != 42 || scope[0].Repository != cfg.SecurityAdvanceRepo {
			t.Fatalf("finish did not preserve departure and GitHub scope: proposal=%+v scope=%+v err=%v", p, scope, err)
		}
	case "check":
		// The spoke attempts the invitation write itself; the store refuses
		// it because the hub owns the record.
		p := mustGetProposal(t, s, id)
		if err := store.QueueSecurityAdvance(ctx, p, string(intent)); !errors.Is(err, onboardstore.ErrNotOwnerSite) {
			t.Fatalf("an invitation queued at %s was not refused as off-owner: %v", site.Site, err)
		}
	default:
		t.Fatalf("unexpected harness phase %q", phase)
	}
	beforeCalls, beforeGrants := calls.Load(), grants.Load()
	if sent, err := s.processSecurityAdvance(ctx, id); err != nil || sent || calls.Load() != beforeCalls || grants.Load() != beforeGrants {
		t.Fatalf("unexpected invitation activity at %s: sent=%v error=%v", site.Site, sent, err)
	}
}
