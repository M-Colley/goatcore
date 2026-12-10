package main

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"
)

func TestParseSiteIdentity(t *testing.T) {
	for _, tc := range []struct {
		name, site, hub string
		want            siteIdentity
		errHas          string
	}{
		{name: "both unset is single-site", want: siteIdentity{}},
		{name: "blank values are unset", site: "  ", hub: "\t", want: siteIdentity{}},
		{name: "a site that is not the hub", site: "site_b", hub: "site_a", want: siteIdentity{Site: "site_b", Hub: "site_a"}},
		{name: "the hub", site: " site_a ", hub: "site_a", want: siteIdentity{Site: "site_a", Hub: "site_a"}},
		{name: "site without hub is refused", site: "site_b", errHas: envHubSite + " is not"},
		{name: "hub without site is refused", hub: "site_a", errHas: envSite + " is not"},
		{name: "a site that is not a node name is refused", site: "site b", hub: "site_a", errHas: envSite + "="},
		{name: "a hub that is not a node name is refused", site: "site_b", hub: "site;a", errHas: envHubSite + "="},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := parseSiteIdentity(tc.site, tc.hub)
			if tc.errHas != "" {
				if err == nil || !strings.Contains(err.Error(), tc.errHas) {
					t.Fatalf("parseSiteIdentity(%q, %q) error = %v, want one containing %q", tc.site, tc.hub, err, tc.errHas)
				}
				return
			}
			if err != nil {
				t.Fatalf("parseSiteIdentity(%q, %q): %v", tc.site, tc.hub, err)
			}
			if got != tc.want {
				t.Fatalf("parseSiteIdentity(%q, %q) = %+v, want %+v", tc.site, tc.hub, got, tc.want)
			}
		})
	}
}

func TestSiteIdentityFromEnv(t *testing.T) {
	t.Setenv(envSite, "")
	t.Setenv(envHubSite, "")
	if id, err := siteIdentityFromEnv(); err != nil || !id.SingleSite() || id.IsHub() {
		t.Fatalf("unset: got %+v, %v; want single-site", id, err)
	}
	t.Setenv(envSite, "site_b")
	if _, err := siteIdentityFromEnv(); err == nil {
		t.Fatal("only GOAT_SITE set: want a refusal")
	}
	t.Setenv(envHubSite, "site_a")
	id, err := siteIdentityFromEnv()
	if err != nil || id.SingleSite() || id.IsHub() {
		t.Fatalf("site_b under hub site_a: got %+v, %v", id, err)
	}
	t.Setenv(envSite, "site_a")
	if id, err := siteIdentityFromEnv(); err != nil || !id.IsHub() {
		t.Fatalf("site_a under hub site_a: got %+v, %v; want the hub", id, err)
	}
}

func TestSiteIdentityLog(t *testing.T) {
	var buf bytes.Buffer
	l := slog.New(slog.NewTextHandler(&buf, nil))
	siteIdentity{}.Log(l)
	if !strings.Contains(buf.String(), "single-site") {
		t.Fatalf("single-site line missing: %s", buf.String())
	}
	buf.Reset()
	siteIdentity{Site: "site_b", Hub: "site_a"}.Log(l)
	if out := buf.String(); !strings.Contains(out, "site=site_b") || !strings.Contains(out, "hub=site_a") || !strings.Contains(out, "is_hub=false") {
		t.Fatalf("site line missing a field: %s", out)
	}
}
