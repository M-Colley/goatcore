#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Measure the per-process cost of Spock replication: memory (private and
# proportional) and CPU of each WAL sender, apply worker and manager, idle and
# under a write load, on a 3-site full mesh with 4 replicated databases.
#   IMAGE=<postgres-spock image> DOCKER=podman ./spock-process-cost.sh
set -euo pipefail
IMAGE="${IMAGE:?set IMAGE}"; DOCKER="${DOCKER:-docker}"
PFX=spc$$; NET=$PFX-net; PW=measure-pw
SITES=(a b c); DBS=(d1 d2 d3 d4)
q() { "$DOCKER" exec "$PFX-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAXq -c "$3"; }
down() { for s in "${SITES[@]}"; do "$DOCKER" rm -fv "$PFX-$s" >/dev/null 2>&1 || true; done; "$DOCKER" network rm "$NET" >/dev/null 2>&1 || true; }
trap down EXIT
"$DOCKER" network create "$NET" >/dev/null
for s in "${SITES[@]}"; do
  "$DOCKER" run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
done
for s in "${SITES[@]}"; do
  for _ in $(seq 1 90); do "$DOCKER" exec "$PFX-$s" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 2; done
  q "$s" postgres "CREATE ROLE replicator WITH LOGIN SUPERUSER PASSWORD '$PW';"
  "$DOCKER" exec --user root "$PFX-$s" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  for db in "${DBS[@]}"; do
    q "$s" postgres "CREATE DATABASE $db;"
    q "$s" "$db" "CREATE EXTENSION IF NOT EXISTS spock; CREATE TABLE t (id bigint PRIMARY KEY, site text, v text, at timestamptz DEFAULT now());"
    q "$s" "$db" "SELECT spock.node_create('n_$s', 'host=$PFX-$s dbname=$db user=replicator password=$PW');" >/dev/null
    q "$s" "$db" "SELECT spock.repset_add_table('default', 't');" >/dev/null
  done
done
for db in "${DBS[@]}"; do for p in "${SITES[@]}"; do for s in "${SITES[@]}"; do
  [[ $p == "$s" ]] && continue
  q "$s" "$db" "SELECT spock.sub_create(subscription_name := 'sub_${p}_to_${s}', provider_dsn := 'host=$PFX-$p dbname=$db user=replicator password=$PW', replication_sets := ARRAY['default'], synchronize_data := false, forward_origins := ARRAY[]::text[]);" >/dev/null
done; done; done
for _ in $(seq 1 90); do
  n=0; for s in "${SITES[@]}"; do for db in "${DBS[@]}"; do n=$((n + $(q "$s" "$db" "SELECT count(*) FROM spock.sub_show_status() WHERE status='replicating'"))); done; done
  (( n == ${#SITES[@]} * ${#DBS[@]} * (${#SITES[@]} - 1) )) && break; sleep 2
done
echo "subscriptions replicating: $n (want $(( ${#SITES[@]} * ${#DBS[@]} * (${#SITES[@]} - 1) )))"

# Per-process sample on site a: backend type, USS (private), PSS (proportional), cumulative CPU ticks.
sample() {
  "$DOCKER" exec "$PFX-a" bash -c '
    for p in $(ls /proc | grep -E "^[0-9]+$"); do
      c=$(tr "\0" " " < /proc/$p/cmdline 2>/dev/null) || continue
      [[ "$c" == postgres:* ]] || continue
      kind=$(echo "$c" | sed -E "s/^postgres: //; s/ [0-9]+:[0-9]+.*//; s/ \(.*//")
      priv=$(awk "/^Private_(Clean|Dirty):/{s+=\$2} END{print s}" /proc/$p/smaps_rollup 2>/dev/null)
      pss=$(awk "/^Pss:/{print \$2}" /proc/$p/smaps_rollup 2>/dev/null)
      t=$(awk "{print \$14+\$15}" /proc/$p/stat 2>/dev/null)
      echo "$p|$kind|$priv|$pss|$t"
    done'
}
classify() { # map the process title to a class
  awk -F'|' '{k=$2;
    if (k ~ /walsender/) c="walsender";
    else if (k ~ /spock apply/) c="spock-apply";
    else if (k ~ /spock manager/) c="spock-manager";
    else if (k ~ /spock supervisor/) c="spock-supervisor";
    else c="other";
    print $1"|"c"|"$3"|"$4"|"$5}'
}
report() { # report <label> <file-before> <file-after> <seconds>
  echo "== $1"
  awk -F'|' -v secs="$4" 'NR==FNR{t0[$1]=$5; next}
    { n[$2]++; priv[$2]+=$3; pss[$2]+=$4; if ($1 in t0) cpu[$2]+=($5-t0[$1]) }
    END { printf "%-17s %3s %12s %12s %10s\n","class","n","USS_KiB/proc","PSS_KiB/proc","CPU%/proc";
          for (c in n) printf "%-17s %3d %12.0f %12.0f %10.2f\n", c, n[c], priv[c]/n[c], pss[c]/n[c], 100*cpu[c]/n[c]/100/secs }' "$2" "$3" | sort
}
mem_total() { "$DOCKER" exec "$PFX-a" bash -c 'awk "/^Pss:/{s+=\$2} END{print s}" /proc/[0-9]*/smaps_rollup 2>/dev/null'; }

sleep 20
sample | classify > /tmp/$PFX.i0; sleep 60; sample | classify > /tmp/$PFX.i1
report "idle, 60 s (site a: 4 databases x 2 peers)" /tmp/$PFX.i0 /tmp/$PFX.i1 60
echo "site a total PSS of all postgres processes, idle: $(mem_total) KiB"

# Busy: every site writes 4 rows per second per database for 120 s.
# One psql session per site and database, inserting 4 rows a second for 110 s,
# so the load is bounded by time, not by how fast `docker exec` runs.
load() { local s=$1 db
  for db in "${DBS[@]}"; do
    "$DOCKER" exec "$PFX-$s" psql -U postgres -d "$db" -qXc "DO \$\$ DECLARE i int; BEGIN
       FOR i IN 1..440 LOOP
         INSERT INTO t VALUES ((random()*1e15)::bigint, '$s', repeat('x', 200)) ON CONFLICT DO NOTHING;
         COMMIT; PERFORM pg_sleep(0.25);
       END LOOP; END \$\$;" >/dev/null 2>&1 &
  done
  wait; }
for s in "${SITES[@]}"; do load "$s" & done
sleep 10; sample | classify > /tmp/$PFX.b0; sleep 90; sample | classify > /tmp/$PFX.b1
wait
report "busy, 90 s (each site 4 rows/s/db, so a applies 32 rows/s from 2 peers)" /tmp/$PFX.b0 /tmp/$PFX.b1 90
echo "site a total PSS of all postgres processes, busy: $(mem_total) KiB"
rows=$(q a d1 "SELECT count(*) FROM t"); echo "rows in a.d1 after load: $rows"
rm -f /tmp/$PFX.*
