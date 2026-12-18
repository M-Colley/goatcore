#!/usr/bin/env bash
# Hermetic test for ops/ansible/postgres-spock-deploy.yml (postgres-spock-plan,
# then postgres-spock-image in two waves): two "hosts" on this machine's Docker,
# each a mgmt-host-shaped compose project, a primary and a real streaming
# standby, moved between two postgres-spock digests whose limits differ:
#   LOW  max_worker_processes 16, max_replication_slots 10, max_wal_senders 10
#   HIGH max_worker_processes 48, max_replication_slots 32, max_wal_senders 32
#
#   ops/ansible/roles/postgres-spock-image/tests/run.sh
#
# Needs docker (with compose), ansible-playbook, and sudo for the ledger
# directory, as a GitHub-hosted runner has. Cases:
#   0  a host short of disk for its slot WAL cap -> refused, nothing moved, no ledger row
#   1  a raise limited to the primary   -> refused before any ledger row
#   2  a raise, the pair                 -> standby first; limits 48 on both; streaming; deploy rows
#   3  a pin that cannot be pulled       -> refused in the plan, nothing moved
#   4  a re-run on the pin               -> nothing recreated
#   5  a lower, the pair                 -> primary first; the standby streams, its replay not paused
#   6  a limit set in postgresql.auto.conf on the primary -> the primary fails verification
#   7  the standby's replay paused       -> the standby fails verification
#   7b the pair's max_connections set in auto.conf on both sides, as postgres-streaming-replication
#      does -> a lower and a raise both pass verification, max_connections kept
#   8  the new image never reports healthy -> the env file restored, postgres-a back up, healthy, on the old image
#   9  router_role says the reverse of Postgres, a lower recorded as a rollback -> the real primary first; rollback rows
#  10  a site with one host and the pair flag -> moves alone, no stream required
#  11  a pin on another PostgreSQL major (pgEdge's 18 base) -> refused in the plan, nothing moved
#  12  a pin that pulls but whose environment cannot be read -> the plan fails, nothing moved
#  12b the first pull of a pin on another major fails, a later one would succeed -> the plan
#      fails at that first pull, its major is never skipped, nothing moved
#  13  tasks/postgres-major-agrees.yml, which mgmt-host.yml and site-bootstrap.yml run before
#      their .env render: postgres_major against the pin's PG_MAJOR and the running server's
#      major, both directions refused; agreement, and a stopped server on the new major, pass;
#      an unpullable pin fails; both plays import it before the render
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ANS=$(cd "$HERE/../../.." && pwd)
LOW="ghcr.io/usareur-af/postgres-spock@sha256:631aa34faf92c41dfe2867fc4e7af3e463f64fec6e2bdfc75f833418a9001b4f"
HIGH="ghcr.io/usareur-af/postgres-spock@sha256:6c37ed66bab3ac2a8c1087b88a29eeff141876125852d2f2a06a0c6c0c499b92"
BOGUS="ghcr.io/usareur-af/postgres-spock@sha256:$(printf '0%.0s' $(seq 1 64))"
# PostgreSQL 18 (pgEdge's minimal 18.7 base, which sets PG_MAJOR=18): another major.
OTHER_MAJOR="ghcr.io/pgedge/pgedge-postgres@sha256:0084071c1be4617dc07df3080ea25e4a9b9c89b665ceb81a1bcbe17ca4238713"
W=$(mktemp -d)
NET=pgs-test-net
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); tail -40 "$W/play.log" | sed 's/^/      /'; }

cleanup() {
  for h in a b; do (cd "$W/h$h" 2>/dev/null && docker compose down -v >/dev/null 2>&1) || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  sudo rm -rf "$W"
}
trap cleanup EXIT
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
      # Case 8: a host whose .env names PGS_TEST_BREAK_IMAGE reports unhealthy
      # while it runs that image, so a move to it fails after the recreate.
      RUNNING_IMAGE: \${POSTGRES_SPOCK_IMAGE}
      BREAK_IMAGE: \${PGS_TEST_BREAK_IMAGE:-none}
    healthcheck:
      test: ["CMD-SHELL", "test \"\$\$RUNNING_IMAGE\" != \"\$\$BREAK_IMAGE\" && pg_isready -U postgres"]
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
  printf 'OTHER_SETTING=kept\nPOSTGRES_SPOCK_IMAGE=%s\n' "$LOW" > "$W/h$1/.env"
}

