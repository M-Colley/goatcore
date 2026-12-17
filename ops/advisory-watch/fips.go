//go:debug fips140=only

package main

import (
	"crypto/fips140"
	"errors"
)

// The image builds advisory-watch with GOFIPS140=v1.0.0-c2097c7c, the Go Cryptographic Module
// v1.0.0 (CMVP certificate 5247), and runs it with fips140=only (the go:debug line above), so
// its TLS to GitHub, OSV, CISA and Alertmanager uses approved algorithms only
// (docs/design/validated-encryption-every-hop.md).

// requireFIPS stops advisory-watch unless the module is in FIPS mode.
func requireFIPS() error {
	if !fips140.Enabled() {
		return errors.New("the Go Cryptographic Module is not in FIPS mode; remove fips140 from GODEBUG (the binary sets fips140=only)")
	}
	return nil
}
