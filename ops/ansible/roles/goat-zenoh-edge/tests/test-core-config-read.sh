#!/usr/bin/env bash
# test-core-config-read.sh — the edge's ingress storage inspection and key storage
# comparison read the core configuration the core router will run with once
# restarted. The goat-zenoh role mounts it as one file and writes it by rename, so a
# running router keeps the file it started with; when a run owes the core its restart
# to phase 12's joint restart (#2558), the new receive stores are only in the host
# file, and a check that read the container's view refused a correct peering
# ("Missing exact scopes: from/<partner>/**").
#
# Runs tests/core-config-read.yml on localhost with a stand-in docker whose `inspect`
# prints the router's arguments and mounts and whose `exec ... cat` prints the
# container's view (the configuration before the new partner's store):
#   - the config bind-mounted as one file, host file with the partner's store, the
#     container's view without: both checks pass, reading the host file, no docker exec;
#   - the config under a bind-mounted directory: the host file under the mount's source;
#   - no bind mount covers the path: read inside the container (docker exec ... cat);
#   - the host file without the partner's store: the inspection still refuses;
#   - the host file unreadable: the refusal names the host file and the read's error;
#   - the mounts cannot be read: both checks refuse, naming docker inspect's error, and
#     never read the container's view (it can be stale, and here it holds the store).
#
# Usage:  ops/ansible/roles/goat-zenoh-edge/tests/test-core-config-read.sh
# Exit:   0 = pass (or SKIP when ansible-playbook or python3 is missing); 1 = fail.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
for tool in ansible-playbook python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "goat-zenoh-edge test-core-config-read: SKIP ($tool not on PATH)"
    exit 0
  fi
done

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

mkdir -p "$T/bin" "$T/host/etc/zagros-zenoh" "$T/host/srv/core" "$T/host/core-dir"
cat > "$T/bin/docker" <<'STUB'
#!/usr/bin/env bash
# A stand-in docker: `inspect` prints the router's arguments ($DOCKER_ARGS) or mounts
# ($DOCKER_MOUNTS); `exec <c> cat <path>` prints the running container's view.
echo "docker $*" >> "$DOCKER_LOG"
case "$1" in
  inspect) case "$*" in
      *.Mounts*) [ -z "${MOUNTS_FAIL:-}" ] || { echo "Error response from daemon: inspect refused" >&2; exit 1; }; cat "$DOCKER_MOUNTS" ;;
      *) cat "$DOCKER_ARGS" ;; esac ;;
  exec) [ "$3" = cat ] && cat "$CONTAINER_VIEW" ;;
  *) exit 1 ;;
esac
STUB
chmod +x "$T/bin/docker"

# config <file> <store key_expr>...: a core configuration with these storages.
config() {
  local f=$1; shift
  {
    echo '// a core configuration (comments, as the role renders it)'
    echo '{ plugins: { storage_manager: { storages: {'
    local i=0 k; for k in "$@"; do i=$((i + 1)); echo "  \"s$i\": { key_expr: \"$k\", volume: { id: \"memory\" } },"; done
    echo '} } } }'
  } > "$f"
}
OLD="$T/view.json5"; config "$OLD" "fabric/**" "keys/set1/**"
FILE_MOUNT='[{"Type":"bind","Source":"'"$T"'/host/etc/zagros-zenoh/config.json5","Destination":"/etc/zenoh/config.json5","RW":false},{"Type":"volume","Source":"/var/lib/docker/volumes/x/_data","Destination":"/var/lib/zenoh"}]'
DIR_MOUNT='[{"Type":"bind","Source":"'"$T"'/host/srv","Destination":"/srv","RW":false},{"Type":"bind","Source":"'"$T"'/host/core-dir","Destination":"/srv/core","RW":false}]'
NO_MOUNT='[{"Type":"volume","Source":"/var/lib/docker/volumes/x/_data","Destination":"/var/lib/zenoh"}]'

