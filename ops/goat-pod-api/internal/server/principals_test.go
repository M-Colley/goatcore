package server

import (
	"context"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/generation"
	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/ledger"
)

func errCode(out map[string]any) string {
	e, _ := out["error"].(map[string]any)
	c, _ := e["code"].(string)
	return c
}

// Local authority changes carriage, never which certificate speaks for a source (ADR 1251): a
// local rule admits the slot's own certificate, or one a signed rule names for that slot.
func TestLocalAllowAdmitsOnlyBoundPrincipals(t *testing.T) {
	e := newEnv(t)
	ctx := context.Background()
	lead := e.client("lead.g1")
	// srcB is a keyless source: its signed rule names its declared adapter.
	keyless := source(srcB, "cr_b")
	keyless["principals"] = []any{"adapter-1.g1"}
	e.publish(doc(1, source(srcA, "cr_a"), keyless))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	soon := func() time.Time { return time.Now().Add(time.Hour) }
	before := e.liveConfig()
	records := len(e.agent.Ledger.Records())

	refused := []struct {
		name string
		body map[string]any
	}{
		{"the authority's own certificate on a carried source",
			map[string]any{"source": srcA, "principals": []string{"lead.g1"}, "until": soon(), "reason": "x"}},
		{"an unrelated certificate beside the source's own",
			map[string]any{"source": srcA + ".g1", "principals": []string{"lead.g1"}, "until": soon(), "reason": "x"}},
		{"another source's certificate",
			map[string]any{"source": srcA, "principals": []string{srcB + ".g1"}, "until": soon(), "reason": "x"}},
		{"an adapter declared for another source",
			map[string]any{"source": srcA, "principals": []string{"adapter-1.g1"}, "until": soon(), "reason": "x"}},
		{"a certificate on a source the pod has never carried",
			map[string]any{"source": "cccccccccccccccccccccccccccccccc", "principals": []string{"lead.g1"}, "until": soon(), "reason": "x"}},
		{"a name that only starts like the source's own",
			map[string]any{"source": srcA, "principals": []string{srcA + ".g1.lead"}, "until": soon(), "reason": "x"}},
	}
	for _, c := range refused {
		code, out := e.call(lead, "POST", "/v1/rules", c.body)
		if code != http.StatusForbidden || errCode(out) != "carriage_principal_not_bound" {
			t.Errorf("%s: %d %v", c.name, code, out)
		}
	}
	if code, out := e.call(lead, "POST", "/v1/rules", map[string]any{"source": srcA + ".g1.lead", "until": soon(), "reason": "x"}); code != http.StatusBadRequest {
		t.Errorf("source that is not <slot>.g<N>: %d %v", code, out)
	}
	if e.liveConfig() != before || strings.Contains(e.liveConfig(), "lead.g1") {
		t.Fatal("a refused allow changed the router configuration")
	}
	if n := len(e.agent.Ledger.Records()); n != records {
		t.Fatalf("a refused allow was recorded: %d ledger records, want %d", n, records)
	}

	// What stays allowed: the source's own certificate (any generation of it), a bare slot the
	// signed rules carry, and the adapter the signed rule declares for the keyless source.
	for _, body := range []map[string]any{
		{"source": srcA + ".g2", "until": soon(), "reason": "new certificate"},
		{"source": srcA, "until": soon(), "reason": "again"},
		{"source": srcA, "principals": []string{srcA + ".g3"}, "until": soon(), "reason": "next certificate"},
		{"source": srcB, "principals": []string{"adapter-1.g1"}, "until": soon(), "reason": "adapter"},
		{"source": "cccccccccccccccccccccccccccccccc.g1", "until": soon(), "reason": "arrived"},
	} {
		if code, out := e.call(lead, "POST", "/v1/rules", body); code != http.StatusCreated {
			t.Errorf("allow %v: %d %v", body["source"], code, out)
		}
	}
	if conf := e.liveConfig(); strings.Contains(conf, "lead.g1") || !strings.Contains(conf, srcA+".g2") {
		t.Fatalf("router configuration after the allowed changes:\n%s", conf)
	}

	// The adapter stays bound once its signed rule is only in the archive.
	e.publish(doc(2, source(srcA, "cr_a")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	if code, out := e.call(lead, "POST", "/v1/rules", map[string]any{"source": srcB, "principals": []string{"adapter-1.g1"}, "until": soon(), "reason": "adapter, archived rule"}); code != http.StatusCreated {
		t.Errorf("adapter from the archive: %d %v", code, out)
	}
}

// A ledger record that binds a foreign certificate vouches for nothing and cannot be prolonged
// or brought back.
func TestUnboundLedgerRecordIsNotProlonged(t *testing.T) {
	e := newEnv(t)
	ctx := context.Background()
	lead := e.client("lead.g1")
	e.publish(doc(1, source(srcA, "cr_a")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	const fresh = "cccccccccccccccccccccccccccccccc"
	who := generation.Authority{Identity: "us-dod:1234567890", CertCN: "lead.g1"}
	old := func(id, slot string, until time.Time) {
		t.Helper()
		if _, err := e.agent.Ledger.Append(ledger.Entry{Action: ledger.ActionAllow, RuleID: id, SourceSlot: slot,
			Until: until.UTC().Format(time.RFC3339), Reason: "old", Authority: who},
			ledger.Local{Principals: []string{"lead.g1"}, Write: generation.DefaultWrite(slot), Generation: 1}); err != nil {
			t.Fatal(err)
		}
	}
	old("lr_00000000000000a1", srcA, time.Now().Add(time.Hour))
	old("lr_00000000000000c1", fresh, time.Now().Add(time.Hour))
	old("lr_00000000000000c2", fresh, time.Now().Add(-time.Hour))

	later := time.Now().Add(24 * time.Hour)
	for _, path := range []string{"/v1/rules/lr_00000000000000a1/extend", "/v1/rules/lr_00000000000000c2/reactivate"} {
		code, out := e.call(lead, "POST", path, map[string]any{"until": later, "reason": "more"})
		if code != http.StatusForbidden || errCode(out) != "carriage_principal_not_bound" {
			t.Errorf("%s: %d %v", path, code, out)
		}
	}
	// A bare-slot allow reuses known principals; the old record's certificate is not one.
	code, out := e.call(lead, "POST", "/v1/rules", map[string]any{"source": fresh, "until": later, "reason": "again"})
	if code != http.StatusForbidden || errCode(out) != "carriage_principal_not_bound" {
		t.Errorf("bare slot known only from an unbound record: %d %v", code, out)
	}
	if n := len(e.agent.Ledger.Records()); n != 3 {
		t.Fatalf("a refused change was recorded: %d ledger records", n)
	}
}
