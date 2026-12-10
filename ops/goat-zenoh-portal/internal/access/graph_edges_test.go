package access

import (
	"strings"
	"testing"
)

func TestAssemble_SkipsDanglingTopicsAndFreeSlotsButKeepsTheRest(t *testing.T) {
	g := Assemble(Sources{
		Vendors: []VendorIn{{Prefix: "example-vendor", DisplayName: "Example Vendor", WriteAnchor: "example-vendor"}},
		Topics: []TopicIn{
			{VendorPrefix: "unregistered", KeyPattern: "unregistered/t/v1"},
			{VendorPrefix: "example-vendor", KeyPattern: "example-vendor/t/v1"},
		},
		Slots: []SlotIn{
			{SlotID: "slot-free", Vendor: "example-vendor"},
			{SlotID: "slot-7", Anchor: "abc123", AssignedTo: "example-vendor/lattice", Vendor: "example-vendor"},
		},
	})
	var wrote bool
	for _, e := range g.Edges {
		if e.Kind == EdgeMayWrite && e.To == nodeID(KindTopic, "example-vendor/t/v1") && e.From == nodeID(KindVendor, "example-vendor") {
			wrote = true
		}
		if e.To == nodeID(KindTopic, "unregistered/t/v1") {
			t.Fatalf("edge to a topic of an unregistered vendor: %+v", e)
		}
	}
	if !wrote {
		t.Fatal("the registered vendor's topic lost its write edge after a dangling topic")
	}
	if g.has(nodeID(KindSlot, "slot-free")) {
		t.Fatal("a free slot became a graph node")
	}
	if !g.has(nodeID(KindSlot, "slot-7")) {
		t.Fatal("an assigned slot after a free one is missing")
	}
}

// Two groups reach the same topic: both read edges are kept, in the order the
// groups are held, and the read reason Why reports is the first one.
func TestAssemble_ReadEdgesKeepGroupOrderOnTies(t *testing.T) {
	g := Assemble(Sources{
		Vendors:    []VendorIn{{Prefix: "example-vendor", DisplayName: "Example Vendor", WriteAnchor: "example-vendor"}},
		Topics:     []TopicIn{{VendorPrefix: "example-vendor", KeyPattern: "example-vendor/t/v1"}},
		Identities: []IdentityIn{{ID: "kid-1", Email: "ops@example-vendor.example", Vendor: "example-vendor", Groups: []string{"g1", "g2"}}},
		ReadTiers:  []ReadTier{{Group: "unheld", Prefix: "**"}, {Group: "g1", Prefix: "**"}, {Group: "g2", Prefix: "example-vendor"}},
	})
	var reasons []string
	for _, e := range g.Edges {
		if e.Kind == EdgeMayRead {
			reasons = append(reasons, e.Reason)
		}
	}
	want := []string{"group g1 → read tier **", "group g2 → read tier example-vendor"}
	if strings.Join(reasons, "|") != strings.Join(want, "|") {
		t.Fatalf("read edges = %q, want %q", reasons, want)
	}
	w := g.Why("ops@example-vendor.example", "example-vendor/t/v1")
	if last := w.Notes[len(w.Notes)-1]; last != "read step: group g1 → read tier **" {
		t.Fatalf("read step = %q, want the first group's edge", last)
	}
}

// A group listed twice yields duplicate read edges; who lists each topic once
// and still reaches the topics after the duplicate.
func TestWho_DuplicateReadEdgesCollapse(t *testing.T) {
	g := Assemble(Sources{
		Vendors: []VendorIn{{Prefix: "example-vendor", DisplayName: "Example Vendor", WriteAnchor: "example-vendor"}},
		Topics: []TopicIn{
			{VendorPrefix: "example-vendor", KeyPattern: "example-vendor/a"},
			{VendorPrefix: "example-vendor", KeyPattern: "example-vendor/b"},
		},
		Identities: []IdentityIn{{ID: "kid-1", Email: "ops@example-vendor.example", Vendor: "example-vendor", Groups: []string{"g1", "g1"}}},
		ReadTiers:  []ReadTier{{Group: "g1", Prefix: "**"}},
	})
	r := g.Who("ops@example-vendor.example")
	var topics []string
	for _, a := range r.Reads {
		topics = append(topics, a.Topic)
	}
	if strings.Join(topics, ",") != "example-vendor/a,example-vendor/b" {
		t.Fatalf("reads = %v, want each topic once", topics)
	}
}

