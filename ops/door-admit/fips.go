// SPDX-License-Identifier: Apache-2.0

package main

import (
	"crypto/fips140"
	"runtime/debug"
)

// fipsState is the start line "goat FIPS" the image probe reads: the state of the
// Go Cryptographic Module in this process (ADR 1302 decision 10).
func fipsState() map[string]any {
	gofips := ""
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, kv := range bi.Settings {
			if kv.Key == "GOFIPS140" {
				gofips = kv.Value
			}
		}
	}
	return map[string]any{
		"msg":              "goat FIPS",
		"fips140_enabled":  fips140.Enabled(),
		"fips140_enforced": fips140.Enforced(),
		"module":           fips140.Version(),
		"gofips140":        gofips,
	}
}
