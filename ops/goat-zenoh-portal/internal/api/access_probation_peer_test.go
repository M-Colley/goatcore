package api

import (
	"context"
	"encoding/json"
	"fmt"
	"io/fs"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/web"
)

const peerTestZID = "3c9a51e0d2b7f4a6c18e05d9b3a7f2e1"

// peerTestServer is onboardTestServer with the registry and a settable clock.
func peerTestServer(t *testing.T) (http.Handler, string, *registry.Registry, *time.Time) {
	t.Helper()
	reg, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatalf("open registry: %v", err)
	}
	t.Cleanup(func() { _ = reg.Close() })
	staticFS, err := fs.Sub(web.Static, "static")
	if err != nil {
		t.Fatalf("static fs: %v", err)
	}
	srv := New(&config.Config{OperatorAPIKey: "test-op-key"}, reg, nil, nil, nil, nil, nil, staticFS)
	now := time.UnixMilli(1_794_575_921_000)
	pol := registry.DefaultPeerProbationPolicy()
	pol.Now = func() time.Time { return now }
	srv.peerPolicyOverride = &pol
	return srv.Routes(), "test-op-key", reg, &now
}

// peerReadingBody is an EnvHealthV1 of domain peer as protobuf JSON with proto
// field names: 64-bit integers as strings, the enum by name.
func peerReadingBody(tsMs int64, verdict, grade, owner string) string {
	peers := "[]"
	if grade != "" {
		peers = fmt.Sprintf(`[{"zid":%q,"kind":"CLOCK_AHEAD","offset_seconds":17.2,"rejections_per_minute":120,
		  "first_seen_unix_ms":"%d","last_seen_unix_ms":"%d","observed_by":"0f0e0d0c0b0a0908",
		  "attribution_name":"sensor-1","attribution_owner":%q,"grade":%q,"color":"red","limit_seconds":0.5}]`,
			peerTestZID, tsMs-500, tsMs-100, owner, grade)
	}
	return fmt.Sprintf(`{"domain":"peer","scope":"site-a","ts_unix_ms":"%d","overall_color":"red","sample_count":"1",
	  "peer":{"peers":%s,"verdict":%q,"verdict_reason":"","local_clock":"synced","observed_by":"0f0e0d0c0b0a0908",
	  "peers_known":3,"last_line_age_ms":"10","unparsed_lines_window":"0","peering":""}}`, tsMs, peers, verdict)
}

func peerAuditActions(t *testing.T, reg *registry.Registry) []string {
	t.Helper()
	ev, err := reg.AuditEvents(context.Background(), "access.probation.peer.", 100)
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for i := len(ev) - 1; i >= 0; i-- {
		out = append(out, ev[i].Action+"@"+ev[i].Actor)
	}
	return out
}

// 5. The ingest is operator-gated, accepts protobuf JSON, runs the reconcile
// and audits each state change.
func TestPeerReadingIngestFlow(t *testing.T) {
	h, key, reg, _ := peerTestServer(t)
	ts := int64(1_794_575_921_000)

	// Unauthenticated and non-operator callers are refused before anything
	// is read.
	if w := postJSON(t, h, "", "/api/access/probation/peer/readings", peerReadingBody(ts, "peer_at_fault", "peer_at_fault", "")); w.Code != http.StatusUnauthorized {
		t.Fatalf("no bearer: %d", w.Code)
	}
	if w := postJSON(t, h, "vp_someorg_"+strings.Repeat("0", 64), "/api/access/probation/peer/readings", peerReadingBody(ts, "peer_at_fault", "peer_at_fault", "")); w.Code != http.StatusUnauthorized {
		t.Fatalf("unknown vendor token: %d", w.Code)
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/readings", `{"domain":"time","scope":"site-a","ts_unix_ms":"1"}`); w.Code != http.StatusBadRequest {
		t.Fatalf("wrong domain: %d %s", w.Code, w.Body.String())
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/readings", `{"domain":"peer","scope":"site-a","ts_unix_ms":"1"}`); w.Code != http.StatusBadRequest {
		t.Fatalf("no detail: %d %s", w.Code, w.Body.String())
	}

	w := postJSON(t, h, key, "/api/access/probation/peer/readings", peerReadingBody(ts, "peer_at_fault", "peer_at_fault", "owner@example.org"))
	if w.Code != http.StatusOK {
		t.Fatalf("ingest: %d %s", w.Code, w.Body.String())
	}
	var res registry.PeerReconcileResult
	_ = json.Unmarshal(w.Body.Bytes(), &res)
	if !res.Evidence || len(res.Changes) != 2 || res.Changes[0].Event != "opened" {
		t.Fatalf("ingest result: %s", w.Body.String())
	}
	id := res.Changes[0].ProbationID

	// The same reading twice changes nothing and audits nothing more.
	w = postJSON(t, h, key, "/api/access/probation/peer/readings", peerReadingBody(ts, "peer_at_fault", "peer_at_fault", "owner@example.org"))
	_ = json.Unmarshal(w.Body.Bytes(), &res)
	if w.Code != http.StatusOK || len(res.Changes) != 0 {
		t.Fatalf("second ingest: %d %s", w.Code, w.Body.String())
	}
	// Our own clock suspect: no evidence.
	w = postJSON(t, h, key, "/api/access/probation/peer/readings", peerReadingBody(ts+60_000, "local_clock_suspect", "local_clock_suspect", ""))
	_ = json.Unmarshal(w.Body.Bytes(), &res)
	if w.Code != http.StatusOK || res.Evidence || len(res.Changes) != 0 {
		t.Fatalf("suspect ingest: %d %s", w.Code, w.Body.String())
	}
	if got := strings.Join(peerAuditActions(t, reg), ","); got !=
		"access.probation.peer.opened@operator,access.probation.peer.first_notice_drafted@operator" {
		t.Fatalf("audit = %s", got)
	}

	// The entry reads back with its history and the rendered notices.
	gw := getProb(t, h, key, "/api/access/probation/peer/"+id)
	if gw.Code != http.StatusOK {
		t.Fatalf("get: %d %s", gw.Code, gw.Body.String())
	}
	var got struct {
		Entry   registry.PeerProbation         `json:"entry"`
		Events  []registry.PeerEvent           `json:"events"`
		Notices map[string]registry.PeerNotice `json:"notices"`
	}
	_ = json.Unmarshal(gw.Body.Bytes(), &got)
	if got.Entry.Peer.Subject != peerTestZID || len(got.Events) != 2 || !strings.Contains(got.Notices["first"].Body, "goat health") {
		t.Fatalf("get body: %s", gw.Body.String())
	}
	lw := getProb(t, h, key, "/api/access/probation/peer")
	if lw.Code != http.StatusOK || !strings.Contains(lw.Body.String(), id) {
		t.Fatalf("list: %d %s", lw.Code, lw.Body.String())
	}
	// The peer entry is on the one probation list too.
	if pw := getProb(t, h, key, "/api/access/probation"); !strings.Contains(pw.Body.String(), id) {
		t.Fatalf("probation list lacks the peer entry: %s", pw.Body.String())
	}
}

