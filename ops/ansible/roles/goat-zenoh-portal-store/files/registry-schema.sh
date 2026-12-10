#!/bin/sh
# goat-zenoh-portal-store / files/registry-schema.sh: the portal registry's
# schema, run inside the Postgres container by tasks/schema.yml as
#
#   docker exec -i <container> sh <this file> <mode> <database> <owner> <login> [<arg>]
#
# over the container's local socket as its bootstrap role (design
# island-mode-multi-writer.md §5.2). <owner> is the role that owns the schema
# and cannot log in; <login> is the portal's own database login.
#
# Modes:
#   state        prints state=absent|installed|empty|cutover, with the
#                database's owner and connection limit (for a move that began
#                and did not finish, the ones it had before the move), and for
#                cutover the old database's highest recorded schema version
#                (read with COPY; 0 when it has none), so the move can install
#                <database>_next at that version
#   install      (install SQL on stdin) creates the database for <owner> when
#                it is absent and installs the schema; a database without the
#                schema is refused first when its public schema holds anything,
#                and one with the schema when it holds an object <owner> does
#                not own; either way when a role other than <owner> may create
#                there (CREATE is taken from PUBLIC, then every other session
#                in the database that holds a transaction id is ended, and
#                every other session when CREATE was open), or it has a
#                prepared transaction; then checks that <owner>
#                owns everything in the public schema and <login> can change
#                none of it
#   check        (install SQL on stdin) installs the schema into a new database
#                <database>_next, made from template0 and taking no connection
#                until the move, and compares the old database's catalog with
#                it; fails, naming what differs, when the old one carries a
#                database or role setting, or holds a relation, index or
#                constraint the schema does not, or a column whose name,
#                position, type or collation differs
#   copy         makes <database>_next the registry: the old database is taken
#                from the login and closed to it (its owner and connection
#                limit recorded once, on the database), checked and compared
#                again, its schema versions read and matched with the ones
#                <database>_next was installed with (the build's, or the old
#                database's own version when it is older; the install step then
#                brings it forward),
#                its rows copied (data only, in one transaction) with the
#                sequences and counted on both sides, and it is renamed and kept with
#                connections off, all in one transaction
#   abandon      (<arg> = owner:connection-limit from state) removes
#                <database>_next and gives the old database back to the owner
#                and connection limit it had before the move; when the move had
#                already committed, finishes it and says so
#   shared-install  (install SQL on stdin, <arg> = the registry's schema) the
#                registry in schema <arg> of <database>, the database goat's
#                admin stores share (ADR 1296 D1), which the bootstrap role
#                owns: the schema is created for <owner>, or given to it when
#                the bootstrap role or pg_database_owner holds it (as
#                ops/postgres/admin-stores-merge/merge.sh leaves it); refused
#                when another role holds it, holds an object in it, or may
#                create in it; then the schema is installed, <login> may
#                connect and make temporary tables, and the same checks as
#                install's hold in the schema, with every function's
#                search_path naming it and none naming public; <database>
#                may carry the spock extension only when the environment sets
#                REGISTRY_REPLICATED=yes (spock_mesh_databases names it)
#   kept         lists the kept databases
#   remove-kept  (<arg> = a kept database's exact name) removes it; a name
#                already removed is a note
#
# Every session runs as the bootstrap role whatever role a setting names (role
# none), starts with search_path pg_catalog, pg_temp, no non-system view or
# foreign table, and standard_conforming_strings on, and names every object
# outside pg_catalog with its schema. In the database the registry moves from,
# this script reads the catalog, and reads table data only with COPY and
# pg_dump: its schema versions once before the move (state), as a hint for the
# version <database>_next is installed at, and everything, versions included
# and checked again, after that database is closed to the login.
set -eu
[ $# -ge 4 ] || { echo "usage: registry-schema <mode> <database> <owner> <login> [<arg>]" >&2; exit 2; }
mode=$1 db=$2 owner=$3 login=$4 arg=${5:-}
for n in "$db" "$owner" "$login"; do
  case $n in
    '' | *[!a-z0-9_]* | [0-9]*) echo "registry-schema: '$n' is not a lower-case name of letters, digits and _" >&2; exit 2 ;;
  esac
done
[ "$owner" != "$login" ] || { echo "registry-schema: the owner role and the login must differ" >&2; exit 2; }
next=${db}_next
kept_prefix=${db}_before_installer_
PGOPTIONS='-c role=none -c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on'
export PGOPTIONS
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Every psql session of this script, as the bootstrap role.
pg() { PGOPTIONS='-c role=none -c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on' psql -X -U postgres -v ON_ERROR_STOP=1 "$@"; }
q() { pg -qtA -d "$1" -c "$2"; }
refuse() { echo "registry-schema: $*" >&2; exit 1; }
boot=$(q postgres "SELECT rolname FROM pg_catalog.pg_roles WHERE oid = 10")

# A session in <database> runs as the bootstrap role; one that does not is
# refused.
as_boot() {
  u=$(q "$1" "SELECT current_user")
  [ "$u" = "$boot" ] || refuse "GB-538: a session in $1 runs as $u, not $boot; remove the setting that names that role (ALTER DATABASE $1 RESET role)"
}

