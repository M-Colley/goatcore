# shellcheck shell=bash
# ops/netbird-loadtest/pins.sh — sourced: the images and client version a
# load-test run uses. Default: the pinned versions of record, read from
# ops/pins/fleet-pins.yaml and ops/upstream/deps/netbird.yaml in the same
# checkout. Any variable already set wins, so a run of a candidate version sets
# it in the job. Every image must be referenced by digest (@sha256:<64 hex>);
# any other reference, pinned or overridden, ends the run here. The client
# tarball's sha256 per version is in client-sha256.txt (checked by peers/run.sh).
_lt_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
eval "$(python3 - "$_lt_root" <<'PY'
import sys, yaml
root = sys.argv[1]
fleet = yaml.safe_load(open(f"{root}/ops/pins/fleet-pins.yaml"))
comps = fleet.get("components", fleet)
def pin(name):
    return comps[name]["fleet"].replace("{{ ghcr_org }}", "usareur-af")
nb = yaml.safe_load(open(f"{root}/ops/upstream/deps/netbird.yaml"))
vals = {
    "NETBIRD_MGMT_IMAGE": pin("netbird-mgmt"),
    "SIGNAL_SERVER_IMAGE": pin("signal-server"),
    "POSTGRES_SPOCK_IMAGE": pin("postgres-spock"),
    "MGMT_HOST_BOOTSTRAP_IMAGE": pin("mgmt-host-bootstrap"),
    "NETBIRD_RELAY_IMAGE": nb["facts"]["stock_relay_image"],
    "NB_CLIENT_VERSION": nb["version"],
}
for k, v in vals.items():
    print(f': "${{{k}:={v}}}"; export {k}')
PY
)"
unset _lt_root
for _lt_v in NETBIRD_MGMT_IMAGE SIGNAL_SERVER_IMAGE POSTGRES_SPOCK_IMAGE MGMT_HOST_BOOTSTRAP_IMAGE NETBIRD_RELAY_IMAGE; do
  if ! [[ "${!_lt_v}" =~ ^[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]]; then
    echo "pins.sh: $_lt_v='${!_lt_v}' is not referenced by digest (@sha256:<64 hex>); refusing" >&2
    exit 2
  fi
done
unset _lt_v
