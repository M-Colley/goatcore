#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# merge.sh — copy one admin store's database into its own schema of the shared
# admin database (ADR 1296), verify the copy, and leave the source untouched.
#
#   merge.sh <source-database> <schema> [--target goat_admin] [--fingerprint-out FILE]
#   merge.sh <source-database> <schema> --verify-only [--target goat_admin]
#   merge.sh <source-database> <schema> --print-fingerprint
#
# Runs against the postgres container on this host (PG_CONTAINER, default
# postgres-a) as the superuser, through `docker exec` (DOCKER, default docker).
# The store's service must be stopped first.
#
# Merge, in order:
#   1. Refuses unless the source database exists, no client session is in it,
#      and it holds only what this tool copies: tables, sequences, indexes and
#      constraints in public; no object in another schema, no large object; and
#      no function, procedure, type, domain, operator, cast, trigger, rule or
#      event trigger that a login role controls (owns, or can act as), and no
#      constraint, default, generated column or index calling such a function.
#      Each refused object is named. The portal store role's installer schema,
#      goat_installer, owned by the bootstrap superuser, is neither refused nor
#      copied: that role rebuilds it from configuration on every deploy.
#   2. Sets the source's connection limit to 0 for the run, so no service login
#      can connect; the previous limit is restored on exit.
#   3. If <schema> already exists in the target and every table in it matches
#      the source (same tables, row counts and content checksums), it is done:
#      exit 0, nothing written.
#   4. If <schema> exists and does NOT match, it refuses (exit 3), prints the
#      difference and changes nothing.
#   5. Otherwise: drops staging left by an earlier failed run, copies the
#      source's public schema through a scratch database into
#      <schema>__incoming, compares every table with the source, renames it to
#      <schema> in one transaction, then reads the source's fingerprint again;
#      if the source changed during the run the new schema goes back to staging
#      (exit 4).
#   --fingerprint-out FILE writes the source's fingerprint after a merge or an
#   already-finished merge, for a later --print-fingerprint comparison.
#
# --verify-only compares <schema> in the target with the source and writes
# nothing: exit 0 equal, 3 different (difference printed), 6 no such schema.
# --print-fingerprint prints the source's fingerprint and writes nothing.
# Both apply step 1's object refusal before reading any row.
#
# Exit codes: 0 done; 2 refused before any write; 3 target schema exists and
# differs; 4 copy or verification failed (target without <schema>, at most a
# staging schema the next run drops); 6 (--verify-only) no such schema.
set -uo pipefail

DOCKER="${DOCKER:-docker}"
PG="${PG_CONTAINER:-postgres-a}"
SRC="${1:-}"; SCHEMA="${2:-}"; shift 2 2>/dev/null || true
TARGET=goat_admin; MODE=merge; FP_OUT=""
while (( $# )); do case "$1" in
  --target) TARGET="$2"; shift 2 ;;
  --fingerprint-out) FP_OUT="$2"; shift 2 ;;
  --verify-only) MODE=verify; shift ;;
  --print-fingerprint) MODE=print; shift ;;
  *) echo "unknown argument $1" >&2; exit 2 ;; esac; done

ident='^[a-z_][a-z0-9_]{0,40}$'
[[ "$SRC" =~ $ident && "$SCHEMA" =~ $ident && "$TARGET" =~ $ident ]] \
  || { echo "merge: source, schema and target must be lowercase identifiers" >&2; exit 2; }
STAGE="${SCHEMA}__incoming"
SCRATCH="${SCHEMA}__scratch"
OPTS="-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none"

