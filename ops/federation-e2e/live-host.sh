#!/usr/bin/env bash
# live-host.sh — the host half of ops/federation-e2e/live.sh. Runs as root on ONE
# sovereign's host; live.sh copies it to /opt/fed-live/live-host.sh and calls one verb
# at a time over SSH. Every verb is idempotent.
#
#   prereqs                       packages and the ansible venv
#   packages                      the apt packages prereqs installs here, one line
#   login      <user>             docker login ghcr.io, the token on stdin
#   images                        the images, by digest: each one already here at its
#                                 digest is used as it is, every other one pulled
#   logout                        docker logout ghcr.io and the credential file removed
#   sovereign  <us> <them> <core> this sovereign's CA, signing key and certificates,
#                                 made here; private keys never leave the host
#   clone      <us> <them> <core> the ops tree from /opt/fed-live/ops.tar.gz becomes this
#                                 sovereign's repository, with its declarations
#   core       <us> <them> <core> the core router and spire-server, on <core> and loopback
#   edge       <us> <them> <listener true|false> <endpoint>
#                                 the operator's profile and federation.toml
#   drive      <us> <them> <avenue> <from> <to>
#                                 the real driver, unmodified
#   put        <path> [mode]      stdin to <path>
#   admit      <us> <them>        phase 10, as an operator does it
#   probe      <us> <them> <name> <cert> <key> <rest port> <zid>
#   responder  <us> <them>        the round-trip responder, beside the core
#   ansible    <args...>          one play through ansible-preflight, as the driver runs it
#   collect    <us> <them>        logs and state for the record, the driver's step logs
#                                 included, on stdout
#   reset                         everything this run made, packages and images kept
#
# Environment: FED_ZENOH_IMAGE, FED_SPIRE_IMAGE, FED_REPUBLISHER_IMAGE (digest-pinned).
set -euo pipefail
VERB="${1:?verb}"; shift
D=/opt/fed-live
K=$D/keys
PY=/opt/goat-ansible/bin/python
# SPIRE's datastore: Postgres, as on a goatnet (the same image lib/engine.sh runs).
SPIRE_DB_IMAGE="postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412"
SPIRE_DB_ADDR=127.0.0.1:15432
die() { echo "live-host: $*" >&2; exit 1; }
need_images() {
  case "${FED_ZENOH_IMAGE:-}${FED_SPIRE_IMAGE:-}" in *@sha256:*@sha256:*) ;; *) die "FED_ZENOH_IMAGE and FED_SPIRE_IMAGE must both be digest-pinned" ;; esac
}
td() { echo "$1.fed.test"; }
# A host that already runs Docker with its compose plugin (Docker's own packages, as
# the docker-engine role installs them) keeps them. Where there is none, Docker's own
# packages are installed as that role installs them: its package list, from Docker's
# repository, under its pinned key. Never Ubuntu's docker.io: it conflicts with them
# when the host later joins a goatnet, whose baseline installs docker-ce.
DOCKER_PACKAGES="docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"
DOCKER_KEY_SHA256=1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570 # the role's docker_engine_apt_key_sha256
packages() {
  local p="wireguard-tools nftables python3-venv git openssl curl jq iproute2 ca-certificates"
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then echo "$p"; else echo "$DOCKER_PACKAGES $p"; fi
}
# Docker's repository, as the docker-engine role writes it: the key kept as downloaded
# and checked against the role's digest, and one source line signed by it.
docker_source() {
  local codename
  install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  echo "$DOCKER_KEY_SHA256  /etc/apt/keyrings/docker.asc" | sha256sum -c --quiet - >/dev/null \
    || die "Docker's apt key is not the one the docker-engine role pins ($DOCKER_KEY_SHA256)"
  codename="$(. /etc/os-release && echo "$VERSION_CODENAME")"
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $codename stable" \
    > /etc/apt/sources.list.d/docker.list
}

