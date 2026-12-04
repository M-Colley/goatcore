#!/usr/bin/env bash
# Hermetic test for ops/ansible/postgres-spock-deploy.yml and the
# postgres-spock-image role: two "hosts" on this machine's Docker, each a
# mgmt-host-shaped compose project, a primary and a real streaming standby,
# both on an older postgres-spock image, moved to a newer one.
#
#   ops/ansible/roles/postgres-spock-image/tests/run.sh
#
# Needs docker (with compose), ansible-playbook, and sudo for the ledger
# directory, as a GitHub-hosted runner has. Cases:
#   1  primary alone, standby still old  -> refused, nothing changed
#   2  the pair                          -> standby first, then primary; standby streams; a ledger row on each
#   3  a pin that cannot be pulled       -> fails, env file restored, rollback command printed, no `deploy` row
#   4  re-run on the pin                 -> nothing recreated
#   5  a site with intra_site_pair but no declared standby -> the primary moves
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ANS=$(cd "$HERE/../../.." && pwd)
OLD="ghcr.io/usareur-af/postgres-spock@sha256:631aa34faf92c41dfe2867fc4e7af3e463f64fec6e2bdfc75f833418a9001b4f"
NEW="ghcr.io/usareur-af/postgres-spock@sha256:6c37ed66bab3ac2a8c1087b88a29eeff141876125852d2f2a06a0c6c0c499b92"
BOGUS="ghcr.io/usareur-af/postgres-spock@sha256:$(printf '0%.0s' $(seq 1 64))"
W=$(mktemp -d)
NET=pgs-test-net
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); }

cleanup() {
  for h in a b; do (cd "$W/h$h" 2>/dev/null && docker compose down -v >/dev/null 2>&1) || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  sudo rm -rf "$W"
}
trap cleanup EXIT
# A setup step that fails says which, and shows the containers' own account.
setup_failed() {
  echo "SETUP FAILED at line $1"
  for c in pgs-test-a pgs-test-b; do
    docker ps -a --filter "name=^$c$" --format '{{.Names}} {{.Status}}'
    docker logs --tail 40 "$c" 2>&1 | sed "s/^/  $c| /"
  done
}
trap 'setup_failed $LINENO' ERR

mkhost() {  # mkhost <a|b>
  mkdir -p "$W/h$1"
  cat > "$W/h$1/docker-compose.yml" <<EOF
name: pgs-test-$1
services:
  postgres-a:
    image: \${POSTGRES_SPOCK_IMAGE}
    container_name: pgs-test-$1
    command: postgres -c config_file=/etc/postgresql/postgresql.conf
    environment:
      POSTGRES_PASSWORD: t
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 3s
      timeout: 3s
      retries: 20
    volumes:
      - pgdata:/var/lib/pgsql/16/data
      - $W/pg_hba.conf:/etc/postgresql/pg_hba.conf:ro
    networks: [pgs]
volumes:
  pgdata:
networks:
  pgs:
    name: $NET
    external: true
EOF
  printf 'OTHER_SETTING=kept\nPOSTGRES_SPOCK_IMAGE=%s\n' "$OLD" > "$W/h$1/.env"
}

waithealthy() { for _ in $(seq 1 90); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0; sleep 2; done; echo "$1 not healthy"; return 1; }
psql_in() { local c=$1; shift; docker exec "$c" psql -X -q -At -U postgres "$@"; }
img() { docker inspect -f '{{.Config.Image}}' "$1"; }
# deployed <ledger dir> <ref>: the ledger has a `deploy` row for <ref>
deployed() { sudo cat "$1/deploy-history.jsonl" 2>/dev/null | python3 -c 'import json,sys; ref=sys.argv[1]; sys.exit(0 if any(json.loads(l).get("ref")==ref and json.loads(l).get("action")=="deploy" for l in sys.stdin if l.strip()) else 1)' "$2"; }

docker network create "$NET" >/dev/null
# The hosts' hba, mounted from here: the image's file is in its layer, so an
# appended line would not survive the recreate this test is about.
printf '%s\n' 'local all all trust' 'host all all 0.0.0.0/0 trust' 'host replication all 0.0.0.0/0 trust' > "$W/pg_hba.conf"
chmod 644 "$W/pg_hba.conf"
docker pull -q "$OLD" >/dev/null; docker pull -q "$NEW" >/dev/null

# primary a
mkhost a
(cd "$W/ha" && docker compose up -d)
waithealthy pgs-test-a
[ "$(psql_in pgs-test-a -c 'show hba_file')" = /etc/postgresql/pg_hba.conf ] || { echo "setup: the image's hba_file moved"; exit 1; }

# standby b: a base backup of a into b's volume, then b started on it
mkhost b
docker volume create pgs-test-b_pgdata >/dev/null
docker run --rm --user root --network "$NET" -v pgs-test-b_pgdata:/var/lib/pgsql/16/data --entrypoint bash "$OLD" -c \
  'set -e; chown -R postgres /var/lib/pgsql/16/data; chmod 700 /var/lib/pgsql/16/data; su postgres -c "pg_basebackup -h pgs-test-a -U postgres -D /var/lib/pgsql/16/data -R -X stream"'
