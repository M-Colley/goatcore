package registry

import (
	"context"
	"errors"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"
)

// Fixture values are neutral: Zenoh IDs are made-up hex, sites and peerings
// are generic names, owners use example.org.
const (
	zidA   = "3c9a51e0d2b7f4a6c18e05d9b3a7f2e1"
	zidB   = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
	siteA  = "site-a"
	siteB  = "site-b"
	ourRtr = "0f0e0d0c0b0a09080706050403020100"
	feeder = "peer-feeder"
	t0ms   = int64(1_794_575_921_000)
)

type fakeClock struct{ t time.Time }

func (c *fakeClock) now() time.Time { return c.t }

func testPolicy(c *fakeClock) PeerProbationPolicy {
	return PeerProbationPolicy{ClosePeriod: 10 * time.Minute, CureWindow: 7 * 24 * time.Hour,
		ReminderInterval: 48 * time.Hour, Now: c.now}
}

func atFault(zid string, offset float64, lastMs int64, owner string) PeerFaultRow {
	return PeerFaultRow{ZID: zid, Kind: "CLOCK_AHEAD", OffsetSeconds: offset, FirstSeenUnixMs: t0ms,
		LastSeenUnixMs: lastMs, ObservedBy: ourRtr, AttributionName: "sensor-1", AttributionOwner: owner,
		Grade: PeerGradeAtFault, LimitSeconds: 0.5}
}

func reading(site string, ts int64, verdict string, rows ...PeerFaultRow) PeerReading {
	return PeerReading{Site: site, TsUnixMs: ts, Verdict: verdict, LocalClock: "synced", ObservedBy: ourRtr, Peers: rows}
}

func mustReconcile(t *testing.T, r *Registry, rd PeerReading, pol PeerProbationPolicy) PeerReconcileResult {
	t.Helper()
	res, err := r.ReconcilePeerReading(context.Background(), rd, feeder, pol)
	if err != nil {
		t.Fatalf("reconcile: %v", err)
	}
	return res
}

func onlyEntry(t *testing.T, r *Registry) *PeerProbation {
	t.Helper()
	all, err := r.ListPeerProbation(context.Background(), false)
	if err != nil || len(all) != 1 {
		t.Fatalf("want exactly one peer entry, got %d (%v)", len(all), err)
	}
	return all[0]
}

func eventNames(t *testing.T, r *Registry, id string) []string {
	t.Helper()
	ev, err := r.PeerProbationEvents(context.Background(), id)
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, e := range ev {
		out = append(out, e.Event)
	}
	return out
}

func changeEvents(res PeerReconcileResult) []string {
	var out []string
	for _, c := range res.Changes {
		out = append(out, c.Event)
	}
	return out
}

// 1. One entry per (subject, fault kind), opened from a fault reading, with the
// peer fields and a cure-by from the per-kind policy.
func TestPeerReadingOpensOneEntryWithItsFields(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	res := mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17.2, t0ms+900, "owner@example.org")), pol)
	if got := strings.Join(changeEvents(res), ","); got != "opened,first_notice_drafted" {
		t.Fatalf("changes = %s", got)
	}
	e := onlyEntry(t, r)
	if e.Kind != ProbationKindPeer || e.Ref != "peer/clock_ahead/"+zidA || e.Disposition != ProbationOpen || e.HeldBy != feeder {
		t.Fatalf("common fields: %+v", e.Probation)
	}
	p := e.Peer
	if p.FaultKind != PeerFaultClockAhead || p.Subject != zidA || p.SubjectKind != PeerSubjectZID || p.Site != siteA ||
		p.ObservedBy != ourRtr || p.MeasuredValue != 17.2 || p.LimitValue != 0.5 || p.FirstSeenMs != t0ms ||
		p.LastSeenMs != t0ms+900 || p.AttributionName != "sensor-1" || p.AttributionOwner != "owner@example.org" {
		t.Fatalf("peer fields: %+v", p)
	}
	if want := clk.t.Add(7 * 24 * time.Hour).Unix(); e.CureBy != want {
		t.Fatalf("cure_by = %d, want %d (policy default)", e.CureBy, want)
	}
	if p.NoticeState != NoticeFirstDrafted || !strings.Contains(p.NoticeDraft, "17.2 seconds") {
		t.Fatalf("first notice not drafted: %q %q", p.NoticeState, p.NoticeDraft)
	}
	// The entry is site-local (schema version 29): its own ppr- id, no row
	// in the replicated probation table.
	if !strings.HasPrefix(e.ID, "ppr-") {
		t.Fatalf("peer entry id = %q, want a ppr- id", e.ID)
	}
	var replicated int
	if err := r.db.GetContext(context.Background(), &replicated, `SELECT count(*) FROM probation`); err != nil || replicated != 0 {
		t.Fatalf("replicated probation rows = %d (%v), want 0", replicated, err)
	}
	// The identity list sees the same entry: one probation list (ADR 1232 D8).
	open, err := r.ListProbation(context.Background(), true)
	if err != nil || len(open) != 1 || open[0].ID != e.ID {
		t.Fatalf("probation list: %d %v", len(open), err)
	}
	// A second subject is a second entry.
	mustReconcile(t, r, reading(siteA, t0ms+2000, PeerVerdictAtFault,
		atFault(zidA, 17.2, t0ms+900, "owner@example.org"), atFault(zidB, 3, t0ms+1900, "")), pol)
	if all, _ := r.ListPeerProbation(context.Background(), true); len(all) != 2 {
		t.Fatalf("two subjects: %d entries", len(all))
	}
}