# The docker-engine role's credential helper answers for ghcr.io on this host
# (roles/docker-engine/tasks/ghcr-login.yml), so its token is a file in RAM.
GHCR_TOKEN_DIR=/run/goat/registry
ghcr_helper() {
  [ -r /root/.docker/config.json ] &&
    python3 -c 'import json,sys; sys.exit(json.load(open("/root/.docker/config.json")).get("credHelpers", {}).get("ghcr.io") != "goat")' 2>/dev/null
}

case "$VERB" in
prereqs)
  need_images
  [ "$(uname -m)" = x86_64 ] || die "this host is $(uname -m); the goat binaries are x86_64"
  export DEBIAN_FRONTEND=noninteractive
  # Ubuntu's docker.io, from an earlier run, makes way for Docker's own packages.
  if dpkg -s docker.io >/dev/null 2>&1; then
    systemctl stop docker.socket docker containerd >/dev/null 2>&1 || true
    apt-get purge -y -qq docker.io docker-compose-v2 >/dev/null
    apt-get autoremove -y -qq >/dev/null
  fi
  apt-get update -qq
  case " $(packages) " in *" docker-ce "*) docker_source; apt-get update -qq ;; esac
  # shellcheck disable=SC2046 # one package name per word
  apt-get install -y -qq --no-install-recommends $(packages) >/dev/null
  systemctl enable --now docker >/dev/null
  modprobe wireguard || die "no wireguard kernel module on $(uname -r)"
  if [ ! -x /opt/goat-ansible/bin/ansible-playbook ]; then
    python3 -m venv /opt/goat-ansible
    /opt/goat-ansible/bin/pip install -q 'ansible-core>=2.16,<2.21' pyyaml jinja2
  fi
  for b in /opt/goat-ansible/bin/ansible*; do ln -sf "$b" "/usr/local/bin/$(basename "$b")"; done
  for attempt in 1 2 3 4 5; do
    ansible-galaxy collection install -p /usr/share/ansible/collections \
      'ansible.posix:>=1.5.0' 'community.general:>=8.0.0' 'community.docker:>=3.4.0' >/dev/null && break
    [ "$attempt" != 5 ] || die "ansible-galaxy failed five times"
    sleep 20
  done
  goat --version >/dev/null 2>&1 || die "goat does not run here (glibc? the binaries are built on Ubuntu 24.04)"
  goatbuilder --version >/dev/null 2>&1 || die "goatbuilder does not run here"
  echo "prereqs ok: $(. /etc/os-release && echo "$PRETTY_NAME"), kernel $(uname -r), $(docker --version), $(wg --version)"
  ;;

packages)
  packages
  ;;

login)
  # The token arrives on stdin and goes to docker on stdin; it is never an
  # argument. A host whose Docker asks the docker-engine role's credential
  # helper for ghcr.io refuses `docker login` there: the token goes, as the
  # role puts it, into the helper's file in RAM instead.
  if ghcr_helper; then
    (umask 077; mkdir -p "$GHCR_TOKEN_DIR"; { printf '%s\n' "${1:?user}"; cat; printf '\n'; } > "$GHCR_TOKEN_DIR/ghcr.io")
    echo "login ok: ghcr.io as $1 (credential helper)"
  else
    docker login ghcr.io -u "${1:?user}" --password-stdin >/dev/null
    echo "login ok: ghcr.io as $1"
  fi
  ;;

images)
  need_images
  case "${FED_REPUBLISHER_IMAGE:-}" in *@sha256:*) ;; *) die "FED_REPUBLISHER_IMAGE must be digest-pinned" ;; esac
  # A reference by digest names one content: docker finds it here only at that digest.
  for img in "$FED_ZENOH_IMAGE" "$FED_SPIRE_IMAGE" "$FED_REPUBLISHER_IMAGE" "$SPIRE_DB_IMAGE"; do
    if docker image inspect "$img" >/dev/null 2>&1; then echo "present: $img"; else docker pull -q "$img" >/dev/null; echo "pulled: $img"; fi
  done
  echo "images ok: $FED_ZENOH_IMAGE, $FED_SPIRE_IMAGE, $FED_REPUBLISHER_IMAGE"
  ;;

