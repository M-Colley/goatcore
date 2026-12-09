// SPDX-License-Identifier: Apache-2.0

package bundle

// The enrollment bundle against its releases (ADR 1315, gate 4).
//
// New reads old: testdata/compat holds one bundle per goatcore release,
// written by that release's Marshal with every field set (record.sh). HEAD
// must read each and write back the same bytes; otherwise a bundle the
// release signed fails Verify at HEAD, since Verify re-encodes the payload.
//
// Old reads new: compareWire compares the release's struct declarations,
// read at its tag, with HEAD's. Every key the release knows must keep its
// wire type and its options. The release's decoder ignores a key it does not
// know, but its Verify re-encodes what it decoded, so a key HEAD writes that
// the release drops breaks the signature: HEAD may add a key only with
// omitempty, and only a bundle that leaves it unset verifies at the release.
// For the same reason omitempty is never added to or taken from a key: one
// side leaves a zero value out and the other writes it back.
// compat_release_test.go (build tag contractgates) runs it against the last
// release; the self-tests below run everywhere.

import (
	"bytes"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/fxamacker/cbor/v2"
)

func TestCompatEveryReleaseFixtureRoundTrips(t *testing.T) {
	files, err := filepath.Glob(filepath.Join("testdata", "compat", "*.cbor"))
	if err != nil {
		t.Fatal(err)
	}
	if len(files) == 0 {
		t.Fatal("no fixture under testdata/compat: record one with testdata/compat/record.sh goatcore/v<x.y.z>")
	}
	for _, f := range files {
		t.Run(filepath.Base(f), func(t *testing.T) {
			want, err := os.ReadFile(f)
			if err != nil {
				t.Fatal(err)
			}
			b, err := Unmarshal(want)
			if err != nil {
				t.Fatalf("HEAD cannot read the bundle this release wrote: %v", err)
			}
			got, err := b.Marshal()
			if err != nil {
				t.Fatalf("HEAD cannot encode the bundle it read: %v", err)
			}
			if !bytes.Equal(got, want) {
				t.Errorf("HEAD does not write back the bundle this release wrote, so a bundle the release signed fails Verify at HEAD:\n%s",
					cborDiff(t, want, got))
			}
		})
	}
}

// A later release may add a key; HEAD is that release's old reader.
func TestCompatHEADReadsPastAKeyItDoesNotKnow(t *testing.T) {
	data, err := cbor.Marshal(map[string]any{
		"version":                        uint64(Version),
		"device_id":                      "d",
		"a_key_from_a_later_release_zzz": "x",
	})
	if err != nil {
		t.Fatal(err)
	}
	b, err := Unmarshal(data)
	if err != nil {
		t.Fatalf("HEAD refuses a bundle holding a key it does not know: %v", err)
	}
	if b.DeviceID != "d" {
		t.Fatalf("device_id = %q, want d", b.DeviceID)
	}
}

// cborDiff names the keys whose values differ between two encodings.
func cborDiff(t *testing.T, want, got []byte) string {
	t.Helper()
	w, g := cborPaths(t, want), cborPaths(t, got)
	var out []string
	for k, v := range w {
		switch gv, ok := g[k]; {
		case !ok:
			out = append(out, fmt.Sprintf("  %s: gone at HEAD", k))
		case gv != v:
			out = append(out, fmt.Sprintf("  %s: release %s, HEAD %s", k, v, gv))
		}
	}
	for k := range g {
		if _, ok := w[k]; !ok {
			out = append(out, fmt.Sprintf("  %s: added by HEAD, with no omitempty", k))
		}
	}
	if len(out) == 0 {
		out = append(out, "  same keys and values, different bytes (encoding options changed)")
	}
	sort.Strings(out)
	return strings.Join(out, "\n")
}

