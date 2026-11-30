//go:build ignore

// The partition harness's way to give a site's portal_registry database the
// schema the portal itself runs on. It is not built in place (hence the build
// constraint): admin-stores.sh copies it, without that line, into a scratch copy
// of ops/goat-zenoh-portal as cmd/harness-schema and builds it there with that
// module's Go image, so it calls the registry's own Open, which applies every
// migration the portal applies at start.
package main

import (
	"fmt"
	"os"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: harness-schema <postgres dsn>")
		os.Exit(2)
	}
	reg, err := registry.Open(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, "harness-schema:", err)
		os.Exit(1)
	}
	if err := reg.Close(); err != nil {
		fmt.Fprintln(os.Stderr, "harness-schema: close:", err)
		os.Exit(1)
	}
}
