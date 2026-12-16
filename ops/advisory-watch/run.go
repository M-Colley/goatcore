package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"time"

	"gopkg.in/yaml.v3"
)

// Config is everything one run needs. Every value comes from the environment (configFrom).
type Config struct {
	Repo            string // owner/name of the repository whose main is checked
	Ref             string
	Token           string
	GitHubAPI       string
	OSVAPI          string
	KEVURL          string
	AlertmanagerURL string
	AlertTTL        time.Duration
	IssueLabel      string
	DryRun          bool
}

// Alert is one Alertmanager v2 alert.
type Alert struct {
	Labels       map[string]string `json:"labels"`
	Annotations  map[string]string `json:"annotations"`
	StartsAt     time.Time         `json:"startsAt"`
	EndsAt       time.Time         `json:"endsAt"`
	GeneratorURL string            `json:"generatorURL,omitempty"`
}

// Report counts what a run sent, or in a dry run would have sent.
type Report struct {
	Paged        int
	IssuesOpened int
	Alerts       []Alert
	Issues       []Issue
}

// Issue is one GitHub issue the run opens.
type Issue struct {
	Title  string   `json:"title"`
	Body   string   `json:"body"`
	Labels []string `json:"labels"`
}

// stanza is the part of a fleet-pins mitigation stanza an alert carries.
type stanza struct {
	Exposure string `yaml:"exposure"`
	Switch   string `yaml:"switch"`
	Degrades string `yaml:"degrades"`
}

type pinFile struct {
	Components map[string]struct {
		Mitigation *stanza `yaml:"mitigation"`
	} `yaml:"components"`
}

// sourcesFile is ops/advisory-watch/sources.yaml: which components a lock file builds when
// its directory is not named as one, and the upstream releases goat builds from.
type sourcesFile struct {
	Upstreams map[string]struct {
		Ecosystem     string   `yaml:"ecosystem"`
		Package       string   `yaml:"package"`
		VersionPrefix string   `yaml:"version_prefix"`
		Deps          string   `yaml:"deps"`
		VersionFact   string   `yaml:"version_fact"`
		Components    []string `yaml:"components"`
	} `yaml:"upstreams"`
	Lockfiles map[string][]string `yaml:"lockfiles"`
	// NoLockFile names each component built in this repository from an upstream release
	// pinned in its Dockerfile, with no lock file of its own and no upstreams entry yet, and
	// says why. A component built here that is in none of the three is a test failure.
	NoLockFile map[string]string `yaml:"no_lock_file"`
}

// shipped is one package at one version, where it was read and what it is part of.
type shipped struct {
	Pkg
	Source     string
	Components []string
}

const (
	pinsPath    = "ops/pins/fleet-pins.yaml"
	sourcesPath = "ops/advisory-watch/sources.yaml"
	depsDir     = "ops/upstream/deps/"
	osvBatchMax = 1000
)