db_owner() { q postgres "SELECT pg_catalog.pg_get_userbyid(datdba) FROM pg_catalog.pg_database WHERE datname = '$1'"; }

# Objects in the public schema: relations, functions, types that are not a
# relation's row type.
public_objects() {
  q "$1" "SELECT (SELECT count(*) FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace)
               + (SELECT count(*) FROM pg_catalog.pg_proc WHERE pronamespace = 'public'::regnamespace)
               + (SELECT count(*) FROM pg_catalog.pg_type WHERE typnamespace = 'public'::regnamespace AND typrelid = 0)"
}

# The roles other than the owner role, the bootstrap role and
# pg_database_owner that may create in <database>'s public schema.
public_creators() {
  q "$1" "SELECT pg_catalog.string_agg(DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END, ', ')
            FROM pg_catalog.pg_namespace n,
                 pg_catalog.aclexplode(coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))) a
           WHERE n.nspname = 'public' AND a.privilege_type = 'CREATE'
             AND a.grantee NOT IN (10, 'pg_database_owner'::pg_catalog.regrole::pg_catalog.oid,
                                   (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner'))"
}

# Before the schema is installed or brought forward. CREATE on the public
# schema is taken from PUBLIC. Every other session in the database that holds
# a transaction id is then ended, and when a role other than the owner role
# could create there, every other session, so nothing one had not committed
# stays; a session that ended by itself in the meantime counts as ended. A
# database with a prepared transaction is refused. Then no such role may still create
# there, the schema belongs to the owner role or pg_database_owner, and it
# holds nothing (<installed> 0) or only objects the owner role owns.
ready_public() { # ready_public <database> <installed: 0 or 1>
  opened=$(public_creators "$1")
  q "$1" "REVOKE CREATE ON SCHEMA public FROM PUBLIC"
  which="AND backend_xid IS NOT NULL"
  [ -z "$opened" ] || which=""
  left=$(q postgres "SELECT pg_catalog.string_agg(pid::text, ',') FROM (
                       SELECT pid, pg_catalog.pg_terminate_backend(pid, 10000) AS ended
                         FROM pg_catalog.pg_stat_activity
                        WHERE datname = '$1' AND pid <> pg_catalog.pg_backend_pid() $which) a
                      WHERE NOT a.ended")
  if [ -n "$left" ]; then
    case $left in *[!0-9,]*) refuse "GB-538: reading the sessions in $1 failed: $left" ;; esac
    n=$(q postgres "SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE datname = '$1' AND pid IN ($left)")
    [ "$n" = 0 ] || refuse "GB-538: $n sessions in $1 did not end; the schema is not installed while they run"
  fi
  px=$(q postgres "SELECT pg_catalog.string_agg(gid, ', ' ORDER BY gid) FROM pg_catalog.pg_prepared_xacts WHERE database = '$1'")
  [ -z "$px" ] || refuse "GB-538: $1 has prepared transactions ($px); commit or roll them back (COMMIT PREPARED or ROLLBACK PREPARED, in $1) before the schema is installed"
  creators=$(public_creators "$1")
  [ -z "$creators" ] || refuse "GB-538: $1's public schema lets $creators create in it; revoke that before the schema is installed"
  so=$(q "$1" "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = 'public'")
  case $so in "$owner" | pg_database_owner) ;;
    *) refuse "GB-538: $1's public schema belongs to $so; give it to the database's owner (ALTER SCHEMA public OWNER TO pg_database_owner) before the schema is installed" ;;
  esac
  held=$(q "$1" "SELECT pg_catalog.string_agg(x, ', ' ORDER BY x) FROM (
      SELECT 'relation public.' || relname AS x, relowner AS o FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace
      UNION ALL SELECT 'function public.' || proname, proowner FROM pg_catalog.pg_proc WHERE pronamespace = 'public'::regnamespace
      UNION ALL SELECT 'type public.' || typname, typowner FROM pg_catalog.pg_type WHERE typnamespace = 'public'::regnamespace AND typrelid = 0
      UNION ALL SELECT 'operator public.' || oprname, oprowner FROM pg_catalog.pg_operator WHERE oprnamespace = 'public'::regnamespace
      UNION ALL SELECT 'collation public.' || collname, collowner FROM pg_catalog.pg_collation WHERE collnamespace = 'public'::regnamespace
      UNION ALL SELECT 'conversion public.' || conname, conowner FROM pg_catalog.pg_conversion WHERE connamespace = 'public'::regnamespace
      UNION ALL SELECT 'statistics public.' || stxname, stxowner FROM pg_catalog.pg_statistic_ext WHERE stxnamespace = 'public'::regnamespace) f
     WHERE $2 = 0 OR o <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')")
  if [ "$2" = 0 ]; then
    [ -z "$held" ] || refuse "GB-538: $1's public schema holds $held before the schema is installed; a new registry database starts empty"
  else
    [ -z "$held" ] || refuse "GB-538: $1's public schema holds $held, which $owner does not own; the schema is not installed over it"
  fi
}

