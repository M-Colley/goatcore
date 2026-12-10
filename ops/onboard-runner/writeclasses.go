package main

import (
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"strings"
)

// envWriteClasses names the write classes that are open at every site of the
// goatnet (island_write_classes; docs/design/island-mode-multi-writer.md §9.2):
// a comma-separated list of the classes 1 to 5, the same value at every site.
// A surface reads it only when it has a site. At the hub every write is
// accepted; at any other site a write whose class is not in the list is
// refused. Empty, or unset: no class is open.
const envWriteClasses = "GOAT_ISLAND_WRITE_CLASSES"

// The write classes of docs/design/island-mode-multi-writer.md §3.
const (
	classNewRows       = 1
	classOwnedRecord   = 2
	classRevocation    = 3
	classUniqueByValue = 4
	classDerivedState  = 5
)

// writeClasses is the set of open write classes. The zero value has none open.
type writeClasses struct {
	open [classDerivedState + 1]bool
}

// parseWriteClasses reads a comma-separated list of classes. Blank is the
// empty set. Anything that is not a number from 1 to 5 is an error that names
// the variable.
func parseWriteClasses(s string) (writeClasses, error) {
	var w writeClasses
	for _, part := range strings.Split(s, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		n, err := strconv.Atoi(part)
		if err != nil || n < classNewRows || n > classDerivedState {
			return writeClasses{}, fmt.Errorf("%s=%q: %q is not a write class (a comma-separated list of 1 to 5)", envWriteClasses, s, part)
		}
		w.open[n] = true
	}
	return w, nil
}

// writeClassesFromEnv reads GOAT_ISLAND_WRITE_CLASSES.
func writeClassesFromEnv() (writeClasses, error) {
	return parseWriteClasses(os.Getenv(envWriteClasses))
}

// openClasses returns the set with the given classes open. For tests and for
// callers that build the set in code.
func openClasses(classes ...int) writeClasses {
	var w writeClasses
	for _, c := range classes {
		if c >= classNewRows && c <= classDerivedState {
			w.open[c] = true
		}
	}
	return w
}

// Open reports whether class c is open.
func (w writeClasses) Open(c int) bool {
	return c >= classNewRows && c <= classDerivedState && w.open[c]
}

// String lists the open classes, comma-separated; "none" when empty.
func (w writeClasses) String() string {
	var parts []string
	for c := classNewRows; c <= classDerivedState; c++ {
		if w.open[c] {
			parts = append(parts, strconv.Itoa(c))
		}
	}
	if len(parts) == 0 {
		return "none"
	}
	return strings.Join(parts, ",")
}

// logWriteClasses writes the one start-up line that states what the setting
// means for this process.
func logWriteClasses(l *slog.Logger, id siteIdentity, w writeClasses) {
	switch {
	case id.SingleSite():
		if w.String() != "none" {
			l.Info("write classes: "+envWriteClasses+" is set and ignored, because no site is set (single-site accepts every write)", "classes", w.String())
		}
	case id.IsHub():
		l.Info("write classes: this site is the hub and accepts every write", "open_at_every_site", w.String())
	default:
		l.Info("write classes: this site is not the hub and refuses every write whose class is not open", "open_at_every_site", w.String())
	}
}
