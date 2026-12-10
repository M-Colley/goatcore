#!/usr/bin/env bash
# test-leaf-readback.sh — the leaves our hosts present for a peering are read
# back from the RUNNING containers (ADR 1242: goatbuilder federate rotate
# <partner> ca retire decides on them, never on the controller's copy).
#
# Runs each role's tasks/leaf-readback.yml (goat-zenoh-edge: the outward and
# inward leaves; goat-fed-republisher: its leaf) on localhost with a stand-in
# docker whose `cp <container>:<path> -` streams a tar of the file the container
# holds, kept apart from the host's copy. Each run writes one JSON file on the
# controller; the checks read it:
#   - each leaf's bytes as the container reads them (base64, so a final newline
#     is kept) and their sha256, the sha256 of the host's file, and the container
#     and paths, one row per leaf;
#   - a container file that differs from the host's is reported as read (the
#     digests differ; goatbuilder refuses on that), not hidden;
#   - a container that is not there is a row with a failed read and its error,
#     and the run still writes the file (goatbuilder refuses on that);
#   - a stack name that does not end in -<partner> is refused, nothing read;
#   - each row carries the container's start time (docker inspect
#     State.StartedAt, or the error when it cannot be read), the host leaf
#     file's mtime, and, for the edge, whether <cert_dir>/.restart-pending is
#     present.
#
# Usage:  ops/ansible/tests/leaf-readback/test-leaf-readback.sh
# Exit:   0 = pass (or SKIP when ansible-playbook is missing); 1 = fail.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "leaf read-back test: SKIP (ansible-playbook not on PATH)"
  exit 0
fi

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

mkdir -p "$T/bin" "$T/fs" "$T/host/edge" "$T/host/rp" "$T/out"
cat > "$T/bin/docker" <<'STUB'
#!/bin/sh
# A stand-in docker: `cp <container>:<path> -` streams a tar holding the file at
# $DOCKER_FS/<container><path>, or fails as docker does; `inspect ... <container>`
# prints the start time in $DOCKER_FS/<container>.started, or fails as docker does.
echo "docker $*" >> "$DOCKER_LOG"
if [ "$1" = inspect ]; then
  for name; do :; done
  if [ ! -f "$DOCKER_FS/$name.started" ]; then
    echo "Error: No such object: $name" >&2
    exit 1
  fi
  printf '[{"State":{"StartedAt":"%s"}}]\n' "$(cat "$DOCKER_FS/$name.started")"
  exit 0
