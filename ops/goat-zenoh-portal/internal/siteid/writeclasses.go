package siteid

import (
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"strings"
)

// EnvWriteClasses names the write classes that are open at every site of the
// goatnet (island_write_classes; docs/design/island-mode-multi-writer.md §9.2):
// a comma-separated list of the classes 1 to 5, the same value at every site.
// A surface reads it only when it has a site. At the hub every write is
// accepted; at any other site a write whose class is not in the list is
// refused. Empty, or unset: no class is open.
const EnvWriteClasses = "GOAT_ISLAND_WRITE_CLASSES"

// The write classes of docs/design/island-mode-multi-writer.md §3.
const (
	ClassNewRows       = 1
	ClassOwnedRecord   = 2
	ClassRevocation    = 3
	ClassUniqueByValue = 4
	ClassDerivedState  = 5
)

// WriteClasses is the set of open write classes. The zero value has none open.
type WriteClasses struct {
	open [ClassDerivedState + 1]bool
}

// ParseWriteClasses reads a comma-separated list of classes. Blank is the
// empty set. Anything that is not a number from 1 to 5 is an error that names
// the variable.
func ParseWriteClasses(s string) (WriteClasses, error) {
	var w WriteClasses
	for _, part := range strings.Split(s, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		n, err := strconv.Atoi(part)
		if err != nil || n < ClassNewRows || n > ClassDerivedState {
			return WriteClasses{}, fmt.Errorf("%s=%q: %q is not a write class (a comma-separated list of 1 to 5)", EnvWriteClasses, s, part)
		}
		w.open[n] = true
	}
	return w, nil
}

// WriteClassesFromEnv reads GOAT_ISLAND_WRITE_CLASSES.
func WriteClassesFromEnv() (WriteClasses, error) {
	return ParseWriteClasses(os.Getenv(EnvWriteClasses))
}

// OpenClasses returns the set with the given classes open. For tests and for
// callers that build the set in code.
func OpenClasses(classes ...int) WriteClasses {
	var w WriteClasses
	for _, c := range classes {
		if c >= ClassNewRows && c <= ClassDerivedState {
			w.open[c] = true
		}
	}
	return w
}

// Open reports whether class c is open.
func (w WriteClasses) Open(c int) bool {
	return c >= ClassNewRows && c <= ClassDerivedState && w.open[c]
}

// String lists the open classes, comma-separated; "none" when empty.
func (w WriteClasses) String() string {
	var parts []string
	for c := ClassNewRows; c <= ClassDerivedState; c++ {
		if w.open[c] {
			parts = append(parts, strconv.Itoa(c))
		}
	}
	if len(parts) == 0 {
		return "none"
	}
	return strings.Join(parts, ",")
}

// LogWriteClasses writes the one start-up line that states what the setting
// means for this process.
func LogWriteClasses(l *slog.Logger, id Identity, w WriteClasses) {
	switch {
	case id.SingleSite():
		if w.String() != "none" {
			l.Info("write classes: "+EnvWriteClasses+" is set and ignored, because no site is set (single-site accepts every write)", "classes", w.String())
		}
	case id.IsHub():
		l.Info("write classes: this site is the hub and accepts every write", "open_at_every_site", w.String())
	default:
		l.Info("write classes: this site is not the hub and refuses every write whose class is not open", "open_at_every_site", w.String())
	}
}