// 2. Updates last seen and the measured value; the same reading twice changes
// nothing; an older reading changes nothing.
func TestPeerReadingUpdatesAndIsIdempotent(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	rd := reading(siteA, t0ms+31000, PeerVerdictAtFault, atFault(zidA, 18.5, t0ms+30500, ""))
	res := mustReconcile(t, r, rd, pol)
	if res.Updated != 1 {
		t.Fatalf("update: %+v", res)
	}
	before := onlyEntry(t, r)
	if before.Peer.MeasuredValue != 18.5 || before.Peer.LastSeenMs != t0ms+30500 || before.Peer.LastReadingMs != t0ms+31000 {
		t.Fatalf("after update: %+v", before.Peer)
	}
	evBefore := eventNames(t, r, before.ID)

	clk.t = clk.t.Add(time.Minute)
	res = mustReconcile(t, r, rd, pol)
	if res.Updated != 0 || len(res.Changes) != 0 {
		t.Fatalf("same reading twice changed something: %+v", res)
	}
	older := reading(siteA, t0ms+5000, PeerVerdictAtFault, atFault(zidA, 99, t0ms+4000, ""))
	if res := mustReconcile(t, r, older, pol); res.Updated != 0 || len(res.Changes) != 0 {
		t.Fatalf("older reading changed something: %+v", res)
	}
	after := onlyEntry(t, r)
	if after.Peer != before.Peer || after.Probation.CureBy != before.Probation.CureBy || after.Label != before.Label {
		t.Fatalf("entry changed:\nbefore %+v\nafter  %+v", before.Peer, after.Peer)
	}
	if got := eventNames(t, r, after.ID); strings.Join(got, ",") != strings.Join(evBefore, ",") {
		t.Fatalf("history changed: %v -> %v", evBefore, got)
	}
}

// 2. A reading that grades our own clock suspect, an unmeasured reading, an
// unsynchronized local clock and a candidate row open nothing and close
// nothing.
func TestPeerReadingWithoutEvidenceOpensAndClosesNothing(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	suspect := atFault(zidA, 17, t0ms, "")
	suspect.Grade = PeerGradeLocalSuspect
	for _, rd := range []PeerReading{
		reading(siteA, t0ms, PeerVerdictLocalSuspect, suspect),
		reading(siteA, t0ms, PeerVerdictUnmeasured, PeerFaultRow{ZID: zidA, Kind: "CLOCK_AHEAD", Grade: PeerGradeUnmeasured}),
		{Site: siteA, TsUnixMs: t0ms, Verdict: PeerVerdictAtFault, LocalClock: "unsynced", Peers: []PeerFaultRow{atFault(zidA, 17, t0ms, "")}},
		reading(siteA, t0ms, PeerVerdictAtFault, PeerFaultRow{ZID: zidA, Kind: "CLOCK_AHEAD", OffsetSeconds: 17, Grade: PeerGradeCandidate}),
		reading(siteA, t0ms, "some_future_verdict", atFault(zidA, 17, t0ms, "")),
	} {
		res := mustReconcile(t, r, rd, pol)
		if len(res.Changes) != 0 {
			t.Fatalf("reading %+v opened something: %+v", rd, res)
		}
	}
	if all, _ := r.ListPeerProbation(context.Background(), false); len(all) != 0 {
		t.Fatalf("entries opened without evidence: %d", len(all))
	}

	// With an open entry, no-evidence readings far past the close period do
	// not close it, and do not start its clean time.
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	for i, rd := range []PeerReading{
		reading(siteA, t0ms+20*60_000, PeerVerdictLocalSuspect),
		reading(siteA, t0ms+40*60_000, PeerVerdictUnmeasured),
		reading(siteA, t0ms+60*60_000, PeerVerdictClean, PeerFaultRow{ZID: zidA, Kind: "CLOCK_AHEAD", Grade: PeerGradeCandidate}),
	} {
		mustReconcile(t, r, rd, pol)
		e := onlyEntry(t, r)
		if e.Disposition != ProbationOpen || e.Peer.CleanSinceMs != 0 {
			t.Fatalf("no-evidence reading %d touched the entry: disposition=%s clean_since=%d", i, e.Disposition, e.Peer.CleanSinceMs)
		}
	}
}

