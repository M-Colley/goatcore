package main

import (
	"errors"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

// What this test reads outside the module, each listed in ops/ci/go-job-inputs.txt so a change
// to it runs the go job on a pull request: the pin file and the image workflows. It also walks
// the whole checkout for lock-file names (repoRoot); a new lock file outside the listed paths is
// judged when the go job runs on main and in the merge queue, where it always runs.
const (
	pinsFile    = "../../ops/pins/fleet-pins.yaml"
	sourcesYAML = "sources.yaml"
)

var workflowsDir = filepath.Join("..", "..", ".github", "workflows")

// repoRoot is the checkout the module sits in, two directories up from the test.
func repoRoot(t *testing.T) string {
	t.Helper()
	wd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	return filepath.Dir(filepath.Dir(wd))
}

var contextRe = regexp.MustCompile(`(?m)^\s*context:\s*["']?([^"'\s]+)`)

// TestEveryComponentBuiltHereIsWatched holds sources.yaml to the real tree: every fleet-pins
// component whose image workflow is in this repository is claimed by a lock file in that
// workflow's build context, by an upstreams line, or by a no_lock_file line that says why.
// Without it a component whose directory is not named after it would open public issues for
// its critical advisories instead of paging.
func TestEveryComponentBuiltHereIsWatched(t *testing.T) {
	var pins struct {
		Components map[string]struct {
			ImageWorkflow string `yaml:"image_workflow"`
		} `yaml:"components"`
	}
	readYAML(t, pinsFile, &pins)
	var src sourcesFile
	readYAML(t, sourcesYAML, &src)

	known := map[string]bool{}
	for name := range pins.Components {
		known[name] = true
	}
	claimed := map[string]bool{}
	for _, up := range src.Upstreams {
		for _, c := range up.Components {
			claimed[c] = true
		}
	}
	for c := range src.NoLockFile {
		if !known[c] {
			t.Errorf("no_lock_file names %q, which %s does not list", c, pinsPath)
		}
		claimed[c] = true
	}

	locks := lockFiles(t, repoRoot(t))
	var missing []string
	for name, comp := range pins.Components {
		wf := comp.ImageWorkflow
		if wf == "" || wf == "null" {
			continue
		}
		body, err := os.ReadFile(filepath.Join(workflowsDir, strings.TrimPrefix(wf, ".github/workflows/")))
		if errors.Is(err, fs.ErrNotExist) {
			continue // built in another repository
		}
		if err != nil {
			t.Fatalf("%s: %v", wf, err)
		}
		if claimed[name] {
			continue
		}
		contexts := []string{"."}
		if m := contextRe.FindAllStringSubmatch(string(body), -1); len(m) > 0 {
			contexts = contexts[:0]
			for _, s := range m {
				contexts = append(contexts, strings.TrimSuffix(s[1], "/"))
			}
		}
		if !builtBy(name, contexts, locks, known, src.Lockfiles) {
			missing = append(missing, name+" ("+wf+")")
		}
	}
	sort.Strings(missing)
	if len(missing) > 0 {
		t.Errorf("components built in this repository that no lock file, upstreams line or no_lock_file line in %s claims:\n  %s",
			sourcesPath, strings.Join(missing, "\n  "))
	}
}

func builtBy(name string, contexts, locks []string, known map[string]bool, overrides map[string][]string) bool {
	for _, l := range locks {
		in := false
		for _, c := range contexts {
			if c == "." || strings.HasPrefix(l, c+"/") {
				in = true
			}
		}
		if !in {
			continue
		}
		for _, c := range componentsOf(l, known, overrides) {
			if c == name {
				return true
			}
		}
	}
	return false
}

func lockFiles(t *testing.T, root string) []string {
	t.Helper()
	var out []string
	err := filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			switch d.Name() {
			case ".git", "node_modules", "target", "vendor":
				return filepath.SkipDir
			}
			return nil
		}
		rel, err := filepath.Rel(root, p)
		if err != nil {
			return err
		}
		rel = filepath.ToSlash(rel)
		if lockKind(rel) != "" {
			out = append(out, path.Clean(rel))
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func readYAML(t *testing.T, rel string, v any) {
	t.Helper()
	b, err := os.ReadFile(rel)
	if err != nil {
		t.Fatal(err)
	}
	if err := yaml.Unmarshal(b, v); err != nil {
		t.Fatalf("%s: %v", rel, err)
	}
}
