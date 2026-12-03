// Package registrytest gives a test its own Postgres database already at the
// registry's current schema.
//
// Every test that opens a registry used to apply every migration to a fresh
// schema (pgtest.DSN). The DDL is the same each time; replaying it is most of
// what such a test costs. DSN applies it once per server, to a template
// database named for the migrations' content, and clones the template for
// each test (pgtest.TemplateDSN). registry.Open on the clone finds every
// version recorded and applies nothing.
//
// Tests inside package registry cannot import this package (it imports
// registry); they call pgtest.TemplateDSN with registry.Fingerprint and
// registry.Open themselves.
package registrytest

import (
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// DSN returns the DSN of a new database at the registry's current schema,
// removed when the test ends. The test is skipped when TEST_PG_DSN is unset.
func DSN(t testing.TB) string {
	t.Helper()
	return pgtest.TemplateDSN(t, registry.Fingerprint(), Prepare)
}

// Prepare migrates the database at dsn to the current schema and closes it.
func Prepare(dsn string) error {
	r, err := registry.Open(dsn)
	if err != nil {
		return err
	}
	return r.Close()
}
