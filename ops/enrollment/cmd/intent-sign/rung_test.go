package main

import (
	"flag"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// On rung prod a development CA is refused before its key is opened; on rung
// dev the same call goes on to the key, which is not there.
func TestAProductionGoatnetRefusesADevelopmentCA(t *testing.T) {
	dir := t.TempDir()
	intent := filepath.Join(dir, "intent.json")
	if err := os.WriteFile(intent, []byte(`{"format":"goat-intent-v1","ca_id":"dev-zagros-ca"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	args, set := os.Args, flag.CommandLine
	t.Cleanup(func() { os.Args, flag.CommandLine = args, set })
	for rung, want := range map[string]string{"prod": "GB-696", "dev": "open age identity"} {
		flag.CommandLine = flag.NewFlagSet("intent-sign", flag.ContinueOnError)
		os.Args = []string{"intent-sign", "--intent", intent, "--root-key", filepath.Join(dir, "ca.key.age"),
			"--age-identity", filepath.Join(dir, "keys.txt"), "--goatnet-rung", rung}
		if err := run(); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("rung %s: got %v, want an error holding %q", rung, err, want)
		}
	}
}
