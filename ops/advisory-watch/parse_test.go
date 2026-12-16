package main

import (
	"reflect"
	"testing"
)

func TestCargoLockTakesRegistryPackagesOnly(t *testing.T) {
	lock := `version = 4

[[package]]
name = "zenoh"
version = "1.10.2"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "ab"

[[package]]
name = "goatbuilder"
version = "0.9.0"

[[package]]
name = "zenoh-link-tls"
version = "1.10.2"
source = "git+https://github.com/eclipse-zenoh/zenoh?rev=1#1"

[[package]]
name = "rustls"
version = "0.23.46"
source = "registry+https://github.com/rust-lang/crates.io-index"
dependencies = [
 "ring",
]
`
	got := parseCargoLock(lock)
	want := []Pkg{{"crates.io", "zenoh", "1.10.2"}, {"crates.io", "rustls", "0.23.46"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestGoModTakesEveryRequire(t *testing.T) {
	mod := `module github.com/usareur-af/goatcore/ops/x

go 1.26.12

require gopkg.in/yaml.v3 v3.0.1

require (
	github.com/netbirdio/netbird v0.85.0
	golang.org/x/net v0.64.0 // indirect
	// a comment line
)

replace example.org/a => ../a
`
	got := parseGoMod(mod)
	want := []Pkg{
		{"Go", "gopkg.in/yaml.v3", "v3.0.1"},
		{"Go", "github.com/netbirdio/netbird", "v0.85.0"},
		{"Go", "golang.org/x/net", "v0.64.0"},
		{"Go", "stdlib", "1.26.12"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestRequirementsTakesExactPinsOnly(t *testing.T) {
	req := `# pinned
pyyaml==6.0.4 \
    --hash=sha256:aa
Jinja2==3.1.6  # templating
requests>=2.0
-r other.txt
--index-url https://example.org/simple

eclipse-zenoh[extra]==1.10.2
`
	got := parseRequirements(req)
	want := []Pkg{{"PyPI", "pyyaml", "6.0.4"}, {"PyPI", "jinja2", "3.1.6"}, {"PyPI", "eclipse-zenoh", "1.10.2"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestPackageLockTakesNodeModules(t *testing.T) {
	lock := `{"lockfileVersion": 3, "packages": {
	  "": {"name": "ui", "version": "1.0.0"},
	  "node_modules/@eclipse-zenoh/zenoh-ts": {"version": "1.10.2"},
	  "node_modules/a/node_modules/b": {"version": "2.0.0"},
	  "node_modules/linked": {"link": true}
	}}`
	got, err := parsePackageLock(lock)
	if err != nil {
		t.Fatal(err)
	}
	want := []Pkg{{"npm", "@eclipse-zenoh/zenoh-ts", "1.10.2"}, {"npm", "b", "2.0.0"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestLockFileKinds(t *testing.T) {
	for path, want := range map[string]string{
		"crates/Cargo.lock":                       "cargo",
		"ops/admit-audit/go.mod":                  "gomod",
		"ops/serve/requirements.txt":              "requirements",
		"ops/x/requirements-spec-lint.txt":        "requirements",
		"ops/ui/package-lock.json":                "npm",
		"ops/ui/node_modules/x/package-lock.json": "",
		"ops/x/go.sum":                            "",
		"docs/requirements.md":                    "",
	} {
		if got := lockKind(path); got != want {
			t.Errorf("lockKind(%q) = %q, want %q", path, got, want)
		}
	}
}

func TestCVSS3BaseScore(t *testing.T) {
	for vec, want := range map[string]float64{
		"CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H": 9.8,
		"CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H": 10.0,
		"CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N": 6.5,
		"CVSS:3.0/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N": 1.8,
		"CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H": 7.5,
		"CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N": 0,
	} {
		got, ok := cvss3Score(vec)
		if !ok || got != want {
			t.Errorf("cvss3Score(%s) = %v, %v; want %v", vec, got, ok, want)
		}
	}
	if _, ok := cvss3Score("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"); ok {
		t.Error("a CVSS 4.0 vector is not scored as 3.x")
	}
	if _, ok := cvss3Score("CVSS:3.1/AV:N/AC:L"); ok {
		t.Error("an incomplete vector is not scored")
	}
}

func TestSeverity(t *testing.T) {
	cases := []struct {
		name string
		v    Vuln
		want string
	}{
		{"GitHub's word", Vuln{DatabaseSpecific: map[string]any{"severity": "CRITICAL"}}, "critical"},
		{"moderate is medium", Vuln{DatabaseSpecific: map[string]any{"severity": "MODERATE"}}, "medium"},
		{"CVSS 3 vector", Vuln{Severity: []Sev{{"CVSS_V3", "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H"}}}, "high"},
		{"low score", Vuln{Severity: []Sev{{"CVSS_V3", "CVSS:3.0/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N"}}}, "low"},
		{"nothing to read", Vuln{Severity: []Sev{{"CVSS_V4", "CVSS:4.0/AV:N"}}}, "unknown"},
	}
	for _, c := range cases {
		if got := severityOf(c.v); got != c.want {
			t.Errorf("%s: got %q, want %q", c.name, got, c.want)
		}
	}
}

func TestComponentOfASource(t *testing.T) {
	known := map[string]bool{"admit-audit": true, "goat-relay": true, "snitch": true}
	over := map[string][]string{"crates/": {"goatbuilder-cli"}}
	for path, want := range map[string][]string{
		"ops/admit-audit/go.mod":           {"admit-audit"},
		"goat-relay/Cargo.lock":            {"goat-relay"},
		"crates/Cargo.lock":                {"goatbuilder-cli"},
		"ops/unknown-tool/go.mod":          nil,
		"ops/snitch/web/package-lock.json": {"snitch"},
	} {
		if got := componentsOf(path, known, over); !reflect.DeepEqual(got, want) {
			t.Errorf("componentsOf(%q) = %v, want %v", path, got, want)
		}
	}
}
