#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
#
# ops/ansible/files/admin-stores-shared-database.sh: the shared database goat's
# admin stores live in, one schema each (ADR 1296 D1, D4). Run inside the
# Postgres container by ops/ansible/tasks/admin-stores-shared-database.yml and
# the store roles as
#
#   docker exec -i <container> sh <this file> <mode> <database> [<arg> ...]
#
# over the container's local socket as its bootstrap role. <database> is the
# shared database (goat_admin).
#
# Modes:
#   check <database> <old>:<schema> ...
#       GB-593: refuses when an old store database <old> holds rows in a
#       table that <database>.<schema> does not have, or holds rows
#       (schema_migrations aside) while <schema> holds none; an empty table
#       the schema lacks (one a service makes on every start) does not count, so no service is pointed at an empty
#       schema while its data sits in the old database. A missing <old> passes:
#       a new goatnet never has one, and a migrated site drops it at the end.
#       Writes nothing.
#   database <database> replicated|local
#       creates <database> for the bootstrap role from template0 when it is
#       absent (prints "created <database>"), refuses one another role owns or,
#       when local (spock_mesh_databases does not name it), one carrying the
#       spock extension (GB-538), and takes CONNECT and TEMPORARY on it and
#       every right on its public schema from PUBLIC.
#   connect <database> <login> [temporary]
#       lets <login> connect (and make temporary tables); prints "granted" when
#       that changed anything.
#   login-schema <database> <login> <schema>
#       the schema of a store whose service applies its own migrations (the ID
#       console's): created for <login> when absent (prints "created"), given
#       to <login> when the bootstrap role or pg_database_owner holds it (as
#       ops/postgres/admin-stores-merge/merge.sh leaves it), refused when
#       another role holds it or anything in it, and closed to PUBLIC.
#   spock-access <database> <login> <replicator>
#       the spock schema of a replicated shared database, least privilege:
#       PUBLIC has no EXECUTE on spock functions, and each login holds only
#       what it calls. Makes the spock extension in <database> when absent;
#       takes EXECUTE on every spock routine from PUBLIC; gives <replicator>
#       EXECUTE on every spock routine (the grant spock-mesh-peering gives it,
#       kept here so a routine an extension update adds is covered at the next
#       deploy); gives <login> (the ID console's) USAGE on schema spock, SELECT
#       on spock.replication_set_table and EXECUTE on spock.sub_show_status
#       (interim, for the org registry's cut-off check, until that check reads
#       Spock's tables instead). A <replicator> role that does not exist is
#       skipped. One transaction; prints "granted" when that changed anything.
#       Run only where
#       spock_mesh_databases names <database>, so the extension is the one
#       spock-mesh-peering would make there: made first, the grants stand
#       before spock-mesh-peering reaches the database.
#
# Every session runs as the bootstrap role whatever role a setting names (role
# none), starts with search_path pg_catalog, pg_temp, no non-system view or
# foreign table and standard_conforming_strings on, and names every object
# outside pg_catalog with its schema.
set -eu
[ $# -ge 2 ] || { echo "usage: admin-stores-shared-database <mode> <database> [<arg> ...]" >&2; exit 2; }
mode=$1 db=$2
shift 2
name_ok() {
  case $1 in
    '' | *[!a-z0-9_]* | [0-9]*) echo "admin-stores-shared-database: '$1' is not a lower-case name of letters, digits and _" >&2; exit 2 ;;
  esac
}
name_ok "$db"
pg() { PGOPTIONS='-c role=none -c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on' psql -X -U postgres -v ON_ERROR_STOP=1 "$@"; }
q() { pg -qtA -d "$1" -c "$2"; }
refuse() { echo "admin-stores-shared-database: $*" >&2; exit 1; }
boot=$(q postgres "SELECT rolname FROM pg_catalog.pg_roles WHERE oid = 10")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
db_owner() { q postgres "SELECT pg_catalog.pg_get_userbyid(datdba) FROM pg_catalog.pg_database WHERE datname = '$1'"; }
schema_owner() { q "$1" "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = '$2'"; }

# The tables of <database>.<schema>, one per line, as "<name> <has rows>"
# (1 when the table holds a row; schema_migrations always reads 0).
tables() {
  for t in $(q "$1" "SELECT c.relname FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                      WHERE n.nspname = '$2' AND c.relkind IN ('r', 'p') ORDER BY 1"); do
    case $t in '' | *[!a-z0-9_]*) refuse "$1.$2 has a table named '$t'" ;; esac
    if [ "$t" = schema_migrations ]; then echo "$t 0"; continue; fi
    echo "$t $(q "$1" "SELECT count(*) FROM (SELECT 1 FROM \"$2\".\"$t\" LIMIT 1) x")"
  done
}

