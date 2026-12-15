#!/usr/bin/env bash
# goat-edr-sensor on the running kernel, as root: two cgroups with SPIFFE IDs
# (one made before the sensor starts, one after, so both the start-up scan and
# the cgroup watcher are exercised), then an exec, a watched-file open, a TCP
# connect and a TCP accept inside them. Passes when each record carries the
# SPIFFE ID of the cgroup it ran in.
#
#   sudo SENSOR=<goat-edr-sensor binary> EBPF_OBJECT=<goat-edr-sensor-ebpf object> tests/live.sh
#
# Needs: root, cgroup v2 on /sys/fs/cgroup, bpffs on /sys/fs/bpf, kernel BTF,
# python3. Leaves nothing behind: the cgroups, the pinned SPIFFE map and the
# work directory are removed on exit.
set -euo pipefail

: "${SENSOR:?set SENSOR to the goat-edr-sensor binary}"
: "${EBPF_OBJECT:?set EBPF_OBJECT to the built kernel half}"
[ "$(id -u)" = 0 ] || { echo "live.sh: run as root" >&2; exit 2; }

CG=/sys/fs/cgroup
A=goat-edr-live-a
B=goat-edr-live-b
ID_A=spiffe://zagros.example/live-a
ID_B=spiffe://zagros.example/live-b
PORT=48123
W="$(mktemp -d)"
pid=""

cleanup() {
  [ -n "$pid" ] && kill "$pid" 2>/dev/null && wait "$pid" 2>/dev/null
  for c in "$A" "$B"; do
    if [ -d "$CG/$c" ]; then
      while read -r p; do echo "$p" > "$CG/cgroup.procs" 2>/dev/null || true; done < "$CG/$c/cgroup.procs"
      rmdir "$CG/$c" 2>/dev/null || true
    fi
  done
  rm -f /sys/fs/bpf/goat/SPIFFE_BY_CGROUP
  rmdir /sys/fs/bpf/goat 2>/dev/null || true
  rm -rf "$W"
}
trap cleanup EXIT

mkdir -p "$W/watched"
echo secret > "$W/watched/goatnet.toml"
cat > "$W/spiffe-map.json" <<J
{"entries": [{"cgroup": "$A", "spiffe_id": "$ID_A"}, {"cgroup": "$B", "spiffe_id": "$ID_B"}]}
J
cat > "$W/config.json" <<J
{"ebpf_object": "$EBPF_OBJECT", "output": "$W/records.jsonl", "metrics_dir": "$W/metrics",
 "spiffe_map": "$W/spiffe-map.json", "watched_paths": ["$W/watched"]}
J
mkdir -p "$W/metrics"

mkdir "$CG/$A"
"$SENSOR" run --config "$W/config.json" 2> "$W/sensor.err" &
pid=$!
for _ in $(seq 1 100); do
  grep -q 'attached on kernel' "$W/sensor.err" && break
  kill -0 "$pid" 2>/dev/null || { cat "$W/sensor.err" >&2; exit 1; }
  sleep 0.1
done
grep -q 'attached on kernel' "$W/sensor.err" || { echo "live.sh: the sensor did not attach in 10 s" >&2; cat "$W/sensor.err" >&2; exit 1; }
mkdir "$CG/$B"
sleep 1   # the watcher reads cgroup changes at least once a second

# B listens and accepts; A execs cat on the watched file and connects to B.
sh -c "echo \$\$ > $CG/$B/cgroup.procs; exec python3 -c '
import socket
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind((\"127.0.0.1\", $PORT)); s.listen(1); s.settimeout(10)
c, _ = s.accept(); c.close()
'" &
listener=$!
sleep 0.5
sh -c "echo \$\$ > $CG/$A/cgroup.procs; exec cat $W/watched/goatnet.toml" > /dev/null
sh -c "echo \$\$ > $CG/$A/cgroup.procs; exec python3 -c '
import socket; socket.create_connection((\"127.0.0.1\", $PORT), 5).close()
'"
wait "$listener"
sleep 2   # one poll interval for the last records

kill "$pid"; wait "$pid" 2>/dev/null || true; pid=""

python3 - "$W/records.jsonl" "$ID_A" "$ID_B" "$PORT" "$W/watched/goatnet.toml" <<'PY'
import json, sys
path, id_a, id_b, port, watched = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
recs = [json.loads(l) for l in open(path) if l.strip()]
def find(pred):
    return next((r for r in recs if pred(r)), None)
checks = [
    ("exec of cat in A carries A's id",
     find(lambda r: r["kind"] == "exec" and r.get("exe", "").endswith("/cat") and r.get("spiffe_id") == id_a)),
    ("open of the watched file in A carries A's id",
     find(lambda r: r["kind"] == "open" and r.get("path") == watched and r.get("spiffe_id") == id_a)),
    ("connect from A carries A's id and the remote port",
     find(lambda r: r["kind"] == "connect" and r.get("remote", {}).get("port") == port and r.get("spiffe_id") == id_a)),
    ("accept in B (made after start) carries B's id",
     find(lambda r: r["kind"] == "accept" and r.get("local", {}).get("port") == port and r.get("spiffe_id") == id_b)),
    ("exit in A carries A's id",
     find(lambda r: r["kind"] == "exit" and r.get("spiffe_id") == id_a)),
]
bad = 0
for name, r in checks:
    print(("ok   " if r else "FAIL ") + name)
    bad += r is None
tagged = [r for r in recs if r.get("cgroup_id") and r.get("spiffe_id") in (id_a, id_b)]
print(f"records {len(recs)}; tagged in A or B {len(tagged)}")
if bad:
    for r in recs:
        if r.get("spiffe_id") or r.get("kind") in ("connect", "accept", "open"):
            print("  ", json.dumps(r))
sys.exit(1 if bad else 0)
PY
echo "metrics:"; cat "$W"/metrics/*.prom 2>/dev/null | grep -v '^#' | head -20