// Run reads the repository at cfg.Ref, asks OSV about every package it ships, and pages
// (an Alertmanager alert) for each advisory that is critical, high or known exploited in
// a fleet-pins component, and for each private security report in triage. It opens one issue for every other
// advisory that has none. Every read happens before anything is sent: a source that
// cannot be read fails the run and nothing is posted.
func Run(ctx context.Context, cfg Config, hc *http.Client, now time.Time) (Report, error) {
	c := &client{cfg: cfg, hc: hc}
	var rep Report

	tree, err := c.tree(ctx)
	if err != nil {
		return rep, err
	}
	var pins pinFile
	if err := c.yamlFile(ctx, pinsPath, &pins); err != nil {
		return rep, err
	}
	var src sourcesFile
	if err := c.yamlFile(ctx, sourcesPath, &src); err != nil {
		return rep, err
	}
	known := map[string]bool{}
	for name := range pins.Components {
		known[name] = true
	}
	for prefix, comps := range src.Lockfiles {
		for _, comp := range comps {
			if !known[comp] {
				return rep, fmt.Errorf("%s: lockfiles %q names %q, which %s does not list", sourcesPath, prefix, comp, pinsPath)
			}
		}
	}
	for comp := range src.NoLockFile {
		if !known[comp] {
			return rep, fmt.Errorf("%s: no_lock_file names %q, which %s does not list", sourcesPath, comp, pinsPath)
		}
	}

	var pkgs []shipped
	for _, p := range tree {
		kind := lockKind(p)
		if kind == "" {
			continue
		}
		body, err := c.file(ctx, p)
		if err != nil {
			return rep, err
		}
		found, err := parseLock(kind, body)
		if err != nil {
			return rep, fmt.Errorf("%s: %w", p, err)
		}
		comps := componentsOf(p, known, src.Lockfiles)
		for _, pk := range found {
			pkgs = append(pkgs, shipped{pk, p, comps})
		}
	}
	upNames := make([]string, 0, len(src.Upstreams))
	for name := range src.Upstreams {
		upNames = append(upNames, name)
	}
	sort.Strings(upNames)
	for _, name := range upNames {
		u := src.Upstreams[name]
		file := u.Deps
		if file == "" {
			file = name
		}
		p := depsDir + file + ".yaml"
		var dep struct {
			Version string            `yaml:"version"`
			Facts   map[string]string `yaml:"facts"`
		}
		if err := c.yamlFile(ctx, p, &dep); err != nil {
			return rep, err
		}
		if u.VersionFact != "" {
			dep.Version = dep.Facts[u.VersionFact]
		}
		if dep.Version == "" || u.Ecosystem == "" || u.Package == "" {
			return rep, fmt.Errorf("%s: upstream %q needs ecosystem and package, and %s a version", sourcesPath, name, p)
		}
		for _, comp := range u.Components {
			if !known[comp] {
				return rep, fmt.Errorf("%s: upstream %q names %q, which %s does not list", sourcesPath, name, comp, pinsPath)
			}
		}
		pkgs = append(pkgs, shipped{Pkg{u.Ecosystem, u.Package, withPrefix(u.VersionPrefix, dep.Version)}, p, u.Components})
	}

	hits, err := c.osvQuery(ctx, pkgs)
	if err != nil {
		return rep, err
	}
	vulns := map[string]Vuln{}
	for _, h := range hits {
		if _, ok := vulns[h.id]; ok {
			continue
		}
		v, err := c.osvVuln(ctx, h.id)
		if err != nil {
			return rep, err
		}
		vulns[h.id] = v
	}
	// The same flaw is often several records: a GO- or RUSTSEC- record that carries no
	// severity, and the GHSA or CVE record it aliases that does. Fetch the aliases too, so
	// each flaw is judged once, on everything known about it. An alias OSV does not hold
	// is skipped.
	hitIDs := make([]string, 0, len(vulns))
	for id := range vulns {
		hitIDs = append(hitIDs, id)
	}
	sort.Strings(hitIDs)
	for _, id := range hitIDs {
		for _, a := range vulns[id].Aliases {
			if _, ok := vulns[a]; ok {
				continue
			}
			v, err := c.osvVuln(ctx, a)
			if errors.Is(err, errNotInOSV) {
				continue
			}
			if err != nil {
				return rep, err
			}
			vulns[a] = v
		}
	}
	groupOf := foldAliases(vulns)
	kev, err := c.kev(ctx)
	if err != nil {
		return rep, err
	}
	triage, err := c.triage(ctx)
	if err != nil {
		return rep, err
	}
	existing, err := c.issueTitles(ctx)
	if err != nil {
		return rep, err
	}

	// One finding per flaw and component; a package no component claims is "".
	type key struct{ id, comp string }
	type finding struct {
		group *advisory
		where []shipped
		seen  map[string]bool
	}
	findings := map[key]*finding{}
	var order []key
	for _, h := range hits {
		g := groupOf[h.id]
		comps := h.pkg.Components
		if len(comps) == 0 {
			comps = []string{""}
		}
		for _, comp := range comps {
			k := key{g.ID, comp}
			if findings[k] == nil {
				findings[k] = &finding{group: g, seen: map[string]bool{}}
				order = append(order, k)
			}
			// A package that two records of one flaw both name is listed once.
			if w := h.pkg.Name + "@" + h.pkg.Version + "@" + h.pkg.Source; !findings[k].seen[w] {
				findings[k].seen[w] = true
				findings[k].where = append(findings[k].where, h.pkg)
			}
		}
	}
	sort.Slice(order, func(i, j int) bool {
		if order[i].id != order[j].id {
			return order[i].id < order[j].id
		}
		return order[i].comp < order[j].comp
	})

	for _, k := range order {
		f := findings[k]
		sev := f.group.severity()
		exploited := f.group.exploited(kev)
		// A page is for a component the goatnet runs; a package no component claims (a
		// test harness, a build tool) is an issue whatever its severity. A flaw in a
		// shipped component that no record rates pages too: unknown is not low.
		if k.comp != "" && (exploited || sev == "critical" || sev == "high" || sev == "unknown") {
			rep.Alerts = append(rep.Alerts, advisoryAlert(f.group, k.comp, sev, exploited, f.where, pins, now, cfg.AlertTTL))
			continue
		}
		// The flaw was seen if an issue names it by any of its ids: a flaw first published
		// as a CVE and later given a GHSA id keeps the one issue it has.
		title := issueTitle(k.id, k.comp)
		seen := existing[title]
		for _, id := range f.group.IDs {
			seen = seen || existing[issueTitle(id, k.comp)]
		}
		if seen {
			continue
		}
		existing[title] = true
		rep.Issues = append(rep.Issues, Issue{Title: title, Body: issueBody(f.group, k.comp, sev, f.where), Labels: []string{cfg.IssueLabel}})
	}
	for _, id := range triage {
		rep.Alerts = append(rep.Alerts, Alert{
			Labels: map[string]string{"alertname": "SecurityReportInTriage", "severity": "critical", "advisory": id},
			Annotations: map[string]string{
				"summary": fmt.Sprintf("A private security report, %s, waits in triage on %s. Read it there; its text is kept out of this alert.", id, cfg.Repo),
				"url":     "https://github.com/" + cfg.Repo + "/security/advisories/" + url.PathEscape(id),
			},
			StartsAt: now, EndsAt: now.Add(cfg.AlertTTL),
		})
	}
	rep.Paged, rep.IssuesOpened = len(rep.Alerts), len(rep.Issues)
	if cfg.DryRun {
		return rep, nil
	}

	if len(rep.Alerts) > 0 {
		if err := c.postAlerts(ctx, rep.Alerts); err != nil {
			return rep, err
		}
	}
	for i, is := range rep.Issues {
		if err := c.openIssue(ctx, is); err != nil {
			rep.IssuesOpened = i
			return rep, err
		}
	}
	return rep, nil
}