q() { "$DOCKER" exec -e PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "$PG" psql -X -q -U postgres -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"; }
say() { echo "merge $SRC -> $TARGET.$SCHEMA: $*" >&2; }

# The source's connection limit before a run held it at 0. Written before the
# hold and removed after the restore, so a run killed in between (kill -9, a
# reboot) leaves it for the next run, or drive.sh rollback-merge, to restore.
STATE_DIR="${STATE_DIR:-/var/lib/goat-admin-stores-merge}"
HOLD_FILE="$STATE_DIR/hold.$SRC"
restore_held() { # restore a limit an earlier, interrupted run left at 0
  local lim
  [[ -f "$HOLD_FILE" ]] || return 0
  lim=$(cat "$HOLD_FILE")
  [[ "$lim" =~ ^-?[0-9]+$ ]] || { say "refused: $HOLD_FILE does not hold a connection limit"; exit 2; }
  q postgres "ALTER DATABASE $SRC CONNECTION LIMIT $lim" >/dev/null \
    || { say "refused: cannot restore $SRC's connection limit to $lim from $HOLD_FILE"; exit 2; }
  rm -f "$HOLD_FILE"
  say "restored $SRC's connection limit to $lim, left at 0 by an interrupted run"
}

# Per-table fingerprint of a schema: name, row count, md5 of every row's text
# (format('%s', row): the row type's output, the text a cast would give) in a
# stable order. Equal fingerprints mean equal content.
fingerprint() { # fingerprint <db> <schema>
  local tables t sum out=""
  tables=$(q "$1" "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = '$2' AND c.relkind IN ('r','p') ORDER BY 1") || return 1
  for t in $tables; do
    # A table that cannot be read fails the fingerprint, so it never compares equal.
    sum=$(q "$1" "SELECT count(*) || ' ' || coalesce(md5(string_agg(format('%s', x), E'\n' ORDER BY format('%s', x))), '-')
                  FROM \"$2\".\"$t\" x") || return 1
    out+="$t $sum"$'\n'
  done
  printf '%s' "$out"
}

# 1. Preconditions.
have_src=$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$SRC'") \
  || { say "refused: cannot reach postgres in container $PG"; exit 2; }
[[ "$have_src" == 1 ]] || { say "refused: source database $SRC does not exist"; exit 2; }
restore_held
if [[ "$MODE" == merge ]]; then
  live=$(q postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = '$SRC' AND pid <> pg_backend_pid() AND backend_type = 'client backend'") \
    || { say "refused: cannot read pg_stat_activity"; exit 2; }
  [[ "$live" == 0 ]] || { say "refused: $live client session(s) in $SRC; stop the store's service first"; exit 2; }
fi

# What the tool does not copy, refused before any row is read. A role is
# login-controlled when a role that can log in and is not a superuser owns it or
# can act as it (membership). Superuser-owned objects are not refused.
refused=$(q "$SRC" "
  WITH ctl AS (SELECT o.oid FROM pg_roles o WHERE EXISTS (
                 SELECT 1 FROM pg_roles l WHERE l.rolcanlogin AND NOT l.rolsuper
                    AND pg_has_role(l.oid, o.oid, 'MEMBER'))),
       userfn AS (SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                  WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND p.proowner IN (SELECT oid FROM ctl)),
       other AS (SELECT n.oid, n.nspname FROM pg_namespace n
                  WHERE n.nspname NOT IN ('public','pg_catalog','information_schema')
                    AND n.nspname NOT LIKE 'pg\_toast%' AND n.nspname NOT LIKE 'pg\_temp%'
                    -- The portal store role's installer schema, owned by the
                    -- bootstrap superuser: rebuilt on every deploy, not copied.
                    AND NOT (n.nspname = 'goat_installer' AND n.nspowner = 10))
  SELECT 'function or procedure ' || p.oid::regprocedure FROM pg_proc p WHERE p.oid IN (SELECT oid FROM userfn)
  UNION ALL
  SELECT CASE t.typtype WHEN 'd' THEN 'domain ' ELSE 'type ' END || t.oid::regtype
    FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
   WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND t.typowner IN (SELECT oid FROM ctl)
     AND t.typcategory <> 'A'   -- an array's element type is listed itself
     AND (t.typtype IN ('d','e','r','m','b')
          OR (t.typtype = 'c' AND (SELECT relkind FROM pg_class WHERE oid = t.typrelid) = 'c'))
  UNION ALL
  SELECT 'operator ' || o.oid::regoperator FROM pg_operator o JOIN pg_namespace n ON n.oid = o.oprnamespace
   WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND o.oprowner IN (SELECT oid FROM ctl)
  UNION ALL
  SELECT 'cast ' || c.castsource::regtype || ' as ' || c.casttarget::regtype FROM pg_cast c
   WHERE c.castfunc IN (SELECT oid FROM userfn)
  UNION ALL
  SELECT 'rule ' || r.rulename || ' on ' || r.ev_class::regclass FROM pg_rewrite r
    JOIN pg_class c ON c.oid = r.ev_class
   WHERE r.rulename <> '_RETURN' AND c.relowner IN (SELECT oid FROM ctl)
  UNION ALL
  SELECT 'trigger ' || t.tgname || ' on ' || t.tgrelid::regclass FROM pg_trigger t
    JOIN pg_class c ON c.oid = t.tgrelid
   WHERE NOT t.tgisinternal AND (c.relowner IN (SELECT oid FROM ctl) OR t.tgfoid IN (SELECT oid FROM userfn))
  UNION ALL
  SELECT 'event trigger ' || e.evtname FROM pg_event_trigger e WHERE e.evtowner IN (SELECT oid FROM ctl)
  UNION ALL
  SELECT CASE d.classid
           WHEN 'pg_constraint'::regclass THEN 'constraint ' || (SELECT conname || ' on ' || conrelid::regclass FROM pg_constraint WHERE oid = d.objid)
           WHEN 'pg_attrdef'::regclass THEN 'default or generated column on ' || (SELECT adrelid::regclass || '.' || attname FROM pg_attrdef a JOIN pg_attribute t ON t.attrelid = a.adrelid AND t.attnum = a.adnum WHERE a.oid = d.objid)
           ELSE 'index ' || d.objid::regclass END
         || ' calls ' || d.refobjid::regprocedure
    FROM pg_depend d
   WHERE d.refclassid = 'pg_proc'::regclass AND d.refobjid IN (SELECT oid FROM userfn)
     AND d.classid IN ('pg_constraint'::regclass, 'pg_attrdef'::regclass, 'pg_class'::regclass)
  UNION ALL
  SELECT 'objects in schema ' || o.nspname FROM other o
   WHERE EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = o.oid)
      OR EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace = o.oid)
      OR EXISTS (SELECT 1 FROM pg_type WHERE typnamespace = o.oid)
  UNION ALL
  SELECT 'large objects (' || count(*) || ')' FROM pg_largeobject_metadata HAVING count(*) > 0
  ORDER BY 1") || { say "refused: cannot read the source's catalog"; exit 2; }
if [[ -n "$refused" ]]; then
  say "refused before any read of rows: the source holds objects this tool does not copy"
  printf '%s\n' "$refused" | sed 's/^/  /' >&2
  exit 2
fi

if [[ "$MODE" == merge && "$(q "$SRC" "SELECT count(*) FROM pg_namespace WHERE nspname = 'goat_installer' AND nspowner = 10")" == 1 ]]; then
  say "goat_installer is not copied: the portal store role installs it again in the new database on its next run"
fi

if [[ "$MODE" == print ]]; then
  fingerprint "$SRC" public || { say "failed: cannot read the source"; exit 4; }
  exit 0
fi

if [[ "$MODE" == verify ]]; then
  [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$TARGET'")" == 1 && \
     "$(q "$TARGET" "SELECT count(*) FROM pg_namespace WHERE nspname = '$SCHEMA'")" == 1 ]] \
    || { say "no schema $SCHEMA in $TARGET"; exit 6; }
  src_fp=$(fingerprint "$SRC" public) || { say "failed: cannot read the source"; exit 4; }
  dst_fp=$(fingerprint "$TARGET" "$SCHEMA") || { say "failed: cannot read $TARGET.$SCHEMA"; exit 4; }
  [[ "$dst_fp" == "$src_fp" ]] && { say "equal"; exit 0; }
  say "differs from $SRC.public"
  diff <(printf '%s' "$src_fp") <(printf '%s' "$dst_fp") | sed 's/^/  /' >&2
  exit 3
fi

# 2. No service login may connect for the rest of the run. A superuser is not
# held by a connection limit, so this tool still can.
prev_limit=$(q postgres "SELECT datconnlimit FROM pg_database WHERE datname = '$SRC'") \
  || { say "refused: cannot read the source's connection limit"; exit 2; }
cleanup() {
  q postgres "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1 || true
  if q postgres "ALTER DATABASE $SRC CONNECTION LIMIT $prev_limit" >/dev/null 2>&1; then
    rm -f "$HOLD_FILE"
  else
    say "WARNING: could not restore $SRC's connection limit to $prev_limit; the next run restores it from $HOLD_FILE"
  fi
}
if ! { mkdir -p "$STATE_DIR" && printf '%s\n' "$prev_limit" > "$HOLD_FILE"; }; then
  say "refused: cannot record the connection limit in $HOLD_FILE"; exit 2
fi
trap cleanup EXIT
q postgres "ALTER DATABASE $SRC CONNECTION LIMIT 0" >/dev/null || { say "refused: cannot hold the source"; exit 2; }
live=$(q postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = '$SRC' AND pid <> pg_backend_pid() AND backend_type = 'client backend'") \
  || { say "refused: cannot read pg_stat_activity"; exit 2; }
[[ "$live" == 0 ]] || { say "refused: $live client session(s) reached $SRC before it was held"; exit 2; }

if [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$TARGET'")" != 1 ]]; then
  q postgres "CREATE DATABASE $TARGET" >/dev/null || { say "failed: cannot create $TARGET"; exit 4; }
  say "created database $TARGET"
fi

src_fp=$(fingerprint "$SRC" public) || { say "failed: cannot read the source"; exit 4; }
write_fp() { [[ -z "$FP_OUT" ]] || printf '%s' "$src_fp" > "$FP_OUT" || { say "failed: cannot write $FP_OUT"; exit 4; }; }

# 3/4. An existing target schema is either the finished merge or a conflict.
if [[ "$(q "$TARGET" "SELECT count(*) FROM pg_namespace WHERE nspname = '$SCHEMA'")" == 1 ]]; then
  dst_fp=$(fingerprint "$TARGET" "$SCHEMA") || { say "failed: cannot read $TARGET.$SCHEMA"; exit 4; }
  if [[ "$dst_fp" == "$src_fp" ]]; then write_fp; say "already merged (every table matches the source)"; exit 0; fi
  say "refused: $TARGET.$SCHEMA exists and differs from $SRC.public; nothing changed"
  diff <(printf '%s' "$src_fp") <(printf '%s' "$dst_fp") | sed 's/^/  /' >&2
  exit 3
fi

# 5. Copy through a scratch database, verify, publish with one rename, re-check.
q "$TARGET" "DROP SCHEMA IF EXISTS $STAGE CASCADE" >/dev/null || { say "failed: cannot drop old staging"; exit 4; }
q postgres "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null || { say "failed: cannot drop old scratch"; exit 4; }
q postgres "CREATE DATABASE $SCRATCH" >/dev/null || { say "failed: cannot create scratch"; exit 4; }
# pg_dump of a schema emits its CREATE SCHEMA; the new database's empty public
# would collide with it, so it goes first.
q "$SCRATCH" "DROP SCHEMA public" >/dev/null || { say "failed: cannot prepare scratch"; exit 4; }
"$DOCKER" exec -e PGOPTIONS="$OPTS" "$PG" bash -c "set -o pipefail; pg_dump -U postgres -d '$SRC' --schema=public --no-publications --no-subscriptions \
  | psql -X -q -U postgres -d '$SCRATCH' -v ON_ERROR_STOP=1 >/dev/null" \
  || { say "failed: dump of $SRC into scratch"; exit 4; }
q "$SCRATCH" "ALTER SCHEMA public RENAME TO $STAGE; CREATE SCHEMA public" >/dev/null \
  || { say "failed: rename in scratch"; exit 4; }
"$DOCKER" exec -e PGOPTIONS="$OPTS" "$PG" bash -c "set -o pipefail; pg_dump -U postgres -d '$SCRATCH' --schema='$STAGE' \
  | psql -X -q -U postgres -d '$TARGET' -v ON_ERROR_STOP=1 >/dev/null" \
  || { say "failed: restore into $TARGET.$STAGE (left for the next run to drop)"; exit 4; }
stage_fp=$(fingerprint "$TARGET" "$STAGE") || { say "failed: cannot read staging"; exit 4; }
[[ "$stage_fp" == "$src_fp" ]] || {
  say "failed: staging differs from the source; $TARGET.$SCHEMA not created"
  diff <(printf '%s' "$src_fp") <(printf '%s' "$stage_fp") | sed 's/^/  /' >&2
  exit 4
}
q "$TARGET" "BEGIN; ALTER SCHEMA $STAGE RENAME TO $SCHEMA; COMMIT" >/dev/null \
  || { say "failed: final rename (staging kept; re-run)"; exit 4; }
after_fp=$(fingerprint "$SRC" public) || { say "failed: cannot re-read the source after the rename"; exit 4; }
if [[ "$after_fp" != "$src_fp" ]]; then
  q "$TARGET" "BEGIN; ALTER SCHEMA $SCHEMA RENAME TO $STAGE; COMMIT" >/dev/null
  say "failed: the source changed during the run; $TARGET.$SCHEMA moved back to staging"
  exit 4
fi
write_fp
say "merged: $(printf '%s' "$src_fp" | grep -c .) table(s), every one verified"