// cborPaths decodes data generically and returns every map key's path with
// its value printed; a path of a map or array holds "".
func cborPaths(t *testing.T, data []byte) map[string]string {
	t.Helper()
	var v any
	if err := cbor.Unmarshal(data, &v); err != nil {
		t.Fatalf("generic decode: %v", err)
	}
	out := map[string]string{}
	var walk func(string, any)
	walk = func(p string, v any) {
		switch v := v.(type) {
		case map[any]any:
			if p != "" {
				out[p] = ""
			}
			for k, e := range v {
				kp := fmt.Sprint(k)
				if p != "" {
					kp = p + "." + kp
				}
				walk(kp, e)
			}
		case []any:
			out[p] = ""
			for i, e := range v {
				walk(fmt.Sprintf("%s[%d]", p, i), e)
			}
		default:
			out[p] = fmt.Sprintf("%#v", v)
		}
	}
	walk("", v)
	return out
}

// typeDecls parses Go sources and returns their type declarations by name.
func typeDecls(srcs map[string][]byte) (map[string]ast.Expr, error) {
	fset := token.NewFileSet()
	out := map[string]ast.Expr{}
	for name, src := range srcs {
		f, err := parser.ParseFile(fset, name, src, parser.SkipObjectResolution)
		if err != nil {
			return nil, err
		}
		for _, d := range f.Decls {
			g, ok := d.(*ast.GenDecl)
			if !ok || g.Tok != token.TYPE {
				continue
			}
			for _, s := range g.Specs {
				ts := s.(*ast.TypeSpec)
				out[ts.Name.Name] = ts.Type
			}
		}
	}
	return out, nil
}

// compareWire lists what a reader built from rel's declarations would read
// differently in a bundle encoded from head's, starting at type root. A
// named type of the package is compared by what it declares, so a rename
// that keeps the wire shape passes.
func compareWire(rel, head map[string]ast.Expr, root string) []string {
	d := &wireDiff{rel: rel, head: head, seen: map[[2]string]bool{}}
	h, ok := head[root]
	if !ok {
		return []string{root + ": not declared at HEAD"}
	}
	d.expr(root, rel[root], h)
	return d.problems
}

type wireDiff struct {
	rel, head map[string]ast.Expr
	seen      map[[2]string]bool
	problems  []string
}

func (d *wireDiff) fail(path, format string, a ...any) {
	d.problems = append(d.problems, path+": "+fmt.Sprintf(format, a...))
}

var predeclared = map[string]string{"byte": "uint8", "rune": "int32"}

func (d *wireDiff) expr(path string, r, h ast.Expr) {
	d.cmp(path, r, h, types.ExprString(r), types.ExprString(h))
}

// cmp compares r and h; rName and hName are their types as declared, for
// the message, when a named type of the package has been resolved.
func (d *wireDiff) cmp(path string, r, h ast.Expr, rName, hName string) {
	ri, rLocal := r.(*ast.Ident)
	hi, hLocal := h.(*ast.Ident)
	rLocal = rLocal && d.rel[ri.Name] != nil
	hLocal = hLocal && d.head[hi.Name] != nil
	if rLocal || hLocal {
		var key [2]string
		if rLocal {
			key[0], r = ri.Name, d.rel[ri.Name]
			rName = underlying(rName, r)
		}
		if hLocal {
			key[1], h = hi.Name, d.head[hi.Name]
			hName = underlying(hName, h)
		}
		if d.seen[key] {
			return
		}
		d.seen[key] = true
		d.cmp(path, r, h, rName, hName)
		return
	}
	mismatch := func() {
		d.fail(path, "type %s at the release, %s at HEAD: a type never changes in place", rName, hName)
	}
	switch r := r.(type) {
	case *ast.Ident:
		h, ok := h.(*ast.Ident)
		if !ok || canonical(r.Name) != canonical(h.Name) {
			mismatch()
		}
	case *ast.ArrayType:
		h, ok := h.(*ast.ArrayType)
		if !ok || (r.Len == nil) != (h.Len == nil) || (r.Len != nil && types.ExprString(r.Len) != types.ExprString(h.Len)) {
			mismatch()
			return
		}
		d.expr(path+"[]", r.Elt, h.Elt)
	case *ast.StarExpr:
		h, ok := h.(*ast.StarExpr)
		if !ok {
			mismatch()
			return
		}
		d.expr(path, r.X, h.X)
	case *ast.MapType:
		h, ok := h.(*ast.MapType)
		if !ok {
			mismatch()
			return
		}
		d.expr(path+"{key}", r.Key, h.Key)
		d.expr(path+"{value}", r.Value, h.Value)
	case *ast.StructType:
		h, ok := h.(*ast.StructType)
		if !ok {
			mismatch()
			return
		}
		d.fields(path, r, h)
	default:
		if types.ExprString(r) != types.ExprString(h) {
			mismatch()
		}
	}
}

