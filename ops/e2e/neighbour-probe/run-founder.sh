#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# run-founder.sh WORK PORT NET RECORD
#
# The compromised-neighbour probe on the goatlite ops/e2e/vm/founder.sh built
# (docs/design/compromised-neighbour-probe.md §2), report-only. founder.sh runs it
# with FOUNDER_NEIGHBOUR_PROBE=1 once the goatlite is up and before the node joins.
# WORK and PORT reach the lab laptop as founder.sh does; the laptop reaches the box
# at 10.88.0.2. The probe image (goat-neighbour-probe:ci) is built on this runner
# beforehand and carried to the box here.
#
# Profiles: bare always; goat-zenoh-portal and goat-id-console as taken-over services
# when their container runs on the box (a goatlite leaves the identity console off,
# goatlite-render.py), with the service's own network namespace, mounts and
# environment. A profile whose service is absent is recorded as not run.
# Writes RECORD/neighbour-probe-<profile>.json and RECORD/neighbour-probe-summary.json.
# Exits 0 whatever the rows say (report-only); non-zero only when it could not run.
set -euo pipefail
WORK=$1 PORT=$2 NET=$3 RECORD=$4
HERE=$(cd "$(dirname "$0")" && pwd)
IMAGE=goat-neighbour-probe:ci
BOX=10.88.0.2
SSH_O=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=30)
# on_box CMD...: run CMD on the box. It passes through two shells (the laptop's, then the
# box's), so each argument is quoted for both.
on_box() {
  local cmd; cmd=$(printf '%q ' "$@")
  ssh "${SSH_O[@]}" -i "$WORK/laptop-key" -p "$PORT" lab@127.0.0.1 "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$BOX $(printf '%q' "$cmd")"
}

docker image inspect "$IMAGE" >/dev/null
echo "carry $IMAGE to the box"
docker save "$IMAGE" | on_box sudo docker load >/dev/null
on_box sudo mkdir -p /tmp/neighbour-probe
on_box sudo chmod 0700 /tmp/neighbour-probe

gateway=$(on_box sudo docker network inspect mgmt --format '{{(index .IPAM.Config 0).Gateway}}')
commit=$(git -C "$HERE" rev-parse HEAD)
summary="$RECORD/neighbour-probe-summary.json"
echo '{}' > "$summary"

run_profile() {  # run_profile PROFILE SERVICE DSN_VAR
  local profile=$1 service=$2 dsn_var=$3 netargs envfile=""
  if [ -n "$service" ] && ! on_box sudo docker inspect "$service" >/dev/null 2>&1; then
    echo "not run: $profile ($service is not on this box)"
    python3 - "$summary" "$profile" "not-run: $service is not on this box" <<'PY'
import json, sys
p, k, v = sys.argv[1:]
d = json.load(open(p)); d[k] = v; json.dump(d, open(p, "w"), indent=1, sort_keys=True)
PY
    return 0
  fi
  python3 "$HERE/probe.py" "$HERE/expected.yaml" --render "$profile" \
    --set "zenoh_router=$NET-zenoh-router" --set portal=goat-zenoh-portal \
    --set "site_gateway=$gateway" --set "service_db_password=from-dsn:${dsn_var:-NONE}" \
    > "$RECORD/neighbour-probe-$profile.attempts.json"
  on_box sudo tee "/tmp/neighbour-probe/$profile.json" >/dev/null < "$RECORD/neighbour-probe-$profile.attempts.json"
  if [ -z "$service" ]; then
    netargs="--network mgmt"
  else
    # The service's environment, to a root-only file on the box for the one run, then gone.
    envfile="/tmp/neighbour-probe/$profile.env"
    on_box sudo sh -c "docker inspect $service --format '{{range .Config.Env}}{{println .}}{{end}}' > $envfile"
    netargs="--network container:$service --volumes-from $service --env-file $envfile"
  fi
  # shellcheck disable=SC2086 # netargs is a word list built above
  on_box sudo docker run --rm $netargs -v /tmp/neighbour-probe:/np "$IMAGE" \
    "/np/$profile.json" --out "/np/$profile.record.json" --goatnet "$NET" --commit "$commit" \
    > "$RECORD/neighbour-probe-$profile.log" 2>&1 || true
  [ -z "$envfile" ] || on_box sudo rm -f "$envfile"
  on_box sudo cat "/tmp/neighbour-probe/$profile.record.json" > "$RECORD/neighbour-probe-$profile.json"
  python3 - "$summary" "$profile" "$RECORD/neighbour-probe-$profile.json" <<'PY'
import json, sys
p, k, rec = sys.argv[1:]
d = json.load(open(p)); d[k] = json.load(open(rec))["summary"]; json.dump(d, open(p, "w"), indent=1, sort_keys=True)
PY
}

run_profile bare "" ""
run_profile goat-zenoh-portal goat-zenoh-portal PORTAL_DB_DSN
run_profile goat-id-console goat-id-console ONBOARD_DB_DSN
on_box sudo rm -rf /tmp/neighbour-probe
cat "$summary"
