// SPDX-License-Identifier: Apache-2.0

package api_test

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/api"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/certmint"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/schemastore"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/zenohproxy"
)

// newLedgerServer is newMeshMintServer with NetBird's revocation ledger
// replaced by a fake.
func newLedgerServer(t *testing.T, mgmtURL string, ledger *api.MachineLedgerFake) (*httptest.Server, *registry.Registry) {
	t.Helper()
	dir := t.TempDir()
	aclPath := filepath.Join(dir, "config.json5")
	if err := os.WriteFile(aclPath, []byte("{}"), 0o644); err != nil {
		t.Fatalf("seed acl: %v", err)
	}
	cfg := &config.Config{
		OperatorAPIKey:     "dev-operator-key",
		IdentityModel:      config.IdentityModelPerUUID,
		SlotPoolSalt:       "ledger-test-salt",
		SlotPoolSize:       4,
		ZenohRestFake:      true,
		ACLConfigPath:      aclPath,
		ACLReloadFake:      true,
		CertSignFake:       true,
		VendorBundleDir:    filepath.Join(dir, "bundles"),
		SchemaDir:          filepath.Join(dir, "schemas"),
		CertSignURIPrefix:  "urn:goat:galaxy:org=",
		NetbirdMgmtURL:     mgmtURL,
		NetbirdAPIToken:    "fake-pat",
		MeshSitePrefix:     "GALAXY",
		MeshKeyMintEnabled: true,
		MeshKeyTTL:         "720h",
	}
	reg, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatalf("registry: %v", err)
	}
	t.Cleanup(func() { _ = reg.Close() })
	if _, err := reg.InitializeSlotPool(t.Context(), cfg.SlotPoolSalt, cfg.SlotPoolSize); err != nil {
		t.Fatalf("InitializeSlotPool: %v", err)
	}
	minter := &certmint.Minter{Fake: true, VendorBundleDir: cfg.VendorBundleDir, URIPrefix: cfg.CertSignURIPrefix}
	schemas, err := schemastore.New(cfg.SchemaDir)
	if err != nil {
		t.Fatalf("schemastore: %v", err)
	}
	srv := api.New(cfg, reg, zenohproxy.New("", true), minter, &acl.Renderer{ConfigPath: aclPath, ReloadFake: true}, schemas, nil, nil)
	if ledger != nil {
		srv.SetMachineLedger(ledger)
	}
	ts := httptest.NewServer(srv.Routes())
	t.Cleanup(ts.Close)
	return ts, reg
}

// A machine revoke records the machine in NetBird's ledger, so a key minted
// for it at another site while the sites were cut off is cut at heal (X5).
func TestMachineRevoke_RecordsTheMachineInNetbirdsLedger(t *testing.T) {
	mgmt, _ := newMgmtFleet(t, "GALAXY-SENSOR-FEED")
	ledger := &api.MachineLedgerFake{}
	ts, reg := newLedgerServer(t, mgmt.URL, ledger)
	_ = reg.SetMachineGrant(t.Context(), "alice", 2, "usareur-af", "", "op")
	anchor := enrollForRevoke(t, ts, "x5-probe-1", "alice")

	resp := doJSON(t, &http.Client{}, "DELETE", ts.URL+"/api/machines/"+anchor, "dev-operator-key", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("revoke: status=%d body=%s", resp.StatusCode, mustReadBody(t, resp))
	}
	if got := mustReadJSON(t, resp)["netbird_subject"]; got != "recorded" {
		t.Fatalf("netbird_subject = %v, want recorded", got)
	}
	if len(ledger.Recorded) != 1 || ledger.Recorded[0] != "x5-probe-1" {
		t.Fatalf("ledger recorded %v, want [x5-probe-1]", ledger.Recorded)
	}
}

// A ledger that cannot record stops the revoke before the registry: the
// machine stays readable and the retry records it.
func TestMachineRevoke_LedgerFailureLeavesRegistryUntouched(t *testing.T) {
	mgmt, _ := newMgmtFleet(t, "GALAXY-SENSOR-FEED")
	ledger := &api.MachineLedgerFake{RecordErr: errors.New("connection refused")}
	ts, reg := newLedgerServer(t, mgmt.URL, ledger)
	_ = reg.SetMachineGrant(t.Context(), "alice", 1, "usareur-af", "", "op")
	anchor := enrollForRevoke(t, ts, "x5-probe-2", "alice")

	resp := doJSON(t, &http.Client{}, "DELETE", ts.URL+"/api/machines/"+anchor, "dev-operator-key", nil)
	if resp.StatusCode != http.StatusBadGateway {
		t.Fatalf("revoke with a failing ledger: status=%d, want 502; body=%s", resp.StatusCode, mustReadBody(t, resp))
	}
	if _, err := reg.MachineByAnchor(t.Context(), anchor); err != nil {
		t.Fatalf("machine not readable after the refused revoke: %v", err)
	}
	ledger.RecordErr = nil
	resp = doJSON(t, &http.Client{}, "DELETE", ts.URL+"/api/machines/"+anchor, "dev-operator-key", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("retry: status=%d body=%s", resp.StatusCode, mustReadBody(t, resp))
	}
}

// The mint refuses a machine that stands revoked in NetBird's ledger, and
// mints nothing at the mgmt server.
func TestMachineEnroll_RefusesAMachineRevokedInNetbirdsLedger(t *testing.T) {
	mgmt, fleet := newMgmtFleet(t, "GALAXY-SENSOR-FEED")
	ledger := &api.MachineLedgerFake{Revoked: map[string]bool{"x5-probe-3": true}}
	ts, reg := newLedgerServer(t, mgmt.URL, ledger)
	_ = reg.SetMachineGrant(t.Context(), "alice", 2, "usareur-af", "", "op")

	resp := doJSON(t, &http.Client{}, "POST", ts.URL+"/api/machines/enroll", "dev-operator-key", map[string]any{
		"machine_handle": "x5-probe-3", "node_class": "SENSOR-FEED", "autonomy": "remote", "custodian": "alice",
	})
	if resp.StatusCode != http.StatusConflict {
		t.Fatalf("enroll of a revoked machine: status=%d, want 409; body=%s", resp.StatusCode, mustReadBody(t, resp))
	}
	if code := mustReadJSON(t, resp)["code"]; code != "machine_revoked" {
		t.Fatalf("code = %v, want machine_revoked", code)
	}
	if k, _ := fleet.counts(); k != 0 {
		t.Fatalf("the mgmt server holds %d keys, want 0", k)
	}
	// Another machine still enrolls.
	if a := enrollForRevoke(t, ts, "x5-probe-4", "alice"); a == "" {
		t.Fatal("an unrevoked machine did not enroll")
	}
}

// Without a ledger the revoke says so.
func TestMachineRevoke_WithoutLedgerSaysNotConfigured(t *testing.T) {
	mgmt, _ := newMgmtFleet(t, "GALAXY-SENSOR-FEED")
	ts, reg := newLedgerServer(t, mgmt.URL, nil)
	_ = reg.SetMachineGrant(t.Context(), "alice", 1, "usareur-af", "", "op")
	anchor := enrollForRevoke(t, ts, "x5-probe-5", "alice")
	resp := doJSON(t, &http.Client{}, "DELETE", ts.URL+"/api/machines/"+anchor, "dev-operator-key", nil)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("revoke: status=%d body=%s", resp.StatusCode, mustReadBody(t, resp))
	}
	if got := mustReadJSON(t, resp)["netbird_subject"]; got != "not_configured" {
		t.Fatalf("netbird_subject = %v, want not_configured", got)
	}
}
