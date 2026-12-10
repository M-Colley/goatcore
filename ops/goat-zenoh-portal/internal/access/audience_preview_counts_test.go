package access

import "testing"

func TestFrameworkUnavailableIsCountedAndTotalled(t *testing.T) {
	p := BuildAudiencePreview([]PreviewInput{
		in("a1", "nato-hq", false, WrapFrameworkUnavailable, "FRA"),
		in("a2", "nato-hq", false, WrapNationalityExcluded, "CHN"),
	})
	if p.Refused.FrameworkUnavailable != 1 || p.Refused.Excluded != 1 || p.Refused.Total != 2 {
		t.Fatalf("refused = %+v, want 1 framework-unavailable, 1 excluded, total 2", p.Refused)
	}
}

// Visible cells sort by holders, largest first, then by value.
func TestVisibleCellsSortLargestFirstThenByValue(t *testing.T) {
	var ins []PreviewInput
	ins = append(ins, nAdmitted(KAnonymityFloor+1, "org", "FRA", "f")...)
	ins = append(ins, nAdmitted(KAnonymityFloor+2, "org", "USA", "u")...)
	ins = append(ins, nAdmitted(KAnonymityFloor+1, "org", "DEU", "d")...)
	p := BuildAudiencePreview(ins)
	var got []string
	for _, c := range p.ByNationality {
		got = append(got, c.Value)
	}
	if len(got) != 3 || got[0] != "USA" || got[1] != "DEU" || got[2] != "FRA" {
		t.Fatalf("cells = %v, want USA, DEU, FRA", got)
	}
}

func TestItoa(t *testing.T) {
	for n, want := range map[int]string{0: "0", 7: "7", 120: "120", -12: "-12"} {
		if got := itoa(n); got != want {
			t.Errorf("itoa(%d) = %q, want %q", n, got, want)
		}
	}
}
