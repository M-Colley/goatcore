#!/usr/bin/env bash
#
# spock-drift-watch.sh — Block 52A.3 interim L2a drift detector.
#
# For every unordered pair of peers in $SPOCK_DRIFT_PEERS, for every
# (db, table) in $SPOCK_DRIFT_TABLES, run a count + content-hash diff
# and emit Prometheus textfile-collector metrics.
#
# For every peer whose kratos database is watched it also reports the
# platform-admin grants that peer's guard refused (ADR 1205 D10): the rows of
# its goat_ceiling_refused, spock_ceiling_refused_rows. Before counting it runs
# goat_ceiling_refused_stamp(), which fills in each refused grant's commit
# timestamp, when its user may; the newest is
# spock_ceiling_refused_last_commit_seconds. It is a count of the table as it
# stands, so an alert fires on an increase.
#
# For every peer whose portal registry is watched it also reports the changes
# that peer's apply did not take (registry schema version 22): the rows of its
# portal_apply_refused, spock_apply_refused_rows, stamped the same way. The
# registry is the database and schema SPOCK_DRIFT_APPLY_DB and
# SPOCK_DRIFT_APPLY_SCHEMA name; the role sets them from
# admin_stores_shared_database (ADR 1296): the portal_registry database's
# public schema while it is false, schema portal_registry in goat_admin while
# it is true.
#
# A heal can lose a row that the diff then reports as equal: when two sites
# wrote different rows under one key, last-write-wins keeps one at both. So
# for every peer and watched table it also reports how many rows Spock's own
# log (spock.resolutions) shows replaced with different content:
# spock_ace_lww_lost_rows. It is a count of the log as it stands, so an alert
# fires on an increase; nothing is kept between runs.
#
# For every peer whose netbird database is watched it also reports that
# peer's NetBird role report (rule X6, goat_netbird_role_report()): users a
# write holds above a standing role cap, spock_netbird_role_held_above_cap,
# and accounts without exactly one owner, spock_netbird_accounts_owner_count_wrong.
# A transfer of ownership that crosses the new owner's demotion at another
# site leaves an account with no owner, repaired only by a person
# (goat-reinstate-netbird-role --set-owner).
#
# For every peer and watched database it also reports how many tables a
# subscription that is enabled has not finished copying (spock.local_sync_status
# not 'r'): spock_table_sync_pending_tables. Such a subscription reads
# replicating while the tables it is still copying stay short; a copy that
# cannot finish (its role lacks what the copy needs) retries without end. It is
# a count as it stands; the alert fires when it stays above zero.
#
# Inputs (from /etc/spock-drift-watch.env, or $SPOCK_DRIFT_ENV_FILE):
#   SPOCK_DRIFT_SITE        — site label
#   SPOCK_DRIFT_TEXTFILE    — path to the .prom output file
#   SPOCK_DRIFT_PEERS       — JSON array of peers
#                             [{"name","host","port","dbname","user","password_env"}, ...]
#   SPOCK_DRIFT_TABLES      — JSON array of {db, table[, schema][, where]};
#                             `schema` defaults to public; `where` limits
#                             the compare to the rows every site must share
#   SPOCK_DRIFT_APPLY_DB    — the portal registry's database (default portal_registry)
#   SPOCK_DRIFT_APPLY_SCHEMA — its schema there (default public)
#   <password_env vars>     — actual passwords, referenced by name from peer entries
#
# Output: atomic write to $SPOCK_DRIFT_TEXTFILE. Failures during the
# run leave the previous file intact so a transient failure doesn't
# blank the dashboard.
#
# Exit codes: 0 on success (including no-peers case), 1 on config error,
# 2 on persistent psql failure (already retried 3x). Non-zero exit
# leaves stale metrics; the SpockACEDriftWatchStale alert covers that.

set -euo pipefail

# SPOCK_DRIFT_ENV_FILE overrides the path; the partition harness
# (ops/postgres/spock/tests/partition-harness) runs this same compare.
ENV_FILE="${SPOCK_DRIFT_ENV_FILE:-/etc/spock-drift-watch.env}"
if [[ ! -r "$ENV_FILE" ]]; then
  echo "spock-drift-watch: $ENV_FILE not readable" >&2
  exit 1
fi
# shellcheck disable=SC1090
source "$ENV_FILE"