# waithealthy <container>: wait until it reports healthy, then until postgres accepts
# TCP connections. On a new data directory the image's entrypoint runs a temporary
# server that listens on the Unix socket only and then stops, so the healthcheck, which
# asks over the socket, can pass before the real server is up; TCP answers only on the
# real server.
waithealthy() {
  for _ in $(seq 1 90); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] \
      && docker exec "$1" pg_isready -q -h 127.0.0.1 -p 5432 -U postgres 2>/dev/null && return 0
    sleep 2
  done
  echo "$1 not healthy, or not accepting TCP connections"; return 1
}
psql_in() { local c=$1; shift; docker exec "$c" psql -X -q -At -U postgres "$@"; }
img() { docker inspect -f '{{.Config.Image}}' "$1"; }
started() { docker inspect -f '{{.State.StartedAt}}' "$1"; }
workers() { psql_in "$1" -c 'show max_worker_processes'; }
# newest <ledger dir>: the newest row's "action ref"
newest() { sudo tail -n 1 "$1/deploy-history.jsonl" 2>/dev/null | python3 -c 'import json,sys; t=sys.stdin.read().strip(); r=json.loads(t) if t else {}; print(r.get("action",""), r.get("ref","")) if r else None'; }
# deployed <ledger dir> <ref>: a `deploy` row for <ref>
deployed() { sudo cat "$1/deploy-history.jsonl" 2>/dev/null | python3 -c 'import json,sys; ref=sys.argv[1]; sys.exit(0 if any(json.loads(l).get("ref")==ref and json.loads(l).get("action")=="deploy" for l in sys.stdin if l.strip()) else 1)' "$2"; }

docker network create "$NET" >/dev/null
# The hosts' hba, mounted from here: the image's file is in its layer, so an
# appended line would not survive the recreate this test is about.
printf '%s\n' 'local all all trust' 'host all all 0.0.0.0/0 trust' 'host replication all 0.0.0.0/0 trust' > "$W/pg_hba.conf"
chmod 644 "$W/pg_hba.conf"
docker pull -q "$LOW" >/dev/null; docker pull -q "$HIGH" >/dev/null

mkhost a
(cd "$W/ha" && docker compose up -d)
waithealthy pgs-test-a
[ "$(psql_in pgs-test-a -c 'show hba_file')" = /etc/postgresql/pg_hba.conf ] || { echo "setup: the image's hba_file moved"; exit 1; }

mkhost b
docker volume create pgs-test-b_pgdata >/dev/null
docker run --rm --user root --network "$NET" -v pgs-test-b_pgdata:/var/lib/pgsql/16/data --entrypoint bash "$LOW" -c \
  'set -e; chown -R postgres /var/lib/pgsql/16/data; chmod 700 /var/lib/pgsql/16/data; su postgres -c "pg_basebackup -h pgs-test-a -U postgres -D /var/lib/pgsql/16/data -R -X stream"'
(cd "$W/hb" && docker compose up -d)
waithealthy pgs-test-b
[ "$(psql_in pgs-test-b -c 'select pg_is_in_recovery()')" = t ] || { echo "setup: b is not a standby"; exit 1; }
[ "$(workers pgs-test-a)" = 16 ] || { echo "setup: LOW does not read 16 workers"; exit 1; }
trap - ERR

inventory() {  # inventory <file> <router_role of a> <router_role of b>
  cat > "$1" <<EOF
[pair]
ha ansible_connection=local router_role=$2 postgres_spock_container=pgs-test-a postgres_spock_compose_dir=$W/ha rollback_ledger_dir=$W/ledger-a
hb ansible_connection=local router_role=$3 postgres_spock_container=pgs-test-b postgres_spock_compose_dir=$W/hb rollback_ledger_dir=$W/ledger-b
[pair:vars]
site_id=t
intra_site_pair=true
postgres_spock_become=false
postgres_spock_settle_seconds=3
postgres_spock_verify_timeout=60
ansible_python_interpreter=$(command -v python3)
EOF
}
inventory "$W/inventory.ini" A B
inventory "$W/inventory-swapped.ini" B A

play() { local inv=$1 pin=$2; shift 2; ANSIBLE_ROLES_PATH="$ANS/roles" ANSIBLE_STDOUT_CALLBACK=default ansible-playbook -i "$inv" "$ANS/postgres-spock-deploy.yml" -e target=pair -e "postgres_spock_image=$pin" "$@" > "$W/play.log" 2>&1; }
I="$W/inventory.ini"
# failed_at <task name fragment>: the play log shows that task failing
failed_at() { awk -v t="$1" '/^TASK \[/ { on = index($0, t) > 0 } on && /^fatal:/ { f = 1 } END { exit !f }' "$W/play.log"; }

