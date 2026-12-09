// Package fipsmode checks that a goat-zenoh-portal binary runs the Go Cryptographic Module in
// FIPS mode.
//
// Both binaries of the image (cmd/portal and cmd/store-migrate) are built with
// GOFIPS140=v1.0.0-c2097c7c, the Go Cryptographic Module v1.0.0 (CMVP certificate 5247), and each
// sets fips140=only with a //go:debug line in its main package, so a call to a non-approved
// algorithm fails (docs/design/validated-encryption-every-hop.md row 8).
package fipsmode

import (
	"crypto/fips140"
	"errors"
	"fmt"
	"runtime/debug"
)

// Check returns an error unless the module is in FIPS mode.
func Check() error {
	if !fips140.Enabled() {
		return errors.New("the Go Cryptographic Module is not in FIPS mode; remove fips140 from GODEBUG (the binary sets fips140=only)")
	}
	return nil
}

// State describes the module as this process runs it, for the start-up log.
func State() string {
	return fmt.Sprintf("FIPS 140-3: Go Cryptographic Module %s (GOFIPS140=%s), fips140 enabled=%t enforced=%t",
		fips140.Version(), buildSetting("GOFIPS140"), fips140.Enabled(), fips140.Enforced())
}

// buildSetting returns a build setting of this binary (go version -m), or "none".
func buildSetting(key string) string {
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, s := range bi.Settings {
			if s.Key == key && s.Value != "" {
				return s.Value
			}
		}
	}
	return "none"
}