: "${SPOCK_DRIFT_SITE:?missing}"
: "${SPOCK_DRIFT_TEXTFILE:?missing}"
: "${SPOCK_DRIFT_PEERS:?missing}"
: "${SPOCK_DRIFT_TABLES:?missing}"

if ! command -v psql >/dev/null 2>&1; then
  echo "spock-drift-watch: psql not on PATH" >&2
  exit 1
fi
if ! command -v jq >/dev/null 2>&1; then
  echo "spock-drift-watch: jq not on PATH" >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "spock-drift-watch: python3 not on PATH" >&2
  exit 1
fi

# The portal registry's database and schema, for its apply log below. A schema
# is a plain lowercase identifier: it is written into SQL as it stands.
APPLY_DB="${SPOCK_DRIFT_APPLY_DB:-portal_registry}"
APPLY_SCHEMA="${SPOCK_DRIFT_APPLY_SCHEMA:-public}"
ident_re='^[a-z_][a-z0-9_]*$'
if [[ ! "$APPLY_SCHEMA" =~ $ident_re ]]; then
  echo "spock-drift-watch: SPOCK_DRIFT_APPLY_SCHEMA '${APPLY_SCHEMA}' is not a lowercase identifier" >&2
  exit 1
fi
if ! jq -e --arg re "$ident_re" 'all(.[]; (.schema // "public") | test($re))' <<<"$SPOCK_DRIFT_TABLES" >/dev/null; then
  echo "spock-drift-watch: a SPOCK_DRIFT_TABLES entry's schema is not a lowercase identifier" >&2
  exit 1
fi

TMP_OUT=$(mktemp -t spock-drift-XXXXXX.prom)
trap 'rm -f "$TMP_OUT"' EXIT

emit() { printf '%s\n' "$*" >>"$TMP_OUT"; }

emit "# HELP spock_ace_drift_rows Per-table-pair drift count (rows differing or count mismatch)."
emit "# TYPE spock_ace_drift_rows gauge"
emit "# HELP spock_ace_drift_readable 1 when the table pair was compared, 0 when an entry was skipped because a peer's user may not read it (GB-544)."
emit "# TYPE spock_ace_drift_readable gauge"
emit "# HELP spock_ace_drift_watch_last_run_seconds Unix epoch of last successful run."
emit "# TYPE spock_ace_drift_watch_last_run_seconds gauge"
emit "# HELP spock_ace_drift_watch_peers Number of peers configured (drift-watch is dormant when <2)."
emit "# TYPE spock_ace_drift_watch_peers gauge"
emit "# HELP spock_ceiling_guard_installed 1 when this peer's kratos database has the platform-admin guard's log (goat_ceiling_refused), 0 when it does not."
emit "# TYPE spock_ceiling_guard_installed gauge"
emit "# HELP spock_ceiling_refused_readable 1 when drift-watch's user can read this peer's goat_ceiling_refused, 0 when it cannot and no count is made."
emit "# TYPE spock_ceiling_refused_readable gauge"
emit "# HELP spock_ceiling_refused_rows Platform-admin grants this peer's guard refused: the rows of its goat_ceiling_refused. Alert on an increase."
emit "# TYPE spock_ceiling_refused_rows gauge"
emit "# HELP spock_ceiling_refused_last_commit_seconds Unix epoch of the newest refused grant's commit at the site that sent it, 0 when none is known."
emit "# TYPE spock_ceiling_refused_last_commit_seconds gauge"
emit "# HELP spock_apply_check_installed 1 when this peer's portal registry has the apply check's log (portal_apply_refused), 0 when it does not."
emit "# TYPE spock_apply_check_installed gauge"
emit "# HELP spock_apply_refused_readable 1 when drift-watch's user can read this peer's portal_apply_refused, 0 when it cannot and no count is made."
emit "# TYPE spock_apply_refused_readable gauge"
emit "# HELP spock_apply_refused_rows Replicated changes this peer's portal registry did not apply: the rows of its portal_apply_refused. Alert on an increase."
emit "# TYPE spock_apply_refused_rows gauge"
emit "# HELP spock_apply_refused_last_commit_seconds Unix epoch of the newest refused change's commit at the site that sent it, 0 when none is known."
emit "# TYPE spock_apply_refused_last_commit_seconds gauge"
emit "# HELP spock_netbird_role_caps_installed 1 when this peer's netbird database has the role caps' report (goat_netbird_role_report), 0 when it does not."
emit "# TYPE spock_netbird_role_caps_installed gauge"
emit "# HELP spock_netbird_role_report_readable 1 when drift-watch's user can run this peer's goat_netbird_role_report(), 0 when it cannot and no count is made."
emit "# TYPE spock_netbird_role_report_readable gauge"
emit "# HELP spock_netbird_role_held_above_cap NetBird users this peer holds above a standing role cap."
emit "# TYPE spock_netbird_role_held_above_cap gauge"
emit "# HELP spock_netbird_accounts_owner_count_wrong NetBird accounts at this peer without exactly one owner."
emit "# TYPE spock_netbird_accounts_owner_count_wrong gauge"
emit "# HELP spock_table_sync_pending_tables Tables an enabled subscription at this peer has not finished copying (spock.local_sync_status not 'r')."
emit "# TYPE spock_table_sync_pending_tables gauge"
emit "# HELP spock_table_sync_readable 1 when drift-watch's user can read this peer's spock.local_sync_status, 0 when it cannot and no count is made."
emit "# TYPE spock_table_sync_readable gauge"
emit "# HELP spock_ace_lww_lost_rows Rows of a watched table this peer's spock.resolutions shows last-write-wins replaced with different content (insert_exists, update_update). Alert on an increase."
emit "# TYPE spock_ace_lww_lost_rows gauge"
emit "# HELP spock_ace_lww_lost_readable 1 when drift-watch's user can read this peer's spock.resolutions (or the database has none), 0 when it cannot and no loss count is made."
emit "# TYPE spock_ace_lww_lost_readable gauge"