case $mode in
  check)
    [ $# -ge 1 ] || refuse "check takes <old>:<schema> pairs"
    have_db=$(db_owner "$db")
    for pair in "$@"; do
      old=${pair%%:*} schema=${pair#*:}
      name_ok "$old"; name_ok "$schema"
      [ -n "$(db_owner "$old")" ] || continue
      allow=$(q postgres "SELECT datallowconn FROM pg_catalog.pg_database WHERE datname = '$old'")
      [ "$allow" = t ] || refuse "GB-593: $old does not take connections, so whether it still holds the store's data cannot be read; allow connections to it (ALTER DATABASE $old ALLOW_CONNECTIONS true) or finish its migration with ops/postgres/admin-stores-merge/drive.sh"
      tables "$old" public > "$work/old"
      : > "$work/new"
      if [ -n "$have_db" ] && [ "$(q "$db" "SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname = '$schema'")" = 1 ]; then
        tables "$db" "$schema" > "$work/new"
      fi
      cut -d' ' -f1 "$work/new" > "$work/new.names"
      # Only a table with a row counts: one the service makes empty on every
      # start (the console's admin_invites) holds nothing to lose.
      missing=$(awk '$2 == 1 { print $1 }' "$work/old" | grep -vxF -f "$work/new.names" | tr '\n' ' ' | sed 's/ $//' || true)
      old_rows=$(awk '$2 == 1' "$work/old" | wc -l | tr -d ' ')
      new_rows=$(awk '$2 == 1' "$work/new" | wc -l | tr -d ' ')
      if [ -n "$missing" ]; then
        refuse "GB-593: $old still holds rows in tables that $db.$schema does not have ($missing). The store's data has not moved: migrate this site with ops/postgres/admin-stores-merge/drive.sh (preflight, backup, merge) before admin_stores_shared_database is true, or set it false. Nothing was changed."
      fi
      if [ "$old_rows" -gt 0 ] && [ "$new_rows" = 0 ]; then
        refuse "GB-593: $old holds rows and $db.$schema holds none. The store's data has not moved: migrate this site with ops/postgres/admin-stores-merge/drive.sh (preflight, backup, merge) before admin_stores_shared_database is true, or set it false. Nothing was changed."
      fi
      echo "$old: every table is in $db.$schema"
    done
    ;;

  database)
    o=$(db_owner "$db")
    if [ -z "$o" ]; then
      q postgres "CREATE DATABASE $db TEMPLATE template0"
      o=$(db_owner "$db")
      echo "created $db"
    fi
    [ "$o" = "$boot" ] || refuse "$db belongs to $o, not $boot; the admin stores' shared database is the bootstrap role's (ADR 1296 D1)"
    case ${1:-} in
      replicated) ;;
      local)
        n=$(q "$db" "SELECT count(*) FROM pg_catalog.pg_extension WHERE extname = 'spock'")
        [ "$n" = 0 ] || refuse "GB-538: $db carries the spock extension and spock_mesh_databases does not name it; the admin stores replicate only in a database it names" ;;
      *) refuse "database takes replicated or local: '${1:-}'" ;;
    esac
    q postgres "REVOKE ALL ON DATABASE $db FROM PUBLIC"
    q "$db" "REVOKE ALL ON SCHEMA public FROM PUBLIC"
    ;;

  connect)
    login=${1:-} temp=${2:-}
    name_ok "$login"
    [ "$(q postgres "SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname = '$login'")" = 1 ] ||
      refuse "the login $login does not exist; run the store role with postgres_superuser_password, which creates it"
    want="CONNECT"
    [ "$temp" != temporary ] || want="CONNECT, TEMPORARY"
    had=$(q postgres "SELECT pg_catalog.has_database_privilege('$login', '$db', 'CONNECT')::int + pg_catalog.has_database_privilege('$login', '$db', 'TEMPORARY')::int")
    q postgres "GRANT $want ON DATABASE $db TO $login"
    now=$(q postgres "SELECT pg_catalog.has_database_privilege('$login', '$db', 'CONNECT')::int + pg_catalog.has_database_privilege('$login', '$db', 'TEMPORARY')::int")
    [ "$had" = "$now" ] || echo granted
    ;;

  login-schema)
    login=${1:-} schema=${2:-}
    name_ok "$login"; name_ok "$schema"
    [ "$schema" != public ] || refuse "a store's schema is its own, not public"
    [ "$(q postgres "SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname = '$login'")" = 1 ] ||
      refuse "the login $login does not exist; run the store role with postgres_superuser_password, which creates it"
    so=$(schema_owner "$db" "$schema")
    if [ -z "$so" ]; then
      q "$db" "CREATE SCHEMA $schema AUTHORIZATION $login"
      echo created
    elif [ "$so" = "$boot" ] || [ "$so" = pg_database_owner ]; then
      q "$db" "ALTER SCHEMA $schema OWNER TO $login"
      echo "given to $login"
    elif [ "$so" != "$login" ]; then
      refuse "$db.$schema belongs to $so, not $login"
    fi
    held=$(q "$db" "SELECT pg_catalog.string_agg(x, ', ' ORDER BY x) FROM (
        SELECT 'relation ' || relname AS x, relowner AS o FROM pg_catalog.pg_class WHERE relnamespace = '$schema'::regnamespace
        UNION ALL SELECT 'function ' || proname, proowner FROM pg_catalog.pg_proc WHERE pronamespace = '$schema'::regnamespace
        UNION ALL SELECT 'type ' || typname, typowner FROM pg_catalog.pg_type WHERE typnamespace = '$schema'::regnamespace AND typrelid = 0) f
       WHERE pg_catalog.pg_get_userbyid(o) <> '$login'")
    [ -z "$held" ] || refuse "$db.$schema holds objects $login does not own ($held); the store's service could not migrate them"
    q "$db" "REVOKE ALL ON SCHEMA $schema FROM PUBLIC"
    ;;

  spock-access)
    login=${1:-} repl=${2:-}
    name_ok "$login"; name_ok "$repl"
    [ "$(q postgres "SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname = '$login'")" = 1 ] ||
      refuse "the login $login does not exist; run the store role with postgres_superuser_password, which creates it"
    # One line per privilege this mode sets, to tell whether a run changed any.
    held() {
      q "$db" "SELECT CASE WHEN pg_catalog.to_regnamespace('spock') IS NULL THEN 'none' ELSE pg_catalog.concat_ws('|',
          (SELECT pg_catalog.count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'spock'::regnamespace
              AND (p.proacl IS NULL OR EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a
                                               WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'))),
          (SELECT pg_catalog.count(*) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_roles r ON r.rolname = '$repl'
            WHERE p.pronamespace = 'spock'::regnamespace AND NOT pg_catalog.has_function_privilege(r.oid, p.oid, 'EXECUTE')),
          pg_catalog.has_schema_privilege('$login', 'spock', 'USAGE'),
          CASE WHEN pg_catalog.to_regclass('spock.replication_set_table') IS NULL THEN NULL
               ELSE pg_catalog.has_table_privilege('$login', 'spock.replication_set_table', 'SELECT') END,
          (SELECT pg_catalog.string_agg(pg_catalog.has_function_privilege(r.oid, p.oid, 'EXECUTE')::text, ',' ORDER BY r.rolname)
             FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_roles r ON r.rolname = '$login'
            WHERE p.pronamespace = 'spock'::regnamespace AND p.proname = 'sub_show_status')) END"
    }
    q "$db" "CREATE EXTENSION IF NOT EXISTS spock"
    had=$(held)
    q "$db" "DO \$\$
    DECLARE f pg_catalog.regprocedure;
    BEGIN
      IF pg_catalog.to_regnamespace('spock') IS NULL THEN RETURN; END IF;
      EXECUTE 'REVOKE EXECUTE ON ALL ROUTINES IN SCHEMA spock FROM PUBLIC';
      IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '$repl') THEN
        EXECUTE 'GRANT EXECUTE ON ALL ROUTINES IN SCHEMA spock TO $repl';
      END IF;
      EXECUTE 'GRANT USAGE ON SCHEMA spock TO $login';
      IF pg_catalog.to_regclass('spock.replication_set_table') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON spock.replication_set_table TO $login';
      END IF;
      FOR f IN SELECT p.oid::pg_catalog.regprocedure FROM pg_catalog.pg_proc p
                WHERE p.pronamespace = 'spock'::regnamespace AND p.proname = 'sub_show_status' LOOP
        EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION %s TO %I', f, '$login');
      END LOOP;
    END \$\$"
    [ "$had" = "$(held)" ] || echo granted
    ;;

  *) echo "admin-stores-shared-database: no mode '$mode'" >&2; exit 2 ;;
esac
