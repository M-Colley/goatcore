//go:debug fips140=only

// The go:debug line above runs the Go Cryptographic Module (GOFIPS140=v1.0.0-c2097c7c) under
// fips140=only; internal/fipsmode refuses to start otherwise.

package main