// 2. Records clean time, closes as cured after the close period, and not
// before; a clean reading from another site does not count.
func TestPeerEntryClosesAfterTheClosePeriodClean(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)

	// Another site reads clean: no clean time for an entry site A measured.
	mustReconcile(t, r, reading(siteB, t0ms+60_000, PeerVerdictClean), pol)
	mustReconcile(t, r, reading(siteB, t0ms+60*60_000, PeerVerdictClean), pol)
	if e := onlyEntry(t, r); e.Peer.CleanSinceMs != 0 || e.Disposition != ProbationOpen {
		t.Fatalf("another site's clean reading counted: %+v", e.Peer)
	}

	quiet := atFault(zidA, 17, t0ms+900, "")
	quiet.Grade = PeerGradeQuiet
	start := t0ms + 2*60_000
	mustReconcile(t, r, reading(siteA, start, PeerVerdictRecovering, quiet), pol)
	if e := onlyEntry(t, r); e.Peer.CleanSinceMs != start {
		t.Fatalf("clean_since = %d, want %d", e.Peer.CleanSinceMs, start)
	}
	// Absent from a clean reading: still clean, not yet the close period.
	mustReconcile(t, r, reading(siteA, start+9*60_000, PeerVerdictClean), pol)
	if e := onlyEntry(t, r); e.Disposition != ProbationOpen || e.Peer.CleanSinceMs != start {
		t.Fatalf("closed early or lost clean time: %s %d", e.Disposition, e.Peer.CleanSinceMs)
	}
	clk.t = clk.t.Add(15 * time.Minute)
	res := mustReconcile(t, r, reading(siteA, start+10*60_000, PeerVerdictClean), pol)
	if got := strings.Join(changeEvents(res), ","); got != "cured" {
		t.Fatalf("changes = %s, want cured", got)
	}
	e := onlyEntry(t, r)
	if e.Disposition != ProbationCured || e.DecidedAt == nil || e.DecidedBy != feeder {
		t.Fatalf("not cured: %+v", e.Probation)
	}
	// Idempotent once closed.
	if res := mustReconcile(t, r, reading(siteA, start+10*60_000, PeerVerdictClean), pol); len(res.Changes) != 0 {
		t.Fatalf("closed entry changed again: %+v", res)
	}
}

