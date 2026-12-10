package siteid

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"
)

func TestParse(t *testing.T) {
	for _, tc := range []struct {
		name, site, hub string
		want            Identity
		errHas          string
	}{
		{name: "both unset is single-site", want: Identity{}},
		{name: "blank values are unset", site: "  ", hub: "\t", want: Identity{}},
		{name: "a site that is not the hub", site: "site_b", hub: "site_a", want: Identity{Site: "site_b", Hub: "site_a"}},
		{name: "the hub", site: " site_a ", hub: "site_a", want: Identity{Site: "site_a", Hub: "site_a"}},
		{name: "site without hub is refused", site: "site_b", errHas: EnvHub + " is not"},
		{name: "hub without site is refused", hub: "site_a", errHas: EnvSite + " is not"},
		{name: "a site that is not a node name is refused", site: "site b", hub: "site_a", errHas: EnvSite + "="},
		{name: "a hub that is not a node name is refused", site: "site_b", hub: "site;a", errHas: EnvHub + "="},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := Parse(tc.site, tc.hub)
			if tc.errHas != "" {
				if err == nil || !strings.Contains(err.Error(), tc.errHas) {
					t.Fatalf("Parse(%q, %q) error = %v, want one containing %q", tc.site, tc.hub, err, tc.errHas)
				}
				return
			}
			if err != nil {
				t.Fatalf("Parse(%q, %q): %v", tc.site, tc.hub, err)
			}
			if got != tc.want {
				t.Fatalf("Parse(%q, %q) = %+v, want %+v", tc.site, tc.hub, got, tc.want)
			}
		})
	}
}

func TestFromEnv(t *testing.T) {
	t.Setenv(EnvSite, "")
	t.Setenv(EnvHub, "")
	if id, err := FromEnv(); err != nil || !id.SingleSite() || id.IsHub() {
		t.Fatalf("unset: got %+v, %v; want single-site", id, err)
	}
	t.Setenv(EnvSite, "site_b")
	if _, err := FromEnv(); err == nil {
		t.Fatal("only GOAT_SITE set: want a refusal")
	}
	t.Setenv(EnvHub, "site_a")
	id, err := FromEnv()
	if err != nil || id.SingleSite() || id.IsHub() {
		t.Fatalf("site_b under hub site_a: got %+v, %v", id, err)
	}
	t.Setenv(EnvSite, "site_a")
	if id, err := FromEnv(); err != nil || !id.IsHub() {
		t.Fatalf("site_a under hub site_a: got %+v, %v; want the hub", id, err)
	}
}

func TestLogStatesSiteAndHubOrSingleSite(t *testing.T) {
	var buf bytes.Buffer
	l := slog.New(slog.NewTextHandler(&buf, nil))
	Identity{}.Log(l)
	if !strings.Contains(buf.String(), "single-site") {
		t.Fatalf("single-site line missing: %s", buf.String())
	}
	buf.Reset()
	Identity{Site: "site_b", Hub: "site_a"}.Log(l)
	if out := buf.String(); !strings.Contains(out, "site=site_b") || !strings.Contains(out, "hub=site_a") || !strings.Contains(out, "is_hub=false") {
		t.Fatalf("site line missing a field: %s", out)
	}
}