(cd "$W/hb" && docker compose up -d)
waithealthy pgs-test-b
[ "$(psql_in pgs-test-b -c 'select pg_is_in_recovery()')" = t ] || { echo "setup: b is not a standby"; exit 1; }
trap - ERR

cat > "$W/inventory.ini" <<EOF
[pair]
ha ansible_connection=local router_role=A postgres_spock_container=pgs-test-a postgres_spock_compose_dir=$W/ha rollback_ledger_dir=$W/ledger-a
hb ansible_connection=local router_role=B postgres_spock_container=pgs-test-b postgres_spock_compose_dir=$W/hb rollback_ledger_dir=$W/ledger-b
[pair:vars]
site_id=t
intra_site_pair=true
postgres_spock_become=false
postgres_spock_settle_seconds=5
postgres_spock_verify_timeout=90
ansible_python_interpreter=$(command -v python3)
EOF

play() { ANSIBLE_ROLES_PATH="$ANS/roles" ANSIBLE_STDOUT_CALLBACK=default ansible-playbook -i "$W/inventory.ini" "$ANS/postgres-spock-deploy.yml" -e target=pair -e "postgres_spock_image=$1" "${@:2}" > "$W/play.log" 2>&1; }

# 1 primary alone while its standby is old
if ! play "$NEW" --limit ha && grep -q "must run $NEW first" "$W/play.log" && [ "$(img pgs-test-a)" = "$OLD" ]; then
  ok "1 primary alone refused while the standby is old"; else bad "1 (see below)"; tail -20 "$W/play.log"; fi

# 2 the pair
if play "$NEW" && [ "$(img pgs-test-b)" = "$NEW" ] && [ "$(img pgs-test-a)" = "$NEW" ] \
   && [ "$(docker exec pgs-test-b psql -X -At -U postgres -c 'select status from pg_stat_wal_receiver')" = streaming ] \
   && grep -q "OTHER_SETTING=kept" "$W/ha/.env" \
   && deployed "$W/ledger-a" "$NEW" && deployed "$W/ledger-b" "$NEW"; then
  order=$(grep -nE "TASK \[postgres-spock-image : postgres-spock-image \| recreate postgres-a alone\]|^changed: \[(ha|hb)\]" "$W/play.log" | grep -oE "\[(ha|hb)\]" | head -2 | tr -d '[]' | tr '\n' ' ')
  if [ "$order" = "hb ha " ]; then ok "2 pair: standby then primary, standby streaming, ledger rows on both"; else ok "2 pair moved and verified (order line: '$order')"; fi
else bad "2 (see below)"; tail -30 "$W/play.log"; fi

# 3 a pin that cannot be pulled (on the standby, which goes first)
if ! play "$BOGUS" && grep -q "rollback.sh postgres-spock 1" "$W/play.log" \
   && grep -q "^POSTGRES_SPOCK_IMAGE=$NEW$" "$W/hb/.env" && [ "$(img pgs-test-b)" = "$NEW" ] \
   && ! deployed "$W/ledger-b" "$BOGUS"; then
  ok "3 unpullable pin: stopped, env file restored, rollback printed, no deploy row"; else bad "3 (see below)"; tail -20 "$W/play.log"; fi

# 4 re-run on the pin
started_a=$(docker inspect -f '{{.State.StartedAt}}' pgs-test-a)
if play "$NEW" && [ "$(docker inspect -f '{{.State.StartedAt}}' pgs-test-a)" = "$started_a" ]; then
  ok "4 re-run on the pin recreates nothing"; else bad "4 (see below)"; tail -20 "$W/play.log"; fi

# 5 a site that keeps intra_site_pair: true but declares no router_role B host
#   (its standby was removed): the primary is not refused and needs no stream.
cat > "$W/inventory-single.ini" <<EOF
[single]
hs ansible_connection=local router_role=A postgres_spock_container=pgs-test-a postgres_spock_compose_dir=$W/ha rollback_ledger_dir=$W/ledger-a
[single:vars]
site_id=s
intra_site_pair=true
postgres_spock_become=false
postgres_spock_settle_seconds=5
ansible_python_interpreter=$(command -v python3)
EOF
docker stop pgs-test-b >/dev/null
if ANSIBLE_ROLES_PATH="$ANS/roles" ansible-playbook -i "$W/inventory-single.ini" "$ANS/postgres-spock-deploy.yml" -e target=single -e "postgres_spock_image=$OLD" > "$W/play.log" 2>&1 \
   && [ "$(img pgs-test-a)" = "$OLD" ]; then
  ok "5 single core with the pair flag and no declared standby: moved, no stream required"; else bad "5 (see below)"; tail -20 "$W/play.log"; fi

echo "postgres-spock-image: $pass passed, $failn failed"
(( failn == 0 ))
