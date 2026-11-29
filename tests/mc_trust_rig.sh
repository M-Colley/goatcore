#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# mc_trust_rig.sh — the scheduled mc clients trust the site CA alone, measured
# against real MinIO over TLS with the settings the roles RENDER.
#
# Two MinIO servers on loopback, one with a leaf under the site CA, one with a
# leaf for the same names under another root. That other root is placed in the
# client container's system trust (/etc/ssl/certs) for every case.
#
#   control  plain mc, no settings: the other root's server is ACCEPTED
#            (shows the trap the settings close)
#   (b)      the rendered settings: the other root's server is REFUSED,
#            x509 unknown authority
#   (c)      the rendered settings: the site CA's server is ACCEPTED
#
# for the audit FIFO evictor (files/evict.py's docker argv, the rendered
# evictor.env) and the snapshot mirror (the rendered script's mc_site line and
# the deploy play's environment). Needs docker and openssl. Values are
# synthetic. Run: bash tests/mc_trust_rig.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
W="$(mktemp -d "${TMPDIR:-/tmp}/mc-trust-rig.XXXXXX")"
chmod 755 "$W"
NAMES=()
cleanup() { for n in "${NAMES[@]}"; do docker rm -f "$n" >/dev/null 2>&1 || true; done; rm -rf "$W"; }
trap cleanup EXIT
fail=0
ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }

MC_IMAGE="$(python3 -c 'import yaml,sys; print(yaml.safe_load(open(sys.argv[1]))["audit_fifo_evict_mc_image"])' "$ROOT/ops/ansible/roles/audit-fifo-evict/defaults/main.yml")"
MINIO_IMAGE="$(python3 -c 'import yaml,sys; print(yaml.safe_load(open(sys.argv[1]))["minio_image"])' "$ROOT/ops/ansible/roles/minio/defaults/main.yml")"
USER_=rigadmin
PASS_=rig-synthetic-secret-0001

# --- two roots, one leaf each, same names (127.0.0.1 and localhost) ---
mkca() { openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 \
  -subj "/CN=$1" -keyout "$W/$1.key" -out "$W/$1.crt" \
  -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null; }
