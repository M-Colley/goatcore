package registry

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"math"
	"sort"
	"strings"
	"time"

	"github.com/jmoiron/sqlx"
)

// probation_peer.go is the store for probation entries of kind `peer` (ADR 1232
// stages 4 and 5, docs/design/peer-fault-handling.md). One entry per (fault
// kind, subject), where the subject is the faulty peer's Zenoh ID or, for a
// reading taken beside a per-partner edge router, the peering name.
//
// Entries are opened, updated, closed and reopened from the readings of the
// peer-health reader (PeerFaultDetailV1 on ops/peer/health/<site>), through
// ReconcilePeerReading. An entry is site-local (schema version 29,
// peer-fault-handling.md "Where an entry lives"): probation_peer holds the
// common probation fields and what a peer fault adds, under an id of its own,
// and probation_peer_events its history. Neither table is replicated, and the
// replicated probation table never holds a peer entry.
//
// What this store never does: disconnect, block, revoke or remove a peer.
// The deadline flags an entry escalated; disconnecting is an operator decision
// made elsewhere (ADR 1232 D5). It sends nothing either: the notice state
// records what a sender did, and the first notice cannot be recorded as sent
// until an operator approved it (ADR 1232 D4).

// Peer fault kinds. The reader's PeerFaultKindV1 CLOCK_AHEAD maps to
// PeerFaultClockAhead.
const PeerFaultClockAhead = "clock_ahead"

// Peer entry subject kinds.
const (
	PeerSubjectZID     = "zid"
	PeerSubjectPeering = "peering"
)

// Peer entry dispositions, in addition to ProbationOpen. The identity kind's
// repaired / purged exits do not apply to a peer: a peer is never purged.
const (
	ProbationCured  = "cured"  // the measurement read clean for the close period
	ProbationClosed = "closed" // an operator closed it by hand, with a reason
)

// Reader grades (PeerFaultV1.grade) and verdicts (PeerFaultDetailV1.verdict).
const (
	PeerGradeAtFault      = "peer_at_fault"
	PeerGradeLocalSuspect = "local_clock_suspect"
	PeerGradeQuiet        = "quiet"
	PeerGradeCleared      = "cleared"
	PeerGradeUnmeasured   = "unmeasured"
	// PeerGradeCandidate is not emitted by the reader today. A row so graded,
	// like any grade this store does not know, is no evidence either way.
	PeerGradeCandidate = "candidate"

	PeerVerdictAtFault      = "peer_at_fault"
	PeerVerdictLocalSuspect = "local_clock_suspect"
	PeerVerdictRecovering   = "recovering"
	PeerVerdictClean        = "clean"
	PeerVerdictUnmeasured   = "unmeasured"
)

// Notice states, in order. reminder_sent repeats; reminders_sent counts it.
const (
	NoticeNone          = "none"
	NoticeFirstDrafted  = "first_notice_drafted"
	NoticeFirstApproved = "first_notice_approved"
	NoticeFirstSent     = "first_notice_sent"
	NoticeReminderSent  = "reminder_sent"
	NoticeClosingSent   = "closing_notice_sent"
)

// Peer entry errors.
var (
	// ErrPeerNoticeNotApproved refuses recording the first notice as sent
	// before an operator approved it.
	ErrPeerNoticeNotApproved = errors.New("the first notice has not been approved by an operator")
	// ErrPeerNoticeState refuses a notice transition the state machine does
	// not allow from the entry's current state.
	ErrPeerNoticeState = errors.New("notice transition not allowed from the entry's current state")
	// ErrPeerNoticeNotDue refuses a reminder before the reminder interval has
	// passed since the last notice.
	ErrPeerNoticeNotDue = errors.New("no reminder is due yet")
	// ErrPeerEntryNotOpen refuses an operator action on a closed entry.
	ErrPeerEntryNotOpen = errors.New("peer probation entry is not open")
	// ErrProbationPeerManual refuses holding or deciding a peer entry through
	// the identity kind's hold / decide: peer entries are opened by a reading
	// and closed by a clean reading or by hand, never purged.
	ErrProbationPeerManual = errors.New("probation entries of kind peer are opened by a reading and closed by a clean reading or by hand; hold and decide do not apply")
)

// PeerProbationPolicy is the per-kind policy for peer entries.
type PeerProbationPolicy struct {
	// ClosePeriod is how long the subject must read clean, measured in reading
	// time from the first clean reading after the last fault, before the entry
	// closes as cured. The reader clears a peer after 10 minutes clean; the
	// default matches it.
	ClosePeriod time.Duration
	// CureWindow sets cure_by when an entry opens or reopens: the deadline
	// after which the entry is flagged escalated. Operator-overridable per
	// entry (OverridePeerCureBy).
	CureWindow time.Duration
	// ReminderInterval is the least time between two notices to an owner.
	ReminderInterval time.Duration
	// Now is the clock for deadlines and stamps; nil means time.Now.
	Now func() time.Time
}

// Default peer policy values.
const (
	DefaultPeerClosePeriod      = 10 * time.Minute
	DefaultPeerCureWindow       = 7 * 24 * time.Hour
	DefaultPeerReminderInterval = 48 * time.Hour
)

// DefaultPeerProbationPolicy returns the defaults.
func DefaultPeerProbationPolicy() PeerProbationPolicy {
	return PeerProbationPolicy{
		ClosePeriod:      DefaultPeerClosePeriod,
		CureWindow:       DefaultPeerCureWindow,
		ReminderInterval: DefaultPeerReminderInterval,
	}
}

func (p PeerProbationPolicy) withDefaults() PeerProbationPolicy {
	if p.ClosePeriod <= 0 {
		p.ClosePeriod = DefaultPeerClosePeriod
	}
	if p.CureWindow <= 0 {
		p.CureWindow = DefaultPeerCureWindow
	}
	if p.ReminderInterval <= 0 {
		p.ReminderInterval = DefaultPeerReminderInterval
	}
	if p.Now == nil {
		p.Now = time.Now
	}
	return p
}

