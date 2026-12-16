package main

import (
	"encoding/json"
	"math"
	"path"
	"regexp"
	"sort"
	"strings"
)

// Pkg is one package at one version, in OSV's ecosystem names.
type Pkg struct {
	Ecosystem string
	Name      string
	Version   string
}

// lockKind says which parser reads a file of the repository, or "" for none. Files
// under node_modules/ or vendor/ are copies of other projects' trees, not ours.
func lockKind(p string) string {
	for _, part := range strings.Split(path.Dir(p), "/") {
		if part == "node_modules" || part == "vendor" {
			return ""
		}
	}
	switch base := path.Base(p); {
	case base == "Cargo.lock":
		return "cargo"
	case base == "go.mod":
		return "gomod"
	case base == "package-lock.json":
		return "npm"
	case strings.HasPrefix(base, "requirements") && strings.HasSuffix(base, ".txt"):
		return "requirements"
	}
	return ""
}

func parseLock(kind, body string) ([]Pkg, error) {
	switch kind {
	case "cargo":
		return parseCargoLock(body), nil
	case "gomod":
		return parseGoMod(body), nil
	case "requirements":
		return parseRequirements(body), nil
	case "npm":
		return parsePackageLock(body)
	}
	return nil, nil
}

var tomlKV = regexp.MustCompile(`^([a-z]+) = "([^"]*)"$`)

// parseCargoLock returns the [[package]] entries that come from the crates.io registry.
// Path crates are this repository's own; git sources have no registry version to match.
func parseCargoLock(body string) []Pkg {
	var out []Pkg
	var name, version, source string
	flush := func() {
		if name != "" && strings.HasPrefix(source, "registry+") {
			out = append(out, Pkg{"crates.io", name, version})
		}
		name, version, source = "", "", ""
	}
	for _, line := range strings.Split(body, "\n") {
		line = strings.TrimSpace(line)
		if line == "[[package]]" {
			flush()
			continue
		}
		if m := tomlKV.FindStringSubmatch(line); m != nil {
			switch m[1] {
			case "name":
				name = m[2]
			case "version":
				version = m[2]
			case "source":
				source = m[2]
			}
		}
	}
	flush()
	return out
}

// parseGoMod returns every required module, and the Go toolchain as OSV's "stdlib".
func parseGoMod(body string) []Pkg {
	var out []Pkg
	var goVersion string
	inBlock := false
	for _, line := range strings.Split(body, "\n") {
		if i := strings.Index(line, "//"); i >= 0 {
			line = line[:i]
		}
		f := strings.Fields(line)
		switch {
		case len(f) == 0:
		case inBlock && f[0] == ")":
			inBlock = false
		case inBlock && len(f) >= 2:
			out = append(out, Pkg{"Go", f[0], f[1]})
		case f[0] == "require" && len(f) == 2 && f[1] == "(":
			inBlock = true
		case f[0] == "require" && len(f) >= 3:
			out = append(out, Pkg{"Go", f[1], f[2]})
		case f[0] == "go" && len(f) == 2:
			goVersion = f[1]
		}
	}
	if goVersion != "" {
		out = append(out, Pkg{"Go", "stdlib", goVersion})
	}
	return out
}

var reqPin = regexp.MustCompile(`^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s;#\\]+)`)

// parseRequirements returns the exact (==) pins; a range names no one version to check.
// Names are normalised as PyPI does (lower case).
func parseRequirements(body string) []Pkg {
	var out []Pkg
	for _, line := range strings.Split(body, "\n") {
		line = strings.TrimSpace(line)
		if m := reqPin.FindStringSubmatch(line); m != nil {
			out = append(out, Pkg{"PyPI", strings.ToLower(m[1]), m[3]})
		}
	}
	return out
}

