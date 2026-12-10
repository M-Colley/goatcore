package onboardlint

import (
	"encoding/json"
	"sort"
	"strings"
	"testing"
	"time"

	"gopkg.in/yaml.v3"
)

// noAffiliation is validDeveloper without its affiliation block: schema-valid,
// but the grammar gate refuses it once identity.added is on or after the cutover.
var noAffiliation = strings.Replace(validDeveloper, `affiliation:
  id: demo-org
  kind: partner
  nation: POL
  display_name: "DEMO-ORG"
`, "", 1)

func grammarFindings(r Result) []Finding {
	var out []Finding
	for _, f := range r.Findings {
		if f.Field == "identity-grammar" {
			out = append(out, f)
		}
	}
	return out
}

func TestLint_CutoverComesFromTheEnvironment(t *testing.T) {
	t.Setenv("GOAT_GRAMMAR_CUTOVER", "2999-01-01")
	if got := GrammarCutover(); got != "2999-01-01" {
		t.Fatalf("GrammarCutover() = %q, want the GOAT_GRAMMAR_CUTOVER value", got)
	}
	if r := Lint([]byte(noAffiliation), "yaml"); !r.OK {
		t.Fatalf("a manifest added before the cutover is grandfathered, got %+v", r.Findings)
	}
}

func TestLint_DefaultCutoverWhenTheEnvironmentIsEmpty(t *testing.T) {
	t.Setenv("GOAT_GRAMMAR_CUTOVER", "")
	if got := GrammarCutover(); got != defaultGrammarCutover {
		t.Fatalf("GrammarCutover() = %q, want %q", got, defaultGrammarCutover)
	}
}

func TestLint_ManifestAddedOnTheCutoverDayIsNotGrandfathered(t *testing.T) {
	t.Setenv("GOAT_GRAMMAR_CUTOVER", "2026-06-24") // validDeveloper's identity.added
	r := Lint([]byte(noAffiliation), "yaml")
	if r.OK || len(grammarFindings(r)) != 1 {
		t.Fatalf("want one identity-grammar finding for a manifest added on the cutover day, got %+v", r.Findings)
	}
}

func TestGrammarRegression_BlankAddedIsLegacy(t *testing.T) {
	data := map[string]any{"netbird": map[string]any{"auto_groups": []any{"VENDOR"}}}
	if errs := grammarRegressionErrors(data); errs != nil {
		t.Fatalf("a manifest with no identity.added is not judged by the grammar gate, got %q", errs)
	}
}

func TestGrammarRegression_EveryDeprecatedGroupInNameOrder(t *testing.T) {
	data := map[string]any{
		"identity":    map[string]any{"added": "2999-01-01"},
		"affiliation": map[string]any{"id": "example"},
		"netbird":     map[string]any{"auto_groups": []any{"VENDOR", "OFFSITE", "OBSERVER"}},
	}
	errs := grammarRegressionErrors(data)
	if len(errs) != 2 || !strings.Contains(errs[0], "'OFFSITE'") || !strings.Contains(errs[1], "'VENDOR'") {
		t.Fatalf("want OFFSITE then VENDOR, got %q", errs)
	}
}

func TestLint_GrammarFindingsAreSortedByMessage(t *testing.T) {
	// Missing affiliation and a deprecated group: both land on the
	// identity-grammar field, and the deprecated-group message sorts first
	// although it is produced second.
	m := strings.Replace(noAffiliation, "auto_groups: [DEVELOPER, OBSERVER]", "auto_groups: [VENDOR, OBSERVER]", 1)
	r := Lint([]byte(m), "yaml")
	g := grammarFindings(r)
	if r.OK || len(g) != 2 {
		t.Fatalf("want two identity-grammar findings, got %+v", r.Findings)
	}
	if !strings.Contains(g[0].Message, "deprecated") || !strings.Contains(g[1].Message, "affiliation") {
		t.Fatalf("findings not sorted by message: %+v", g)
	}
}

