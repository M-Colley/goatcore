package coalition

import (
	"os"
	"path/filepath"
	"testing"
)

// These tests carry their own registry. The canonical-registry tests read a
// file outside the module, which a copy of the module (as a mutation run
// makes) cannot reach, so they skip there.

const hermeticRegistry = `default_framework: testfw
frameworks:
  testfw:
    display_name: Test Framework
    member_markers: [TESTFW, AAB]
    members:
      - {nation: AAA, name: Aaa, member_since: "2000-01-01"}
      - {nation: BBB, name: "", member_since: "2010-06-01"}
      - {nation: CCC, name: Ccc, member_since: "not-a-date"}
      - {nation: DDD, name: Ddd, member_since: "2000-01-01", member_until: "someday"}
      - {nation: EEE, name: Eee, member_since: "2000-01-01", member_until: "2020-01-01"}
  otherfw:
    display_name: Other
    members:
      - {nation: FFF, name: Fff, member_since: "2001-01-01"}
`

func loadHermetic(t *testing.T) *Registry {
	t.Helper()
	path := filepath.Join(t.TempDir(), "coalition-frameworks.yaml")
	if err := os.WriteFile(path, []byte(hermeticRegistry), 0o600); err != nil {
		t.Fatal(err)
	}
	reg, err := Load(path)
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if reg.DefaultFramework != "testfw" || len(reg.Frameworks) != 2 {
		t.Fatalf("Load read %+v", reg)
	}
	return reg
}

func TestLoadRejectsMalformedYAML(t *testing.T) {
	path := filepath.Join(t.TempDir(), "bad.yaml")
	if err := os.WriteFile(path, []byte("frameworks: [unclosed"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := Load(path); err == nil {
		t.Fatal("Load on malformed YAML must error")
	}
}

func TestResolveBasisPerOutcome(t *testing.T) {
	reg := loadHermetic(t)
	cases := []struct {
		name, nation, framework, asOf string
		standing, basis               string
	}{
		{"framework body named as the framework", "TESTFW", "", "2026-01-01", StandingMember,
			"TESTFW is the alliance itself, not a nation in it"},
		{"framework organ", "AAB", "", "2026-01-01", StandingMember, "AAB is a TESTFW body"},
		{"member with a name", "AAA", "", "2026-01-01", StandingMember, "Aaa (AAA) joined TESTFW in 2000"},
		{"member second in the list with no name", "BBB", "", "2026-01-01", StandingMember, "BBB joined TESTFW in 2010"},
		{"before joining", "BBB", "", "2010-05-31", StandingPartner, "BBB did not join TESTFW until 2010-06-01"},
		{"unreadable member_since", "CCC", "", "2026-01-01", StandingPartner,
			`CCC carries an unreadable member_since ("not-a-date") — the rule defaults to partner`},
		{"unreadable member_until", "DDD", "", "2026-01-01", StandingPartner,
			`DDD carries an unreadable member_until ("someday") — the rule defaults to partner`},
		{"left", "EEE", "", "2026-01-01", StandingPartner, "Eee (EEE) left TESTFW in 2020"},
		{"still a member before leaving", "EEE", "", "2019-12-31", StandingMember, "Eee (EEE) joined TESTFW in 2000"},
		{"not listed", "ZZZ", "", "2026-01-01", StandingPartner, "ZZZ is not a member of TESTFW"},
		{"named framework", "FFF", " otherfw ", "2026-01-01", StandingMember, "Fff (FFF) joined OTHERFW in 2001"},
		{"member of another framework only", "FFF", "", "2026-01-01", StandingPartner, "FFF is not a member of TESTFW"},
		{"no nation", "", "", "2026-01-01", StandingPartner, "no nation recorded"},
		{"unknown framework", "AAA", "nofw", "2026-01-01", StandingPartner, `framework "nofw" is not in the registry`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got := reg.Resolve(c.nation, c.framework, day(t, c.asOf))
			if got.Standing != c.standing || got.Basis != c.basis {
				t.Fatalf("Resolve(%q, %q, %s) = (%q, %q), want (%q, %q)",
					c.nation, c.framework, c.asOf, got.Standing, got.Basis, c.standing, c.basis)
			}
		})
	}
}

func TestYearOf(t *testing.T) {
	for in, want := range map[string]string{"2000-01-01": "2000", " 2000 ": "2000", "99": "99", "": ""} {
		if got := yearOf(in); got != want {
			t.Errorf("yearOf(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestNationDisplayHermetic(t *testing.T) {
	reg := &Registry{Frameworks: map[string]Framework{
		"testfw": {Members: []Member{
			{Nation: "AAA", Name: "  "},
			{Nation: "BBB", Name: "Bbb"},
			{Nation: "CCC", Name: " Ccc "},
		}},
	}}
	for _, c := range []struct{ in, want string }{
		{"AAA", "AAA"}, // a blank name falls back to the code
		{"BBB", "Bbb (BBB)"},
		{"CCC", "Ccc (CCC)"},
		{"ZZZ", "ZZZ"},
		{"", ""},
	} {
		if got := NationDisplay(reg, c.in); got != c.want {
			t.Errorf("NationDisplay(%q) = %q, want %q", c.in, got, c.want)
		}
	}
	if got := NationDisplay(nil, "AAA"); got != "AAA" {
		t.Errorf("NationDisplay(nil, AAA) = %q, want AAA", got)
	}
}