// 2. A fault that returns reopens the same entry with its history.
func TestPeerFaultThatReturnsReopensTheSameEntry(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "owner@example.org")), pol)
	first := onlyEntry(t, r)
	if _, err := r.ApprovePeerFirstNotice(context.Background(), first.ID, "op-1", pol); err != nil {
		t.Fatal(err)
	}
	mustReconcile(t, r, reading(siteA, t0ms+60_000, PeerVerdictClean), pol)
	clk.t = clk.t.Add(time.Hour)
	mustReconcile(t, r, reading(siteA, t0ms+11*60_000, PeerVerdictClean), pol)
	if e := onlyEntry(t, r); e.Disposition != ProbationCured {
		t.Fatalf("not cured: %s", e.Disposition)
	}
	// A reading from before the close does not reopen it.
	if res := mustReconcile(t, r, reading(siteA, t0ms+5*60_000, PeerVerdictAtFault, atFault(zidA, 20, t0ms+5*60_000, "")), pol); len(res.Changes) != 0 {
		t.Fatalf("stale reading reopened: %+v", res)
	}
	clk.t = clk.t.Add(24 * time.Hour)
	back := t0ms + 25*60*60_000
	res := mustReconcile(t, r, reading(siteA, back, PeerVerdictAtFault, atFault(zidA, 21, back-100, "")), pol)
	if got := strings.Join(changeEvents(res), ","); got != "reopened,first_notice_drafted" {
		t.Fatalf("changes = %s", got)
	}
	e := onlyEntry(t, r)
	if e.ID != first.ID || e.Disposition != ProbationOpen || e.DecidedAt != nil || e.Peer.Episodes != 2 ||
		e.Peer.MeasuredValue != 21 || e.Peer.FirstSeenMs != t0ms || e.Peer.CleanSinceMs != 0 {
		t.Fatalf("reopened entry: %+v %+v", e.Probation, e.Peer)
	}
	if want := clk.t.Add(7 * 24 * time.Hour).Unix(); e.CureBy != want {
		t.Fatalf("reopen cure_by = %d, want %d", e.CureBy, want)
	}
	// The approval belonged to the first episode: a reopen needs a new one.
	if e.Peer.NoticeState != NoticeFirstDrafted || e.Peer.NoticeApprovedBy != "" {
		t.Fatalf("notice state after reopen: %+v", e.Peer)
	}
	if got := strings.Join(eventNames(t, r, e.ID), ","); got != "opened,first_notice_drafted,first_notice_approved,cured,reopened,first_notice_drafted" {
		t.Fatalf("history = %s", got)
	}
}

// 1. A reading beside a per-partner edge router names the peering as the
// subject; the peering closes when it reads clean.
func TestPeeringReadingTracksThePeering(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	deep := atFault(zidB, 17, t0ms+800, "")
	deep.AttributionName, deep.AttributionOwner = "", "partner-contact@example.org"
	rd := reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 12, t0ms+900, ""), deep)
	rd.Peering = "partner-one"
	mustReconcile(t, r, rd, pol)
	e := onlyEntry(t, r)
	if e.Peer.Subject != "partner-one" || e.Peer.SubjectKind != PeerSubjectPeering || e.Peer.MeasuredValue != 17 ||
		e.Ref != "peer/clock_ahead/partner-one" || e.Peer.AttributionOwner != "partner-contact@example.org" || e.Label != "partner-one" {
		t.Fatalf("peering entry: %+v %+v", e.Probation, e.Peer)
	}
	clean := reading(siteA, t0ms+60_000, PeerVerdictClean)
	clean.Peering = "partner-one"
	mustReconcile(t, r, clean, pol)
	clean.TsUnixMs = t0ms + 11*60_000
	mustReconcile(t, r, clean, pol)
	if e := onlyEntry(t, r); e.Disposition != ProbationCured {
		t.Fatalf("peering not cured: %s", e.Disposition)
	}
}

// 3. Past the deadline the entry is flagged escalated, once; an operator
// override moves the deadline and clears the flag.
func TestPeerEntryEscalatesAtTheDeadline(t *testing.T) {
	r := openProbReg(t)
	ctx := context.Background()
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	if ch, err := r.EscalatePeerProbation(ctx, feeder, pol); err != nil || len(ch) != 0 {
		t.Fatalf("escalated before the deadline: %v %v", ch, err)
	}
	clk.t = clk.t.Add(8 * 24 * time.Hour)
	ch, err := r.EscalatePeerProbation(ctx, feeder, pol)
	if err != nil || len(ch) != 1 || ch[0].Event != "escalated" {
		t.Fatalf("escalation: %v %v", ch, err)
	}
	e := onlyEntry(t, r)
	if e.Peer.EscalatedAt != clk.t.Unix() || e.Disposition != ProbationOpen {
		t.Fatalf("escalated entry: %+v", e.Peer)
	}
	if ch, _ := r.EscalatePeerProbation(ctx, feeder, pol); len(ch) != 0 {
		t.Fatalf("escalated twice: %v", ch)
	}
	newDeadline := clk.t.Add(3 * 24 * time.Hour).Unix()
	got, err := r.OverridePeerCureBy(ctx, e.ID, newDeadline, "op-1", "owner asked for three days", pol)
	if err != nil || got.CureBy != newDeadline || !got.Peer.CureByOverridden || got.Peer.EscalatedAt != 0 {
		t.Fatalf("override: %+v %v", got, err)
	}
	// The reconcile runs the sweep too.
	clk.t = clk.t.Add(4 * 24 * time.Hour)
	res := mustReconcile(t, r, reading(siteA, t0ms+2000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+1900, "")), pol)
	if got := strings.Join(changeEvents(res), ","); got != "escalated" {
		t.Fatalf("reconcile sweep changes = %s", got)
	}
}

