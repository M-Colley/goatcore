package repoaccess

import (
	"context"
	"errors"
	"io"
	"net/http"
	"reflect"
	"testing"
)

func TestTiersWithGrants(t *testing.T) {
	c := &Config{Rules: []Rule{
		{Name: "no grant", Match: Match{Tier: []string{"OBSERVER"}}},
		{Name: "developers", Match: Match{Tier: []string{" developer "}}, Grant: []Grant{{Repo: "o/a"}}},
		{Name: "operators twice", Match: Match{Tier: []string{"OPERATOR"}}, Grant: []Grant{{Repo: "o/b"}}},
		{Name: "operators again", Match: Match{Tier: []string{"OPERATOR"}}, Grant: []Grant{{Repo: "o/c"}}},
	}}
	got := c.TiersWithGrants([]string{"OBSERVER", "DEVELOPER", "OPERATOR", "ADMIN"})
	if want := []string{"DEVELOPER", "OPERATOR"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("TiersWithGrants = %v, want %v (a tier is listed once, a rule with no grant counts for nothing)", got, want)
	}

	wildcard := &Config{Rules: []Rule{
		{Name: "no grant", Match: Match{}},
		{Name: "anyone", Match: Match{}, Grant: []Grant{{Repo: "o/a"}}},
	}}
	if got := wildcard.TiersWithGrants([]string{"OBSERVER", "ADMIN"}); !reflect.DeepEqual(got, []string{"OBSERVER", "ADMIN"}) {
		t.Fatalf("a rule with no tier list grants every tier, got %v", got)
	}

	var none *Config
	if got := none.TiersWithGrants([]string{"OBSERVER"}); got != nil {
		t.Fatalf("a nil config grants no tier, got %v", got)
	}
}

func TestWouldGrantStandsInForAMissingLogin(t *testing.T) {
	c := &Config{DefaultOwner: "o", Rules: []Rule{{Match: Match{Tier: []string{"DEVELOPER"}}, Grant: []Grant{{Repo: "a", Permission: "push"}}}}}
	want := []EffectiveGrant{{Owner: "o", Repo: "a", Permission: "push", Source: SourcePolicy}}
	for _, login := range []string{"", "  ", "octocat"} {
		if got := c.WouldGrant(Subject{Tier: "DEVELOPER", GitHubUsername: login}, Overrides{}); !reflect.DeepEqual(got, want) {
			t.Fatalf("WouldGrant(login %q) = %+v, want %+v", login, got, want)
		}
	}
	if got := c.Effective(Subject{Tier: "DEVELOPER"}, Overrides{}); len(got) != 0 {
		t.Fatalf("Effective with no login grants nothing from the policy, got %+v", got)
	}
}

func TestGrants_BlankRepoIsSkippedNotTheRestOfTheRule(t *testing.T) {
	c := &Config{DefaultOwner: "o", Rules: []Rule{{Grant: []Grant{{Repo: " "}, {Repo: "b", Permission: "pull"}}}}}
	got := c.Grants(Subject{GitHubUsername: "octocat"})
	if want := []ResolvedGrant{{Owner: "o", Repo: "b", Permission: "pull"}}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Grants = %+v, want %+v", got, want)
	}
}

func TestGrants_EqualRankKeepsTheFirstPermission(t *testing.T) {
	c := &Config{DefaultOwner: "o", Rules: []Rule{
		{Grant: []Grant{{Repo: "a", Permission: "custom-one"}}},
		{Grant: []Grant{{Repo: "a", Permission: "custom-two"}}},
	}}
	got := c.Grants(Subject{GitHubUsername: "octocat"})
	if len(got) != 1 || got[0].Permission != "custom-one" {
		t.Fatalf("Grants = %+v, want the first of two equally ranked permissions", got)
	}
}

func TestEffective_AddAtTheSamePermissionStaysPolicy(t *testing.T) {
	c := &Config{DefaultOwner: "o", Rules: []Rule{{Grant: []Grant{{Repo: "a", Permission: "push"}}}}}
	got := c.Effective(Subject{GitHubUsername: "octocat"}, Overrides{Add: []Grant{{Repo: "o/a", Permission: "PUSH"}}})
	if want := []EffectiveGrant{{Owner: "o", Repo: "a", Permission: "push", Source: SourcePolicy}}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Effective = %+v, want %+v", got, want)
	}
}

func TestEffective_BlankAddIsSkippedNotTheRestOfTheAdds(t *testing.T) {
	var c *Config
	got := c.Effective(Subject{}, Overrides{Add: []Grant{{Repo: ""}, {Repo: "o/b"}}})
	if want := []EffectiveGrant{{Owner: "o", Repo: "b", Permission: "pull", Source: SourceAudible}}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Effective = %+v, want %+v", got, want)
	}
}

func TestStandingMatch(t *testing.T) {
	cases := []struct {
		name  string
		m     Match
		as    string
		match bool
	}{
		{"neither key is a wildcard", Match{}, "partner", true},
		{"standing only, matching", Match{Standing: []string{"member"}}, "MEMBER", true},
		{"standing only, not matching", Match{Standing: []string{"member"}}, "partner", false},
		{"coalition only, not matching", Match{Coalition: []string{"member"}}, "partner", false},
		{"both, standing matches", Match{Standing: []string{"member"}, Coalition: []string{"partner"}}, "member", true},
		{"both, coalition matches", Match{Standing: []string{"member"}, Coalition: []string{"partner"}}, "partner", true},
		{"both, neither matches", Match{Standing: []string{"member"}, Coalition: []string{"partner"}}, "other", false},
	}
	for _, c := range cases {
		if got := standingMatch(c.m, Subject{Coalition: c.as}); got != c.match {
			t.Errorf("%s: standingMatch = %v, want %v", c.name, got, c.match)
		}
	}
}

// failingBody yields its data, then a read error.
type failingBody struct{ data string }

func (b *failingBody) Read(p []byte) (int, error) {
	if b.data == "" {
		return 0, errors.New("connection reset")
	}
	n := copy(p, b.data)
	b.data = b.data[n:]
	return n, nil
}

func (b *failingBody) Close() error { return nil }

type bodyGitHub struct{ body func() io.ReadCloser }

func (g bodyGitHub) RoundTrip(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusForbidden, Body: g.body(), Header: http.Header{}}, nil
}

func TestAddCollaborator_RefusalBodyAndReadErrors(t *testing.T) {
	cases := []struct {
		name string
		body func() io.ReadCloser
		want string
	}{
		{"whole body", func() io.ReadCloser { return io.NopCloser(&failingBody{data: ""}) }, "body read error: connection reset"},
		{"partial body", func() io.ReadCloser { return &failingBody{data: " partial "} }, "partial (body read error: connection reset)"},
		{"clean body", func() io.ReadCloser { return io.NopCloser(&cleanBody{s: ` {"message":"fixture"} `}) }, `{"message":"fixture"}`},
	}
	for _, c := range cases {
		hc := &http.Client{Transport: bodyGitHub{body: c.body}}
		_, err := AddCollaborator(context.Background(), hc, "t", "o", "r", "u", "pull")
		var he *HTTPError
		if !errors.As(err, &he) || he.Body != c.want {
			t.Fatalf("%s: error %v, want body %q", c.name, err, c.want)
		}
	}
}

type cleanBody struct{ s string }

func (b *cleanBody) Read(p []byte) (int, error) {
	if b.s == "" {
		return 0, io.EOF
	}
	n := copy(p, b.s)
	b.s = b.s[n:]
	return n, nil
}