PEER_COUNT=$(jq 'length' <<<"$SPOCK_DRIFT_PEERS")
emit "spock_ace_drift_watch_peers{site=\"${SPOCK_DRIFT_SITE}\"} ${PEER_COUNT}"

if [[ "$PEER_COUNT" -lt 2 ]]; then
  echo "spock-drift-watch: ${PEER_COUNT} peer(s) configured; need ≥2 for diff. Emitting heartbeat only."
  emit "spock_ace_drift_watch_last_run_seconds{site=\"${SPOCK_DRIFT_SITE}\"} $(date +%s)"
  install -m 0644 "$TMP_OUT" "$SPOCK_DRIFT_TEXTFILE"
  exit 0
fi

# Helper: query one peer for (count, hash) on a (db, table). Resolves
# password from the peer's named env var. 3-attempt retry on psql
# error (network blips, brief postgres bounce). Echoes
# "<count>|<hash>", "ERR" on persistent failure, or "REFUSED".
#
# The table is read with COPY "<schema>"."<table>" TO STDOUT (schema public
# unless the entry names one), one line per row,
# and counted and hashed here: the lines sorted, each one's md5 joined with
# ',', and the md5 of that (empty for no rows). Both peers must run the same
# version for their hashes to compare. A catalog session first asks whether the
# peer's user is a superuser, or a member (directly or through other roles) of a
# superuser role. A `where` needs a query on the table, so it runs only for a
# user that is neither; for a superuser (postgres or any other) or a member of
# one, the entry is refused: GB-544 on stderr, "REFUSED". A whole-table entry is
# read as a superuser or as a user that is neither, and refused the same way for
# a member of a superuser role.
peer_query() {
  local peer_json="$1" db="$2" table="$3" where="${4:-}" schema="${5:-public}"
  local sql su peer_name user rel
  # Identifier interpolation: table comes from config (operator-controlled,
  # not user input), so direct interpolation is safe; we still use
  # quote_ident-equivalent defensive double-quoting.
  su=$(peer_sql "$peer_json" "$db" "SELECT CASE WHEN r.rolsuper THEN 'superuser' WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_roles a WHERE a.rolsuper AND pg_catalog.pg_has_role(current_user, a.oid, 'MEMBER')) THEN 'member' ELSE 'f' END FROM pg_catalog.pg_roles r WHERE r.rolname = current_user;" catalog)
  if [[ "$su" == ERR ]]; then
    echo "ERR"
    return
  fi
  if [[ "$su" != f && ( -n "$where" || "$su" != superuser ) ]]; then
    peer_name=$(jq -r '.name' <<<"$peer_json")
    user=$(jq -r '.user' <<<"$peer_json")
    if [[ "$su" == superuser ]]; then
      echo "spock-drift-watch: GB-544: ${peer_name}/${db}.${table}: the entry has a 'where', which is read with a query on the table, and this peer's user ${user} is a superuser; set a login that is not a superuser as the drift-watch peer user for ${db}, or drop the 'where' from the entry. The entry is skipped." >&2
    else
      echo "spock-drift-watch: GB-544: ${peer_name}/${db}.${table}: this peer's user ${user} is a member of a superuser role; set a login that is neither a superuser nor a member of one as the drift-watch peer user for ${db}. The entry is skipped." >&2
    fi
    echo "REFUSED"
    return
  fi
  rel="\"${schema}\".\"${table//\"/\"\"}\""
  if [[ -n "$where" ]]; then
    sql="SELECT COUNT(*)::text || '|' || COALESCE(md5(string_agg(md5(format('%s', t)), ',' ORDER BY format('%s', t))), '') FROM ${rel} t WHERE $where;"
    peer_sql "$peer_json" "$db" "$sql" table
    return
  fi
  sql="COPY ${rel} TO STDOUT;"
  peer_sql "$peer_json" "$db" "$sql" copy
}