// parsePackageLock returns every installed package of a lockfileVersion 2 or 3 file.
func parsePackageLock(body string) ([]Pkg, error) {
	var lock struct {
		Packages map[string]struct {
			Version string `json:"version"`
			Link    bool   `json:"link"`
		} `json:"packages"`
	}
	if err := json.Unmarshal([]byte(body), &lock); err != nil {
		return nil, err
	}
	keys := make([]string, 0, len(lock.Packages))
	for k := range lock.Packages {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var out []Pkg
	for _, k := range keys {
		p := lock.Packages[k]
		i := strings.LastIndex(k, "node_modules/")
		if i < 0 || p.Link || p.Version == "" {
			continue
		}
		out = append(out, Pkg{"npm", k[i+len("node_modules/"):], p.Version})
	}
	return out, nil
}

// componentsOf names the fleet-pins components a lock file builds: the longest matching
// prefix in the overrides of sources.yaml, else the nearest directory named as a component.
func componentsOf(p string, known map[string]bool, overrides map[string][]string) []string {
	best := ""
	for prefix := range overrides {
		if strings.HasPrefix(p, prefix) && len(prefix) > len(best) {
			best = prefix
		}
	}
	if best != "" {
		return overrides[best]
	}
	dir := path.Dir(p)
	for dir != "." && dir != "/" {
		if known[path.Base(dir)] {
			return []string{path.Base(dir)}
		}
		dir = path.Dir(dir)
	}
	return nil
}

// Vuln is the part of an OSV record the watcher reads.
type Vuln struct {
	ID               string         `json:"id"`
	Summary          string         `json:"summary"`
	Aliases          []string       `json:"aliases"`
	Severity         []Sev          `json:"severity"`
	DatabaseSpecific map[string]any `json:"database_specific"`
}

// Sev is one OSV severity entry.
type Sev struct {
	Type  string `json:"type"`
	Score string `json:"score"`
}

// severityOf is critical, high, medium, low or unknown: the database's own word where it
// gives one (GitHub's advisories do), else the CVSS 3 base score.
func severityOf(v Vuln) string {
	if s, ok := v.DatabaseSpecific["severity"].(string); ok {
		switch strings.ToUpper(s) {
		case "CRITICAL":
			return "critical"
		case "HIGH":
			return "high"
		case "MODERATE", "MEDIUM":
			return "medium"
		case "LOW":
			return "low"
		}
	}
	best, found := 0.0, false
	for _, s := range v.Severity {
		if score, ok := cvss3Score(s.Score); ok && s.Type == "CVSS_V3" {
			best, found = math.Max(best, score), true
		}
	}
	switch {
	case !found:
		return "unknown"
	case best >= 9.0:
		return "critical"
	case best >= 7.0:
		return "high"
	case best >= 4.0:
		return "medium"
	}
	return "low"
}

// cvss3Score is the CVSS 3.0/3.1 base score of a vector (FIRST's specification, section 7).
func cvss3Score(vec string) (float64, bool) {
	parts := strings.Split(vec, "/")
	if len(parts) < 9 || (parts[0] != "CVSS:3.0" && parts[0] != "CVSS:3.1") {
		return 0, false
	}
	m := map[string]string{}
	for _, p := range parts[1:] {
		k, v, ok := strings.Cut(p, ":")
		if !ok {
			return 0, false
		}
		m[k] = v
	}
	weights := map[string]map[string]float64{
		"AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
		"AC": {"L": 0.77, "H": 0.44},
		"UI": {"N": 0.85, "R": 0.62},
		"C":  {"H": 0.56, "L": 0.22, "N": 0},
		"I":  {"H": 0.56, "L": 0.22, "N": 0},
		"A":  {"H": 0.56, "L": 0.22, "N": 0},
	}
	w := map[string]float64{}
	for k, table := range weights {
		x, ok := table[m[k]]
		if !ok {
			return 0, false
		}
		w[k] = x
	}
	changed := m["S"] == "C"
	if m["S"] != "C" && m["S"] != "U" {
		return 0, false
	}
	pr := map[string]float64{"N": 0.85, "L": 0.62, "H": 0.27}
	if changed {
		pr = map[string]float64{"N": 0.85, "L": 0.68, "H": 0.5}
	}
	prw, ok := pr[m["PR"]]
	if !ok {
		return 0, false
	}
	iss := 1 - (1-w["C"])*(1-w["I"])*(1-w["A"])
	impact := 6.42 * iss
	if changed {
		impact = 7.52*(iss-0.029) - 3.25*math.Pow(iss-0.02, 15)
	}
	if impact <= 0 {
		return 0, true
	}
	exploit := 8.22 * w["AV"] * w["AC"] * prw * w["UI"]
	if changed {
		return roundUp(math.Min(1.08*(impact+exploit), 10)), true
	}
	return roundUp(math.Min(impact+exploit, 10)), true
}

// roundUp is the specification's Roundup: the smallest one-decimal number not below x,
// computed on integers so floating-point noise does not add a tenth.
func roundUp(x float64) float64 {
	i := int64(math.Round(x * 100000))
	if i%10000 == 0 {
		return float64(i) / 100000
	}
	return float64(i/10000+1) / 10
}

// withPrefix puts a version in the form OSV expects for its ecosystem (Go modules: "v1.2.3").
func withPrefix(prefix, v string) string {
	if prefix != "" && !strings.HasPrefix(v, prefix) {
		return prefix + v
	}
	return v
}