# 0 a host without the disk its slot WAL cap needs (the floor set beyond any disk)
if ! play "$I" "$HIGH" -e postgres_spock_min_free_gib=1000000 && grep -q "GiB free under PGDATA" "$W/play.log" \
   && [ "$(img pgs-test-a)" = "$LOW" ] && [ "$(img pgs-test-b)" = "$LOW" ] \
   && [ -z "$(newest "$W/ledger-a")" ] && [ -z "$(newest "$W/ledger-b")" ]; then
  ok "0 a host short of disk for its slot WAL cap is refused, nothing moved, no ledger row"; else bad "0"; tail -20 "$W/play.log"; fi

# 1 a raise limited to the primary, while its standby is on LOW
if ! play "$I" "$HIGH" --limit ha && grep -q "must be on the pin first" "$W/play.log" \
   && [ "$(img pgs-test-a)" = "$LOW" ] && [ -z "$(newest "$W/ledger-a")" ]; then
  ok "1 a raise limited to the primary is refused, before any ledger row"; else bad "1"; fi

# 2 a raise: the standby first
if play "$I" "$HIGH" && [ "$(img pgs-test-b)" = "$HIGH" ] && [ "$(img pgs-test-a)" = "$HIGH" ] \
   && [[ "$(started pgs-test-b)" < "$(started pgs-test-a)" ]] \
   && [ "$(workers pgs-test-a)" = 48 ] && [ "$(workers pgs-test-b)" = 48 ] \
   && [ "$(psql_in pgs-test-b -c 'select status from pg_stat_wal_receiver')" = streaming ] \
   && grep -q "OTHER_SETTING=kept" "$W/ha/.env" \
   && deployed "$W/ledger-a" "$HIGH" && deployed "$W/ledger-b" "$HIGH"; then
  ok "2 a raise moves the standby first; both read 48 workers; streaming; deploy rows"; else bad "2"; fi

# 3 a pin that cannot be pulled
if ! play "$I" "$BOGUS" && grep -q "cannot pull" "$W/play.log" \
   && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(img pgs-test-b)" = "$HIGH" ] \
   && grep -q "^POSTGRES_SPOCK_IMAGE=$HIGH$" "$W/hb/.env" && ! deployed "$W/ledger-b" "$BOGUS"; then
  ok "3 an unpullable pin is refused in the plan; nothing moved"; else bad "3"; fi

# 11 a pin on another PostgreSQL major
if ! play "$I" "$OTHER_MAJOR" && grep -q "An image move keeps the major" "$W/play.log" \
   && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(img pgs-test-b)" = "$HIGH" ] \
   && grep -q "^POSTGRES_SPOCK_IMAGE=$HIGH$" "$W/hb/.env" && ! deployed "$W/ledger-a" "$OTHER_MAJOR"; then
  ok "11 a pin on another PostgreSQL major is refused in the plan; nothing moved"; else bad "11"; fi

# 12 a pin that pulls but whose environment cannot be read (a docker on PATH
#    that fails `image inspect` for LOW): the plan fails, it does not skip its guard
mkdir -p "$W/shim"
printf '%s\n' '#!/bin/sh' \
  "if [ \"\$1\" = image ] && [ \"\$2\" = inspect ]; then for a; do [ \"\$a\" = '$LOW' ] && exit 1; done; fi" \
  "exec $(command -v docker) \"\$@\"" > "$W/shim/docker"
chmod +x "$W/shim/docker"
if ! PATH="$W/shim:$PATH" play "$I" "$LOW" && failed_at "the pin's PostgreSQL major" \
   && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(img pgs-test-b)" = "$HIGH" ] && ! deployed "$W/ledger-a" "$LOW"; then
  ok "12 a pulled pin whose environment cannot be read fails the plan; nothing moved"; else bad "12"; fi

# 12b the first `docker pull` of OTHER_MAJOR fails, later ones succeed: the plan stops at
#     that first pull and never reads the pin's config without checking its major
mkdir -p "$W/shim-pull"
printf '%s\n' '#!/bin/sh' \
  "if [ \"\$1\" = pull ] && [ ! -e '$W/shim-pull/once' ]; then for a; do [ \"\$a\" = '$OTHER_MAJOR' ] && { : > '$W/shim-pull/once'; exit 1; }; done; fi" \
  "exec $(command -v docker) \"\$@\"" > "$W/shim-pull/docker"
