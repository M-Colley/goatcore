#!/usr/bin/env bash
# ops/netbird-loadtest/stack/run.sh — the stack side of one NetBird load-test run.
#
# Brings up goat's management, signal and relay (stack/compose.yml) at the
# pinned images, seeds a scratch account with one group, one policy between its
# members and one reusable setup key, serves the setup key to the peer host,
# samples the stack every SAMPLE_S seconds until the peer host says it is done
# (or MAX_S passes), then writes its records and removes the stack.
#
# Every value is synthetic and made here; nothing is read from a goatnet.
#
# Usage: run.sh --stack-addr <ip> --peers-addr <ip> --out <dir> [--run-id run] [--max-s 3600] [--sample-s 5]
# The key is served as /<run id>/setup-key, and only a peer-host state that
# names the same run id ends this side.
# Env:   pins come from ops/netbird-loadtest/pins.sh unless already set.
# Exit:  0 stack served a run to its end · 1 failure · 2 usage
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
STACK_ADDR="" PEERS_ADDR="" OUT="" MAX_S=3600 SAMPLE_S=5 KEY_PORT=8099 RUN_ID=run
while [ $# -gt 0 ]; do
  case "$1" in
    --stack-addr) STACK_ADDR="$2"; shift 2 ;;
    --peers-addr) PEERS_ADDR="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --max-s) MAX_S="$2"; shift 2 ;;
    --sample-s) SAMPLE_S="$2"; shift 2 ;;
    --run-id) RUN_ID="$2"; shift 2 ;;
    *) echo "usage: run.sh --stack-addr <ip> --peers-addr <ip> --out <dir> [--max-s N] [--sample-s N]" >&2; exit 2 ;;
  esac
done
[ -n "$STACK_ADDR" ] && [ -n "$PEERS_ADDR" ] && [ -n "$OUT" ] || { echo "run.sh: --stack-addr, --peers-addr and --out are required" >&2; exit 2; }
mkdir -p "$OUT"
# shellcheck source=../pins.sh
. "$here/../pins.sh"

work="${RUN_SCRATCH:-$(mktemp -d)}/stack-$RUN_ID"
mkdir -p "$work/marker" "$work/serve/$RUN_ID"
cp "$here/compose.yml" "$work/compose.yml"
dc() { sudo -n docker compose -p pqcload -f "$work/compose.yml" --env-file "$work/.env" "$@"; }
step() { echo "stack: $(date -u +%FT%TZ) $*"; }

cleanup() {
  step "down"
  [ -n "${serve_pid:-}" ] && kill "$serve_pid" 2>/dev/null || true
  dc logs --no-color --tail 2000 signal-a > "$OUT/signal-a.log" 2>&1 || true
  dc logs --no-color --tail 2000 management-a > "$OUT/management-a.log" 2>&1 || true
  dc logs --no-color --tail 500 relay > "$OUT/relay.log" 2>&1 || true
  dc --profile bootstrap down -v --remove-orphans > /dev/null 2>&1 || true
}
trap cleanup EXIT

step "render synthetic values"
pg="$(openssl rand -hex 16)"
relay_auth="$(openssl rand -base64 32)"
enc="$(openssl rand -base64 32)"
{
  echo "POSTGRES_SPOCK_IMAGE=$POSTGRES_SPOCK_IMAGE"
  echo "SIGNAL_SERVER_IMAGE=$SIGNAL_SERVER_IMAGE"
  echo "NETBIRD_MGMT_IMAGE=$NETBIRD_MGMT_IMAGE"
  echo "NETBIRD_RELAY_IMAGE=$NETBIRD_RELAY_IMAGE"
  echo "MGMT_HOST_BOOTSTRAP_IMAGE=$MGMT_HOST_BOOTSTRAP_IMAGE"
  echo "STACK_ADDR=$STACK_ADDR"
  echo "PG_SCRATCH_PASS=$pg"
  echo "RELAY_SCRATCH_AUTH=$relay_auth"
} > "$work/.env"
chmod 600 "$work/.env"
STACK_ADDR="$STACK_ADDR" ENC="$enc" RELAY_AUTH="$relay_auth" python3 - "$work/management.json" <<'PY'
import json, os, sys
a = os.environ["STACK_ADDR"]
cfg = {
    "DataStoreEncryptionKey": os.environ["ENC"],
    "DisableDefaultPolicy": True,
    "Stuns": [],
    "TURNConfig": {"TimeBasedCredentials": False, "CredentialsTTL": "12h0m0s", "Secret": "unused", "Turns": []},
    "Relay": {"Addresses": [f"rel://{a}:33080"], "CredentialsTTL": "24h", "Secret": os.environ["RELAY_AUTH"]},
    "Signal": {"Proto": "http", "URI": f"{a}:10000", "Username": "", "Password": None},
    "ReverseZone": "in-addr.arpa.",
    "Datadir": "/var/lib/netbird",
    "HttpConfig": {"Address": "0.0.0.0:80", "LetsEncryptDomain": "", "CertFile": "", "CertKey": "",
                   "AuthAudience": "", "AuthIssuer": "", "OIDCConfigEndpoint": "", "IdpSignKeyRefreshEnabled": False},
    "StoreConfig": {"Engine": "postgres"},
    "IdpManagerConfig": {"ManagerType": "none"},
}
json.dump(cfg, open(sys.argv[1], "w"), indent=2)
PY
chmod 644 "$work/management.json"
: > "$work/marker/migrations.allow"

