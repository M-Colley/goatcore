package handlers

import (
	"context"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/orgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

const ownedDeveloperManifest = `{"identity":{"handle":"dev","email":"dev@example.org","name":"Dev","status":"active","added":"2026-06-01","added_by":"admin@example.test","github":"octo-login"},"role":{"tier":"developer"},"netbird":{"enabled":false},"ory_site":{"enabled":false},"ory_idp":{"enabled":false},"zenoh":{"enabled":false}}`

func twoSites(t *testing.T) (a, b *Server) {
	t.Helper()
	dsn := pgtest.DSN(t)
	return siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"}),
		siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})
}

func ownedProposal(t *testing.T, at *Server, handle, status, manifest string) *onboardstore.Proposal {
	t.Helper()
	p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: handle, Email: handle + "@example.org",
		ManifestJSON: manifest, Status: status, Complete: true, Tier: "developer"}
	if err := at.Onboard.CreateProposal(context.Background(), p); err != nil {
		t.Fatal(err)
	}
	return p
}

// sameRow fails the test when the stored proposal differs from before in any
// column a refused write could have touched.
func sameRow(t *testing.T, at *Server, before *onboardstore.Proposal, what string) {
	t.Helper()
	got, err := at.Onboard.GetProposal(context.Background(), before.ID)
	if err != nil {
		t.Fatal(err)
	}
	if got.Status != before.Status || got.ManifestJSON != before.ManifestJSON || got.Complete != before.Complete ||
		got.RepoOverridesJSON != before.RepoOverridesJSON || got.RepoGrantsJSON != before.RepoGrantsJSON ||
		got.SecurityAdvancePending != before.SecurityAdvancePending ||
		got.OrgSource != before.OrgSource || got.Note != before.Note {
		t.Fatalf("%s changed the proposal: before %+v, after %+v", what, before, got)
	}
}

// The machine API writes on a proposal that inventory rows C5 and C9
// cover. At a site that does not own the proposal each answers 409 not_owner
// and changes nothing.
func TestProposalWriteAPIsRefuseNonOwnerSite(t *testing.T) {
	a, b := twoSites(t)

	for _, tc := range []struct {
		name, status, path string
		body               any
	}{
		{"field edit", onboardstore.ProposalProposed, "/fields", map[string]any{"fields": map[string]string{FieldGitHubUsernameHint: "other-login"}}},
		{"archive", onboardstore.ProposalOnboarded, "/archive", nil},
		{"restore", onboardstore.ProposalArchived, "/restore", nil},
		{"retry", onboardstore.ProposalFailed, "/retry", nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := ownedProposal(t, a, "api-"+strings.ReplaceAll(tc.name, " ", "-"), tc.status, ownedDeveloperManifest)
			before, err := a.Onboard.GetProposal(context.Background(), p.ID)
			if err != nil {
				t.Fatal(err)
			}
			res := postMachine(t, b.Routes(), "/api/onboard/proposals/"+p.ID+tc.path, tc.body)
			if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
				t.Fatalf("%s at site_b = %d %s; want 409 not_owner", tc.name, res.code, res.body)
			}
			sameRow(t, a, before, tc.name+" at site_b")
		})
	}
}

// Repository grants are class 2 writes at the owner site only. Refusing a
// grant must happen before making the external write.
func TestSecurityAdvanceGrantRefusesNonOwnerSite(t *testing.T) {
	a, b := twoSites(t)
	var calls, writes atomic.Int64
	b.SecurityAdvance = advanceClient(t, &calls, &writes, false)
	p := ownedProposal(t, a, "grant-skip", onboardstore.ProposalOnboarded, ownedDeveloperManifest)
	before, err := a.Onboard.GetProposal(t.Context(), p.ID)
	if err != nil {
		t.Fatal(err)
	}
	res := advancePost(t, b, p.ID, url.Values{"csrf": {b.csrfNonce}})
	if res.Code != http.StatusConflict || !strings.Contains(res.Body.String(), "only for records owned by the hub") {
		t.Fatalf("grant away from owner = %d %s", res.Code, res.Body.String())
	}
	if calls.Load() != 0 {
		t.Fatalf("the refused grant called GitHub %d times", calls.Load())
	}
	sameRow(t, a, before, "grant at site_b")
}