func TestLint_SchemaFindingsAreSortedByFieldAndSkipTheGrammarGate(t *testing.T) {
	// Two bad enum values and no affiliation: the schema findings name two
	// fields, and the grammar gate does not run on a schema-invalid manifest.
	m := strings.Replace(noAffiliation, "auto_groups: [DEVELOPER, OBSERVER]", "auto_groups: [NONSENSE, BOGUS]", 1)
	r := Lint([]byte(m), "yaml")
	if r.OK {
		t.Fatal("expected NOT OK")
	}
	if g := grammarFindings(r); len(g) != 0 {
		t.Fatalf("grammar gate ran on a schema-invalid manifest: %+v", g)
	}
	fields := map[string]bool{}
	for _, f := range r.Findings {
		fields[f.Field] = true
		if f.Message == "does not satisfy schema" {
			t.Fatalf("fallback finding added beside leaf findings: %+v", r.Findings)
		}
	}
	if len(fields) < 2 {
		t.Fatalf("want findings on at least two fields, got %+v", r.Findings)
	}
	if !sort.SliceIsSorted(r.Findings, func(i, j int) bool {
		a, b := r.Findings[i], r.Findings[j]
		if a.Field != b.Field {
			return a.Field < b.Field
		}
		return a.Message < b.Message
	}) {
		t.Fatalf("findings not sorted by field then message: %+v", r.Findings)
	}
}

func TestLint_EmptyManifest(t *testing.T) {
	for _, in := range []string{"", "   \n"} {
		r := Lint([]byte(in), "")
		if r.OK || len(r.Findings) != 1 || r.Findings[0].Message != "empty manifest" {
			t.Fatalf("Lint(%q) = %+v, want one 'empty manifest' finding", in, r)
		}
	}
}

func TestLint_ValidManifestAsJSON(t *testing.T) {
	var tree any
	if err := yaml.Unmarshal([]byte(validDeveloper), &tree); err != nil {
		t.Fatal(err)
	}
	buf, err := json.Marshal(coerceDates(tree))
	if err != nil {
		t.Fatal(err)
	}
	for _, format := range []string{"json", ""} {
		r := Lint(buf, format)
		if !r.OK || r.Shape != "vendor-primary" {
			t.Fatalf("Lint(json, %q) = %+v, want OK vendor-primary", format, r)
		}
	}
}

func TestParse_FormatChoosesTheDecoder(t *testing.T) {
	cases := []struct {
		name, content, format string
		wantErr               string
	}{
		{"json format refuses YAML", "a: 1", "json", "JSON parse error"},
		{"yaml format reads a YAML flow map", "{a: 1}", "yaml", ""},
		{"auto-detect sends a leading brace to JSON", "  {a: 1}", "", "JSON parse error"},
		{"auto-detect sends the rest to YAML", "a: 1", "", ""},
		{"yaml format reports YAML errors", "a: [1", "yaml", "YAML parse error"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			_, err := parse([]byte(c.content), c.format)
			switch {
			case c.wantErr == "" && err != nil:
				t.Fatalf("unexpected error: %v", err)
			case c.wantErr != "" && (err == nil || !strings.Contains(err.Error(), c.wantErr)):
				t.Fatalf("error = %v, want one containing %q", err, c.wantErr)
			}
		})
	}
}

func TestCoerceDates_MidnightIsADateAnythingElseIsATimestamp(t *testing.T) {
	cases := []struct {
		in   time.Time
		want string
	}{
		{time.Date(2026, 6, 24, 0, 0, 0, 0, time.UTC), "2026-06-24"},
		{time.Date(2026, 6, 24, 1, 0, 0, 0, time.UTC), "2026-06-24T01:00:00Z"},
		{time.Date(2026, 6, 24, 0, 1, 0, 0, time.UTC), "2026-06-24T00:01:00Z"},
		{time.Date(2026, 6, 24, 0, 0, 1, 0, time.UTC), "2026-06-24T00:00:01Z"},
		{time.Date(2026, 6, 24, 0, 0, 0, 1, time.UTC), "2026-06-24T00:00:00Z"},
	}
	for _, c := range cases {
		tree := map[string]any{"list": []any{c.in}}
		got := coerceDates(tree).(map[string]any)["list"].([]any)[0]
		if got != c.want {
			t.Errorf("coerceDates(%v) = %v, want %q", c.in, got, c.want)
		}
	}
}

func groupsOf(names ...string) map[string]any {
	g := make([]any, len(names))
	for i, n := range names {
		g[i] = n
	}
	return map[string]any{"auto_groups": g}
}

