package main

import (
	"maps"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pubsubstate"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// Inventory S3, class 5: the export runs at the hub only. The tool reads
// whether it is at the hub from the registry (portal_at_hub(), the
// installer's hub and site record), not from anything the caller passes.
// Away from the hub it refuses with GB-568 before it writes anything: no
// output directory, no schema store directory, no change in the registry.
// At the hub it writes the state repository.
func TestExportRunsAtTheHubOnly(t *testing.T) {
	away := registrytest.SiteDSN(t, "site_b", "site_a")
	before := registrytest.TableDigests(t, away)
	dir := t.TempDir()
	out, schemas := filepath.Join(dir, "out"), filepath.Join(dir, "schemas")

	err := run([]string{"--dsn", away, "--schema-dir", schemas, "--out-dir", out})
	if err == nil || !strings.Contains(err.Error(), "pubsub-export refuses (GB-568)") {
		t.Fatalf("export at site_b, hub site_a: %v, want the GB-568 refusal", err)
	}
	for _, p := range []string{out, schemas} {
		if _, err := os.Stat(p); !os.IsNotExist(err) {
			t.Fatalf("refused export left %s (stat: %v)", p, err)
		}
	}
	if after := registrytest.TableDigests(t, away); !maps.Equal(before, after) {
		t.Fatal("refused export changed the registry at site_b")
	}

	hub := registrytest.SiteDSN(t, "site_a", "site_a")
	if err := run([]string{"--dsn", hub, "--schema-dir", schemas, "--out-dir", out}); err != nil {
		t.Fatalf("export at the hub: %v", err)
	}
	if _, err := os.Stat(filepath.Join(out, pubsubstate.ManifestFile)); err != nil {
		t.Fatalf("export at the hub wrote no manifest: %v", err)
	}
}