// PeerFaultRow mirrors the fields of PeerFaultV1 the reconcile reads.
type PeerFaultRow struct {
	ZID                 string
	Kind                string // CLOCK_AHEAD or clock_ahead
	OffsetSeconds       float64
	RejectionsPerMinute float64
	FirstSeenUnixMs     int64
	LastSeenUnixMs      int64
	ObservedBy          string
	AttributionName     string
	AttributionOwner    string
	Grade               string
	LimitSeconds        float64
}

// PeerReading mirrors one site's EnvHealthV1 of domain `peer` and the fields
// of its PeerFaultDetailV1 the reconcile reads.
type PeerReading struct {
	Site       string // EnvHealthV1.scope
	TsUnixMs   int64  // EnvHealthV1.ts_unix_ms
	Verdict    string
	LocalClock string // synced | unsynced | unknown
	ObservedBy string
	Peering    string // set when the reader sits beside one per-partner edge router
	Peers      []PeerFaultRow
}

// PeerDetail is the probation_peer row.
type PeerDetail struct {
	ProbationID      string  `db:"probation_id"       json:"-"`
	FaultKind        string  `db:"fault_kind"         json:"fault_kind"`
	Subject          string  `db:"subject"            json:"subject"`
	SubjectKind      string  `db:"subject_kind"       json:"subject_kind"`
	Site             string  `db:"site"               json:"site"`
	ObservedBy       string  `db:"observed_by"        json:"observed_by"`
	MeasuredValue    float64 `db:"measured_value"     json:"measured_value"`
	LimitValue       float64 `db:"limit_value"        json:"limit_value"`
	FirstSeenMs      int64   `db:"first_seen_ms"      json:"first_seen_ms"`
	LastSeenMs       int64   `db:"last_seen_ms"       json:"last_seen_ms"`
	LastReadingMs    int64   `db:"last_reading_ms"    json:"last_reading_ms"`
	CleanSinceMs     int64   `db:"clean_since_ms"     json:"clean_since_ms"`
	AttributionName  string  `db:"attribution_name"   json:"attribution_name"`
	AttributionOwner string  `db:"attribution_owner"  json:"attribution_owner"`
	Episodes         int64   `db:"episodes"           json:"episodes"`
	CureByOverridden bool    `db:"cure_by_overridden" json:"cure_by_overridden"`
	EscalatedAt      int64   `db:"escalated_at"       json:"escalated_at"`
	NoticeState      string  `db:"notice_state"       json:"notice_state"`
	RemindersSent    int64   `db:"reminders_sent"     json:"reminders_sent"`
	NoticeDraft      string  `db:"notice_draft"       json:"notice_draft"`
	NoticeApprovedBy string  `db:"notice_approved_by" json:"notice_approved_by"`
	NoticeApprovedAt int64   `db:"notice_approved_at" json:"notice_approved_at"`
	LastNoticeAt     int64   `db:"last_notice_at"     json:"last_notice_at"`
}

// PeerProbation is one peer entry: the common probation row and its detail.
type PeerProbation struct {
	Probation
	Peer PeerDetail `json:"peer"`
	// Escalated is true while the entry is open and escalated.
	Escalated bool `json:"escalated"`
}

// PeerEvent is one row of an entry's history.
type PeerEvent struct {
	ID          string `db:"id"           json:"id"`
	ProbationID string `db:"probation_id" json:"probation_id"`
	Seq         int64  `db:"seq"          json:"seq"`
	At          int64  `db:"at"           json:"at"`
	Event       string `db:"event"        json:"event"`
	Actor       string `db:"actor"        json:"actor"`
	Detail      string `db:"detail"       json:"detail"`
}

// PeerChange is one state change a reconcile or sweep made, for the caller to
// audit.
type PeerChange struct {
	ProbationID string `json:"id"`
	Ref         string `json:"ref"`
	Event       string `json:"event"` // opened | reopened | cured | escalated | first_notice_drafted | first_notice_redrafted
	Detail      string `json:"detail,omitempty"`
}

// PeerReconcileResult reports what one reading did.
type PeerReconcileResult struct {
	// Evidence is false when the reading's verdict cannot open or close
	// anything (our own clock suspect, unmeasured, or a verdict this store
	// does not know); SkipReason says why.
	Evidence   bool         `json:"evidence"`
	SkipReason string       `json:"skip_reason,omitempty"`
	Changes    []PeerChange `json:"changes"`
	// Updated counts open entries whose measurement changed.
	Updated int `json:"updated"`
	// IgnoredRows counts rows with a fault kind this store does not know.
	IgnoredRows int `json:"ignored_rows"`
}

func peerRef(kind, subject string) string { return "peer/" + kind + "/" + subject }

// normalizePeerFaultKind maps the reader's enum name to the stored kind; ""
// for a kind this store does not handle.
func normalizePeerFaultKind(k string) string {
	switch strings.ToLower(strings.TrimSpace(k)) {
	case "clock_ahead":
		return PeerFaultClockAhead
	}
	return ""
}

// newPeerEntryID is a peer entry's id: ppr-, apart from the replicated
// probation table's prob- ids.
func newPeerEntryID() (string, error) {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return "ppr-" + hex.EncodeToString(b[:]), nil
}

func newPeerEventID() (string, error) {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return "ppe-" + hex.EncodeToString(b[:]), nil
}

// peerObs is what one reading says about one (kind, subject).
type peerObs struct {
	kind, subject, subjectKind string
	atFault                    bool
	clean                      bool // explicit clean evidence (quiet / cleared, or a clean peering)
	value, limit               float64
	firstMs, lastMs            int64
	name, owner, observedBy    string
}

