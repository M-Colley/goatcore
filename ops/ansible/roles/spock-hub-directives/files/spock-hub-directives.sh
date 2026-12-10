#!/usr/bin/env bash
#
# spock-hub-directives.sh — carry out the hub's directives at this site (ADR 1205).
#
# The hub (the goatnet's highest-echelon site) acts on other sites only by
# inserting rows into goat_hub_directives in the netbird database. Every site
# runs this on a timer. For each directive it has not yet acted on:
#
#   1. the row must have been committed by the hub: goat_hub_directive_origin()
#      reads the replication origin of the commit, and the hub's node name
#      comes from this site's own configuration. Anything else is recorded as
#      refused_origin and counted in the alert metric;
#   2. sever_site disables this site's subscriptions from the named node in
#      every Spock database; restore_site drops each of those it finds
#      disabled and creates it again, with no initial sync and no forwarded
#      origins, so it starts from the node's present position;
#   3. identity_* are carried out through this site's Kratos admin API, and
#      transfer_owner through goat_transfer_owner in its Kratos database,
#      only when this site owns the identity
#      (metadata_admin.owner_site; none recorded = the hub). Otherwise the row
#      is recorded as not_owner and left to the owner;
#   4. netbird_push (inventory rule X15) makes this site's NetBird management
#      push the account's network map to the peers connected here, so they
#      get what arrived by replication while the sites were cut off. Carried
#      out once at every site, the hub included, and only when this site's
#      netbird subscription from every peer is replicating and caught up with
#      the peer's WAL; until then it is left pending for the next run. It
#      creates a disabled policy over the All group through management's API
#      and deletes it: each call bumps the serial and pushes, and a disabled
#      policy changes no peer's map. With no management URL or token here it
#      is recorded refused (GB-575).
#   5. admit_site (ADR 1205 D9, ADR 1309) changes nothing here: recorded
#      applied, it authorizes this site to subscribe to the named node until
#      body.expires (goat_hub_authorized, read by spock-mesh-peering and
#      ory-narrow-repset). A body without a reason, or with an expiry that has
#      no offset or is past, is recorded failed and authorizes nothing.
#
# Inputs (from /etc/spock-hub-directives.env, or $HUB_DIRECTIVES_ENV_FILE):
#   HUB_DIRECTIVES_SITE       this site's Spock node name
#   HUB_DIRECTIVES_HUB        the hub's Spock node name (goatnet_hub_site)
#   HUB_DIRECTIVES_DBS        Spock databases, space-separated
#   HUB_DIRECTIVES_KRATOS     Kratos admin base URL; empty when no Kratos here
#   HUB_DIRECTIVES_NETBIRD    this site's NetBird management base URL
#   HUB_DIRECTIVES_NETBIRD_TOKEN_FILE  a file holding this site's NetBird API
#                             token (<SITE>_NB_API_TOKEN), readable by root only
#   HUB_DIRECTIVES_TEXTFILE   Prometheus textfile output; empty to skip
#   HUB_DIRECTIVES_POSTGRES   the local Postgres container (postgres-a); psql runs
#                             inside it as postgres, as spock-mesh-peering does,
#                             so no database password is needed
#   HUB_DIRECTIVES_OWNER_REASSERT  true to re-issue the identities this site
#                             queued after a partition heals (goat_owner_reassert,
#                             hub-authority/kratos.sql); off unless "true".
#                             With HUB_DIRECTIVES_PORTAL_DB, also writes again the
#                             portal registry slots this site owns and queued
#                             (portal_slot_reassert, registry schema version 25)
#   HUB_DIRECTIVES_PORTAL_DB  the portal registry database at this site; empty
#                             when no portal registry here
#   HUB_DIRECTIVES_PORTAL_SCHEMA  the registry's schema there (default public):
#                             public in its own database, portal_registry in
#                             goat_admin (admin_stores_shared_database, ADR 1296)
#
# The re-issue step logs, per identity, only its id, the queue reason, the
# result, the attempt number and the count of rows re-issued: never a row.
#
# Exit: 0 when every pending directive was recorded, 1 on config error,
# 2 when a directive failed or was refused for missing configuration (recorded
# failed or refused; retried by hand, see README).

