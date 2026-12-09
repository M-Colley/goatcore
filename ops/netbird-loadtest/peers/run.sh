#!/usr/bin/env bash
# ops/netbird-loadtest/peers/run.sh — the peer side of one NetBird load-test run.
#
# N NetBird clients, each in its own network namespace on a bridge NATed out
# of this host, each its own `netbird service run` (a systemd unit, so its log
# goes to the size-capped journal) with its own state directory and daemon
# socket, kernel WireGuard. Every namespace's uplink is shaped with tc (the
# production failure was offers saturating client uplinks). The run has three
# phases: warm (all peers up, no churn), churn (seeded random down/up, roam to
# a new address, daemon restart), quiet (no churn). A sampler records each
# peer's state every SAMPLE_S seconds. When the run ends, /state on
# PEERS_ADDR:8099/<run id>/state says done, which ends the stack side.
#
# Usage: run.sh --stack-addr <ip> --peers-addr <ip> --out <dir>
#          [--peers 50] [--rosenpass off|on|permissive] [--pq-mlkem off|on|strict] [--uplink 2mbit]
#          [--warm-s 300] [--churn-s 900] [--quiet-s 300] [--churn-every-s 10]
#          [--seed 1] [--sample-s 30] [--client-version X.Y.Z] [--mixed-client-version X.Y.Z] [--run-id run]
#          [--journal-every-s 600]
# --mixed-client-version runs every even-numbered peer on that version instead, without the
# ML-KEM flags (a client before 0.85.0 has none), so a mixed run measures old and new together.
# The clients' journal is exported from a cursor every --journal-every-s seconds during the
# run, so the summary covers the whole run however long it is: the host's journal is capped,
# and on a run of hours it rotates out the first hours before the run ends.
# Exit:  0 run completed (whatever the metrics show) · 1 harness failure · 2 usage
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
STACK_ADDR="" PEERS_ADDR="" OUT="" N=50 RP=off PQ=off UPLINK=2mbit WARM_S=300 CHURN_S=900 QUIET_S=300
CHURN_EVERY_S=10 SEED=1 SAMPLE_S=30 VER="" MIXED="" KEY_PORT=8099 RUN_ID=run JOURNAL_EVERY_S=600
while [ $# -gt 0 ]; do
  case "$1" in
    --stack-addr) STACK_ADDR="$2"; shift 2 ;;
    --peers-addr) PEERS_ADDR="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --peers) N="$2"; shift 2 ;;
    --rosenpass) RP="$2"; shift 2 ;;
    --pq-mlkem) PQ="$2"; shift 2 ;;
    --uplink) UPLINK="$2"; shift 2 ;;
    --warm-s) WARM_S="$2"; shift 2 ;;
    --churn-s) CHURN_S="$2"; shift 2 ;;
    --quiet-s) QUIET_S="$2"; shift 2 ;;
    --churn-every-s) CHURN_EVERY_S="$2"; shift 2 ;;
    --seed) SEED="$2"; shift 2 ;;
    --sample-s) SAMPLE_S="$2"; shift 2 ;;
    --client-version) VER="$2"; shift 2 ;;
    --mixed-client-version) MIXED="$2"; shift 2 ;;
    --run-id) RUN_ID="$2"; shift 2 ;;
    --journal-every-s) JOURNAL_EVERY_S="$2"; shift 2 ;;
    *) sed -n '/^# Usage/,/^# Exit/p' "$0" >&2; exit 2 ;;
  esac
