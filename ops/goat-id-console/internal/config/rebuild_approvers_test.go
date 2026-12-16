package config

import "testing"

func TestParseRebuildApprovers(t *testing.T) {
	got, err := ParseRebuildApprovers(" alice=alice@example.org, bob=bob@example.org ,")
	if err != nil || len(got) != 2 || got[0] != (RebuildApprover{"alice", "alice@example.org"}) || got[1].Handle != "bob" {
		t.Fatalf("got %+v, %v", got, err)
	}
	for _, bad := range []string{"alice", "alice=", "=alice@example.org", "alice=not-an-address", "alice=@", "alice=@example.org", "alice=alice@", "alice=Alice <alice@example.org>"} {
		if _, err := ParseRebuildApprovers(bad); err == nil {
			t.Fatalf("%q was accepted", bad)
		}
	}
}
