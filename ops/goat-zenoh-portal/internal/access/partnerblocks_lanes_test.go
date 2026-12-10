package access

import "testing"

// Blank and repeated lanes are dropped, and the lanes after them still count.
func TestLoadPartnerSlotBlocks_DropsBlankAndRepeatedLanes(t *testing.T) {
	got, err := LoadPartnerSlotBlocks(writeBlocks(t, `version: 1
partner_slot_blocks:
  - lanes: ["", "rel-all", "REL-ALL", " rel-partner "]
    from: 900
    to: 909
`))
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || len(got[0].Lanes) != 2 || got[0].Lanes[0] != "REL-ALL" || got[0].Lanes[1] != "REL-PARTNER" {
		t.Fatalf("lanes = %+v, want [REL-ALL REL-PARTNER]", got)
	}
}

func TestMatchPartnerBlock_IgnoresBlankAndRepeatedWants(t *testing.T) {
	blocks, err := LoadPartnerSlotBlocks(writeBlocks(t, galaxyProdBlocks))
	if err != nil {
		t.Fatal(err)
	}
	b, ok := MatchPartnerBlock(blocks, []string{"", "rel-partner", "REL-PARTNER", "rel-all"})
	if !ok || b.From != 930 {
		t.Fatalf("MatchPartnerBlock = (%+v, %v), want the 930 block", b, ok)
	}
}

func TestDeclaredLaneSets(t *testing.T) {
	if got := DeclaredLaneSets(nil); got != "(none declared on this goatnet)" {
		t.Errorf("DeclaredLaneSets(nil) = %q", got)
	}
	blocks, err := LoadPartnerSlotBlocks(writeBlocks(t, galaxyProdBlocks))
	if err != nil {
		t.Fatal(err)
	}
	if got, want := DeclaredLaneSets(blocks), "[REL-ALL] slots 900-929, [REL-ALL+REL-PARTNER] slots 930-949"; got != want {
		t.Errorf("DeclaredLaneSets = %q, want %q", got, want)
	}
}