// readingEvidence reports whether a reading may open or close anything.
func readingEvidence(rd PeerReading) (bool, string) {
	switch rd.LocalClock {
	case "unsynced", "unknown":
		return false, "our router's host clock is " + rd.LocalClock
	}
	switch rd.Verdict {
	case PeerVerdictAtFault, PeerVerdictRecovering, PeerVerdictClean:
		return true, ""
	case PeerVerdictLocalSuspect:
		return false, "the reading grades our own clock as suspect"
	case PeerVerdictUnmeasured:
		return false, "the reading is unmeasured"
	}
	return false, fmt.Sprintf("unknown verdict %q", rd.Verdict)
}

func finite(f float64) bool { return !math.IsNaN(f) && !math.IsInf(f, 0) }

// observations turns a reading into per-subject observations. noEvidence
// holds the subjects the reading names without evidence either way, so the
// absence rule never treats them as clean.
func observations(rd PeerReading) (obs map[string]*peerObs, noEvidence map[string]bool, ignored int) {
	obs = map[string]*peerObs{}
	noEvidence = map[string]bool{}
	key := func(kind, subject string) string { return kind + "\x00" + subject }
	peering := strings.TrimSpace(rd.Peering)
	for _, row := range rd.Peers {
		kind := normalizePeerFaultKind(row.Kind)
		if kind == "" || !finite(row.OffsetSeconds) || !finite(row.LimitSeconds) {
			ignored++
			continue
		}
		subject, subjectKind := strings.ToLower(strings.TrimSpace(row.ZID)), PeerSubjectZID
		if peering != "" {
			subject, subjectKind = peering, PeerSubjectPeering
		}
		if subject == "" {
			ignored++
			continue
		}
		k := key(kind, subject)
		o := obs[k]
		if o == nil {
			o = &peerObs{kind: kind, subject: subject, subjectKind: subjectKind}
			if peering != "" {
				o.name = peering
			}
			obs[k] = o
		}
		switch row.Grade {
		case PeerGradeAtFault:
			if !o.atFault || row.OffsetSeconds > o.value {
				o.value, o.limit = row.OffsetSeconds, row.LimitSeconds
			}
			o.atFault = true
			if o.firstMs == 0 || (row.FirstSeenUnixMs > 0 && row.FirstSeenUnixMs < o.firstMs) {
				o.firstMs = row.FirstSeenUnixMs
			}
			if row.LastSeenUnixMs > o.lastMs {
				o.lastMs = row.LastSeenUnixMs
			}
			if row.ObservedBy != "" {
				o.observedBy = row.ObservedBy
			}
			if peering == "" && row.AttributionName != "" {
				o.name = row.AttributionName
			}
			if row.AttributionOwner != "" {
				o.owner = row.AttributionOwner
			}
		case PeerGradeQuiet, PeerGradeCleared:
			o.clean = true
		default:
			noEvidence[k] = true
		}
	}
	// A peering subject is clean only when no row under it is at fault and no
	// row is without evidence; a peering reading with no rows is clean.
	if peering != "" {
		for _, kind := range []string{PeerFaultClockAhead} {
			k := key(kind, peering)
			if obs[k] == nil {
				obs[k] = &peerObs{kind: kind, subject: peering, subjectKind: PeerSubjectPeering, name: peering}
			}
			o := obs[k]
			o.clean = !o.atFault && !noEvidence[k]
		}
	}
	for k, o := range obs {
		if o.atFault || noEvidence[k] {
			o.clean = false
		}
	}
	return obs, noEvidence, ignored
}

