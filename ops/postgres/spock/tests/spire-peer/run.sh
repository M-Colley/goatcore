#!/usr/bin/env bash
# The image names uid 1000 (spire-server) so that peer authentication on the
# Unix socket can map it to the spire role, and only to that role.
# Usage: run.sh <image>
set -euo pipefail
image="${1:?usage: run.sh <image>}"
name="spire-peer-$$"
dir="$(mktemp -d)"
trap 'docker rm -fv "$name" >/dev/null 2>&1 || true; rm -rf "$dir"' EXIT

printf 'local all postgres peer\nlocal all spire peer map=spire\n' > "$dir/pg_hba.conf"
printf 'spire spire-server spire\n' > "$dir/pg_ident.conf"
chmod 0755 "$dir"; chmod 0644 "$dir"/*

fails=0
check() { # check <description> <expected> <actual>
  if [ "$2" = "$3" ]; then echo "PASS: $1"; else echo "FAIL: $1: want '$2', got '$3'"; fails=$((fails + 1)); fi
}

check "uid 1000 is spire-server, own group, no home, no shell" \
  'spire-server:x:1000:61000::/nonexistent:/usr/sbin/nologin' \
  "$(docker run --rm --entrypoint getent "$image" passwd 1000)"
check "gid 61000 is spire-server's own group with no members" \
  'spire-server:x:61000:' \
  "$(docker run --rm --entrypoint getent "$image" group 61000)"
check "postgres keeps its own group" \
  'postgres:x:1000:' \
  "$(docker run --rm --entrypoint getent "$image" group 1000)"

docker run -d --name "$name" -e POSTGRES_PASSWORD=spire-peer -v "$dir:/probe:ro" "$image" \
  postgres -c config_file=/etc/postgresql/postgresql.conf \
  -c hba_file=/probe/pg_hba.conf -c ident_file=/probe/pg_ident.conf >/dev/null
for _ in $(seq 1 90); do
  docker exec -u postgres "$name" pg_isready -q -h 127.0.0.1 -p 5432 2>/dev/null && break
  sleep 1
done
docker exec -u postgres "$name" pg_isready -q -h 127.0.0.1 -p 5432 \
  || { docker logs "$name" 2>&1 | tail -n 20; echo "spire-peer: the server did not start"; exit 1; }
docker exec -u postgres "$name" psql -h /var/run/postgresql -AtqXc 'CREATE ROLE spire LOGIN' >/dev/null

as() { # as <uid> <role>: the role current_user reports, or "refused"
  docker exec -u "$1:$1" "$name" psql -h /var/run/postgresql -U "$2" -d postgres -AtqXc 'SELECT current_user' 2>/dev/null \
    || echo refused
}
check "uid 1000 signs in as spire by peer" spire "$(as 1000 spire)"
check "uid 1000 cannot sign in as postgres" refused "$(as 1000 postgres)"
check "another uid cannot sign in as spire" refused "$(as 1001 spire)"
check "no process in the container runs as uid 1000" 0 \
  "$(docker exec "$name" sh -c 'n=0; for s in /proc/[0-9]*/status; do awk "/^Uid:/ {exit (\$2 == 1000 ? 0 : 1)}" "$s" 2>/dev/null && n=$((n + 1)); done; echo $n')"

if [ "$fails" -ne 0 ]; then echo "spire-peer: $fails FAIL"; exit 1; fi
echo "spire-peer: PASS"