fi
[ "$1" = cp ] || exit 2
src=$2
name=${src%%:*}
path=${src#*:}
f="$DOCKER_FS/$name$path"
if [ ! -f "$f" ]; then
  echo "Error response from daemon: No such container: $name" >&2
  exit 1
fi
tar -cf - -C "$(dirname "$f")" "$(basename "$f")"
STUB
chmod +x "$T/bin/docker"

# A PEM file as phase 8 writes one: ending in a newline, which a read-back
# must keep (its digest is compared with the host's file).
LEAF_DIR="$T/leaves"
mkdir -p "$LEAF_DIR"
leaf() { # $1 a name: writes $LEAF_DIR/$1 and prints its path
  printf -- '-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n' "$1" > "$LEAF_DIR/$1"
  printf '%s' "$LEAF_DIR/$1"
}
sha() { python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }
put() { # $1 container, $2 path inside, $3 the file to place there
  mkdir -p "$(dirname "$T/fs/$1$2")"
  cp "$3" "$T/fs/$1$2"
}
mtime() { python3 -c 'import os,sys; print(int(os.stat(sys.argv[1]).st_mtime))' "$1"; }
b64() { python3 -c 'import base64,sys; print(base64.b64encode(open(sys.argv[1],"rb").read()).decode())' "$1"; }

run() { # $1 edge|republisher, rest: extra arguments
  local which=$1
  shift
  PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" DOCKER_FS="$T/fs" \
  ANSIBLE_BECOME=False ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=0 ANSIBLE_LOCALHOST_WARNING=0 ANSIBLE_INVENTORY_UNPARSED_WARNING=0 \
    ansible-playbook -i localhost, "$HERE/$which.yml" -e "stand_in_bin=$T/bin" \
      -e goat_zenoh_edge_partner_id=xab -e goat_zenoh_edge_install_certs=true \
      -e "goat_zenoh_edge_cert_dir=$T/host/edge" -e "goat_zenoh_edge_leaf_readback_out=$T/out/edge.json" \
      -e goat_fed_republisher_partner_id=xab -e "goat_fed_republisher_dir=$T/host/rp" \
      -e "goat_fed_republisher_leaf_readback_out=$T/out/rp.json" "$@" > "$T/out.log" 2>&1
}

# row <json> <which> <field>: one field of the row for that leaf.
row() {
  python3 - "$1" "$2" "$3" <<'PY'
import json, sys
rows = json.load(open(sys.argv[1]))
r = [x for x in rows if x.get("which") == sys.argv[2]]
print(r[0].get(sys.argv[3], "") if len(r) == 1 else "<%d rows>" % len(r))
PY
}

echo "leaf read-back test"

# --- the edge: both leaves, as the container reads them ----------------------------
OUT_L="$(leaf QUFB)"; IN_L="$(leaf QkJC)"
cp "$OUT_L" "$T/host/edge/peering-outward.pem"
cp "$IN_L" "$T/host/edge/peering-inward.pem"
put goat-zenoh-edge-xab "$T/host/edge/peering-outward.pem" "$OUT_L"
put goat-zenoh-edge-xab "$T/host/edge/peering-inward.pem" "$IN_L"
printf '%s' 2026-01-01T00:00:00.123456789Z > "$T/fs/goat-zenoh-edge-xab.started"
: > "$T/docker.log"
if run edge; then
  if [ "$(row "$T/out/edge.json" "edge outward" inside_b64)" = "$(b64 "$OUT_L")" ] \
     && [ "$(row "$T/out/edge.json" "edge inward" inside_b64)" = "$(b64 "$IN_L")" ] \
     && [ "$(row "$T/out/edge.json" "edge outward" inside_sha256)" = "$(sha "$OUT_L")" ] \
     && [ "$(row "$T/out/edge.json" "edge outward" host_sha256)" = "$(sha "$T/host/edge/peering-outward.pem")" ] \
     && [ "$(row "$T/out/edge.json" "edge inward" read_rc)" = 0 ] \
     && [ "$(row "$T/out/edge.json" "edge outward" container)" = goat-zenoh-edge-xab ]; then
    pass "the edge's two leaves, as the running container reads them, beside the host's digests"
  else
    fail "the edge's two leaves: $(cat "$T/out/edge.json")"
  fi
  if grep -q "docker cp goat-zenoh-edge-xab:$T/host/edge/peering-outward.pem -" "$T/docker.log"; then
    pass "read from inside the container by its exact name"
  else
    fail "read from inside the container: $(cat "$T/docker.log")"
  fi
  if [ "$(row "$T/out/edge.json" "edge inward" started_at)" = 2026-01-01T00:00:00.123456789Z ] \
     && [ "$(row "$T/out/edge.json" "edge outward" restart_pending)" = False ] \
     && [ "$(python3 -c 'import sys; print(int(float(sys.argv[1])))' "$(row "$T/out/edge.json" "edge outward" host_mtime)")" = "$(mtime "$T/host/edge/peering-outward.pem")" ]; then
    pass "each edge row carries the container's start time, the leaf file's mtime and no pending restart"
  else
    fail "the edge's start time, mtime and pending restart: $(cat "$T/out/edge.json")"
  fi
else
  fail "the edge read-back failed: $(cat "$T/out.log")"
fi

# --- a pending restart is reported; a start time not read carries its error ---------
: > "$T/host/edge/.restart-pending"
if run edge && [ "$(row "$T/out/edge.json" "edge inward" restart_pending)" = True ]; then
  pass "a .restart-pending in the certificate directory is reported on each edge row"
else
  fail "a pending restart: $(cat "$T/out/edge.json" 2>/dev/null) $(cat "$T/out.log")"
fi
rm -f "$T/host/edge/.restart-pending" "$T/fs/goat-zenoh-edge-xab.started"
if run edge && [ -z "$(row "$T/out/edge.json" "edge outward" started_at)" ] \
   && row "$T/out/edge.json" "edge outward" started_error | grep -q "No such object"; then
  pass "a start time that cannot be read is empty, with its error"
else
  fail "a start time not read: $(cat "$T/out/edge.json" 2>/dev/null) $(cat "$T/out.log")"
fi
printf '%s' 2026-01-01T00:00:00.123456789Z > "$T/fs/goat-zenoh-edge-xab.started"

# --- a container file that differs from the host's is reported, not hidden ----------
OLD_L="$(leaf T0xE)"
put goat-zenoh-edge-xab "$T/host/edge/peering-outward.pem" "$OLD_L"
if run edge && [ "$(row "$T/out/edge.json" "edge outward" inside_sha256)" = "$(sha "$OLD_L")" ] \
   && [ "$(row "$T/out/edge.json" "edge outward" host_sha256)" = "$(sha "$T/host/edge/peering-outward.pem")" ]; then
  pass "a container file that differs from the host's is reported as the container reads it"
else
  fail "a differing container file: $(cat "$T/out/edge.json" 2>/dev/null) $(cat "$T/out.log")"
fi

# --- no container: a failed read with its error, and the file still written ---------
rm -rf "$T/fs/goat-zenoh-edge-xab"
rm -f "$T/out/edge.json"
if run edge && [ "$(row "$T/out/edge.json" "edge inward" read_rc)" != 0 ] \
   && row "$T/out/edge.json" "edge inward" read_error | grep -q "No such container" \
   && [ -z "$(row "$T/out/edge.json" "edge inward" inside_b64)" ]; then
  pass "no container: a failed read, its error, and no bytes"
else
  fail "no container: $(cat "$T/out/edge.json" 2>/dev/null) $(cat "$T/out.log")"
fi

# --- a stack name not ending in -<partner> is refused --------------------------------
: > "$T/docker.log"
if run edge -e goat_zenoh_edge_stack=goat-zenoh-edge; then
  fail "a stack name not ending in -xab is refused: the run passed"
elif ! grep -q 'docker cp' "$T/docker.log" && grep -q "does not end in '-xab'" "$T/out.log"; then
  pass "a stack name not ending in -<partner> is refused, nothing read"
else
  fail "a stack name not ending in -xab: $(cat "$T/out.log")"
fi

# --- the republisher's leaf, as its container reads it --------------------------------
RP_L="$(leaf UlBM)"
cp "$RP_L" "$T/host/rp/republisher.pem"
put goat-fed-republisher-xab /etc/republisher/republisher.pem "$RP_L"
printf '%s' 2026-02-02T00:00:00Z > "$T/fs/goat-fed-republisher-xab.started"
: > "$T/docker.log"
if run republisher && [ "$(row "$T/out/rp.json" "core republisher" inside_b64)" = "$(b64 "$RP_L")" ] \
   && [ "$(row "$T/out/rp.json" "core republisher" started_at)" = 2026-02-02T00:00:00Z ] \
   && [ "$(python3 -c 'import sys; print(int(float(sys.argv[1])))' "$(row "$T/out/rp.json" "core republisher" host_mtime)")" = "$(mtime "$T/host/rp/republisher.pem")" ] \
   && [ "$(row "$T/out/rp.json" "core republisher" host_sha256)" = "$(sha "$T/host/rp/republisher.pem")" ] \
   && grep -q "docker cp goat-fed-republisher-xab:/etc/republisher/republisher.pem -" "$T/docker.log"; then
  pass "the republisher's leaf, as its running container reads it, beside the host's digest"
else
  fail "the republisher's leaf: $(cat "$T/out/rp.json" 2>/dev/null) $(cat "$T/out.log")"
fi
rm -rf "$T/fs/goat-fed-republisher-xab"
if run republisher && [ "$(row "$T/out/rp.json" "core republisher" read_rc)" != 0 ]; then
  pass "no republisher container: a failed read"
else
  fail "no republisher container: $(cat "$T/out/rp.json" 2>/dev/null) $(cat "$T/out.log")"
fi

if [ "$FAILS" -gt 0 ]; then
  echo "leaf read-back test: $FAILS FAILED"
  exit 1
fi
echo "leaf read-back test: all passed"
