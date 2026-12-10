// Copied into the root of the Kratos and Hydra source trees by
// ops/ory-fips/Dockerfile and compiled into their main package.
//
// Kratos v1.3.1 and Hydra v2.3.0 wrap every HTTP server they start in
// github.com/ory/graceful's WithDefaults, which sets the server's TLS
// CurvePreferences to graceful.DefaultCurvePreferences: P-256 and X25519.
// Neither program has a setting for it. In Go 1.26 CurvePreferences filters
// the toolchain's own preference order, so under GODEBUG=fips140 (which
// removes X25519) the servers accept P-256 and nothing else.
//
// This adds SecP256r1MLKEM768 (ECDH P-256 with ML-KEM-768, both approved,
// both inside the Go Cryptographic Module) beside the groups accepted today
// (ADR 1305 decision 5, step 1). Go's server picks a post-quantum group
// before a classical one whenever the client lists one, so a client that
// offers SecP256r1MLKEM768 ends on it, and a client that offers only P-256
// still connects. X25519MLKEM768 was not accepted before and is not added
// (ADR 1305 decision 1).
//
// graceful's documentation names its Default* variables as the place to
// change these defaults. init in package main runs after graceful's own
// initialisation and before any server is built.

package main

import (
	"crypto/tls"

	"github.com/ory/graceful"
)

func init() {
	graceful.DefaultCurvePreferences = []tls.CurveID{
		tls.SecP256r1MLKEM768,
		tls.CurveP256,
		tls.X25519,
	}
}
