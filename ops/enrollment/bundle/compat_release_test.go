// SPDX-License-Identifier: Apache-2.0

//go:build contractgates

package bundle

// The enrollment bundle against the last goatcore release (ADR 1315, gate
// 4). It needs the release tags in the checkout (`fetch-depth: 0` in CI):
//
//	cd ops/enrollment && go test -count=1 -tags contractgates -run Compat ./bundle/

import (
	"go/ast"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

const bundleDir = "ops/enrollment/bundle"

func git(t *testing.T, args ...string) string {
	t.Helper()
	out, err := exec.Command("git", args...).Output()
	if err != nil {
		msg := err.Error()
		if ee, ok := err.(*exec.ExitError); ok {
			msg = string(ee.Stderr)
		}
		t.Fatalf("git %s: %s", strings.Join(args, " "), msg)
	}
	return string(out)
}

// lastRelease is the newest goatcore/v<x.y.z> tag reachable from HEAD and
// not on HEAD itself, so a tag push compares the new release with the one
// before it; a -rc.N tag is not a release.
func lastRelease(t *testing.T) string {
	t.Helper()
	best, bestV := "", [3]int{-1}
	for _, tag := range strings.Fields(git(t, "tag", "--merged", "HEAD", "--no-contains", "HEAD", "--list", "goatcore/v*")) {
		parts := strings.Split(strings.TrimPrefix(tag, "goatcore/v"), ".")
		if len(parts) != 3 {
			continue
		}
		var v [3]int
		ok := true
		for i, p := range parts {
			n, err := strconv.Atoi(p)
			ok = ok && err == nil
			v[i] = n
		}
		if ok && (v[0] > bestV[0] || v[0] == bestV[0] && (v[1] > bestV[1] || v[1] == bestV[1] && v[2] > bestV[2])) {
			best, bestV = tag, v
		}
	}
	if best == "" {
		t.Fatal("no goatcore/v<x.y.z> tag reachable from HEAD: fetch the tags (git fetch --tags, or fetch-depth: 0)")
	}
	return best
}

// releaseDecls reads the package's type declarations at tag; nil when the
// package did not exist there.
func releaseDecls(t *testing.T, tag string) map[string][]byte {
	t.Helper()
	top := strings.TrimSpace(git(t, "rev-parse", "--show-toplevel"))
	srcs := map[string][]byte{}
	for _, p := range strings.Fields(git(t, "-C", top, "ls-tree", "--name-only", tag, bundleDir+"/")) {
		if strings.HasSuffix(p, ".go") && !strings.HasSuffix(p, "_test.go") {
			srcs[p] = []byte(git(t, "-C", top, "show", tag+":"+p))
		}
	}
	if len(srcs) == 0 {
		return nil
	}
	return srcs
}

func headDecls(t *testing.T) map[string][]byte {
	t.Helper()
	ents, err := os.ReadDir(".")
	if err != nil {
		t.Fatal(err)
	}
	srcs := map[string][]byte{}
	for _, e := range ents {
		n := e.Name()
		if strings.HasSuffix(n, ".go") && !strings.HasSuffix(n, "_test.go") {
			b, err := os.ReadFile(n)
			if err != nil {
				t.Fatal(err)
			}
			srcs[n] = b
		}
	}
	return srcs
}

// The last release has a fixture, and the fixture sets every key the
// release declares, so the round trip covers each of them.
func TestCompatLastReleaseHasAFullFixture(t *testing.T) {
	tag := lastRelease(t)
	srcs := releaseDecls(t, tag)
	if srcs == nil {
		t.Logf("%s has no %s: the bundle is new since that release", tag, bundleDir)
		return
	}
	f := filepath.Join("testdata", "compat", strings.ReplaceAll(tag, "/", "-")+".cbor")
	data, err := os.ReadFile(f)
	if err != nil {
		t.Fatalf("no fixture for %s, the last release: run %s/testdata/compat/record.sh %s and commit %s/%s",
			tag, bundleDir, tag, bundleDir, filepath.ToSlash(f))
	}
	rel, err := typeDecls(srcs)
	if err != nil {
		t.Fatal(err)
	}
	have := cborPaths(t, data)
	d := &wireDiff{rel: rel, head: rel, seen: map[[2]string]bool{}}
	for _, p := range d.keyPaths(rel["EnrollmentBundle"], "") {
		if _, ok := have[p]; !ok {
			t.Errorf("%s does not set %s, which %s declares: record it again with record.sh", f, p, tag)
		}
	}
}

// keyPaths lists every cbor key path a struct type declares, a slice's
// element at index 0, as cborPaths names them.
func (d *wireDiff) keyPaths(e ast.Expr, prefix string) []string {
	switch e := e.(type) {
	case *ast.Ident:
		if decl, ok := d.rel[e.Name]; ok {
			return d.keyPaths(decl, prefix)
		}
	case *ast.StarExpr:
		return d.keyPaths(e.X, prefix)
	case *ast.ArrayType:
		if id, ok := e.Elt.(*ast.Ident); ok && canonical(id.Name) == "uint8" {
			return nil
		}
		return d.keyPaths(e.Elt, prefix+"[0]")
	case *ast.StructType:
		var out []string
		for k, f := range d.wireFields(prefix, e) {
			if k == "_" {
				continue
			}
			p := k
			if prefix != "" {
				p = prefix + "." + k
			}
			out = append(out, p)
			out = append(out, d.keyPaths(f.typ, p)...)
		}
		return out
	}
	return nil
}

// Old reads new: every key the last release reads keeps its wire type.
func TestCompatLastReleaseReadsHEAD(t *testing.T) {
	tag := lastRelease(t)
	srcs := releaseDecls(t, tag)
	if srcs == nil {
		t.Logf("%s has no %s: the bundle is new since that release", tag, bundleDir)
		return
	}
	rel, err := typeDecls(srcs)
	if err != nil {
		t.Fatal(err)
	}
	head, err := typeDecls(headDecls(t))
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range compareWire(rel, head, "EnrollmentBundle") {
		t.Errorf("%s reads HEAD's bundle differently: %s", tag, p)
	}
}
