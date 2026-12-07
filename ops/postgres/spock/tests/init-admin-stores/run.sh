#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# A host's first boot and the admin stores (ADR 1296): init/01-databases.sql
# and init/01b-admin-store-databases.sh run by the postgres entrypoint on an
# empty PGDATA, in a throwaway postgres:16 container (00 and 02 need the
# image's config and the spock extension, which these two do not). Checks:
#   - born with admin_stores_shared_database false (GOAT_ADMIN_STORES_SHARED
#     unset, or false): the
#     three stores' own databases and goat_admin, which PUBLIC may not connect to;
#   - born with the flag true: goat_admin, and none of the three;
#   - any other value: the first boot fails.
#   DOCKER=podman to use Podman.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
INIT="$HERE/../../init"
DOCKER="${DOCKER:-docker}"
IMAGE="${IMAGE:-postgres:16}"
PFX=init-admin-stores-$$
WORK=$(mktemp -d)
cp "$INIT/01-databases.sql" "$INIT/01b-admin-store-databases.sh" "$WORK/"
chmod 0755 "$WORK"; chmod 0644 "$WORK"/*  # read by the container's postgres user
fail=0
cleanup() { for c in "$PFX-unset" "$PFX-false" "$PFX-true" "$PFX-bad"; do "$DOCKER" rm -f "$c" >/dev/null 2>&1; done; rm -rf "$WORK"; }
trap cleanup EXIT
check() { if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi; }
boot() { # boot <name> [env]: start a container, wait until it serves or exits
  local c="$PFX-$1"; shift
  "$DOCKER" run -d --name "$c" -e POSTGRES_PASSWORD=x "$@" -v "$WORK:/docker-entrypoint-initdb.d:ro" "$IMAGE" >/dev/null || return 1
  for _ in $(seq 120); do
    if [[ "$("$DOCKER" inspect -f '{{.State.Status}}' "$c" 2>/dev/null)" == exited ]]; then
      "$DOCKER" logs "$c" 2>&1 | tail -5 | sed 's/^/      /' >&2; return 1
    fi
    # Ready on TCP only after init has finished and the server restarted.
    "$DOCKER" exec "$c" pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null && return 0
    sleep 1
  done
  echo "      $c not ready after 120 s" >&2
  return 1
}
dbs() { "$DOCKER" exec "$PFX-$1" psql -U postgres -tAXc "SELECT string_agg(datname, ',' ORDER BY datname) FROM pg_database WHERE datname IN ('goat_admin', 'portal_registry', 'id_console_onboard', 'id_console_orgs')"; }
public_connect() { "$DOCKER" exec "$PFX-$1" psql -U postgres -tAXc "SELECT has_database_privilege('public', 'goat_admin', 'CONNECT')::text"; }

OLD="goat_admin,id_console_onboard,id_console_orgs,portal_registry"
echo "born with the flag unset (every goatnet before ADR 1296)"
if boot unset; then check "the three stores' own databases and goat_admin" "$OLD" "$(dbs unset)"; else echo "  FAIL did not start"; fail=1; fi
check "PUBLIC may not connect to goat_admin" "false" "$(public_connect unset)"
echo "born with the flag false"
if boot false -e GOAT_ADMIN_STORES_SHARED=false; then check "the same" "$OLD" "$(dbs false)"; else echo "  FAIL did not start"; fail=1; fi
echo "born with the flag true (a new goatnet)"
if boot true -e GOAT_ADMIN_STORES_SHARED=true; then check "goat_admin only" "goat_admin" "$(dbs true)"; else echo "  FAIL did not start"; fail=1; fi
check "PUBLIC may not connect to goat_admin" "false" "$(public_connect true)"
echo "any other value"
if boot bad -e GOAT_ADMIN_STORES_SHARED=yes; then echo "  FAIL a first boot with GOAT_ADMIN_STORES_SHARED=yes served"; fail=1
else check "the first boot fails, naming the value" "yes" "$("$DOCKER" logs "$PFX-bad" 2>&1 | grep -q "GOAT_ADMIN_STORES_SHARED is 'yes'" && echo yes)"; fi

if [[ $fail -ne 0 ]]; then echo FAIL; exit 1; fi
echo PASS