set -euo pipefail

ENV_FILE="${HUB_DIRECTIVES_ENV_FILE:-/etc/spock-hub-directives.env}"
[[ -r "$ENV_FILE" ]] || { echo "spock-hub-directives: $ENV_FILE not readable" >&2; exit 1; }
# shellcheck disable=SC1090
source "$ENV_FILE"
: "${HUB_DIRECTIVES_SITE:?missing}" "${HUB_DIRECTIVES_HUB:?missing}" "${HUB_DIRECTIVES_DBS:?missing}"
: "${HUB_DIRECTIVES_POSTGRES:?missing}"
# The portal registry's schema: written into SQL as it stands, so a plain name only.
portal_schema="${HUB_DIRECTIVES_PORTAL_SCHEMA:-public}"
if [[ ! "$portal_schema" =~ ^[a-z_][a-z0-9_]*$ ]]; then
  echo "spock-hub-directives: HUB_DIRECTIVES_PORTAL_SCHEMA '$portal_schema' is not a lowercase name" >&2
  exit 1
fi

# netbird and kratos only: the ledger's and the guard's functions resolve names
# through the database's own path, and postgres owns both databases.
# psql-search-path: only netbird, kratos — called with -d netbird or -d kratos
psqlc() { docker exec -u postgres "$HUB_DIRECTIVES_POSTGRES" psql -U postgres -X -q -v ON_ERROR_STOP=1 "$@"; }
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
pg_floor "$HUB_DIRECTIVES_POSTGRES" docker exec -u postgres "$HUB_DIRECTIVES_POSTGRES" psql -U postgres -X || exit 1
sql() { # sql <db> <statement>  -> unaligned, tuples only
  psqlc -At -d "$1" -c "$2"
}
# Any database in HUB_DIRECTIVES_DBS: the session starts with search_path
# pg_catalog, pg_temp and the SQL names spock.* in full, so names resolve only
# from pg_catalog.
spock_sql() { # spock_sql <db> <statement>  -> unaligned, tuples only
  docker exec -u postgres -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "$HUB_DIRECTIVES_POSTGRES" \
    psql -U postgres -X -q -v ON_ERROR_STOP=1 -At -d "$1" -c "$2"
}
lit() { # SQL string literal
  printf "'%s'" "${1//\'/\'\'}"
}
record() { # record <id> <verdict> <origin> <detail>
  sql netbird "INSERT INTO goat_hub_directive_applied (id, verdict, origin, detail)
               VALUES ($(lit "$1"), $(lit "$2"), $(lit "$3"), $(lit "$4")) ON CONFLICT (id) DO NOTHING;" >/dev/null
  echo "spock-hub-directives: $1 $2${4:+: $4}"
}
kratos() { # kratos <METHOD> <path> [json]
  curl -fsS -X "$1" "${HUB_DIRECTIVES_KRATOS%/}$2" -H 'Content-Type: application/json' ${3:+-d "$3"}
}

