package registry

import "testing"

// The partition harness's X8 scenarios (portal-x8-first-multipub-both-sides,
// portal-x8-govern-reconcile-both-sides) compute these ids in shell, with
// sha256sum, as the portal does. These values are the shell's for the same
// inputs, so a change to either formula fails here instead of leaving the
// scenarios writing rows the portal no longer writes.
func TestX8DerivedIDsAreTheValuesTheHarnessComputes(t *testing.T) {
	if got, want := PoolHandleForOrg("h0c0d3d2b"), "92fe90f08e7deb8f"; got != want {
		t.Errorf("PoolHandleForOrg = %q, want %q (printf '%%s' goat-multipub-pool:h0c0d3d2b | sha256sum | cut -c1-16)", got, want)
	}
	if got, want := GovernAdminIDFor("h1c43e5b7", "b558d711bf6492e5fd32"), "gadm-4d618065a30dc2f9"; got != want {
		t.Errorf("GovernAdminIDFor = %q, want %q (gadm- and printf '%%s' goat-govern-admin:h1c43e5b7:b558d711bf6492e5fd32 | sha256sum | cut -c1-16)", got, want)
	}
}
