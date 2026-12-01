// This file reads which site of a goatnet this process runs at, and which
// site is the goatnet's hub (ADR 1165; docs/design/island-mode-multi-writer.md
// §9.1 P5).
//
// Two environment variables carry it, the same pair in the portal, the id
// console and the onboard-runner:
//
//	GOAT_SITE      this site's Spock node name (for example site_a)
//	GOAT_HUB_SITE  the Spock node name of the goatnet's hub (goatnet_hub_site, ADR 1205 D1)
//
// With both unset the process runs single-site, exactly as it did before the
// variables existed. With only one set it refuses to start: a site that does
// not know the hub, or a hub named without a site, cannot decide which records
// it owns.
package main

import (
	"fmt"
	"log/slog"
	"os"
	"regexp"
	"strings"
)

// The environment variables.
const (
	envSite    = "GOAT_SITE"
	envHubSite = "GOAT_HUB_SITE"
)

// siteIdentity is this process's site and the goatnet's hub. The zero value is
// single-site.
type siteIdentity struct {
	// Site is this site's Spock node name; empty when single-site.
	Site string
	// Hub is the hub's Spock node name; empty when single-site.
	Hub string
}

// siteNodeName is what a Spock node name may hold here: the names the roles derive are
// letters, digits and underscores; a dot or a hyphen is accepted so a goatnet
// that named its nodes otherwise is not refused.
var siteNodeName = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,63}$`)

// parseSiteIdentity validates the two values. Both empty is single-site. Exactly one set,
// or a value that is not a node name, is an error that names the variable.
func parseSiteIdentity(site, hub string) (siteIdentity, error) {
	site, hub = strings.TrimSpace(site), strings.TrimSpace(hub)
	switch {
	case site == "" && hub == "":
		return siteIdentity{}, nil
	case site == "":
		return siteIdentity{}, fmt.Errorf("%s is set (%q) and %s is not: set both, or neither to run single-site", envHubSite, hub, envSite)
	case hub == "":
		return siteIdentity{}, fmt.Errorf("%s is set (%q) and %s is not: set both, or neither to run single-site", envSite, site, envHubSite)
	}
	if !siteNodeName.MatchString(site) {
		return siteIdentity{}, fmt.Errorf("%s=%q is not a Spock node name (letters, digits, '_', '.', '-'; at most 63 characters)", envSite, site)
	}
	if !siteNodeName.MatchString(hub) {
		return siteIdentity{}, fmt.Errorf("%s=%q is not a Spock node name (letters, digits, '_', '.', '-'; at most 63 characters)", envHubSite, hub)
	}
	return siteIdentity{Site: site, Hub: hub}, nil
}

// siteIdentityFromEnv reads GOAT_SITE and GOAT_HUB_SITE.
func siteIdentityFromEnv() (siteIdentity, error) {
	return parseSiteIdentity(os.Getenv(envSite), os.Getenv(envHubSite))
}

// SingleSite reports whether no site is configured.
func (i siteIdentity) SingleSite() bool { return i.Site == "" }

// IsHub reports whether this site is the goatnet's hub. False when single-site.
func (i siteIdentity) IsHub() bool { return i.Site != "" && i.Site == i.Hub }

// Log writes the one start-up line that states the site and the hub, or that
// the process runs single-site.
func (i siteIdentity) Log(l *slog.Logger) {
	if i.SingleSite() {
		l.Info("site identity: single-site (GOAT_SITE and GOAT_HUB_SITE are unset)")
		return
	}
	l.Info("site identity", "site", i.Site, "hub", i.Hub, "is_hub", i.IsHub())
}
