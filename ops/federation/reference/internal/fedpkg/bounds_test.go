package fedpkg

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// A document is read before its signature is checked (§4, Bounds). Each input
// here is about 1 MiB and each is answered at once.
func decodeTimed(t *testing.T, doc string) error {
	t.Helper()
	start := time.Now()
	_, err := DecodeJSON([]byte(doc))
	if took := time.Since(start); took > 2*time.Second {
		t.Fatalf("%d bytes took %s", len(doc), took)
	}
	return err
}

func TestDecodeBounds(t *testing.T) {
	nested := func(levels int) string {
		return strings.Repeat(`{"a":`, levels) + "1" + strings.Repeat("}", levels)
	}
	if err := decodeTimed(t, nested(MaxDepth)); err != nil {
		t.Fatalf("%d levels: %v", MaxDepth, err)
	}
	for name, doc := range map[string]string{
		"one level too deep":  nested(MaxDepth + 1),
		"a megabyte of [":     `{"a":` + strings.Repeat("[", MaxDocumentBytes-16),
		"over the size bound": `{"a":"` + strings.Repeat("x", MaxDocumentBytes) + `"}`,
		"too many values":     `{"a":[` + strings.Repeat("1,", MaxValues) + `1]}`,
	} {
		err := decodeTimed(t, doc)
		if err == nil || !strings.Contains(err.Error(), "§4") {
			t.Errorf("%s: %v", name, err)
		}
	}
	if err := decodeTimed(t, `{"a":[`+strings.Repeat("1,", MaxValues-8)+`1]}`); err != nil {
		t.Errorf("inside the value bound: %v", err)
	}
}

// A receive limit below 1 is refused when the package is read.
func TestReceiveLimitBelowOneIsRefused(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "vectors", "compose-full", "package-xab.canonical.json"))
	if err != nil {
		t.Fatal(err)
	}
	good := string(raw)
	for _, name := range acceptKeys {
		at := strings.Index(good, `"`+name+`":`)
		if at < 0 {
			t.Fatalf("the vector no longer carries %s", name)
		}
		at += len(name) + 3
		end := at + strings.IndexAny(good[at:], ",}")
		for _, bad := range []string{"0", "-1", "-9007199254740991"} {
			p, err := Load([]byte(good[:at] + bad + good[end:]))
			if err != nil {
				t.Fatalf("%s %s: %v", name, bad, err)
			}
			found := false
			for _, f := range p.structure() {
				if f.Code == "data_offer."+name {
					found = true
				}
			}
			if !found {
				t.Errorf("%s = %s: accepted", name, bad)
			}
		}
		p, err := Load([]byte(good[:at] + "1" + good[end:]))
		if err != nil {
			t.Fatal(err)
		}
		for _, f := range p.structure() {
			if f.Code == "data_offer."+name {
				t.Errorf("%s = 1: refused: %s", name, f.Msg)
			}
		}
	}
}
