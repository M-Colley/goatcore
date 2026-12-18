package handlers

import (
	"context"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// The claim of a queued access cut is the runner's lease on the revoke. Any
// machine principal that is not a service key is refused it, whatever the
// proposal: the check does not read the row.
func TestOffboardClaimCheck_ServiceKeyOnly(t *testing.T) {
	s := &Server{}
	p := &onboardstore.Proposal{ID: "prop-x", Handle: "dev", Tier: "developer", ManifestJSON: "{}"}
	with := func(pr onboardPrincipal) context.Context {
		return context.WithValue(context.Background(), ctxKeyOnboardPrincipal, pr)
	}
	t.Setenv("ONBOARD_SERVICE_OPERATOR_HANDLES", "site-cutter")
	for _, c := range []struct {
		name    string
		ctx     context.Context
		refused bool
	}{
		{"per-person operator key", with(onboardPrincipal{Handle: "casey", IsOperator: true}), true},
		{"participant key", with(onboardPrincipal{Handle: "sponsor-1"}), true},
		{"empty handle", with(onboardPrincipal{IsOperator: true}), true},
		{"runner service key", with(onboardPrincipal{Handle: "onboard-runner", IsOperator: true}), false},
		{"site runner service key", with(onboardPrincipal{Handle: "onboard-runner-zagros", IsOperator: true}), false},
		{"declared service handle", with(onboardPrincipal{Handle: "site-cutter", IsOperator: true}), false},
		{"no request principal", context.Background(), false},
	} {
		err := s.runnerActionCheck7788(c.ctx, p, onboardstore.ActionOffboardClaim7788)
		var rq *onboardstore.RunnerQueueRefusal
		if got := errors.As(err, &rq); got != c.refused {
			t.Errorf("%s: refused = %v (%v), want %v", c.name, got, err, c.refused)
		}
	}
}

// A per-person operator key cannot take the claim of a queued cut: not its
// holder's own, not another admin's, not a developer's. The row stays
// offboard-requested, the runner's service key then claims it, and after the
// stale sweep requeues an abandoned claim the per-person key is refused again.
func TestOffboardClaim_PerPersonKeyRefused_RowStaysQueued(t *testing.T) {
	s, _ := r7Server(t)
	r7OwnKey(t, s, "k-casey", "casey", "iam@example.org")
	s.Cfg.OnboardOperatorAPIKeys["k-svc"] = "onboard-runner-zagros"
	_ = s.Routes() // installs the store check, as the server does at start
	ctx := context.Background()
	status := func(id string) string {
		got, err := s.Onboard.GetProposal(ctx, id)
		if err != nil {
			t.Fatal(err)
		}
		return got.Status
	}
	queue := func(id string) {
		t.Helper()
		ok, err := s.Onboard.RequestOffboard(ctx, id, "pa@example.org")
		if err != nil || !ok {
			t.Fatalf("queue offboard of %s: %v %v", id, ok, err)
		}
	}
	// casey's own onboarding record (r7OwnKey filed it), queued by another admin.
	var own string
	ps, err := s.Onboard.ListProposals(ctx, onboardstore.ProposalOnboarded)
	if err != nil {
		t.Fatal(err)
	}
	for i := range ps {
		if ps[i].Handle == "casey" {
			own = ps[i].ID
		}
	}
	if own == "" {
		t.Fatal("casey's onboarding record not found")
	}
	queue(own)
	admin := r7Proposal(t, s, "adm-cut", onboardstore.ProposalOnboarded, "", []string{"PLATFORM-ADMIN"})
	queue(admin.ID)
	dev := r7Proposal(t, s, "dev-cut", onboardstore.ProposalOnboarded, "", []string{"DEVELOPER"})
	queue(dev.ID)

	for name, id := range map[string]string{"own": own, "admin": admin.ID, "developer": dev.ID} {
		w := r7API(t, s, "k-casey", "/api/onboard/proposals/"+id+"/offboard-claim", "")
		if w.Code != http.StatusForbidden || status(id) != onboardstore.ProposalOffboardRequested {
			t.Fatalf("per-person claim of the %s cut: %d %s, status %s; want 403 and offboard-requested", name, w.Code, w.Body.String(), status(id))
		}
	}
	// The store refuses the same principal with no route in front of it.
	per := context.WithValue(ctx, ctxKeyOnboardPrincipal, onboardPrincipal{Handle: "casey", IsOperator: true})
	var rq *onboardstore.RunnerQueueRefusal
	if err := s.Onboard.ClaimOffboard(per, own); !errors.As(err, &rq) || status(own) != onboardstore.ProposalOffboardRequested {
		t.Fatalf("store claim as a per-person principal: %v, status %s; want a refusal and offboard-requested", err, status(own))
	}

	// The runner's service key claims each; a second claim conflicts.
	for name, id := range map[string]string{"own": own, "admin": admin.ID, "developer": dev.ID} {
		if w := r7API(t, s, "k-svc", "/api/onboard/proposals/"+id+"/offboard-claim", ""); w.Code != http.StatusOK || status(id) != onboardstore.ProposalOffboarding {
			t.Fatalf("service claim of the %s cut: %d %s, status %s", name, w.Code, w.Body.String(), status(id))
		}
	}
	if w := r7API(t, s, "k-svc", "/api/onboard/proposals/"+own+"/offboard-claim", ""); w.Code != http.StatusConflict {
		t.Fatalf("second service claim: %d %s, want 409", w.Code, w.Body.String())
	}

	// A runner that never reports back: the stale sweep requeues the cut, and
	// the per-person key still cannot take it.
	time.Sleep(1100 * time.Millisecond)
	if _, err := s.Onboard.RequeueStaleClaims(ctx, time.Second); err != nil {
		t.Fatal(err)
	}
	if got := status(own); got != onboardstore.ProposalOffboardRequested {
		t.Fatalf("after the stale sweep status = %s, want offboard-requested", got)
	}
	if w := r7API(t, s, "k-casey", "/api/onboard/proposals/"+own+"/offboard-claim", ""); w.Code != http.StatusForbidden || status(own) != onboardstore.ProposalOffboardRequested {
		t.Fatalf("per-person re-claim after requeue: %d %s, status %s; want 403 and offboard-requested", w.Code, w.Body.String(), status(own))
	}
	if w := r7API(t, s, "k-svc", "/api/onboard/proposals/"+own+"/offboard-claim", ""); w.Code != http.StatusOK {
		t.Fatalf("service claim after requeue: %d %s", w.Code, w.Body.String())
	}
}
