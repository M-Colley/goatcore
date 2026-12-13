package main

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
	"testing"
)

// Golden fixture for the F-269/F-275 log window. The expected counts below
// were derived by hand-applying metrics-publish.sh's grep patterns
// (ops/relay/metrics-publish.sh) to this fixture line-by-line — the same
// patterns authRejectExpiredRe/authRejectWSTimeoutRe/authRejectEOFRe/
// deliveryWriterDeathRe/deliveryEvictionsRe/deliveryTooLargeRe port into Go.
// This is a hand-derived golden, not a live run of the bash script (no
// `docker logs`/container available in this sandbox); see HANDOFF_467.md.
const authDeliveryLogFixture = `2026-10-29T00:00:01Z goat-relay: validator rejected connection: expired auth token for 203.0.113.5 (reused)
2026-10-29T00:00:02Z goat-relay: validator rejected connection: expired auth token for 203.0.113.5 (reused)
2026-10-29T00:00:03Z goat-relay: validator rejected connection: expired auth token for 203.0.113.9 (reused)
2026-10-29T00:00:04Z goat-relay: WS upgrade timed out waiting for client
2026-10-29T00:00:05Z goat-relay: hand-off failed: eof reading frame
2026-10-29T00:00:06Z goat-relay: send_datagram failed, closing connection
2026-10-29T00:00:07Z goat-relay: routing: evicted peer abc123
2026-10-29T00:00:08Z goat-relay: datagram too large for quic frame
2026-10-29T00:00:09Z goat-relay: normal benign log line, no match`

func TestAuthRejectBlockFromLogs_MatchesBashFieldNamesAndCounts(t *testing.T) {
	got := authRejectBlockFromLogs(authDeliveryLogFixture, 5)
	// Three lines (1,2,3) match "validator rejected.*expired auth token"
	// (grep -cE counts matching LINES, not occurrences): 203.0.113.5 appears
	// twice, 203.0.113.9 once.
	want := AuthReject{
		ExpiredToken:     3,
		WSUpgradeTimeout: 1,
		WSHandoffEOF:     1,
		WindowMin:        5,
		TopOffenders: []AuthOffender{
			{IP: "203.0.113.5", Count: 2},
			{IP: "203.0.113.9", Count: 1},
		},
	}

	if got.ExpiredToken != want.ExpiredToken {
		t.Errorf("ExpiredToken = %d, want %d", got.ExpiredToken, want.ExpiredToken)
	}
	if got.WSUpgradeTimeout != want.WSUpgradeTimeout {
		t.Errorf("WSUpgradeTimeout = %d, want %d", got.WSUpgradeTimeout, want.WSUpgradeTimeout)
	}
	if got.WSHandoffEOF != want.WSHandoffEOF {
		t.Errorf("WSHandoffEOF = %d, want %d", got.WSHandoffEOF, want.WSHandoffEOF)
	}
	if got.WindowMin != want.WindowMin {
		t.Errorf("WindowMin = %d, want %d", got.WindowMin, want.WindowMin)
	}
	if !reflect.DeepEqual(got.TopOffenders, want.TopOffenders) {
		t.Errorf("TopOffenders = %+v, want %+v", got.TopOffenders, want.TopOffenders)
	}
}

func TestDeliveryBlock_LogDerivedFieldsMatchBashPatterns(t *testing.T) {
	got := deliveryBlock(authDeliveryLogFixture, nil, 5)
	if got.WriterDeath != 1 {
		t.Errorf("WriterDeath = %d, want 1", got.WriterDeath)
	}
	if got.Evictions != 1 {
		t.Errorf("Evictions = %d, want 1", got.Evictions)
	}
	if got.DatagramTooLarge != 1 {
		t.Errorf("DatagramTooLarge = %d, want 1", got.DatagramTooLarge)
	}
	if got.WindowMin != 5 {
		t.Errorf("WindowMin = %d, want 5", got.WindowMin)
	}
	// No stats endpoint fetched (nil doc): drops/conns stay at the honest
	// "no data" default. The dashboard already accepts null connection counts.
	if got.Drops != nil {
		t.Errorf("Drops = %+v, want nil (no stats doc)", got.Drops)
	}
	if got.ConnsQUIC != nil || got.ConnsWS != nil {
		t.Errorf("ConnsQUIC/ConnsWS = %v/%v, want null/null", got.ConnsQUIC, got.ConnsWS)
	}
}

