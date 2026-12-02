package handlers

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// A link submitted at a site that does not own the invite is refused before
// any other check runs: the duplicate-email and handle checks would otherwise
// answer that site's holder of the token with another proposal's id and
// status (review of the owner-only writes).
func TestSubmitAtANonOwnerSiteIsRefusedFirst(t *testing.T) {
	dsn := pgtest.DSN(t)
	a := siteServer(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	b := siteServer(t, dsn, siteid.Identity{Site: "site_b", Hub: "site_a"})
	tok := mintPrebound(t, a, onboardstore.Prebound{})
	email := "taken@example.org"
	if err := b.Onboard.CreateProposal(context.Background(), &onboardstore.Proposal{
		Sponsor: "op", Env: "zagros", Handle: "taken", Email: email, ManifestJSON: "{}", Status: onboardstore.ProposalApproved,
	}); err != nil {
		t.Fatalf("seed a live proposal for the email at site_b: %v", err)
	}
	body, _ := json.Marshal(map[string]any{"token": tok, "submission": map[string]any{
		"name": "Taken", "email": email, "organization": "Org", "nationality": "CAN", "tier": "browse"}})
	req := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/public/onboard/submit", strings.NewReader(string(body)))
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	b.Routes().ServeHTTP(rec, req)
	if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), codeNotOwner) {
		t.Fatalf("submit at site_b of a site_a link: %d %s; want 409 %s", rec.Code, rec.Body.String(), codeNotOwner)
	}
	if strings.Contains(rec.Body.String(), "prop-") {
		t.Fatalf("the refusal names a proposal: %s", rec.Body.String())
	}
}