// ReconcilePeerReading applies one site's peer reading to the probation list:
// it opens an entry for a subject graded at fault that has none, updates last
// seen and the measured value on an open entry, records clean time, closes an
// entry as cured when its subject has read clean for the close period, and
// reopens a closed entry with its history when the fault returns. A reading
// whose verdict is our own clock suspect or unmeasured opens nothing and
// closes nothing, and so does a row graded candidate or with a grade this
// store does not know. Clean evidence for an entry counts only from the site
// and router that last measured its fault. Applying the same reading twice
// changes nothing. actor is the authenticated caller, recorded as held_by on a
// new entry and on each history row. The escalation sweep runs in the same
// transaction.
func (r *Registry) ReconcilePeerReading(ctx context.Context, rd PeerReading, actor string, pol PeerProbationPolicy) (PeerReconcileResult, error) {
	pol = pol.withDefaults()
	res := PeerReconcileResult{Changes: []PeerChange{}}
	rd.Site = strings.TrimSpace(rd.Site)
	if rd.Site == "" {
		return res, fmt.Errorf("peer reading: site (scope) is required")
	}
	if rd.TsUnixMs <= 0 {
		return res, fmt.Errorf("peer reading: ts_unix_ms is required")
	}
	if strings.TrimSpace(actor) == "" {
		return res, fmt.Errorf("peer reading: actor is required")
	}
	tx, err := r.beginLocked(ctx)
	if err != nil {
		return res, err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit

	res.Evidence, res.SkipReason = readingEvidence(rd)
	if res.Evidence {
		obs, noEvidence, ignored := observations(rd)
		res.IgnoredRows = ignored
		keys := make([]string, 0, len(obs))
		for k := range obs {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		seen := map[string]bool{}
		for _, k := range keys {
			o := obs[k]
			seen[k] = true
			e, err := loadPeerEntry(ctx, tx, o.kind, o.subject)
			if err != nil {
				return res, err
			}
			switch {
			case o.atFault && e == nil:
				ch, err := openPeerEntry(ctx, tx, rd, o, actor, pol)
				if err != nil {
					return res, err
				}
				res.Changes = append(res.Changes, ch...)
			case o.atFault:
				ch, updated, err := faultOnEntry(ctx, tx, e, rd, o, actor, pol)
				if err != nil {
					return res, err
				}
				res.Changes = append(res.Changes, ch...)
				if updated {
					res.Updated++
				}
			case o.clean && e != nil:
				ch, err := cleanOnEntry(ctx, tx, e, rd, actor, pol)
				if err != nil {
					return res, err
				}
				res.Changes = append(res.Changes, ch...)
			}
		}
		// Absence: an open entry this vantage last measured, whose subject the
		// reading does not name, reads clean. A peering reading speaks only for
		// its peering, which observations() always names.
		if strings.TrimSpace(rd.Peering) == "" {
			open, err := openPeerEntriesAt(ctx, tx, rd.Site, rd.ObservedBy)
			if err != nil {
				return res, err
			}
			for _, e := range open {
				k := e.Peer.FaultKind + "\x00" + e.Peer.Subject
				if seen[k] || noEvidence[k] || e.Peer.SubjectKind != PeerSubjectZID {
					continue
				}
				ch, err := cleanOnEntry(ctx, tx, e, rd, actor, pol)
				if err != nil {
					return res, err
				}
				res.Changes = append(res.Changes, ch...)
			}
		}
	}
	esc, err := escalatePeerTx(ctx, tx, actor, pol.Now())
	if err != nil {
		return res, err
	}
	res.Changes = append(res.Changes, esc...)
	if err := tx.Commit(); err != nil {
		return res, fmt.Errorf("commit peer reconcile: %w", err)
	}
	return res, nil
}

// sameVantage reports whether a reading comes from the site and router that
// last measured an entry's fault.
func sameVantage(e *PeerProbation, rd PeerReading) bool {
	if e.Peer.Site != rd.Site {
		return false
	}
	return e.Peer.ObservedBy == "" || rd.ObservedBy == "" || e.Peer.ObservedBy == rd.ObservedBy
}

func openPeerEntry(ctx context.Context, tx *sqlx.Tx, rd PeerReading, o *peerObs, actor string, pol PeerProbationPolicy) ([]PeerChange, error) {
	id, err := newPeerEntryID()
	if err != nil {
		return nil, fmt.Errorf("peer entry id: %w", err)
	}
	now := pol.Now()
	label := o.name
	if label == "" {
		label = o.subject
	}
	first, last := o.firstMs, o.lastMs
	if first <= 0 {
		first = rd.TsUnixMs
	}
	if last <= 0 {
		last = rd.TsUnixMs
	}
	ref := peerRef(o.kind, o.subject)
	cureBy := now.Add(pol.CureWindow).Unix()
	observedBy := o.observedBy
	if observedBy == "" {
		observedBy = rd.ObservedBy
	}
	if _, err := tx.ExecContext(ctx,
		`INSERT INTO probation_peer (id, ref, label, reason, detected_at, held_at, held_by, cure_by, disposition,
		   decided_at, decided_by, note, fault_kind, subject, subject_kind, site, observed_by,
		   measured_value, limit_value, first_seen_ms, last_seen_ms, last_reading_ms, attribution_name, attribution_owner)
		 VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NULL, '', $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21, $22)`,
		id, ref, label, "peer:"+o.kind, first/1000, now.Unix(), actor, cureBy, ProbationOpen,
		"opened from a peer-health reading", o.kind, o.subject, o.subjectKind, rd.Site, observedBy,
		o.value, o.limit, first, last, rd.TsUnixMs, o.name, o.owner); err != nil {
		return nil, fmt.Errorf("insert probation_peer: %w", err)
	}
	detail := fmt.Sprintf("site=%s value=%g limit=%g", rd.Site, o.value, o.limit)
	if err := addPeerEvent(ctx, tx, id, now, "opened", actor, detail); err != nil {
		return nil, err
	}
	changes := []PeerChange{{ProbationID: id, Ref: ref, Event: "opened", Detail: detail}}
	e, err := loadPeerEntry(ctx, tx, o.kind, o.subject)
	if err != nil {
		return nil, err
	}
	ch, err := maybeDraftFirstNotice(ctx, tx, e, actor, now, false)
	if err != nil {
		return nil, err
	}
	return append(changes, ch...), nil
}

// faultOnEntry applies a fault observation to an existing entry: it reopens a
// closed entry, or updates an open one. updated is true when an open entry's
// stored measurement changed.
func faultOnEntry(ctx context.Context, tx *sqlx.Tx, e *PeerProbation, rd PeerReading, o *peerObs, actor string, pol PeerProbationPolicy) ([]PeerChange, bool, error) {
	if rd.TsUnixMs < e.Peer.LastReadingMs {
		return nil, false, nil // older than what the entry already holds
	}
	now := pol.Now()
	observedBy := o.observedBy
	if observedBy == "" {
		observedBy = rd.ObservedBy
	}
	last := o.lastMs
	if last <= 0 {
		last = rd.TsUnixMs
	}
	if last < e.Peer.LastSeenMs {
		last = e.Peer.LastSeenMs
	}
	name, owner := e.Peer.AttributionName, e.Peer.AttributionOwner
	if o.name != "" {
		name = o.name
	}
	if o.owner != "" {
		owner = o.owner
	}
	label := name
	if label == "" {
		label = e.Peer.Subject
	}

	if e.Disposition != ProbationOpen {
		// A fault that returns reopens the same entry with its history. A
		// reading from before the entry closed does not.
		if e.DecidedAt != nil && rd.TsUnixMs/1000 < *e.DecidedAt {
			return nil, false, nil
		}
		prev := e.Disposition
		if _, err := tx.ExecContext(ctx,
			`UPDATE probation_peer SET disposition = $1, decided_at = NULL, decided_by = '', cure_by = $2, label = $3,
			   note = 'reopened from a peer-health reading'
			 WHERE id = $4`,
			ProbationOpen, now.Add(pol.CureWindow).Unix(), label, e.ID); err != nil {
			return nil, false, fmt.Errorf("reopen peer probation: %w", err)
		}
		if _, err := tx.ExecContext(ctx,
			`UPDATE probation_peer SET site = $1, observed_by = $2, measured_value = $3, limit_value = $4,
			   last_seen_ms = $5, last_reading_ms = $6, clean_since_ms = 0, attribution_name = $7, attribution_owner = $8,
			   episodes = episodes + 1, cure_by_overridden = 0, escalated_at = 0,
			   notice_state = $9, reminders_sent = 0, notice_draft = '', notice_approved_by = '', notice_approved_at = 0,
			   last_notice_at = 0
			 WHERE id = $10`,
			rd.Site, observedBy, o.value, o.limit, last, rd.TsUnixMs, name, owner, NoticeNone, e.ID); err != nil {
			return nil, false, fmt.Errorf("reopen probation_peer: %w", err)
		}
		detail := fmt.Sprintf("was %s; site=%s value=%g limit=%g", prev, rd.Site, o.value, o.limit)
		if err := addPeerEvent(ctx, tx, e.ID, now, "reopened", actor, detail); err != nil {
			return nil, false, err
		}
		changes := []PeerChange{{ProbationID: e.ID, Ref: e.Ref, Event: "reopened", Detail: detail}}
		e2, err := loadPeerEntry(ctx, tx, e.Peer.FaultKind, e.Peer.Subject)
		if err != nil {
			return nil, false, err
		}
		ch, err := maybeDraftFirstNotice(ctx, tx, e2, actor, now, false)
		if err != nil {
			return nil, false, err
		}
		return append(changes, ch...), false, nil
	}

	attributionChanged := name != e.Peer.AttributionName || owner != e.Peer.AttributionOwner
	unchanged := e.Peer.Site == rd.Site && e.Peer.ObservedBy == observedBy &&
		e.Peer.MeasuredValue == o.value && e.Peer.LimitValue == o.limit &&
		e.Peer.LastSeenMs == last && e.Peer.LastReadingMs == rd.TsUnixMs &&
		e.Peer.CleanSinceMs == 0 && !attributionChanged && e.Label == label
	if unchanged {
		return nil, false, nil
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET site = $1, observed_by = $2, measured_value = $3, limit_value = $4,
		   last_seen_ms = $5, last_reading_ms = $6, clean_since_ms = 0, attribution_name = $7, attribution_owner = $8
		 WHERE id = $9`,
		rd.Site, observedBy, o.value, o.limit, last, rd.TsUnixMs, name, owner, e.ID); err != nil {
		return nil, false, fmt.Errorf("update probation_peer: %w", err)
	}
	if label != e.Label {
		if _, err := tx.ExecContext(ctx, `UPDATE probation_peer SET label = $1 WHERE id = $2`, label, e.ID); err != nil {
			return nil, false, fmt.Errorf("update peer probation label: %w", err)
		}
	}
	var changes []PeerChange
	if attributionChanged {
		e2, err := loadPeerEntry(ctx, tx, e.Peer.FaultKind, e.Peer.Subject)
		if err != nil {
			return nil, false, err
		}
		ch, err := maybeDraftFirstNotice(ctx, tx, e2, actor, now, true)
		if err != nil {
			return nil, false, err
		}
		changes = append(changes, ch...)
	}
	return changes, true, nil
}

// cleanOnEntry records clean evidence on an open entry and closes it as cured
// once the subject has read clean for the close period.
func cleanOnEntry(ctx context.Context, tx *sqlx.Tx, e *PeerProbation, rd PeerReading, actor string, pol PeerProbationPolicy) ([]PeerChange, error) {
	if e.Disposition != ProbationOpen || !sameVantage(e, rd) || rd.TsUnixMs <= e.Peer.LastReadingMs {
		return nil, nil
	}
	cleanSince := e.Peer.CleanSinceMs
	if cleanSince == 0 {
		cleanSince = rd.TsUnixMs
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET clean_since_ms = $1, last_reading_ms = $2 WHERE id = $3`,
		cleanSince, rd.TsUnixMs, e.ID); err != nil {
		return nil, fmt.Errorf("record clean time: %w", err)
	}
	if time.Duration(rd.TsUnixMs-cleanSince)*time.Millisecond < pol.ClosePeriod {
		return nil, nil
	}
	now := pol.Now()
	note := fmt.Sprintf("read clean for %s at site %s", pol.ClosePeriod, rd.Site)
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET disposition = $1, decided_at = $2, decided_by = $3, note = $4
		 WHERE id = $5 AND disposition = $6`,
		ProbationCured, now.Unix(), actor, note, e.ID, ProbationOpen); err != nil {
		return nil, fmt.Errorf("close peer probation: %w", err)
	}
	if err := addPeerEvent(ctx, tx, e.ID, now, "cured", actor, note); err != nil {
		return nil, err
	}
	return []PeerChange{{ProbationID: e.ID, Ref: e.Ref, Event: "cured", Detail: note}}, nil
}

// maybeDraftFirstNotice drafts the first notice when an open entry has an
// owner and none is drafted yet. With redraft, an entry whose draft or
// approval predates a change of attribution gets a fresh draft and loses the
// approval: the person approving must see whom the notice names.
func maybeDraftFirstNotice(ctx context.Context, tx *sqlx.Tx, e *PeerProbation, actor string, now time.Time, redraft bool) ([]PeerChange, error) {
	if e == nil || e.Disposition != ProbationOpen || e.Peer.AttributionOwner == "" {
		return nil, nil
	}
	event := "first_notice_drafted"
	switch {
	case e.Peer.NoticeState == NoticeNone:
	case redraft && (e.Peer.NoticeState == NoticeFirstDrafted || e.Peer.NoticeState == NoticeFirstApproved):
		event = "first_notice_redrafted"
	default:
		return nil, nil
	}
	n, err := RenderPeerNotice(e, NoticeKindFirst)
	if err != nil {
		return nil, nil // no template for this fault kind: nothing to draft
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET notice_state = $1, notice_draft = $2, notice_approved_by = '', notice_approved_at = 0
		 WHERE id = $3`,
		NoticeFirstDrafted, n.Subject+"\n\n"+n.Body, e.ID); err != nil {
		return nil, fmt.Errorf("draft first notice: %w", err)
	}
	detail := "owner=" + e.Peer.AttributionOwner
	if err := addPeerEvent(ctx, tx, e.ID, now, event, actor, detail); err != nil {
		return nil, err
	}
	return []PeerChange{{ProbationID: e.ID, Ref: e.Ref, Event: event, Detail: detail}}, nil
}

func escalatePeerTx(ctx context.Context, tx *sqlx.Tx, actor string, now time.Time) ([]PeerChange, error) {
	var due []struct {
		ID     string `db:"id"`
		Ref    string `db:"ref"`
		CureBy int64  `db:"cure_by"`
	}
	if err := tx.SelectContext(ctx, &due,
		`SELECT id, ref, cure_by FROM probation_peer
		 WHERE disposition = $1 AND escalated_at = 0 AND cure_by > 0 AND cure_by < $2
		 ORDER BY id`, ProbationOpen, now.Unix()); err != nil {
		return nil, fmt.Errorf("select peer entries past deadline: %w", err)
	}
	var changes []PeerChange
	for _, d := range due {
		if _, err := tx.ExecContext(ctx, `UPDATE probation_peer SET escalated_at = $1 WHERE id = $2`,
			now.Unix(), d.ID); err != nil {
			return nil, fmt.Errorf("escalate peer entry: %w", err)
		}
		detail := fmt.Sprintf("cure_by %d passed", d.CureBy)
		if err := addPeerEvent(ctx, tx, d.ID, now, "escalated", actor, detail); err != nil {
			return nil, err
		}
		changes = append(changes, PeerChange{ProbationID: d.ID, Ref: d.Ref, Event: "escalated", Detail: detail})
	}
	return changes, nil
}

// EscalatePeerProbation flags every open peer entry whose cure_by has passed
// as escalated, once. It changes nothing else: the peer stays connected.
func (r *Registry) EscalatePeerProbation(ctx context.Context, actor string, pol PeerProbationPolicy) ([]PeerChange, error) {
	pol = pol.withDefaults()
	tx, err := r.beginLocked(ctx)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	ch, err := escalatePeerTx(ctx, tx, actor, pol.Now())
	if err != nil {
		return nil, err
	}
	return ch, tx.Commit()
}

func addPeerEvent(ctx context.Context, tx *sqlx.Tx, probationID string, at time.Time, event, actor, detail string) error {
	id, err := newPeerEventID()
	if err != nil {
		return fmt.Errorf("event id: %w", err)
	}
	if _, err := tx.ExecContext(ctx,
		`INSERT INTO probation_peer_events (id, entry_id, seq, at, event, actor, detail)
		 SELECT $1, $2, COALESCE(MAX(seq), 0) + 1, $3, $4, $5, $6 FROM probation_peer_events WHERE entry_id = $2`,
		id, probationID, at.Unix(), event, actor, detail); err != nil {
		return fmt.Errorf("record peer event: %w", err)
	}
	return nil
}

const peerSelect = `SELECT id AS "p.id", ref AS "p.ref", 'peer' AS "p.kind", label AS "p.label", reason AS "p.reason",
	detected_at AS "p.detected_at", held_at AS "p.held_at", held_by AS "p.held_by", cure_by AS "p.cure_by",
	disposition AS "p.disposition", decided_at AS "p.decided_at", decided_by AS "p.decided_by", note AS "p.note",
	site AS "p.held_site", site AS "p.owner_site",
	id AS probation_id, fault_kind, subject, subject_kind, site, observed_by, measured_value, limit_value,
	first_seen_ms, last_seen_ms, last_reading_ms, clean_since_ms, attribution_name, attribution_owner,
	episodes, cure_by_overridden, escalated_at, notice_state, reminders_sent, notice_draft,
	notice_approved_by, notice_approved_at, last_notice_at
	FROM probation_peer`

type peerRow struct {
	P Probation `db:"p"`
	PeerDetail
}

func (row peerRow) entry(now time.Time) *PeerProbation {
	e := &PeerProbation{Probation: row.P, Peer: row.PeerDetail}
	open := e.Disposition == ProbationOpen
	e.Expired = open && e.CureBy > 0 && e.CureBy < now.Unix()
	e.Escalated = open && e.Peer.EscalatedAt > 0
	return e
}

func loadPeerEntry(ctx context.Context, q sqlx.QueryerContext, kind, subject string) (*PeerProbation, error) {
	var row peerRow
	err := sqlx.GetContext(ctx, q, &row, peerSelect+` WHERE fault_kind = $1 AND subject = $2`, kind, subject)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("load peer entry: %w", err)
	}
	return row.entry(time.Now()), nil
}

