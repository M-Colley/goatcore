package pgtest

import (
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"os"
	"testing"
)

// Two clones of one template start with what prepare built, never see each
// other's rows, and prepare runs once per fingerprint.
func TestTemplateDSNClonesAreIsolated(t *testing.T) {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	fingerprint := "pgtest-self-test-" + hex.EncodeToString(b[:])
	prepared := 0
	prepare := func(dsn string) error {
		prepared++
		db, err := sql.Open("pgx", dsn)
		if err != nil {
			return err
		}
		defer func() { _ = db.Close() }() //nolint:errcheck // test helper
		_, err = db.Exec(`CREATE TABLE seen (v text); INSERT INTO seen VALUES ('from-template')`)
		return err
	}

	open := func() *sql.DB {
		db, err := sql.Open("pgx", TemplateDSN(t, fingerprint, prepare))
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = db.Close() })
		return db
	}
	a, c := open(), open()
	t.Cleanup(func() { dropTemplate(t, fingerprint) })

	if prepared != 1 {
		t.Fatalf("prepare ran %d times for one fingerprint, want 1", prepared)
	}
	if _, err := a.Exec(`INSERT INTO seen VALUES ('only-in-a')`); err != nil {
		t.Fatal(err)
	}
	count := func(db *sql.DB) int {
		var n int
		if err := db.QueryRow(`SELECT count(*) FROM seen`).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	if got := count(a); got != 2 {
		t.Errorf("first clone has %d rows, want 2 (template row + its own)", got)
	}
	if got := count(c); got != 1 {
		t.Errorf("second clone has %d rows, want 1 (template row only): clones share data", got)
	}
}

// dropTemplate removes the self-test's template, so the test leaves no
// database behind on a long-lived server.
func dropTemplate(t *testing.T, fingerprint string) {
	t.Helper()
	templatesMu.Lock()
	name := templates[fingerprint]
	delete(templates, fingerprint)
	templatesMu.Unlock()
	if name == "" {
		return
	}
	db, err := sql.Open("pgx", os.Getenv(EnvDSN))
	if err != nil {
		t.Logf("drop template %s: %v", name, err)
		return
	}
	defer func() { _ = db.Close() }() //nolint:errcheck // test teardown
	if _, err := db.Exec(`DROP DATABASE IF EXISTS ` + name + ` WITH (FORCE)`); err != nil {
		t.Logf("drop template %s: %v", name, err)
	}
}
