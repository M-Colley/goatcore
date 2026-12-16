package onboardstore

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestRetiredRepoHistoryRemainsReadableAndPrivate(t *testing.T) {
	s := openTest(t)
	p := &Proposal{Sponsor: "operator", Env: "zagros", Handle: "historical-person",
		Email: "historical@example.org", Tier: "developer",
		ManifestJSON: `{"identity":{"handle":"historical-person","github":"historical-login"}}`}
	if err := s.CreateProposal(t.Context(), p); err != nil {
		t.Fatal(err)
	}
	grants := `[{"Owner":"example","Repo":"old-repository","Outcome":"invited"}]`
	overrides := `{"add":[{"repo":"example/old-repository"}]}`
	if _, err := s.db.ExecContext(t.Context(), `UPDATE onboard_proposals SET repo_grants=$1, repo_overrides=$2 WHERE id=$3`, grants, overrides, p.ID); err != nil {
		t.Fatal(err)
	}
	got, err := s.GetProposal(t.Context(), p.ID)
	if err != nil {
		t.Fatal(err)
	}
	if got.RepoGrantsJSON != grants || got.RepoOverridesJSON != overrides || got.ManifestJSON != p.ManifestJSON {
		t.Fatal("retired history did not round-trip")
	}
	rows, err := s.ListProposals(t.Context(), "")
	if err != nil || len(rows) != 1 {
		t.Fatalf("list historical proposal: %v, %d rows", err, len(rows))
	}
	encoded, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{`"repo_grants"`, `"repo_overrides"`} {
		if strings.Contains(string(encoded), key) {
			t.Errorf("retired field %s exposed in API JSON", key)
		}
	}
}
