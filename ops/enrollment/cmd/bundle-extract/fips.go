//go:debug fips140=only

package main

import (
	"fmt"
	"os"

	"github.com/usareur-af/goatcore/ops/enrollment/internal/fipsmode"
)

// bundle-extract runs the module in fips140=only: a call to an algorithm outside the module fails.

// requireFIPS stops bundle-extract, exit 2, unless the Go Cryptographic Module is in FIPS mode, and logs the
// module state on stderr. main calls it before it reads a flag.
func requireFIPS() {
	if err := fipsmode.Require("bundle-extract", os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(fipsmode.ExitCode)
	}
}
