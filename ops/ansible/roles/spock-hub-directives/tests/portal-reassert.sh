#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# spock-hub-directives.sh re-asserts the portal registry's slots where the
# registry is (ADR 1296): admin_stores_shared_database false, the
# portal_registry database's public schema (no HUB_DIRECTIVES_PORTAL_SCHEMA, as
# before); true, schema portal_registry of goat_admin. A stand-in docker
# answers each psql as a site whose registry is at FAKE_DB / FAKE_SCHEMA and
# records every call. For the old layout the calls equal, one for one, those
# of the script at BASE (default origin/main). A schema that is not a plain
# name is refused before any call. Localhost only. Exit 0 pass, 1 fail.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
SCRIPT="$HERE/../files/spock-hub-directives.sh"
BASE="${BASE:-origin/main}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
mkdir "$work/bin"
cat > "$work/bin/docker" <<'SH'
#!/usr/bin/env bash
# docker exec [-e ...] -u postgres <container> psql ... -d <db> ... -c <sql>
db="" sql=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[$i]}" in
    -d) db="${args[$((i + 1))]}" ;;
    -c) sql="${args[$((i + 1))]}" ;;
  esac
done
printf '%s\t%s\n' "$db" "$sql" >> "$FAKE_LOG"
case "$sql" in
  *server_version_num*) echo "160004|16.4" ;;
  *"to_regprocedure('$FAKE_SCHEMA.portal_slot_reassert()')"*) [[ "$db" == "$FAKE_DB" ]] && echo t || echo f ;;
  *to_regprocedure*portal_slot_reassert*) echo f ;;
  *"$FAKE_SCHEMA.portal_slot_reassert();"*) [[ "$db" == "$FAKE_DB" ]] && echo 3 || exit 1 ;;
  *"$FAKE_SCHEMA.portal_slot_reassert_due"*) [[ "$db" == "$FAKE_DB" ]] && echo 0 || exit 1 ;;
esac
exit 0
SH
chmod +x "$work/bin/docker"
run() { # run <script> <name> <registry db> <registry schema> [env lines...]
  { printf 'HUB_DIRECTIVES_SITE=site_b\nHUB_DIRECTIVES_HUB=site_a\nHUB_DIRECTIVES_DBS=netbird\n'
    printf 'HUB_DIRECTIVES_POSTGRES=postgres-a\nHUB_DIRECTIVES_TEXTFILE=\nHUB_DIRECTIVES_OWNER_REASSERT=true\n'
    printf '%s\n' "${@:5}"; } > "$work/$2.env"
  : > "$work/$2.calls"
  PATH="$work/bin:$PATH" FAKE_LOG="$work/$2.calls" FAKE_DB="$3" FAKE_SCHEMA="$4" \
    HUB_DIRECTIVES_ENV_FILE="$work/$2.env" bash "$1" > "$work/$2.out" 2>&1
  echo $? > "$work/$2.rc"
}
check() { # check <name> <what> <condition...>
  local name="$1" what="$2"; shift 2
  if "$@"; then echo "  ok   $name: $what"; else echo "  FAIL $name: $what"; sed 's/^/       /' "$work/$name.out" "$work/$name.calls"; fail=1; fi
}
called() { grep -qF "$(printf '%s\t%s' "$2" "$3")" "$work/$1.calls"; }

# admin_stores_shared_database false: as the role renders it, and as before.
if git -C "$REPO" show "$BASE:ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh" > "$work/base.sh"; then
  run "$work/base.sh" base portal_registry public "HUB_DIRECTIVES_PORTAL_DB=portal_registry"
else
  echo "  SETUP cannot read the script at $BASE"; exit 2
fi
run "$SCRIPT" old portal_registry public "HUB_DIRECTIVES_PORTAL_DB=portal_registry" "HUB_DIRECTIVES_PORTAL_SCHEMA=public"
run "$SCRIPT" old-unset portal_registry public "HUB_DIRECTIVES_PORTAL_DB=portal_registry"
check old "re-asserts in the portal_registry database's public schema" \
  called old portal_registry "SELECT public.portal_slot_reassert();"
check old "says how many slots it re-asserted" grep -q "portal slots re-asserted: 3" "$work/old.out"
check old "exits 0" grep -qx 0 "$work/old.rc"
check old "the same calls as $BASE, schema named or not" \
  bash -c 'cmp -s "$1" "$2" && cmp -s "$1" "$3"' _ "$work/base.calls" "$work/old.calls" "$work/old-unset.calls"

# admin_stores_shared_database true.
run "$SCRIPT" shared goat_admin portal_registry "HUB_DIRECTIVES_PORTAL_DB=goat_admin" "HUB_DIRECTIVES_PORTAL_SCHEMA=portal_registry"
check shared "re-asserts in goat_admin's portal_registry schema" \
  called shared goat_admin "SELECT portal_registry.portal_slot_reassert();"
check shared "counts the queue there" \
  called shared goat_admin "SELECT count(*) FROM portal_registry.portal_slot_reassert_due;"
check shared "says how many slots it re-asserted" grep -q "portal slots re-asserted: 3" "$work/shared.out"
check shared "nothing in the old database" bash -c '! cut -f1 "$1" | grep -qx portal_registry' _ "$work/shared.calls"

# A schema that is not a plain name: refused, nothing called.
run "$SCRIPT" bad goat_admin portal_registry "HUB_DIRECTIVES_PORTAL_DB=goat_admin" "HUB_DIRECTIVES_PORTAL_SCHEMA=Portal_Registry"
check bad "exits 1 before any psql" bash -c 'grep -qx 1 "$1" && ! test -s "$2"' _ "$work/bad.rc" "$work/bad.calls"
exit "$fail"
