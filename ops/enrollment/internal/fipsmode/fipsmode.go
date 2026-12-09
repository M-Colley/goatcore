// Package fipsmode is the start check every enrollment binary runs first.
//
// Each binary is built with GOFIPS140=v1.0.0-c2097c7c, the Go Cryptographic Module v1.0.0
// (CMVP certificate 5247), and sets its module mode with a //go:debug line in its own fips.go:
// bundle-extract runs fips140=only; the others run fips140=on because they also use age,
// Curve25519 and golang.org/x/crypto/ssh, which are outside the module
// (docs/design/validated-encryption-every-hop.md row 8).
package fipsmode

import (
	"crypto/fips140"
	"fmt"
	"io"
	"runtime/debug"
)

// ExitCode is the exit status of a binary whose module is not in FIPS mode.
const ExitCode = 2

// Require reports an error unless the module is in FIPS mode, and otherwise writes the module
// state to w (the binary's stderr, so stdout output is unchanged).
func Require(name string, w io.Writer) error {
	if !fips140.Enabled() {
		return fmt.Errorf("%s: refusing to start: the Go Cryptographic Module is not in FIPS mode; remove fips140 from GODEBUG (the binary sets it)", name)
	}
	_, _ = fmt.Fprintf(w, "%s: FIPS 140-3: Go Cryptographic Module %s (GOFIPS140=%s), fips140 enabled=true enforced=%t\n",
		name, fips140.Version(), BuildSetting("GOFIPS140"), fips140.Enforced())
	return nil
}

// BuildSetting returns a build setting of this binary (go version -m), or "none".
func BuildSetting(key string) string {
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, s := range bi.Settings {
			if s.Key == key && s.Value != "" {
				return s.Value
			}
		}
	}
	return "none"
}