// The browser org actions edit the proposal and the org registry. At a site
// that does not own the proposal both answer 409 before the registry is
// touched.
func TestOrgActionsRefuseNonOwnerSite(t *testing.T) {
	a, b := twoSites(t)
	orgs := withOrgs(t, b, true)
	p := ownedProposal(t, a, "org-edit", onboardstore.ProposalProposed,
		`{"identity":{"handle":"org-edit","email":"org-edit@example.org"},"affiliation":{"id":"demoforge-typed","kind":"partner","nation":"USA"}}`)
	before, err := a.Onboard.GetProposal(context.Background(), p.ID)
	if err != nil {
		t.Fatal(err)
	}
	for path, form := range map[string]url.Values{
		"/org-attach": {"org": {"demoforge"}},
		"/org-new":    {"display_name": {"Demoforge"}, "sector": {"commercial"}, "nation": {"USA"}},
	} {
		rr := webForm(t, b, "/onboarding/"+p.ID+path, form)
		if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), "another site owns this proposal") {
			t.Fatalf("%s at site_b = %d %s; want 409 naming the owner rule", path, rr.Code, rr.Body.String())
		}
	}
	sameRow(t, a, before, "an org action at site_b")
	if all, err := orgs.ListOrgs(); err != nil || len(all) != 0 {
		t.Fatalf("org registry at site_b after the refused actions: %d org(s), err %v; want none", len(all), err)
	}
}

// The boot draft sweep at each site completes only the drafts that site owns.
// A draft with no owner is the hub's. A draft another site owns is passed
// over: it never reaches the completion step.
func TestDraftSweepActsOnlyOnOwnedDrafts(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	single, err := onboardstore.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	unowned := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: "older", Email: "older@example.org", ManifestJSON: "{}"}
	if err := single.CreateProposal(ctx, unowned); err != nil {
		t.Fatal(err)
	}
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})
	draft := func(at *Server, handle string) string {
		p := &onboardstore.Proposal{Sponsor: "op", Env: "zagros", Handle: handle, Email: handle + "@example.org", ManifestJSON: "{}"}
		if err := at.Onboard.CreateProposal(ctx, p); err != nil {
			t.Fatal(err)
		}
		return p.ID
	}
	ofA, ofB := draft(a, "draft-a"), draft(b, "draft-b")

	sweep := func(s *Server) map[string]bool {
		var mu sync.Mutex
		seen := map[string]bool{}
		s.testCompleteDraftOverride = func(_ context.Context, p *onboardstore.Proposal, _ draftCompleter) (draftOutcome, string, error) {
			mu.Lock()
			seen[p.ID] = true
			mu.Unlock()
			return draftBlocked, "test", nil
		}
		if _, _, err := s.CompleteDrafts(ctx); err != nil {
			t.Fatalf("sweep: %v", err)
		}
		return seen
	}
	if seen := sweep(a); !seen[ofA] || !seen[unowned.ID] || seen[ofB] || len(seen) != 2 {
		t.Fatalf("sweep at the hub reached %v; want its own draft and the unowned one only", seen)
	}
	if seen := sweep(b); !seen[ofB] || len(seen) != 1 {
		t.Fatalf("sweep at site_b reached %v; want its own draft only", seen)
	}
}

