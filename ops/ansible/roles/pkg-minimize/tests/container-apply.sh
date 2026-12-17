#!/usr/bin/env bash
# container-apply.sh — the whole role, simulate then apply, inside a throwaway Ubuntu
# container. Proves: simulate changes nothing; apply refuses a wrong hash; apply with
# the reviewed hash purges exactly the named packages, keeps the keep list, pins the
# purged packages and turns recommends off; a second simulate finds nothing to do.
#
# usage: tests/container-apply.sh [image]   (default ubuntu:24.04; needs docker and
#        ansible with community.docker)
set -euo pipefail
IMAGE="${1:-ubuntu:24.04}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PLAYBOOK="$HERE/../../../pkg-minimize.yml"
NAME="pkg-minimize-test-$$"
REPORTS="$(mktemp -d)"
LOG="$(mktemp)"
cleanup() {
  local rc=$?
  [ "$rc" -eq 0 ] || tail -40 "$LOG"
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  rm -rf "$REPORTS" "$LOG"
}
trap cleanup EXIT

docker run -d --name "$NAME" "$IMAGE" sleep 3600 >/dev/null
# The container has no systemd: a systemctl that lists no failed unit stands in for it.
docker exec "$NAME" sh -ec '
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    python3 sudo tmux nano htop curl jq less >/dev/null
  apt-mark auto curl >/dev/null
  printf "#!/bin/sh\nexit 0\n" > /usr/local/bin/systemctl; chmod +x /usr/local/bin/systemctl'

run() {
  ansible-playbook -i "$NAME," -c community.docker.docker "$PLAYBOOK" -e target="$NAME" \
    -e pkg_minimize_report_dir="$REPORTS" "$@" >"$LOG" 2>&1
}
installed() { docker exec "$NAME" dpkg-query -W -f '${db:Status-Abbrev}' "$1" 2>/dev/null | grep -q '^.i'; }

echo "[1] simulate changes nothing"
before=$(docker exec "$NAME" sh -c 'dpkg-query -W | sha256sum')
run
after=$(docker exec "$NAME" sh -c 'dpkg-query -W | sha256sum')
[ "$before" = "$after" ] || { echo "FAIL: simulate changed the packages"; exit 1; }
docker exec "$NAME" test ! -e /var/lib/goat/pkg-minimize || { echo "FAIL: simulate wrote state"; exit 1; }
report=$(ls "$REPORTS"/*.json)
sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$report")
python3 -c 'import json,sys; d=json.load(open(sys.argv[1]));
p=[x["package"] for x in d["decision"]["purge"]]; assert p==["htop","nano","tmux"], p;
assert "curl" in d["decision"]["mark_manual"], d["decision"]["mark_manual"]' "$report"

echo "[2] apply refuses a hash that was not reviewed"
if run -e pkg_minimize_phase=apply -e pkg_minimize_approved_sha256="$(printf '0%.0s' $(seq 64))"; then
  echo "FAIL: apply ran with a wrong hash"; exit 1
fi
installed tmux || { echo "FAIL: a refused apply purged tmux"; exit 1; }

echo "[3] apply the reviewed hash"
run -e pkg_minimize_phase=apply -e pkg_minimize_approved_sha256="$sha"
for p in tmux nano htop; do installed "$p" && { echo "FAIL: $p still installed"; exit 1; }; done
for p in curl jq less python3; do installed "$p" || { echo "FAIL: kept $p is gone"; exit 1; }; done
docker exec "$NAME" sh -c 'apt-mark showmanual | grep -qx curl' || { echo "FAIL: curl not marked manual"; exit 1; }
docker exec "$NAME" grep -q 'Package: htop nano tmux' /etc/apt/preferences.d/goat-pkg-minimize.pref
docker exec "$NAME" grep -q 'Install-Recommends "false"' /etc/apt/apt.conf.d/90goat-no-recommends
docker exec "$NAME" sh -c 'apt-cache policy tmux | grep -q "Candidate: (none)"' \
  || { echo "FAIL: tmux is installable again"; exit 1; }

echo "[4] a second simulate finds nothing to purge"
rm -f "$REPORTS"/*.json
run
python3 -c 'import json,sys,glob; d=json.load(open(glob.glob(sys.argv[1]+"/*.json")[0]));
assert d["decision"]["purge"]==[], d["decision"]["purge"]' "$REPORTS"
echo "PASS: container-apply ($IMAGE)"
