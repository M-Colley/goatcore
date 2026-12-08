// Package fipsmode reports the state of the Go Cryptographic Module in this
// process: the first part of the probe every encrypted hop carries (ADR 1302
// decision 10; docs/design/validated-encryption-every-hop.md §2).
package fipsmode

import (
	"crypto/fips140"
	"log/slog"
	"runtime/debug"
)

// State is what the process reports about the module.
type State struct {
	Enabled   bool   // crypto/fips140.Enabled: the module runs in FIPS mode
	Enforced  bool   // crypto/fips140.Enforced: GODEBUG=fips140=only, non-approved calls fail
	Module    string // crypto/fips140.Version: the module version linked in
	GOFIPS140 string // the build setting that chose the module snapshot
}

// Current reads the state of this process.
func Current() State {
	s := State{
		Enabled:  fips140.Enabled(),
		Enforced: fips140.Enforced(),
		Module:   fips140.Version(),
	}
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, kv := range bi.Settings {
			if kv.Key == "GOFIPS140" {
				s.GOFIPS140 = kv.Value
			}
		}
	}
	return s
}

// Log writes the state as one line, "goat FIPS", which the image probe reads.
func Log(l *slog.Logger) {
	s := Current()
	l.Info("goat FIPS",
		slog.Bool("fips140_enabled", s.Enabled),
		slog.Bool("fips140_enforced", s.Enforced),
		slog.String("module", s.Module),
		slog.String("gofips140", s.GOFIPS140),
	)
}
