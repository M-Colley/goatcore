//go:debug fips140=on

package main

import (
	"fmt"
	"os"

	"github.com/usareur-af/goatcore/ops/enrollment/internal/fipsmode"
)

// bundle-create runs the module in fips140=on: approved algorithms run in the module, and it also uses
// age (X25519 recipients), outside the module (docs/design/validated-encryption-every-hop.md section 5).

// requireFIPS stops bundle-create, exit 2, unless the Go Cryptographic Module is in FIPS mode, and logs the
// module state on stderr. main calls it before it reads a flag.
func requireFIPS() {
	if err := fipsmode.Require("bundle-create", os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(fipsmode.ExitCode)
	}
}
