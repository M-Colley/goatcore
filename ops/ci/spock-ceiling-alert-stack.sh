#!/usr/bin/env bash
# shellcheck disable=SC2329  # cleanup and the wait_for checks run through trap and wait_for
# SPDX-License-Identifier: Apache-2.0
#
# spock-ceiling-alert-stack.sh: a platform-admin grant refused away from the
# hub (ADR 1205 D10) reaches a person through the monitoring stack as the roles
# deploy it, end to end, in Docker on one machine:
#
#   postgres-spock (the fleet pin) with the guard (hub-authority/kratos.sql)
#     -> spock-drift-watch.sh, the role's own script, writing its textfile
#     -> node-exporter, run with the command and mounts of the setup named
#     -> Prometheus (the observability role's pin) loading every rule file the
#        role copies (ops/compose/mgmt-host/monitoring/rules/*.yml, and
#        ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml beside them)
#     -> Alertmanager (the role's pin) on the observability role's rendered
#        alertmanager.yml.j2, its ntfy receiver pointed at a local capture
#     -> the capture receives SpockCeilingRefused for the peer.
#
# The guard's refused grant is the reseed copy from a provider that is not the
# hub, the path ops/postgres/spock/tests/hub-authority/unit.sh proves stripped
# and logged; the partition harness proves the replicated path.
#
# Setups (--setup, repeatable; default both):
#   node-exporter-role  ops/ansible/roles/node-exporter (node-exporter-deploy.yml),
#                       the exporter of a mgmt host whose observability runs on
#                       an obs host
#   mgmt-obs            ops/compose/mgmt-host/docker-compose.obs.yml's
#                       node-exporter, the observability role's (site-bootstrap
#                       phase 4, has_obs_host false)
#
# Each setup prints one PASS or FAIL line naming the first step that did not
# hold. Exit 0 when every setup asked passes, 1 otherwise, 2 on a usage error.
#
# Needs Linux Docker with network access to pull the pinned images.
#   bash ops/ci/spock-ceiling-alert-stack.sh [--setup node-exporter-role|mgmt-obs]...
#   SLOT (default 0) shifts the published ports, for runs side by side.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SLOT="${SLOT:-0}"
SETUPS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --setup) SETUPS+=("${2:?--setup takes node-exporter-role or mgmt-obs}"); shift 2 ;;
    *) echo "usage: $0 [--setup node-exporter-role|mgmt-obs]..." >&2; exit 2 ;;
  esac