# netbird_push waits until this site has every peer's changes: each enabled
# netbird subscription is replicating and its provider's slot for this site
# has confirmed the provider's WAL position read at the start of the check.
# The provider is read over the subscription's own connection, from inside
# the local Postgres container. Prints what is not caught up; empty when all is.
caught_up() {
  local name status slot dsn target ok _
  while IFS=$'\t' read -r name status slot dsn; do
    [[ -n "$name" ]] || continue
    if [[ "$status" != replicating ]]; then echo "$name is $status"; continue; fi
    target=$(peer_sql "$dsn" "SELECT pg_current_wal_lsn();") || { echo "$name: provider not readable"; continue; }
    ok=""
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      ok=$(peer_sql "$dsn" "SELECT confirmed_flush_lsn >= $(lit "$target")::pg_lsn FROM pg_catalog.pg_replication_slots WHERE slot_name = $(lit "$slot");") || ok=""
      [[ "$ok" == t ]] && break
      sleep 1
    done
    [[ "$ok" == t ]] || echo "$name: slot $slot has not confirmed $target"
  done < <(spock_sql netbird "SELECT s.sub_name, st.status, s.sub_slot_name, i.if_dsn
                                FROM spock.subscription s
                                JOIN spock.node_interface i ON i.if_id = s.sub_origin_if
                                JOIN spock.sub_show_status() st ON st.subscription_name = s.sub_name
                               WHERE s.sub_enabled;" | tr '|' '\t')
}
peer_sql() { # peer_sql <dsn> <statement>  -> one value from the provider
  # The DSN holds the replicator's password: it goes in on stdin, never in an
  # argument list, and psql's errors are dropped so it is never printed.
  printf '%s\n' "$1" | docker exec -i -u postgres \
    -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' \
    "$HUB_DIRECTIVES_POSTGRES" \
    sh -c 'IFS= read -r d; exec psql "$d connect_timeout=5" -X -q -v ON_ERROR_STOP=1 -At -c "$1" </dev/null' sh "$2" 2>/dev/null
}

netbird_api() { # netbird_api <METHOD> <path> [json]  -> body; the token goes in a header file, never in argv
  local hdr rc=0
  hdr=$(mktemp); chmod 600 "$hdr"
  printf 'Authorization: Token %s\n' "$(tr -d '[:space:]' < "$HUB_DIRECTIVES_NETBIRD_TOKEN_FILE")" > "$hdr"
  curl -fsS --max-time 30 -X "$1" "${HUB_DIRECTIVES_NETBIRD%/}$2" -H @"$hdr" -H 'Content-Type: application/json' ${3:+-d "$3"} || rc=$?
  rm -f "$hdr"
  return "$rc"
}

netbird_push() { # netbird_push <directive id> <account id>  -> detail on stdout; non-zero when it failed
  local all pid body
  all=$(sql netbird "SELECT id FROM groups WHERE account_id = $(lit "$2") AND name = 'All' ORDER BY id LIMIT 1;") || return 1
  [[ -n "$all" ]] || { echo "account $2 has no All group here"; return 1; }
  body=$(jq -cn --arg id "$1" --arg all "$all" '{name: ("goat-netbird-push-" + ($id | .[0:8])),
          description: ("hub directive " + $id + ": netbird_push (inventory rule X15); deleted at once"),
          enabled: false,
          rules: [{name: "push", enabled: false, action: "accept", bidirectional: true, protocol: "all",
                   sources: [$all], destinations: [$all]}]}')
  pid=$(netbird_api POST /api/policies "$body" | jq -r '.id // empty') || return 1
  [[ -n "$pid" ]] || { echo "management returned no policy id"; return 1; }
  netbird_api DELETE "/api/policies/$pid" >/dev/null || { echo "pushed; the disabled policy $pid is left to delete"; return 1; }
  echo "pushed twice (policy $pid created disabled and deleted)"
}

set_subs() { # set_subs <provider node> <enable|disable>
  # The provider's node is <node> in netbird and <node>_<db> in kratos and
  # hydra (ory-narrow-repset), so each database matches exactly those two
  # names, as goat_is_hub_node does: never a prefix (<node>_a_<db> is another
  # node).
  local db sub n=0
  for db in $HUB_DIRECTIVES_DBS; do
    while read -r sub; do
      [[ -n "$sub" ]] || continue
      spock_sql "$db" "SELECT spock.sub_$2($(lit "$sub"), true);" >/dev/null
      n=$((n+1))
    done < <(spock_sql "$db" "SELECT s.sub_name FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin
                         WHERE n.node_name IN ($(lit "$1"), $(lit "$1_$db"));")
  done
  echo "$n subscription(s) $2d"
}

restore_subs() { # restore_subs <provider node>
  # Each subscription from the node that is disabled (its sever) is dropped
  # and created again under the same name, provider and replication sets,
  # with no initial sync and no forwarded origins (ADR 1205 D4). The new
  # subscription's slot starts at the provider's present position: nothing
  # the node wrote while it was severed is applied here, and a node rebuilt
  # since, whose old slot is gone, is subscribed afresh. The drop and the
  # create are one transaction, and the provider's DSN is read inside it, so
  # the replicator's password never leaves the server. An enabled
  # subscription is left as it is. Names match as in set_subs.
  # The new subscription's slot is created on the provider by the apply worker
  # after this transaction commits, so a write the node makes between the
  # restore and that slot is never applied here either, and nothing records
  # it. The rejoin rule: the restored node takes no writes until every
  # subscription re-created here reads replicating in spock.sub_show_status().
  local db sub n=0 kept=0 c
  for db in $HUB_DIRECTIVES_DBS; do
    c=$(spock_sql "$db" "SELECT count(*) FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin
                         WHERE n.node_name IN ($(lit "$1"), $(lit "$1_$db")) AND s.sub_enabled;") || { echo "$db: subscriptions not readable"; return 1; }
    kept=$((kept + c))
  done
  for db in $HUB_DIRECTIVES_DBS; do
    while read -r sub; do
      [[ -n "$sub" ]] || continue
      [[ "$sub" != "!unreadable" ]] || { echo "$db: subscriptions not readable"; return 1; }
      spock_sql "$db" "DO \$restore\$
        DECLARE r record;
        BEGIN
          SELECT s.sub_name, i.if_dsn, s.sub_replication_sets INTO STRICT r
            FROM spock.subscription s JOIN spock.node_interface i ON i.if_id = s.sub_origin_if
           WHERE s.sub_name = $(lit "$sub");
          PERFORM spock.sub_drop(r.sub_name);
          PERFORM spock.sub_create(subscription_name := r.sub_name, provider_dsn := r.if_dsn,
                                   replication_sets := r.sub_replication_sets,
                                   synchronize_structure := false, synchronize_data := false,
                                   forward_origins := ARRAY[]::text[]);
        END \$restore\$;" >/dev/null || { echo "$db: re-creating $sub failed after $n re-created"; return 1; }
      n=$((n+1))
    done < <(spock_sql "$db" "SELECT s.sub_name FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin
                         WHERE n.node_name IN ($(lit "$1"), $(lit "$1_$db")) AND NOT s.sub_enabled;" || echo "!unreadable")
  done
  echo "$n subscription(s) re-created, $kept already enabled"
}

owner_of() { # owner_of <identity id>  -> owner node, or empty when the identity is not here
  local row
  row=$(kratos GET "/admin/identities/$1" 2>/dev/null) || return 0
  jq -r --arg hub "$HUB_DIRECTIVES_HUB" '(.metadata_admin.owner_site // "") | if . == "" then $hub else . end' <<<"$row"
}

identity_act() { # identity_act <kind> <id> <body json>  -> detail on stdout; non-zero when the act failed
  local kind="$1" id="$2" body="$3" n
  case "$kind" in
    identity_edit)
      kratos PATCH "/admin/identities/$id" "$(jq -c .patch <<<"$body")" >/dev/null || return 1
      echo "patched" ;;
    identity_delete)
      kratos DELETE "/admin/identities/$id" >/dev/null || return 1
      echo "deleted" ;;
    identity_resave)
      # Re-issue the identity's rows with the same ids (goat_identity_resave,
      # in the Kratos revocation guard), so a site that discarded them at a
      # same-email collision receives them as fresh inserts.
      n=$(sql kratos "SELECT goat_identity_resave($(lit "$id")::uuid);") || return 1
      echo "identity_resave: $n row(s) re-issued" ;;
    transfer_owner)
      # Through goat_transfer_owner (hub-authority/kratos.sql): the store
      # keeps owner_site against any other update, a Kratos PUT included.
      sql kratos "SELECT goat_transfer_owner($(lit "$id")::uuid, $(lit "$(jq -r '.site // empty' <<<"$body")"));" >/dev/null || return 1
      echo "$kind" ;;
  esac
}