// Decisions on ssh keys and operator keys, collection of an operator key and
// an org edit (inventory C24, C27, C32) are made at the owner site. The
// console at any other site answers 409 not_owner; a refused operator-key
// approval writes no key file.
func TestKeyAndOrgDecisionAPIsRefuseNonOwnerSite(t *testing.T) {
	ctx := context.Background()
	a, b := twoSites(t)
	keyDir := t.TempDir()
	a.Cfg.OperatorKeyDir = keyDir

	ssh, err := b.Onboard.SubmitSSHKey(ctx, &onboardstore.SSHKey{Handle: "keyed", KeyType: testPubKeyType, KeyBody: testPubKeyBody, Env: "zagros"}, 90)
	if err != nil {
		t.Fatal(err)
	}
	for _, action := range []string{"approve", "reject"} {
		res := postMachine(t, a.Routes(), "/api/onboard/ssh-keys/"+ssh.ID+"/"+action, nil)
		if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
			t.Fatalf("ssh key %s at site_a = %d %s; want 409 not_owner", action, res.code, res.body)
		}
	}
	if got, _ := b.Onboard.SSHKeyByID(ctx, ssh.ID); got.Status != onboardstore.SSHKeySubmitted {
		t.Fatalf("ssh key after the refused decisions is %q, want submitted", got.Status)
	}
	if res := postMachine(t, b.Routes(), "/api/onboard/ssh-keys/"+ssh.ID+"/approve", nil); res.code != http.StatusOK {
		t.Fatalf("ssh key approve at the owner = %d %s; want 200", res.code, res.body)
	}

	op, err := b.Onboard.RequestOperatorKey(ctx, &onboardstore.OperatorKey{Handle: "requester", Env: "zagros"})
	if err != nil {
		t.Fatal(err)
	}
	for _, action := range []string{"approve", "reject"} {
		res := postMachine(t, a.Routes(), "/api/onboard/operator-keys/"+op.ID+"/"+action, nil)
		if res.code != http.StatusConflict || !strings.Contains(res.body, `"not_owner"`) {
			t.Fatalf("operator key %s at site_a = %d %s; want 409 not_owner", action, res.code, res.body)
		}
	}
	if entries, err := os.ReadDir(keyDir); err != nil || len(entries) != 0 {
		t.Fatalf("the refused approval left %d file(s) in the key directory (err %v)", len(entries), err)
	}
	if got, _ := b.Onboard.OperatorKey(ctx, op.ID); got.Status != onboardstore.OperatorKeyRequested || got.Fingerprint != "" {
		t.Fatalf("operator key after the refused decisions = %+v; want still requested, nothing minted", got)
	}
}

func TestOrgUpdateAPIRefusesNonOwnerSite(t *testing.T) {
	a, b := twoSites(t)
	dsn := pgtest.DSN(t)
	for _, s := range []*Server{a, b} {
		orgs, err := orgstore.Open(dsn, orgstore.WithSite(s.Cfg.Site))
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = orgs.Close() })
		s.Orgs = orgs
	}
	if _, err := b.Orgs.CreateOrg(orgstore.Org{ID: "of-b", Kind: "partner", Nation: "SVN", CreatedBy: "test"}); err != nil {
		t.Fatal(err)
	}
	body := map[string]any{"display_name": "Changed", "justification": "test"}
	rr := orgReq(t, a.Routes(), "POST", "/api/org-registry/orgs/of-b/update", "runner-key", body)
	if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), `"not_owner"`) {
		t.Fatalf("org update at site_a = %d %s; want 409 not_owner", rr.Code, rr.Body.String())
	}
	if v, _ := b.Orgs.GetOrg("of-b"); v.DisplayName != "" {
		t.Fatalf("the refused update changed the org: %+v", v)
	}
	if rr := orgReq(t, b.Routes(), "POST", "/api/org-registry/orgs/of-b/update", "runner-key", body); rr.Code != http.StatusOK {
		t.Fatalf("org update at the owner = %d %s; want 200", rr.Code, rr.Body.String())
	}
}

// A reactivation request is declined at the site that owns it.
func TestReactivationDeclineRefusesNonOwnerSite(t *testing.T) {
	ctx := context.Background()
	a, b := twoSites(t)
	req, _, err := b.Onboard.RequestReactivation(ctx, "peer-9", "peer", "handle", time.Unix(1_760_000_000, 0))
	if err != nil {
		t.Fatal(err)
	}
	rr := webForm(t, a, "/reactivation-requests/"+req.ID+"/decline", url.Values{"reason": {"not yet"}})
	if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), "Another site owns this reactivation request") {
		t.Fatalf("decline at site_a = %d %s; want 409 naming the owner rule", rr.Code, rr.Body.String())
	}
	if got, _ := b.Onboard.GetReactivationRequest(ctx, req.ID); got.Status != onboardstore.ReactivationOpen {
		t.Fatalf("request after the refused decline is %q, want open", got.Status)
	}
}
