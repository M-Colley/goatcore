//go:debug fips140=only

package main

import (
	"crypto/fips140"
	"errors"
	"log/slog"
	"runtime/debug"
	"strconv"
)

// The binary is built with GOFIPS140=v1.0.0-c2097c7c, the Go Cryptographic Module v1.0.0
// (CMVP certificate 5247), and runs it with fips140=only (the go:debug line above, which the
// Makefile and the image build both carry), so a call to a non-approved algorithm fails
// (docs/design/validated-encryption-every-hop.md row 8).

// requireFIPS stops the runner unless the module is in FIPS mode, and logs the module state.
func requireFIPS(log *slog.Logger) error {
	if !fips140.Enabled() {
		return errors.New("the Go Cryptographic Module is not in FIPS mode; remove fips140 from GODEBUG (the binary sets fips140=only)")
	}
	log.Info("FIPS 140-3: Go Cryptographic Module " + fips140.Version() + " (GOFIPS140=" + buildSetting("GOFIPS140") + "), fips140 enabled=true enforced=" + strconv.FormatBool(fips140.Enforced()))
	return nil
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