func TestClassifyShape(t *testing.T) {
	org := map[string]any{"display_name": "DEMO-ORG"}
	zenohOn := map[string]any{"enabled": true, "trial": map[string]any{"org": "o-cert", "vendor": "v-cert"}}
	cases := []struct {
		name        string
		data        map[string]any
		shape, note string
	}{
		{"nil", nil, "unclassifiable", ""},
		{"vendor primary prefers trial.org", map[string]any{"netbird": groupsOf("DEVELOPER"), "org": org, "zenoh": zenohOn},
			"vendor-primary", "DEMO-ORG (cert=o-cert)"},
		{"vendor primary falls back to trial.vendor", map[string]any{"netbird": groupsOf("VENDOR"), "vendor": org,
			"zenoh": map[string]any{"enabled": true, "trial": map[string]any{"vendor": "v-cert"}}},
			"vendor-primary", "DEMO-ORG (cert=v-cert)"},
		{"vendor primary with no trial", map[string]any{"netbird": groupsOf("DEVELOPER"), "org": org, "zenoh": map[string]any{"enabled": true}},
			"vendor-primary", "DEMO-ORG (cert=?)"},
		{"org block wins over vendor block", map[string]any{"netbird": groupsOf("DEVELOPER"), "org": org,
			"vendor": map[string]any{"display_name": "OLD"}}, "vendor-sibling", "DEMO-ORG"},
		{"vendor sibling", map[string]any{"netbird": groupsOf("DEVELOPER"), "vendor": org, "zenoh": map[string]any{"enabled": false}},
			"vendor-sibling", "DEMO-ORG"},
		{"vendor sibling with no display name", map[string]any{"netbird": groupsOf("DEVELOPER"), "vendor": map[string]any{}},
			"vendor-sibling", ""},
		{"operator by ADMIN", map[string]any{"netbird": groupsOf("ADMIN", "OBSERVER")}, "operator", "groups=ADMIN,OBSERVER"},
		{"operator by OPERATOR", map[string]any{"netbird": groupsOf("OPERATOR")}, "operator", "groups=OPERATOR"},
		{"operator by MGMT-HOST", map[string]any{"netbird": groupsOf("MGMT-HOST")}, "operator", "groups=MGMT-HOST"},
		{"operator with an org block is not an operator", map[string]any{"netbird": groupsOf("ADMIN"), "org": org},
			"unclassifiable", "auto_groups=[ADMIN] vendor_block=true zenoh=false"},
		{"browse with an org", map[string]any{"netbird": groupsOf("OBSERVER"), "org": org}, "browse", "OBSERVER-only (DEMO-ORG)"},
		{"browse with no org", map[string]any{"netbird": groupsOf("OBSERVER")}, "browse", "OBSERVER-only (—)"},
		{"browse with zenoh is unclassifiable", map[string]any{"netbird": groupsOf("OBSERVER"), "zenoh": map[string]any{"enabled": true}},
			"unclassifiable", "auto_groups=[OBSERVER] vendor_block=false zenoh=true"},
		{"observer with a vendor block and zenoh", map[string]any{"netbird": groupsOf("OBSERVER"), "vendor": org, "zenoh": map[string]any{"enabled": true}},
			"unclassifiable", "auto_groups=[OBSERVER] vendor_block=true zenoh=true"},
		{"observer and developer without a vendor block", map[string]any{"netbird": groupsOf("OBSERVER", "DEVELOPER")},
			"unclassifiable", "auto_groups=[DEVELOPER OBSERVER] vendor_block=false zenoh=false"},
		{"observer with operator and a vendor block", map[string]any{"netbird": groupsOf("OBSERVER", "OPERATOR"), "vendor": org},
			"unclassifiable", "auto_groups=[OBSERVER OPERATOR] vendor_block=true zenoh=false"},
		{"no groups", map[string]any{"netbird": map[string]any{}}, "unclassifiable", "auto_groups=[] vendor_block=false zenoh=false"},
		{"groups that are not strings are ignored", map[string]any{"netbird": map[string]any{"auto_groups": []any{1, "OBSERVER"}}},
			"browse", "OBSERVER-only (—)"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			shape, note := classifyShape(c.data)
			if shape != c.shape || note != c.note {
				t.Fatalf("classifyShape = (%q, %q), want (%q, %q)", shape, note, c.shape, c.note)
			}
		})
	}
}