logout)
  # With the role's helper, the Docker config is the role's and stays: only the
  # token this harness wrote goes.
  if ghcr_helper; then
    rm -f "$GHCR_TOKEN_DIR/ghcr.io"
  else
    docker logout ghcr.io >/dev/null 2>&1 || true
    rm -f /root/.docker/config.json
  fi
  echo "logout ok"
  ;;

sovereign)
  us="$1" them="$2" core="$3"
  install -d -m 0700 "$K"; cd "$K"
  if [ ! -f ca.pem ]; then
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
      -keyout ca-key.pem -out ca.pem -days 30 -subj "/O=$us/OU=offline-ca/CN=$us Root CA" 2>/dev/null
    openssl genpkey -algorithm ed25519 -out signing.pem 2>/dev/null
    openssl pkey -in signing.pem -outform DER 2>/dev/null | tail -c 32 | od -An -tx1 | tr -d ' \n' > signing.key
    openssl pkey -in signing.pem -pubout -outform DER 2>/dev/null | tail -c 32 | base64 | tr -d '\n' > signing.pub
  fi
  leaf() { # name CN SAN EKU
    [ -f "$1.pem" ] && return 0
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$1-key.pem" -out "$1.csr" -subj "/CN=$2" 2>/dev/null
    printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=%s\n' "$3" "$4" > "$1.ext"
    openssl x509 -req -in "$1.csr" -CA ca.pem -CAkey ca-key.pem -CAserial ca.srl -CAcreateserial \
      -out "$1.pem" -days 30 -extfile "$1.ext" 2>/dev/null
    rm -f "$1.csr" "$1.ext"
  }
  leaf profile "operator-$us" "URI:spiffe://$(td "$us")/operator" clientAuth
  leaf core "core-$us" "DNS:core-$us,IP:$core" serverAuth,clientAuth
  # A name this CA can mint and the agreement never named, and the far core's name.
  leaf forged "fed.$us.forged.01" "DNS:fed.$us.forged.01" clientAuth
  leaf impersonate "core-$them" "DNS:core-$them" clientAuth
  chmod 0600 ./*key.pem signing.pem signing.key
  cat signing.pub
  ;;

clone)
  us="$1" them="$2" core="$3"; need_images
  [ -f "$D/ops.tar.gz" ] || die "no $D/ops.tar.gz"
  rm -rf /srv/goat.git /opt/goat "$D/src"; install -d "$D/src"
  tar -xzf "$D/ops.tar.gz" -C "$D/src"
  git -C "$D/src" init -q -b main
  # The repository is removed below once cloned: no detached auto gc may still be writing in it
  # (a commit starts one, and on a slow disk it outlives the clones).
  git -C "$D/src" config gc.auto 0
  git -C "$D/src" config user.name "$us operator"; git -C "$D/src" config user.email "ops@$us.test"
  "$PY" "$D/src/ops/federation-e2e/overlay.py" "$D/src" "$us" "$them" 0 "$FED_ZENOH_IMAGE" \
    --core-addr "$core" --spire-listen "$core" --local --republisher-image "${FED_REPUBLISHER_IMAGE:-}"
  # The edge peering plays require the host firewall baseline (GB-279). This machine holds
  # the sovereign's edge and its core together (the README's departure), so one edge rule
  # set covers the host: the plays run here (ansible_connection=local, 127.0.0.1), the run
  # is driven over SSH from FED_DRIVER_SOURCE (live.sh passes the session's source, so the
  # rule set keeps the driver in), and the core's sockets on the host-local core address
  # are closed on purpose: the edge reaches them over lo. The core play leaves the edge's
  # baseline alone (roles/goat-host-firewall/tasks/off.yml).
  [ -n "${FED_DRIVER_SOURCE:-}" ] || die "FED_DRIVER_SOURCE is empty: the host firewall baseline would shut out the session driving this run"
  case "$FED_DRIVER_SOURCE" in *:*) drv="$FED_DRIVER_SOURCE/128" ;; *) drv="$FED_DRIVER_SOURCE/32" ;; esac
  install -d "$D/src/ops/ansible/group_vars/peering_edges"
  cat > "$D/src/ops/ansible/group_vars/peering_edges/host-firewall.yml" <<FW
# The host firewall baseline on $us's peering edge, which also holds its core (live-host.sh).
goat_host_firewall_baseline: true
goat_host_firewall_management_sources:
  - "127.0.0.1/32"   # the plays run on this machine
  - "$drv"   # the session driving this run (live.sh)
goat_host_firewall_closed_listeners:
  - "tcp/7447"   # the core router, on the host-local core address $core
  - "udp/7446"   # its zenoh scouting socket
  - "tcp/8081"   # the SPIRE server's agent API: no agent joins in this run
  - "tcp/8444"   # the SPIRE bundle endpoint on $core, which the edge's forward reaches over lo
FW
  git -C "$D/src" add -A; git -C "$D/src" commit -q -m "$us: this sovereign's tree and its declarations for the peering"
  git clone -q --bare "$D/src" /srv/goat.git
  git clone -q /srv/goat.git /opt/goat
  git -C /opt/goat config user.name "$us operator"; git -C /opt/goat config user.email "ops@$us.test"
  rm -rf "$D/src"
  git -C /opt/goat log -1 --format='clone ok: %h %s'
  ;;

core)
  us="$1" them="$2" core="$3"; need_images
  # The core's address exists on this host alone: a dummy interface, so nothing off the
  # host reaches it, and the edge container reaches it through the host.
  cat > /etc/systemd/system/fed-live-core-addr.service <<UNIT
[Unit]
Description=The federation run's core address ($core), host-local
Before=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'ip link show fed-core0 >/dev/null 2>&1 || ip link add fed-core0 type dummy; ip addr replace $core/32 dev fed-core0; ip link set fed-core0 up'
ExecStop=/sbin/ip link del fed-core0
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload; systemctl enable --now fed-live-core-addr.service >/dev/null
  install -d -m 0755 /etc/goat-core
  sed "s/__THEM__/$them/g; s/__US__/$us/g; s/__CORE_LISTEN__/$core/; s/__CORE_REST__/127.0.0.1/" \
    /opt/goat/ops/federation-e2e/core-seed.json5 > "$D/core-seed.json5"
  [ -f /etc/goat-core/config.json5 ] || cp "$D/core-seed.json5" /etc/goat-core/config.json5
  install -m 0644 "$K/ca.pem" /etc/goat-core/ca.pem
  [ -f /etc/goat-core/core.pem ] || { install -m 0644 "$K/core.pem" /etc/goat-core/core.pem; install -m 0644 "$K/core-key.pem" /etc/goat-core/core-key.pem; }
  docker rm -f goat-zenoh "$us-zenoh-router" >/dev/null 2>&1 || true
  docker run -d --name "$us-zenoh-router" --label org.goat.component=zenoh-core --restart unless-stopped --network host \
    -e RUST_LOG=zenoh=info,zenoh::net::routing::interceptor::access_control=trace \
    -v /etc/goat-core:/etc/goat-core:ro "$FED_ZENOH_IMAGE" -c /etc/goat-core/config.json5 >/dev/null
  install -d -m 0755 /opt/spire/config; install -d -o 1000 -g 1000 -m 0750 /opt/spire/data /opt/spire/data/server
  # The datastore: Postgres on host loopback ($SPIRE_DB_ADDR), its data and password kept
  # under /opt/spire across runs, as the server's own data is.
  install -d -m 0700 /opt/spire/db
  [ -s /opt/spire/db.pw ] || (umask 077; "$PY" -c 'import secrets; print(secrets.token_hex(16))' > /opt/spire/db.pw)
  SPIRE_DB_PASSWORD="$(cat /opt/spire/db.pw)"; export SPIRE_DB_PASSWORD
  docker rm -f spire-db >/dev/null 2>&1 || true
  docker run -d --name spire-db --restart unless-stopped --network host -e "POSTGRES_PASSWORD=$SPIRE_DB_PASSWORD" -e POSTGRES_DB=spire \
    -v /opt/spire/db:/var/lib/postgresql/data "$SPIRE_DB_IMAGE" -c listen_addresses=127.0.0.1 -c "port=${SPIRE_DB_ADDR##*:}" >/dev/null
  for _ in $(seq 1 60); do docker exec spire-db pg_isready -U postgres -d spire -h 127.0.0.1 -p "${SPIRE_DB_ADDR##*:}" >/dev/null 2>&1 && break; sleep 1; done
  # On the host network the server listens on the host port roles/spire publishes the
  # bundle endpoint on (spire_federation_bundle_host_port, 8444), which the edge's
  # inbound forward reaches.
  SPIRE_DB_ADDR="$SPIRE_DB_ADDR" "$PY" /opt/goat/ops/federation-e2e/render-spire.py /opt/goat/ops/ansible/roles/spire/templates/server.conf.j2 \
    "$(td "$us")" /opt/spire/config/server.conf "$core" 8444
  docker rm -f spire-server >/dev/null 2>&1 || true
  docker run -d --name spire-server --restart unless-stopped --network host -e SPIRE_DB_PASSWORD \
    -v /opt/spire/config:/opt/spire/config:ro -v /opt/spire/data:/opt/spire/data \
    "$FED_SPIRE_IMAGE" -config /opt/spire/config/server.conf -expandEnv >/dev/null
  for _ in $(seq 1 30); do
    if docker exec spire-server /opt/spire/bin/spire-server healthcheck >/dev/null 2>&1; then echo "core ok: zenohd on $core:7447, REST on 127.0.0.1:8000, spire-server healthy"; exit 0; fi
    sleep 2
  done
  docker logs spire-server 2>&1 | tail -20; die "spire-server did not become healthy"
  ;;

edge)
  us="$1" them="$2" listener="$3" endpoint="$4"
  p=/root/.goat/contexts/default; w="/var/lib/goat-federation/$them"
  install -d -m 0700 /root/.goat /root/.goat/contexts "$p"
  install -m 0644 "$K/profile.pem" "$p/mtls.cert.pem"
  install -m 0644 "$K/ca.pem" "$p/ca-roots.pem"
  cat > "$p/federation.toml" <<TOML
sovereign_id = "$us"
term_days    = 30
cut_contact  = "fed-ops@$us.test"

[transport]
interface            = "wg-fed0"
endpoint             = "$endpoint"
listener             = $listener
proposed_link_subnet = "169.254.77.0/31"
measured_mtu         = 1380

[data]
release                  = ["release/all/**", "release/$them/**"]
accept_hz                = 100
accept_bytes_per_message = 1048576
accept_distinct_keys     = 5000
TOML
  install -d -m 0755 /var/lib/goat-federation "$w" "$w/pki"
  install -m 0644 "$K/ca.pem" "$w/pki/our-ca.pem"
  echo "edge ok: $us, listener=$listener, endpoint $endpoint"
  ;;

drive)
  us="$1" them="$2" avenue="$3" from="$4" to="$5"
  export FED_WORK="/var/lib/goat-federation/$them" FED_SIGNING_KEY="$K/signing.key"
  export FED_CA_CERT="$K/ca.pem" FED_CA_KEY="$K/ca-key.pem" FED_CORE_CN="core-$us"
  FED_CORE_SAN="$(openssl x509 -in "$K/core.pem" -noout -ext subjectAltName | grep -oE 'IP Address:[0-9.]+' | cut -d: -f2)"
  export FED_CORE_SAN GOAT_AWS_MODE=none GOAT_BIN=/usr/local/bin/goat GOAT_ANSIBLE_TRUNK_REMOTE=origin HOME=/root
  # The harness places each side's package and CA itself; phase 5 runs without a directory.
  export FED_NO_DIRECTORY=1
  cd /opt/goat
  case "$avenue" in
    goatbuilder) exec goatbuilder -C /opt/goat --yes federate "$them" --as "$us" --from "$from" --to "$to" ;;
    script)      exec ops/scripts/peering-standup.sh "$them" --as "$us" --from "$from" --to "$to" ;;
    *) die "unknown avenue $avenue" ;;
  esac
  ;;

put)
  install -d "$(dirname "$1")"; cat > "$1"; chmod "${2:-0644}" "$1"
  ;;

admit)
  us="$1" them="$2"; w="/var/lib/goat-federation/$them"
  want="$(python3 -c 'import json,sys; ag=json.load(open(sys.argv[1])); print([p["ca_fingerprint"] for p in ag["parties"] if p["sovereign_id"]==sys.argv[2]][0])' "$w/agreement.json" "$them")"
  got="sha256:$(openssl x509 -in "$w/theirs-ca.pem" -outform DER | sha256sum | cut -d' ' -f1)"
  [ "$want" = "$got" ] || die "$them's CA does not match the agreement: $got, agreed $want"
  install -m 0644 "$w/theirs-ca.pem" "$w/pki/partner-ca.pem"
  python3 /opt/goat/ops/ansible/roles/goat-zenoh/files/acl-assemble.py assemble --seed "$D/core-seed.json5" \
    --org "$w/applied/ops/federation/acl/$them-fragment.json5" --out /etc/goat-core/config.json5
  install -m 0644 "$w/pki/core.pem" /etc/goat-core/core.pem
  install -m 0644 "$w/pki/core-key.pem" /etc/goat-core/core-key.pem
  docker restart "$us-zenoh-router" >/dev/null
  echo "admit ok: $them's CA matches $want; fragment spliced; core restarted on the minted certificate"
  ;;

probe)
  us="$1" them="$2" name="$3" cert="$4" key="$5" port="$6" zid="$7"; w="/var/lib/goat-federation/$them"; dir="/etc/fed-probe-$name"
  far="$(python3 -c 'import json,sys,ipaddress as i; ag=json.load(open(sys.argv[1])); h=list(i.ip_network(ag["transport"]["link_subnet"])); ps=[p["sovereign_id"] for p in ag["parties"]]; print(h[ps.index(sys.argv[2])])' "$w/agreement.json" "$them")"
  install -d -m 0755 "$dir"
  sed "s/__FAR_LINK_IP__/$far/; s/__REST_ADDR__/127.0.0.1/; s/__REST_PORT__/$port/; s/__ZID__/$zid/" \
    /opt/goat/ops/federation-e2e/probe.json5 > "$dir/config.json5"
  install -m 0644 "$w/pki/partner-ca.pem" "$dir/far-ca.pem"
  install -m 0644 "$cert" "$dir/cert.pem"; install -m 0644 "$key" "$dir/key.pem"
  docker rm -f "fed-probe-$name" >/dev/null 2>&1 || true
  docker run -d --name "fed-probe-$name" --network host --restart on-failure -v "$dir:/probe:ro" \
    -e RUST_LOG=zenoh=info "$FED_ZENOH_IMAGE" -c /probe/config.json5 >/dev/null
  for _ in $(seq 1 30); do curl -s -m 2 -o /dev/null "http://127.0.0.1:$port/@/**" && { echo "probe $name ok on 127.0.0.1:$port"; exit 0; }; sleep 2; done
  docker logs "fed-probe-$name" 2>&1 | tail -20; die "probe $name did not come up"
  ;;

responder)
  us="$1" them="$2"
  install -m 0755 /opt/goat/ops/federation/roundtrip/responder.py /usr/local/bin/fed-responder.py
  systemctl stop fed-live-responder >/dev/null 2>&1 || true
  systemctl reset-failed fed-live-responder >/dev/null 2>&1 || true
  systemd-run --quiet --unit fed-live-responder python3 /usr/local/bin/fed-responder.py "from/$them" "release/all"
  echo "responder ok: answers from/$them under release/all, crossing as from/$us/all"
  ;;

ansible)
  cd /opt/goat/ops/ansible
  exec env GOAT_AWS_MODE=none GOAT_ANSIBLE_TRUNK_REMOTE=origin ../scripts/with-aws none -- ../scripts/ansible-preflight.sh "$@"
  ;;

collect)
  us="$1" them="$2"
  echo "=== wg"; wg show wg-fed0 2>&1 | grep -v 'private key' || true
  echo "=== wg state"; cat /var/log/goat-peering-wg-wg-fed0-state.json 2>&1 || true
  echo "=== edge router"; docker logs "goat-zenoh-edge-$them" 2>&1 | tail -400 || true
  echo "=== core router"; docker logs "$us-zenoh-router" 2>&1 | tail -200 || true
  echo "=== spire-server"; docker logs spire-server 2>&1 | tail -100 || true
  # The driver's log of every step, whole: its own output shows a failed task's first
  # 200 characters and names these files, which stay on the host.
  for f in /root/.goat/state/runs/*/logs/*.log; do [ -f "$f" ] && { echo "=== $f"; cat "$f"; }; done || true
  echo "=== host"; . /etc/os-release; echo "$PRETTY_NAME $(uname -r)"
  ;;

reset)
  # The bundle units carry the partner's name (goat-peering-bundle-in-<partner>.socket):
  # every one is matched, loaded or with its unit file already gone.
  systemctl stop fed-live-responder fed-live-core-addr.service 'goat-peering-bundle-*' \
    'goat-peering-wg@wg-fed0.service' >/dev/null 2>&1 || true # oss-allow: systemd unit instance, not a mailbox
  # disable takes no glob: the bundle units are disabled by the names systemd lists,
  # and the .wants links of any whose unit file is already gone are removed below.
  # list-unit-files exits 1 when nothing matches (a clean host): that is no units, not a failure.
  bundles="$(systemctl list-unit-files --no-legend 'goat-peering-bundle-*' 2>/dev/null | awk '{print $1}' || true)"
  systemctl disable fed-live-core-addr.service $bundles 'goat-peering-wg@wg-fed0.service' >/dev/null 2>&1 || true # oss-allow: systemd unit instance, not a mailbox
  ids="$( { docker ps -aq --filter name=goat-zenoh --filter name=spire-server --filter name=spire-db --filter name=fed-probe- --filter name=goat-fed-republisher; docker ps -aq --filter label=org.goat.component=zenoh-core; } 2>/dev/null | sort -u || true)"
  [ -z "$ids" ] || docker rm -f $ids >/dev/null
  for c in /opt/goat-zenoh-edge-*; do [ -d "$c" ] && (cd "$c" && docker compose down -v >/dev/null 2>&1 || true); done
  ip link del wg-fed0 >/dev/null 2>&1 || true
  ip link del fed-core0 >/dev/null 2>&1 || true
  for t in $(nft list tables 2>/dev/null | awk '/goat_peering/{print $3}'); do nft delete table inet "$t"; done
  rm -rf /var/lib/goat-federation /etc/goat-core /opt/spire /etc/goat-zenoh-edge-* /opt/goat-zenoh-edge-* \
    /etc/goat-peering-wg /etc/fed-probe-* /root/.goat /opt/goat /srv/goat.git "$K" \
    /etc/systemd/system/goat-peering-bundle-* /etc/systemd/system/*.wants/goat-peering-bundle-* \
    /var/log/goat-peering-wg-* /etc/systemd/system/fed-live-core-addr.service
  systemctl daemon-reload; systemctl reset-failed >/dev/null 2>&1 || true
  echo "reset ok"
  ;;

*) die "unknown verb $VERB" ;;
esac
