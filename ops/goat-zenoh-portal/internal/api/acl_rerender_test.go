package api_test

// Each site renders its router config from its own registry. An org approved
// at another site reaches this registry by replication, with no approval here
// to trigger a render, so the portal re-renders on a timer (inventory row P42).

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/api"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

const rerenderBase = `{
  access_control: {
    rules: [
      // BEGIN: per-vendor write rules
      // END: per-vendor write rules
    ],
    subjects: [
      // BEGIN: per-vendor subjects
      // END: per-vendor subjects
    ],
    policies: [
      // BEGIN: per-vendor policies
      // END: per-vendor policies
    ],
  },
  plugins: { storage_manager: { storages: {
        // BEGIN: per-vendor storages
        // END: per-vendor storages
  } } },
}
`

func TestACLReRendersAnOrgApprovedElsewhere(t *testing.T) {
	reg, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = reg.Close() })
	dir := t.TempDir()
	cfg := filepath.Join(dir, "config.json5")
	if err := os.WriteFile(cfg, []byte(rerenderBase), 0o644); err != nil {
		t.Fatal(err)
	}
	r := &acl.Renderer{ConfigPath: cfg, StorageDirPrefix: filepath.Join(dir, "rocksdb"), ReloadFake: true}

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	go api.KeepACLRendered(ctx, reg, r, 20*time.Millisecond)

	// The row as replication applies it: written straight to the table, no
	// handler, no render call.
	if _, err := reg.DB().ExecContext(t.Context(),
		`INSERT INTO vendors (prefix, display_name, approved_at, approver, created_at) VALUES ('orgelsewhere', 'x', 1, 'hub', 1)`); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(5 * time.Second)
	for {
		b, err := os.ReadFile(cfg)
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(string(b), `"trial-peer-w-orgelsewhere"`) {
			return
		}
		if time.Now().After(deadline) {
			t.Fatal("the router config never gained the org approved elsewhere")
		}
		time.Sleep(20 * time.Millisecond)
	}
}
