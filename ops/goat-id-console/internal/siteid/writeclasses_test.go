package siteid

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"
)

func TestParseWriteClasses(t *testing.T) {
	for _, tc := range []struct {
		in   string
		want string
	}{
		{"", "none"}, {"  ", "none"}, {"2", "2"}, {" 2 , 1 ", "1,2"}, {"1,2,3,4,5", "1,2,3,4,5"}, {"3,3", "3"}, {"1,,2", "1,2"},
	} {
		w, err := ParseWriteClasses(tc.in)
		if err != nil || w.String() != tc.want {
			t.Errorf("ParseWriteClasses(%q) = %q, %v; want %q", tc.in, w.String(), err, tc.want)
		}
	}
	for _, bad := range []string{"0", "6", "two", "1;2", "-1", "1.5"} {
		if _, err := ParseWriteClasses(bad); err == nil || !strings.Contains(err.Error(), EnvWriteClasses) {
			t.Errorf("ParseWriteClasses(%q): err = %v, want a refusal naming %s", bad, err, EnvWriteClasses)
		}
	}
	w := OpenClasses(2, 4, 9)
	if !w.Open(2) || !w.Open(4) || w.Open(1) || w.Open(0) || w.Open(9) {
		t.Errorf("OpenClasses(2, 4, 9) = %q", w.String())
	}
}

func TestWriteClassesFromEnv(t *testing.T) {
	t.Setenv(EnvWriteClasses, "1,2")
	if w, err := WriteClassesFromEnv(); err != nil || w.String() != "1,2" {
		t.Fatalf("got %q, %v", w.String(), err)
	}
	t.Setenv(EnvWriteClasses, "7")
	if _, err := WriteClassesFromEnv(); err == nil {
		t.Fatal("class 7: want a refusal")
	}
}

func TestLogWriteClasses(t *testing.T) {
	var buf bytes.Buffer
	l := slog.New(slog.NewTextHandler(&buf, nil))
	LogWriteClasses(l, Identity{}, WriteClasses{})
	if buf.Len() != 0 {
		t.Fatalf("single-site with nothing set logged %q", buf.String())
	}
	LogWriteClasses(l, Identity{}, OpenClasses(2))
	if !strings.Contains(buf.String(), "set and ignored") {
		t.Fatalf("single-site with a list: %q", buf.String())
	}
	buf.Reset()
	LogWriteClasses(l, Identity{Site: "site_a", Hub: "site_a"}, OpenClasses(2))
	if !strings.Contains(buf.String(), "the hub and accepts every write") || !strings.Contains(buf.String(), "open_at_every_site=2") {
		t.Fatalf("hub: %q", buf.String())
	}
	buf.Reset()
	LogWriteClasses(l, Identity{Site: "site_b", Hub: "site_a"}, WriteClasses{})
	if !strings.Contains(buf.String(), "not the hub and refuses") || !strings.Contains(buf.String(), "open_at_every_site=none") {
		t.Fatalf("non-hub: %q", buf.String())
	}
}
