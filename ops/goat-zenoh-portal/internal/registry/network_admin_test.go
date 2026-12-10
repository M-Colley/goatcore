package registry

// ADR 1113 — the NETWORK node-class and the delegated network-admin entitlement.
//
// The property under test is the fail-closed one: an entitlement that is
// site-scoped, never granted by a migration, never granted without a site, and
// never granted implicitly by a routine quota change.

import (
	"context"
	"testing"
)

func TestNetworkNodeClassIsInfraAndDelegable(t *testing.T) {
	if !ValidNodeClass("NETWORK") {
		t.Fatal("ValidNodeClass(NETWORK) = false, want true")
	}
	if !IsInfraNodeClass("NETWORK") {
		t.Error("IsInfraNodeClass(NETWORK) = false — NETWORK shapes the substrate and must stay infra-classified")
	}
	if !IsDelegableInfraNodeClass("NETWORK") {
		t.Error("IsDelegableInfraNodeClass(NETWORK) = false, want true")
	}
	// The other infra classes must NOT become delegable by accident. This is the
	// assertion that fails loudly if someone widens the set without an ADR.
	for _, nc := range []string{"MGMT-HOST", "ZENOH", "SNITCH", "SERVICES"} {
		if IsDelegableInfraNodeClass(nc) {
			t.Errorf("IsDelegableInfraNodeClass(%q) = true — only NETWORK and EDGE-SERVER are delegable (ADR 1113, ADR 1216)", nc)
		}
	}
	// Function classes are not infra and not delegable-infra.
	for _, nc := range []string{"SENSOR", "EFFECTOR", "PROCESSOR", "PLATFORM"} {
		if IsDelegableInfraNodeClass(nc) {
			t.Errorf("IsDelegableInfraNodeClass(%q) = true, want false (function classes use the quota path)", nc)
		}
	}
}

func TestSetNetworkAdminFailsClosed(t *testing.T) {
	reg := testRegistry(t)
	ctx := context.Background()

	// No grant at all → refuse. The entitlement extends a grant; it never mints one.
	if err := reg.SetNetworkAdmin(ctx, "riley", true, "operator"); err == nil {
		t.Error("SetNetworkAdmin on a custodian with no grant succeeded; want refusal")
	}

	// A grant with no site → refuse, because the entitlement is site-scoped and an
	// unscoped network admin is exactly the unbounded authority this avoids.
	if err := reg.SetMachineGrant(ctx, "riley", 5, "usareur-af", "", "operator"); err != nil {
		t.Fatalf("seed grant without site: %v", err)
	}
	if err := reg.SetNetworkAdmin(ctx, "riley", true, "operator"); err == nil {
		t.Error("SetNetworkAdmin on a site-less grant succeeded; want refusal")
	}
	g, err := reg.MachineGrantFor(ctx, "riley")
	if err != nil {
		t.Fatalf("read grant: %v", err)
	}
	if g.NetworkAdmin {
		t.Fatal("network_admin set despite the refusal — the write must not land")
	}

	// With a site, the grant takes.
	if err := reg.SetMachineGrant(ctx, "riley", 5, "usareur-af", "harbor", "operator"); err != nil {
		t.Fatalf("seed grant with site: %v", err)
	}
	if err := reg.SetNetworkAdmin(ctx, "riley", true, "operator"); err != nil {
		t.Fatalf("SetNetworkAdmin on a sited grant: %v", err)
	}
	g, err = reg.MachineGrantFor(ctx, "riley")
	if err != nil {
		t.Fatalf("read grant: %v", err)
	}
	if !g.NetworkAdmin {
		t.Error("network_admin not persisted")
	}
	if g.Site != "harbor" {
		t.Errorf("site = %q, want harbor (the entitlement's bound)", g.Site)
	}

	// Revocable.
	if err := reg.SetNetworkAdmin(ctx, "riley", false, "operator"); err != nil {
		t.Fatalf("clear entitlement: %v", err)
	}
	if g, _ = reg.MachineGrantFor(ctx, "riley"); g.NetworkAdmin {
		t.Error("entitlement survived an explicit clear")
	}
}

// A routine quota adjustment must not silently grant or revoke the entitlement —
// they are separate authorities on purpose (SetMachineGrant vs SetNetworkAdmin).
func TestQuotaChangeDoesNotDisturbNetworkAdmin(t *testing.T) {
	reg := testRegistry(t)
	ctx := context.Background()
	if err := reg.SetMachineGrant(ctx, "riley", 5, "usareur-af", "harbor", "operator"); err != nil {
		t.Fatalf("seed grant: %v", err)
	}
	if err := reg.SetNetworkAdmin(ctx, "riley", true, "operator"); err != nil {
		t.Fatalf("grant entitlement: %v", err)
	}
	if err := reg.SetMachineGrant(ctx, "riley", 12, "usareur-af", "harbor", "operator"); err != nil {
		t.Fatalf("adjust quota: %v", err)
	}
	g, err := reg.MachineGrantFor(ctx, "riley")
	if err != nil {
		t.Fatalf("read grant: %v", err)
	}
	if !g.NetworkAdmin {
		t.Error("a quota adjustment cleared the network-admin entitlement")
	}
	if g.Quota != 12 {
		t.Errorf("quota = %d, want 12", g.Quota)
	}
}

