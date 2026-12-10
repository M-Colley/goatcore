//go:debug fips140=on

package main

import (
	"fmt"
	"os"

	"github.com/usareur-af/goatcore/ops/enrollment/internal/fipsmode"
)

// wg-cp0-bundle-apply runs the module in fips140=on: approved algorithms run in the module, and it also uses
// Curve25519 (WireGuard keys), outside the module (docs/design/validated-encryption-every-hop.md section 5).

// requireFIPS stops wg-cp0-bundle-apply, exit 2, unless the Go Cryptographic Module is in FIPS mode, and logs the
// module state on stderr. main calls it before it reads a flag.
func requireFIPS() {
	if err := fipsmode.Require("wg-cp0-bundle-apply", os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(fipsmode.ExitCode)
	}
}
