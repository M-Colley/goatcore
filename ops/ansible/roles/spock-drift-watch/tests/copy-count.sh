#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# spock-drift-watch.sh reports each peer's unfinished table copies on every
# run that has peers, so SpockTableCopyStuck can fire; with fewer than two
# peers it writes its heartbeat and exits 0. A stand-in psql answers by the
# statement it is given; nothing else runs. Needs jq and python3.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DW="$HERE/../files/spock-drift-watch.sh"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/bin"
cat > "$W/bin/psql" <<'PSQL'
#!/usr/bin/env bash
sql="${*: -1}"
case "$sql" in
  *local_sync_status*has_table_privilege*) echo readable ;;
  *"FROM spock.local_sync_status"*) echo 2 ;;
  *"rolsuper"*) echo f ;;
  *"COPY public"*) printf '1\tx\n' ;;
  *) echo absent ;;
esac
PSQL
chmod +x "$W/bin/psql"
fails=0
run() {  # run <peers json>
  printf '%s\n' "SPOCK_DRIFT_SITE=zagros" "SPOCK_DRIFT_TEXTFILE=$W/out.prom" "SPOCK_DRIFT_PEERS='$1'" \
    "SPOCK_DRIFT_TABLES='[{\"db\":\"netbird\",\"table\":\"peers\"}]'" "PW=p" > "$W/env"
  rm -f "$W/out.prom"
  PATH="$W/bin:$PATH" SPOCK_DRIFT_ENV_FILE="$W/env" bash "$DW" >/dev/null 2>&1
}
two='[{"name":"zagros-a","host":"h1","port":5432,"dbname":"netbird","user":"u","password_env":"PW"},{"name":"zagros-b","host":"h2","port":5432,"dbname":"netbird","user":"u","password_env":"PW"}]'
if run "$two" && [[ "$(grep -c '^spock_table_sync_pending_tables{site="zagros",peer="zagros-[ab]",db="netbird"} 2$' "$W/out.prom")" == 2 ]]; then
  echo "ok   two peers: each peer's unfinished copies are reported"
else echo "FAIL two peers: no copy count"; cat "$W/out.prom" 2>/dev/null | grep -v '^#' | head; fails=$((fails+1)); fi
one='[{"name":"zagros-a","host":"h1","port":5432,"dbname":"netbird","user":"u","password_env":"PW"}]'
if run "$one" && grep -q '^spock_ace_drift_watch_last_run_seconds{site="zagros"}' "$W/out.prom"; then
  echo "ok   one peer: heartbeat written, exit 0"
else echo "FAIL one peer: no heartbeat or a failed run"; fails=$((fails+1)); fi
[[ "$fails" == 0 ]] && echo "[drift-watch copy-count] PASS" || { echo "[drift-watch copy-count] FAIL ($fails)"; exit 1; }