done
[[ ${#SETUPS[@]} -gt 0 ]] || SETUPS=(node-exporter-role mgmt-obs)
for s in "${SETUPS[@]}"; do
  [[ "$s" == node-exporter-role || "$s" == mgmt-obs ]] || { echo "unknown setup: $s" >&2; exit 2; }
done

pin() { # pin <key> <file>: the image a file pins, by its repository
  grep -oE "$1:[^\"' ]+@sha256:[0-9a-f]{64}" "$2" | head -n1
}
PG_IMAGE="ghcr.io/usareur-af/postgres-spock@$(awk '/^  postgres-spock:/{f=1} f && /fleet:/{print; exit}' "$REPO/ops/pins/fleet-pins.yaml" | grep -oE 'sha256:[0-9a-f]{64}')"
PROM_IMAGE="$(pin prom/prometheus "$REPO/ops/compose/mgmt-host/docker-compose.obs.yml")"
AM_IMAGE="$(pin prom/alertmanager "$REPO/ops/compose/mgmt-host/docker-compose.obs.yml")"
PY_IMAGE="python:3.12-slim"
for v in PG_IMAGE PROM_IMAGE AM_IMAGE; do
  [[ "${!v}" == *@sha256:* ]] || { echo "could not read the pin for $v" >&2; exit 2; }
done

P="scas$$"
WORK="$(mktemp -d)"
NET="$P-net"
HELPER="$P-helper:local"
cleanup() {
  docker rm -fv "$P-pg" "$P-ne" "$P-prom" "$P-am" "$P-cap" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker volume rm "$P-sock" >/dev/null 2>&1 || true
  # the per-run helper image (about 280 MB) goes with the run
  docker rmi -f "$HELPER" >/dev/null 2>&1 || true
  rm -rf "${WORK:?}"
}
trap cleanup EXIT

step() { echo "  .. $*"; }
wait_for() { # wait_for <seconds> <command...>: until the command succeeds
  local n="$1"; shift
  for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}

echo "== images: $PG_IMAGE, $PROM_IMAGE, $AM_IMAGE"
docker network create "$NET" >/dev/null
docker volume create "$P-sock" >/dev/null

# --- the helper image: python with jinja2 and yaml, psql and jq for drift-watch
step "a helper image with psql, jq, bash and python (jinja2, yaml)"
docker build -q -t "$HELPER" - >/dev/null <<EOF
FROM $PY_IMAGE
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-client jq >/dev/null \
 && pip install -q jinja2 pyyaml && rm -rf /var/lib/apt/lists/*
EOF
helper() { docker run --rm -i -e SETUP -v "$REPO:/repo:ro" -v "$WORK:/work" "$HELPER" "$@"; }

# --- postgres-spock with the guard in kratos, one site that is not the hub
step "postgres-spock with the platform-admin guard (database kratos, node zagros_b, hub zagros_a)"
docker run -d --name "$P-pg" --network "$NET" -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$P-sock:/var/run/postgresql" "$PG_IMAGE" postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
wait_for 90 docker exec "$P-pg" pg_isready -h 127.0.0.1 -U postgres || { echo "postgres did not start"; docker logs "$P-pg" | tail -20; exit 1; }
qd() { docker exec -i "$P-pg" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -tAXq -c "$2"; }
[[ "$(docker exec "$P-pg" psql -U postgres -tAXq -c "SELECT 1 FROM pg_database WHERE datname = 'kratos';")" == 1 ]] \
  || docker exec "$P-pg" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE kratos;"
docker exec "$P-pg" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE provider;"
for d in kratos provider; do
  qd "$d" "CREATE EXTENSION IF NOT EXISTS spock;"
  qd "$d" "CREATE TABLE identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);"
done
docker exec -i "$P-pg" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 \
  -c "SET client_min_messages = warning;" -f - < "$REPO/ops/postgres/spock/hub-authority/kratos.sql"
qd provider "SELECT spock.node_create('zagros_c', 'host=/var/run/postgresql dbname=provider user=postgres');" >/dev/null
qd kratos "SELECT spock.node_create('zagros_b', 'host=/var/run/postgresql dbname=kratos user=postgres');" >/dev/null
qd kratos "SELECT spock.sub_create(subscription_name := 'sub_c_to_b',
             provider_dsn := 'host=/var/run/postgresql dbname=provider user=postgres',
             replication_sets := ARRAY['default'], synchronize_data := false,
             synchronize_structure := false, forward_origins := ARRAY[]::text[]);" >/dev/null
qd kratos "SELECT pg_replication_origin_create('stack_copy');" >/dev/null
qd kratos "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) VALUES ('zagros_a');" >/dev/null
qd kratos "INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('sub_c_to_b', 'postgres');" >/dev/null

refuse_a_grant() { # the reseed copy from zagros_c, which is not the hub, carries a grant
  qd kratos "SET application_name = 'sub_c_to_b_copy'; SELECT pg_replication_origin_session_setup('stack_copy');
             INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\"]}');" >/dev/null
  qd kratos "SELECT count(*) FROM goat_ceiling_refused;"
}

# --- spock-drift-watch.sh as the role installs it, over the socket. It counts
# refused grants only with two peers or more (below two it writes a heartbeat);
# both names here read the one kratos database.
cat > "$WORK/drift.env" <<'EOF'
SPOCK_DRIFT_SITE=zagros-b
SPOCK_DRIFT_TEXTFILE=/textfile/spock_ace_drift.prom
SPOCK_DRIFT_PEERS='[{"name":"zagros_b","host":"/var/run/postgresql","port":5432,"dbname":"kratos","user":"postgres","password_env":"DW_PEER_B"},{"name":"zagros_c","host":"/var/run/postgresql","port":5432,"dbname":"kratos","user":"postgres","password_env":"DW_PEER_B"}]'
SPOCK_DRIFT_TABLES='[{"db":"kratos","table":"identities"}]'
EOF
drift_watch() { # drift_watch <textfile dir>: one run, its exit status
  # The image's pg_hba trusts the local socket; drift-watch needs a value to send.
  docker run --rm -e SPOCK_DRIFT_ENV_FILE=/work/drift.env -e DW_PEER_B=unused-over-the-socket \
    -v "$REPO:/repo:ro" -v "$WORK:/work" -v "$1:/textfile" -v "$P-sock:/var/run/postgresql" \
    "$HELPER" bash /repo/ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh
}

cat > "$WORK/delivered.py" <<'EOF'
import json, sys
seen = []
try:
    lines = open(sys.argv[1]).read().splitlines()
except FileNotFoundError:
    lines = []
for line in lines:
    doc = json.loads(line)
    for a in doc.get("alerts", []):
        if a["labels"].get("alertname") != "SpockCeilingRefused":
            continue
        labels = {k: a["labels"][k] for k in ("severity", "component", "site", "peer", "db") if k in a["labels"]}
        seen.append("receiver %s: status %s, labels %s" % (doc.get("receiver"), a["status"], labels))
        if (doc.get("receiver") == "critical-fanout" and a["status"] == "firing"
                and a["labels"].get("severity") == "critical" and a["labels"].get("peer")):
            print("delivered to " + seen[-1])
            print("summary: %s" % a["annotations"].get("summary"))
            sys.exit(0)
print("\n".join(seen) or "no SpockCeilingRefused in any body the capture received")
sys.exit(1)
EOF

# --- the capture: an HTTP endpoint that keeps every body it is sent
mkdir -p "$WORK/cap"
cat > "$WORK/capture.py" <<'EOF'
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with open("/work/cap/bodies.jsonl", "ab") as f:
            f.write(body.replace(b"\n", b" ") + b"\n")
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
EOF
docker run -d --name "$P-cap" --network "$NET" --network-alias capture -v "$WORK:/work" \
  "$HELPER" python3 /work/capture.py >/dev/null

# --- Alertmanager on the observability role's rendered template
step "Alertmanager on the observability role's rendered alertmanager.yml.j2 (ntfy -> the capture)"
helper python3 - <<'EOF'
import re, yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
env = Environment(loader=FileSystemLoader("/repo/ops/ansible/roles/observability/templates"),
                  autoescape=select_autoescape(), trim_blocks=True, lstrip_blocks=False)
env.filters["bool"] = lambda v: str(v).lower() in ("true", "yes", "1", "on")
env.filters["regex_escape"] = re.escape
text = env.get_template("alertmanager.yml.j2").render(
    ntfy_alertmanager_webhook_url="http://capture:8080/goat-alerts", site_id="zagros-b")
yaml.safe_load(text)
open("/work/alertmanager.yml", "w").write(text)
EOF

overall=0
for setup in "${SETUPS[@]}"; do
  echo "== setup $setup"
  docker rm -fv "$P-ne" "$P-prom" "$P-am" >/dev/null 2>&1 || true
  # A fresh Alertmanager per setup: one that already notified this alert, with
  # the same labels, sends it again only after its group interval (5m).
  docker run -d --name "$P-am" --network "$NET" --network-alias alertmanager \
    -v "$WORK/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro" "$AM_IMAGE" \
    --config.file=/etc/alertmanager/alertmanager.yml >/dev/null
  TEXTFILE="$WORK/textfile-$setup"; mkdir -p "$TEXTFILE"; chmod 0777 "$TEXTFILE"
  : > "$WORK/cap/bodies.jsonl"
  qd kratos "DELETE FROM goat_ceiling_refused;" >/dev/null

  # node-exporter: the setup's own image, command and mounts. Its host-side
  # textfile directory is this run's; the host's root is not mounted.
  step "node-exporter as $setup runs it"
  SETUP="$setup" helper python3 - > "$WORK/ne.args" <<'EOF'
import os, re, yaml
from jinja2 import Environment, FileSystemLoader
setup = os.environ["SETUP"]
if setup == "mgmt-obs":
    svc = yaml.safe_load(open("/repo/ops/compose/mgmt-host/docker-compose.obs.yml"))["services"]["node-exporter"]
else:
    d = yaml.safe_load(open("/repo/ops/ansible/roles/node-exporter/defaults/main.yml"))
    env = Environment(loader=FileSystemLoader("/repo/ops/ansible/roles/node-exporter/templates"), trim_blocks=True)
    svc = yaml.safe_load(env.get_template("docker-compose.yml.j2").render(**d))["services"]["node-exporter"]
print("IMAGE", svc["image"])
for v in svc.get("volumes", []):
    v = re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", v)  # compose's ${VAR:-default}: the default
    src, dst = v.split(":")[0], v.split(":")[1]
    if src == "/var/lib/node_exporter/textfile":
        print("TEXTFILE", dst)
for c in svc["command"]:
    if c.startswith(("--path.", "--web.listen-address", "--collector.filesystem.mount-points-exclude")):
        continue  # host paths and the listen address are this machine's
    print("ARG", c.replace("$$", "$"))
EOF
  ne_image="$(awk '$1=="IMAGE"{print $2}' "$WORK/ne.args")"
  ne_textfile="$(awk '$1=="TEXTFILE"{print $2}' "$WORK/ne.args")"
  ne_args=()
  while IFS= read -r a; do ne_args+=("$a"); done < <(awk '$1=="ARG"{sub(/^ARG /,""); print}' "$WORK/ne.args")
  mount=()
  [[ -n "$ne_textfile" ]] && mount=(-v "$TEXTFILE:$ne_textfile:ro")
  docker run -d --name "$P-ne" --network "$NET" --network-alias node-exporter "${mount[@]}" \
    "$ne_image" "${ne_args[@]}" --web.listen-address=:9100 >/dev/null
  echo "     image $ne_image; textfile mount: ${ne_textfile:-none}; args: ${ne_args[*]:-none}"

  # Prometheus: the role's pin and every rule file the role copies.
  step "Prometheus loading ops/compose/mgmt-host/monitoring/rules/*.yml and spock-ceiling.yml"
  cat > "$WORK/prometheus.yml" <<'EOF'
global:
  scrape_interval: 5s
  evaluation_interval: 5s
rule_files:
  - /etc/prometheus/rules/*.yml
  - /etc/prometheus/rules-goat-obs/*.yml
alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager:9093"]
scrape_configs:
  - job_name: node
    static_configs:
      - targets: ["node-exporter:9100"]
EOF
  docker run -d --name "$P-prom" --network "$NET" -p "127.0.0.1:$((19090 + SLOT)):9090" \
    -v "$WORK/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
    -v "$REPO/ops/compose/mgmt-host/monitoring/rules:/etc/prometheus/rules:ro" \
    -v "$REPO/ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml:/etc/prometheus/rules-goat-obs/spock-ceiling.yml:ro" \
    "$PROM_IMAGE" --config.file=/etc/prometheus/prometheus.yml >/dev/null
  prom() { curl -fsS "http://127.0.0.1:$((19090 + SLOT))$1"; }
  if ! wait_for 60 prom /-/ready; then
    echo "FAIL $setup: Prometheus did not start"; docker logs "$P-prom" 2>&1 | tail -15; overall=1; continue
  fi
  rules="$(prom /api/v1/rules | python3 -c 'import json,sys; print(sum(len(g["rules"]) for g in json.load(sys.stdin)["data"]["groups"]))')"
  echo "     $rules rules loaded"

  step "drift-watch before any refusal: spock_ceiling_refused_rows 0"
  drift_watch "$TEXTFILE" || echo "     drift-watch exit $? (its stderr above)"
  grep -E '^spock_ceiling_(refused_rows|guard_installed)' "$TEXTFILE/spock_ace_drift.prom" | sed 's/^/     /' || true
  if ! grep -q '^spock_ceiling_refused_rows{' "$TEXTFILE/spock_ace_drift.prom" 2>/dev/null; then
    echo "FAIL $setup: drift-watch wrote no spock_ceiling_refused_rows"; overall=1; continue
  fi
  in_exporter() { docker run --rm --network "$NET" "$HELPER" python3 -c \
    "import urllib.request,sys; t=urllib.request.urlopen('http://node-exporter:9100/metrics').read().decode(); sys.exit(0 if any(l.startswith('spock_ceiling_refused_rows{') for l in t.splitlines()) else 1)"; }
  if ! wait_for 20 in_exporter; then
    echo "FAIL $setup: node-exporter does not serve spock_ceiling_refused_rows (the textfile drift-watch wrote is not read; textfile mount: ${ne_textfile:-none})"
    overall=1; continue
  fi
  echo "     node-exporter serves spock_ceiling_refused_rows"
  in_prom() { prom "/api/v1/query?query=spock_ceiling_refused_rows" | grep -q '"value"'; }
  wait_for 30 in_prom || { echo "FAIL $setup: Prometheus has no spock_ceiling_refused_rows"; overall=1; continue; }
  sleep 12   # two scrapes of the zero, so increase() has a start

  step "a grant refused away from the hub, then drift-watch again"
  echo "     goat_ceiling_refused rows: $(refuse_a_grant)"
  drift_watch "$TEXTFILE" || echo "     drift-watch exit $? (its stderr above)"
  grep -E '^spock_ceiling_refused_rows' "$TEXTFILE/spock_ace_drift.prom" | sed 's/^/     /' || true

  firing() { prom /api/v1/alerts | grep -q '"alertname":"SpockCeilingRefused".*"state":"firing"\|"state":"firing".*"alertname":"SpockCeilingRefused"'; }
  # The alert's rule group sets its own evaluation interval (spock.drift: 60s),
  # so it can take one scrape and one evaluation to fire: wait two of them.
  every="$(prom /api/v1/rules | python3 -c 'import json,sys; print(next(int(g["interval"]) for g in json.load(sys.stdin)["data"]["groups"] if any(r.get("name") == "SpockCeilingRefused" for r in g["rules"])))')"
  echo "     SpockCeilingRefused's group evaluates every ${every}s; waiting up to $((2 * every + 30))s"
  if ! wait_for $((2 * every + 30)) firing; then
    echo "FAIL $setup: SpockCeilingRefused did not fire in Prometheus"; prom /api/v1/alerts | head -c 2000; echo; overall=1; continue
  fi
  echo "     SpockCeilingRefused firing in Prometheus"
  # Delivered means: a body Alertmanager sent to the critical receiver
  # (critical-fanout) holds SpockCeilingRefused firing at severity critical with
  # its peer named. The warning receiver posts to the same capture, so the
  # alert's name alone does not show which route it took.
  delivered() { python3 "$WORK/delivered.py" "$WORK/cap/bodies.jsonl" > "$WORK/delivered.out"; }
  if ! wait_for 90 delivered; then
    echo "FAIL $setup: Alertmanager did not deliver SpockCeilingRefused, severity critical, to critical-fanout"
    sed 's/^/     /' "$WORK/delivered.out"; overall=1; continue
  fi
  sed 's/^/     /' "$WORK/delivered.out"
  echo "PASS $setup: refused grant -> drift-watch -> node-exporter -> Prometheus -> Alertmanager -> critical receiver"
done
exit "$overall"
