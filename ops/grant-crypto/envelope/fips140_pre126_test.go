//go:build !go1.26

package envelope

import (
	"os"
	"strings"
)

// Before Go 1.26, crypto/fips140 has no Enforced or Version: read the mode
// from GODEBUG, which the go-fips140 job sets.
func fips140Enforced() bool  { return strings.Contains(os.Getenv("GODEBUG"), "fips140=only") }
func fips140Version() string { return "unknown" }