# A database the script just created holds nothing in its public schema.
empty_public() {
  [ "$(public_objects "$1")" = 0 ] || refuse "GB-538: $1 was created holding objects in its public schema"
}

# A database or role setting on the old database, which its sessions would
# start with. The registry does not move while there is one.
no_db_settings() {
  set_rows=$(q postgres "SELECT coalesce(r.rolname, 'every role') || ': ' || pg_catalog.array_to_string(s.setconfig, ', ')
                           FROM pg_catalog.pg_db_role_setting s
                           JOIN pg_catalog.pg_database d ON d.oid = s.setdatabase
                           LEFT JOIN pg_catalog.pg_roles r ON r.oid = s.setrole
                          WHERE d.datname = '$db' ORDER BY 1")
  [ -z "$set_rows" ] || refuse "$db carries settings its sessions start with ($(echo "$set_rows" | tr '\n' ';' | sed 's/;$//')); remove them (ALTER DATABASE $db RESET ALL removes the database's own) before the registry moves"
}

# The owner and connection limit the old database had before a move began, as
# the move recorded them on it ("<owner> <limit>"); nothing when no move began.
move_record() {
  r=$(q postgres "SELECT pg_catalog.shobj_description(oid, 'pg_database') FROM pg_catalog.pg_database WHERE datname = '$db'")
  case $r in "registry move from owner="*" connlimit="*) ;; *) return 0 ;; esac
  ro=${r#registry move from owner=} rl=${r##* connlimit=}
  ro=${ro%% *}
  case $ro in '' | *[!a-z0-9_]* | [0-9]*) refuse "$db's move record names no owner: $r" ;; esac
  case $rl in '' | *[!0-9-]*) refuse "$db's move record names no connection limit: $r" ;; esac
  echo "$ro $rl"
}

kept_newest() {
  q postgres "SELECT datname FROM pg_catalog.pg_database WHERE pg_catalog.starts_with(datname, '$kept_prefix') ORDER BY 1 DESC LIMIT 1"
}

not_replicated() {
  n=$(q "$db" "SELECT count(*) FROM pg_catalog.pg_extension WHERE extname = 'spock'")
  [ "$n" = 0 ] || refuse "GB-538: $db carries the spock extension; the registry schema is not installed into a replicated database"
}

drop_next() {
  o=$(db_owner "$next")
  [ -n "$o" ] || return 0
  [ "$o" = "$owner" ] || refuse "$next exists and belongs to $o, not $owner; it is not this step's to remove"
  q postgres "SELECT count(pg_catalog.pg_terminate_backend(pid)) FROM pg_catalog.pg_stat_activity WHERE datname = '$next'" >/dev/null
  q postgres "DROP DATABASE $next"
}

install_into() { # install_into <database>: the install SQL saved from stdin
  pg -q -d "$1" -f "$work/install.sql" >/dev/null || refuse "GB-538: installing the schema into $1 failed (the psql error is above)"
}

# The tables and views the build's schema has, from the new database, as SQL
# arrays. A view is never read or copied: the new database has its own.
reference_tables() {
  tables=$(q "$next" "SELECT relname FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND relname <> 'schema_migrations' ORDER BY 1")
  for t in $tables; do
    case $t in '' | *[!a-z0-9_]*) refuse "the schema has a table named '$t'" ;; esac
  done
  list="{$(printf '%s\n%s' "$tables" schema_migrations | tr '\n' ',')}"
  views=$(q "$next" "SELECT relname FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'v' ORDER BY 1")
  for v in $views; do
    case $v in '' | *[!a-z0-9_]*) refuse "the schema has a view named '$v'" ;; esac
  done
  vlist="{$(printf '%s' "$views" | tr '\n' ',')}"
}

columns() { # every listed table's columns: name, position, type and collation with their schemas
  q "$1" "SELECT c.relname || '.' || a.attname || ' position ' || a.pos || ' type ' || CASE tn.nspname WHEN 'pg_catalog' THEN 'pg_catalog.' ELSE '' END || pg_catalog.format_type(a.atttypid, a.atttypmod)
                 || ' generated ' || a.attgenerated::text || ' identity ' || a.attidentity::text
                 || ' collation ' || coalesce((SELECT cn.nspname || '.' || co.collname FROM pg_catalog.pg_collation co
                                                 JOIN pg_catalog.pg_namespace cn ON cn.oid = co.collnamespace
                                                WHERE co.oid = a.attcollation), 'none')
            FROM (SELECT *, pg_catalog.row_number() OVER (PARTITION BY attrelid ORDER BY attnum) AS pos
                    FROM pg_catalog.pg_attribute WHERE attnum > 0 AND NOT attisdropped) a
            JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
            JOIN pg_catalog.pg_type ty ON ty.oid = a.atttypid
            JOIN pg_catalog.pg_namespace tn ON tn.oid = ty.typnamespace
           WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND c.relname = ANY ('$list'::text[])
           ORDER BY 1"
}

