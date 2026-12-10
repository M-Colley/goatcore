package registry

import (
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
)

// probation_peer_notice.go renders the owner notices for a peer entry: the
// first notice (an operator approves it before any sender may send it), the
// reminder and the closing notice (both automatic: they repeat what a person
// approved). One template set per fault kind; the clock fault is the only one.
// Nothing here sends mail.

// Notice kinds.
const (
	NoticeKindFirst    = "first"
	NoticeKindReminder = "reminder"
	NoticeKindClosing  = "closing"
)

// PeerNotice is a rendered notice.
type PeerNotice struct {
	Kind    string `json:"kind"`
	Subject string `json:"subject"`
	Body    string `json:"body"`
}

// fmtSeconds prints a seconds value plainly: 17.2 seconds, 0.5 seconds.
func fmtSeconds(s float64) string {
	v := math.Abs(s)
	if v < 1 {
		v = math.Round(v*100) / 100
	} else {
		v = math.Round(v*10) / 10
	}
	str := strconv.FormatFloat(v, 'f', -1, 64)
	if str == "1" {
		return "1 second"
	}
	return str + " seconds"
}

func fmtUTC(ms int64) string {
	if ms <= 0 {
		return "an unknown time"
	}
	return time.UnixMilli(ms).UTC().Format("2006-01-02 15:04 UTC")
}

// peerMachine names the subject the way the owner knows it.
func peerMachine(e *PeerProbation) string {
	if e.Peer.SubjectKind == PeerSubjectPeering {
		return fmt.Sprintf("the router on your side of the peering %q", e.Peer.Subject)
	}
	if e.Peer.AttributionName != "" {
		return fmt.Sprintf("the machine %q (Zenoh ID %s)", e.Peer.AttributionName, e.Peer.Subject)
	}
	return fmt.Sprintf("the machine with Zenoh ID %s", e.Peer.Subject)
}

// RenderPeerNotice renders the notice of the given kind for an entry. It fails
// for a fault kind with no template.
func RenderPeerNotice(e *PeerProbation, kind string) (PeerNotice, error) {
	if e == nil {
		return PeerNotice{}, fmt.Errorf("no entry")
	}
	if e.Peer.FaultKind != PeerFaultClockAhead {
		return PeerNotice{}, fmt.Errorf("no notice template for fault kind %q", e.Peer.FaultKind)
	}
	machine := peerMachine(e)
	measured := fmt.Sprintf("Our router measured the clock of %s running %s ahead of its own clock, last at %s. "+
		"The router accepts a timestamp at most %s ahead.",
		machine, fmtSeconds(e.Peer.MeasuredValue), fmtUTC(e.Peer.LastSeenMs), fmtSeconds(e.Peer.LimitValue))
	effect := "Our router keeps every sample from that machine but replaces its timestamp with its own time, " +
		"so the data is ordered by when it arrived, not by when it was made."
	fix := "To fix it, repair time synchronization on that machine: make sure its time service (for example " +
		"chrony or systemd-timesyncd) is running and synchronized, then check that its clock agrees with UTC."
	self := "You can read our router's verdict on that machine yourself: run `goat health` on it. " +
		"It prints the offset our router measured and whether the fault is still present."
	deadline := ""
	if e.CureBy > 0 {
		deadline = fmt.Sprintf("We track this fault until %s. Nothing is disconnected automatically.",
			time.Unix(e.CureBy, 0).UTC().Format("2006-01-02"))
	}
	var n PeerNotice
	n.Kind = kind
	switch kind {
	case NoticeKindFirst:
		n.Subject = "Clock fault on " + subjectShort(e)
		n.Body = strings.Join(nonEmpty(measured, effect, fix, self, deadline,
			"This notice closes by itself: when our router reads the clock as correct for a while, we tell you it is resolved."), "\n\n")
	case NoticeKindReminder:
		n.Subject = "Reminder: clock fault on " + subjectShort(e)
		n.Body = strings.Join(nonEmpty("The clock fault we told you about is still present.", measured, fix, self, deadline), "\n\n")
	case NoticeKindClosing:
		n.Subject = "Resolved: clock fault on " + subjectShort(e)
		n.Body = strings.Join(nonEmpty(
			fmt.Sprintf("Our router now reads the clock of %s as correct, and has for a sustained period. "+
				"The fault we told you about is closed. No action is needed.", machine),
			"If the clock runs ahead again, we will tell you again."), "\n\n")
	default:
		return PeerNotice{}, fmt.Errorf("unknown notice kind %q", kind)
	}
	return n, nil
}

func subjectShort(e *PeerProbation) string {
	if e.Peer.SubjectKind == PeerSubjectPeering {
		return "peering " + e.Peer.Subject
	}
	if e.Peer.AttributionName != "" {
		return e.Peer.AttributionName
	}
	return e.Peer.Subject
}

func nonEmpty(parts ...string) []string {
	out := parts[:0]
	for _, p := range parts {
		if p != "" {
			out = append(out, p)
		}
	}
	return out
}
