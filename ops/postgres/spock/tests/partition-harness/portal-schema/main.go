//go:build ignore

// The partition harness's way to run the portal's own code against a site's
// portal_registry database. It is not built in place (hence the build
// constraint): admin-stores.sh copies it, without that line, into a scratch copy
// of ops/goat-zenoh-portal as cmd/harness-schema and builds it there with that
// module's Go image.
//
//	harness-schema <dsn>                               the registry's own Open, which applies every
//	                                                   migration the portal applies at start
//	harness-schema render <dsn> <config> <storage dir> the portal's renderACL: the approved orgs read
//	                                                   from that registry, rendered into the router
//	                                                   config by acl.Render, with no router to signal
//	harness-schema slot-pool <dsn> <salt> <size>       the portal's boot bake of the slot pool
//	                                                   (InitializeSlotPool); prints the slots it wrote
//	harness-schema start-fills <dsn>                   the portal's start fills (RunStartFills); prints
//	                                                   the rows they wrote
//	harness-schema rerender <dsn> <config> <storage>   the portal's periodic router config render
//	                                                   (api.KeepACLRendered), every second for 2.5 s
package main

import (
	"context"
	"fmt"
	"os"
	"strconv"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/api"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

func fail(format string, a ...any) {
	fmt.Fprintf(os.Stderr, "harness-schema: "+format+"\n", a...)
	os.Exit(1)
}

func open(dsn string) *registry.Registry {
	reg, err := registry.Open(dsn)
	if err != nil {
		fail("%v", err)
	}
	return reg
}

func main() {
	switch {
	case len(os.Args) == 2:
		reg, err := registry.Open(os.Args[1])
		if err != nil {
			fail("%v", err)
		}
		if err := reg.Close(); err != nil {
			fail("close: %v", err)
		}
	case len(os.Args) == 5 && os.Args[1] == "render":
		reg, err := registry.Open(os.Args[2])
		if err != nil {
			fail("%v", err)
		}
		defer func() { _ = reg.Close() }()
		ctx := context.Background()
		prefixes, err := reg.ApprovedVendorPrefixes(ctx)
		if err != nil {
			fail("approved orgs: %v", err)
		}
		r := &acl.Renderer{ConfigPath: os.Args[3], StorageDirPrefix: os.Args[4], ReloadFake: true}
		if err := r.Render(ctx, prefixes); err != nil {
			fail("render: %v", err)
		}
	case len(os.Args) == 5 && os.Args[1] == "slot-pool":
		size, err := strconv.Atoi(os.Args[4])
		if err != nil {
			fail("size: %v", err)
		}
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		n, err := reg.InitializeSlotPool(context.Background(), os.Args[3], size)
		if err != nil {
			fail("slot pool: %v", err)
		}
		fmt.Println(n)
	case len(os.Args) == 3 && os.Args[1] == "start-fills":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		n, err := reg.RunStartFills(context.Background())
		if err != nil {
			fail("start fills: %v", err)
		}
		fmt.Printf("labels=%d grants=%d stamps=%d\n", n.Labels, n.Grants, n.Stamps)
	case len(os.Args) == 5 && os.Args[1] == "rerender":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		ctx, cancel := context.WithTimeout(context.Background(), 2500*time.Millisecond)
		defer cancel()
		api.KeepACLRendered(ctx, reg, &acl.Renderer{ConfigPath: os.Args[3], StorageDirPrefix: os.Args[4], ReloadFake: true}, time.Second)
	default:
		fmt.Fprintln(os.Stderr, "usage: harness-schema <postgres dsn>\n       harness-schema render <postgres dsn> <config path> <storage dir>\n"+
			"       harness-schema slot-pool <postgres dsn> <salt> <size>\n       harness-schema start-fills <postgres dsn>\n"+
			"       harness-schema rerender <postgres dsn> <config path> <storage dir>")
		os.Exit(2)
	}
}