func TestDeliveryBlock_DropsAndConnsFromStatsDoc(t *testing.T) {
	doc := &relayStatsDoc{
		Connections: 7,
		Peers: []struct {
			PeerID    string `json:"peer_id"`
			FwdBytes  int64  `json:"fwd_bytes"`
			RcvBytes  int64  `json:"rcv_bytes"`
			Transport string `json:"transport"`
		}{
			{PeerID: "a", Transport: "quic"},
			{PeerID: "b", Transport: "ws"},
			{PeerID: "c", Transport: "quic"},
		},
	}
	doc.Drops = &struct {
		WriterFull       int64 `json:"writer_full"`
		WriterClosed     int64 `json:"writer_closed"`
		PeerNotFound     int64 `json:"peer_not_found"`
		DatagramTooLarge int64 `json:"datagram_too_large"`
	}{WriterFull: 5, WriterClosed: 2, PeerNotFound: 169000, DatagramTooLarge: 42}

	got := deliveryBlock(authDeliveryLogFixture, doc, 5)
	if got.ConnsQUIC == nil || got.ConnsWS == nil || *got.ConnsQUIC != 2 || *got.ConnsWS != 1 {
		t.Errorf("ConnsQUIC/ConnsWS = %v/%v, want 2/1", got.ConnsQUIC, got.ConnsWS)
	}
	if got.Drops == nil {
		t.Fatal("Drops = nil, want populated DropCounters")
	}
	want := DropCounters{WriterFull: 5, WriterClosed: 2, PeerNotFound: 169000, DatagramTooLarge: 42, Connections: 7}
	if *got.Drops != want {
		t.Errorf("Drops = %+v, want %+v", *got.Drops, want)
	}
}

// TestDeep_AuthRejectAndDeliveryAlwaysPresentInJSON is the shape-compatibility
// assertion the issue (#467) asks for: the published payload must carry
// `auth_reject` and `delivery` with the SAME field names metrics-publish.sh
// emits (ops/relay/metrics-publish.sh) and relay-health-to-prom.py /
// relay-health.html read (ops/relay/health/). Zeros must be emitted, not
// omitted (relay-health-to-prom.py's F-269 comment: "Zeros ARE emitted").
func TestDeep_AuthRejectAndDeliveryAlwaysPresentInJSON(t *testing.T) {
	d := Deep{
		AuthReject: &AuthReject{WindowMin: 5},
		Delivery:   &Delivery{WindowMin: 5},
	}
	body, err := json.Marshal(d)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	var m map[string]json.RawMessage
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	ar, ok := m["auth_reject"]
	if !ok {
		t.Fatal(`"auth_reject" key missing from marshaled Deep`)
	}
	var arParsed map[string]json.RawMessage
	if err := json.Unmarshal(ar, &arParsed); err != nil {
		t.Fatalf("auth_reject unmarshal: %v", err)
	}
	for _, key := range []string{"expired_token", "ws_upgrade_timeout", "ws_handoff_eof", "window_min", "top_offenders"} {
		if _, ok := arParsed[key]; !ok {
			t.Errorf("auth_reject missing key %q (bash field name)", key)
		}
	}

	dv, ok := m["delivery"]
	if !ok {
		t.Fatal(`"delivery" key missing from marshaled Deep`)
	}
	var dvParsed map[string]json.RawMessage
	if err := json.Unmarshal(dv, &dvParsed); err != nil {
		t.Fatalf("delivery unmarshal: %v", err)
	}
	for _, key := range []string{"drops", "conns_quic", "conns_ws", "writer_death", "evictions", "datagram_too_large", "window_min"} {
		if _, ok := dvParsed[key]; !ok {
			t.Errorf("delivery missing key %q (bash field name)", key)
		}
	}
	// drops is explicitly null (not omitted) when there is no stats doc —
	// matches metrics-publish.sh's drops=null fallback.
	if string(dvParsed["drops"]) != "null" {
		t.Errorf(`delivery.drops = %s, want "null" (no stats doc)`, dvParsed["drops"])
	}
}