done
[ -n "$STACK_ADDR" ] && [ -n "$PEERS_ADDR" ] && [ -n "$OUT" ] || { echo "run.sh: --stack-addr, --peers-addr and --out are required" >&2; exit 2; }
case "$RP" in off|on|permissive) ;; *) echo "run.sh: --rosenpass off|on|permissive" >&2; exit 2 ;; esac
case "$PQ" in off|on|strict) ;; *) echo "run.sh: --pq-mlkem off|on|strict" >&2; exit 2 ;; esac
# ML-KEM turns Rosenpass off in the client, so a run asking for both measures neither.
[ "$PQ" = off ] || [ "$RP" = off ] || { echo "run.sh: --pq-mlkem and --rosenpass cannot both be on" >&2; exit 2; }
# shellcheck source=../pins.sh
. "$here/../pins.sh"
[ -n "$VER" ] || VER="$NB_CLIENT_VERSION"
# NetBird 0.85.0 is the first release with the ML-KEM flags.
if [ "$PQ" != off ] && [ "$(printf '%s\n%s\n' 0.85.0 "$VER" | sort -V | head -1)" != 0.85.0 ]; then
  echo "run.sh: --pq-mlkem needs a client from 0.85.0, not $VER" >&2; exit 2
fi
mkdir -p "$OUT"
peer_ver() { if [ -n "$MIXED" ] && [ $(( $1 % 2 )) -eq 0 ]; then echo "$MIXED"; else echo "$VER"; fi; }
peer_nb() { echo "/opt/nb/$(peer_ver "$1")/netbird"; }
SRV=/srv/pqc RUNS=/run/pqc
serve="$(mktemp -d)"
# The clients' journal, one gzipped chunk per export, under the run's own directory
# (an hours-long run's journal is hundreds of MB; /tmp is small); teardown removes it.
jdir="$(mktemp -d "$OUT/.journal.XXXXXX")"
mkdir -p "$serve/$RUN_ID"
step() { echo "peers: $(date -u +%FT%TZ) $*"; }
setstate() { echo "$1" > "$serve/$RUN_ID/state"; }
ns_addr() { echo "10.200.$(( $1 / 200 + ${2:-0} )).$(( $1 % 200 + 10 ))"; }  # <peer> [roam generation]

teardown() {
  torn=1
  step "teardown"
  [ -n "${sampler_pid:-}" ] && kill "$sampler_pid" 2>/dev/null || true
  [ -n "${journal_pid:-}" ] && kill "$journal_pid" 2>/dev/null || true
  for i in $(seq 1 "$N"); do sudo -n systemctl stop "pqc-nb-$i" 2>/dev/null || true; done
  for i in $(seq 1 "$N"); do sudo -n ip netns del "pqc$i" 2>/dev/null || true; sudo -n ip link del "pqcv$i" 2>/dev/null || true; done
  sudo -n iptables -t nat -D POSTROUTING -s 10.200.0.0/16 ! -o pqcbr0 -j MASQUERADE 2>/dev/null || true
  sudo -n ip link del pqcbr0 2>/dev/null || true
  sudo -n rm -rf "$SRV" "$RUNS"
  [ -n "${serve_pid:-}" ] && { sleep 30; kill "$serve_pid" 2>/dev/null || true; }
  rm -rf "$serve" "$jdir"
}
fail() { step "FAILED: $*"; setstate "failed: $*"; teardown; exit 1; }
trap 'fail "interrupted"' INT TERM
# Any other exit before the end (a failed command under set -e) still removes
# what this run started on the host.
on_exit() {
  local rc=$?
  [ "$rc" -eq 0 ] || [ -n "${torn:-}" ] || { step "FAILED: exit $rc"; setstate "failed: exit $rc"; teardown; }
}
trap on_exit EXIT

setstate "starting"
python3 -m http.server "$KEY_PORT" --bind "$PEERS_ADDR" --directory "$serve" > /dev/null 2>&1 &
serve_pid=$!