# The count and hash of COPY text on stdin, as "<count>|<hash>".
copy_digest() {
  python3 -c 'import hashlib, sys
rows = sys.stdin.buffer.read().split(b"\n")[:-1]
h = hashlib.md5(",".join(hashlib.md5(r).hexdigest() for r in sorted(rows)).encode()).hexdigest() if rows else ""
print("%d|%s" % (len(rows), h), end="")'
}

# Helper: run one statement on one peer's database, with the peer's password
# and a 3-attempt retry. Echoes the rows, or "ERR" on persistent failure.
# With "catalog" as the fourth argument the session starts with search_path
# pg_catalog, pg_temp, so names resolve only from pg_catalog: used for every
# watched database, which is configuration and may be one a store's login owns;
# the SQL names public.* and spock.* in full. With "table" or "copy" the session
# also refuses to read a view or foreign table (restrict_nonsystem_relation_kind),
# which a login could put in place of a watched table; "copy" echoes the
# count and hash of the COPY text the statement writes. Each of these sessions
# runs as the user it connects as, whatever role setting the database carries
# (role=none). Without a fourth argument the database's own path is used: only
# for the kratos and netbird reports below, whose functions need it, in
# databases postgres owns.
peer_sql() {
  local peer_json="$1" db="$2" sql="$3" path="${4:-}"
  local host port user password_env password
  host=$(jq -r '.host'        <<<"$peer_json")
  port=$(jq -r '.port'        <<<"$peer_json")
  user=$(jq -r '.user'        <<<"$peer_json")
  password_env=$(jq -r '.password_env' <<<"$peer_json")
  password="${!password_env:-}"
  if [[ -z "$password" ]]; then
    echo "ERR"
    return
  fi
  local _attempt out
  for _attempt in 1 2 3; do
    if [[ "$path" == copy ]]; then
      out=$(PGPASSWORD="$password" PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' psql \
              -h "$host" -p "$port" -U "$user" -d "$db" \
              -X -A -t -q -c "$sql" 2>/dev/null | copy_digest)
    elif [[ "$path" == table ]]; then
      out=$(PGPASSWORD="$password" PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' psql \
              -h "$host" -p "$port" -U "$user" -d "$db" \
              -X -A -t -q -c "$sql" 2>/dev/null)
    elif [[ "$path" == catalog ]]; then
      out=$(PGPASSWORD="$password" PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' psql \
              -h "$host" -p "$port" -U "$user" -d "$db" \
              -X -A -t -q -c "$sql" 2>/dev/null)
    else
      # psql-search-path: only kratos, netbird — the ceiling and role reports' functions use the database's own path
      out=$(PGPASSWORD="$password" psql \
              -h "$host" -p "$port" -U "$user" -d "$db" \
              -X -A -t -q -c "$sql" 2>/dev/null)
    fi && {
      printf '%s' "$out"
      return
    }
    sleep 2
  done
  echo "ERR"
}

# The platform-admin guard's log (ADR 1205 D10), in one peer's kratos
# database. Access is asked first, since a statement naming a table
# fails as it is parsed when the table is missing. 'stamp' means the user may
# also run goat_ceiling_refused_stamp(), which writes committed_at; 'read'
# means it may only count.
CEILING_DB=kratos
CEILING_ACCESS_SQL="SELECT CASE
  WHEN to_regclass('public.goat_ceiling_refused') IS NULL THEN 'absent'
  WHEN NOT has_table_privilege('public.goat_ceiling_refused', 'SELECT') THEN 'denied'
  WHEN to_regprocedure('public.goat_ceiling_refused_stamp()') IS NOT NULL
   AND has_function_privilege('public.goat_ceiling_refused_stamp()', 'EXECUTE')
   AND has_table_privilege('public.goat_ceiling_refused', 'UPDATE') THEN 'stamp'
  ELSE 'read' END;"
CEILING_STAMP_SQL="SELECT public.goat_ceiling_refused_stamp();"
CEILING_SQL="SELECT count(*) || '|' || coalesce(extract(epoch FROM max(committed_at))::bigint, 0)
               FROM public.goat_ceiling_refused;"
# The portal registry's log of changes its apply did not take (schema version
# 13), in one peer's registry (APPLY_DB, schema APPLY_SCHEMA); the same access
# levels.
APPLY_ACCESS_SQL="SELECT CASE
  WHEN NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = '${APPLY_SCHEMA}') THEN 'absent'
  WHEN NOT has_schema_privilege('${APPLY_SCHEMA}', 'USAGE') THEN 'denied'
  WHEN to_regclass('${APPLY_SCHEMA}.portal_apply_refused') IS NULL THEN 'absent'
  WHEN NOT has_table_privilege('${APPLY_SCHEMA}.portal_apply_refused', 'SELECT') THEN 'denied'
  WHEN to_regprocedure('${APPLY_SCHEMA}.portal_apply_refused_stamp()') IS NOT NULL
   AND has_function_privilege('${APPLY_SCHEMA}.portal_apply_refused_stamp()', 'EXECUTE')
   AND has_table_privilege('${APPLY_SCHEMA}.portal_apply_refused', 'UPDATE') THEN 'stamp'
  ELSE 'read' END;"
APPLY_STAMP_SQL="SELECT ${APPLY_SCHEMA}.portal_apply_refused_stamp();"
APPLY_SQL="SELECT count(*) || '|' || coalesce(extract(epoch FROM max(committed_at))::bigint, 0)
             FROM ${APPLY_SCHEMA}.portal_apply_refused;"
# Labels for the registry's series: the schema only where it is not public, so a
# registry in its own database keeps the series it had.
APPLY_LABELS="db=\"${APPLY_DB}\""
[[ "$APPLY_SCHEMA" != public ]] && APPLY_LABELS+=",schema=\"${APPLY_SCHEMA}\""
# The NetBird role caps' report (rule X6), in one peer's netbird database:
# "<users held above a cap>|<accounts without exactly one owner>".
NBROLE_DB=netbird
NBROLE_ACCESS_SQL="SELECT CASE
  WHEN to_regprocedure('public.goat_netbird_role_report()') IS NULL THEN 'absent'
  WHEN NOT has_function_privilege('public.goat_netbird_role_report()', 'EXECUTE')
    OR NOT has_table_privilege('public.users', 'SELECT')
    OR NOT has_table_privilege('public.goat_revocations', 'SELECT') THEN 'denied'
  ELSE 'readable' END;"
NBROLE_SQL="SELECT count(*) FILTER (WHERE user_id IS NOT NULL) || '|' || count(*) FILTER (WHERE user_id IS NULL)
              FROM public.goat_netbird_role_report();"
# Rows last-write-wins replaced with different content, per table, from one
# peer's spock.resolutions in one database: "<table>|<count>" lines. A
# resolution whose two versions are equal (both sites wrote the same row) is
# no loss. Whether this peer's user may read the log is asked first: a
# statement naming spock.resolutions fails as it is parsed when the table is
# missing or its schema is not readable. Absent is no loss; denied is
# reported as spock_ace_lww_lost_readable 0, not as a failed run, since the
# user drift-watch connects as need not be a superuser.
RESOLUTIONS_ACCESS_SQL="SELECT CASE
  WHEN NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'spock') THEN 'absent'
  WHEN NOT has_schema_privilege('spock', 'USAGE') THEN 'denied'
  WHEN to_regclass('spock.resolutions') IS NULL THEN 'absent'
  WHEN has_table_privilege('spock.resolutions', 'SELECT') THEN 'readable'
  ELSE 'denied' END;"
# "<schema>|<table>|<count>" lines; a relname without a schema is public's. Two
# stores in one database (goat_admin) may each have a table of the same name.
LOST_SQL="SELECT r.nsp || '|' || r.rel || '|' || count(*)
            FROM (SELECT CASE WHEN relname LIKE '%.%' THEN regexp_replace(relname, '[.][^.]*$', '') ELSE 'public' END AS nsp,
                         regexp_replace(relname, '^.*[.]', '') AS rel
                    FROM spock.resolutions
                   WHERE conflict_type IN ('insert_exists', 'update_update')
                     AND local_tuple IS DISTINCT FROM remote_tuple) r
           GROUP BY r.nsp, r.rel;"

SYNC_ACCESS_SQL="SELECT CASE
  WHEN NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'spock') THEN 'absent'
  WHEN NOT has_schema_privilege('spock', 'USAGE') THEN 'denied'
  WHEN to_regclass('spock.local_sync_status') IS NULL OR to_regclass('spock.subscription') IS NULL THEN 'absent'
  WHEN has_table_privilege('spock.local_sync_status', 'SELECT') AND has_table_privilege('spock.subscription', 'SELECT') THEN 'readable'
  ELSE 'denied' END;"
