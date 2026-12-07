#!/usr/bin/env bash
# test-mounted-files.sh — with goat_zenoh_edge_install_certs off, the edge container
# mounts the peering's files by path, and phase 8 replaces them by rename, so a
# running container keeps reading the files it started with. The role restarts the
# edge once when a mounted file is newer than the container's start and its bytes
# differ from what the running container holds, and never otherwise.
#
# Runs tests/mounted-files.yml (tasks/mounted-files-restart.yml) on localhost with a
# stand-in docker whose `inspect` prints the start time the test sets, and the
# container's view of its files (/proc/<pid>/root) as a folder the test keeps
# (_zem_view_root, given as an extra var, outranks the role's own):
#   - mounted files older than the start: no restart;
#   - one mounted file replaced after the start: one restart, naming the file;
#   - one written again after the start with the same bytes: no restart;
#   - several replaced: still one restart;
#   - install mode (the role installs and restarts the files itself): no restart and
#     no docker call from this task file;
#   - no container (docker inspect fails): no restart and no failure;
# and that tasks/main.yml includes the task file after `edge | up` and before the
# handlers are flushed.
#
# Usage:  ops/ansible/roles/goat-zenoh-edge/tests/test-mounted-files.sh
# Exit:   0 = pass (or SKIP when ansible-playbook or python3 is missing); 1 = fail.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
for tool in ansible-playbook python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "goat-zenoh-edge test-mounted-files: SKIP ($tool not on PATH)"
    exit 0
  fi
done

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

mkdir -p "$T/bin" "$T/pki"
cat > "$T/bin/docker" <<'STUB'
#!/usr/bin/env bash
# A stand-in docker: `inspect` prints the start time in $DOCKER_STARTED, or fails as
# docker does for a container that does not exist.
echo "docker $*" >> "$DOCKER_LOG"
case "$1" in
  inspect)
    [ -s "$DOCKER_STARTED" ] || { echo "Error: No such container" >&2; exit 1; }
    case "$*" in *State.Pid*) echo 4242 ;; *) cat "$DOCKER_STARTED" ;; esac ;;
  *) exit 1 ;;
esac
STUB
chmod +x "$T/bin/docker"

# The edge's mounted files, as phase 8 leaves them.
for f in partner-ca.pem our-ca.pem peering-outward.pem peering-outward-key.pem peering-inward.pem peering-inward-key.pem; do
  echo "$f" > "$T/pki/$f"