sequences() { # every sequence a listed table's column owns: column, name, type with its schema
  q "$1" "SELECT t.relname || '.' || a.attname || ' sequence ' || s.relname || ' type ' || CASE tn.nspname WHEN 'pg_catalog' THEN 'pg_catalog.' ELSE '' END || pg_catalog.format_type(sq.seqtypid, NULL)
                 || ' ' || d.deptype::text
            FROM pg_catalog.pg_depend d
            JOIN pg_catalog.pg_class s ON s.oid = d.objid AND s.relkind = 'S'
            JOIN pg_catalog.pg_class t ON t.oid = d.refobjid
            JOIN pg_catalog.pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
            JOIN pg_catalog.pg_sequence sq ON sq.seqrelid = s.oid
            JOIN pg_catalog.pg_type ty ON ty.oid = sq.seqtypid
            JOIN pg_catalog.pg_namespace tn ON tn.oid = ty.typnamespace
           WHERE d.classid = 'pg_catalog.pg_class'::regclass AND d.refclassid = 'pg_catalog.pg_class'::regclass
             AND d.deptype IN ('a', 'i') AND t.relnamespace = 'public'::regnamespace
             AND t.relname = ANY ('$list'::text[])
           ORDER BY 1"
}

indexes() { # every index on a listed table, as its definition
  q "$1" "SELECT pg_catalog.pg_get_indexdef(i.indexrelid)
            FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class t ON t.oid = i.indrelid
           WHERE t.relnamespace = 'public'::regnamespace AND t.relname = ANY ('$list'::text[])
           ORDER BY 1"
}

constraints() { # every constraint on a listed table: table, name, definition
  q "$1" "SELECT t.relname || ' ' || c.conname || ' ' || pg_catalog.pg_get_constraintdef(c.oid)
            FROM pg_catalog.pg_constraint c JOIN pg_catalog.pg_class t ON t.oid = c.conrelid
           WHERE t.relnamespace = 'public'::regnamespace AND t.relname = ANY ('$list'::text[])
           ORDER BY 1"
}

differ() { # differ <what> <old lines file> <new lines file>: lines on either side only
  extra=$(grep -vxF -f "$3" "$2" || true)
  missing=$(grep -vxF -f "$2" "$3" || true)
  [ -z "$extra$missing" ] && return 0
  echo "registry-schema: $db's $1 differ from the build's schema" >&2
  [ -z "$extra" ] || printf '  only in %s: %s\n' "$db" "$extra" | sed 's/^/  /' >&2
  [ -z "$missing" ] || printf '  only in the build: %s\n' "$missing" | sed 's/^/  /' >&2
  return 1
}

# Compares the old database's catalog with the new one's. Sets old_empty=1
# when the old one's public schema holds no relation (nothing to copy).
compare() {
  reference_tables
  old_empty=0
  n=$(q "$db" "SELECT count(*) FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace")
  if [ "$n" = 0 ]; then old_empty=1; return 0; fi
  unknown=$(q "$db" "SELECT 'public.' || c.relname || ' (relkind ' || c.relkind::text || ')'
                       FROM pg_catalog.pg_class c
                      WHERE c.relnamespace = 'public'::regnamespace AND NOT (
                            (c.relkind = 'r' AND c.relname = ANY ('$list'::text[]))
                         OR (c.relkind = 'v' AND c.relname = ANY ('$vlist'::text[]))
                         OR (c.relkind = 'i' AND EXISTS (
                               SELECT 1 FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class t ON t.oid = i.indrelid
                                WHERE i.indexrelid = c.oid AND t.relnamespace = 'public'::regnamespace
                                  AND t.relkind = 'r' AND t.relname = ANY ('$list'::text[])))
                         OR (c.relkind = 'S' AND EXISTS (
                               SELECT 1 FROM pg_catalog.pg_depend d JOIN pg_catalog.pg_class t ON t.oid = d.refobjid
                                WHERE d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = c.oid
                                  AND d.refclassid = 'pg_catalog.pg_class'::regclass AND d.deptype IN ('a', 'i')
                                  AND t.relnamespace = 'public'::regnamespace AND t.relkind = 'r'
                                  AND t.relname = ANY ('$list'::text[]))))
                      ORDER BY 1")
  [ -z "$unknown" ] || refuse "$db holds relations the build's schema does not have: $(echo "$unknown" | tr '\n' ' ')(remove them, or keep their rows elsewhere, before the registry moves)"
  columns "$db" > "$work/old.columns"
  columns "$next" > "$work/new.columns"
  grep -v ' type pg_catalog\.' "$work/new.columns" >/dev/null && refuse "the build's schema has a column type outside pg_catalog"
  differ "table columns" "$work/old.columns" "$work/new.columns" || exit 1
  sequences "$db" > "$work/old.sequences"
  sequences "$next" > "$work/new.sequences"
  differ "column sequences" "$work/old.sequences" "$work/new.sequences" || exit 1
  indexes "$db" > "$work/old.indexes"
  indexes "$next" > "$work/new.indexes"
  differ "indexes" "$work/old.indexes" "$work/new.indexes" || exit 1
  constraints "$db" > "$work/old.constraints"
  constraints "$next" > "$work/new.constraints"
  differ "constraints" "$work/old.constraints" "$work/new.constraints" || exit 1
}

# The old database's schema versions, read with COPY, against the ones
# <database>_next was installed with.
same_version() {
  pg -qtA -d "$db" -c "COPY public.schema_migrations (version) TO STDOUT" > "$work/old.versions" ||
    refuse "reading $db's schema versions failed"
  old_v=$(sort -n "$work/old.versions" | tr '\n' ',' | sed 's/,$//')
  new_v=$(q "$next" "SELECT pg_catalog.string_agg(pg_catalog.format('%s', version), ',' ORDER BY version) FROM public.schema_migrations")
  old_max=${old_v##*,} new_max=${new_v##*,}
  if [ "$old_v" != "$new_v" ]; then
    if [ -n "$old_max" ] && [ "$old_max" -gt "$new_max" ]; then
      refuse "$db is at schema version $old_max, newer than the version $new_max this build installs; deploy a portal build at version $old_max or later"
    fi
    refuse "$db records schema versions [$old_v] and $next was installed with [$new_v]; the registry moves only from a version the build installs, every version from the first up to its own recorded once"
  fi
}

# The old database's highest recorded schema version, read with COPY, or 0
# when it has no schema_migrations table; any other shape is "unknown".
old_version() {
  k=$(q "$db" "SELECT relkind FROM pg_catalog.pg_class WHERE relnamespace = 'public'::regnamespace AND relname = 'schema_migrations'")
  [ -n "$k" ] || { echo 0; return 0; }
  [ "$k" = r ] || { echo unknown; return 0; }
  pg -qtA -d "$db" -c "COPY public.schema_migrations (version) TO STDOUT" > "$work/state.versions" 2>/dev/null || { echo unknown; return 0; }
  v=$(sort -n "$work/state.versions" | tail -1)
  case $v in '') echo 0 ;; *[!0-9]*) echo unknown ;; *) echo "$v" ;; esac
}