step "up"
dc up -d --wait --wait-timeout 180 postgres-a signal-a relay
dc up -d management-a
for _ in $(seq 1 90); do
  sudo -n docker exec pqcload-postgres-a-1 psql -U postgres -d netbird -tAc "SELECT 1 FROM setup_keys LIMIT 1" > /dev/null 2>&1 && break
  sleep 2
done
sudo -n docker exec pqcload-postgres-a-1 psql -U postgres -d netbird -tAc "SELECT count(*) FROM accounts" > /dev/null \
  || { step "management did not create its schema"; exit 1; }

step "seed scratch account, group, policy, setup key"
acct_out="$(dc --profile bootstrap run --rm -T bootstrap create-account --owner loadtest@example.org --site-name pqcload)"
account_id="$(echo "$acct_out" | awk '/^account_id:/{print $2}')"
[ -n "$account_id" ] || { echo "$acct_out"; step "create-account gave no account_id"; exit 1; }
group_id="$(bash "$here/seed-policy.sh" "$account_id")"
key_out="$(dc --profile bootstrap run --rm -T bootstrap create-setup-key --account "$account_id" --role peer \
  --ttl 24h --name pqcload-peers --usage 0 --auto-groups "$group_id")"
echo "$key_out" | awk '/^plaintext:/{print $2}' > "$work/serve/$RUN_ID/setup-key"
[ -s "$work/serve/$RUN_ID/setup-key" ] || { step "create-setup-key gave no key"; exit 1; }
echo "$account_id" > "$OUT/account-id"

step "serve setup key on $STACK_ADDR:$KEY_PORT"
python3 -m http.server "$KEY_PORT" --bind "$STACK_ADDR" --directory "$work/serve" > /dev/null 2>&1 &
serve_pid=$!

{
  echo "netbird_mgmt_image	$NETBIRD_MGMT_IMAGE"
  echo "signal_server_image	$SIGNAL_SERVER_IMAGE"
  echo "netbird_relay_image	$NETBIRD_RELAY_IMAGE"
  echo "postgres_spock_image	$POSTGRES_SPOCK_IMAGE"
  echo "signal_limits	cpus=1.0 memory=512M"
  echo "management_limits	cpus=1.0 memory=512M"
} > "$OUT/stack-versions.tsv"

step "sample every ${SAMPLE_S}s until the peer host is done (at most ${MAX_S}s)"
bash "$here/sample.sh" "$OUT" "$SAMPLE_S" &
sample_pid=$!
start=$(date +%s)
while :; do
  state="$(curl -s -m 3 "http://$PEERS_ADDR:$KEY_PORT/$RUN_ID/state" 2>/dev/null || true)"
  case "$state" in done*|failed*) step "peer host: $state"; break ;; esac
  [ $(( $(date +%s) - start )) -lt "$MAX_S" ] || { step "peer host not done after ${MAX_S}s"; break; }
  sleep 10
done
kill "$sample_pid" 2>/dev/null || true
wait "$sample_pid" 2>/dev/null || true
curl -s -m 3 http://127.0.0.1:9090/metrics > "$OUT/signal-metrics-final.txt" || true
# shellcheck disable=SC2024  # the record is ours; only psql in the container needs root
sudo -n docker exec pqcload-postgres-a-1 psql -U postgres -d netbird -tAc "SELECT count(*) FROM peers" > "$OUT/peers-in-store" || true
case "$state" in done*) exit 0 ;; *) exit 1 ;; esac