// 3. Nothing disconnects a peer. The peer entry code calls no revoke, block,
// remove or mesh path, and the identity kind's decide (whose purge points at
// the revoke path) refuses a peer entry, as does a manual hold.
func TestPeerEntryNeverDisconnectsAPeer(t *testing.T) {
	forbidden := regexp.MustCompile(`(?i)revoke|\bblock|remove|netbird|\bnb\.|aclRender|zenoh\.|DeleteVendor|purge\(|DisablePeer|DeletePeer`)
	for _, f := range []string{"probation_peer.go", "probation_peer_notice.go", "../api/access_probation_peer.go"} {
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		for i, line := range strings.Split(string(b), "\n") {
			code := line
			if j := strings.Index(code, "//"); j >= 0 {
				code = code[:j] // comments may name what the code never does
			}
			if m := forbidden.FindString(code); m != "" {
				t.Errorf("%s:%d calls %q: %s", f, i+1, m, strings.TrimSpace(line))
			}
		}
	}

	r := openProbReg(t)
	ctx := context.Background()
	pol := testPolicy(&fakeClock{t: time.UnixMilli(t0ms)})
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	e := onlyEntry(t, r)
	for _, disp := range []string{ProbationPurged, ProbationRepaired} {
		if err := r.DecideProbation(ctx, e.ID, disp, "op-1", ""); !errors.Is(err, ErrProbationPeerManual) {
			t.Fatalf("decide %s on a peer entry: want ErrProbationPeerManual, got %v", disp, err)
		}
	}
	if err := r.HoldProbation(ctx, &Probation{Ref: "peer/clock_ahead/" + zidB, Kind: ProbationKindPeer, HeldBy: "op-1"}); !errors.Is(err, ErrProbationPeerManual) {
		t.Fatalf("manual hold of kind peer: want ErrProbationPeerManual, got %v", err)
	}
	if got := onlyEntry(t, r); got.Disposition != ProbationOpen {
		t.Fatalf("decide changed a peer entry: %s", got.Disposition)
	}
}