fetch_client() {  # <version>
  # The tarball is checked against client-sha256.txt before anything is
  # extracted, on every run, so a cached binary is always the verified one.
  local v="$1" asset sumline dl
  asset="netbird_${v}_linux_amd64.tar.gz"
  sumline="$(grep -E "^[0-9a-f]{64}  ${asset//./\\.}\$" "$here/../client-sha256.txt" || true)"
  [ -n "$sumline" ] || fail "no sha256 for $asset in client-sha256.txt"
  sudo -n mkdir -p "/opt/nb/$v"
  if ! (cd "/opt/nb/$v" && echo "$sumline" | sha256sum -c --status > /dev/null 2>&1); then
    dl="$(mktemp)"
    curl -sSfL -o "$dl" "https://github.com/netbirdio/netbird/releases/download/v$v/$asset" || { rm -f "$dl"; fail "download of $asset"; }
    sudo -n install -m 0644 "$dl" "/opt/nb/$v/$asset"; rm -f "$dl"
    (cd "/opt/nb/$v" && echo "$sumline" | sha256sum -c --status) || { sudo -n rm -f "/opt/nb/$v/$asset"; fail "sha256 mismatch for $asset"; }
  fi
  sudo -n tar xzf "/opt/nb/$v/$asset" -C "/opt/nb/$v" netbird || fail "extract of $asset"
  "/opt/nb/$v/netbird" version | grep -qx "$v" || fail "netbird binary is not $v"
}
step "client $VER${MIXED:+, even peers $MIXED}"
fetch_client "$VER"
[ -z "$MIXED" ] || fetch_client "$MIXED"
sudo -n modprobe wireguard
sudo -n sysctl -qw net.ipv4.ip_forward=1 fs.inotify.max_user_instances=4096 fs.inotify.max_user_watches=1048576

step "setup key from the stack host"
key=""
for _ in $(seq 1 120); do key="$(curl -sf -m 3 "http://$STACK_ADDR:$KEY_PORT/$RUN_ID/setup-key" || true)"; [ -n "$key" ] && break; sleep 5; done
[ -n "$key" ] || fail "no setup key from $STACK_ADDR:$KEY_PORT in 10 min"
sudo -n mkdir -p "$SRV" "$RUNS"; sudo -n chmod 700 "$RUNS"
echo "$key" | sudo -n tee "$RUNS/setup-key" > /dev/null; sudo -n chmod 600 "$RUNS/setup-key"
curl -s -m 5 -o /dev/null -w '%{http_code}' "http://$STACK_ADDR:8080/" > /dev/null || fail "management $STACK_ADDR:8080 unreachable"

step "bridge and $N namespaces, uplink $UPLINK each"
sudo -n ip link add pqcbr0 type bridge
sudo -n ip addr add 10.200.0.1/16 dev pqcbr0
sudo -n ip link set pqcbr0 up
sudo -n iptables -t nat -A POSTROUTING -s 10.200.0.0/16 ! -o pqcbr0 -j MASQUERADE
for i in $(seq 1 "$N"); do
  sudo -n ip netns add "pqc$i"
  sudo -n ip link add "pqcv$i" type veth peer name "pqcp$i"
  sudo -n ip link set "pqcv$i" master pqcbr0 up
  sudo -n ip link set "pqcp$i" netns "pqc$i"
  sudo -n ip -n "pqc$i" link set lo up
  sudo -n ip -n "pqc$i" addr add "$(ns_addr "$i")/16" dev "pqcp$i"
  sudo -n ip -n "pqc$i" link set "pqcp$i" up
  sudo -n ip -n "pqc$i" route add default via 10.200.0.1
  sudo -n ip netns exec "pqc$i" tc qdisc replace dev "pqcp$i" root tbf rate "$UPLINK" burst 64kb latency 500ms
  sudo -n mkdir -p "$SRV/nb$i/lib" "$SRV/nb$i/log"
done

up_flags=(--disable-dns)
case "$RP" in on) up_flags+=(--enable-rosenpass) ;; permissive) up_flags+=(--enable-rosenpass --rosenpass-permissive) ;; esac
old_flags=("${up_flags[@]}")
case "$PQ" in on) up_flags+=(--enable-pq-mlkem) ;; strict) up_flags+=(--enable-pq-mlkem --pq-mlkem-strict) ;; esac
nb_up() {  # <peer>
  local f=("${up_flags[@]}")
  [ "$(peer_ver "$1")" = "$VER" ] || f=("${old_flags[@]}")
  sudo -n timeout 180 "$(peer_nb "$1")" up --daemon-addr "unix://$RUNS/nb$1.sock" -m "http://$STACK_ADDR:8080" \
    --setup-key-file "$RUNS/setup-key" -n "pqc-peer-$1" "${f[@]}" > /dev/null 2>&1
}
# journal_export: what the clients logged since the last export, as the next chunk.
# journalctl keeps its place in the cursor file, which journal_start sets at the
# journal's last entry before the first daemon starts (journalctl refuses --since
# with --cursor-file).
journal_start() { sudo -n journalctl --cursor-file "$jdir/cursor" -n 1 -o cat --no-pager > /dev/null; }
journal_export() {
  sudo -n journalctl --cursor-file "$jdir/cursor" -u 'pqc-nb-*' -q -o short-unix --no-pager 2>/dev/null \
    | gzip > "$jdir/j-$(date +%s.%N).txt.gz" || true
}
# The exporter stops only between exports, so no chunk is cut short and the last
# export after the run starts where it left off.
journal_exporter() {
  local s=""
  trap '[ -z "$s" ] || kill "$s" 2>/dev/null; exit 0' TERM
  while :; do
    sleep "$JOURNAL_EVERY_S" & s=$!
    wait "$s"; s=""
    journal_export
  done
}
start_daemon() {  # <peer>
  sudo -n systemd-run --quiet --unit "pqc-nb-$1" --collect \
    -p "NetworkNamespacePath=/run/netns/pqc$1" \
    -p "BindPaths=$SRV/nb$1/lib:/var/lib/netbird" -p "BindPaths=$SRV/nb$1/log:/var/log/netbird" \
    -p LimitNOFILE=65536 \
    "$(peer_nb "$1")" service run --daemon-addr "unix://$RUNS/nb$1.sock" --log-file console --log-level info
}

