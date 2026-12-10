package rules

import (
	"reflect"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/generation"
	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/ledger"
)

func TestDecisionByRuleIDReachesALaterUndecidedAllow(t *testing.T) {
	// The portal ratified seq 1 of lr_1; a later allow of the same rule (seq 2) has no
	// decision of its own and still shows the rule's ratified state.
	g := gen(2)
	g.LocalDecisions = []generation.Decision{{Seq: 1, LocalRuleID: "lr_1", State: RatRatified}}
	r := Compute(Inputs{Now: now, Gen: g, Ledger: []ledger.Record{allowC(1, "lr_1", 24), allowC(2, "lr_1", 24)}})
	l := find(t, r, "lr_1")
	if l.State != StateArchive || l.Ratification == nil || *l.Ratification != RatRatified {
		t.Fatalf("lr_1 = state %s ratification %v, want archived and ratified", l.State, l.Ratification)
	}
	if len(r.Effective) != 0 {
		t.Fatalf("a decided rule is still carried: %v", slots(r))
	}
}

func TestExtendOfACentralRuleDoesNotLiftALocalRevoke(t *testing.T) {
	g := gen(1, src(srcA, "cr_a", "org", nil))
	led := []ledger.Record{
		rec(1, ledger.ActionRevoke, "", srcA, "", ledger.Local{}),
		rec(2, ledger.ActionExtend, "cr_a", srcA, rfc(24), ledger.Local{}),
	}
	r := Compute(Inputs{Now: now, Gen: g, Ledger: led})
	if find(t, r, "cr_a").State != StateRevoked || len(r.Revocations) != 1 {
		t.Fatalf("an extend lifted a revoke: %+v", r)
	}
	led[1].Entry.Action = ledger.ActionReactivate
	r = Compute(Inputs{Now: now, Gen: g, Ledger: led})
	if find(t, r, "cr_a").State != StateActive || len(r.Revocations) != 0 {
		t.Fatalf("a reactivate did not lift the revoke: %+v", r)
	}
}

func TestCarriedEndDateIsTheLatestOrNone(t *testing.T) {
	for name, c := range map[string]struct {
		first, second *time.Time
		want          *time.Time
	}{
		"open-ended second wins":    {at(5), nil, nil},
		"open-ended first stays":    {nil, at(5), nil},
		"later second wins":         {at(5), at(10), at(10)},
		"earlier second is ignored": {at(10), at(5), at(10)},
	} {
		s1, s2 := src(srcA, "cr_1", "org", c.first), src(srcA, "cr_2", "named", c.second)
		s2.Principals = []string{"adapter.g1"}
		r := Compute(Inputs{Now: now, Gen: gen(1, s1, s2)})
		if len(r.Effective) != 1 {
			t.Fatalf("%s: effective %v", name, slots(r))
		}
		got := r.Effective[0].Until
		if (got == nil) != (c.want == nil) || (got != nil && !got.Equal(*c.want)) {
			t.Errorf("%s: until = %v, want %v", name, got, c.want)
		}
		if want := []string{srcA + ".g1", "adapter.g1"}; !reflect.DeepEqual(r.Effective[0].Principals, want) {
			t.Errorf("%s: principals = %v, want %v", name, r.Effective[0].Principals, want)
		}
	}
}

func TestArchivedRuleEndsAtItsEndDateOrWhenLastSeen(t *testing.T) {
	seen := now.Add(-5 * time.Hour)
	archive := map[string]Archived{
		"cr_ended_before": {Source: src(srcA, "cr_ended_before", "named", at(-10)), LastSeen: seen},
		"cr_ended_after":  {Source: src(srcB, "cr_ended_after", "named", at(-1)), LastSeen: seen},
		"cr_open":         {Source: src(srcC, "cr_open", "org", nil), LastSeen: seen},
	}
	r := Compute(Inputs{Now: now, Archive: archive})
	for id, want := range map[string]time.Time{"cr_ended_before": *at(-10), "cr_ended_after": seen, "cr_open": seen} {
		rule := find(t, r, id)
		if rule.State != StateArchive || rule.EndedAt == nil || !rule.EndedAt.Equal(want) {
			t.Errorf("%s: state %s ended %v, want archived at %v", id, rule.State, rule.EndedAt, want)
		}
	}
}

func TestDecidedLocalRuleEndsAtItsEndDateIfThatIsPast(t *testing.T) {
	for name, c := range map[string]struct {
		h    int
		want time.Time
	}{
		"ended before the decision": {-3, *at(-3)},
		"still running":             {5, now},
	} {
		g := gen(2)
		g.LocalDecisions = []generation.Decision{{Seq: 1, LocalRuleID: "lr_1", State: RatLapsed}}
		r := Compute(Inputs{Now: now, Gen: g, Ledger: []ledger.Record{allowC(1, "lr_1", c.h)}})
		l := find(t, r, "lr_1")
		if l.EndedAt == nil || !l.EndedAt.Equal(c.want) {
			t.Errorf("%s: ended %v, want %v", name, l.EndedAt, c.want)
		}
	}
}

func TestRevocationsAreSortedBySource(t *testing.T) {
	led := []ledger.Record{
		rec(1, ledger.ActionRevoke, "", srcC, "", ledger.Local{}),
		rec(2, ledger.ActionRevoke, "", srcA, "", ledger.Local{}),
		rec(3, ledger.ActionRevoke, "", srcB, "", ledger.Local{}),
	}
	r := Compute(Inputs{Now: now, Ledger: led})
	var got []string
	for _, v := range r.Revocations {
		got = append(got, v.Source)
	}
	if want := []string{srcA, srcB, srcC}; !reflect.DeepEqual(got, want) {
		t.Fatalf("revocations %v, want %v", got, want)
	}
}

func TestKnownSourceJoinsRulesThatNamePrincipals(t *testing.T) {
	r := Result{Rules: []Rule{
		{Source: srcA, Principals: []string{"z.g1"}, Write: []string{srcA + "/x"}},
		{Source: srcA, Principals: []string{"a.g1"}, Write: []string{srcA + "/y", srcA + "/x"}},
		{Source: srcA, Write: []string{srcA + "/no-principals"}},
		{Source: srcB, Principals: []string{"b.g1"}, Write: []string{srcB + "/x"}},
	}}
	p, w, ok := r.KnownSource(srcA)
	if !ok || !reflect.DeepEqual(p, []string{"a.g1", "z.g1"}) || !reflect.DeepEqual(w, []string{srcA + "/x", srcA + "/y"}) {
		t.Fatalf("KnownSource(A) = %v %v %v", p, w, ok)
	}
	if _, _, ok := (Result{Rules: []Rule{{Source: srcC, Write: []string{"w"}}}}).KnownSource(srcC); ok {
		t.Fatal("a rule with no principals made its source known")
	}
	if _, _, ok := r.KnownSource(srcC); ok {
		t.Fatal("an absent source is known")
	}
}

func TestNextArchiveKeepsEntriesExactlyKeepOld(t *testing.T) {
	keep := 24 * time.Hour
	old := map[string]Archived{
		"cr_edge": {Source: src(srcA, "cr_edge", "org", nil), LastSeen: now.Add(-keep)},
		"cr_old":  {Source: src(srcB, "cr_old", "org", nil), LastSeen: now.Add(-keep - time.Second)},
	}
	out := NextArchive(old, nil, nil, now, keep)
	if _, ok := out["cr_edge"]; !ok {
		t.Error("an entry exactly keep old was dropped")
	}
	if _, ok := out["cr_old"]; ok {
		t.Error("an entry older than keep was kept")
	}
}