SYNC_PENDING_SQL="SELECT count(*) FROM spock.local_sync_status ls
                     JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                    WHERE s.sub_enabled AND ls.sync_relname IS NOT NULL AND ls.sync_status <> 'r';"

mapfile -t PEERS_LIST < <(jq -c '.[]' <<<"$SPOCK_DRIFT_PEERS")
mapfile -t TABLES_LIST < <(jq -c '.[]' <<<"$SPOCK_DRIFT_TABLES")

# Pair-wise comparison across peers.
fail=0
for ((i=0; i<${#PEERS_LIST[@]}; i++)); do
  for ((j=i+1; j<${#PEERS_LIST[@]}; j++)); do
    a_json="${PEERS_LIST[$i]}"
    b_json="${PEERS_LIST[$j]}"
    a_name=$(jq -r '.name' <<<"$a_json")
    b_name=$(jq -r '.name' <<<"$b_json")
    pair="${a_name}-vs-${b_name}"

    for tab_json in "${TABLES_LIST[@]}"; do
      db=$(jq -r '.db'    <<<"$tab_json")
      table=$(jq -r '.table' <<<"$tab_json")
      schema=$(jq -r '.schema // "public"' <<<"$tab_json")
      where=$(jq -r '.where // empty' <<<"$tab_json")

      a_out=$(peer_query "$a_json" "$db" "$table" "$where" "$schema")
      b_out=$(peer_query "$b_json" "$db" "$table" "$where" "$schema")

      labels="site=\"${SPOCK_DRIFT_SITE}\",db=\"${db}\",table_pair=\"${pair}/${table}\""
      [[ "$schema" != public ]] && labels+=",schema=\"${schema}\""
      if [[ "$a_out" == "REFUSED" || "$b_out" == "REFUSED" ]]; then
        # A configuration the operator fixes (GB-544), reported on its own
        # metric; not a failed query, so it does not fail the run.
        emit "spock_ace_drift_readable{${labels}} 0"
        continue
      fi
      if [[ "$a_out" == "ERR" || "$b_out" == "ERR" ]]; then
        # Skip — keep going. Heartbeat still emits at end iff at
        # least one pair completed cleanly. Track failure for exit.
        fail=$((fail + 1))
        continue
      fi

      a_count="${a_out%%|*}"; a_hash="${a_out##*|}"
      b_count="${b_out%%|*}"; b_hash="${b_out##*|}"

      drift=0
      if [[ "$a_count" != "$b_count" ]]; then
        # Absolute count delta is the lower bound of differing rows.
        if (( a_count > b_count )); then
          drift=$(( a_count - b_count ))
        else
          drift=$(( b_count - a_count ))
        fi
      elif [[ "$a_hash" != "$b_hash" ]]; then
        # Counts match, content differs ⇒ at least one column-level
        # divergence. We can't tell
        # how many without per-row diff; report 1 to fire the alert.
        drift=1
      fi

      emit "spock_ace_drift_readable{${labels}} 1"
      emit "spock_ace_drift_rows{${labels}} ${drift}"
    done
  done
done

# Per peer: the platform-admin grants its guard refused, when its kratos
# database is watched.
if jq -e --arg db "$CEILING_DB" 'any(.[]; .db == $db)' <<<"$SPOCK_DRIFT_TABLES" >/dev/null; then
  for peer_json in "${PEERS_LIST[@]}"; do
    peer_name=$(jq -r '.name' <<<"$peer_json")
    labels="site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${CEILING_DB}\""
    access=$(peer_sql "$peer_json" "$CEILING_DB" "$CEILING_ACCESS_SQL")
    if [[ "$access" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    if [[ "$access" == "absent" ]]; then
      emit "spock_ceiling_guard_installed{${labels}} 0"
      continue
    fi
    emit "spock_ceiling_guard_installed{${labels}} 1"
    if [[ "$access" == "denied" ]]; then
      echo "spock-drift-watch: ${peer_name}/${CEILING_DB}: this user cannot read goat_ceiling_refused; no count" >&2
      emit "spock_ceiling_refused_readable{${labels}} 0"
      continue
    fi
    if [[ "$access" == "stamp" ]]; then
      if [[ "$(peer_sql "$peer_json" "$CEILING_DB" "$CEILING_STAMP_SQL")" == "ERR" ]]; then
        fail=$((fail + 1))
        continue
      fi
    else
      echo "spock-drift-watch: ${peer_name}/${CEILING_DB}: this user cannot run goat_ceiling_refused_stamp(); counting without it" >&2
    fi
    out=$(peer_sql "$peer_json" "$CEILING_DB" "$CEILING_SQL")
    if [[ "$out" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    emit "spock_ceiling_refused_readable{${labels}} 1"
    emit "spock_ceiling_refused_rows{${labels}} ${out%%|*}"
    emit "spock_ceiling_refused_last_commit_seconds{${labels}} ${out##*|}"
  done
fi
# Per peer: the changes its registry's apply did not take, when a table of the
# registry (APPLY_DB, schema APPLY_SCHEMA) is watched.
if jq -e --arg db "$APPLY_DB" --arg schema "$APPLY_SCHEMA" 'any(.[]; .db == $db and (.schema // "public") == $schema)' <<<"$SPOCK_DRIFT_TABLES" >/dev/null; then
  for peer_json in "${PEERS_LIST[@]}"; do
    peer_name=$(jq -r '.name' <<<"$peer_json")
    labels="site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",${APPLY_LABELS}"
    access=$(peer_sql "$peer_json" "$APPLY_DB" "$APPLY_ACCESS_SQL")
    if [[ "$access" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    if [[ "$access" == "absent" ]]; then
      emit "spock_apply_check_installed{${labels}} 0"
      continue
    fi
    emit "spock_apply_check_installed{${labels}} 1"
    if [[ "$access" == "denied" ]]; then
      echo "spock-drift-watch: ${peer_name}/${APPLY_DB}: this user cannot read portal_apply_refused; no count" >&2
      emit "spock_apply_refused_readable{${labels}} 0"
      continue
    fi
    if [[ "$access" == "stamp" ]]; then
      if [[ "$(peer_sql "$peer_json" "$APPLY_DB" "$APPLY_STAMP_SQL")" == "ERR" ]]; then
        fail=$((fail + 1))
        continue
      fi
    else
      echo "spock-drift-watch: ${peer_name}/${APPLY_DB}: this user cannot run portal_apply_refused_stamp(); counting without it" >&2
    fi
    out=$(peer_sql "$peer_json" "$APPLY_DB" "$APPLY_SQL")
    if [[ "$out" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    emit "spock_apply_refused_readable{${labels}} 1"
    emit "spock_apply_refused_rows{${labels}} ${out%%|*}"
    emit "spock_apply_refused_last_commit_seconds{${labels}} ${out##*|}"
  done
fi
# Per peer: the NetBird role report, when its netbird database is watched.
if jq -e --arg db "$NBROLE_DB" 'any(.[]; .db == $db)' <<<"$SPOCK_DRIFT_TABLES" >/dev/null; then
  for peer_json in "${PEERS_LIST[@]}"; do
    peer_name=$(jq -r '.name' <<<"$peer_json")
    labels="site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${NBROLE_DB}\""
    access=$(peer_sql "$peer_json" "$NBROLE_DB" "$NBROLE_ACCESS_SQL")
    if [[ "$access" == "ERR" ]]; then
      emit "spock_netbird_role_report_readable{${labels}} 0"
      fail=$((fail + 1))
      continue
    fi
    if [[ "$access" == "absent" ]]; then
      emit "spock_netbird_role_caps_installed{${labels}} 0"
      continue
    fi
    emit "spock_netbird_role_caps_installed{${labels}} 1"
    if [[ "$access" == "denied" ]]; then
      echo "spock-drift-watch: ${peer_name}/${NBROLE_DB}: this user cannot run goat_netbird_role_report(); no count" >&2
      emit "spock_netbird_role_report_readable{${labels}} 0"
      continue
    fi
    out=$(peer_sql "$peer_json" "$NBROLE_DB" "$NBROLE_SQL")
    if [[ "$out" == "ERR" ]]; then
      # The access check passed but the report failed: no count, so say so.
      emit "spock_netbird_role_report_readable{${labels}} 0"
      fail=$((fail + 1))
      continue
    fi
    emit "spock_netbird_role_report_readable{${labels}} 1"
    emit "spock_netbird_role_held_above_cap{${labels}} ${out%%|*}"
    emit "spock_netbird_accounts_owner_count_wrong{${labels}} ${out##*|}"
  done
fi
# Per peer: what last-write-wins replaced on apply, for every watched table.
mapfile -t LOST_DBS < <(jq -r '[.[].db] | unique | .[]' <<<"$SPOCK_DRIFT_TABLES")
for peer_json in "${PEERS_LIST[@]}"; do
  peer_name=$(jq -r '.name' <<<"$peer_json")
  for db in "${LOST_DBS[@]}"; do
    access=$(peer_sql "$peer_json" "$db" "$RESOLUTIONS_ACCESS_SQL" catalog)
    lost=""
    [[ "$access" == "readable" ]] && lost=$(peer_sql "$peer_json" "$db" "$LOST_SQL" catalog)
    if [[ "$access" == "ERR" || "$lost" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    if [[ "$access" == "denied" ]]; then
      echo "spock-drift-watch: ${peer_name}/${db}: this user cannot read spock.resolutions; no loss count" >&2
      emit "spock_ace_lww_lost_readable{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\"} 0"
      continue
    fi
    emit "spock_ace_lww_lost_readable{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\"} 1"
    while IFS=$'\t' read -r schema table; do
      n=$(awk -F'|' -v s="$schema" -v t="$table" '$1 == s && $2 == t {print $3}' <<<"$lost")
      slabel=""
      [[ "$schema" != public ]] && slabel=",schema=\"${schema}\""
      emit "spock_ace_lww_lost_rows{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\",table=\"${table}\"${slabel}} ${n:-0}"
    done < <(jq -r --arg db "$db" '.[] | select(.db == $db) | [(.schema // "public"), .table] | @tsv' <<<"$SPOCK_DRIFT_TABLES")
  done
done

# Per peer: tables an enabled subscription has not finished copying.
for peer_json in "${PEERS_LIST[@]}"; do
  peer_name=$(jq -r '.name' <<<"$peer_json")
  for db in "${LOST_DBS[@]}"; do
    access=$(peer_sql "$peer_json" "$db" "$SYNC_ACCESS_SQL" catalog)
    if [[ "$access" == "ERR" ]]; then
      fail=$((fail + 1))
      continue
    fi
    if [[ "$access" != "readable" ]]; then
      [[ "$access" == "denied" ]] && echo "spock-drift-watch: ${peer_name}/${db}: this user cannot read spock.local_sync_status; no copy count" >&2
      emit "spock_table_sync_readable{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\"} 0"
      continue
    fi
    pending=$(peer_sql "$peer_json" "$db" "$SYNC_PENDING_SQL" catalog)
    if [[ "$pending" == "ERR" || ! "$pending" =~ ^[0-9]+$ ]]; then
      fail=$((fail + 1))
      continue
    fi
    emit "spock_table_sync_readable{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\"} 1"
    emit "spock_table_sync_pending_tables{site=\"${SPOCK_DRIFT_SITE}\",peer=\"${peer_name}\",db=\"${db}\"} ${pending}"
  done
done

emit "spock_ace_drift_watch_last_run_seconds{site=\"${SPOCK_DRIFT_SITE}\"} $(date +%s)"

install -m 0644 "$TMP_OUT" "$SPOCK_DRIFT_TEXTFILE"

if (( fail > 0 )); then
  echo "spock-drift-watch: ${fail} peer-query failure(s); partial metrics written" >&2
  exit 2
fi
exit 0
