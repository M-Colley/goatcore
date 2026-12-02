package enrollwatch

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/audit"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// Two sites' watchers read the same NetBird state and the same proposals.
// Each marks only the proposals its site owns; a proposal with no owner is
// the hub's. A watcher passes over another site's proposal without a write,
// an audit event or a log line, on every tick.
func TestWatcherActsOnlyOnOwnedProposals(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	single, err := onboardstore.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	open := func(site siteid.Identity) *onboardstore.Store {
		s, err := onboardstore.Open(dsn, onboardstore.WithSite(site))
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = s.Close() })
		return s
	}
	onboarded := func(by *onboardstore.Store, handle string) string {
		p := &onboardstore.Proposal{Sponsor: "s@example.org", Env: "zagros", Handle: handle,
			Email: handle + "@example.org", Status: onboardstore.ProposalOnboarded, ManifestJSON: "{}", Complete: true}
		if err := by.CreateProposal(ctx, p); err != nil {
			t.Fatal(err)
		}
		return p.ID
	}
	unowned := onboarded(single, "older")
	a := open(siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := open(siteid.Identity{Site: "site_b", Hub: "site_a"})
	ofA, ofB := onboarded(a, "alice"), onboarded(b, "bob")

	// Every one of the three has used a setup key.
	client := &http.Client{Transport: staticJSONRoundTripper{body: `[
		{"name":"peer-alice-zagros-2026-08-11","used_times":1},
		{"name":"peer-bob-zagros-2026-08-11","used_times":1},
		{"name":"peer-older-zagros-2026-08-11","used_times":1}]`}}
	status := func(id string) string {
		p, err := single.GetProposal(ctx, id)
		if err != nil {
			t.Fatal(err)
		}
		return p.Status
	}
	tick := func(store *onboardstore.Store) (events int, logged string) {
		var buf bytes.Buffer
		em := audit.NewStderrEmitter(10)
		w := &Watcher{Store: store, MgmtURL: "https://netbird.example", Token: "t", Client: client,
			Log: slog.New(slog.NewTextHandler(&buf, nil)), Audit: em}
		w.tick(ctx)
		w.tick(ctx) // a second tick must find nothing new and still say nothing about other sites' rows
		return len(em.Recent(10)), buf.String()
	}

	events, logged := tick(b)
	if events != 1 || status(ofB) != onboardstore.ProposalEnrolled {
		t.Fatalf("watcher at site_b: %d event(s), its proposal is %q; want 1 and enrolled", events, status(ofB))
	}
	if status(ofA) != onboardstore.ProposalOnboarded || status(unowned) != onboardstore.ProposalOnboarded {
		t.Fatalf("watcher at site_b marked a row it does not own: site_a's is %q, the unowned one is %q", status(ofA), status(unowned))
	}
	if strings.Contains(logged, "alice") || strings.Contains(logged, "older") || strings.Contains(logged, "failed") {
		t.Fatalf("watcher at site_b logged about rows it does not own:\n%s", logged)
	}

	events, logged = tick(a)
	if events != 2 || status(ofA) != onboardstore.ProposalEnrolled || status(unowned) != onboardstore.ProposalEnrolled {
		t.Fatalf("watcher at the hub: %d event(s), its proposal is %q, the unowned one is %q; want 2 and both enrolled",
			events, status(ofA), status(unowned))
	}
	if strings.Contains(logged, "failed") {
		t.Fatalf("watcher at the hub logged a failure:\n%s", logged)
	}
}