// 4. The notice state machine: the first notice cannot be recorded as sent
// without an operator's approval; reminders and the closing notice need none.
func TestPeerNoticeStateMachine(t *testing.T) {
	r := openProbReg(t)
	ctx := context.Background()
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)

	// No owner known: nothing drafted, nothing to approve or send.
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	e := onlyEntry(t, r)
	if e.Peer.NoticeState != NoticeNone {
		t.Fatalf("drafted without an owner: %s", e.Peer.NoticeState)
	}
	if err := r.MarkPeerFirstNoticeSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeNotApproved) {
		t.Fatalf("send with no draft: want ErrPeerNoticeNotApproved, got %v", err)
	}
	if _, err := r.ApprovePeerFirstNotice(ctx, e.ID, "op-1", pol); !errors.Is(err, ErrPeerNoticeState) {
		t.Fatalf("approve with no draft: want ErrPeerNoticeState, got %v", err)
	}

	// The owner becomes known: drafted.
	mustReconcile(t, r, reading(siteA, t0ms+2000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+1900, "owner@example.org")), pol)
	if e = onlyEntry(t, r); e.Peer.NoticeState != NoticeFirstDrafted {
		t.Fatalf("not drafted: %s", e.Peer.NoticeState)
	}
	if err := r.MarkPeerFirstNoticeSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeNotApproved) {
		t.Fatalf("send a drafted, unapproved notice: want ErrPeerNoticeNotApproved, got %v", err)
	}
	if _, err := r.ApprovePeerFirstNotice(ctx, e.ID, "op-1", pol); err != nil {
		t.Fatal(err)
	}
	// The attribution changes after approval: redrafted, approval dropped.
	mustReconcile(t, r, reading(siteA, t0ms+3000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+2900, "other-owner@example.org")), pol)
	if e = onlyEntry(t, r); e.Peer.NoticeState != NoticeFirstDrafted || e.Peer.NoticeApprovedBy != "" {
		t.Fatalf("approval survived an attribution change: %+v", e.Peer)
	}
	if err := r.MarkPeerFirstNoticeSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeNotApproved) {
		t.Fatalf("send after redraft: want ErrPeerNoticeNotApproved, got %v", err)
	}
	if _, err := r.ApprovePeerFirstNotice(ctx, e.ID, "op-1", pol); err != nil {
		t.Fatal(err)
	}
	if err := r.MarkPeerFirstNoticeSent(ctx, e.ID, "sender", pol); err != nil {
		t.Fatalf("send an approved notice: %v", err)
	}
	if err := r.MarkPeerClosingNoticeSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeState) {
		t.Fatalf("closing notice while open: want ErrPeerNoticeState, got %v", err)
	}
	if err := r.MarkPeerReminderSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeNotDue) {
		t.Fatalf("reminder at once: want ErrPeerNoticeNotDue, got %v", err)
	}
	due, err := r.PeerNoticesDue(ctx, pol)
	if err != nil || len(due) != 0 {
		t.Fatalf("due right after the first notice: %v %v", due, err)
	}
	clk.t = clk.t.Add(49 * time.Hour)
	if due, _ := r.PeerNoticesDue(ctx, pol); len(due) != 1 || due[0].Notice != NoticeKindReminder {
		t.Fatalf("due after the interval: %v", due)
	}
	for i := 0; i < 2; i++ {
		if err := r.MarkPeerReminderSent(ctx, e.ID, "sender", pol); err != nil {
			t.Fatalf("reminder %d: %v", i+1, err)
		}
		clk.t = clk.t.Add(49 * time.Hour)
	}
	if e = onlyEntry(t, r); e.Peer.NoticeState != NoticeReminderSent || e.Peer.RemindersSent != 2 {
		t.Fatalf("after reminders: %+v", e.Peer)
	}
	// Cured: the closing notice is due and needs no approval.
	mustReconcile(t, r, reading(siteA, t0ms+60_000, PeerVerdictClean), pol)
	mustReconcile(t, r, reading(siteA, t0ms+11*60_000, PeerVerdictClean), pol)
	if due, _ := r.PeerNoticesDue(ctx, pol); len(due) != 1 || due[0].Notice != NoticeKindClosing {
		t.Fatalf("closing notice not due: %v", due)
	}
	if err := r.MarkPeerReminderSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerEntryNotOpen) {
		t.Fatalf("reminder on a closed entry: want ErrPeerEntryNotOpen, got %v", err)
	}
	if err := r.MarkPeerClosingNoticeSent(ctx, e.ID, "sender", pol); err != nil {
		t.Fatalf("closing notice: %v", err)
	}
	if err := r.MarkPeerClosingNoticeSent(ctx, e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeState) {
		t.Fatalf("closing notice twice: want ErrPeerNoticeState, got %v", err)
	}
	if got := strings.Join(eventNames(t, r, e.ID), ","); got !=
		"opened,first_notice_drafted,first_notice_approved,first_notice_redrafted,first_notice_approved,first_notice_sent,reminder_sent,reminder_sent,cured,closing_notice_sent" {
		t.Fatalf("history = %s", got)
	}
}

// 4. An owner never told gets no closing notice.
func TestPeerClosingNoticeOnlyAfterANoticeWasSent(t *testing.T) {
	r := openProbReg(t)
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "owner@example.org")), pol)
	mustReconcile(t, r, reading(siteA, t0ms+60_000, PeerVerdictClean), pol)
	mustReconcile(t, r, reading(siteA, t0ms+11*60_000, PeerVerdictClean), pol)
	e := onlyEntry(t, r)
	if err := r.MarkPeerClosingNoticeSent(context.Background(), e.ID, "sender", pol); !errors.Is(err, ErrPeerNoticeState) {
		t.Fatalf("closing notice to an owner never told: want ErrPeerNoticeState, got %v", err)
	}
	if due, _ := r.PeerNoticesDue(context.Background(), pol); len(due) != 0 {
		t.Fatalf("due: %v", due)
	}
}

