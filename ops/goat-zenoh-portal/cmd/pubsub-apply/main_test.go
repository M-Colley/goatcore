package main

import (
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// TestNoRunWideApprovalFlag: pubsub-apply has no flag that approves
// vendors. A vendor's approval comes from its own vendor.yaml, so an
// invocation that still passes -auto-approve is refused (exit 2) before
// the state repo is read or the portal is contacted.
func TestNoRunWideApprovalFlag(t *testing.T) {
	bin := filepath.Join(t.TempDir(), "pubsub-apply")
	if out, err := exec.Command("go", "build", "-o", bin, ".").CombinedOutput(); err != nil {
		t.Fatalf("build: %v\n%s", err, out)
	}
	for _, arg := range []string{"-auto-approve", "-auto-approve=true", "--auto-approve=false"} {
		cmd := exec.Command(bin, "-from", t.TempDir(), "-api-key", "k", "-portal-url", "http://192.0.2.1:1", arg)
		out, err := cmd.CombinedOutput()
		ee, ok := err.(*exec.ExitError)
		if !ok || ee.ExitCode() != 2 {
			t.Errorf("%s: want exit 2, got %v\n%s", arg, err, out)
		}
		if !strings.Contains(string(out), "flag provided but not defined: -auto-approve") {
			t.Errorf("%s: refusal does not name the flag:\n%s", arg, out)
		}
	}
}