failed=0 refused=0 applied=0 unknown=0 unconfigured=0
while IFS=$'\t' read -r id kind subject body origin; do
  [[ -n "$id" ]] || continue
  # No origin: the commit's timestamp and origin are not (yet) readable, so
  # nothing is decided; the directive stays pending for the next run.
  if [[ -z "$origin" ]]; then
    echo "spock-hub-directives: $id origin not readable; left pending"; unknown=$((unknown+1)); continue
  fi
  if [[ "$origin" != "$HUB_DIRECTIVES_HUB" ]]; then
    record "$id" refused_origin "$origin" "committed by $origin, not the hub $HUB_DIRECTIVES_HUB"
    refused=$((refused+1)); continue
  fi
  case "$kind" in
    sever_site|restore_site)
      if [[ "$subject" == "$HUB_DIRECTIVES_SITE" ]]; then
        record "$id" applied "$origin" "this site is the subject; nothing to change here"
      elif detail=$( (if [[ "$kind" == sever_site ]]; then set_subs "$subject" disable; else restore_subs "$subject"; fi) 2>&1); then
        record "$id" applied "$origin" "$kind $subject: $detail"; applied=$((applied+1))
      else
        record "$id" failed "$origin" "$detail"; failed=$((failed+1))
      fi ;;
    identity_*|transfer_owner)
      if [[ -z "${HUB_DIRECTIVES_KRATOS:-}" ]]; then
        record "$id" not_owner "$origin" "no Kratos at this site"; continue
      fi
      owner=$(owner_of "$subject")
      if [[ "$owner" != "$HUB_DIRECTIVES_SITE" ]]; then
        record "$id" not_owner "$origin" "owner is ${owner:-unknown (identity not here)}"; continue
      fi
      if detail=$(identity_act "$kind" "$subject" "$body" 2>&1); then
        record "$id" applied "$origin" "$detail"; applied=$((applied+1))
      else
        record "$id" failed "$origin" "$detail"; failed=$((failed+1))
      fi ;;
    admit_site)
      if ! problem=$(sql netbird "SELECT coalesce(goat_hub_admit_problem($(lit "$body")::jsonb), '');" 2>&1); then
        record "$id" failed "$origin" "$problem"; failed=$((failed+1))
      elif [[ -n "$problem" ]]; then
        record "$id" failed "$origin" "admit_site $subject: $problem"; failed=$((failed+1))
      else
        record "$id" applied "$origin" "admit_site $subject until $(jq -r '.expires' <<<"$body"): $(jq -r '.reason' <<<"$body")"
        applied=$((applied+1))
      fi ;;
    netbird_push)
      if [[ -z "${HUB_DIRECTIVES_NETBIRD:-}" || ! -s "${HUB_DIRECTIVES_NETBIRD_TOKEN_FILE:-}" ]]; then
        detail="GB-575: no NetBird management URL (HUB_DIRECTIVES_NETBIRD) or API token file (HUB_DIRECTIVES_NETBIRD_TOKEN_FILE) at this site; supply <SITE>_NB_API_TOKEN to the spock-hub-directives role and re-issue the directive at the hub"
        echo "spock-hub-directives: $detail" >&2
        record "$id" refused "$origin" "$detail"; unconfigured=$((unconfigured+1)); continue
      fi
      behind=$(caught_up)
      if [[ -n "$behind" ]]; then
        echo "spock-hub-directives: $id netbird_push waits: $(tr '\n' ';' <<<"$behind")"; unknown=$((unknown+1)); continue
      fi
      if detail=$(netbird_push "$id" "$subject" 2>&1); then
        record "$id" applied "$origin" "$detail"; applied=$((applied+1))
      else
        record "$id" failed "$origin" "$detail"; failed=$((failed+1))
      fi ;;
  esac
