package access

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

// nationalityRoster: a national USA org, a NATO-owned multinational org, an org
// with no nation, and holders with and without a declared nationality.
func nationalityRoster(t *testing.T) *DataRoster {
	t.Helper()
	path := filepath.Join(t.TempDir(), "roster.json")
	body := `{
      "orgs": [
        {"id": "us-cmd", "nation": "USA", "composition": "national", "members": [
          {"handle": "ann", "vendor_tag": "us-ann", "nationality": "USA", "email_hash": "h-ann"},
          {"handle": "cal", "vendor_tag": "us-cal", "nationality": "CA", "email_hash": "h-cal"},
          {"handle": "nod", "vendor_tag": "us-nod", "email_hash": "h-nod"}
        ]},
        {"id": "nato-hq", "nation": "NATO", "composition": "multinational", "members": [
          {"handle": "fra", "vendor_tag": "hq-fra", "nationality": "FRA"},
          {"handle": "chn", "vendor_tag": "hq-chn", "nationality": "CHN"}
        ]},
        {"id": "loose", "members": [
          {"handle": "lou", "vendor_tag": "loose-lou", "nationality": "USA", "email_hash": "h-lou"}
        ]},
        {"id": "untyped", "nation": "DEU", "members": [
          {"handle": "dirk", "vendor_tag": "de-dirk", "nationality": "DEU"}
        ]}
      ]
    }`
	if err := os.WriteFile(path, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	dr, err := LoadDataRoster(path)
	if err != nil {
		t.Fatal(err)
	}
	return dr
}

const natoFramework = `
frameworks:
  NATO:
    members:
      - { nation: FRA, member_since: 1949-08-24 }
      - { nation: USA, member_since: 1949-08-24 }
`

func TestClassifyOrgMaterial(t *testing.T) {
	dr := nationalityRoster(t)
	fw, err := LoadCoalitionFrameworks(writeFile(t, "cf.yaml", natoFramework))
	if err != nil {
		t.Fatal(err)
	}
	asOf := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	cases := []struct {
		producer, org string
		fw            *CoalitionFrameworks
		ok            bool
		why           WrapRefusal
		text          string
	}{
		{"us-ann", "us-cmd", fw, true, WrapAdmitted, ""},
		{"us-cal", "us-cmd", fw, false, WrapNationalityExcluded, "CAN is not USA"},
		{"us-nod", "us-cmd", fw, false, WrapHolderNationalityUndeclared, "the holder declares no nationality — undeclared is not a match"},
		{"loose-lou", "loose", fw, false, WrapOrgNationUndeclared, "the organisation declares no owning nation, so no holder can be matched against it"},
		{"hq-fra", "nato-hq", fw, true, WrapAdmitted, ""},
		{"hq-chn", "nato-hq", fw, false, WrapNationalityExcluded, "CHN is not a member of NATO as of this date"},
		{"hq-fra", "nato-hq", nil, false, WrapFrameworkUnavailable, "the organisation is multinational and no coalition framework is loaded to expand NATO"},
		{"de-dirk", "untyped", nil, true, WrapAdmitted, ""},
	}
	for _, c := range cases {
		ok, why, text := dr.ClassifyOrgMaterial(c.producer, c.org, c.fw, asOf)
		if ok != c.ok || why != c.why || text != c.text {
			t.Errorf("ClassifyOrgMaterial(%s, %s) = (%v, %s, %q), want (%v, %s, %q)", c.producer, c.org, ok, why, text, c.ok, c.why, c.text)
		}
		mok, mtext := dr.MayReceiveOrgMaterial(c.producer, c.org, c.fw, asOf)
		if mok != c.ok || mtext != c.text {
			t.Errorf("MayReceiveOrgMaterial(%s, %s) = (%v, %q) disagrees with ClassifyOrgMaterial", c.producer, c.org, mok, mtext)
		}
	}
}

func TestOrgAndProducerNationality(t *testing.T) {
	dr := nationalityRoster(t)
	if n, c, d := dr.OrgNationality("nato-hq"); n != "NATO" || c != "multinational" || !d {
		t.Errorf("OrgNationality(nato-hq) = (%q, %q, %v)", n, c, d)
	}
	if n, c, d := dr.OrgNationality("loose"); n != "" || c != "" || d {
		t.Errorf("OrgNationality(loose) = (%q, %q, %v), want undeclared", n, c, d)
	}
	if n, ok := dr.ProducerNationality("us-cal"); n != "CAN" || !ok {
		t.Errorf("ProducerNationality(us-cal) = (%q, %v), want CAN folded from CA", n, ok)
	}
	if _, ok := dr.ProducerNationality("us-nod"); ok {
		t.Error("an undeclared holder reported a nationality")
	}
}

func TestKnownOrg(t *testing.T) {
	dr := nationalityRoster(t)
	if !dr.KnownOrg("us-cmd") || dr.KnownOrg("nowhere") {
		t.Fatal("KnownOrg must know roster org rows and nothing else")
	}
	// An org reached only through a producer or a person member (no org row).
	byProducer := &DataRoster{orgProducers: map[string][]string{"p-org": {"p1"}}}
	byPerson := &DataRoster{orgPersonMembers: map[string][]OrgPersonMember{"m-org": {{Handle: "m"}}}}
	empty := &DataRoster{orgProducers: map[string][]string{"e-org": {}}}
	if !byProducer.KnownOrg("p-org") || !byPerson.KnownOrg("m-org") || empty.KnownOrg("e-org") {
		t.Fatal("KnownOrg must accept an org with a producer or a person member, and only then")
	}
}

func TestOrgPersonMembers(t *testing.T) {
	dr := nationalityRoster(t)
	got := dr.OrgPersonMembers("us-cmd")
	want := []OrgPersonMember{{Handle: "ann", EmailHash: "h-ann"}, {Handle: "cal", EmailHash: "h-cal"}, {Handle: "nod", EmailHash: "h-nod"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("OrgPersonMembers(us-cmd) = %+v", got)
	}
	got[0].Handle = "changed"
	if dr.OrgPersonMembers("us-cmd")[0].Handle != "ann" {
		t.Fatal("OrgPersonMembers returned the roster's own backing array")
	}
	if orgs := dr.OrgsWithPersonMembers(); strings.Join(orgs, ",") != "loose,us-cmd" {
		t.Fatalf("OrgsWithPersonMembers = %v, want loose,us-cmd", orgs)
	}
}

func TestAppendUniqueKeepsOneCopy(t *testing.T) {
	got := appendUnique(appendUnique([]string{"a"}, "b"), "a")
	if strings.Join(got, ",") != "a,b" {
		t.Fatalf("appendUnique = %v", got)
	}
}

func TestRosterOrgNations(t *testing.T) {
	path := writeFile(t, "roster.json", `{"orgs": [
	  {"id": "us-cmd", "nation": "USA"},
	  {"id": "", "nation": "FRA"},
	  {"id": "blank", "nation": "  "},
	  {"id": "none"},
	  {"id": "de-cmd", "nation": "DEU"}
	]}`)
	got, err := rosterOrgNations(path)
	if err != nil {
		t.Fatal(err)
	}
	if want := map[string]string{"us-cmd": "USA", "de-cmd": "DEU"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("rosterOrgNations = %v, want %v", got, want)
	}
	if _, err := rosterOrgNations(filepath.Join(t.TempDir(), "missing.json")); err == nil || !strings.Contains(err.Error(), "read roster") {
		t.Fatalf("missing file: err = %v", err)
	}
	if _, err := rosterOrgNations(writeFile(t, "bad.json", "{")); err == nil || !strings.Contains(err.Error(), "parse roster") {
		t.Fatalf("bad JSON: err = %v", err)
	}
}

func TestLoadCoalitionFrameworks_MalformedFailsClosed(t *testing.T) {
	if _, err := LoadCoalitionFrameworks(writeFile(t, "cf.yaml", "frameworks: [")); err == nil {
		t.Fatal("a malformed framework file must be an error")
	}
}