// 5. The operator actions each write an operator-action audit row; decide and
// hold refuse a peer entry.
func TestPeerOperatorActions(t *testing.T) {
	h, key, reg, now := peerTestServer(t)
	ts := int64(1_794_575_921_000)
	w := postJSON(t, h, key, "/api/access/probation/peer/readings", peerReadingBody(ts, "peer_at_fault", "peer_at_fault", "owner@example.org"))
	var res registry.PeerReconcileResult
	_ = json.Unmarshal(w.Body.Bytes(), &res)
	id := res.Changes[0].ProbationID

	// The identity kind's decide and hold refuse a peer entry: purge points at
	// the revoke path and a peer is never disconnected for a fault.
	if w := postJSON(t, h, key, "/api/access/probation/"+id+"/decide", `{"disposition":"purged"}`); w.Code != http.StatusConflict || strings.Contains(w.Body.String(), "revoke") {
		t.Fatalf("decide on a peer entry: %d %s", w.Code, w.Body.String())
	}
	if w := postJSON(t, h, key, "/api/access/probation", `{"ref":"peer/clock_ahead/x","kind":"peer"}`); w.Code != http.StatusBadRequest {
		t.Fatalf("hold of kind peer: %d %s", w.Code, w.Body.String())
	}

	aw := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/approve-first-notice", ``)
	if aw.Code != http.StatusOK || !strings.Contains(aw.Body.String(), `"notice_state":"first_notice_approved"`) {
		t.Fatalf("approve: %d %s", aw.Code, aw.Body.String())
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/approve-first-notice", ``); w.Code != http.StatusConflict {
		t.Fatalf("approve twice: %d %s", w.Code, w.Body.String())
	}

	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/cure-by", `{"cure_by":1800000000}`); w.Code != http.StatusBadRequest {
		t.Fatalf("cure-by without a reason: %d", w.Code)
	}
	deadline := now.Add(72 * time.Hour).Unix()
	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/cure-by", fmt.Sprintf(`{"cure_by":%d,"reason":"owner asked"}`, deadline)); w.Code != http.StatusOK ||
		!strings.Contains(w.Body.String(), fmt.Sprintf(`"cure_by":%d`, deadline)) {
		t.Fatalf("cure-by: %d %s", w.Code, w.Body.String())
	}

	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/close", `{}`); w.Code != http.StatusBadRequest {
		t.Fatalf("close without a reason: %d", w.Code)
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/close", `{"reason":"wrong attribution"}`); w.Code != http.StatusOK ||
		!strings.Contains(w.Body.String(), `"disposition":"closed"`) {
		t.Fatalf("close: %d %s", w.Code, w.Body.String())
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/"+id+"/close", `{"reason":"again"}`); w.Code != http.StatusConflict {
		t.Fatalf("close twice: %d %s", w.Code, w.Body.String())
	}
	if w := postJSON(t, h, key, "/api/access/probation/peer/prob-nope/close", `{"reason":"x"}`); w.Code != http.StatusNotFound {
		t.Fatalf("close unknown: %d", w.Code)
	}

	if got := strings.Join(peerAuditActions(t, reg), ","); got != "access.probation.peer.opened@operator,"+
		"access.probation.peer.first_notice_drafted@operator,access.probation.peer.approve_first_notice@operator,"+
		"access.probation.peer.cure_by@operator,access.probation.peer.close@operator" {
		t.Fatalf("audit = %s", got)
	}
}
