#!/usr/bin/env bash
# ops/scripts/herd-audit-forward.sh — put herd's operator-action rows on the bus.
#
# Herd records each gear session and each denial in the OperatorActionV1 field
# shape but cannot publish them: the wire payload is age(protobuf(...)) and
# goat-cli holds the only implementation of that encoding (ADR 1131,
# docs/design/herd-adoption.md §4b). This script is the forwarder between them.
#
# RUNS ON THE HOST, NOT IN THE CONTAINER, and that is the load-bearing choice.
# `goat audit emit` needs an age identity from the operator roster. Putting
# roster key material inside the herd container — a browser-facing process with
# a shell broker attached — would trade a missing audit record for a much worse
# problem. The host already holds operator keys for exactly this work.
#
# A ROW IS MARKED FORWARDED ONLY ON EXIT 0. `goat audit emit` uses the fallible
# emit path precisely so that exit 0 means "it reached the bus". Marking on
# anything weaker would lose records while reporting success — the failure this
# whole path exists to prevent.
set -euo pipefail

ENV_NAME="${GOAT_ENV:?set GOAT_ENV to the name of this goatnet}"
PG_CONTAINER="${HERD_PG_CONTAINER:-herd-postgres}"
PG_USER="${HERD_PG_USER:-herd}"
PG_DB="${HERD_PG_DB:-herd}"
# Bounded so a backlog cannot wedge the timer or flood the bus in one tick.
BATCH="${HERD_AUDIT_BATCH:-200}"
GOAT="${GOAT_BIN:-goat}"
CONTEXT="${GOAT_CONTEXT:-${ENV_NAME}-op}"

# The rows are read and marked as the herd database's own login, never as
# postgres or another superuser: HERD_PG_USER=postgres is refused, and so is a
# login that is a superuser or a member (directly or through other roles) of a
# superuser role. Names resolve only from pg_catalog, and the table is named with
# its schema.
if [ "$PG_USER" = postgres ]; then
  echo "$0: HERD_PG_USER is postgres; set it to the herd database's own login (default herd)" >&2
  exit 1
fi
# The session options above need Postgres 16.4 (server_version_num 160004) or later.
pg_floor() { # pg_floor <server name> <psql command...>: read in the postgres database
  local v
  v="$("${@:2}" -d postgres -tAq -c "SELECT current_setting('server_version_num') || '|' || current_setting('server_version')" </dev/null)" \
    || { echo "$0: cannot read the server version of $1" >&2; return 1; }
  case "${v%%|*}" in ''|*[!0-9]*) echo "$0: cannot read the server version of $1" >&2; return 1 ;; esac
  [ "${v%%|*}" -ge 160004 ] && return 0
  echo "GB-498: the Postgres server $1 runs version ${v#*|} (server_version_num ${v%%|*}); this script's sessions start with restrict_nonsystem_relation_kind, which needs 16.4 (160004) or later" >&2
  return 1
}
pg_floor "$PG_CONTAINER" docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" || exit 1
su="$(docker exec -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "$PG_CONTAINER" \
  psql -X -U "$PG_USER" -d postgres -tAq -c "SELECT CASE WHEN r.rolsuper THEN 'superuser' WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_roles a WHERE a.rolsuper AND pg_catalog.pg_has_role(current_user, a.oid, 'MEMBER')) THEN 'member' ELSE 'f' END FROM pg_catalog.pg_roles r WHERE r.rolname = current_user" </dev/null)" \
  || { echo "$0: cannot read whether $PG_USER is a superuser on $PG_CONTAINER" >&2; exit 1; }
case "$su" in
  f) ;;
  member)
    echo "$0: HERD_PG_USER $PG_USER is a member of a superuser role on $PG_CONTAINER; set it to the herd database's own login (default herd)" >&2
    exit 1 ;;
  *)
    echo "$0: HERD_PG_USER $PG_USER is a superuser on $PG_CONTAINER; set it to the herd database's own login (default herd)" >&2
    exit 1 ;;
esac
psql() { docker exec -i -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "$PG_CONTAINER" psql -qtAX -U "$PG_USER" -d "$PG_DB" "$@"; }

# Oldest first: an audit trail read in order is worth more than a fast one, and
# a partial batch should leave the OLDEST unforwarded rows behind, not a random
# scattering.
rows=$(psql -c "
  SELECT id, COALESCE(actor,''), COALESCE(action,''), COALESCE(target,''),
         COALESCE(outcome,''), COALESCE(\"errorMsg\",''), COALESCE(\"argsDigest\",'')
  FROM public.\"AuditLog\"
  WHERE \"forwardedAt\" IS NULL AND actor IS NOT NULL AND actor <> ''
  ORDER BY \"createdAt\" ASC
  LIMIT ${BATCH};" | sed 's/\r$//')

[ -z "$rows" ] && { echo "herd-audit-forward: nothing to forward"; exit 0; }

sent=0; failed=0
while IFS='|' read -r id actor action target outcome errmsg digest; do
  [ -z "$id" ] && continue

  args=(audit emit --context "$CONTEXT"
        --actor "$actor" --surface herd --action "$action"
        --target "$target" --env "$ENV_NAME" --outcome "$outcome")
  [ -n "$errmsg" ] && args+=(--error "$errmsg")
  [ -n "$digest" ] && args+=(--args-digest "$digest")

  if "$GOAT" "${args[@]}" >/dev/null 2>&1; then
    # Marked ONLY here. A row that failed to emit stays unforwarded and is
    # retried on the next tick — at-least-once, because a duplicated audit
    # record is recoverable and a dropped one is not.
    # The id goes to psql as a variable (:'id' quotes it), never into the SQL text.
    printf '%s\n' "UPDATE public.\"AuditLog\" SET \"forwardedAt\" = now() WHERE id = :'id';" \
      | psql -v ON_ERROR_STOP=1 -v "id=${id}" >/dev/null
    sent=$((sent + 1))
  else
    failed=$((failed + 1))
    echo "herd-audit-forward: emit FAILED for row ${id} (actor=${actor} action=${action}) — leaving unforwarded" >&2
  fi
done <<< "$rows"

echo "herd-audit-forward: forwarded ${sent}, failed ${failed}"

# A persistent failure is not a nuisance, it is an audit gap. Exit non-zero so
# the systemd unit records a failure and someone can see it, rather than the
# timer looking healthy while nothing reaches the trail.
[ "$failed" -eq 0 ]
