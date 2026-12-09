//go:debug fips140=only

// The go:debug line above runs the Go Cryptographic Module v1.0.0 (CMVP certificate 5247), which
// the image build (Dockerfile) and the release builds (.github/workflows/snitch.yml) build in with
// GOFIPS140=v1.0.0-c2097c7c, under fips140=only: a call to a non-approved algorithm fails
// (docs/design/validated-encryption-every-hop.md row 8). Every command refuses to start when the
// module is not in FIPS mode.

package main

import (
	"crypto/fips140"
	"errors"
	"fmt"
	"runtime/debug"
)

// fipsCheck returns an error unless the module is in FIPS mode.
func fipsCheck() error {
	if !fips140.Enabled() {
		return errors.New("the Go Cryptographic Module is not in FIPS mode; remove fips140 from GODEBUG (the binary sets fips140=only)")
	}
	return nil
}

// fipsState describes the module as this process runs it, for the start-up log.
func fipsState() string {
	setting := "none"
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, s := range bi.Settings {
			if s.Key == "GOFIPS140" && s.Value != "" {
				setting = s.Value
			}
		}
	}
	return fmt.Sprintf("FIPS 140-3: Go Cryptographic Module %s (GOFIPS140=%s), fips140 enabled=%t enforced=%t",
		fips140.Version(), setting, fips140.Enabled(), fips140.Enforced())
}
