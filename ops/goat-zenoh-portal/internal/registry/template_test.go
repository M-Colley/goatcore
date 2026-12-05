package registry

import (
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
)

// templateDSN is registrytest.DSN for the tests inside this package, which
// cannot import registrytest: a new database at the current schema, cloned
// from a template migrated once per server.
func templateDSN(t testing.TB) string {
	t.Helper()
	return pgtest.TemplateDSN(t, Fingerprint(), func(dsn string) error {
		r, err := MigrateAndOpen(dsn)
		if err != nil {
			return err
		}
		return r.Close()
	})
}