// underlying names a named type with what it declares, "Kind (string)";
// a struct keeps its name alone.
func underlying(name string, decl ast.Expr) string {
	if _, ok := decl.(*ast.StructType); ok {
		return name
	}
	return name + " (" + types.ExprString(decl) + ")"
}

func canonical(name string) string {
	if c, ok := predeclared[name]; ok {
		return c
	}
	return name
}

type wireField struct {
	typ  ast.Expr
	opts string // options after the key: omitempty, omitzero, keyasint
}

// wireFields returns a struct's fields by cbor key; the key "_" holds the
// struct's own options (toarray, keyasint) when it declares any.
func (d *wireDiff) wireFields(path string, s *ast.StructType) map[string]wireField {
	out := map[string]wireField{}
	for _, f := range s.Fields.List {
		tag := ""
		if f.Tag != nil {
			raw, err := strconv.Unquote(f.Tag.Value)
			if err != nil {
				d.fail(path, "struct tag %s: %v", f.Tag.Value, err)
				continue
			}
			tag = reflect.StructTag(raw).Get("cbor")
		}
		name, opts, _ := strings.Cut(tag, ",")
		if len(f.Names) == 0 {
			d.fail(path, "embedded field %s: the gate compares named fields only", types.ExprString(f.Type))
			continue
		}
		for _, n := range f.Names {
			switch {
			case n.Name == "_":
				out["_"] = wireField{opts: opts}
			case !n.IsExported() || name == "-":
			case name == "":
				out[n.Name] = wireField{typ: f.Type, opts: opts}
			default:
				out[name] = wireField{typ: f.Type, opts: opts}
			}
		}
	}
	return out
}

func (d *wireDiff) fields(path string, r, h *ast.StructType) {
	rf, hf := d.wireFields(path, r), d.wireFields(path, h)
	if rf["_"].opts != hf["_"].opts {
		d.fail(path, "struct options %q at the release, %q at HEAD", rf["_"].opts, hf["_"].opts)
	}
	keys := make([]string, 0, len(rf))
	for k := range rf {
		if k != "_" {
			keys = append(keys, k)
		}
	}
	sort.Strings(keys)
	for _, k := range keys {
		p := path + "." + k
		h, ok := hf[k]
		if !ok {
			d.fail(p, "the release reads this key and HEAD no longer writes it; a field is deprecated before it is removed")
			continue
		}
		if rf[k].opts != h.opts {
			d.fail(p, "options %q at the release, %q at HEAD; the side with omitempty leaves a zero value out, the other writes it back before Verify, so the signature fails", rf[k].opts, h.opts)
		}
		d.expr(p, rf[k].typ, h.typ)
	}
	added := make([]string, 0, len(hf))
	for k, f := range hf {
		if _, ok := rf[k]; !ok && k != "_" && !omits(f.opts) {
			added = append(added, k)
		}
	}
	sort.Strings(added)
	for _, k := range added {
		d.fail(path+"."+k, "HEAD adds this key without omitempty; the release drops a key it does not know and its Verify re-encodes what it decoded, so a HEAD bundle fails Verify at the release")
	}
}

// omits reports whether the options leave a zero value out of the encoding.
func omits(opts string) bool {
	for _, o := range strings.Split(opts, ",") {
		if o == "omitempty" || o == "omitzero" {
			return true
		}
	}
	return false
}

const compatBase = `package bundle
import "time"
type Kind string
type Endpoint struct {
	Addr string ` + "`cbor:\"addr\"`" + `
	Kind Kind   ` + "`cbor:\"kind\"`" + `
}
type EnrollmentBundle struct {
	Version   uint8      ` + "`cbor:\"version\"`" + `
	Endpoints []Endpoint ` + "`cbor:\"known_endpoints\"`" + `
	IssuedAt  time.Time  ` + "`cbor:\"issued_at\"`" + `
	Key       []byte     ` + "`cbor:\"key,omitempty\"`" + `
	internal  string
}
`