done < <(psqlc -At -F $'\t' -d netbird \
           -c "SELECT id, kind, subject, body::text, coalesce(origin, '') FROM goat_hub_directives_pending;")

# The owner's re-assert after heal: identities this site queued when it
# rejected another site's row as the owner (or holding a higher owner_epoch),
# re-issued one transaction each. A success removes the queue entry in the
# same transaction; a failure counts an attempt and is retried next run.
reasserted=0 reassert_failed=0
if [[ "${HUB_DIRECTIVES_OWNER_REASSERT:-false}" == true && -n "${HUB_DIRECTIVES_KRATOS:-}" ]]; then
  while IFS=$'\t' read -r rid reason attempts; do
    [[ -n "$rid" ]] || continue
    result=$(sql kratos "SELECT public.goat_owner_reassert($(lit "$rid")::uuid);" 2>/dev/null) || result=failed
    case "$result" in
      resaved) reasserted=$((reasserted+1)) ;;
      failed)  reassert_failed=$((reassert_failed+1)) ;;
    esac
    echo "spock-hub-directives: reassert $rid $reason $result attempt $((attempts+1))"
  done < <(sql kratos "SELECT identity_id, reason, attempts FROM public.goat_owner_reassert_list();" | tr '|' '\t')
fi
# The portal registry's slots this site owns whose row another site may hold
# older than this site's after a heal: written again, unchanged, in one
# transaction. A registry below schema version 25 has no queue.
if [[ "${HUB_DIRECTIVES_OWNER_REASSERT:-false}" == true && -n "${HUB_DIRECTIVES_PORTAL_DB:-}" ]]; then
  if [[ "$(sql "$HUB_DIRECTIVES_PORTAL_DB" "SELECT to_regprocedure('${portal_schema}.portal_slot_reassert()') IS NOT NULL;")" == t ]]; then
    if n=$(sql "$HUB_DIRECTIVES_PORTAL_DB" "SELECT ${portal_schema}.portal_slot_reassert();"); then
      # A slot a local guard refused stays queued (the function names it in a
      # warning); each one counts as a failed re-issue, retried next run.
      q=$(sql "$HUB_DIRECTIVES_PORTAL_DB" "SELECT count(*) FROM ${portal_schema}.portal_slot_reassert_due;") || q=0
      echo "spock-hub-directives: portal slots re-asserted: $n; still queued: $q"
      reassert_failed=$((reassert_failed+q))
    else
      reassert_failed=$((reassert_failed+1))
      echo "spock-hub-directives: portal slot re-assert failed; retried next run" >&2
    fi
  fi
