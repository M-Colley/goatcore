package registry

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgstore"
)

// InstallScript returns the SQL that brings a registry database to this
// build's schema, for the database's bootstrap role to run in one session
// (goat-zenoh-portal-store, tasks/schema.yml, through `goat-zenoh-portal
// install-sql`). Every object it creates belongs to owner, a role that cannot
// log in and that no login is a member of; the session takes that role with
// SET ROLE, which the bootstrap role may do without being a member. login, the
// portal's own database login, is then granted what the running portal uses
// and nothing more: CONNECT and TEMPORARY on the database (a temporary table
// lives in its own session, and every registry function ends its search_path
// in pg_temp, so none reads one in place of a registry table), USAGE on the
// public schema,
// SELECT, INSERT, UPDATE and DELETE on every table but schema_migrations
// (SELECT only) and the two tables only Spock's apply and a re-seed write
// (goat_reseed_copy, portal_apply_refused, portal_slot_reassert_due: nothing), USAGE on every sequence, and EXECUTE on every function that
// is not a trigger function. The running portal applies no migration
// (Open).
//
// Each migration not yet recorded in schema_migrations is applied in its own
// transaction under the same advisory lock pgstore.Migrate takes. The script
// is plain SQL with no client commands, and is safe to run again: a second
// run applies nothing and grants the same.
func InstallScript(owner, login string) (string, error) {
	return installScript(owner, login, "", Migrations, false)
}

// InstallScriptIn is InstallScript for a registry kept in schema of a database
// shared with goat's other admin stores (ADR 1296 D1): the database belongs to
// its bootstrap role and is left as it is (its grants are the installer's to
// make), and the schema, created for owner when it is absent, holds the
// registry. A schema another role owns is refused. Each function in the schema
// whose search_path names public, as a registry copied there from its own
// database's public schema has (ops/postgres/admin-stores-merge/merge.sh), names
// the schema instead, so it reads the registry's tables where they now are.
// login gets USAGE on the schema and the same rights in it as InstallScript
// grants; connecting to the database is granted by the installer.
func InstallScriptIn(owner, login, schema string) (string, error) {
	if !schemaName.MatchString(schema) || schema == "public" {
		return "", fmt.Errorf("install script: the schema must be a lower-case name of letters, digits and _, not public: %q", schema)
	}
	return installScript(owner, login, schema, Migrations, false)
}

// schemaName is the shape of a schema the installer names: one the shell and
// SQL around it need not quote.
var schemaName = regexp.MustCompile(`^[a-z_][a-z0-9_]{0,62}$`)

// InstallScriptUpTo is InstallScript stopped after schema version upto, for
// the SQLite import (store-migrate import fills a version 1 database as the
// login; the next full install applies the later versions to its rows). It
// also grants the login UPDATE on the sequences, so the import can set them;
// the full install takes that back.
func InstallScriptUpTo(owner, login string, upto int) (string, error) {
	var ms []pgstore.Migration
	for _, m := range Migrations {
		if m.Version <= upto {
			ms = append(ms, m)
		}
	}
	if len(ms) == 0 || upto >= SchemaVersion() {
		return "", fmt.Errorf("install script: --upto takes a version from %d to %d", Migrations[0].Version, SchemaVersion()-1)
	}
	return installScript(owner, login, "", ms, true)
}