{
  echo "client_version	$VER"
  [ -z "$MIXED" ] || echo "mixed_client_version	$MIXED (even-numbered peers)"
  echo "peers	$N"
  echo "rosenpass	$RP"
  echo "pq_mlkem	$PQ"
  echo "uplink	$UPLINK"
  echo "phases_s	warm=$WARM_S churn=$CHURN_S quiet=$QUIET_S"
  echo "churn_every_s	$CHURN_EVERY_S"
  echo "seed	$SEED"
  echo "sample_s	$SAMPLE_S"
} > "$OUT/peers-config.tsv"

step "start $N daemons and bring each up"
echo -e "t\tpeer\tevent" > "$OUT/events.tsv"
journal_start
t0=$(date +%s); echo "$t0" > "$OUT/t0"
journal_exporter &
journal_pid=$!
for i in $(seq 1 "$N"); do
  sudo -n ln -sfn "$(peer_nb "$i")" "$RUNS/nb$i.bin"  # the sampler's client for this peer
  start_daemon "$i"
  for _ in $(seq 1 50); do [ -S "$RUNS/nb$i.sock" ] && break; sleep 0.1; done
  echo -e "$(date +%s)\t$i\tup" >> "$OUT/events.tsv"
  nb_up "$i" &
  sleep 0.5
done
setstate "running"

bash "$here/sample.sh" "$OUT" "$N" "$SAMPLE_S" "$RUNS/nb{}.bin" "$RUNS" &
sampler_pid=$!

