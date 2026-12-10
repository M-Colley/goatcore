// Command pubsub-export serializes the current goat-zenoh-portal state
// (vendors + topics + schemas + per-language code examples) to the
// state-of-record filesystem layout described in
// docs/design/pubsub-state-as-code.md.
//
// Typical use is from the Ansible role pubsub-state-repo or from the
// portal's POST /api/admin/snapshot endpoint (which calls the same
// underlying pubsubstate.Snapshot helper in-process). Standalone use:
//
//	pubsub-export --dsn "$PORTAL_DB_DSN" \
//	              --schema-dir /var/lib/goat-portal/schemas \
//	              --out-dir ./pubsub-state
//
// It only reads: it opens the registry with registry.OpenExisting, which
// applies no migration and refuses a database the portal has not migrated.
// It runs at the goatnet's hub only (inventory S3, class 5): away from the hub,
// as the registry records it (portal_at_hub()), it refuses with GB-568 before
// it creates or writes anything.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pubsubstate"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/schemastore"
)

const version = "0.1.0"

func main() {
	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo})))
	if err := run(os.Args[1:]); err != nil {
		var u usageError
		if errors.As(err, &u) {
			fmt.Fprintln(os.Stderr, "pubsub-export:", err)
			os.Exit(2)
		}
		slog.Error("pubsub-export", "err", err)
		os.Exit(1)
	}
}

// usageError is a command line the tool cannot run: exit 2.
type usageError struct{ error }

func run(args []string) error {
	fs := flag.NewFlagSet("pubsub-export", flag.ContinueOnError)
	dsn := fs.String("dsn", os.Getenv("PORTAL_DB_DSN"), "Postgres DSN of the portal registry (default $PORTAL_DB_DSN; required)")
	schemaDir := fs.String("schema-dir", "", "path to portal schemastore root (required)")
	outDir := fs.String("out-dir", "pubsub-state", "directory to write the state repo into")
	portalVersion := fs.String("portal-version", version, "portal binary version to record in MANIFEST")
	if err := fs.Parse(args); err != nil {
		return usageError{err}
	}

	if *dsn == "" || *schemaDir == "" {
		fs.Usage()
		return usageError{errors.New("--dsn (or PORTAL_DB_DSN) and --schema-dir are required")}
	}

	reg, err := registry.OpenExisting(*dsn)
	if err != nil {
		return fmt.Errorf("open registry: %w", err)
	}
	defer reg.Close()

	// Inventory S3, class 5: the state of record is exported at the hub only,
	// before anything is written here.
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if err := refuseAwayFromHub(ctx, reg); err != nil {
		return err
	}

	store, err := schemastore.New(*schemaDir)
	if err != nil {
		return fmt.Errorf("open schemastore: %w", err)
	}

	state, err := pubsubstate.Snapshot(ctx, reg, store)
	if err != nil {
		return fmt.Errorf("snapshot: %w", err)
	}
	manifest, err := pubsubstate.WriteRepo(*outDir, state, *portalVersion, time.Now().Unix())
	if err != nil {
		return fmt.Errorf("write repo: %w", err)
	}
	slog.Info("exported",
		"out_dir", *outDir,
		"vendors", manifest.VendorCount,
		"topics", manifest.TopicCount,
		"schemas", manifest.SchemaCount,
		"examples", manifest.ExampleCount,
		"content_sha256", manifest.ContentSHA256,
	)
	return nil
}

// refuseAwayFromHub stops the export at a site that is not the hub. Another
// site's copy of the registry may be behind the hub's or ahead of it while cut
// off, and the state repository is the goatnet's one record, so it is written
// from the hub's copy only.
func refuseAwayFromHub(ctx context.Context, reg *registry.Registry) error {
	at, err := reg.AtHub(ctx)
	if err != nil {
		return fmt.Errorf("read whether this registry is at the hub: %w", err)
	}
	if at {
		return nil
	}
	site, _ := reg.Site(ctx)
	hub, _ := reg.HubSite(ctx)
	if hub == "" {
		hub = "none recorded"
	}
	return fmt.Errorf("pubsub-export refuses (GB-568): this registry is at site %s and the goatnet's hub is %s; "+
		"the state repository is exported at the hub only: run pubsub-export there", site, hub)
}