chmod +x "$W/shim-pull/docker"
if ! PATH="$W/shim-pull:$PATH" play "$I" "$OTHER_MAJOR" && [ -e "$W/shim-pull/once" ] \
   && failed_at "the pin can be pulled here before its major is read" \
   && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(img pgs-test-b)" = "$HIGH" ] && ! deployed "$W/ledger-a" "$OTHER_MAJOR"; then
  ok "12b a first pull that fails stops the plan before the major check could skip; nothing moved"; else bad "12b"; fi

# 13 the plays' check (pgs-test-a runs HIGH, PostgreSQL 16, here)
printf '%s\n' '- hosts: localhost' '  connection: local' '  gather_facts: false' '  tasks:' \
  "    - ansible.builtin.import_tasks: $ANS/tasks/postgres-major-agrees.yml" > "$W/agrees.yml"
agrees() {  # agrees <postgres_major> <pin> [container]
  ANSIBLE_STDOUT_CALLBACK=default ansible-playbook -i localhost, "$W/agrees.yml" \
    -e "ansible_python_interpreter=$(command -v python3)" -e "postgres_major=$1" -e "pgm_image=$2" \
    -e "pgm_container=${3:-pgs-test-a}" > "$W/play.log" 2>&1
}
if ! agrees 18 "$HIGH" && grep -q "They must agree" "$W/play.log" \
   && ! agrees 16 "$OTHER_MAJOR" && grep -q "is PostgreSQL 18" "$W/play.log" \
   && ! agrees 18 "$OTHER_MAJOR" && grep -q "runs PostgreSQL 16" "$W/play.log"; then
  ok "13a postgres_major against a pin on 16, a pin on 18, and a running 16 server: each refused"; else bad "13a"; fi
if agrees 16 "$HIGH" && agrees 18 "$OTHER_MAJOR" pgs-test-none; then
  ok "13b agreement passes; so does the first start on 18 with postgres-a stopped"; else bad "13b"; fi
if ! agrees 16 "$BOGUS" && failed_at "read the pin's PostgreSQL major" && ! grep -q "They must agree" "$W/play.log"; then
  ok "13c an unpullable pin fails the check; it never skips"; else bad "13c"; fi
# before <play> <the .env render's task name>: the play imports the check before it
before() { python3 -c 'import sys; s = open(sys.argv[1]).read(); i = s.find("tasks/postgres-major-agrees.yml"); sys.exit(0 if 0 <= i < s.find(sys.argv[2]) else 1)' "$1" "$2"; }
if before "$ANS/mgmt-host.yml" "- name: Render this play's .env keys" \
   && before "$ANS/site-bootstrap.yml" "- name: render minimal .env for postgres-spock-only"; then
  ok "13d mgmt-host.yml and site-bootstrap.yml run the check before their .env render"; else bad "13d"; fi
mkdir -p "$W/shim-ps"
printf '%s\n' '#!/bin/sh' "[ \"\$1\" = ps ] && exit 1" "exec $(command -v docker) \"\$@\"" > "$W/shim-ps/docker"
chmod +x "$W/shim-ps/docker"
if ! PATH="$W/shim-ps:$PATH" agrees 16 "$HIGH" && failed_at "read the pin's PostgreSQL major" && ! grep -q "They must agree" "$W/play.log"; then
  ok "13e a docker that cannot list its containers fails the check"; else bad "13e"; fi

# 4 a re-run on the pin
sa=$(started pgs-test-a); sb=$(started pgs-test-b)
if play "$I" "$HIGH" && [ "$(started pgs-test-a)" = "$sa" ] && [ "$(started pgs-test-b)" = "$sb" ]; then
  ok "4 a re-run on the pin recreates nothing"; else bad "4"; fi

# 5 a lower: the primary first
if play "$I" "$LOW" && [ "$(img pgs-test-a)" = "$LOW" ] && [ "$(img pgs-test-b)" = "$LOW" ] \
   && [[ "$(started pgs-test-a)" < "$(started pgs-test-b)" ]] \
   && [ "$(workers pgs-test-b)" = 16 ] \
   && [ "$(psql_in pgs-test-b -c 'select status from pg_stat_wal_receiver')" = streaming ] \
   && [ "$(psql_in pgs-test-b -c 'select pg_is_wal_replay_paused()')" = f ]; then
  ok "5 a lower moves the primary first; the standby streams, its replay not paused"; else bad "5"; fi