func openPeerEntriesAt(ctx context.Context, q sqlx.QueryerContext, site, observedBy string) ([]*PeerProbation, error) {
	var rows []peerRow
	if err := sqlx.SelectContext(ctx, q, &rows, peerSelect+` WHERE disposition = $1 AND site = $2 ORDER BY id`,
		ProbationOpen, site); err != nil {
		return nil, fmt.Errorf("list open peer entries at site: %w", err)
	}
	out := make([]*PeerProbation, 0, len(rows))
	for _, row := range rows {
		e := row.entry(time.Now())
		if sameVantage(e, PeerReading{Site: site, ObservedBy: observedBy}) {
			out = append(out, e)
		}
	}
	return out, nil
}

// GetPeerProbation returns one peer entry by probation id, or ErrNotFound
// (also for an entry of another kind).
func (r *Registry) GetPeerProbation(ctx context.Context, id string) (*PeerProbation, error) {
	var row peerRow
	err := r.reader().GetContext(ctx, &row, peerSelect+` WHERE id = $1`, id)
	if errors.Is(err, sqlErrNoRows()) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return row.entry(time.Now()), nil
}

// ListPeerProbation returns peer entries; openOnly limits it to open ones.
func (r *Registry) ListPeerProbation(ctx context.Context, openOnly bool) ([]*PeerProbation, error) {
	var rows []peerRow
	var err error
	if openOnly {
		err = r.reader().SelectContext(ctx, &rows, peerSelect+` WHERE disposition = $1 ORDER BY held_at DESC, id`, ProbationOpen)
	} else {
		err = r.reader().SelectContext(ctx, &rows, peerSelect+` ORDER BY held_at DESC, id`)
	}
	if err != nil {
		return nil, err
	}
	now := time.Now()
	out := make([]*PeerProbation, 0, len(rows))
	for _, row := range rows {
		out = append(out, row.entry(now))
	}
	return out, nil
}