done
# set_mtime <file> <seconds from now>
set_mtime() { python3 -c 'import os, sys, time; t = time.time() + int(sys.argv[2]); os.utime(sys.argv[1], (t, t))' "$1" "$2"; }
# started <seconds from now>: the container's start time, as docker prints it.
started() {
  python3 -c 'import datetime, sys, time; t = time.time() + int(sys.argv[1]); print(datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z")' "$1" > "$T/started"
}
# replace <file>: a new file renamed over it, as phase 8 replaces a leaf.
replace() { echo "new $1" > "$T/pki/.new"; mv "$T/pki/.new" "$T/pki/$1"; }
# all_old: every file older than the start, and the container's view of each (what it
# read at its start) the same bytes.
all_old() {
  local f
  rm -rf "$T/view"; mkdir -p "$T/view$T/pki"
  for f in "$T"/pki/*.pem; do set_mtime "$f" -3600; cp -p "$f" "$T/view$f"; done
}
# rewrite <file>: the same bytes written again by a new file renamed over it, as
# `install` places a partner's unchanged CA.
rewrite() { cp "$T/pki/$1" "$T/pki/.new"; mv "$T/pki/.new" "$T/pki/$1"; }

LOG="$T/play.log"; RESTARTS="$T/restarts"
play() { # extra ansible-playbook arguments
  : > "$RESTARTS"; : > "$T/docker.log"
  PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" DOCKER_STARTED="$T/started" \
  ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=0 ANSIBLE_LOCALHOST_WARNING=0 ANSIBLE_INVENTORY_UNPARSED_WARNING=0 \
    ansible-playbook -i localhost, "$HERE/mounted-files.yml" \
    -e goat_zenoh_edge_partner_id=xab -e goat_zenoh_edge_stack=goat-zenoh-edge-xab \
    -e goat_zenoh_edge_install_certs=false -e goat_zenoh_edge_trust_mode=fragment \
    -e "goat_zenoh_edge_partner_ca_path=$T/pki/partner-ca.pem" -e "goat_zenoh_edge_our_ca_path=$T/pki/our-ca.pem" \
    -e "goat_zenoh_edge_outward_cert=$T/pki/peering-outward.pem" -e "goat_zenoh_edge_outward_key=$T/pki/peering-outward-key.pem" \
    -e "goat_zenoh_edge_inward_cert=$T/pki/peering-inward.pem" -e "goat_zenoh_edge_inward_key=$T/pki/peering-inward-key.pem" \
    -e "_zem_view_root=$T/view" -e "restart_log=$RESTARTS" "$@" > "$LOG" 2>&1
}
restarts() { wc -l < "$RESTARTS" | tr -d ' '; }

echo "goat-zenoh-edge test-mounted-files"

all_old; started -60
if play && [ "$(restarts)" = 0 ]; then
  pass "mounted files older than the container's start: no restart"
else
  fail "unchanged files: restarts=$(restarts)"; tail -15 "$LOG"
fi

all_old; started -60; replace our-ca.pem
if play && [ "$(restarts)" = 1 ] && grep -qF "$T/pki/our-ca.pem" "$LOG"; then
  pass "a mounted file replaced after the container started: one restart, the file named"
else
  fail "one replaced file: restarts=$(restarts)"; tail -15 "$LOG"
fi

all_old; started -60; rewrite partner-ca.pem; rewrite peering-inward.pem
if play && [ "$(restarts)" = 0 ]; then
  pass "mounted files written again after the start with the same bytes: no restart"
else
  fail "same bytes rewritten: restarts=$(restarts)"; tail -15 "$LOG"
fi

all_old; started -60; rewrite partner-ca.pem; replace peering-inward.pem
if play && [ "$(restarts)" = 1 ] && grep -qF "$T/pki/peering-inward.pem" "$LOG" && ! grep -F "changed after the edge container" "$LOG" | grep -qF "$T/pki/partner-ca.pem"; then
  pass "one file the same bytes, one replaced: one restart, naming only the replaced file"
else
  fail "mixed rewrite and replace: restarts=$(restarts)"; tail -15 "$LOG"
fi

# A CA only ADDED to our CA file still restarts the edge: the edge mounts the file on its
# own, so a replaced file reaches it only by a restart, and it needs the added CA when it
# dials our core again after the core's own switch to the next CA.
all_old; started -60
{ cat "$T/pki/our-ca.pem"; printf -- '-----BEGIN CERTIFICATE-----\nQ0EtbmV4dA==\n-----END CERTIFICATE-----\n'; } > "$T/pki/.new"; mv "$T/pki/.new" "$T/pki/our-ca.pem"
if play && [ "$(restarts)" = 1 ]; then
  pass "a CA added to our CA file: one restart"
else
  fail "trust add to our-ca.pem: restarts=$(restarts)"; tail -15 "$LOG"
fi

all_old; started -60; replace peering-inward.pem; replace peering-outward-key.pem; replace partner-ca.pem
if play && [ "$(restarts)" = 1 ]; then
  pass "several mounted files replaced: still one restart"
else
  fail "several replaced files: restarts=$(restarts)"; tail -15 "$LOG"
fi

all_old; started -60; replace our-ca.pem
if play -e goat_zenoh_edge_install_certs=true && [ "$(restarts)" = 0 ] && [ ! -s "$T/docker.log" ]; then
  pass "install mode: this task file restarts nothing and asks docker nothing"
else
  fail "install mode: restarts=$(restarts) docker: $(cat "$T/docker.log")"; tail -15 "$LOG"
fi

all_old; : > "$T/started"; replace our-ca.pem
if play && [ "$(restarts)" = 0 ]; then
  pass "no container: no restart and no failure"
else
  fail "no container: rc or restarts=$(restarts)"; tail -15 "$LOG"
fi

# Where tasks/main.yml runs it: after the container is up (its start time is the one
# the files are compared with), before the handlers are flushed (one restart, with any
# other change's).
python3 - "$HERE/../tasks/main.yml" > "$T/order" <<'PY' || true
import sys, yaml
names = [(t.get("name", ""), t.get("ansible.builtin.include_tasks", "")) for t in yaml.safe_load(open(sys.argv[1]))]
def at(pred):
    return next((i for i, t in enumerate(names) if pred(t)), -1)
up = at(lambda t: t[0] == "edge | up")
inc = at(lambda t: t[1] == "mounted-files-restart.yml")
flush = at(lambda t: t[0].startswith("edge | flush handlers"))
print("ok" if 0 <= up < inc < flush else f"up={up} include={inc} flush={flush}")
PY
if [ "$(cat "$T/order")" = ok ]; then
  pass "tasks/main.yml includes it after 'edge | up' and before the handlers are flushed"
else
  fail "tasks/main.yml order: $(cat "$T/order")"
fi

[ "$FAILS" = 0 ] || { echo "goat-zenoh-edge test-mounted-files: $FAILS failed"; exit 1; }
echo "goat-zenoh-edge test-mounted-files: ok"
