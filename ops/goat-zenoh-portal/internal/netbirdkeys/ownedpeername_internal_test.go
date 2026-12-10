package netbirdkeys

import "testing"

// `auto_peer_name` is a PREFIX: the patched mgmt image renders the joining peer
// as "<auto_peer_name>-<hostname>", so a machine minted as "machine-<handle>"
// never appears as "<handle>". CutMachine must not match on exact equality
// against the bare handle: that finds nothing, deletes the setup key and reports
// a clean mesh cut while the peer keeps its groups and its reach.
func TestOwnedPeerName(t *testing.T) {
	cases := []struct {
		name    string   // the peer name on the mesh
		handle  string   // the registry machine handle
		longer  []string // other machine keys beginning with machine-<handle>-
		want    bool
		because string
	}{
		{"machine-rtr-gw-1-gw-pi-1", "rtr-gw-1", nil, true,
			"the shape the mgmt image actually produces"},
		{"machine-octo-pod-test-machine-octo-pod-test-machine", "octo-pod-test-machine", nil, true,
			"handle and hostname identical, so the handle appears twice"},
		{"machine-sam-baxter-1-sam-baxter-1", "sam-baxter-1", nil, true,
			"same shape, different machine"},
		{"gw-lab-001", "gw-lab-001", nil, true,
			"renamed to the bare handle by hand — the documented workaround, still has to cut"},
		{"machine-pod-lab-001", "pod-lab-001", nil, true,
			"auto_peer_name with no hostname appended"},

		// The reason the trailing hyphen is in the implementation.
		{"machine-gw-11-thor", "gw-1", nil, false,
			"handle gw-1 must NOT claim gw-11 — cutting the wrong machine is worse than not cutting"},
		{"machine-rtr-gw-10-x", "rtr-gw-1", nil, false,
			"same trap one digit further out"},

		// A handle may contain '-': machine gw-1's key and peers begin
		// machine-gw-, so gw's cut must leave them to gw-1.
		{"machine-gw-1-thor", "gw", []string{"machine-gw-1"}, false,
			"machine gw-1's peer is gw-1's, the longest handle winning"},
		{"machine-gw-1", "gw", []string{"machine-gw-1"}, false,
			"machine gw-1's peer with no hostname appended"},
		{"machine-gw-laptop", "gw", []string{"machine-gw-1"}, true,
			"gw's own peer, beside a machine gw-1"},
		{"machine-gw-1-thor", "gw", nil, true,
			"with no key named machine-gw-1, the name is gw's peer on host 1-thor"},

		{"guestshell", "gw-lab-001", nil, false, "an unrelated peer is not owned"},
		{"", "gw-lab-001", nil, false, "empty name owns nothing"},
	}

	for _, c := range cases {
		t.Run(c.name+"/"+c.handle, func(t *testing.T) {
			got := ownedPeerName(c.name, "machine-"+c.handle, c.handle, c.longer)
			if got != c.want {
				t.Errorf("ownedPeerName(%q, machine-%s, %s) = %v, want %v — %s",
					c.name, c.handle, c.handle, got, c.want, c.because)
			}
		})
	}
}