// A pre-existing grant (the migration case) must read as NOT entitled.
func TestLegacyGrantIsNotNetworkAdmin(t *testing.T) {
	reg := testRegistry(t)
	ctx := context.Background()
	if err := reg.SetMachineGrant(ctx, "legacy", 3, "usareur-af", "galaxy-prod", "operator"); err != nil {
		t.Fatalf("seed grant: %v", err)
	}
	g, err := reg.MachineGrantFor(ctx, "legacy")
	if err != nil {
		t.Fatalf("read grant: %v", err)
	}
	if g.NetworkAdmin {
		t.Error("a grant created without the entitlement reads as entitled — migration default is not fail-closed")
	}
}

// asReplica runs stmt as Spock's apply writes another site's row
// (session_replication_role = replica, which fires only ALWAYS triggers).
func asReplica(t *testing.T, reg *Registry, stmt string, args ...any) {
	t.Helper()
	tx, err := reg.db.BeginTxx(t.Context(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(t.Context(), `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(t.Context(), stmt, args...); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}

// A removed entitlement is a portal.network_admin ledger row, and it holds:
// another site's later row for the same grant (here a quota change made
// before it saw the removal) does not bring network_admin back, and the
// ledger row arriving from another site turns it off. Granting it again
// reinstates it.
func TestNetworkAdminRemovalHoldsAcrossSites(t *testing.T) {
	reg := testRegistry(t)
	ctx := t.Context()
	for _, c := range []string{"riley", "sam"} {
		if err := reg.SetMachineGrant(ctx, c, 5, "usareur-af", "harbor", "operator"); err != nil {
			t.Fatalf("seed grant %s: %v", c, err)
		}
		if err := reg.SetNetworkAdmin(ctx, c, true, "operator"); err != nil {
			t.Fatalf("grant entitlement %s: %v", c, err)
		}
	}
	riley := reg.normalizeCustodian(ctx, "riley")
	sam := reg.normalizeCustodian(ctx, "sam")
	admin := func(c string) bool {
		t.Helper()
		g, err := reg.MachineGrantFor(ctx, c)
		if err != nil {
			t.Fatal(err)
		}
		return g.NetworkAdmin
	}

	if err := reg.SetNetworkAdmin(ctx, "riley", false, "operator"); err != nil {
		t.Fatalf("clear entitlement: %v", err)
	}
	var revoked bool
	if err := reg.db.GetContext(ctx, &revoked, `SELECT goat_revoked('portal.network_admin', $1)`, riley); err != nil {
		t.Fatal(err)
	}
	if !revoked {
		t.Fatal("clearing the entitlement wrote no portal.network_admin ledger row")
	}

	asReplica(t, reg, `UPDATE machine_grants SET network_admin = 1, quota = 9, granted_by = 'site_b', updated_at = updated_at + 1
	                    WHERE custodian = $1`, riley)
	if admin("riley") {
		t.Error("another site's later row brought back an entitlement the ledger holds removed")
	}
	if g, _ := reg.MachineGrantFor(ctx, "riley"); g.Quota != 9 {
		t.Errorf("quota = %d, want 9: the other site's quota change must still apply", g.Quota)
	}

	var before int64
	if err := reg.db.GetContext(ctx, &before, `SELECT updated_at FROM machine_grants WHERE custodian = $1`, sam); err != nil {
		t.Fatal(err)
	}
	asReplica(t, reg, `INSERT INTO goat_revocations (kind, subject_id, action, actor, site)
	                   VALUES ('portal.network_admin', $1, 'revoke', 'operator', 'site_b')`, sam)
	if admin("sam") {
		t.Error("the removal arriving from another site left the entitlement on")
	}
	var after int64
	if err := reg.db.GetContext(ctx, &after, `SELECT updated_at FROM machine_grants WHERE custodian = $1`, sam); err != nil {
		t.Fatal(err)
	}
	if after != before {
		t.Errorf("updated_at moved from %d to %d: applying the removal must change network_admin only", before, after)
	}

	if err := reg.SetNetworkAdmin(ctx, "riley", true, "operator"); err != nil {
		t.Fatalf("grant again: %v", err)
	}
	if !admin("riley") {
		t.Error("granting the entitlement again did not take")
	}
}