# 6 a limit set in postgresql.auto.conf on the primary
psql_in pgs-test-a -c 'alter system set max_worker_processes = 40' >/dev/null
if ! play "$I" "$HIGH" && grep -q "set in postgresql.auto.conf" "$W/play.log" \
   && [ "$(newest "$W/ledger-a" | cut -d' ' -f1)" = pending ]; then
  ok "6 an auto.conf override on the primary fails its verification; its row stays pending"; else bad "6"; fi
psql_in pgs-test-a -c 'alter system reset max_worker_processes' >/dev/null
docker restart pgs-test-a >/dev/null; waithealthy pgs-test-a

# 7 the standby's replay paused
psql_in pgs-test-b -c 'select pg_wal_replay_pause()' >/dev/null
if ! play "$I" "$HIGH" -e postgres_spock_verify_timeout=10 && grep -q "replay is paused" "$W/play.log"; then
  ok "7 a paused standby replay fails verification"; else bad "7"; fi
psql_in pgs-test-b -c 'select pg_wal_replay_resume()' >/dev/null

# 7b max_connections in auto.conf on both sides, as postgres-streaming-replication
#    sets it: the standby's written into its data directory (raised first), the
#    primary's by ALTER SYSTEM. Not the image's to check: a lower and a raise pass.
docker exec pgs-test-b sh -c "echo \"max_connections = '400'\" >> /var/lib/pgsql/16/data/postgresql.auto.conf"
docker restart pgs-test-b >/dev/null; waithealthy pgs-test-b
psql_in pgs-test-a -c 'alter system set max_connections = 400' >/dev/null
docker restart pgs-test-a >/dev/null; waithealthy pgs-test-a
if play "$I" "$LOW" && [ "$(img pgs-test-a)" = "$LOW" ] && [ "$(img pgs-test-b)" = "$LOW" ] \
   && [ "$(psql_in pgs-test-a -c 'show max_connections')" = 400 ] && [ "$(psql_in pgs-test-b -c 'show max_connections')" = 400 ] \
   && play "$I" "$HIGH" && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(img pgs-test-b)" = "$HIGH" ] \
   && [ "$(workers pgs-test-a)" = 48 ]; then
  ok "7b max_connections from auto.conf on both sides (the pair role's) passes a lower and a raise"; else bad "7b"; fi

# 8 the new image never reports healthy on the primary: the rescue path
echo "PGS_TEST_BREAK_IMAGE=$LOW" >> "$W/ha/.env"
if ! play "$I" "$LOW" -e postgres_spock_healthy_timeout=20 && grep -q "back up and healthy on $HIGH" "$W/play.log" \
   && [ "$(img pgs-test-a)" = "$HIGH" ] && [ "$(docker inspect -f '{{.State.Health.Status}}' pgs-test-a)" = healthy ] \
   && grep -q "^POSTGRES_SPOCK_IMAGE=$HIGH$" "$W/ha/.env" && [ "$(img pgs-test-b)" = "$HIGH" ]; then
  ok "8 a failed start restores the env file and brings postgres-a back, healthy, on the old image"; else bad "8"; fi
sed -i '/^PGS_TEST_BREAK_IMAGE=/d' "$W/ha/.env"

# 9 router_role says the reverse of Postgres; a lower recorded as a rollback
if play "$W/inventory-swapped.ini" "$LOW" -e rollback_row_action=rollback \
   && [ "$(img pgs-test-a)" = "$LOW" ] && [ "$(img pgs-test-b)" = "$LOW" ] \
   && [[ "$(started pgs-test-a)" < "$(started pgs-test-b)" ]] \
   && [ "$(newest "$W/ledger-a")" = "rollback $LOW" ] && [ "$(newest "$W/ledger-b")" = "rollback $LOW" ]; then
  ok "9 the order follows pg_is_in_recovery(), not router_role; rollback rows"; else bad "9"; fi

# 10 a site that keeps intra_site_pair but has one host
cat > "$W/inventory-single.ini" <<EOF
[pair]
hs ansible_connection=local router_role=A postgres_spock_container=pgs-test-a postgres_spock_compose_dir=$W/ha rollback_ledger_dir=$W/ledger-a
[pair:vars]
site_id=s
intra_site_pair=true
postgres_spock_become=false
postgres_spock_settle_seconds=3
postgres_spock_verify_timeout=60
ansible_python_interpreter=$(command -v python3)
EOF
docker stop pgs-test-b >/dev/null
if play "$W/inventory-single.ini" "$HIGH" && [ "$(img pgs-test-a)" = "$HIGH" ]; then
  ok "10 a single core with the pair flag moves alone, no stream required"; else bad "10"; fi

echo "postgres-spock-deploy: $pass passed, $failn failed"
(( failn == 0 ))
