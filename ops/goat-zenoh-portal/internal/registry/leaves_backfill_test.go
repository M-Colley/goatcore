package registry_test

import (
	"context"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// Migration step 2: leaves still in onboarding tarballs are recorded with
// their serial and validity; a tarball without a slot leaf is skipped.
func TestBundleLeafBackfill(t *testing.T) {
	ctx := context.Background()
	r := open(t)
	if _, err := r.InitializeSlotPool(ctx, "bf-test", 2); err != nil {
		t.Fatal(err)
	}
	a0 := registry.SlotAnchor("bf-test", 0)
	if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET assigned_to='p0', assigned_at=1 WHERE slot_id=$1`, a0); err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	exp := time.Now().Add(100 * 24 * time.Hour).Truncate(time.Second)
	registrytest.WriteBundle(t, dir, "goat-onboarding-"+a0+"-1.tar.gz", a0+"-cert.pem", a0, 0xabc, exp)
	registrytest.WriteBundle(t, dir, "goat-onboarding-other.tar.gz", "vendor-cert.pem", "acme-trial-peer", 1, exp)
	registrytest.WriteBundle(t, dir, "goat-onboarding-unknown.tar.gz", "ffffffffffffffffffffffffffffffff-cert.pem", "ffffffffffffffffffffffffffffffff", 2, exp)
	leaves, skipped, err := registry.ReadBundleLeaves(dir)
	if err != nil || len(leaves) != 2 || skipped != 1 {
		t.Fatalf("ReadBundleLeaves = %d leaves, %d skipped, %v; want 2, 1", len(leaves), skipped, err)
	}
	n, err := r.RecordBundleLeaves(ctx, leaves)
	if err != nil || n != 1 {
		t.Fatalf("RecordBundleLeaves = %d, %v; want 1 (the off-pool anchor ignored)", n, err)
	}
	got, _ := r.SlotLeaves(ctx, a0)
	if len(got) != 1 || got[0].Serial != "0abc" || got[0].NotAfter != exp.Unix() || got[0].SupersededAt != nil {
		t.Fatalf("recorded leaf = %+v", got)
	}
	if n, _ := r.RecordBundleLeaves(ctx, leaves); n != 0 {
		t.Fatalf("second run added %d, want 0", n)
	}
}
