// Copied into the root of the Kratos and Hydra source trees by
// ops/ory-fips/Dockerfile beside client_auth.go. graceful.AfterDefaults is not
// part of upstream github.com/ory/graceful: graceful-patch.sh adds it, with a
// call at the end of WithDefaults, to the copy of the module the build uses,
// so this file does not compile without the patch.

package main

import (
	"fmt"
	"os"

	"github.com/ory/graceful"
)

func init() {
	a, err := goatClientAuthFromEnv(os.Getenv(goatClientCAFileEnv), os.Getenv(goatClientIDsEnv))
	if err != nil {
		fmt.Fprintf(os.Stderr, "goat TLS client auth: refusing to start: %v\n", err)
		os.Exit(2)
	}
	if a != nil {
		graceful.AfterDefaults = a.apply
	}
}
