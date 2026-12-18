package ca

import (
	"flag"
	"strings"
	"testing"
)

func TestRefuseDevelopmentCA(t *testing.T) {
	for _, c := range []struct {
		name, rung, id string
		keyInFile      bool
		want           string // "" passes
	}{
		{"production, dev- id", "prod", "dev-zagros-ca-ecdsa-2026-12-05", true, `starts with "dev-"`},
		{"production, dev- id in hardware", "prod", "dev-zagros-ca-ecdsa-2026-12-05", false, `starts with "dev-"`},
		{"production, key in a file under another id", "prod", "zagros-ca-ecdsa-2026-12-05", true, "private key is a file"},
		{"production, production CA", "prod", "prod-zagros-ca-ecdsa-2026-12-05", false, ""},
		{"development", "dev", "dev-zagros-ca-ecdsa-2026-12-05", true, ""},
		{"pre-production", "preprod", "dev-zagros-ca-ecdsa-2026-12-05", true, ""},
		{"on no rung", "lab", "dev-zagros-ca-ecdsa-2026-12-05", true, ""},
		{"not declared", "", "dev-zagros-ca-ecdsa-2026-12-05", true, ""},
		{"surrounding space", " prod\n", "dev-zagros-ca-ecdsa-2026-12-05", true, "GB-696"},
		{"misspelled", "production", "prod-zagros-ca-ecdsa-2026-12-05", false, "is not one of"},
	} {
		t.Run(c.name, func(t *testing.T) {
			err := RefuseDevelopmentCA(c.rung, c.id, c.keyInFile)
			if c.want == "" {
				if err != nil {
					t.Fatalf("refused: %v", err)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("got %v, want an error holding %q", err, c.want)
			}
		})
	}
}

func TestRungFlagTakesTheEnvironmentAndAFlagWins(t *testing.T) {
	t.Setenv(RungEnv, "prod")
	fs := flag.NewFlagSet("t", flag.ContinueOnError)
	rung := RungFlag(fs)
	if err := fs.Parse(nil); err != nil || *rung != "prod" {
		t.Fatalf("from the environment: %q, %v", *rung, err)
	}
	if err := fs.Parse([]string{"--goatnet-rung", "dev"}); err != nil || *rung != "dev" {
		t.Fatalf("from the flag: %q, %v", *rung, err)
	}
}