// issueTitle is the title of the issue for one advisory, and the key that stops a second
// issue for it: an issue with this title, for any id of the flaw, open or closed, means
// the advisory was seen.
func issueTitle(id, component string) string {
	if component == "" {
		return "advisory-watch: " + id
	}
	return "advisory-watch: " + id + " in " + component
}

// advisory is one flaw: every OSV record that names another as an alias, folded together.
type advisory struct {
	ID   string   // the name the page and the issue use: a GHSA id if one is held, else a CVE id, else the first id
	IDs  []string // every id of the flaw, sorted, the fetched records' and their aliases'
	recs []Vuln
}

var sevRank = map[string]int{"unknown": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

// severity is the highest any record of the flaw gives; unknown only when none rates it.
func (a *advisory) severity() string {
	best := "unknown"
	for _, v := range a.recs {
		if s := severityOf(v); sevRank[s] > sevRank[best] {
			best = s
		}
	}
	return best
}

func (a *advisory) exploited(kev map[string]bool) bool {
	for _, id := range a.IDs {
		if kev[id] {
			return true
		}
	}
	return false
}

func (a *advisory) summary() string {
	for _, v := range a.recs {
		if v.ID == a.ID && v.Summary != "" {
			return v.Summary
		}
	}
	for _, v := range a.recs {
		if v.Summary != "" {
			return v.Summary
		}
	}
	return "no summary given"
}

// aliases is every id of the flaw but the one it is named by.
func (a *advisory) aliases() []string {
	var out []string
	for _, id := range a.IDs {
		if id != a.ID {
			out = append(out, id)
		}
	}
	return out
}

// foldAliases groups the records into flaws: two records are one flaw when either names
// the other, or both name a third id. It maps every fetched record's id to its flaw.
func foldAliases(vulns map[string]Vuln) map[string]*advisory {
	parent := map[string]string{}
	var find func(string) string
	find = func(x string) string {
		if p, ok := parent[x]; ok && p != x {
			r := find(p)
			parent[x] = r
			return r
		}
		parent[x] = x
		return x
	}
	union := func(a, b string) {
		ra, rb := find(a), find(b)
		if ra != rb {
			if rb < ra {
				ra, rb = rb, ra
			}
			parent[rb] = ra
		}
	}
	ids := make([]string, 0, len(vulns))
	for id := range vulns {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	for _, id := range ids {
		find(id)
		for _, a := range vulns[id].Aliases {
			union(id, a)
		}
	}
	groups := map[string]*advisory{}
	all := make([]string, 0, len(parent))
	for id := range parent {
		all = append(all, id)
	}
	sort.Strings(all)
	for _, id := range all {
		r := find(id)
		g := groups[r]
		if g == nil {
			g = &advisory{}
			groups[r] = g
		}
		g.IDs = append(g.IDs, id)
		if v, ok := vulns[id]; ok {
			g.recs = append(g.recs, v)
		}
	}
	out := map[string]*advisory{}
	for _, id := range ids {
		g := groups[find(id)]
		if g.ID == "" {
			g.ID = nameOf(g.IDs)
		}
		out[id] = g
	}
	return out
}

// nameOf picks the id a flaw is known by: GitHub's, which goatbuilder mitigate and the
// urgent release take as a reason, then the CVE, then the first in order.
func nameOf(ids []string) string {
	for _, prefix := range []string{"GHSA-", "CVE-"} {
		for _, id := range ids {
			if strings.HasPrefix(id, prefix) {
				return id
			}
		}
	}
	return ids[0]
}

func where(ws []shipped) string {
	var parts []string
	for _, w := range ws {
		parts = append(parts, fmt.Sprintf("%s %s from %s", w.Name, w.Version, w.Source))
	}
	return strings.Join(parts, "; ")
}

func advisoryAlert(a *advisory, comp, sev string, exploited bool, ws []shipped, pins pinFile, now time.Time, ttl time.Duration) Alert {
	labels := map[string]string{"alertname": "AdvisoryAffectsShippedComponent", "severity": "critical", "advisory": a.ID, "component": comp}
	yes := "no"
	if exploited {
		yes = "yes"
	}
	rated := sev
	if sev == "unknown" {
		rated = "severity unknown: no record of it gives one"
	}
	ann := map[string]string{
		"summary":           fmt.Sprintf("%s (%s): %s. %s.", a.ID, rated, a.summary(), where(ws)),
		"advisory_severity": sev,
		"exploited":         yes,
		"url":               "https://osv.dev/vulnerability/" + url.PathEscape(a.ID),
	}
	if al := a.aliases(); len(al) > 0 {
		ann["aliases"] = strings.Join(al, ", ")
	}
	switch m := pins.Components[comp].Mitigation; {
	case m == nil:
		ann["mitigate"] = comp + " declares no mitigation stanza in " + pinsPath + "."
	case m.Exposure == "none":
		ann["exposure"] = "none"
		ann["mitigate"] = comp + " has no listener to close (exposure: none)."
	default:
		ann["exposure"] = m.Exposure
		ann["switch"] = m.Switch
		ann["degrades"] = m.Degrades
		ann["mitigate"] = fmt.Sprintf("goatbuilder mitigate %s --reason %s --ack <you>", comp, a.ID)
	}
	return Alert{Labels: labels, Annotations: ann, StartsAt: now, EndsAt: now.Add(ttl)}
}

// issueBody says why no page was sent, in the case that holds: no component ships the
// package, or the flaw is rated medium or low and is not known exploited.
func issueBody(a *advisory, comp, sev string, ws []shipped) string {
	var b strings.Builder
	fmt.Fprintf(&b, "%s, severity %s: %s\n\n", a.ID, sev, a.summary())
	if al := a.aliases(); len(al) > 0 {
		fmt.Fprintf(&b, "Also published as %s.\n\n", strings.Join(al, ", "))
	}
	b.WriteString("Shipped in:\n\n")
	for _, w := range ws {
		fmt.Fprintf(&b, "- %s %s, from `%s`\n", w.Name, w.Version, w.Source)
	}
	why := fmt.Sprintf("it is rated %s by every record that rates it and is not known exploited", sev)
	if comp == "" {
		why = "no fleet-pins component ships the package"
	}
	fmt.Fprintf(&b, "\nhttps://osv.dev/vulnerability/%s\n\nOpened by ops/advisory-watch (ADR 1340). No page was sent: %s.\n", url.PathEscape(a.ID), why)
	return b.String()
}

// client makes the run's HTTP calls.
type client struct {
	cfg Config
	hc  *http.Client
}

func (c *client) do(ctx context.Context, what, method, u string, body any, gh bool, accept string) ([]byte, http.Header, error) {
	var rd io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return nil, nil, err
		}
		rd = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, u, rd)
	if err != nil {
		return nil, nil, fmt.Errorf("%s: %w", what, err)
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if accept != "" {
		req.Header.Set("Accept", accept)
	}
	if gh {
		req.Header.Set("Authorization", "Bearer "+c.cfg.Token)
		req.Header.Set("X-GitHub-Api-Version", "2022-11-28")
	}
	resp, err := c.hc.Do(req)
	if err != nil {
		return nil, nil, fmt.Errorf("%s: %w", what, err)
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	if err != nil {
		return nil, nil, fmt.Errorf("%s: %w", what, err)
	}
	if resp.StatusCode/100 != 2 {
		return nil, nil, &statusError{fmt.Sprintf("%s: %s %s answered %d: %.200s", what, method, u, resp.StatusCode, bytes.TrimSpace(b)), resp.StatusCode}
	}
	return b, resp.Header, nil
}

func (c *client) gh(p string) string {
	return strings.TrimSuffix(c.cfg.GitHubAPI, "/") + "/repos/" + c.cfg.Repo + p
}

func (c *client) tree(ctx context.Context) ([]string, error) {
	b, _, err := c.do(ctx, "github tree", "GET", c.gh("/git/trees/"+url.PathEscape(c.cfg.Ref)+"?recursive=1"), nil, true, "application/vnd.github+json")
	if err != nil {
		return nil, err
	}
	var t struct {
		Tree []struct {
			Path string `json:"path"`
			Type string `json:"type"`
		} `json:"tree"`
		Truncated bool `json:"truncated"`
	}
	if err := json.Unmarshal(b, &t); err != nil {
		return nil, fmt.Errorf("github tree: %w", err)
	}
	if t.Truncated {
		return nil, fmt.Errorf("github tree: %s at %s is too large for one listing (truncated), so lock files would be missed", c.cfg.Repo, c.cfg.Ref)
	}
	var out []string
	for _, e := range t.Tree {
		if e.Type == "blob" {
			out = append(out, e.Path)
		}
	}
	sort.Strings(out)
	return out, nil
}

func (c *client) file(ctx context.Context, p string) (string, error) {
	esc := strings.Split(p, "/")
	for i := range esc {
		esc[i] = url.PathEscape(esc[i])
	}
	b, _, err := c.do(ctx, "github "+p, "GET", c.gh("/contents/"+strings.Join(esc, "/")+"?ref="+url.QueryEscape(c.cfg.Ref)), nil, true, "application/vnd.github.raw+json")
	return string(b), err
}

func (c *client) yamlFile(ctx context.Context, p string, into any) error {
	body, err := c.file(ctx, p)
	if err != nil {
		return err
	}
	if err := yaml.Unmarshal([]byte(body), into); err != nil {
		return fmt.Errorf("%s: %w", p, err)
	}
	return nil
}

type hit struct {
	id  string
	pkg shipped
}

func (c *client) osvQuery(ctx context.Context, pkgs []shipped) ([]hit, error) {
	type query struct {
		Package struct {
			Name      string `json:"name"`
			Ecosystem string `json:"ecosystem"`
		} `json:"package"`
		Version string `json:"version"`
	}
	var out []hit
	for start := 0; start < len(pkgs); start += osvBatchMax {
		batch := pkgs[start:min(start+osvBatchMax, len(pkgs))]
		qs := make([]query, len(batch))
		for i, p := range batch {
			qs[i].Package.Name, qs[i].Package.Ecosystem, qs[i].Version = p.Name, p.Ecosystem, p.Version
		}
		b, _, err := c.do(ctx, "osv querybatch", "POST", strings.TrimSuffix(c.cfg.OSVAPI, "/")+"/v1/querybatch", map[string]any{"queries": qs}, false, "")
		if err != nil {
			return nil, err
		}
		var r struct {
			Results []struct {
				Vulns []struct {
					ID string `json:"id"`
				} `json:"vulns"`
				NextPageToken string `json:"next_page_token"`
			} `json:"results"`
		}
		if err := json.Unmarshal(b, &r); err != nil {
			return nil, fmt.Errorf("osv querybatch: %w", err)
		}
		if len(r.Results) != len(batch) {
			return nil, fmt.Errorf("osv querybatch: %d results for %d queries", len(r.Results), len(batch))
		}
		for i, res := range r.Results {
			if res.NextPageToken != "" {
				return nil, fmt.Errorf("osv querybatch: %s %s has more advisories than one page holds", batch[i].Name, batch[i].Version)
			}
			for _, v := range res.Vulns {
				out = append(out, hit{v.ID, batch[i]})
			}
		}
	}
	return out, nil
}

// statusError is an answer that was not 2xx.
type statusError struct {
	msg  string
	code int
}

func (e *statusError) Error() string { return e.msg }

// errNotInOSV is an id OSV does not hold: an alias from another database.
var errNotInOSV = errors.New("not in OSV")

func (c *client) osvVuln(ctx context.Context, id string) (Vuln, error) {
	b, _, err := c.do(ctx, "osv "+id, "GET", strings.TrimSuffix(c.cfg.OSVAPI, "/")+"/v1/vulns/"+url.PathEscape(id), nil, false, "")
	var se *statusError
	if errors.As(err, &se) && se.code == http.StatusNotFound {
		return Vuln{}, fmt.Errorf("osv %s: %w", id, errNotInOSV)
	}
	if err != nil {
		return Vuln{}, err
	}
	var v Vuln
	if err := json.Unmarshal(b, &v); err != nil {
		return Vuln{}, fmt.Errorf("osv %s: %w", id, err)
	}
	return v, nil
}

func (c *client) kev(ctx context.Context) (map[string]bool, error) {
	b, _, err := c.do(ctx, "known exploited list", "GET", c.cfg.KEVURL, nil, false, "")
	if err != nil {
		return nil, err
	}
	var k struct {
		Vulnerabilities []struct {
			CVE string `json:"cveID"`
		} `json:"vulnerabilities"`
	}
	if err := json.Unmarshal(b, &k); err != nil {
		return nil, fmt.Errorf("known exploited list: %w", err)
	}
	if len(k.Vulnerabilities) == 0 {
		return nil, fmt.Errorf("known exploited list: %s lists no vulnerabilities", c.cfg.KEVURL)
	}
	out := map[string]bool{}
	for _, v := range k.Vulnerabilities {
		out[v.CVE] = true
	}
	return out, nil
}

var nextLink = regexp.MustCompile(`<([^>]+)>;\s*rel="next"`)

// pages follows GitHub's Link: rel="next" from a first URL and returns every page's body.
func (c *client) pages(ctx context.Context, what, first string) ([][]byte, error) {
	var out [][]byte
	for u := first; u != ""; {
		b, h, err := c.do(ctx, what, "GET", u, nil, true, "application/vnd.github+json")
		if err != nil {
			return nil, err
		}
		out = append(out, b)
		u = ""
		if m := nextLink.FindStringSubmatch(h.Get("Link")); m != nil {
			u = m[1]
		}
	}
	return out, nil
}

func (c *client) triage(ctx context.Context) ([]string, error) {
	pages, err := c.pages(ctx, "github security advisories", c.gh("/security-advisories?state=triage&per_page=100"))
	if err != nil {
		return nil, err
	}
	var ids []string
	for _, b := range pages {
		var as []struct {
			ID string `json:"ghsa_id"`
		}
		if err := json.Unmarshal(b, &as); err != nil {
			return nil, fmt.Errorf("github security advisories: %w", err)
		}
		for _, a := range as {
			ids = append(ids, a.ID)
		}
	}
	sort.Strings(ids)
	return ids, nil
}

func (c *client) issueTitles(ctx context.Context) (map[string]bool, error) {
	pages, err := c.pages(ctx, "github issues", c.gh("/issues?labels="+url.QueryEscape(c.cfg.IssueLabel)+"&state=all&per_page=100"))
	if err != nil {
		return nil, err
	}
	out := map[string]bool{}
	for _, b := range pages {
		var is []struct {
			Title string `json:"title"`
		}
		if err := json.Unmarshal(b, &is); err != nil {
			return nil, fmt.Errorf("github issues: %w", err)
		}
		for _, i := range is {
			out[i.Title] = true
		}
	}
	return out, nil
}

func (c *client) postAlerts(ctx context.Context, as []Alert) error {
	_, _, err := c.do(ctx, "alertmanager", "POST", strings.TrimSuffix(c.cfg.AlertmanagerURL, "/")+"/api/v2/alerts", as, false, "")
	return err
}

func (c *client) openIssue(ctx context.Context, is Issue) error {
	_, _, err := c.do(ctx, "github issue "+is.Title, "POST", c.gh("/issues"), is, true, "application/vnd.github+json")
	return err
}