func installScript(owner, login, schema string, migrations []pgstore.Migration, sequenceUpdate bool) (string, error) {
	if owner == "" || login == "" || owner == login {
		return "", fmt.Errorf("install script: the owner role and the login must be two different, named roles")
	}
	o, l := quoteIdent(owner), quoteIdent(login)
	// ns is the registry's schema as SQL names it; nsLit as a string literal.
	ns, nsLit := "public", "'public'"
	if schema != "" {
		ns, nsLit = quoteIdent(schema), "'"+schema+"'"
	}
	var b strings.Builder
	b.WriteString("-- The registry schema, installed by the database's bootstrap role as " + o + ".\n")
	b.WriteString("SET search_path = pg_catalog, pg_temp;\n")
	if schema == "" {
		// The owner owns the database, and so its public schema (pg_database_owner).
		b.WriteString("DO $goat_install$ BEGIN\n  EXECUTE pg_catalog.format('ALTER DATABASE %I OWNER TO " + escapeFormat(o) + "', pg_catalog.current_database());\nEND $goat_install$;\n")
	} else {
		// The owner owns the registry's schema; the database stays its
		// bootstrap role's.
		b.WriteString("CREATE SCHEMA IF NOT EXISTS " + ns + " AUTHORIZATION " + o + ";\n")
		b.WriteString("DO $goat_install$ BEGIN\n  IF (SELECT n.nspowner FROM pg_catalog.pg_namespace n WHERE n.nspname = " + nsLit + ") <> " +
			"(SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = " + quoteLiteral(owner) + ") THEN\n" +
			"    RAISE EXCEPTION 'schema % belongs to %, not to the registry''s owner role', " + nsLit + ",\n" +
			"      (SELECT pg_catalog.pg_get_userbyid(n.nspowner) FROM pg_catalog.pg_namespace n WHERE n.nspname = " + nsLit + ");\n" +
			"  END IF;\nEND $goat_install$;\n")
	}
	b.WriteString("SET ROLE " + o + ";\n")
	if schema != "" {
		// A registry copied from its own database's public schema keeps
		// search_path settings that name public; they name its schema now.
		b.WriteString(`DO $goat_install$ DECLARE f regprocedure; cfg text; was text; now text; BEGIN
  FOR f, cfg IN SELECT p.oid::regprocedure, c FROM pg_catalog.pg_proc p, pg_catalog.unnest(p.proconfig) c
                 WHERE p.pronamespace = ` + nsLit + `::regnamespace AND c LIKE 'search_path=%' LOOP
    was := pg_catalog.substr(cfg, 13);
    SELECT pg_catalog.string_agg(CASE WHEN e = 'public' THEN pg_catalog.quote_ident(` + nsLit + `) ELSE e END, ', ' ORDER BY n)
      INTO now FROM pg_catalog.unnest(pg_catalog.string_to_array(was, ', ')) WITH ORDINALITY AS x(e, n);
    IF now IS DISTINCT FROM was THEN
      EXECUTE pg_catalog.format('ALTER FUNCTION %s SET search_path = %s', f, now);
    END IF;
  END LOOP;
END $goat_install$;
`)
	}
	b.WriteString("SET search_path = " + ns + ", pg_catalog;\n")
	b.WriteString("CREATE TABLE IF NOT EXISTS schema_migrations (\n  version    INTEGER PRIMARY KEY,\n  applied_at BIGINT NOT NULL\n);\n")
	for _, m := range migrations {
		tag := fmt.Sprintf("$goat_migration_%d$", m.Version)
		if strings.Contains(m.SQL, tag) || strings.Contains(m.SQL, "$goat_install$") {
			return "", fmt.Errorf("install script: migration %d holds its own quoting tag", m.Version)
		}
		fmt.Fprintf(&b, "BEGIN;\nSELECT pg_advisory_xact_lock(%d);\n", pgstore.MigrationLockKey)
		fmt.Fprintf(&b, "DO $goat_install$ BEGIN\n  IF NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = %d) THEN\n", m.Version)
		fmt.Fprintf(&b, "    EXECUTE %s%s%s;\n", tag, m.SQL, tag)
		fmt.Fprintf(&b, "    INSERT INTO schema_migrations (version, applied_at) VALUES (%d, extract(epoch FROM now())::bigint);\n", m.Version)
		b.WriteString("  END IF;\nEND $goat_install$;\nCOMMIT;\n")
	}
	if schema == "" {
		b.WriteString(`BEGIN;
DO $goat_install$ BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO ` + escapeFormat(l) + `', current_database());
END $goat_install$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ` + l + `;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, ` + l + `;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ` + l + `;
REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM ` + l + `;
DO $goat_install$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['public.goat_reseed_copy', 'public.portal_apply_refused', 'public.portal_slot_reassert_due'] LOOP
    IF to_regclass(t) IS NOT NULL THEN
      EXECUTE format('REVOKE ALL ON %s FROM ` + escapeFormat(l) + `', t);
    END IF;
  END LOOP;
END $goat_install$;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, ` + l + `;
GRANT ` + seqGrant(sequenceUpdate) + ` ON ALL SEQUENCES IN SCHEMA public TO ` + l + `;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, ` + l + `;
DO $goat_install$ DECLARE f regprocedure; BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
            WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f'
              AND p.prorettype <> 'trigger'::regtype LOOP
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO ` + escapeFormat(l) + `', f);
  END LOOP;
END $goat_install$;
COMMIT;
RESET ROLE;
`)
		return b.String(), nil
	}
	// In a shared database: the same grants in the registry's schema. CONNECT
	// and TEMPORARY on the database are the installer's to grant.
	b.WriteString(`BEGIN;
REVOKE ALL ON SCHEMA ` + ns + ` FROM PUBLIC;
GRANT USAGE ON SCHEMA ` + ns + ` TO ` + l + `;
REVOKE ALL ON ALL TABLES IN SCHEMA ` + ns + ` FROM PUBLIC, ` + l + `;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ` + ns + ` TO ` + l + `;
REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM ` + l + `;
DO $goat_install$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['goat_reseed_copy', 'portal_apply_refused', 'portal_slot_reassert_due'] LOOP
    IF to_regclass(quote_ident(` + nsLit + `) || '.' || t) IS NOT NULL THEN
      EXECUTE format('REVOKE ALL ON %I.%I FROM ` + escapeFormat(l) + `', ` + nsLit + `, t);
    END IF;
  END LOOP;
END $goat_install$;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA ` + ns + ` FROM PUBLIC, ` + l + `;
GRANT ` + seqGrant(sequenceUpdate) + ` ON ALL SEQUENCES IN SCHEMA ` + ns + ` TO ` + l + `;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA ` + ns + ` FROM PUBLIC, ` + l + `;
DO $goat_install$ DECLARE f regprocedure; BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
            WHERE p.pronamespace = ` + nsLit + `::regnamespace AND p.prokind = 'f'
              AND p.prorettype <> 'trigger'::regtype LOOP
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO ` + escapeFormat(l) + `', f);
  END LOOP;
END $goat_install$;
COMMIT;
RESET ROLE;
`)
	return b.String(), nil
}

func seqGrant(update bool) string {
	if update {
		return "USAGE, UPDATE"
	}
	return "USAGE"
}

func quoteIdent(s string) string { return `"` + strings.ReplaceAll(s, `"`, `""`) + `"` }

func quoteLiteral(s string) string { return `'` + strings.ReplaceAll(s, `'`, `''`) + `'` }

// escapeFormat makes s safe inside a format() string literal.
func escapeFormat(s string) string {
	return strings.ReplaceAll(strings.ReplaceAll(s, `'`, `''`), `%`, `%%`)
}

// SchemaVersion is the schema version this build installs: its last
// migration's.
func SchemaVersion() int { return Migrations[len(Migrations)-1].Version }