LOG="$T/play.log"
play() { # <args json> <mounts json> [extra ansible-playbook arguments]
  printf '%s' "$1" > "$T/args"; printf '%s' "$2" > "$T/mounts"; shift 2
  : > "$T/docker.log"
  MOUNTS_FAIL="${MOUNTS_FAIL:-}" PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" DOCKER_ARGS="$T/args" DOCKER_MOUNTS="$T/mounts" CONTAINER_VIEW="$OLD" \
  ANSIBLE_FILTER_PLUGINS="$HERE/../../../filter_plugins" \
  ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=0 ANSIBLE_LOCALHOST_WARNING=0 ANSIBLE_INVENTORY_UNPARSED_WARNING=0 \
    ansible-playbook -i localhost, "$HERE/core-config-read.yml" \
    -e _edge_core_found=true -e _edge_core_container=xab-core -e _edge_core_host= \
    -e '{"goat_zenoh_edge_ingress_key_exprs": ["from/xab/**"], "goat_zenoh_edge_key_bundle_key_exprs": ["keys/set1/**"]}' \
    "$@" > "$LOG" 2>&1
}
execd() { grep -q '^docker exec' "$T/docker.log"; }

echo "goat-zenoh-edge test-core-config-read"

config "$T/host/etc/zagros-zenoh/config.json5" "fabric/**" "keys/set1/**" "from/xab/**"
if play '["-c","/etc/zenoh/config.json5"]' "$FILE_MOUNT" && ! execd \
   && grep -q 'PASS: every key storage on the core' "$LOG"; then
  pass "config mounted as one file, restart owed: both checks read the host file and pass"
else
  fail "file mount: the checks did not pass on the host file (docker: $(tr '\n' ';' < "$T/docker.log"))"; tail -25 "$LOG"
fi

config "$T/host/srv/core/zenoh.json5" "fabric/**"   # under /srv only: not what the router reads
config "$T/host/core-dir/zenoh.json5" "fabric/**" "from/xab/**"
if play '["--config=/srv/core/zenoh.json5"]' "$DIR_MOUNT" && ! execd; then
  pass "config under a bind-mounted directory: the host file under the deepest mount's source"
else
  fail "directory mount: $(tr '\n' ';' < "$T/docker.log")"; tail -25 "$LOG"
fi

config "$OLD" "fabric/**" "keys/set1/**" "from/xab/**"
if play '[]' "$NO_MOUNT" && execd; then
  pass "no bind mount covers the path: read inside the container"
else
  fail "no mount: $(tr '\n' ';' < "$T/docker.log")"; tail -25 "$LOG"
fi
config "$OLD" "fabric/**" "keys/set1/**"

config "$T/host/etc/zagros-zenoh/config.json5" "fabric/**" "keys/set1/**"
if ! play '["-c","/etc/zenoh/config.json5"]' "$FILE_MOUNT" && grep -q 'Missing exact scopes: from/xab/\*\*' "$LOG"; then
  pass "host file without the partner's receive store: the inspection still refuses"
else
  fail "a missing store on the host passed"; tail -25 "$LOG"
fi

rm -f "$T/host/etc/zagros-zenoh/config.json5"
if ! play '["-c","/etc/zenoh/config.json5"]' "$FILE_MOUNT" \
   && grep -qF "could not read the host file $T/host/etc/zagros-zenoh/config.json5" "$LOG" && grep -q 'No such file' "$LOG"; then
  pass "host file unreadable: the refusal names the host file and the read's error"
else
  fail "unreadable host file"; tail -25 "$LOG"
fi

# The mounts cannot be read: a bind mount may cover the path, so the container's view
# may be stale. Here it holds the store the host file lacks; reading it would pass.
config "$T/host/etc/zagros-zenoh/config.json5" "fabric/**" "keys/set1/**"
config "$OLD" "fabric/**" "keys/set1/**" "from/xab/**"
if ! MOUNTS_FAIL=1 play '["-c","/etc/zenoh/config.json5"]' "$FILE_MOUNT" && ! execd \
   && grep -q 'could not read the mounts of xab-core on localhost: docker inspect exited 1 (Error response from daemon: inspect refused)' "$LOG"; then
  pass "mounts unreadable: the check refuses, naming docker inspect's error, and reads no container view"
else
  fail "mounts unreadable: the check did not refuse, or read the container (docker: $(tr '\n' ';' < "$T/docker.log"))"; tail -25 "$LOG"
fi
if ! MOUNTS_FAIL=1 play '["-c","/etc/zenoh/config.json5"]' "$FILE_MOUNT" -e goat_zenoh_edge_ingress_scope_check=false && ! execd \
   && grep -q 'could not read the mounts of xab-core' "$LOG" && grep -q 'SKIP, by decision: goat_zenoh_edge_ingress_scope_check is false' "$LOG"; then
  pass "mounts unreadable: the key storage comparison refuses on its own too"
else
  fail "mounts unreadable, key check alone (docker: $(tr '\n' ';' < "$T/docker.log"))"; tail -25 "$LOG"
fi
config "$OLD" "fabric/**" "keys/set1/**"

[ "$FAILS" = 0 ] || { echo "goat-zenoh-edge test-core-config-read: $FAILS failed"; exit 1; }
echo "goat-zenoh-edge test-core-config-read: ok"