mkleaf() { # <ca> <dir>
  mkdir -p "$W/$2"
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=minio" \
    -keyout "$W/$2/private.key" -out "$W/$2/leaf.csr" 2>/dev/null
  printf 'subjectAltName=IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n' > "$W/$2/ext"
  openssl x509 -req -in "$W/$2/leaf.csr" -CA "$W/$1.crt" -CAkey "$W/$1.key" -CAcreateserial \
    -days 2 -extfile "$W/$2/ext" -out "$W/$2/public.crt" 2>/dev/null
  chmod -R a+rX "$W/$2"; chmod 644 "$W/$2/private.key"
}
mkca site-root; mkca other-root
mkleaf site-root certs-site; mkleaf other-root certs-other
chmod 644 "$W"/*.crt

start_minio() { # <name> <certs dir> <port>
  local n="mc-trust-rig-$1-$$"; NAMES+=("$n")
  docker run -d --name "$n" --network host -e MINIO_ROOT_USER=$USER_ -e MINIO_ROOT_PASSWORD=$PASS_ \
    -v "$W/$2:/certs:ro" "$MINIO_IMAGE" server /tmp/data --certs-dir /certs --address "127.0.0.1:$3" \
    --console-address "127.0.0.1:$(( $3 + 1 ))" >/dev/null
}
SITE_PORT=$(( 29000 + RANDOM % 500 * 2 )); OTHER_PORT=$(( SITE_PORT + 1000 ))
start_minio site certs-site $SITE_PORT
start_minio other certs-other $OTHER_PORT
for p in $SITE_PORT $OTHER_PORT; do
  for _ in $(seq 60); do curl -sk "https://127.0.0.1:$p/minio/health/live" -o /dev/null && break; sleep 1; done
done

# The other root in the client's system trust, for every case.
SYSTEM_TRUST=(-v "$W/other-root.crt:/etc/ssl/certs/ca-certificates.crt:ro" -v "$W/other-root.crt:/etc/ssl/certs/other-root.pem:ro")

verdict() { # <label> <want accepted|refused> <rc> <output>
  if [ "$2" = accepted ]; then
    if [ "$3" = 0 ]; then ok "$1: accepted"; else bad "$1: want accepted, rc $3: $(printf '%s' "$4" | tail -c 300)"; fi
  else
    if [ "$3" != 0 ] && printf '%s' "$4" | grep -qi 'unknown authority'; then ok "$1: refused (x509 unknown authority)"
    else bad "$1: want refused with unknown authority, rc $3: $(printf '%s' "$4" | tail -c 300)"; fi
  fi
}

# --- control: plain mc, other root in the system trust ---
set +e
out="$(docker run --rm --network host "${SYSTEM_TRUST[@]}" -e "MC_HOST_r=https://$USER_:$PASS_@127.0.0.1:$OTHER_PORT" \
  --entrypoint mc "$MC_IMAGE" ls r 2>&1)"; rc=$?
set -e
verdict "control (no settings, other root's server)" accepted $rc "$out"

# --- the evictor: evict.py's argv with the rendered env file ---
evictor_case() { # <label> <port> <want>
  local dir="$W/evictor-$2"; mkdir -p "$dir"
  python3 - "$ROOT" "$dir" "$2" "$W/site-root.crt" "$MC_IMAGE" "$USER_" "$PASS_" <<'PY' > "$dir/env"
import jinja2, sys
root, d, port, ca, img, u, p = sys.argv[1:]
t = open(root + "/ops/ansible/roles/audit-fifo-evict/templates/evictor.env.j2").read()
print(jinja2.Environment().from_string(t).render(ansible_managed="rig", audit_fifo_evict_alias="r",
      audit_fifo_evict_endpoint=f"https://127.0.0.1:{port}", audit_fifo_evict_access_key=u,
      audit_fifo_evict_secret=p))
PY
  chmod 644 "$dir/env"
  set +e
  out="$(python3 - "$ROOT" "$dir/env" "$W/site-root.crt" "$MC_IMAGE" "${SYSTEM_TRUST[@]}" <<'PY' 2>&1
import importlib.util, subprocess, sys
root, env, ca, img, *trust = sys.argv[1:]
spec = importlib.util.spec_from_file_location("evict", root + "/ops/ansible/roles/audit-fifo-evict/files/evict.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
argv = {}
real = m.subprocess.Popen
def capture(a, **k):
    argv["a"] = a
    raise SystemExit(0)
m.subprocess.Popen = capture      # m.subprocess IS this process's subprocess module
try:
    m.MC({"env_file": env, "mc_image": img, "ca_path": ca}).command("ls", "r")
except SystemExit:
    pass
finally:
    m.subprocess.Popen = real       # restored, or the run below never starts docker
a = argv["a"]
i = a.index("--entrypoint")
a = a[:i] + trust + a[i:]          # the rig's system-trust injection, nothing else
r = subprocess.run(a, capture_output=True, text=True)
print(r.stdout + r.stderr)
sys.exit(r.returncode)
PY
)"; rc=$?
  set -e
  verdict "$1" "$3" $rc "$out"
}
evictor_case "evictor (b) other root's server" $OTHER_PORT refused
evictor_case "evictor (c) site CA's server" $SITE_PORT accepted

# --- the mirror: the play's environment and the rendered mc_site line ---
mirror_case() { # <label> <port> <want>
  local cfg="$W/mirror-$2/mc" empty="$W/mirror-$2/no-system-certs"
  mkdir -p "$cfg/certs/CAs" "$empty"
  cp "$W/site-root.crt" "$cfg/certs/CAs/site-root.crt"
  chmod -R a+rwX "$W/mirror-$2"; chmod 555 "$empty"
  local line env
  line="$(python3 - "$ROOT" <<'PY'
import jinja2, jinja2.meta, sys
t = open(sys.argv[1] + "/ops/ansible/roles/pubsub-state-repo/templates/pubsub-state-mirror.sh.j2").read()
v = {k: "v" for k in jinja2.meta.find_undeclared_variables(jinja2.Environment().parse(t))}
v.update(pubsub_state_mc_config_dir="/etc/goat/pubsub-state-mirror/mc",
         pubsub_state_mc_no_system_certs_dir="/etc/goat/pubsub-state-mirror/no-system-certs")
print(next(l for l in jinja2.Environment().from_string(t).render(**v).splitlines() if l.startswith("mc_site()")))
PY
)"
  env="$(python3 - "$ROOT" <<'PY'
import jinja2, sys, yaml
play = yaml.safe_load(open(sys.argv[1] + "/ops/ansible/pubsub-state-mirror-deploy.yml"))
def walk(n):
    if isinstance(n, list):
        for x in n: yield from walk(x)
    elif isinstance(n, dict):
        if "Configure mc alias" in str(n.get("name", "")): yield n
        for v in n.values():
            if isinstance(v, (list, dict)): yield from walk(v)
task = next(walk(play))
vals = dict(pubsub_state_mc_config_dir="/etc/goat/pubsub-state-mirror/mc",
            pubsub_state_mc_no_system_certs_dir="/etc/goat/pubsub-state-mirror/no-system-certs")
for k, v in task["environment"].items():
    print(f"{k}={jinja2.Environment().from_string(v).render(**vals)}")
PY
)"
  # The deploy play's `mc alias set`, with the play's environment: the
  # connection check it makes is the first mc run against this server.
  set +e
  out="$(docker run --rm --network host --user "$(id -u):$(id -g)" "${SYSTEM_TRUST[@]}" \
    -v "$cfg:/etc/goat/pubsub-state-mirror/mc" -v "$empty:/etc/goat/pubsub-state-mirror/no-system-certs:ro" \
    --entrypoint env "$MC_IMAGE" $env mc alias set r "https://127.0.0.1:$2" $USER_ $PASS_ 2>&1)"; rc=$?
  set -e
  verdict "$1, play alias set" "$3" $rc "$out"
  # The script's mc_site line. MC_HOST_r names the server, so a missing alias
  # can never turn `ls r` into a listing of the container's own files.
  set +e
  out="$(docker run --rm --network host --user "$(id -u):$(id -g)" "${SYSTEM_TRUST[@]}" \
    -e "MC_HOST_r=https://$USER_:$PASS_@127.0.0.1:$2" \
    -v "$cfg:/etc/goat/pubsub-state-mirror/mc" -v "$empty:/etc/goat/pubsub-state-mirror/no-system-certs:ro" \
    --entrypoint sh "$MC_IMAGE" -c "$line
      mc_site ls r" 2>&1)"; rc=$?
  set -e
  verdict "$1, script mc_site" "$3" $rc "$out"
}
mirror_case "mirror (b) other root's server" $OTHER_PORT refused
mirror_case "mirror (c) site CA's server" $SITE_PORT accepted

if [ "$fail" = 0 ]; then echo "mc_trust_rig: PASS"; else echo "mc_trust_rig: FAIL"; exit 1; fi
