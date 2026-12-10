package main

import (
	"context"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// rr3pSite is a per-uuid registry recorded as site in a goatnet whose hub is
// site_a, with one slot assigned, and a bundle directory holding that slot's
// onboarding tarball: what rr3p-reissue --apply records as a leaf.
func rr3pSite(t *testing.T, site string) (dsn, bundles string, anchor string) {
	t.Helper()
	dsn = registrytest.SiteDSN(t, site, "site_a")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	ctx := context.Background()
	if _, err := r.InitializeSlotPool(ctx, "rr3p-hub", 2); err != nil {
		t.Fatal(err)
	}
	anchor = registry.SlotAnchor("rr3p-hub", 0)
	// The assignment as it arrives from the slot's owner by replication: the
	// store's owner checks do not run on it.
	if _, err := r.DB().ExecContext(ctx, `BEGIN; SET LOCAL session_replication_role = replica;
		UPDATE slots SET assigned_to = 'p0', assigned_at = 1 WHERE slot_id = '`+anchor+`'; COMMIT`); err != nil {
		t.Fatal(err)
	}
	bundles = t.TempDir()
	registrytest.WriteBundle(t, bundles, "goat-onboarding-"+anchor+"-1.tar.gz", anchor+"-cert.pem", anchor, 0xabc,
		time.Now().Add(100*24*time.Hour).Truncate(time.Second))
	return dsn, bundles, anchor
}

func rr3pApply(dsn, bundles string) error {
	return cmdRR3PReissue([]string{"--apply", "--identity-model", "per-uuid-slot-pool",
		"--db-dsn", dsn, "--vendor-bundle-dir", bundles, "--acl-config", ""})
}

// Inventory P46, class 5: rr3p-reissue records the leaves it reads from the
// onboarding tarballs on this site's disk, which runs at the hub only. The
// command reads whether it is at the hub from the registry (portal_at_hub(),
// the installer's hub and site record), not from a flag. Away from the hub
// --apply refuses with GB-569 before it writes anything: every table of the
// registry is as it was. At the hub it records the tarball's leaf.
func TestRR3PReissueRunsAtTheHubOnly(t *testing.T) {
	away, bundles, _ := rr3pSite(t, "site_b")
	before := registrytest.TableDigests(t, away)
	err := rr3pApply(away, bundles)
	if err == nil || !strings.Contains(err.Error(), "rr3p-reissue refuses (GB-569)") {
		t.Fatalf("rr3p-reissue --apply at site_b, hub site_a: %v, want the GB-569 refusal", err)
	}
	if after := registrytest.TableDigests(t, away); !maps.Equal(before, after) {
		t.Fatal("refused rr3p-reissue changed the registry at site_b")
	}

	hub, bundles, anchor := rr3pSite(t, "site_a")
	if err := rr3pApply(hub, bundles); err != nil {
		t.Fatalf("rr3p-reissue --apply at the hub: %v", err)
	}
	r, err := registry.OpenExisting(hub)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	leaves, err := r.SlotLeaves(context.Background(), anchor)
	if err != nil || len(leaves) != 1 || leaves[0].Serial != "0abc" {
		t.Fatalf("leaves recorded at the hub = %+v, %v; want the tarball's one leaf", leaves, err)
	}
}