func TestDeliveryMeasurementsDistinguishMissingFromZero(t *testing.T) {
	for _, failed := range []bool{false, true} {
		var readErr error
		if failed {
			readErr = errors.New("docker unavailable")
		}
		var d Deep
		setDeliveryMeasurements(&d, "", readErr, nil, 5)
		body, err := json.Marshal(d)
		if err != nil {
			t.Fatal(err)
		}
		var wire map[string]any
		if err := json.Unmarshal(body, &wire); err != nil {
			t.Fatal(err)
		}
		if failed {
			if wire["auth_reject"] != nil || wire["delivery"] != nil {
				t.Fatalf("failed read claimed a measurement: %s", body)
			}
		} else {
			ar := wire["auth_reject"].(map[string]any)
			dv := wire["delivery"].(map[string]any)
			if ar["expired_token"] != float64(0) || dv["writer_death"] != float64(0) || dv["conns_quic"] != nil {
				t.Fatalf("wrong measured/unknown distinction: %s", body)
			}
		}
	}
}

func TestDockerLogsPreservesFailure(t *testing.T) {
	bin := t.TempDir()
	if err := os.WriteFile(filepath.Join(bin, "docker"), []byte("#!/bin/sh\necho daemon-unavailable >&2\nexit 1\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	logs, err := dockerLogs("fixture", "5m")
	if err == nil {
		t.Fatal("failed docker command reported success")
	}
	var d Deep
	setDeliveryMeasurements(&d, logs, err, nil, 5)
	if d.AuthReject != nil || d.Delivery != nil {
		t.Fatal("docker failure published measured zeros")
	}
}

// Real goat-relay line shapes (goat-relay/src/listener/ws.rs, quic.rs) for the
// rejects a client without the relay secret produces
// (docs/design/intrusion-and-probing-observability.md E8).
const probeRejectLogFixture = `ws: handshake failed for 198.51.100.7:51234: validator rejected: parse error: invalid auth signature; closing silently
ws: handshake failed for 198.51.100.7:51235: validator rejected: parse error: invalid auth signature; closing silently
quic: handshake failed for 198.51.100.8:40000: validator rejected: parse error: too short for HMAC-SHA256 signature; closing connection
ws: handshake failed for [2001:db8::5]:443: validator rejected: parse error: unbound auth token rejected; closing silently
ws: handshake failed for 192.0.2.10:1111: validator rejected: parse error: expired auth token; closing silently
ws: handshake failed for 198.51.100.9:2222: handshake parse: buffer too short; closing silently
ws: handshake failed for 198.51.100.9:2223: expected binary frame as handshake, got Text("for 192.0.2.201:1 for 192.0.2.202:1"); closing silently
ws: WS upgrade failed for 203.0.113.20:3333: WebSocket protocol error: No "Connection: upgrade" header
ws: WS upgrade failed for 192.0.2.50:6000: WebSocket protocol error: Handshake not finished
ws: WS upgrade failed for 192.0.2.50:6001: WebSocket protocol error: Handshake not finished
ws: TLS handshake / kTLS hand-off failed for 203.0.113.21:4444: received corrupt message
ws: TLS handshake / kTLS hand-off failed for 203.0.113.22:5555: eof
relay: peer registered PeerId("abc")`

func TestAuthRejectBlock_ProbeReasonsAndSources(t *testing.T) {
	got := authRejectBlockFromLogs(probeRejectLogFixture, 5)
	checks := []struct {
		name      string
		got, want int
	}{
		{"BadSignature", got.BadSignature, 2},
		{"BadToken", got.BadToken, 2}, // too short + unbound; expired is its own reason
		{"ExpiredToken", got.ExpiredToken, 1},
		{"MalformedFrame", got.MalformedFrame, 2},
		{"WSUpgradeFailed", got.WSUpgradeFailed, 1},
		// The obs host's blackbox tls_connect: TLS, then close before any HTTP.
		{"TLSClosedEarly", *got.TLSClosedEarly, 2},
		{"TLSFailed", got.TLSFailed, 1}, // the eof hand-off is benign and excluded
		{"WSHandoffEOF", got.WSHandoffEOF, 1},
		// 198.51.100.7, .8, .9, [2001:db8::5], 192.0.2.10, 192.0.2.50,
		// 203.0.113.20, .21; not .22 (benign eof), not the addresses inside
		// the client's Text frame, and a port is never part of the address.
		{"RejectSources", got.RejectSources, 8},
	}
	for _, c := range checks {
		if c.got != c.want {
			t.Errorf("%s = %d, want %d", c.name, c.got, c.want)
		}
	}
}

// The bash rollback publisher must count with the same patterns, or a relay's
// counts change with the publisher it runs.
func TestProbeRejectPatternsMatchBashPublisher(t *testing.T) {
	src, err := os.ReadFile(filepath.Join("..", "relay", "metrics-publish.sh"))
	if err != nil {
		t.Fatalf("read metrics-publish.sh: %v", err)
	}
	for _, re := range []*regexp.Regexp{authRejectSigRe, authRejectValidatorRe, authRejectTokNotRe,
		authRejectMalformedRe, authRejectUpgradeRe, authRejectEarlyNotRe, authRejectEarlyRe,
		authRejectTLSRe, authRejectAnyRe, authRejectSourceRe} {
		if !strings.Contains(string(src), "'"+re.String()+"'") {
			t.Errorf("metrics-publish.sh does not carry the pattern '%s'", re.String())
		}
	}
}

func TestDeep_ProbeReasonKeysInJSON(t *testing.T) {
	body, err := json.Marshal(AuthReject{})
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	var m map[string]json.RawMessage
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	for _, key := range []string{"bad_signature", "bad_token", "malformed_frame", "ws_upgrade_failed", "tls_closed_early", "tls_failed", "reject_sources", "measured_at"} {
		if _, ok := m[key]; !ok {
			t.Errorf("auth_reject missing key %q (bash field name)", key)
		}
	}
}

// The obs host's own probe sources are dropped before counting, so its
// blackbox tls_connect leaves tls_closed_early at 0; an outside early close
// still counts. Same fixed strings as metrics-publish.sh.
func TestDropProbeSourceLines(t *testing.T) {
	logs := "ws: WS upgrade failed for 192.0.2.50:6000: WebSocket protocol error: Handshake not finished\n" +
		"ws: WS upgrade failed for 192.0.2.50:6001: WebSocket protocol error: Handshake not finished\n" +
		"ws: WS upgrade failed for [2001:db8::9]:7000: WebSocket protocol error: Handshake not finished\n" +
		"ws: WS upgrade failed for 192.0.2.5:6002: WebSocket protocol error: Handshake not finished\n" +
		"ws: WS upgrade failed for 198.51.100.77:5000: WebSocket protocol error: Handshake not finished\n" +
		// An outside client's frame text naming a probe address is not the source.
		`ws: handshake failed for 198.51.100.78:5001: expected binary frame as handshake, got Text("for 192.0.2.50:1"); closing silently`
	got := authRejectBlockFromLogs(dropProbeSourceLines(logs, "192.0.2.50, 2001:db8::9"), 5)
	// 192.0.2.5 is not 192.0.2.50: the whole address is compared.
	if *got.TLSClosedEarly != 2 || got.RejectSources != 3 || got.MalformedFrame != 1 {
		t.Errorf("TLSClosedEarly=%d RejectSources=%d MalformedFrame=%d, want 2, 3 and 1",
			*got.TLSClosedEarly, got.RejectSources, got.MalformedFrame)
	}
	for in, want := range map[string]bool{"": false, " , ": false, "192.0.2.50": true, " ,2001:db8::9": true} {
		if probeSourcesDeclared(in) != want {
			t.Errorf("probeSourcesDeclared(%q) = %v, want %v", in, !want, want)
		}
	}
	if dropProbeSourceLines(logs, "") != logs {
		t.Error("an empty source list must leave the log unchanged")
	}
}