case $mode in
  state)
    o=$(db_owner "$db")
    if [ -z "$o" ]; then echo state=absent; exit 0; fi
    as_boot "$db"
    not_replicated
    limit=$(q postgres "SELECT datconnlimit FROM pg_catalog.pg_database WHERE datname = '$db'")
    rec=""
    [ "$o" != "$boot" ] || rec=$(move_record)
    if [ -n "$rec" ]; then o=${rec% *} limit=${rec#* } s=cutover
    elif [ "$o" = "$owner" ]; then s=installed
    elif [ "$o" = "$boot" ] && [ "$(public_objects "$db")" = 0 ]; then s=empty
    else s=cutover
    fi
    v=0
    [ "$s" != cutover ] || v=$(old_version)
    echo "state=$s owner=$o connlimit=$limit version=$v"
    ;;

  install)
    cat > "$work/install.sql"
    o=$(db_owner "$db")
    if [ -z "$o" ]; then
      q postgres "CREATE DATABASE $db OWNER $owner TEMPLATE template0"
      empty_public "$db"
      echo "created $db"
    elif [ "$o" != "$owner" ] && ! { [ "$o" = "$boot" ] && [ "$(public_objects "$db")" = 0 ]; }; then
      refuse "GB-538: $db belongs to $o, not $owner; tasks/schema.yml moves it before it installs the schema"
    fi
    as_boot "$db"
    not_replicated
    before=$(q "$db" "SELECT CASE WHEN pg_catalog.to_regclass('public.schema_migrations') IS NULL THEN 0 ELSE 1 END")
    ready_public "$db" "$before"
    [ "$before" = 0 ] || before=$(q "$db" "SELECT count(*) FROM public.schema_migrations")
    install_into "$db"
    after=$(q "$db" "SELECT count(*) FROM public.schema_migrations")
    [ "$after" = "$before" ] || echo "installed $((after - before)) schema versions in $db"
    [ "$o" = "$owner" ] || echo "$db now belongs to $owner"
    # Afterwards: the owner role owns every object in public and the database,
    # cannot log in and has no member and no membership; the login can create
    # nothing in the database or the schema; and every function in public ends
    # its search_path in pg_temp, so it reads the registry's own tables whatever
    # temporary table a session has (schema version 18).
    bad=$(q "$db" "SELECT x FROM (
        SELECT 'relation public.' || relname AS x FROM pg_catalog.pg_class
         WHERE relnamespace = 'public'::regnamespace AND pg_catalog.pg_get_userbyid(relowner) <> '$owner'
        UNION ALL SELECT 'function public.' || proname FROM pg_catalog.pg_proc
         WHERE pronamespace = 'public'::regnamespace AND pg_catalog.pg_get_userbyid(proowner) <> '$owner'
        UNION ALL SELECT 'type public.' || typname FROM pg_catalog.pg_type
         WHERE typnamespace = 'public'::regnamespace AND pg_catalog.pg_get_userbyid(typowner) <> '$owner'
        UNION ALL SELECT 'database owner' FROM pg_catalog.pg_database
         WHERE datname = '$db' AND pg_catalog.pg_get_userbyid(datdba) <> '$owner'
        UNION ALL SELECT 'the owner role can log in' FROM pg_catalog.pg_roles WHERE rolname = '$owner' AND rolcanlogin
        UNION ALL SELECT 'the owner role has a member or a membership' FROM pg_catalog.pg_auth_members m
         WHERE m.roleid = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')
            OR m.member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')
        UNION ALL SELECT 'the login may create in the database'
         WHERE pg_catalog.has_database_privilege('$login', '$db', 'CREATE')
        UNION ALL SELECT 'function public.' || proname || ' runs with its owner''s rights' FROM pg_catalog.pg_proc
         WHERE pronamespace = 'public'::regnamespace AND prosecdef
        UNION ALL SELECT 'function public.' || proname || ' does not end its search_path in pg_temp' FROM pg_catalog.pg_proc p
         WHERE pronamespace = 'public'::regnamespace AND prokind IN ('f', 'p')
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.unnest(coalesce(p.proconfig, '{}'::text[])) c
                            WHERE c ~ '^search_path=.*pg_temp\$')
        UNION ALL SELECT 'the login may create in the public schema'
         WHERE pg_catalog.has_schema_privilege('$login', 'public', 'CREATE')) f ORDER BY 1")
    [ -z "$bad" ] || refuse "GB-538: after the install, in $db: $(echo "$bad" | tr '\n' ';')"
    ;;

  check)
    cat > "$work/install.sql"
    no_db_settings
    as_boot "$db"
    not_replicated
    drop_next
    q postgres "CREATE DATABASE $next OWNER $owner TEMPLATE template0 CONNECTION LIMIT 0"
    empty_public "$next"
    install_into "$next"
    if ! (compare); then drop_next; exit 1; fi
    echo "ready to move $db"
    ;;

  copy)
    o=$(db_owner "$db")
    [ -n "$(db_owner "$next")" ] || refuse "$next is missing; run the check first"
    limit=$(q postgres "SELECT datconnlimit FROM pg_catalog.pg_database WHERE datname = '$db'")
    rec=""
    [ "$o" != "$boot" ] || rec=$(move_record)
    # Take the old database from the login and close it to every role but the
    # bootstrap role, which connection limits do not bind. The owner and limit
    # it had are recorded on it in the same transaction, once: a move that
    # began and did not finish keeps the first record.
    if [ -n "$rec" ]; then
      o=${rec% *}
      q postgres "ALTER DATABASE $db CONNECTION LIMIT 0"
    else
      q postgres "ALTER DATABASE $db OWNER TO $boot; ALTER DATABASE $db CONNECTION LIMIT 0;
                  COMMENT ON DATABASE $db IS 'registry move from owner=$o connlimit=$limit'"
    fi
    q postgres "SELECT count(pg_catalog.pg_terminate_backend(pid)) FROM pg_catalog.pg_stat_activity
                 WHERE datname IN ('$db', '$next') AND pid <> pg_catalog.pg_backend_pid()" >/dev/null
    no_db_settings
    compare
    if [ "$old_empty" = 0 ]; then
      same_version
      q "$next" "SELECT pg_catalog.format('ALTER TABLE %s %s TRIGGER %I;', t.tgrelid::regclass,
                     CASE t.tgenabled WHEN 'A' THEN 'ENABLE ALWAYS' WHEN 'R' THEN 'ENABLE REPLICA'
                                      WHEN 'D' THEN 'DISABLE' ELSE 'ENABLE' END, t.tgname)
                   FROM pg_catalog.pg_trigger t WHERE NOT t.tgisinternal ORDER BY 1" > "$work/triggers.sql"
      targs=""
      for t in $tables; do targs="$targs --table=public.$t"; done
      # Rows and the owned sequences' values only. pg_dump reads with its own
      # search_path.
      # shellcheck disable=SC2086
      pg_dump -U postgres --data-only --disable-triggers $targs -d "$db" > "$work/rows.sql" ||
        refuse "pg_dump of $db failed"
      # The rows load in one transaction with the trigger states: the dump
      # turns every trigger off while its table loads and back on as an
      # ordinary one (ENABLE TRIGGER ALL), and triggers.sql gives each trigger
      # of the new database the state its migration set (ALWAYS, REPLICA or
      # off), read from that database's own catalog. No other session sees a
      # trigger off.
      pg -1 -q -d "$next" -f "$work/rows.sql" -f "$work/triggers.sql" >/dev/null ||
        refuse "loading $db's rows into $next failed"
      # The old side's rows are counted in the dump, the new side's in the
      # new database.
      awk '/^COPY public\.[a-z0-9_]+ \(.*\) FROM stdin;$/ { t = substr($2, 8); n[t] = 0; on = 1; next }
           on && /^\\\.$/ { on = 0; next }
           on { n[t]++ }
           END { for (t in n) print t, n[t] }' "$work/rows.sql" > "$work/rows.counts"
      for t in $tables; do
        a=$(awk -v t="$t" '$1 == t { print $2 }' "$work/rows.counts")
        [ -n "$a" ] || refuse "the dump of $db holds no rows section for public.$t"
        b=$(q "$next" "SELECT count(*) FROM public.$t")
        [ "$a" = "$b" ] || refuse "public.$t holds $a rows in $db and $b in $next"
      done
    fi
    kept=$kept_prefix$(date -u +%Y%m%d%H%M)
    [ -z "$(db_owner "$kept")" ] || refuse "$kept exists already"
    q postgres "SELECT count(pg_catalog.pg_terminate_backend(pid)) FROM pg_catalog.pg_stat_activity
                 WHERE datname IN ('$db', '$next') AND pid <> pg_catalog.pg_backend_pid()" >/dev/null
    q postgres "BEGIN; ALTER DATABASE $db RENAME TO $kept; ALTER DATABASE $next RENAME TO $db;
                ALTER DATABASE $db CONNECTION LIMIT -1; ALTER DATABASE $kept ALLOW_CONNECTIONS false; ALTER DATABASE $kept OWNER TO $owner;
                REVOKE ALL ON DATABASE $kept FROM PUBLIC; COMMIT"
    echo "the portal registry now lives in a database $owner owns; the one $o owned is kept as $kept with connections off"
    ;;

  abandon)
    prev_owner=${arg%%:*} prev_limit=${arg#*:}
    case $prev_owner in '' | *[!a-z0-9_]* | [0-9]*) refuse "abandon takes owner:connection-limit from state" ;; esac
    case $prev_limit in '' | *[!0-9-]*) refuse "abandon takes owner:connection-limit from state" ;; esac
    drop_next
    cur=$(db_owner "$db")
    if [ "$cur" = "$owner" ]; then
      # The move committed before the failure: the kept database is closed
      # as the move closes it, and the registry is where the move put it.
      kept=$(kept_newest)
      [ -z "$kept" ] || q postgres "ALTER DATABASE $kept ALLOW_CONNECTIONS false; ALTER DATABASE $kept OWNER TO $owner;
                                    REVOKE ALL ON DATABASE $kept FROM PUBLIC"
      echo "the registry moved: $db is the database $owner owns${kept:+, and the previous one is kept as $kept with connections off}"
      exit 0
    fi
    if [ "$cur" = "$boot" ]; then
      rec=$(move_record)
      [ -z "$rec" ] || { prev_owner=${rec% *} prev_limit=${rec#* }; }
      q postgres "COMMENT ON DATABASE $db IS NULL; ALTER DATABASE $db OWNER TO $prev_owner;
                  ALTER DATABASE $db CONNECTION LIMIT $prev_limit"
    fi
    echo "the registry did not move: $db is as it was, $(db_owner "$db")'s, with connection limit $(q postgres "SELECT datconnlimit FROM pg_catalog.pg_database WHERE datname = '$db'")"
    ;;

  shared-install)
    cat > "$work/install.sql"
    s=$arg
    case $s in '' | public | *[!a-z0-9_]* | [0-9]*) refuse "shared-install takes the registry's schema, a lower-case name other than public: '$s'" ;; esac
    o=$(db_owner "$db")
    [ -n "$o" ] || refuse "$db is missing; ops/ansible/tasks/admin-stores-shared-database.yml makes it before the schema is installed"
    [ "$o" = "$boot" ] || refuse "GB-538: $db belongs to $o, not $boot; the admin stores' shared database is the bootstrap role's (ADR 1296 D1)"
    as_boot "$db"
    [ "${REGISTRY_REPLICATED:-}" = yes ] || not_replicated
    so=$(q "$db" "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = '$s'")
    case $so in
      '' | "$owner") ;;
      "$boot" | pg_database_owner) q "$db" "ALTER SCHEMA $s OWNER TO $owner"; echo "$db.$s now belongs to $owner" ;;
      *) refuse "GB-538: $db.$s belongs to $so, not $owner; the registry's schema is not installed into it" ;;
    esac
    if [ -n "$so" ]; then
      held=$(q "$db" "SELECT pg_catalog.string_agg(x, ', ' ORDER BY x) FROM (
          SELECT 'relation $s.' || relname AS x, relowner AS o FROM pg_catalog.pg_class WHERE relnamespace = '$s'::regnamespace
          UNION ALL SELECT 'function $s.' || proname, proowner FROM pg_catalog.pg_proc WHERE pronamespace = '$s'::regnamespace
          UNION ALL SELECT 'type $s.' || typname, typowner FROM pg_catalog.pg_type WHERE typnamespace = '$s'::regnamespace AND typrelid = 0
          UNION ALL SELECT 'operator $s.' || oprname, oprowner FROM pg_catalog.pg_operator WHERE oprnamespace = '$s'::regnamespace
          UNION ALL SELECT 'collation $s.' || collname, collowner FROM pg_catalog.pg_collation WHERE collnamespace = '$s'::regnamespace
          UNION ALL SELECT 'conversion $s.' || conname, conowner FROM pg_catalog.pg_conversion WHERE connamespace = '$s'::regnamespace
          UNION ALL SELECT 'statistics $s.' || stxname, stxowner FROM pg_catalog.pg_statistic_ext WHERE stxnamespace = '$s'::regnamespace) f
         WHERE o <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')")
      [ -z "$held" ] || refuse "GB-538: $db.$s holds $held, which $owner does not own; the schema is not installed over it. A registry the portal's login owned is moved to $owner by the role with admin_stores_shared_database false (portal_store_install_sql) before it is merged"
      creators=$(q "$db" "SELECT pg_catalog.string_agg(DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END, ', ')
              FROM pg_catalog.pg_namespace n,
                   pg_catalog.aclexplode(coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))) a
             WHERE n.nspname = '$s' AND a.privilege_type = 'CREATE'
               AND a.grantee NOT IN (10, (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner'))")
      [ -z "$creators" ] || refuse "GB-538: $db.$s lets $creators create in it; revoke that before the schema is installed"
    fi
    before=$(q "$db" "SELECT CASE WHEN pg_catalog.to_regclass('$s.schema_migrations') IS NULL THEN 0 ELSE 1 END")
    [ "$before" = 0 ] || before=$(q "$db" "SELECT count(*) FROM $s.schema_migrations")
    install_into "$db"
    after=$(q "$db" "SELECT count(*) FROM $s.schema_migrations")
    [ "$after" = "$before" ] || echo "installed $((after - before)) schema versions in $db.$s"
    granted=$(q postgres "SELECT (NOT pg_catalog.has_database_privilege('$login', '$db', 'CONNECT')
                                  OR NOT pg_catalog.has_database_privilege('$login', '$db', 'TEMPORARY'))::text")
    q postgres "GRANT CONNECT, TEMPORARY ON DATABASE $db TO $login"
    [ "$granted" = false ] || echo "$login may connect to $db"
    bad=$(q "$db" "SELECT x FROM (
        SELECT 'relation $s.' || relname AS x FROM pg_catalog.pg_class
         WHERE relnamespace = '$s'::regnamespace AND pg_catalog.pg_get_userbyid(relowner) <> '$owner'
        UNION ALL SELECT 'function $s.' || proname FROM pg_catalog.pg_proc
         WHERE pronamespace = '$s'::regnamespace AND pg_catalog.pg_get_userbyid(proowner) <> '$owner'
        UNION ALL SELECT 'type $s.' || typname FROM pg_catalog.pg_type
         WHERE typnamespace = '$s'::regnamespace AND pg_catalog.pg_get_userbyid(typowner) <> '$owner'
        UNION ALL SELECT 'schema owner' FROM pg_catalog.pg_namespace
         WHERE nspname = '$s' AND pg_catalog.pg_get_userbyid(nspowner) <> '$owner'
        UNION ALL SELECT 'database owner' FROM pg_catalog.pg_database
         WHERE datname = '$db' AND datdba <> 10
        UNION ALL SELECT 'the owner role can log in' FROM pg_catalog.pg_roles WHERE rolname = '$owner' AND rolcanlogin
        UNION ALL SELECT 'the owner role has a member or a membership' FROM pg_catalog.pg_auth_members m
         WHERE m.roleid = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')
            OR m.member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = '$owner')
        UNION ALL SELECT 'the login may create in the database'
         WHERE pg_catalog.has_database_privilege('$login', '$db', 'CREATE')
        UNION ALL SELECT 'the login may create in schema $s'
         WHERE pg_catalog.has_schema_privilege('$login', '$s', 'CREATE')
        UNION ALL SELECT 'the login may create in the public schema'
         WHERE pg_catalog.has_schema_privilege('$login', 'public', 'CREATE')
        UNION ALL SELECT 'function $s.' || proname || ' runs with its owner''s rights' FROM pg_catalog.pg_proc
         WHERE pronamespace = '$s'::regnamespace AND prosecdef
        UNION ALL SELECT 'function $s.' || proname || ' does not end its search_path in pg_temp' FROM pg_catalog.pg_proc p
         WHERE pronamespace = '$s'::regnamespace AND prokind IN ('f', 'p')
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.unnest(coalesce(p.proconfig, '{}'::text[])) c
                            WHERE c ~ '^search_path=.*pg_temp\$')
        UNION ALL SELECT 'function $s.' || proname || ' reads public, not $s' FROM pg_catalog.pg_proc p
         WHERE pronamespace = '$s'::regnamespace
           AND EXISTS (SELECT 1 FROM pg_catalog.unnest(coalesce(p.proconfig, '{}'::text[])) c
                        WHERE c ~ '^search_path=(.*, )?public(,|\$)')) f ORDER BY 1")
    [ -z "$bad" ] || refuse "GB-538: after the install, in $db: $(echo "$bad" | tr '\n' ';')"
    ;;

  kept)
    q postgres "SELECT 'kept=' || datname FROM pg_catalog.pg_database WHERE pg_catalog.starts_with(datname, '$kept_prefix') ORDER BY 1"
    ;;

  remove-kept)
    case $arg in
      "$kept_prefix"[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) ;;
      *) refuse "'$arg' is not a kept registry database (${kept_prefix}YYYYMMDDHHMM)" ;;
    esac
    if [ -z "$(db_owner "$arg")" ]; then
      echo "$arg is not there: it was removed already. Take portal_registry_remove_kept out of the deployment's variables"
      exit 0
    fi
    q postgres "DROP DATABASE $arg"
    echo "removed $arg"
    ;;

  *) echo "registry-schema: no mode '$mode'" >&2; exit 2 ;;
esac