fi

if [[ -n "${HUB_DIRECTIVES_TEXTFILE:-}" ]]; then
  # A count this run cannot read fails the run and leaves the last file, whose
  # goat_hub_directives_last_run_seconds then ages: a file with a line without
  # a value would be refused whole by node_exporter, every series with it.
  n_refused=$(sql netbird "SELECT count(*) FROM goat_hub_directive_applied WHERE verdict = 'refused_origin';") || n_refused=
  n_failed=$(sql netbird "SELECT count(*) FROM goat_hub_directive_applied WHERE verdict = 'failed';") || n_failed=
  n_unconf=$(sql netbird "SELECT count(*) FROM goat_hub_directive_applied WHERE verdict = 'refused';") || n_unconf=
  n_pending=$(sql netbird "SELECT count(*) FROM goat_hub_directives_pending;") || n_pending=
  if [[ -z "$n_refused" || -z "$n_failed" || -z "$n_pending" || -z "$n_unconf" ]]; then
    echo "spock-hub-directives: could not read the directive counts; metrics file left as it was" >&2
    exit 1
  fi
  tmp=$(mktemp)
  {
    echo "# HELP goat_hub_directives_refused_total Directives this site refused because the hub did not commit them (ADR 1205)."
    echo "# TYPE goat_hub_directives_refused_total gauge"
    echo "goat_hub_directives_refused_total{site=\"$HUB_DIRECTIVES_SITE\"} $n_refused"
    echo "# HELP goat_hub_directives_failed_total Directives that failed at this site."
    echo "# TYPE goat_hub_directives_failed_total gauge"
    echo "goat_hub_directives_failed_total{site=\"$HUB_DIRECTIVES_SITE\"} $n_failed"
    echo "# HELP goat_hub_directives_unconfigured_total Directives this site refused because what they need is not configured here (GB-575)."
    echo "# TYPE goat_hub_directives_unconfigured_total gauge"
    echo "goat_hub_directives_unconfigured_total{site=\"$HUB_DIRECTIVES_SITE\"} $n_unconf"
    echo "# HELP goat_hub_directives_pending Directives this site has not yet decided on."
    echo "# TYPE goat_hub_directives_pending gauge"
    echo "goat_hub_directives_pending{site=\"$HUB_DIRECTIVES_SITE\"} $n_pending"
    # The re-assert's counts, whether or not the flag is on: identities this
    # site has queued wait for it.
    # A counts query that fails is written as goat_owner_reassert_counts_ok 0,
    # so the alerts on the counts are not silenced by their series going away.
    counts_ok=0
    if [[ -n "${HUB_DIRECTIVES_KRATOS:-}" ]] \
       && counts=$(sql kratos "SELECT pending, capped, failing, short FROM public.goat_owner_reassert_counts();" 2>/dev/null); then
      counts_ok=1
      IFS='|' read -r c_pending c_capped c_failing c_short <<<"$counts"
      echo "# HELP goat_owner_reassert_pending Identities this site has queued to re-issue after a partition healed."
      echo "# TYPE goat_owner_reassert_pending gauge"
      echo "goat_owner_reassert_pending{site=\"$HUB_DIRECTIVES_SITE\"} $c_pending"
      echo "# HELP goat_owner_reassert_capped Queued identities with 3 attempts in the last hour; a person looks at these."
      echo "# TYPE goat_owner_reassert_capped gauge"
      echo "goat_owner_reassert_capped{site=\"$HUB_DIRECTIVES_SITE\"} $c_capped"
      echo "# HELP goat_owner_reassert_failing Queued identities whose last re-issue attempt failed."
      echo "# TYPE goat_owner_reassert_failing gauge"
      echo "goat_owner_reassert_failing{site=\"$HUB_DIRECTIVES_SITE\"} $c_failing"
      echo "# HELP goat_owner_reship_short Re-issues received here in the last day that left an identity without a first-factor credential, an identifier or an address it had here."
      echo "# TYPE goat_owner_reship_short gauge"
      echo "goat_owner_reship_short{site=\"$HUB_DIRECTIVES_SITE\"} $c_short"
    fi
    if [[ -n "${HUB_DIRECTIVES_KRATOS:-}" ]]; then
      echo "# HELP goat_owner_reassert_counts_ok 1 when this run read the re-assert counts from Kratos's database, 0 when the query failed."
      echo "# TYPE goat_owner_reassert_counts_ok gauge"
      echo "goat_owner_reassert_counts_ok{site=\"$HUB_DIRECTIVES_SITE\"} $counts_ok"
    fi
    echo "# HELP goat_hub_directives_last_run_seconds Unix time of the last completed run."
    echo "# TYPE goat_hub_directives_last_run_seconds gauge"
    echo "goat_hub_directives_last_run_seconds{site=\"$HUB_DIRECTIVES_SITE\"} $(date +%s)"
  } > "$tmp"
  install -m 0644 "$tmp" "$HUB_DIRECTIVES_TEXTFILE"; rm -f "$tmp"
fi

echo "spock-hub-directives: $applied applied, $refused refused, $unconfigured unconfigured, $failed failed, $unknown left pending; $reasserted re-issued, $reassert_failed re-issue(s) failed"
[[ "$failed" == 0 && "$unconfigured" == 0 ]] || exit 2