// A topic declared at the anchor's own namespace ties with the namespace grant
// on topic; the zenoh layer sorts before zenoh-acl.
func TestWho_WritesTieOnTopicSortByLayer(t *testing.T) {
	g := Assemble(Sources{
		Vendors: []VendorIn{{Prefix: "example-vendor", DisplayName: "Example Vendor", WriteAnchor: "example-vendor"}},
		Topics:  []TopicIn{{VendorPrefix: "example-vendor", KeyPattern: "example-vendor/**"}},
	})
	r := g.Who("example-vendor")
	if len(r.Writes) != 2 || r.Writes[0].Layer != "zenoh" || r.Writes[1].Layer != "zenoh-acl" {
		t.Fatalf("writes = %+v, want zenoh then zenoh-acl on the same topic", r.Writes)
	}
}

func TestRoster_RowsWithTheSameLabelSortByID(t *testing.T) {
	g := Assemble(Sources{Vendors: []VendorIn{
		{Prefix: "zeta", DisplayName: "Same"},
		{Prefix: "alpha", DisplayName: "Same"},
		{Prefix: "mid", DisplayName: "Same"},
	}})
	rows := g.Roster().Rows
	var ids []string
	for _, r := range rows {
		ids = append(ids, r.ID)
	}
	if strings.Join(ids, ",") != "alpha,mid,zeta" {
		t.Fatalf("row ids = %v, want alpha,mid,zeta", ids)
	}
}

func TestQueries_NameWhatWasNotFound(t *testing.T) {
	g := Assemble(fixture())
	if tr := g.Topic("nope/x"); tr.Found || len(tr.Notes) != 1 ||
		tr.Notes[0] != "topic `nope/x` is not registered — reverse query is over declared topics" {
		t.Fatalf("Topic(nope/x) = %+v", tr)
	}
	if w := g.Why("nobody", "example-vendor/observations/v1"); len(w.Notes) != 1 || w.Notes[0] != "no identity matched `nobody`" {
		t.Fatalf("Why(nobody) notes = %q", w.Notes)
	}
}

func TestNoteTexts_KeepsOrder(t *testing.T) {
	got := NoteTexts([]Note{{Text: "first"}, {Text: "second"}})
	if strings.Join(got, "|") != "first|second" {
		t.Fatalf("NoteTexts = %q", got)
	}
	if got := NoteTexts(nil); got == nil || len(got) != 0 {
		t.Fatalf("NoteTexts(nil) = %#v, want an empty non-nil slice", got)
	}
}

func TestMatchMachineHandle(t *testing.T) {
	machines := []MachineIn{{SystemHandle: "sam"}, {SystemHandle: "x"}, {SystemHandle: "sam-baxter-1"}, {SystemHandle: "sam-baxter"}}
	cases := map[string]string{
		"peer-sam":                  "",
		"machine-sam":               "sam",
		"machine-sam-laptop":        "sam",
		"machine-samuel":            "",
		"machine-sam-baxter-1":      "sam-baxter-1",
		"machine-sam-baxter-1-host": "sam-baxter-1",
		"machine-sam-baxter-2":      "sam-baxter",
		"machine-x":                 "x",
		"machine-":                  "",
		"machine-sam-baxter-1extra": "sam-baxter",
	}
	for name, want := range cases {
		if got := MatchMachineHandle(name, machines); got != want {
			t.Errorf("MatchMachineHandle(%q) = %q, want %q", name, got, want)
		}
	}
}

func TestPrefixCovers_TrailingSlashesAndGlobs(t *testing.T) {
	cases := []struct {
		tier, topic string
		want        bool
	}{
		{"a/b/", "a/b/c", true},
		{"a/b//", "a/b", true},
		{"a/b//", "a/bc", false},
		{"a/b/**", "a/b/c/d", true},
		{"a/b*", "a/b", true},
		{"/**", "anything", true},
		{"", "anything", true},
		{"a/b", "a", false},
	}
	for _, c := range cases {
		if got := prefixCovers(c.tier, c.topic); got != c.want {
			t.Errorf("prefixCovers(%q, %q) = %v, want %v", c.tier, c.topic, got, c.want)
		}
	}
	if got := trimTrailingSlash("a///"); got != "a" {
		t.Errorf("trimTrailingSlash(a///) = %q", got)
	}
}