step "warm ${WARM_S}s"
sleep "$WARM_S"
echo "$(date +%s)" > "$OUT/t_churn"
step "churn ${CHURN_S}s, one event every ${CHURN_EVERY_S}s, seed $SEED"
RANDOM="$SEED"
gen=()
end=$(( $(date +%s) + CHURN_S ))
while [ "$(date +%s)" -lt "$end" ]; do
  i=$(( RANDOM % N + 1 )); a=$(( RANDOM % 3 ))
  case "$a" in
    0) echo -e "$(date +%s)\t$i\tdown-up" >> "$OUT/events.tsv"
       ( sudo -n "$(peer_nb "$i")" down --daemon-addr "unix://$RUNS/nb$i.sock" > /dev/null 2>&1; sleep $(( 5 + RANDOM % 25 )); nb_up "$i" ) & ;;
    1) g=$(( ${gen[$i]:-0} + 1 )); gen[$i]=$g
       echo -e "$(date +%s)\t$i\troam" >> "$OUT/events.tsv"
       sudo -n ip -n "pqc$i" addr flush dev "pqcp$i"
       sudo -n ip -n "pqc$i" addr add "$(ns_addr "$i" $(( g % 20 * 3 )))/16" dev "pqcp$i"
       sudo -n ip -n "pqc$i" route replace default via 10.200.0.1 ;;
    2) echo -e "$(date +%s)\t$i\trestart" >> "$OUT/events.tsv"
       # A daemon that exited on its own leaves no unit (--collect): record it
       # and start it again, so one exit does not end the run.
       if ! sudo -n systemctl restart "pqc-nb-$i" 2>/dev/null; then
         echo -e "$(date +%s)\t$i\tdaemon-gone" >> "$OUT/events.tsv"
         start_daemon "$i"
         for _ in $(seq 1 50); do [ -S "$RUNS/nb$i.sock" ] && break; sleep 0.1; done
         nb_up "$i" &
       fi ;;
  esac
  sleep "$CHURN_EVERY_S"
done
echo "$(date +%s)" > "$OUT/t_quiet"
step "quiet ${QUIET_S}s"
sleep "$QUIET_S"
echo "$(date +%s)" > "$OUT/t_end"
kill "$sampler_pid" 2>/dev/null || true; wait "$sampler_pid" 2>/dev/null || true; sampler_pid=""

step "journal summary"
kill "$journal_pid" 2>/dev/null || true; wait "$journal_pid" 2>/dev/null || true; journal_pid=""
journal_export
for c in "$jdir"/j-*.txt.gz; do gzip -dc "$c"; done > "$jdir/j.txt"
# Signal offers and answers per 10 s, as the clients sent them and as they
# received them. Clients log sends at info before 0.85 and at debug from it;
# they log receipts at info in both, so the received columns cover every version.
awk 'BEGIN{OFS="\t"; print "t","offers","answers","received_offers","received_answers"}
     /sending offer with serial/{o[int($1/10)*10]++; k[int($1/10)*10]=1}
     /sending answer with serial/{a[int($1/10)*10]++; k[int($1/10)*10]=1}
     /received offer, running version/{ro[int($1/10)*10]++; k[int($1/10)*10]=1}
     /received answer, running version/{ra[int($1/10)*10]++; k[int($1/10)*10]=1}
     END{for (t in k) print t, o[t]+0, a[t]+0, ro[t]+0, ra[t]+0}' "$jdir/j.txt" | sort -n > "$OUT/signal-messages.tsv"
{
  echo -e "pattern\tlines"
  for p in rosenpass "WARN.*pqkem" "rekey failed" "sending offer" "sending answer" "received offer" "received answer" "OnRemoteOffer" "context deadline exceeded" "ICE" "connection timeout" "failed to send" "ResourceExhausted" "peer outbound channel full" "message larger than max" "rekey attempt timed out" "panic:" "Main process exited"; do
    echo -e "$p\t$(grep -ci -- "$p" "$jdir/j.txt" || true)"
  done
  echo -e "all\t$(wc -l < "$jdir/j.txt")"
} > "$OUT/journal-counts.tsv"
sudo -n journalctl --since "@$t0" -u pqc-nb-1 -o short-iso --no-pager 2>/dev/null | tail -500 > "$OUT/peer-1-journal.txt" || true
rm -f "$jdir/j.txt"
setstate "done"
teardown
step "done"
