//go:build go1.26

package envelope

import "crypto/fips140"

func fips140Enforced() bool  { return fips140.Enforced() }
func fips140Version() string { return fips140.Version() }