// 4. The notice texts for the clock fault state what was measured, the limit,
// the fix and how to read the verdict.
func TestPeerNoticeTemplates(t *testing.T) {
	e := &PeerProbation{Probation: Probation{CureBy: time.Date(2026, 11, 21, 0, 0, 0, 0, time.UTC).Unix()},
		Peer: PeerDetail{FaultKind: PeerFaultClockAhead, Subject: zidA, SubjectKind: PeerSubjectZID,
			AttributionName: "sensor-1", MeasuredValue: 17.24, LimitValue: 0.5, LastSeenMs: t0ms}}
	first, err := RenderPeerNotice(e, NoticeKindFirst)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"sensor-1", zidA, "17.2 seconds ahead", "at most 0.5 seconds ahead",
		"repair time synchronization", "`goat health`", "2026-11-21", "Nothing is disconnected automatically", "2026-11-13 13:18 UTC"} {
		if !strings.Contains(first.Body, want) {
			t.Errorf("first notice lacks %q:\n%s", want, first.Body)
		}
	}
	if first.Subject != "Clock fault on sensor-1" {
		t.Errorf("first subject = %q", first.Subject)
	}
	rem, _ := RenderPeerNotice(e, NoticeKindReminder)
	if !strings.Contains(rem.Body, "still present") || !strings.Contains(rem.Body, "`goat health`") || !strings.HasPrefix(rem.Subject, "Reminder:") {
		t.Errorf("reminder:\n%s\n%s", rem.Subject, rem.Body)
	}
	cl, _ := RenderPeerNotice(e, NoticeKindClosing)
	if !strings.Contains(cl.Body, "is closed") || !strings.HasPrefix(cl.Subject, "Resolved:") {
		t.Errorf("closing:\n%s\n%s", cl.Subject, cl.Body)
	}
	e.Peer.SubjectKind, e.Peer.Subject = PeerSubjectPeering, "partner-one"
	if p, _ := RenderPeerNotice(e, NoticeKindFirst); !strings.Contains(p.Body, `peering "partner-one"`) {
		t.Errorf("peering notice:\n%s", p.Body)
	}
	e.Peer.FaultKind = "some_other_fault"
	if _, err := RenderPeerNotice(e, NoticeKindFirst); err == nil {
		t.Error("rendered a notice for a fault kind with no template")
	}
}

// 5. Close by hand needs a reason; a fault read afterwards reopens the entry.
func TestPeerCloseByHand(t *testing.T) {
	r := openProbReg(t)
	ctx := context.Background()
	clk := &fakeClock{t: time.UnixMilli(t0ms)}
	pol := testPolicy(clk)
	mustReconcile(t, r, reading(siteA, t0ms+1000, PeerVerdictAtFault, atFault(zidA, 17, t0ms+900, "")), pol)
	e := onlyEntry(t, r)
	if _, err := r.ClosePeerByHand(ctx, e.ID, "op-1", "  ", pol); err == nil {
		t.Fatal("closed without a reason")
	}
	clk.t = clk.t.Add(time.Minute)
	got, err := r.ClosePeerByHand(ctx, e.ID, "op-1", "machine retired by its owner", pol)
	if err != nil || got.Disposition != ProbationClosed || got.Note != "machine retired by its owner" || got.DecidedBy != "op-1" {
		t.Fatalf("close: %+v %v", got, err)
	}
	if _, err := r.ClosePeerByHand(ctx, e.ID, "op-1", "again", pol); !errors.Is(err, ErrPeerEntryNotOpen) {
		t.Fatalf("close twice: want ErrPeerEntryNotOpen, got %v", err)
	}
	if _, err := r.OverridePeerCureBy(ctx, e.ID, clk.t.Unix()+3600, "op-1", "x", pol); !errors.Is(err, ErrPeerEntryNotOpen) {
		t.Fatalf("override on a closed entry: want ErrPeerEntryNotOpen, got %v", err)
	}
	later := clk.t.Add(time.Minute).UnixMilli()
	res := mustReconcile(t, r, reading(siteA, later, PeerVerdictAtFault, atFault(zidA, 17, later-10, "")), pol)
	if got := strings.Join(changeEvents(res), ","); got != "reopened" {
		t.Fatalf("changes = %s", got)
	}
}

// Both peer tables are local tables: in no replication set
// (peer-fault-handling.md "Where an entry lives").
func TestPeerProbationTablesAreSiteLocal(t *testing.T) {
	for _, tbl := range []string{"probation_peer", "probation_peer_events"} {
		local, replicated := false, false
		for _, l := range LocalTables {
			local = local || l == tbl
		}
		for _, rt := range ReplicatedTables {
			replicated = replicated || rt == tbl
		}
		if !local || replicated {
			t.Fatalf("%s: local=%v replicated=%v, want local only", tbl, local, replicated)
		}
	}
}
