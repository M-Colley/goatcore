package api

import (
	"bytes"
	"log/slog"
	"net/http"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/carriage"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

const ledgerFault = "synthetic-ledger-fault"

// failLocalDecisions makes Postgres refuse every decision on a local rule.
func failLocalDecisions(t *testing.T, reg *registry.Registry) {
	t.Helper()
	for _, q := range []string{
		`CREATE FUNCTION partial_test_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
		   RAISE EXCEPTION USING ERRCODE = 'XX000', MESSAGE = '` + ledgerFault + `'; END $$`,
		`CREATE TRIGGER partial_test_fault BEFORE INSERT ON carriage_local_rule_decisions
		   FOR EACH ROW EXECUTE FUNCTION partial_test_fault()`,
	} {
		if _, err := reg.DB().ExecContext(t.Context(), q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
}

func captureSlog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })
	return &buf
}

// A change whose source goat revoked is let lapse on the ratify. When that
// write fails the log has the cause and the answer says the change may remain.
func TestCarriage_RatifyOfARevokedSourceReportsAFailedLapse(t *testing.T) {
	f := newCarriageFixture(t)
	pod, podKey, _ := f.enroll("pod-1", "alice", nil)
	dev, _, _ := f.enroll("bob-dev", "bob", nil)
	f.registerPod(pod, "org-a", []map[string]any{{"identity": "us-dod:1234567890", "cert_cn": "lead-a"}})
	central := f.mustCall(http.StatusCreated, "POST", "/api/carriage/rules", f.bob,
		map[string]any{"source_slot": dev, "pod_slot": pod, "until": days(5), "reason": "liaison"})["id"].(string)
	f.mustCall(http.StatusOK, "POST", "/api/carriage/rules/"+central+"/accept", f.alice, nil)
	res := f.mustCall(http.StatusOK, "POST", "/api/carriage/pods/"+pod+"/ledger", podKey,
		f.podIdentity(pod).upload(t, carriage.LedgerEntry{Seq: 1, Action: "allow", RuleID: "lr_a", SourceSlot: dev, Until: days(1)}))
	lid := res["entries"].([]any)[0].(map[string]any)["local_rule_id"].(string)
	// The store call alone: the portal's revoke also lets pending changes lapse.
	if _, err := f.reg.RevokeCarriageRule(t.Context(), central, "bob"); err != nil {
		t.Fatal(err)
	}

	failLocalDecisions(t, f.reg)
	logs := captureSlog(t)
	code, m, raw := f.call("POST", "/api/carriage/local-rules/"+lid+"/ratify", f.alice, nil)
	if code != http.StatusConflict || codeOf(m) != "carriage_source_revoked" {
		t.Fatalf("ratify = %d %s", code, raw)
	}
	if msg, _ := m["recovery"].(map[string]any)["message"].(string); !strings.Contains(msg, "may still be waiting") {
		t.Errorf("recovery = %q, want it to say the change may still be waiting", msg)
	}
	if strings.Contains(string(raw), ledgerFault) {
		t.Errorf("the cause reached the answer: %s", raw)
	}
	if l := logs.String(); !strings.Contains(l, ledgerFault) || !strings.Contains(l, lid) {
		t.Errorf("the log lacks the cause or the change's id: %s", l)
	}
}
