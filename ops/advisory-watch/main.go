// advisory-watch checks every package goat ships against the published advisories
// (ADR 1340, decision 4). It reads the repository's main branch through the GitHub API:
// each lock file (Cargo.lock, go.mod, requirements*.txt, package-lock.json) and the
// upstream releases named in ops/advisory-watch/sources.yaml. It asks OSV about each
// package and CISA's known exploited list about each advisory. A critical, high or
// exploited advisory becomes an Alertmanager alert with the component's mitigation
// switch on it; any other advisory opens one GitHub issue. A private security report
// waiting in triage on the repository is paged too, without its text.
//
// Usage: advisory-watch [-dry-run]
//
// Environment:
//
//	ADVISORY_WATCH_REPO              owner/name of the repository (required)
//	ADVISORY_WATCH_TOKEN_FILE        file holding a GitHub token that reads the repository,
//	                                 its security advisories, and writes issues (required)
//	ADVISORY_WATCH_ALERTMANAGER_URL  Alertmanager base URL (required)
//	ADVISORY_WATCH_REF               branch to read (main)
//	ADVISORY_WATCH_ALERT_TTL         how long an alert stands without a new run (15m)
//	ADVISORY_WATCH_ISSUE_LABEL       label on the issues it opens and reads (advisory-watch)
//	ADVISORY_WATCH_GITHUB_API, ADVISORY_WATCH_OSV_API, ADVISORY_WATCH_KEV_URL
//	                                 the public services, for a mirror
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"net/http"
	"os"
	"strings"
	"time"
)

func configFrom(getenv func(string) string) (Config, error) {
	or := func(k, def string) string {
		if v := getenv(k); v != "" {
			return v
		}
		return def
	}
	c := Config{
		Repo:            getenv("ADVISORY_WATCH_REPO"),
		Ref:             or("ADVISORY_WATCH_REF", "main"),
		GitHubAPI:       or("ADVISORY_WATCH_GITHUB_API", "https://api.github.com"),
		OSVAPI:          or("ADVISORY_WATCH_OSV_API", "https://api.osv.dev"),
		KEVURL:          or("ADVISORY_WATCH_KEV_URL", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"),
		AlertmanagerURL: getenv("ADVISORY_WATCH_ALERTMANAGER_URL"),
		IssueLabel:      or("ADVISORY_WATCH_ISSUE_LABEL", "advisory-watch"),
	}
	var missing []string
	if c.Repo == "" {
		missing = append(missing, "ADVISORY_WATCH_REPO (owner/name)")
	} else if owner, name, ok := strings.Cut(c.Repo, "/"); !ok || owner == "" || name == "" || strings.Contains(name, "/") {
		return c, fmt.Errorf("ADVISORY_WATCH_REPO is %q; set it to owner/name", c.Repo)
	}
	tokenFile := getenv("ADVISORY_WATCH_TOKEN_FILE")
	if tokenFile == "" {
		missing = append(missing, "ADVISORY_WATCH_TOKEN_FILE (a file holding a GitHub token)")
	}
	if c.AlertmanagerURL == "" {
		missing = append(missing, "ADVISORY_WATCH_ALERTMANAGER_URL (Alertmanager base URL)")
	}
	if len(missing) > 0 {
		return c, errors.New("set " + strings.Join(missing, ", "))
	}
	ttl, err := time.ParseDuration(or("ADVISORY_WATCH_ALERT_TTL", "15m"))
	if err != nil || ttl <= 0 {
		return c, fmt.Errorf("ADVISORY_WATCH_ALERT_TTL is %q; set a positive duration such as 15m", getenv("ADVISORY_WATCH_ALERT_TTL"))
	}
	c.AlertTTL = ttl
	b, err := os.ReadFile(tokenFile)
	if err != nil {
		return c, fmt.Errorf("ADVISORY_WATCH_TOKEN_FILE: %w", err)
	}
	if c.Token = strings.TrimSpace(string(b)); c.Token == "" {
		return c, fmt.Errorf("ADVISORY_WATCH_TOKEN_FILE: %s is empty", tokenFile)
	}
	return c, nil
}

func main() {
	dry := flag.Bool("dry-run", false, "read and decide, print the alerts and issues, send nothing")
	flag.Parse()
	if err := requireFIPS(); err != nil {
		fmt.Fprintln(os.Stderr, "advisory-watch:", err)
		os.Exit(2)
	}
	cfg, err := configFrom(os.Getenv)
	if err != nil {
		fmt.Fprintln(os.Stderr, "advisory-watch:", err)
		os.Exit(2)
	}
	cfg.DryRun = *dry
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	rep, err := Run(ctx, cfg, &http.Client{Timeout: time.Minute}, time.Now().UTC())
	if err != nil {
		fmt.Fprintln(os.Stderr, "advisory-watch:", err)
		os.Exit(1)
	}
	if cfg.DryRun {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		if err := enc.Encode(map[string]any{"alerts": rep.Alerts, "issues": rep.Issues}); err != nil {
			fmt.Fprintln(os.Stderr, "advisory-watch:", err)
			os.Exit(1)
		}
	}
	fmt.Printf("advisory-watch: %d paged, %d issues opened (dry run: %t)\n", rep.Paged, rep.IssuesOpened, cfg.DryRun)
}