// PeerProbationEvents returns an entry's history in order.
func (r *Registry) PeerProbationEvents(ctx context.Context, id string) ([]PeerEvent, error) {
	var ev []PeerEvent
	err := r.reader().SelectContext(ctx, &ev,
		`SELECT id, entry_id AS probation_id, seq, at, event, actor, detail FROM probation_peer_events WHERE entry_id = $1 ORDER BY seq`, id)
	return ev, err
}

// lockedPeerEntry starts a locked transaction and loads the peer entry id.
func (r *Registry) lockedPeerEntry(ctx context.Context, id string) (*sqlx.Tx, *PeerProbation, error) {
	tx, err := r.beginLocked(ctx)
	if err != nil {
		return nil, nil, err
	}
	var row peerRow
	err = tx.GetContext(ctx, &row, peerSelect+` WHERE id = $1`, id)
	if errors.Is(err, sql.ErrNoRows) {
		_ = tx.Rollback()
		return nil, nil, ErrNotFound
	}
	if err != nil {
		_ = tx.Rollback()
		return nil, nil, err
	}
	return tx, row.entry(time.Now()), nil
}

// OverridePeerCureBy sets an open peer entry's deadline by hand. A deadline
// moved into the future clears the escalated flag; the next sweep sets it
// again if the new deadline passes.
func (r *Registry) OverridePeerCureBy(ctx context.Context, id string, cureBy int64, actor, reason string, pol PeerProbationPolicy) (*PeerProbation, error) {
	pol = pol.withDefaults()
	if strings.TrimSpace(actor) == "" {
		return nil, fmt.Errorf("actor (operator) is required")
	}
	if cureBy <= 0 {
		return nil, fmt.Errorf("cure_by must be a positive epoch-seconds time")
	}
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition != ProbationOpen {
		return nil, ErrPeerEntryNotOpen
	}
	now := pol.Now()
	if _, err := tx.ExecContext(ctx, `UPDATE probation_peer SET cure_by = $1 WHERE id = $2`, cureBy, id); err != nil {
		return nil, fmt.Errorf("override cure_by: %w", err)
	}
	escalatedAt := e.Peer.EscalatedAt
	if cureBy > now.Unix() {
		escalatedAt = 0
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET cure_by_overridden = 1, escalated_at = $1 WHERE id = $2`, escalatedAt, id); err != nil {
		return nil, fmt.Errorf("override cure_by: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "cure_by_overridden", actor,
		fmt.Sprintf("from %d to %d: %s", e.CureBy, cureBy, reason)); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return r.GetPeerProbation(ctx, id)
}

// ClosePeerByHand closes an open peer entry with the operator's reason. It
// changes nothing on the peer. A fault read again later reopens the entry.
func (r *Registry) ClosePeerByHand(ctx context.Context, id, actor, reason string, pol PeerProbationPolicy) (*PeerProbation, error) {
	pol = pol.withDefaults()
	if strings.TrimSpace(actor) == "" {
		return nil, fmt.Errorf("actor (operator) is required")
	}
	if strings.TrimSpace(reason) == "" {
		return nil, fmt.Errorf("a reason is required to close a peer entry by hand")
	}
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition != ProbationOpen {
		return nil, ErrPeerEntryNotOpen
	}
	now := pol.Now()
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET disposition = $1, decided_at = $2, decided_by = $3, note = $4 WHERE id = $5 AND disposition = $6`,
		ProbationClosed, now.Unix(), actor, reason, id, ProbationOpen); err != nil {
		return nil, fmt.Errorf("close peer entry: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "closed_by_hand", actor, reason); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return r.GetPeerProbation(ctx, id)
}

// ApprovePeerFirstNotice records an operator's approval of the drafted first
// notice. Only a drafted notice on an open entry can be approved.
func (r *Registry) ApprovePeerFirstNotice(ctx context.Context, id, actor string, pol PeerProbationPolicy) (*PeerProbation, error) {
	pol = pol.withDefaults()
	if strings.TrimSpace(actor) == "" {
		return nil, fmt.Errorf("actor (operator) is required")
	}
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition != ProbationOpen {
		return nil, ErrPeerEntryNotOpen
	}
	if e.Peer.NoticeState != NoticeFirstDrafted || e.Peer.NoticeDraft == "" {
		return nil, fmt.Errorf("%w: state is %s, approval needs %s", ErrPeerNoticeState, e.Peer.NoticeState, NoticeFirstDrafted)
	}
	now := pol.Now()
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET notice_state = $1, notice_approved_by = $2, notice_approved_at = $3
		 WHERE id = $4 AND notice_state = $5`,
		NoticeFirstApproved, actor, now.Unix(), id, NoticeFirstDrafted); err != nil {
		return nil, fmt.Errorf("approve first notice: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "first_notice_approved", actor, ""); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return r.GetPeerProbation(ctx, id)
}

// MarkPeerFirstNoticeSent records that a sender delivered the approved first
// notice. It refuses unless an operator approved the notice.
func (r *Registry) MarkPeerFirstNoticeSent(ctx context.Context, id, actor string, pol PeerProbationPolicy) error {
	pol = pol.withDefaults()
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition != ProbationOpen {
		return ErrPeerEntryNotOpen
	}
	switch e.Peer.NoticeState {
	case NoticeNone, NoticeFirstDrafted:
		return ErrPeerNoticeNotApproved
	case NoticeFirstApproved:
	default:
		return fmt.Errorf("%w: state is %s", ErrPeerNoticeState, e.Peer.NoticeState)
	}
	if e.Peer.NoticeApprovedBy == "" || e.Peer.NoticeApprovedAt == 0 {
		return ErrPeerNoticeNotApproved
	}
	now := pol.Now()
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET notice_state = $1, last_notice_at = $2
		 WHERE id = $3 AND notice_state = $4 AND notice_approved_by <> ''`,
		NoticeFirstSent, now.Unix(), id, NoticeFirstApproved); err != nil {
		return fmt.Errorf("record first notice sent: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "first_notice_sent", actor, ""); err != nil {
		return err
	}
	return tx.Commit()
}

// MarkPeerReminderSent records an automatic reminder. It needs no approval: it
// repeats a notice an operator approved. It refuses before the first notice
// was sent, on a closed entry, and before the reminder interval has passed.
func (r *Registry) MarkPeerReminderSent(ctx context.Context, id, actor string, pol PeerProbationPolicy) error {
	pol = pol.withDefaults()
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition != ProbationOpen {
		return ErrPeerEntryNotOpen
	}
	if e.Peer.NoticeState != NoticeFirstSent && e.Peer.NoticeState != NoticeReminderSent {
		return fmt.Errorf("%w: state is %s", ErrPeerNoticeState, e.Peer.NoticeState)
	}
	now := pol.Now()
	if now.Unix()-e.Peer.LastNoticeAt < int64(pol.ReminderInterval/time.Second) {
		return ErrPeerNoticeNotDue
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET notice_state = $1, reminders_sent = reminders_sent + 1, last_notice_at = $2
		 WHERE id = $3`, NoticeReminderSent, now.Unix(), id); err != nil {
		return fmt.Errorf("record reminder sent: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "reminder_sent", actor, fmt.Sprintf("reminder %d", e.Peer.RemindersSent+1)); err != nil {
		return err
	}
	return tx.Commit()
}

// MarkPeerClosingNoticeSent records the automatic closing notice. It needs no
// approval. It applies only to a closed entry whose owner was told.
func (r *Registry) MarkPeerClosingNoticeSent(ctx context.Context, id, actor string, pol PeerProbationPolicy) error {
	pol = pol.withDefaults()
	tx, e, err := r.lockedPeerEntry(ctx, id)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }() //nolint:errcheck // no-op after Commit
	if e.Disposition == ProbationOpen {
		return fmt.Errorf("%w: the entry is still open", ErrPeerNoticeState)
	}
	if e.Peer.NoticeState != NoticeFirstSent && e.Peer.NoticeState != NoticeReminderSent {
		return fmt.Errorf("%w: state is %s; a closing notice follows a notice that was sent", ErrPeerNoticeState, e.Peer.NoticeState)
	}
	now := pol.Now()
	if _, err := tx.ExecContext(ctx,
		`UPDATE probation_peer SET notice_state = $1, last_notice_at = $2 WHERE id = $3`,
		NoticeClosingSent, now.Unix(), id); err != nil {
		return fmt.Errorf("record closing notice sent: %w", err)
	}
	if err := addPeerEvent(ctx, tx, id, now, "closing_notice_sent", actor, ""); err != nil {
		return err
	}
	return tx.Commit()
}

// PeerNoticeDue is a notice a sender would send now.
type PeerNoticeDue struct {
	ProbationID string `json:"id"`
	Notice      string `json:"notice"` // first | reminder | closing
}

// PeerNoticesDue lists the notices due at the policy's now: an approved first
// notice not yet sent, a reminder whose interval has passed on an open entry,
// and a closing notice on a closed entry whose owner was told. Read-only.
func (r *Registry) PeerNoticesDue(ctx context.Context, pol PeerProbationPolicy) ([]PeerNoticeDue, error) {
	pol = pol.withDefaults()
	all, err := r.ListPeerProbation(ctx, false)
	if err != nil {
		return nil, err
	}
	now := pol.Now().Unix()
	var out []PeerNoticeDue
	for _, e := range all {
		open := e.Disposition == ProbationOpen
		told := e.Peer.NoticeState == NoticeFirstSent || e.Peer.NoticeState == NoticeReminderSent
		switch {
		case open && e.Peer.NoticeState == NoticeFirstApproved:
			out = append(out, PeerNoticeDue{e.ID, NoticeKindFirst})
		case open && told && now-e.Peer.LastNoticeAt >= int64(pol.ReminderInterval/time.Second):
			out = append(out, PeerNoticeDue{e.ID, NoticeKindReminder})
		case !open && told:
			out = append(out, PeerNoticeDue{e.ID, NoticeKindClosing})
		}
	}
	return out, nil
}