func TestCompatWireComparerSelfTest(t *testing.T) {
	cases := []struct {
		name, from, to, want string
	}{
		{"same", "", "", ""},
		{"added key with omitempty", "\tinternal  string\n", "\tinternal  string\n\tExtra string `cbor:\"extra,omitempty\"`\n", ""},
		{"added key", "\tinternal  string\n", "\tinternal  string\n\tExtra string `cbor:\"extra\"`\n", "EnrollmentBundle.extra: HEAD adds this key without omitempty"},
		{"nested key added", "\tKind Kind   `cbor:\"kind\"`\n", "\tKind Kind   `cbor:\"kind\"`\n\tZone string `cbor:\"zone\"`\n", "EnrollmentBundle.known_endpoints[].zone: HEAD adds this key without omitempty"},
		{"Go field renamed, key kept", "\tKey       []byte", "\tPubkey    []byte", ""},
		{"named type renamed", "Endpoint", "Peer", ""},
		{"named type inlined", "\tKind Kind   ", "\tKind string ", ""},
		{"byte spelled uint8", "Key       []byte", "Key       []uint8", ""},
		{"unexported field removed", "\tinternal  string\n", "", ""},
		{"omitempty added", "`cbor:\"version\"`", "`cbor:\"version,omitempty\"`", "EnrollmentBundle.version: options \"\" at the release, \"omitempty\" at HEAD"},
		{"omitempty removed", "`cbor:\"key,omitempty\"`", "`cbor:\"key\"`", "EnrollmentBundle.key: options \"omitempty\" at the release, \"\" at HEAD"},
		{"key removed", "\tKey       []byte     `cbor:\"key,omitempty\"`\n", "", "EnrollmentBundle.key: the release reads this key"},
		{"key renamed", "`cbor:\"key,omitempty\"`", "`cbor:\"pubkey,omitempty\"`", "EnrollmentBundle.key: the release reads this key"},
		{"type changed", "Version   uint8", "Version   uint16", "EnrollmentBundle.version: type uint8 at the release, uint16 at HEAD"},
		{"named type's underlying changed", "type Kind string", "type Kind int", "EnrollmentBundle.known_endpoints[].kind: type Kind (string) at the release, Kind (int) at HEAD"},
		{"nested key removed", "\tAddr string `cbor:\"addr\"`\n", "", "EnrollmentBundle.known_endpoints[].addr: the release reads this key"},
		{"slice became single", "Endpoints []Endpoint", "Endpoints Endpoint  ", "EnrollmentBundle.known_endpoints: type []Endpoint at the release, Endpoint at HEAD"},
		{"pointer added", "IssuedAt  time.Time", "IssuedAt  *time.Time", "EnrollmentBundle.issued_at: type time.Time at the release, *time.Time at HEAD"},
		{"toarray added", "type Endpoint struct {\n", "type Endpoint struct {\n\t_ struct{} `cbor:\",toarray\"`\n", "EnrollmentBundle.known_endpoints[]: struct options \"\" at the release, \"toarray\" at HEAD"},
	}
	parse := func(t *testing.T, src string) map[string]ast.Expr {
		t.Helper()
		decls, err := typeDecls(map[string][]byte{"bundle.go": []byte(src)})
		if err != nil {
			t.Fatalf("parse: %v\n%s", err, src)
		}
		return decls
	}
	rel := parse(t, compatBase)
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			src := compatBase
			if c.from != "" {
				if strings.Count(src, c.from) == 0 {
					t.Fatalf("case text %q is not in the base", c.from)
				}
				src = strings.ReplaceAll(src, c.from, c.to)
			}
			got := compareWire(rel, parse(t, src), "EnrollmentBundle")
			switch {
			case c.want == "" && len(got) > 0:
				t.Errorf("want pass, got %q", got)
			case c.want != "" && (len(got) != 1 || !strings.HasPrefix(got[0], c.want)):
				t.Errorf("want one problem starting %q, got %q", c.want, got)
			}
		})
	}
}
