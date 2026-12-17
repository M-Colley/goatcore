#!/usr/bin/env bash
# engine.sh — the federation e2e's images, names and functions, sourced by run.sh.
# Moved unchanged from run.sh; run.sh's header says what the run proves.
# It reads the globals run.sh sets: HERE, REPO, WORK, RECORD, GOAT, GB, KEEP, ONLY.
#
# What it creates is named from the variables below, so that several runs share one Docker
# daemon without touching each other's containers or networks. Set them before sourcing:
#   SRC              the goatcore tree under test: its scripts, roles, driver, and the clone
#                    each sovereign gets (default REPO, the harness's own checkout)
#   FE2E_PARTIES     up to four sovereign ids, in order A B C D (default: ${A} ${B} ${C})
#   FE2E_HOST_PREFIX container hosts are <prefix>-<sovereign>-core|edge (default fed)
#   FE2E_NET_PREFIX  networks <prefix>-<sovereign>, <prefix>-boundary, and the directory's
#                    containers <prefix>-directory[-tls] (default fed-e2e)
#   FE2E_NET_BASE    the first two octets of the run's /24s (default 10.77)
#   FE2E_LAB         the value of label org.goat.fe2e.lab on all of it (default fed-e2e)
#   FE2E_HOST_IMAGE, FE2E_RP_TAG   the host image and the republisher's local tag
#   FE2E_SALTLICK_IMAGE the peering directory's image (default the pinned saltlick release)
#   FE2E_CORE        how each sovereign's core router is deployed (default hand):
#                    hand  `docker run` from core-seed.json5; phase 10 splices the fragment
#                          with acl-assemble.py and restarts the container
#                    role  the ref's own goat-zenoh role (zenoh-deploy.yml), run from the
#                          sovereign's clone on its edge host against the core host over
#                          ssh, as an operator runs it; phase 10 declares the peering in
#                          group_vars, places the fragment where the role splices it, and
#                          redeploys (core_deploy, admit_by_role)
#   FE2E_CORE_IDENTITY  with FE2E_CORE=role, the role's zenoh_identity_model (default
#                    per-vendor): per-vendor keeps an org fragment the role splices into its
#                    seed; slot-pool (per-uuid-slot-pool) keeps none, the role rendering the
#                    whole access control from its declarations, a partner's rules from
#                    zenoh_sovereign_peerings
#   FE2E_DRIVER      where each sovereign's operator runs the driver (default edge):
#                    edge       on the edge host, inventory edge at 127.0.0.1
#                    workspace  on a third host <prefix>-<sovereign>-ops, the operator's
#                               machine: on the sovereign's internal network only, holding
#                               the clone, goat, goatbuilder, the goat context, the working
#                               directory and the ssh key; the inventory names the edge and
#                               the core by their addresses. A unit sets it before setup_hosts.
#   FE2E_PARTNER     where each sovereign's federation partner is (default lab):
#                    lab       both parties in this lab, as every unit but solo runs them
#                    external  the partner is outside the lab (units/solo.sh): setup_hosts
#                              creates only the parties that have partners (the lab
#                              sovereign's core and edge), no peering directory and no
#                              isolation checks; the edge offers FE2E_SOLO_PUBLIC_ADDR,
#                              and reaches the partner through the docker bridge's NAT,
#                              through FE2E_SOLO_WAN (a docker network, attached at
#                              FE2E_SOLO_WAN_IP: a stand-in for the internet), or listens
#                              on FE2E_SOLO_PUBLISH, a UDP port the machine publishes
#                              (docker -p on the edge host). See solo_endpoint below.
SRC="${SRC:-$REPO}"
read -r A B C D <<<"${FE2E_PARTIES:-pasture meadow paddock}"
PARTIES="$A $B ${C:-} ${D:-}"
HP="${FE2E_HOST_PREFIX:-fed}"; NP="${FE2E_NET_PREFIX:-fed-e2e}"; NB="${FE2E_NET_BASE:-10.77}"
LAB="${FE2E_LAB:-fed-e2e}"
LABEL=(--label "org.goat.fe2e.lab=$LAB")
# A runner's docker may set proxies (~/.docker/config.json `proxies`, the CI failover cache
# from .github/actions/apt-failover) that docker puts into every container it starts. The lab's
# hosts and the directory reach nothing upstream during a scenario, and their own traffic (REST
# probes, the directory, the peers) must never go through a cache: they start with none.
NOPROXY=(-e HTTP_PROXY= -e HTTPS_PROXY= -e FTP_PROXY= -e NO_PROXY= -e http_proxy= -e https_proxy= -e ftp_proxy= -e no_proxy=)
FE2E_CORE="${FE2E_CORE:-hand}"
FE2E_DRIVER="${FE2E_DRIVER:-edge}"
FE2E_PARTNER="${FE2E_PARTNER:-lab}"
case "$FE2E_PARTNER" in lab|external) ;; *) echo "engine: FE2E_PARTNER must be lab or external, not '$FE2E_PARTNER'" >&2; exit 2 ;; esac
case "$FE2E_CORE" in hand|role) ;; *) echo "engine: FE2E_CORE must be hand or role, not '$FE2E_CORE'" >&2; exit 2 ;; esac
FE2E_CORE_IDENTITY="${FE2E_CORE_IDENTITY:-per-vendor}"
case "$FE2E_CORE_IDENTITY" in per-vendor|slot-pool) ;; *) echo "engine: FE2E_CORE_IDENTITY must be per-vendor or slot-pool, not '$FE2E_CORE_IDENTITY'" >&2; exit 2 ;; esac
export SRC A B C D PARTIES HP NP NB LAB FE2E_CORE FE2E_CORE_IDENTITY FE2E_DRIVER FE2E_PARTNER
# The host firewall baseline's values (gen_sovereign, units/nodesec.sh).
# shellcheck source=lib/hostfw.sh
. "$HERE/lib/hostfw.sh"
# The fleet image, by digest, and the SPIRE release the fleet pins: the `spire`
# component's value of record in ops/pins/fleet-pins.yaml, which every checkout carries
# (a public one declares no goatnet there, but keeps every component). Both pull
# anonymously.
ZENOH_IMAGE="ghcr.io/usareur-af/zenoh-pqc@sha256:9fb150ceb2a6cf1166aed1a33a9ce78f487a337eb1c97269fb324d366771f0fe"
SPIRE_IMAGE="$(python3 -c 'import sys, yaml; print(str(((yaml.safe_load(open(sys.argv[1])).get("components") or {}).get("spire") or {}).get("fleet") or "").replace("{{ ghcr_org }}", "usareur-af"))' "$SRC/ops/pins/fleet-pins.yaml" 2>/dev/null || true)"
[[ "$SPIRE_IMAGE" =~ ^ghcr\.io/(spiffe/spire-server|usareur-af/goat-spire-server-fips):[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]] || { echo "run.sh: ops/pins/fleet-pins.yaml declares no digest-pinned SPIRE image (components.spire.fleet)" >&2; exit 2; }
HOST_IMAGE="${FE2E_HOST_IMAGE:-fed-e2e-host}"
# The peering directory both edges reach, and the TLS front that issues its certificate
# from a local CA: saltlick refuses a pointer whose package_url is not https. The pinned
# release by default: the image index ops/release/saltlick.pin names (SALTLICK_IMAGE),
# the one place the tested saltlick release is written. It is read from this harness's
# own checkout, not from the source under test, which may be a commit from before the
# file. FE2E_SALTLICK_IMAGE names another (env --directory-ref builds one from a saltlick
# commit).
SALTLICK_PINNED="$(sed -n 's/^SALTLICK_IMAGE=//p' "$REPO/ops/release/saltlick.pin" 2>/dev/null || true)"
[[ "$SALTLICK_PINNED" =~ ^ghcr\.io/usareur-af/saltlick@sha256:[0-9a-f]{64}$ ]] || { echo "run.sh: ops/release/saltlick.pin names no digest-pinned saltlick image (SALTLICK_IMAGE)" >&2; exit 2; }
SALTLICK_IMAGE="${FE2E_SALTLICK_IMAGE:-$SALTLICK_PINNED}"
# SPIRE's datastore: Postgres, as on a goatnet (ops/spire-fips/tests/probe.sh runs the same).
SPIRE_DB_IMAGE="postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412"
DIRECTORY_TLS_IMAGE="caddy@sha256:c3d7ee5d2b11f9dc54f947f68a734c84e9c9666c92c88a7f30b9cba5da182adb"
DIRECTORY_IP="$NB.3.40"; export DIRECTORY_IP
# The republisher, built from this checkout and loaded into each core host's dockerd.
# The role takes its content-addressed id (`sha256:<64 hex>`), as immutable as a
# registry digest, until the published image is pinned in ops/pins/fleet-pins.yaml.
RP_TAG="${FE2E_RP_TAG:-fed-e2e-republisher}"
RP_IMAGE=""
# The id a host's own dockerd gives an image loaded with `docker save | docker load`: the
# image's config digest. The runner's .Id is that digest only on the classic image store;
# with the containerd image store (Docker 29 defaults) it is the manifest digest instead.
image_config_id() { # $1 image reference -> sha256:<config digest>
  docker save "$1" | tar -xO manifest.json | python3 -c 'import json,sys; c=json.load(sys.stdin)[0]["Config"]; print("sha256:" + c.split("/")[-1].split(".")[0])'
}
ACL_ASSEMBLE="$SRC/ops/ansible/roles/goat-zenoh/files/acl-assemble.py"
REC="$REPO/ops/e2e/rec.py"
FAILS=0
rec() { python3 "$REC" "$@" || FAILS=$((FAILS + 1)); }
# A declared input of the run that could not be reached, or an environment the run cannot
# start in: exit 69 (EX_UNAVAILABLE) with "environment:", never read as a failure of the tree
# under test (docs/design/ci-results-follow-inputs.md, rule 1).
FE2E_EXIT_ENVIRONMENT=69
env_fault() {
  echo "environment: $*" >&2
  [ -z "${RECORD:-}" ] || printf 'environment: %s\n' "$*" >> "$RECORD/stopped.reason"
  exit "$FE2E_EXIT_ENVIRONMENT"
}
say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { echo "run.sh: $*" >&2; exit 1; }
other() { [ "$1" = "$A" ] && echo "$B" || echo "$A"; }
# A party's place in the run's party list (PARTIES, set once when the engine loads), so the
# names and addresses below hold even where a unit shadows A and B for one side.
party_pos() { local i=0 p; for p in $PARTIES; do i=$((i + 1)); [ "$p" = "$1" ] && { echo "$i"; return 0; }; done; return 1; }
octet() { case "$(party_pos "$1")" in 1) echo 1 ;; 2) echo 2 ;; 3) echo 4 ;; 4) echo 5 ;; esac; }
core_ip() { echo "$NB.$(octet "$1").10"; }
edge_ip() { echo "$NB.$(octet "$1").20"; }
ops_ip() { echo "$NB.$(octet "$1").30"; }
# The host the sovereign's driver runs on, where its clone, goat context and working
# directory (/var/lib/goat-federation/<them>) are (FE2E_DRIVER).
drv_host() {
  case "$FE2E_DRIVER" in
    edge) echo "$HP-$1-edge" ;;
    workspace) echo "$HP-$1-ops" ;;
    *) echo "engine: FE2E_DRIVER must be edge or workspace, not '$FE2E_DRIVER'" >&2; return 2 ;;
  esac
}
boundary_ip() { case "$(party_pos "$1")" in 1) echo "$NB.3.11" ;; 2) echo "$NB.3.12" ;; 3) echo "$NB.3.13" ;; 4) echo "$NB.3.14" ;; esac; }
td() { echo "$1.fed.test"; }

# EVERY PER-PEERING VALUE IS A FUNCTION OF THE PAIR. A party's partners, in order, are
# P_<party>; its first peering keeps every role default, and each later one gets the
# values two peerings cannot share on one edge host and one core host.
partners() { local v="P_$1"; echo "${!v:-}"; }
set_partners() { printf -v "P_$1" '%s' "$2"; export "P_$1"; } # $1 party, $2 its partners in order
for _p in $PARTIES; do set_partners "$_p" ""; done; NODIR=""; PERCP=""
pidx() { # $1 us, $2 them: the position of the peering among ours
  local i=0 t
  for t in $(partners "$1"); do [ "$t" = "$2" ] && { echo "$i"; return 0; }; i=$((i + 1)); done
  echo "run.sh: $2 is not a partner of $1" >&2; return 1
}
iface() { echo "wg-fed$(pidx "$1" "$2")"; }
wgport() { echo $((51820 + $(pidx "$1" "$2"))); }
spire_out() { echo $((18443 + $(pidx "$1" "$2"))); }
rp_metrics() { echo $((9310 + $(pidx "$1" "$2"))); }
probe_port() { echo $(($3 + 10 * $(pidx "$1" "$2"))); } # $3 the base: 8101 agreed, 8102 forged, 8103 impersonate
ctx_of() { [ "$(pidx "$1" "$2")" = 0 ] && echo default || echo "$2"; }
pair_subnet() {
  # One /31 per pair, the same from either side.
  local i j t
  i="$(octet "$1")"; j="$(octet "$2")"; [ "$i" -gt "$j" ] && { t="$i"; i="$j"; j="$t"; }
  case "$i:$j" in
    1:2) echo 169.254.77.0/31 ;; 1:4) echo 169.254.78.0/31 ;; 2:4) echo 169.254.79.0/31 ;;
    1:5) echo 169.254.80.0/31 ;; 2:5) echo 169.254.81.0/31 ;; *) echo 169.254.82.0/31 ;;
  esac
}
nodir() { case " $NODIR " in *" $1:$2 "*) return 0 ;; *) return 1 ;; esac; }
# Pairs whose script-avenue drive publishes one directory package per partner
# (FED_DIRECTORY_PER_COUNTERPARTY=1 for peering-standup.sh). goatbuilder does so by default,
# and nothing sets the variable for it.
percp() { case " $PERCP " in *" $1:$2 "*) return 0 ;; *) return 1 ;; esac; }
partner_list() { # the parties in this scenario
  local s; for s in $PARTIES; do [ -n "$(partners "$s")" ] && echo "$s"; done; return 0
}

NETS=("$NP-boundary"); HOSTS=()
# The workspace host is listed whether or not FE2E_DRIVER starts it, so teardown removes it.
for _p in $PARTIES; do NETS+=("$NP-$_p"); HOSTS+=("$HP-$_p-core" "$HP-$_p-edge" "$HP-$_p-ops"); done
DIRECTORY=("$NP-directory" "$NP-directory-tls")
teardown() {
  local net i
  docker rm -f -v "${HOSTS[@]}" "${DIRECTORY[@]}" >/dev/null 2>&1 || true
  # A host whose own Docker is slow to stop can still hold a network when rm returns; wait for
  # each network to go, and say which one did not, instead of failing later on "already exists".
  for net in "${NETS[@]}"; do
    for i in $(seq 1 30); do
      docker network inspect "$net" >/dev/null 2>&1 || break
      docker network rm "$net" >/dev/null 2>&1 && break
      sleep 2
    done
    if docker network inspect "$net" >/dev/null 2>&1; then
      echo "teardown: network $net is still there after 60 s; held by: $(docker network inspect -f '{{range .Containers}}{{.Name}} {{end}}' "$net" 2>/dev/null)" >&2
      return 1
    fi
  done
}
# The REST relays are the lab's, for this run only (core_rest_relay). They are stopped on
# every end of the run (a die, the watchdog, a signal), before the teardown, on every core
# host of this run (its own HOSTS, never a name match, so a lab beside it under another
# FE2E_HOST_PREFIX keeps its relays), so a lab kept after a failed run (KEEP=1) holds no listener the
# deployment never had.
# RELAY_RUNNING, run inside a core host: true when /run/fe2e-rest-relay.pid names a live
# process running the relay script (its first argument), with its pid in $p. A pid file left by a
# container restart may name a dead pid or another process; that one is never killed.
# shellcheck disable=SC2016 # expanded inside the core host
RELAY_RUNNING='p=$(cat /run/fe2e-rest-relay.pid 2>/dev/null) && [ -n "$p" ] && [ -r "/proc/$p/cmdline" ] && [ "$(tr "\000" "\n" < "/proc/$p/cmdline" | sed -n 2p)" = /usr/local/bin/fe2e-rest-relay.py ]'
final() {
  local h
  for h in "${HOSTS[@]}"; do
    case "$h" in *-core) ;; *) continue ;; esac
    docker exec "$h" sh -c "if $RELAY_RUNNING; then kill \"\$p\"; fi; rm -f /run/fe2e-rest-relay.pid" >/dev/null 2>&1 || true
  done
  [ "$KEEP" = 1 ] || teardown
}

host_exec() { local h="$1"; shift; docker exec -i "$h" "$@"; }

# --- the sovereign, generated fresh ---------------------------------------------------
# One sovereign's declarations in its clone (overlay.py): a peering entry, inventory and
# group_vars for each partner, except those named in FE2E_LATER_<sovereign>, whose peering is
# declared only when it starts (declare_later), as a deployment adds a second peering.
overlay_declare() { # $1 sovereign, $2 its clone
  local s="$1" c="$2" also=() first later t
  first="$(partners "$s" | awk '{print $1}')"; eval "later=\${FE2E_LATER_$s:-}"
  for t in $(partners "$s"); do
    [ "$t" = "$first" ] && continue
    case " $later " in *" $t "*) continue ;; esac
    also+=(--also "$t:$(iface "$s" "$t"):$(wgport "$s" "$t"):$(spire_out "$s" "$t"):$(rp_metrics "$s" "$t")")
  done
  # FE2E_OVERLAY_ARGS_<sovereign>: more overlay.py arguments for one sovereign only (a unit
  # sets --no-peering for a sovereign whose peering must come from its operator and the
  # command, units/nohand.sh).
  local more=""; eval "more=\${FE2E_OVERLAY_ARGS_$s:-}"
  # shellcheck disable=SC2086,SC2046 # the optional flags are meant to split into words
  python3 "$HERE/overlay.py" "$c" "$s" "$first" "$(octet "$s")" "$ZENOH_IMAGE" --republisher-image "$RP_IMAGE" \
    --core-addr "$(core_ip "$s")" --spire-listen "$(edge_ip "$s")" ${also[@]+"${also[@]}"} \
    $([ "$FE2E_DRIVER" = workspace ] && echo "--edge-addr $(edge_ip "$s")") $more
  if [ "$FE2E_CORE" = role ]; then core_role_overlay "$s" "$c"; fi
}

# Declare a peering of $1's that FE2E_LATER_<$1> held back, now that it starts: the same
# overlay with $2 included, committed and pulled onto the driver as any change to the
# deployment's repository (core_declare).
declare_later() { # $1 sovereign, $2 the partner
  local s="$1" t="$2" c="$WORK/$1/clone" v="FE2E_LATER_$1" rest="" x
  for x in ${!v:-}; do [ "$x" = "$t" ] || rest="$rest${rest:+ }$x"; done
  printf -v "$v" '%s' "$rest"
  overlay_declare "$s" "$c"
  git -C "$c" add -A
  git -C "$c" diff --cached --quiet || git -C "$c" commit -q -m "$s: declare the peering with $t"
  git -C "$c" push -q origin HEAD:main
  host_exec "$(drv_host "$s")" git -C /opt/goat pull -q --ff-only origin main
}

gen_sovereign() { # $1 sovereign: its CA, its signing key, its operator's identity
  local s="$1" d
  d="$WORK/$s"
  rm -rf "$d"; mkdir -p "$d/keys"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
    -keyout "$d/keys/ca-key.pem" -out "$d/keys/ca.pem" -days 30 \
    -subj "/O=$s/OU=offline-ca/CN=$s Root CA" 2>/dev/null
  openssl genpkey -algorithm ed25519 -out "$d/keys/signing.pem" 2>/dev/null
  openssl pkey -in "$d/keys/signing.pem" -outform DER 2>/dev/null | tail -c 32 | od -An -tx1 | tr -d ' \n' > "$d/keys/signing.key"
  openssl pkey -in "$d/keys/signing.pem" -pubout -outform DER 2>/dev/null | tail -c 32 | base64 | tr -d '\n' > "$d/keys/signing.pub"
  # The profile: a leaf carrying the SPIFFE URI SAN that `init` reads the trust domain from.
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/keys/profile-key.pem" \
    -out "$d/keys/profile.csr" -subj "/CN=operator-$s" 2>/dev/null
  printf 'subjectAltName=URI:spiffe://%s/operator\nbasicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\n' "$(td "$s")" > "$d/keys/profile.ext"
  openssl x509 -req -in "$d/keys/profile.csr" -CA "$d/keys/ca.pem" -CAkey "$d/keys/ca-key.pem" \
    -CAcreateserial -out "$d/keys/profile.pem" -days 30 -extfile "$d/keys/profile.ext" 2>/dev/null
  # The core's first certificate. Phase 8 mints the one it runs with after phase 10.
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/keys/core-key.pem" \
    -out "$d/keys/core.csr" -subj "/CN=core-$s" 2>/dev/null
  printf 'subjectAltName=DNS:core-%s,IP:%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth,clientAuth\n' "$s" "$(core_ip "$s")" > "$d/keys/core.ext"
  openssl x509 -req -in "$d/keys/core.csr" -CA "$d/keys/ca.pem" -CAkey "$d/keys/ca-key.pem" \
    -CAcreateserial -out "$d/keys/core.pem" -days 30 -extfile "$d/keys/core.ext" 2>/dev/null
  # A name this sovereign's CA can mint and the agreement never named.
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/keys/forged-key.pem" \
    -out "$d/keys/forged.csr" -subj "/CN=fed.$s.forged.01" 2>/dev/null
  printf 'subjectAltName=DNS:fed.%s.forged.01\nbasicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\n' "$s" > "$d/keys/forged.ext"
  openssl x509 -req -in "$d/keys/forged.csr" -CA "$d/keys/ca.pem" -CAkey "$d/keys/ca-key.pem" \
    -CAcreateserial -out "$d/keys/forged.pem" -days 30 -extfile "$d/keys/forged.ext" 2>/dev/null
  # The name that matters most: this CA minting the FAR core's common name, one per partner.
  local t
  for t in $(partners "$s"); do
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/keys/impersonate-$t-key.pem" \
      -out "$d/keys/impersonate-$t.csr" -subj "/CN=core-$t" 2>/dev/null
    printf 'subjectAltName=DNS:core-%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\n' "$t" > "$d/keys/impersonate-$t.ext"
    openssl x509 -req -in "$d/keys/impersonate-$t.csr" -CA "$d/keys/ca.pem" -CAkey "$d/keys/ca-key.pem" \
      -CAcreateserial -out "$d/keys/impersonate-$t.pem" -days 30 -extfile "$d/keys/impersonate-$t.ext" 2>/dev/null
  done
  ssh-keygen -q -t ed25519 -N '' -f "$d/keys/id_ed25519" -C "fed-e2e-$s"
  chmod 0644 "$d/keys/"*.pem "$d/keys/signing.key" "$d/keys/id_ed25519"
  # FE2E_CA_FILE (a name other than ca): the CA pair the drive names as FED_CA_CERT and
  # FED_CA_KEY, made here from this CA, so a unit can move the drive's CA while ca.pem and
  # ca-key.pem stay the setup's (units/rotation-keys.d/ca.sh).
  if [ "${FE2E_CA_FILE:-ca}" != ca ]; then
    cp "$d/keys/ca.pem" "$d/keys/$FE2E_CA_FILE.pem"; cp "$d/keys/ca-key.pem" "$d/keys/$FE2E_CA_FILE-key.pem"
  fi
  # Its own repository, as two organisations would hold.
  git clone -q --depth 1 --single-branch "file://$SRC" "$d/clone"
  git -C "$d/clone" checkout -q -B main
  git -C "$d/clone" config user.name "$s operator"; git -C "$d/clone" config user.email "ops@$s.test"
  overlay_declare "$s" "$d/clone"
  # Each edge with the host firewall baseline on (lib/hostfw.sh).
  edge_fw_declare "$s" "$d/clone"
  git -C "$d/clone" add -A
  git -C "$d/clone" commit -q -m "$s: this sovereign's declarations for the peering"
  git clone -q --bare "$d/clone" "$d/origin.git"
  git -C "$d/origin.git" symbolic-ref HEAD refs/heads/main
  git -C "$d/clone" remote set-url origin "$d/origin.git"
  git -C "$d/clone" fetch -q origin
}

# Phase 14's forged-name and impersonation probes hold leaves side $1's CA minted (a name
# nobody agreed, fed.$1.forged.01, and the far core's name, core-$2). The partner's edge must
# let them through TLS, so they are minted when acceptance runs, from the CA among $1's keys
# that issued $1's agreed leaf ($3): across a CA rotation that is the next CA, and the setup's
# CA may already be retired. Written to $4 as forged-cert/key.pem and impersonate-cert/key.pem.
probe_leaves_mint() { # $1 side whose CA mints, $2 partner, $3 $1's agreed leaf, $4 out dir
  local k="$WORK/$1/keys" c ca="" t
  for c in "$k"/*-key.pem; do
    c="${c%-key.pem}.pem"
    if ! { [ -f "$c" ] && openssl x509 -in "$c" -noout -text 2>/dev/null | grep -q 'CA:TRUE'; }; then continue; fi
    # The key file must be this CA's own: mid-announce the drive's pair is split (its key moves
    # to the next CA before its certificate does).
    [ "$(openssl x509 -in "$c" -noout -pubkey 2>/dev/null)" = "$(openssl pkey -in "${c%.pem}-key.pem" -pubout 2>/dev/null)" ] || continue
    openssl verify -CAfile "$c" "$3" >/dev/null 2>&1 && { ca="$c"; break; }
  done
  [ -n "$ca" ] || { echo "probe_leaves_mint: no CA among $k with its key issued $1's agreed leaf $3"; return 1; }
  t="$(mktemp -d)"
  printf 'subjectAltName=DNS:fed.%s.forged.01\nbasicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\n' "$1" > "$t/forged.ext"
  printf 'subjectAltName=DNS:core-%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=clientAuth\n' "$2" > "$t/impersonate.ext"
  if ! { openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$4/forged-key.pem" -out "$t/forged.csr" -subj "/CN=fed.$1.forged.01" 2>/dev/null \
    && openssl x509 -req -in "$t/forged.csr" -CA "$ca" -CAkey "${ca%.pem}-key.pem" -CAcreateserial -CAserial "$t/serial" -out "$4/forged-cert.pem" -days 30 -extfile "$t/forged.ext" 2>/dev/null \
    && openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$4/impersonate-key.pem" -out "$t/impersonate.csr" -subj "/CN=core-$2" 2>/dev/null \
    && openssl x509 -req -in "$t/impersonate.csr" -CA "$ca" -CAkey "${ca%.pem}-key.pem" -CAserial "$t/serial" -out "$4/impersonate-cert.pem" -days 30 -extfile "$t/impersonate.ext" 2>/dev/null; }; then
    rm -r "${t:?}"; echo "probe_leaves_mint: could not mint the probe leaves from $ca"; return 1
  fi
  rm -r "${t:?}"
}

start_host() { # $1 name, $2 sovereign, $3 internal ip, [more docker run arguments]
  local n="$1" s="$2" ip="$3"; shift 3
  docker run -d --name "$n" --hostname "$n" "${LABEL[@]}" "${NOPROXY[@]}" --privileged --cgroupns=private \
    --network "$NP-$s" --ip "$ip" "$@" \
    --tmpfs /run --tmpfs /run/lock -v /var/lib/docker -v /lib/modules:/lib/modules:ro \
    -v "$WORK/$s/keys:/etc/fed-e2e:ro" -v "$WORK/$s/origin.git:/srv/goat.git:ro" \
    -v "$(goat_of "$s"):/usr/local/bin/goat:ro" -v "$GB:/usr/local/bin/goatbuilder:ro" \
    -e container=docker "$HOST_IMAGE" >/dev/null
}

# host_package <host> <package>: make sure the host has <package> installed in dpkg's records.
# This machine's own copy is repacked only when this machine runs the host image's Ubuntu
# release: a package built for another release (python3-apt for another Python, say) would
# be recorded as installed and fail to import. Otherwise the host installs it with apt.
host_package() {
  local h="$1" pkg="$2" d mine theirs
  docker exec "$h" dpkg -s "$pkg" >/dev/null 2>&1 && return 0
  mine="$(. /etc/os-release 2>/dev/null && echo "${ID:-}-${VERSION_ID:-}")"
  theirs="$(docker exec "$h" sh -c '. /etc/os-release && echo "$ID-$VERSION_ID"' 2>/dev/null || true)"
  # Built once per run under the run's own WORK, and reused for every host.
  d="$WORK/debs/$pkg"
  if [ -n "$mine" ] && [ "$mine" = "$theirs" ] && [ ! -s "$d.deb" ] && dpkg -s "$pkg" >/dev/null 2>&1; then
    mkdir -p "$d/DEBIAN"
    dpkg -L "$pkg" | while read -r f; do [ -f "$f" ] && printf '%s\n' "${f#/}"; done \
      | tar -C / -cf - -T - 2>/dev/null | tar -C "$d" -xf -
    {
      dpkg-query -W -f='Package: ${Package}\nVersion: ${Version}\nArchitecture: ${Architecture}\nMaintainer: ${Maintainer}\n' "$pkg"
      [ -z "$(dpkg-query -W -f='${Depends}' "$pkg")" ] || printf 'Depends: %s\n' "$(dpkg-query -W -f='${Depends}' "$pkg")"
      dpkg-query -W -f='Description: ${Description}\n' "$pkg"
    } > "$d/DEBIAN/control"
    dpkg-deb --root-owner-group --build "$d" "$d.deb" >/dev/null 2>&1 || true
  fi
  # --force-depends only for a copy of the host's own release: the image lacks the package's
  # small dependencies (python-apt-common, distro-info-data), whose files the copy does not
  # need, and the run needs no mirror. A copy of another release is never installed.
  if [ -n "$mine" ] && [ "$mine" = "$theirs" ] && [ -s "$d.deb" ] && docker cp -q "$d.deb" "$h:/root/fe2e-$pkg.deb" \
    && docker exec "$h" dpkg -i --force-depends "/root/fe2e-$pkg.deb" >/dev/null 2>&1; then
    return 0
  fi
  # The Ubuntu mirror, from inside a host, only where a lab asks for it (FE2E_HOST_APT=1): in
  # CI every package a scenario needs is in the host image, and the job reaches no mirror.
  [ "${FE2E_HOST_APT:-0}" = 1 ] || return 1
  for _ in 1 2 3; do
    docker exec "$h" sh -c "apt-get update -qq >/dev/null 2>&1 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $pkg >/dev/null 2>&1" && return 0
    sleep 10
  done
  return 2
}

# The goat binary one sovereign's hosts carry: GOAT_<id> when the environment pinned a
# release for that sovereign (mixed versions), else the ref's own GOAT. A pin that did not
# resolve ("unavailable:<version>") stops the run rather than quietly using the ref's goat.
goat_of() { # $1 sovereign
  local v="GOAT_$1" p
  p="${!v:-}"
  case "$p" in
    "") echo "$GOAT" ;;
    unavailable:*) die "goat ${p#unavailable:} for $1 is not published as a release asset" ;;
    *) echo "$p" ;;
  esac
}

# Replace goat and goatbuilder on a running host with other binaries (a rollback of the
# tools): each is copied into the host and bind-mounted over the path the drivers call,
# /usr/local/bin/goat and /usr/local/bin/goatbuilder. The binaries in the build cache are
# not touched. $1 host, $2 goat, $3 goatbuilder.
replace_tools() {
  local h="$1" t
  docker exec "$h" install -d -m 0755 /usr/local/lib/fe2e-tools
  docker cp -q "$2" "$h:/usr/local/lib/fe2e-tools/goat"
  docker cp -q "$3" "$h:/usr/local/lib/fe2e-tools/goatbuilder"
  for t in goat goatbuilder; do
    docker exec "$h" sh -c "chmod 0755 /usr/local/lib/fe2e-tools/$t && mount --bind /usr/local/lib/fe2e-tools/$t /usr/local/bin/$t"
  done
}

wait_ready() { # $1 host: systemd up, dockerd answering
  local h="$1"
  for _ in $(seq 1 90); do
    if docker exec "$h" sh -c 'systemctl is-active --quiet ssh && docker version --format "{{.Server.Version}}"' >/dev/null 2>&1; then
      # The machine's own AppArmor profile `wg` (Ubuntu 26.04 LTS) attaches by path to
      # /usr/bin/wg in every container and lets it read keys only under /etc/wireguard. A
      # copy on PATH ahead of it runs unconfined, as on a host without that profile.
      # FE2E_WG_APPARMOR=host keeps the machine's profile in force (scenario
      # ubuntu-2604-apparmor).
      [ "${FE2E_WG_APPARMOR:-bypass}" = host ] || docker exec "$h" sh -c 'cp /usr/bin/wg /usr/local/sbin/wg'
      # apt inside a host gives up on an unreachable mirror address in seconds and tries the
      # next, over IPv4: a machine whose IPv6 or one mirror address does not answer otherwise
      # stalls phase 2's apt-get update for many minutes.
      docker exec "$h" sh -c 'printf "%s\n" "Acquire::http::Timeout \"20\";" "Acquire::https::Timeout \"20\";" "Acquire::Retries \"5\";" "Acquire::ForceIPv4 \"true\";" > /etc/apt/apt.conf.d/99fe2e-net'
      # FE2E_DENY_MIRROR=1 (the proof of rule 1, ops/ci/check-federation-e2e-follows-inputs.sh):
      # the host cannot reach a distribution mirror at all, so a scenario that still needs one
      # fails where it reaches for it.
      if [ "${FE2E_DENY_MIRROR:-0}" = 1 ]; then
        docker exec "$h" sh -c 'for n in archive.ubuntu.com security.ubuntu.com ports.ubuntu.com ppa.launchpadcontent.net deb.debian.org pypi.org files.pythonhosted.org; do printf "0.0.0.0 %s\n" "$n"; done >> /etc/hosts'
      fi
      # The roles' apt tasks (update_cache with cache_valid_time 3600; goat-peering-wg installs
      # wireguard-tools and nftables, goat-zenoh installs unzip) and Ansible's apt module, which
      # needs python3-apt, would reach the Ubuntu mirror on every run. So a run needs no mirror:
      # the host image installs FE2E_HOST_PACKAGES at build time (host/Dockerfile), and this
      # step only confirms each is there. A package the image lacks (an older image, or a
      # longer FE2E_HOST_PACKAGES) is installed into the host as a real dpkg package, built
      # from this machine's own installed copy when this machine runs the host image's
      # release, else fetched with apt inside the host. Then the host's apt cache is marked
      # fresh. A host left without one of them stops the unit as an environment fault
      # (BLOCKED), naming the package, never as a FAIL of the tree under test.
      local pkg
      for pkg in ${FE2E_HOST_PACKAGES:-python3-apt unzip}; do
        # A package the image lacks is a defect of the change (host/Dockerfile), not of the
        # environment; only a lab's own mirror fetch (FE2E_HOST_APT=1) that the mirror did
        # not answer is environment.
        local hp=0; host_package "$h" "$pkg" || hp=$?
        case "$hp" in
          0) ;;
          2) env_fault "host $h lacks package $pkg and the Ubuntu mirror did not provide it (FE2E_HOST_APT=1)" ;;
          *) die "host $h lacks package $pkg: host/Dockerfile does not install it" ;;
        esac
      done
      docker exec "$h" sh -c 'mkdir -p /var/lib/apt/periodic && touch /var/lib/apt/periodic/update-success-stamp'
      return 0
    fi
    sleep 2
  done
  docker exec "$h" systemctl --no-pager status docker ssh 2>&1 | tail -20 || true
  die "host $h did not come up"
}

start_core() { # $1 sovereign: seed config, bootstrap cert, the router and the SPIRE server
  local s="$1" them; them="$(partners "$s" | awk '{print $1}')"
  if [ "$FE2E_CORE" = role ]; then start_core_role "$s"; else start_core_hand "$s" "$them"; fi
  start_spire "$s"
}

start_core_hand() { # $1 sovereign, $2 its first partner: the router by `docker run`
  local s="$1" h="$HP-$1-core" them="$2" extra
  sed "s/__THEM__/$them/g; s/__US__/$s/g; s/__CORE_LISTEN__/0.0.0.0/; s/__CORE_REST__/0.0.0.0/" "$HERE/core-seed.json5" > "$WORK/$s/core-seed.json5"
  # A later partner's landing and not-granted prefixes are held the same way.
  read -r -a extra <<< "$(partners "$s" | cut -s -d' ' -f2-)"
  python3 - "$WORK/$s/core-seed.json5" ${extra[@]+"${extra[@]}"} <<'PY'
import sys
path, extra = sys.argv[1], sys.argv[2:]
out = []
for ln in open(path).read().split("\n"):
    out.append(ln)
    if ln.strip().startswith("refused_prefix:"):
        pad = ln[: len(ln) - len(ln.lstrip())]
        for t in extra:
            out.append(f'{pad}landing_{t}: {{ key_expr: "from/{t}/**", volume: "memory" }},')
            out.append(f'{pad}refused_prefix_{t}: {{ key_expr: "from/{t}-not-granted/**", volume: "memory" }},')
open(path, "w").write("\n".join(out))
PY
  cp "$WORK/$s/core-seed.json5" "$WORK/$s/core.json5"
  host_exec "$h" sh -c 'install -d -m 0755 /etc/goat-core'
  docker cp -q "$WORK/$s/core.json5" "$h:/etc/goat-core/config.json5"
  docker cp -q "$WORK/$s/keys/ca.pem" "$h:/etc/goat-core/ca.pem"
  docker cp -q "$WORK/$s/keys/core.pem" "$h:/etc/goat-core/core.pem"
  docker cp -q "$WORK/$s/keys/core-key.pem" "$h:/etc/goat-core/core-key.pem"
  host_exec "$h" docker run -d --name "$s-zenoh-router" --label org.goat.component=zenoh-core --restart unless-stopped \
    -e RUST_LOG=zenoh=info,zenoh::net::routing::interceptor::access_control=trace \
    -p 7447:7447 -p 8000:8000 -v /etc/goat-core:/etc/goat-core:ro \
    "$ZENOH_IMAGE" -c /etc/goat-core/config.json5 >/dev/null
}

start_spire() { # $1 sovereign: the SPIRE server on its core host
  local s="$1" h="$HP-$1-core" pw
  python3 "$HERE/render-spire.py" "$SRC/ops/ansible/roles/spire/templates/server.conf.j2" "$(td "$s")" "$WORK/$s/server.conf"
  host_exec "$h" sh -c 'install -d -m 0755 /opt/spire/config; install -d -o 1000 -g 1000 -m 0750 /opt/spire/data /opt/spire/data/server'
  docker cp -q "$WORK/$s/server.conf" "$h:/opt/spire/config/server.conf"
  # The datastore: Postgres on the core host, named postgres-a as the template's connection
  # string names a goatnet's. The password reaches the server by name, expanded by -expandEnv.
  pw="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
  host_exec "$h" docker network create spire-net >/dev/null
  host_exec "$h" docker run -d --name spire-db --restart unless-stopped --network spire-net --network-alias postgres-a \
    -e "POSTGRES_PASSWORD=$pw" -e POSTGRES_DB=spire "$SPIRE_DB_IMAGE" >/dev/null
  for _ in $(seq 1 60); do
    host_exec "$h" docker exec spire-db pg_isready -U postgres -d spire -h 127.0.0.1 >/dev/null 2>&1 && break
    sleep 1
  done
  # The bundle endpoint (container 8443) on host port 8444, where roles/spire publishes
  # it (spire_federation_bundle_host_port) and the edge's inbound forward reaches it.
  host_exec "$h" docker run -d --name spire-server --restart unless-stopped --network spire-net -e "SPIRE_DB_PASSWORD=$pw" \
    -p 8444:8443 -v /opt/spire/config:/opt/spire/config:ro -v /opt/spire/data:/opt/spire/data \
    "$SPIRE_IMAGE" -config /opt/spire/config/server.conf -expandEnv >/dev/null
  for _ in $(seq 1 30); do
    host_exec "$h" docker exec spire-server /opt/spire/bin/spire-server healthcheck >/dev/null 2>&1 && return 0
    sleep 2
  done
  host_exec "$h" docker logs spire-server 2>&1 | tail -20 || true
  die "spire-server on $h did not become healthy"
}

# Network profile seams. A unit may redefine these after sourcing the engine. The
# defaults are the direct path every other unit runs: the edge holds its own boundary
# address and offers it, with the role's default MTU.
offer_endpoint() { # $1 us, $2 them
  if [ "$FE2E_PARTNER" = external ]; then solo_endpoint "$1" "$2"; else echo "$(boundary_ip "$1"):$(wgport "$1" "$2")"; fi
}
offer_mtu() { echo 1380; }                                           # $1 us, $2 them
attach_boundary() { # $1 sovereign
  if [ "$FE2E_PARTNER" = external ]; then solo_attach "$1"; return 0; fi
  docker network connect --ip "$(boundary_ip "$1")" "$NP-boundary" "$HP-$1-edge"
}

# --- a partner outside the lab (FE2E_PARTNER=external) ------------------------------------
# The lab edge's public side. It dials by default (the partner listens), out through the
# docker bridge's NAT, and offers FE2E_SOLO_PUBLIC_ADDR, the address the partner sees it
# at (the partner's edge drops tunnel packets from any other address). When the partner
# cannot listen, the lab edge listens: on FE2E_SOLO_PUBLISH, a UDP port the machine
# publishes to the edge host's tunnel port, or at FE2E_SOLO_WAN_IP on FE2E_SOLO_WAN.
# FE2E_SOLO_WAN is a docker network that stands in for the internet when two labs play
# both sides; the edge is attached to it, and its address there is the default public one.
solo_public_addr() { echo "${FE2E_SOLO_PUBLIC_ADDR:-${FE2E_SOLO_WAN_IP:-}}"; }
solo_endpoint() { # $1 us, $2 them: host:port as the partner reaches this edge
  local a; a="$(solo_public_addr)"
  [ -n "$a" ] || die "FE2E_PARTNER=external: set FE2E_SOLO_PUBLIC_ADDR, the address the partner's edge sees this edge at"
  echo "$a:${FE2E_SOLO_PUBLISH:-$(wgport "$1" "$2")}"
}
solo_attach() { # $1 sovereign
  [ -n "${FE2E_SOLO_WAN:-}" ] || return 0
  [ -n "${FE2E_SOLO_WAN_IP:-}" ] || die "FE2E_SOLO_WAN is set without FE2E_SOLO_WAN_IP, this edge's address on it"
  docker network connect --ip "$FE2E_SOLO_WAN_IP" "$FE2E_SOLO_WAN" "$HP-$1-edge"
}
solo_edge_args() { # $1 sovereign: docker run arguments of its edge host
  [ "$FE2E_PARTNER" = external ] && [ -n "${FE2E_SOLO_PUBLISH:-}" ] || return 0
  local them; them="$(partners "$1" | awk '{print $1}')"
  echo "-p ${FE2E_SOLO_PUBLISH}:$(wgport "$1" "$them")/udp"
}

# --- the core router by the ref's goat-zenoh role (FE2E_CORE=role) ----------------------
# What a real goatnet's core is: container <site_id>-zenoh-router, label
# org.goat.component=zenoh-core, compose project <site_id>-zenoh from
# /opt/<site_id>-zenoh/docker-compose.yml, config /etc/<site_id>-zenoh/config.json5. The
# role's own templates render it; the harness supplies only a deployment's values.
core_ca() { # $1 sovereign: the trust roots its core router loads
  if [ "$FE2E_CORE" = role ]; then echo "/etc/$1-zenoh/tls/ca-root-cert.pem"; else echo /etc/goat-core/ca.pem; fi
}
# The core router's configuration file as the router container sees it, which preflight's core
# receive stores check reads with `docker exec <router> cat` (FED_CORE_CONFIG_PATH). The role's
# container mounts it at /etc/zenoh/config.json5, preflight's default; the hand-run router reads
# /etc/goat-core/config.json5, so without this the check read SKIP with GB-137 on every
# hand-core scenario. $1 sovereign (unused: the path is the same for each).
core_config() {
  if [ "$FE2E_CORE" = role ]; then echo /etc/zenoh/config.json5; else echo /etc/goat-core/config.json5; fi
}

# The deployment's declarations for its core router, in its own repository: one inventory
# group naming the core host, and the role's values. The image is the digest-pinned one
# the hand-run core uses. No peering is declared yet: phase 10 does that.
core_role_overlay() { # $1 sovereign, $2 its clone
  local s="$1" c="$2"
  mkdir -p "$c/ops/ansible/inventory" "$c/ops/ansible/group_vars/core_router"
  cat > "$c/ops/ansible/inventory/core-router.ini" <<INI
# This sovereign's core router host, deployed by zenoh-deploy.yml (roles/goat-zenoh).
[core_router]
$s-core ansible_host=$(core_ip "$s") ansible_user=goat
INI
  cat > "$c/ops/ansible/group_vars/core_router/zenoh.yml" <<YAML
# The core router of $s (roles/goat-zenoh, zenoh-deploy.yml -e target=core_router -e site_id=$s).
zenoh_router_image: "$ZENOH_IMAGE"
# No mesh interface on this host: publish the fabric port on the core address the edge and
# the republisher dial.
zenoh_listen_host_override: "$(core_ip "$s")"
# No vendor of this goatnet is seeded; the federation fragment is the only org content.
zenoh_seed_vendors: []
YAML
  if [ "$FE2E_CORE_IDENTITY" = slot-pool ]; then
    cat >> "$c/ops/ansible/group_vars/core_router/zenoh.yml" <<YAML
# per-uuid-slot-pool: the role renders the whole access control from its declarations and
# keeps no org fragment; a partner's rules come from zenoh_sovereign_peerings.
zenoh_identity_model: per-uuid-slot-pool
zenoh_slot_pool_salt: fe2e-slot-salt
YAML
  fi
}

# zenoh-deploy.yml from the sovereign's clone on its edge host, through the same wrapper
# phases 11-12 use, against the core host over ssh. REST keeps the play's loopback bind, as
# goatbuilder's runs of the play do, so every run renders the same docker-compose; the
# drill's checks read REST from outside through core_rest_relay.
core_deploy() { # $1 sovereign, [ansible-playbook arguments]
  local s="$1"; shift
  docker exec -e GOAT_AWS_MODE=none -e GOAT_ANSIBLE_TRUNK_REMOTE=origin -e HOME=/root -w /opt/goat/ops/ansible "$(drv_host "$s")" \
    ../scripts/with-aws none -- ../scripts/ansible-preflight.sh -i inventory/core-router.ini \
    -e target=core_router -e "site_id=$s" "$@" zenoh-deploy.yml
}

# The lab reads each role core's REST surface from the docker host, at <core>:8000. Every
# run of zenoh-deploy.yml, the harness's and goatbuilder's alike, renders the play's REST
# bind (127.0.0.1; play vars outrank any deployment value) and so the same docker-compose:
# admission's dry run refuses a run that would also change the compose file. A relay on the
# core host, lab-side and outside the deployment, carries <core>:8000 to 127.0.0.1:8000 for
# the whole run; it survives the role's re-runs. LAB ONLY: it exposes the core's admin REST
# surface on the lab's own network solely for the harness's readers; no deployment does this.
core_rest_relay() { # $1 sovereign
  local h="$HP-$1-core" ip; ip="$(core_ip "$1")"
  host_exec "$h" sh -c 'cat > /usr/local/bin/fe2e-rest-relay.py' <<'PY'
import socket, sys, threading
listen, target = sys.argv[1], ("127.0.0.1", int(sys.argv[2]))
def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
import time
# The bind is retried until the address is free.
while True:
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((listen, target[1])); break
    except OSError:
        srv.close(); time.sleep(1)
srv.listen(64)
while True:
    c, _ = srv.accept()
    try:
        u = socket.create_connection(target, timeout=10)
    except OSError:
        c.close(); continue
    u.settimeout(None)
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
PY
  # One relay per core host, however often the core is deployed; final stops it by its pid.
  # A pid file that names no running relay (a dead pid, another process) is replaced.
  host_exec "$h" sh -c "$RELAY_RUNNING" && return 0
  docker exec -d "$h" sh -c "echo \$\$ > /run/fe2e-rest-relay.pid; exec python3 /usr/local/bin/fe2e-rest-relay.py '$ip' 8000"
}

# The slot fragment a goat-zenoh portal with an empty registry writes at boot
# (ops/goat-zenoh-portal/internal/acl/slotfragment.go, RenderSlotFragment: per pool slot a
# slot-<anchor> and a carry-<anchor> subject naming the unassigned CN, under a digest line),
# for the pool core_role_overlay declares (zenoh_slot_pool_salt; the role's default
# zenoh_slot_pool_size), placed where the role reads it (goat_zenoh_slot_fragment_path).
core_slot_fragment() { # $1 sovereign
  local s="$1" f="$RECORD/slot-fragment-$1.json5"
  python3 - "$f" fe2e-slot-salt 256 <<'FRAG' || die "cannot write $s's slot fragment"
import hashlib, sys
out, salt, size = sys.argv[1], sys.argv[2], int(sys.argv[3])
body = ""
for k in range(size):
    a = hashlib.sha256(f"{salt}:{k}".encode()).hexdigest()[:32]
    u = f'["{a}.unassigned"]'
    body += f'      {{\n        id: "slot-{a}",\n        cert_common_names: {u},\n      }},\n'
    body += f'      {{\n        id: "carry-{a}",\n        cert_common_names: {u},\n      }},\n'
d = hashlib.sha256(body.encode()).hexdigest()
head = (f"      // slot fragment sha256:{d} (0 of {size} slots assigned, 0 carried; "
        "rendered from the portal registry, GHSA-rr3p, ADR 1251)\n")
with open(out, "w", encoding="utf-8") as f:
    f.write(head + body)
FRAG
  docker cp -q "$f" "$HP-$s-core:/etc/$s-zenoh/slot-fragment.json5" || die "cannot place $s's slot fragment on its core host"
}

start_core_role() { # $1 sovereign: the CA root and the bootstrap leaf where the role reads them, then the role
  local s="$1" e log="$RECORD/core-role-deploy-$1.log"; e="$(drv_host "$1")"
  host_exec "$e" sh -c "[ -d /opt/goat/.git ] || git clone -q /srv/goat.git /opt/goat"
  host_exec "$e" sh -c "git -C /opt/goat config user.name '$s operator'; git -C /opt/goat config user.email 'ops@$s.test'"
  # The role's defaults: the CA root under the checkout's ops/enrollment/ca/<site_id>/,
  # the router leaf in the controller's state directory (goat_leaf, ~/.goat/state/<site>-leaves).
  # A deployment commits its CA root (.gitignore keeps root-cert.pem), so it reaches the
  # controller's checkout through the trunk: a file left uncommitted there stops a two-driver
  # phase 1 from pinning the edge driver to the controller's commit (GB-266).
  core_declare "$s" "ops/enrollment/ca/$s/root-cert.pem" "$WORK/$s/keys/ca.pem" "$s: the CA root the core role reads"
  host_exec "$e" sh -c "install -d -m 0700 /root/.goat/state/$s-leaves && install -m 0644 /etc/fed-e2e/core.pem /root/.goat/state/$s-leaves/router-cert.pem \
    && install -m 0600 /etc/fed-e2e/core-key.pem /root/.goat/state/$s-leaves/router-key.pem"
  if [ "$FE2E_CORE_IDENTITY" = slot-pool ]; then
    # A fresh goatlite: standup phase 9 runs the role with the first-render check
    # (tasks/zenoh-slot-fragment-first-render.yml), which renders every slot unassigned
    # before any portal exists; then the portal starts with an empty registry and writes
    # the slot fragment, and every later role run (admission's among them) renders from it.
    if ! core_deploy "$s" -e zenoh_slot_fragment_bootstrap_if_unassigned=true > "$log" 2>&1; then
      tail -40 "$log" >&2
      die "the goat-zenoh role did not deploy $s's core router (zenoh-deploy.yml, first render; log $log)"
    fi
    core_slot_fragment "$s"
  fi
  if ! core_deploy "$s" >> "$log" 2>&1; then
    tail -40 "$log" >&2
    die "the goat-zenoh role did not deploy $s's core router (zenoh-deploy.yml; log $log)"
  fi
  host_exec "$HP-$s-core" docker inspect -f '{{.State.Running}}' "$s-zenoh-router" 2>/dev/null | grep -qx true \
    || die "the goat-zenoh role ran, but no running container $s-zenoh-router is on $HP-$s-core"
  core_rest_relay "$s"
}

# A reviewed change to the core's declarations, merged into this sovereign's trunk (its
# origin) and fast-forwarded on the edge's checkout: ansible-preflight.sh refuses to deploy
# from a main that holds commits its trunk does not.
# goatbuilder's phase 10 stages some declarations (peerings.yml) in the driver's checkout,
# uncommitted, for the operator to review and commit. A staged copy that is the blob just
# declared is that same change: it is removed so the pull places it. One that differs stops
# here, naming both files; neither is overwritten.
core_declare() { # $1 sovereign, $2 path in the repository, $3 local file, $4 commit message
  local s="$1" rel="$2" src="$3" msg="$4" c="$WORK/$1/clone" h staged was declared
  h="$(drv_host "$s")"
  mkdir -p "$(dirname "$c/$rel")"; cp "$src" "$c/$rel"
  git -C "$c" add "$rel"
  git -C "$c" diff --cached --quiet || git -C "$c" commit -q -m "$msg"
  git -C "$c" push -q origin HEAD:main
  if host_exec "$h" test -e "/opt/goat/$rel"; then
    staged="$(host_exec "$h" git -C /opt/goat hash-object -- "$rel")"
    was="$(host_exec "$h" git -C /opt/goat rev-parse -q --verify "HEAD:$rel" 2>/dev/null || true)"
    if [ "$staged" != "$was" ]; then
      declared="$(git -C "$c" rev-parse "HEAD:$rel")"
      if [ "$staged" != "$declared" ]; then
        echo "core_declare: $s: $h:/opt/goat/$rel (blob $staged) is a staged copy that is not the declared $src (blob $declared, trunk $(git -C "$c" rev-parse --short HEAD)); neither was overwritten: compare the two, then declare the staged copy or remove it on the driver" >&2
        return 1
      fi
      if [ -n "$was" ]; then host_exec "$h" git -C /opt/goat checkout -q -- "$rel"
      else host_exec "$h" rm -f -- "/opt/goat/$rel"; fi
    fi
  fi
  host_exec "$h" git -C /opt/goat pull -q --ff-only origin main
}

# The core router's peerings.yml to declare at phase 10 ($2, the list rendered from the
# reviewed fragments), or the copy goatbuilder's phase 10 staged in the driver's checkout:
# what the operator reviews and commits, once it is the reviewed document: the same list (in
# any order) and no other key. A staged document that is not the reviewed one stops, naming both.
role_peerings_declared() { # $1 sovereign, $2 the rendered peerings.yml
  local s="$1" render="$2" h rel=ops/ansible/group_vars/core_router/peerings.yml st
  h="$(drv_host "$s")"; st="$(dirname "$render")/peerings-staged.yml"
  # Nothing staged: no file, or the one the checkout's HEAD holds.
  if ! host_exec "$h" test -e "/opt/goat/$rel" \
     || [ "$(host_exec "$h" git -C /opt/goat hash-object -- "$rel")" = \
          "$(host_exec "$h" git -C /opt/goat rev-parse -q --verify "HEAD:$rel" 2>/dev/null || true)" ]; then
    echo "$render"; return 0
  fi
  host_exec "$h" cat "/opt/goat/$rel" > "$st"
  python3 - "$st" "$render" <<'PY' || die "$s: $h:/opt/goat/$rel, staged by goatbuilder's phase 10, is not the document reviewed in $render; neither was declared"
import sys, yaml
def doc(f):
    d = yaml.safe_load(open(f)) or {}
    d["zenoh_sovereign_peerings"] = sorted(d.get("zenoh_sovereign_peerings") or [], key=lambda e: str(e.get("sovereign")))
    return d
sys.exit(0 if doc(sys.argv[1]) == doc(sys.argv[2]) else 1)
PY
  echo "$st"
}

# Phase 10 on a role-deployed core, as its operator does it: the peering declared in the
# core's group_vars (zenoh_sovereign_peerings, which renders the from/** landing stores;
# its CN is the fragment's subject), the reviewed fragment placed as the role's org
# fragment (the file the role splices into the seed's marker regions with acl-assemble;
# none on a slot-pool core, which keeps no org fragment and renders the partner's rules
# from that declaration alone), the core certificate phase 8 minted placed where the role reads the router leaf, then a
# dry run and the deploy, which re-renders, re-splices and restarts the router.
admit_by_role() { # $1 sovereign, $2 the peering being admitted, $3 its applied dir, $4 scenario number
  local s="$1" them="$2" d="$3" n="$4" e w="/var/lib/goat-federation/$2"; e="$(drv_host "$1")"
  # shellcheck disable=SC2046 # one argument per partner
  python3 - "$d" $(partners "$s") > "$d/peerings.yml" <<'PY' || die "$s: no peering subject in a rendered fragment under $d"
import os, re, sys
import yaml
d, out = sys.argv[1], []
for t in sys.argv[2:]:
    p = os.path.join(d, f"fragment-{t}.json5")
    if not os.path.exists(p):
        continue
    text = open(p).read()
    m = re.search(r'id:\s*"fed-%s",\s*cert_common_names:\s*\["([^"]+)"\]' % re.escape(t), text)
    if not m:
        sys.exit(f"no subject fed-{t} in {p}")
    # The whole entry, as goatbuilder's phase 10 writes it (admit_role.rs fragment_entry):
    # the subject's CN, the release rules and our republisher's subject and rule, each
    # from the fragment, a rule with no key expressions left out.
    rules, subjects = {}, {}
    for rid, body in re.findall(r'\{\s*id\s*:\s*"([^"]+)"\s*,([^{}]*?)\}', text, re.S):
        for field, into in (("key_exprs", rules), ("cert_common_names", subjects)):
            f = re.search(field + r'\s*:\s*\[([^\]]*)\]', body)
            if f:
                into[rid] = re.findall(r'"([^"]*)"', f.group(1))
                break
    e = {"sovereign": t, "cn": m.group(1)}
    for key, rid in (("release_key_exprs", f"fed-r-{t}"), ("release_interest_key_exprs", f"fed-r-interest-{t}")):
        if rules.get(rid):
            e[key] = rules[rid]
    rp = subjects.get(f"fed-rp-{t}") or []
    if len(rp) == 1 and rules.get(f"fed-rp-r-{t}"):
        e["republisher_cn"] = rp[0]
        e["republisher_release_key_exprs"] = rules[f"fed-rp-r-{t}"]
    out.append(e)
print("# Each admitted peering, its whole entry from its reviewed fragment (phase 10).")
print(yaml.safe_dump({"zenoh_sovereign_peerings": out}, sort_keys=False), end="")
PY
  local pf; pf="$(role_peerings_declared "$s" "$d/peerings.yml")" || exit 1
  core_declare "$s" ops/ansible/group_vars/core_router/peerings.yml "$pf" "$s: admit the peering with $them on the core router"
  [ "$FE2E_CORE_IDENTITY" = slot-pool ] || docker cp -q "$d/fragment.json5" "$HP-$s-core:/etc/$s-zenoh/acl-org-fragment.json5"
  host_exec "$e" sh -c "install -m 0644 $w/pki/core.pem /root/.goat/state/$s-leaves/router-cert.pem && install -m 0600 $w/pki/core-key.pem /root/.goat/state/$s-leaves/router-key.pem"
  rec "s$n-$s-$them-core-role-dry-run" -- bash -c "core_deploy $s --check --diff"
  if [ "${ADMIT_READMIT:-}" = 1 ]; then
    # A rotation admits the same peering again (rot_admit): the core may hold the same
    # peering, fragment and leaf, and then no restart is owed (core_readmit_judge).
    # With ADMIT_RESTART_OWED=1 (a CA stage whose phases 11 to 13 follow), the core's
    # restart is owed to phase 12's joint restart, beside its edge's.
    local co="$WORK/$s/core-readmit-$them.out" owe=""
    [ "${ADMIT_RESTART_OWED:-}" = 1 ] && owe="-e goat_zenoh_restart_owed=true"
    rec "s$n-$s-$them-core-role-admits" -- bash -c "core_deploy $s $owe > '$co' 2>&1; rc=\$?; cat '$co'; ADMIT_RESTART_OWED='${ADMIT_RESTART_OWED:-}' core_readmit_judge '$co' \$rc"
  else
    rec "s$n-$s-$them-core-role-admits" --expect-in "Restart zenoh router" -- bash -c "core_deploy $s"
  fi
}

# The verdict on a core deploy that admits a peering again ($1 its output, $2 its exit): it
# succeeded, and when it changed the router's live config (the role's F-258 publish task) it
# restarted the router, or, with ADMIT_RESTART_OWED=1, recorded the restart owed to phase
# 12 and did not restart; when it changed nothing the router reads, no restart is owed.
core_readmit_judge() { # $1 output file, $2 exit status
  [ "$2" = 0 ] || { echo "the core deploy exited $2"; return 1; }
  local plain ran owed
  plain="$(sed 's/\x1b\[[0-9;]*m//g' "$1")"
  # handler_changed <name>: the handler ran and reported changed (not skipped).
  handler_changed() { printf '%s\n' "$plain" | awk -v h="$1" '/^(TASK|RUNNING HANDLER) /{t=$0} /^changed:/ && index(t, h) {f=1} END {exit !f}'; }
  if printf '%s\n' "$plain" | awk '/^TASK /{t=$0} /^changed:/ && t ~ /F-258 \| publish assembled live config/ {f=1} END {exit !f}'; then
    ran=0; owed=0
    handler_changed "goat-zenoh : Restart zenoh router]" && ran=1
    handler_changed "goat-zenoh : Owe zenoh router restart]" && owed=1
    if [ "${ADMIT_RESTART_OWED:-}" = 1 ]; then
      [ "$ran" = 0 ] || { echo "the router restarted now, but its restart was to be owed to phase 12"; return 1; }
      [ "$owed" = 1 ] || { echo "the live config changed and no restart was owed"; return 1; }
      echo "the live config changed and the router's restart is owed to phase 12"
    else
      [ "$ran" = 1 ] || { echo "the live config changed and the router was not restarted"; return 1; }
      echo "the live config changed and the router restarted"
    fi
  else
    echo "this admission changes nothing the router reads: no restart owed"
  fi
}
export -f core_readmit_judge

prepare_edge() { # $1 sovereign, $2 them, $3 "true" when this side listens
  # Each peering's declaration lives in its own goat context: the first in `default`,
  # a later one in a context named for the partner, selected with GOAT_CONTEXT.
  local s="$1" them="$2" listener="$3" h p; h="$(drv_host "$1")"
  host_exec "$h" sh -c "[ -d /opt/goat/.git ] || git clone -q /srv/goat.git /opt/goat"
  host_exec "$h" sh -c "git -C /opt/goat config user.name '$s operator'; git -C /opt/goat config user.email 'ops@$s.test'"
  p="/root/.goat/contexts/$(ctx_of "$s" "$them")"
  host_exec "$h" install -d -m 0700 /root/.goat /root/.goat/contexts "$p"
  host_exec "$h" install -m 0644 /etc/fed-e2e/profile.pem "$p/mtls.cert.pem"
  host_exec "$h" install -m 0644 /etc/fed-e2e/ca.pem "$p/ca-roots.pem"
  # The [data] halves, per side (the agreement-shapes units set them; run.sh does not):
  #   FE2E_RELEASE_<sovereign>  a TOML array for `release`, or `none` to declare no send
  #                             half (default: release/all/** and release/<them>/**)
  #   FE2E_ACCEPT_<sovereign>   `no` to declare no receive half (default: the three accept_*)
  local rel acc release_line accept_lines
  eval "rel=\${FE2E_RELEASE_$s-}"; eval "acc=\${FE2E_ACCEPT_$s-yes}"
  [ -n "$rel" ] || rel="[\"release/all/**\", \"release/$them/**\"]"
  release_line="release                  = $rel"
  [ "$rel" = none ] && release_line="# no send half: this side releases nothing"
  accept_lines="accept_hz                = 100
accept_bytes_per_message = 1048576
accept_distinct_keys     = 5000"
  [ "$acc" = no ] && accept_lines="# no receive half: this side accepts nothing"
  cat > "$WORK/$s/federation.toml" <<TOML
sovereign_id = "$s"
term_days    = 30
cut_contact  = "fed-ops@$s.test"

[transport]
interface            = "$(iface "$s" "$them")"
endpoint             = "$(offer_endpoint "$s" "$them")"
listener             = $listener
proposed_link_subnet = "$(pair_subnet "$s" "$them")"
measured_mtu         = $(offer_mtu "$s" "$them")

[data]
$release_line
$accept_lines
TOML
  docker cp -q "$WORK/$s/federation.toml" "$h:$p/federation.toml"
  host_exec "$h" install -d -m 0755 /var/lib/goat-federation "/var/lib/goat-federation/$them" "/var/lib/goat-federation/$them/pki"
  host_exec "$h" install -m 0644 /etc/fed-e2e/ca.pem "/var/lib/goat-federation/$them/pki/our-ca.pem"
}

# The seed side $1 signs with, as the drive names it (FED_SIGNING_KEY): the setup's, in the
# keys folder the driver host mounts read-only, until a unit makes the side's seed writable
# (the host-side mark $WORK/<side>/signing.rw, units/rotation-keys.d/signing.sh); then the
# copy on the driver host, which `rotate <partner> signing` writes its new seed over.
fe2e_signing_key() { # $1 side
  if [ -e "$WORK/$1/signing.rw" ]; then echo /var/lib/fed-e2e/signing.key; else echo /etc/fed-e2e/signing.key; fi
}

# --- the driver, unmodified -----------------------------------------------------------
# ONE invocation shape per avenue. The environment is what an operator's would be; the
# only thing specific to a hermetic host is GOAT_AWS_MODE=none, the mode ADR 1204
# declares for a deploy needing no cloud credential.
# The environment must not depend on from/to: units/rotation.sh copies this function
# (make_drive_rotate) with only the goatbuilder command line swapped.
drive() { # $1 sovereign, $2 them, $3 avenue, $4 from, $5 to
  local s="$1" them="$2" avenue="$3" from="$4" to="$5" h; h="$(drv_host "$1")"
  local env=(
    -e "GOAT_CONTEXT=$(ctx_of "$s" "$them")"
    -e "FED_WORK=/var/lib/goat-federation/$them"
    -e "FED_SIGNING_KEY=$(fe2e_signing_key "$s")"
    -e "FED_CA_CERT=/etc/fed-e2e/ca.pem" -e "FED_CA_KEY=/etc/fed-e2e/ca-key.pem"
    -e "FED_CORE_CN=core-$s" -e "FED_CORE_SAN=$(core_ip "$s")"
    -e "FED_ROUTER_DOCKER_HOST=ssh://goat@$(core_ip "$s")"
    -e "FED_CORE_CONFIG_PATH=$(core_config "$s")"
    -e GOAT_AWS_MODE=none -e GOAT_BIN=/usr/local/bin/goat -e HOME=/root -e GOAT_ANSIBLE_TRUNK_REMOTE=origin
    # The checks read the tools' output, which goatbuilder shows at verbose.
    -e "GOATBUILDER_LEVEL=${GOATBUILDER_LEVEL:-verbose}"
    # The directory on the boundary network (start_directory), trusted through its TLS
    # front's local CA.
    -e "FED_COUNTERPARTY_ID=$them" -e SSL_CERT_FILE=/etc/fed-e2e/directory-ca.pem
  )
  # A party has one entry in the directory. A peering added beside one composed through
  # it exchanges its packages by hand, so the entry the first partner composed against
  # stays the one it names.
  if nodir "$s" "$them"; then env+=(-e FED_NO_DIRECTORY=1); else env+=(-e "FED_DIRECTORY_URL=https://$DIRECTORY_IP:8443"); fi
  if [ "$avenue" = script ] && percp "$s" "$them"; then env+=(-e FED_DIRECTORY_PER_COUNTERPARTY=1); fi
  case "$avenue" in
    goatbuilder) docker exec "${env[@]}" -w /opt/goat "$h" goatbuilder -C /opt/goat --yes federate "$them" --as "$s" --from "$from" --to "$to" ;;
    script)      docker exec "${env[@]}" -w /opt/goat "$h" ops/scripts/peering-standup.sh "$them" --as "$s" --from "$from" --to "$to" ;;
    *) die "unknown avenue $avenue" ;;
  esac
}

# The peering directory: saltlick on the boundary network, its write budget off, and a TLS
# front in its network namespace issuing a certificate for its address from a local CA.
# Each edge trusts that CA through SSL_CERT_FILE.
start_directory() {
  docker run -d --name "$NP-directory" "${LABEL[@]}" "${NOPROXY[@]}" --network "$NP-boundary" --ip "$DIRECTORY_IP" \
    -e SALTLICK_WRITE_LIMIT=0 -e SALTLICK_READ_LIMIT=0 "$SALTLICK_IMAGE" >/dev/null
  docker run -d --name "$NP-directory-tls" "${LABEL[@]}" "${NOPROXY[@]}" --network "container:$NP-directory" "$DIRECTORY_TLS_IMAGE" \
    caddy reverse-proxy --from "https://$DIRECTORY_IP:8443" --to 127.0.0.1:8080 >/dev/null
  local s
  for _ in $(seq 1 30); do
    if docker cp -q "$NP-directory-tls":/data/caddy/pki/authorities/local/root.crt "$WORK/directory-ca.pem" 2>/dev/null; then
      # /etc/fed-e2e on each edge is its keys folder, mounted read-only.
      for s in $(partner_list); do install -m 0644 "$WORK/directory-ca.pem" "$WORK/$s/keys/directory-ca.pem"; done
      docker exec $HP-${A}-edge curl -fsS --cacert /etc/fed-e2e/directory-ca.pem "https://$DIRECTORY_IP:8443/healthz" >/dev/null 2>&1 && return 0
    fi
    sleep 1
  done
  die "the peering directory did not answer over TLS at https://$DIRECTORY_IP:8443: $(docker logs "$NP-directory" 2>&1 | tail -2)"
}

# Phase 5 goes through the directory. The side that ran it first finds the other's entry
# missing and runs it again. Then the voice call, as two operators do it: each writes down
# both verifying keys, read back independently of the directory.
exchange() { # $1 the side that ran phase 5 first, $2 the other side, $3 avenue, $4 scenario number
  local first="$1" second="$2" avenue="$3" n="$4" s them w
  if nodir "$first" "$second"; then
    # By hand, as FED_NO_DIRECTORY=1 tells each operator: our signed package, our CA
    # certificate and our SPIFFE bundle to them, theirs to us. Compose still checks
    # their package against the key read back on the call.
    for s in "$first" "$second"; do
      them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
      docker cp -q "$(drv_host "$s"):/var/lib/goat-federation/$them/ours.canonical.json" "$WORK/$s/handover-$them.json"
      docker cp -q "$WORK/$s/handover-$them.json" "$(drv_host "$them"):/var/lib/goat-federation/$s/theirs.canonical.json"
      docker cp -q "$WORK/$s/keys/ca.pem" "$(drv_host "$them"):/var/lib/goat-federation/$s/theirs-ca.pem"
      docker cp -q "$(drv_host "$s"):/var/lib/goat-federation/$them/ours.spiffe-bundle" "$WORK/$s/handover-$them.bundle"
      docker cp -q "$WORK/$s/handover-$them.bundle" "$(drv_host "$them"):/var/lib/goat-federation/$s/theirs.spiffe-bundle"
    done
  fi
  # The keyring (each party's verifying key, exchanged over the independently authenticated
  # channel) is in place before the directory is read again: a per-counterparty package's CA
  # and bundle stay <file>.unconfirmed until the partner's key is in it.
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    printf '%s=%s\n%s=%s\n' "$s" "$(cat "$WORK/$s/keys/signing.pub")" "$them" "$(cat "$WORK/$them/keys/signing.pub")" > "$WORK/$s/keys.txt"
    docker cp -q "$WORK/$s/keys.txt" "$(drv_host "$s"):/var/lib/goat-federation/$them/keys.txt"
  done
  if ! nodir "$first" "$second"; then
    # Each side reads the directory again, now with the keyring: the first for the package
    # the second published after it, the second to confirm what it fetched.
    rec "s$n-$first-$second-phase-5-again" --expect-in "Directory step" -- bash -c "drive '$first' '$second' '$avenue' 5 5"
    rec "s$n-$second-$first-phase-5-again" --expect-in "Directory step" -- bash -c "drive '$second' '$first' '$avenue' 5 5"
  fi
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"; w="/var/lib/goat-federation/$them"
    rec "s$n-$s-$them-their-files-are-in-place" -- docker exec "$(drv_host "$s")" sh -c \
      "test -s $w/theirs.canonical.json && test -s $w/theirs-ca.pem && test -s $w/theirs.spiffe-bundle"
    # The partner CA as placed here, for link_state to compare against later.
    docker exec "$(drv_host "$s")" sha256sum "$w/theirs-ca.pem" 2>/dev/null | cut -d' ' -f1 > "$WORK/ca-sha-$s-$them" || true
  done
  nodir "$first" "$second" && return 0
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    # A per-counterparty slot exists where this side publishes one: goatbuilder's phase 5 by
    # default, or the script avenue when PERCP names the pair. A side that publishes one slot
    # records both checks as not applicable, with why, so the record shows them.
    if [ "$(side_avenue "$s" "$first" "$avenue" "")" != goatbuilder ] && ! percp "$s" "$them"; then
      local why="$s publishes one slot (script avenue without PERCP for $s:$them)"
      rec "s$n-directory-slot-$s-for-$them-holds-$s-package-not-applicable" -- echo "not applicable: $why"
      rec "s$n-$s-placed-$them-package-from-its-slot-not-applicable" -- echo "not applicable: $why"
      continue
    fi
    slot_holds_ours "$n" "$s" "$them"
    rec "s$n-$s-placed-$them-package-from-its-slot" -- docker exec "$(drv_host "$s")" sh -c \
      "test ! -e /var/lib/goat-federation/$them/theirs.pointer.json || { echo 'held behind a pointer:'; cat /var/lib/goat-federation/$them/theirs.pointer.json; exit 1; }; echo 'no theirs.pointer.json'"
  done
}

# The directory's slot for $3 under $2's entry holds exactly $2's package for that peering.
slot_holds_ours() { # $1 scenario, $2 us, $3 them, [$4 step name suffix]
  local n="$1" s="$2" them="$3" sfx="${4:-}" h; h="$(drv_host "$2")"
  rec "s$n-directory-slot-$s-for-$them-holds-$s-package$sfx" -- docker exec "$h" sh -c \
    "a=\$(curl -fsS --cacert /etc/fed-e2e/directory-ca.pem https://$DIRECTORY_IP:8443/v1/parties/$s/packages/$them | sha256sum | cut -d' ' -f1)
     b=\$(sha256sum /var/lib/goat-federation/$them/ours.canonical.json | cut -d' ' -f1)
     echo \"slot \$a, ours.canonical.json \$b\"; [ -n \"\$a\" ] && [ \"\$a\" = \"\$b\" ]"
}

# Phase 10, as an operator does it: check their CA against the fingerprint in the signed
# agreement, place it, splice the rendered fragment with the real assembler, and restart
# the core on the certificate phase 8 minted.
review_and_admit() { # $1 sovereign, $2 the peering being admitted, [$3 scenario number]
  local s="$1" them="$2" n="${3:-0}" w d t h; w="/var/lib/goat-federation/$them"; d="$WORK/$s/applied-$them"; h="$(drv_host "$s")"
  rm -rf "$d"; mkdir -p "$d"
  # A phase that failed leaves no agreement or partner CA: recorded as a failed step, so the
  # run reports the check, instead of ending the whole run on docker cp's error.
  if ! docker cp -q "$h:$w/agreement.json" "$WORK/$s/agreement-$them.json" 2>/dev/null \
     || ! docker cp -q "$h:$w/theirs-ca.pem" "$d/theirs-ca.pem" 2>/dev/null; then
    rec "s$n-$s-review-and-admit-$them" -- bash -c "echo '$s: no agreement.json or theirs-ca.pem under $w on $h; an earlier phase did not produce them'; exit 1"
    return 0
  fi
  local want got
  want="$(python3 -c 'import json,sys; ag=json.load(open(sys.argv[1])); print([p["ca_fingerprint"] for p in ag["parties"] if p["sovereign_id"]==sys.argv[2]][0])' "$WORK/$s/agreement-$them.json" "$them")"
  got="sha256:$(openssl x509 -in "$d/theirs-ca.pem" -outform DER | sha256sum | cut -d' ' -f1)"
  [ "$want" = "$got" ] || die "$s: $them's CA does not match the agreement: $got, agreed $want"
  host_exec "$h" install -m 0644 "$w/theirs-ca.pem" "$w/pki/partner-ca.pem"
  # The core admits every peering admitted so far: one fragment per partner, reviewed
  # here, joined region by region (acl-assemble.py reads a repeated region header as
  # more of the same region).
  : > "$d/fragment.json5"
  for t in $(partners "$s"); do
    if docker exec "$h" test -s "/var/lib/goat-federation/$t/applied/ops/federation/acl/$t-fragment.json5"; then
      docker cp -q "$h:/var/lib/goat-federation/$t/applied/ops/federation/acl/$t-fragment.json5" "$d/fragment-$t.json5"
      cat "$d/fragment-$t.json5" >> "$d/fragment.json5"
    fi
  done
  if [ "$FE2E_CORE" = role ]; then admit_by_role "$s" "$them" "$d" "$n"; return 0; fi
  python3 "$ACL_ASSEMBLE" assemble --seed "$WORK/$s/core-seed.json5" --org "$d/fragment.json5" --out "$d/core.json5"
  docker cp -q "$d/core.json5" "$HP-$s-core:/etc/goat-core/config.json5"
  docker cp -q "$h:$w/pki/core.pem" "$d/core.pem"
  docker cp -q "$h:$w/pki/core-key.pem" "$d/core-key.pem"
  chmod 0644 "$d/core-key.pem"
  docker cp -q "$d/core.pem" "$HP-$s-core:/etc/goat-core/core.pem"
  docker cp -q "$d/core-key.pem" "$HP-$s-core:/etc/goat-core/core-key.pem"
  host_exec "$HP-$s-core" docker restart "$s-zenoh-router" >/dev/null
}

# A fixed id, because a peer matching no ACL subject is logged by its id alone.
probe_zid() { printf 'f%s' "$(printf '%s-%s' "$1" "$2" | sha256sum | cut -c1-31)"; }

# A client session holding this sovereign's identity, on its edge host, dialling the far
# edge across the tunnel. What the far edge's ACL does with it is the tier-3 evidence.
# far_ca_from HOST WORK DEST: the CA set a party holds for its partner (WORK/pki/partner-ca.pem
# on its driver HOST, the set its own edge trusts the partner's edge by), as a probe's
# far-ca.pem at DEST. A copy an earlier run left is removed first; when the party holds no
# set, it says so and returns 1.
far_ca_from() {
  rm -f "$3"
  docker cp -q "$1:$2/pki/partner-ca.pem" "$3" 2>/dev/null && return 0
  echo "far-ca: $1 holds no CA set at $2/pki/partner-ca.pem (its admission of the peering has not run), so the probes have none to trust the far edge by" >&2
  return 1
}
start_probe() { # $1 sovereign, $2 them, $3 name, $4 cert, $5 key, $6 rest port, [$7 the partner CA, default <work>/pki/partner-ca.pem]
  local s="$1" them="$2" name="$3" cert="$4" key="$5" port="$6" w far_ip dir far_ca
  w="/var/lib/goat-federation/$them"; dir="/etc/fed-probe-$them-$name"
  far_ca="${7:-$w/pki/partner-ca.pem}"
  far_ip="$(python3 -c 'import json,sys,ipaddress as i; ag=json.load(open(sys.argv[1])); h=list(i.ip_network(ag["transport"]["link_subnet"])); ps=[p["sovereign_id"] for p in ag["parties"]]; print(h[ps.index(sys.argv[2])])' "$WORK/$s/agreement-$them.json" "$them")"
  sed "s/__FAR_LINK_IP__/$far_ip/; s/__REST_ADDR__/0.0.0.0/; s/__REST_PORT__/$port/; s/__ZID__/$(probe_zid "$s-$them" "$name")/" "$HERE/probe.json5" > "$WORK/$s/probe-$them-$name.json5"
  host_exec "$HP-$s-edge" install -d -m 0755 "$dir"
  docker cp -q "$WORK/$s/probe-$them-$name.json5" "$HP-$s-edge:$dir/config.json5"
  # The probe's files are read where the driver keeps them (the edge, or the workspace) and
  # placed on the edge, where the probe runs.
  local f src; mkdir -p "$WORK/$s/probe-$them-$name"
  for f in "far-ca.pem:$far_ca" "cert.pem:$cert" "key.pem:$key"; do
    src="${f#*:}"; f="${f%%:*}"
    docker cp -q "$(drv_host "$s"):$src" "$WORK/$s/probe-$them-$name/$f"
    chmod 0644 "$WORK/$s/probe-$them-$name/$f"
    docker cp -q "$WORK/$s/probe-$them-$name/$f" "$HP-$s-edge:$dir/$f"
  done
  host_exec "$HP-$s-edge" docker rm -f "fed-probe-$them-$name" >/dev/null 2>&1 || true
  host_exec "$HP-$s-edge" docker run -d --name "fed-probe-$them-$name" --network host --restart on-failure -v "$dir:/probe:ro" \
    -e RUST_LOG=zenoh=info "$ZENOH_IMAGE" -c /probe/config.json5 >/dev/null
  for _ in $(seq 1 30); do
    curl -s -m 2 -o /dev/null "http://$(edge_ip "$s"):$port/@/**" && return 0
    sleep 2
  done
  host_exec "$HP-$s-edge" docker logs "fed-probe-$them-$name" 2>&1 | tail -20 || true
  die "probe $name toward $them did not come up on $s"
}

# Phase 14, run by the one party that owns both sides: only a drill has that. The driver's
# own acceptance.sh, unmodified, FED_ACCEPTANCE_STRICT so that no check may be skipped.
accept_as() { # $1 sovereign, $2 them, $3 avenue
  local s="$1" them="$2" avenue="$3" w; w="$WORK/$s/fedwork-$them"
  mkdir -p "$w"; cp "$WORK/$s/agreement-$them.json" "$w/agreement.json"
  local env=(
    "FED_WORK=$w" "GOAT_AWS_MODE=none" "FED_ACCEPTANCE_STRICT=1"
    # The harness starts each core's responder itself (phase 14 above).
    "FED_ACCEPTANCE_RESPONDER=0"
    # The checks read the acceptance-counts line, which goatbuilder shows at verbose.
    "GOATBUILDER_LEVEL=${GOATBUILDER_LEVEL:-verbose}"
    "FED_OURS_REST=http://$(core_ip "$s"):8000" "FED_THEIRS_REST=http://$(core_ip "$them"):8000"
    "FED_EDGE_LOG_OURS=docker exec $HP-$s-edge docker logs goat-zenoh-edge-$them"
    "FED_PROBE_THEIRS_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8101)"
    "FED_PROBE_FORGED_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8102)" "FED_PROBE_FORGED_ZID=$(probe_zid "$them-$s" forged)"
    "FED_PROBE_IMPERSONATE_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8103)" "FED_PROBE_IMPERSONATE_ZID=$(probe_zid "$them-$s" impersonate)"
    "FED_SPIRE_OURS=docker exec $HP-$s-core docker exec spire-server /opt/spire/bin/spire-server"
    "FED_SPIRE_THEIRS=docker exec $HP-$them-core docker exec spire-server /opt/spire/bin/spire-server"
  )
  case "$avenue" in
    goatbuilder) env "${env[@]}" "$GB" -C "$WORK/$s/clone" --yes federate "$them" --as "$s" --work "$w" --from 14 --to 14 ;;
    script)      env "${env[@]}" "$WORK/$s/clone/ops/scripts/peering-standup.sh" "$them" --as "$s" --from 14 --to 14 ;;
  esac
}

# The helpers every `rec ... bash -c` runs in a child shell.
export_helpers() {
  export -f drive host_exec other party_pos octet core_ip edge_ip boundary_ip die partners pidx iface wgport \
    spire_out rp_metrics probe_port ctx_of pair_subnet nodir percp partner_list accept_as probe_zid td round_trip round_trip_eventually \
    core_deploy core_ca core_config drv_host ops_ip link_state fe2e_signing_key
  for _p in $PARTIES; do export "P_$_p"; done
  export NODIR PERCP WORK GB REPO HERE SRC RECORD DIRECTORY_IP FE2E_DRIVER
}

# The hosts of every party in this scenario, the directory, and the isolation checks.
setup_hosts() { # $1 scenario number
  local n="$1" s a b
  teardown
  for s in $(partner_list); do docker network create "${LABEL[@]}" --subnet "$NB.$(octet "$s").0/24" "$NP-$s" >/dev/null; done
  docker network create "${LABEL[@]}" --internal --subnet "$NB.3.0/24" "$NP-boundary" >/dev/null
  for s in $(partner_list); do gen_sovereign "$s"; done
  for s in $(partner_list); do
    start_host "$HP-$s-core" "$s" "$(core_ip "$s")"
    # shellcheck disable=SC2046
    start_host "$HP-$s-edge" "$s" "$(edge_ip "$s")" $(solo_edge_args "$s")
    attach_boundary "$s"
    # The operator's workspace: the internal network only, never the boundary.
    [ "$FE2E_DRIVER" != workspace ] || start_host "$HP-$s-ops" "$s" "$(ops_ip "$s")"
  done
  for s in $(partner_list); do
    wait_ready "$HP-$s-core"; wait_ready "$HP-$s-edge"
    [ "$FE2E_DRIVER" != workspace ] || wait_ready "$HP-$s-ops"
  done
  for s in $(partner_list); do start_core "$s"; done
  for s in $(partner_list); do docker save "$RP_TAG" | docker exec -i "$HP-$s-core" docker load -q >/dev/null; done
  for s in $(partner_list); do host_exec "$(drv_host "$s")" sh -c "[ -d /opt/goat/.git ] || git clone -q /srv/goat.git /opt/goat"; done
  # A partner outside the lab: no directory (phase 5 by hand), and nothing to isolate from.
  [ "$FE2E_PARTNER" = external ] && return 0
  start_directory

  say "scenario $n: the isolation the rest of the run depends on"
  for a in $(partner_list); do
    for b in $(partner_list); do
      [ "$a" = "$b" ] && continue
      rec "s$n-$a-core-cannot-reach-$b-boundary" --expect-exit 1 -- docker exec "$HP-$a-core" ping -c1 -W2 "$(boundary_ip "$b")"
      rec "s$n-$a-core-cannot-reach-$b-core" --expect-exit 1 -- docker exec "$HP-$a-core" ping -c1 -W2 "$(core_ip "$b")"
      rec "s$n-$a-edge-cannot-reach-$b-core" --expect-exit 1 -- docker exec "$HP-$a-edge" ping -c1 -W2 "$(core_ip "$b")"
      rec "s$n-$a-edge-shares-the-boundary-with-$b" -- docker exec "$HP-$a-edge" ping -c1 -W2 "$(boundary_ip "$b")"
    done
  done
}

# The avenue one side drives: the first side (and both, by default) drives $3; the other
# side drives $4 when given. $1 the side, $2 the first side.
side_avenue() { if [ "$1" != "$2" ] && [ -n "${4:-}" ]; then echo "$4"; else echo "$3"; fi; }

# One peering, phases 1-14 from both sides. $1 scenario, $2 the side that listens and goes
# first, $3 the other side, $4 avenue, [$5 the other side's avenue, default $4].
peer_up() { peer_agree "$@"; peer_finish "$@"; }

# peer_up's first half: phases 1-10 from both sides, up to one agreement each side holds and
# the review. A unit that needs two peerings agreed before either is admitted (a shared edge,
# where admitting one checks the other's agreement) calls the halves itself. Same arguments.
peer_agree() {
  local n="$1" first="$2" second="$3" avenue="$4" avenue2="${5:-}" s them
  prepare_edge "$first" "$second" true
  prepare_edge "$second" "$first" false
  local want5="exchange through the directory"; nodir "$first" "$second" && want5="exchange packages by hand"

  say "scenario $n: $first <-> $second phases 1-4, each side, up to the exchange ($avenue${avenue2:+ and $avenue2})"
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    rec "s$n-$s-$them-phases-1-to-5" --expect-in "$want5" -- bash -c "drive '$s' '$them' '$(side_avenue "$s" "$first" "$avenue" "$avenue2")' 1 5"
  done
  exchange "$first" "$second" "$avenue" "$n"

  say "scenario $n: $first <-> $second phases 6-9, each side, up to the review"
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    rec "s$n-$s-$them-phases-6-to-10" --expect-in "review what apply rendered" -- bash -c "drive '$s' '$them' '$(side_avenue "$s" "$first" "$avenue" "$avenue2")' 6 10"
  done
  rec "s$n-$first-$second-both-sides-hold-one-agreement" -- bash -c \
    "a=\$(docker exec $(drv_host "$first") sha256sum /var/lib/goat-federation/$second/agreement.json | cut -d' ' -f1); b=\$(docker exec $(drv_host "$second") sha256sum /var/lib/goat-federation/$first/agreement.json | cut -d' ' -f1); echo \"\$a \$b\"; [ -n \"\$a\" ] && [ \"\$a\" = \"\$b\" ]"
  rec "s$n-$first-$second-the-agreement-selected-wireguard" --expect-in '"kind":"wireguard"' -- docker exec "$(drv_host "$first")" cat "/var/lib/goat-federation/$second/agreement.json"
}

# peer_up's second half: each side's review and admission, phases 11-14 and acceptance.
peer_finish() {
  local n="$1" first="$2" second="$3" avenue="$4" avenue2="${5:-}" s them i
  i="$(iface "$first" "$second")"
  review_and_admit "$first" "$second" "$n"
  review_and_admit "$second" "$first" "$n"

  say "scenario $n: $first <-> $second phases 11-12, each side: the transport, the edge, the republisher"
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    rec "s$n-$s-$them-phases-11-to-12" --expect-in "open the wireguard transport" --expect-in "goat-fed-republisher-$them is running" -- bash -c "drive '$s' '$them' '$(side_avenue "$s" "$first" "$avenue" "$avenue2")' 11 12"
    rec "s$n-$s-$them-republisher-maps-both-sets" --expect-in "release release/all/** -> wire from/$s/all/**" --expect-in "release release/$them/** -> wire from/$s/$them/**" \
      -- docker exec "$HP-$s-core" docker logs "goat-fed-republisher-$them"
  done
  rec "s$n-$first-$second-a-wireguard-handshake" -- bash -c \
    "for _ in \$(seq 1 30); do t=\$(docker exec $HP-$first-edge wg show $i latest-handshakes | cut -f2); [ \"\${t:-0}\" != 0 ] && break; sleep 2; done; docker exec $HP-$first-edge wg show $i latest-handshakes | cut -f2; [ \"\${t:-0}\" != 0 ]"
  rec "s$n-$first-$second-fabric-port-closed-on-the-boundary" --expect-exit 1 -- docker exec "$HP-$first-edge" bash -c "exec 3<>/dev/tcp/$(boundary_ip "$second")/7448"

  say "scenario $n: $first <-> $second phase 13, each side: the SPIRE trust domains"
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    rec "s$n-$s-$them-phase-13" --expect-in "federate the SPIRE trust domains" -- bash -c "drive '$s' '$them' '$(side_avenue "$s" "$first" "$avenue" "$avenue2")' 13 13"
  done

  say "scenario $n: $first <-> $second phase 14 from both sides, positives and refusals together"
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    host_exec "$HP-$s-core" sh -c 'cat > /usr/local/bin/fed-responder.py' < "$SRC/ops/federation/roundtrip/responder.py"
    docker exec -d "$HP-$s-core" python3 /usr/local/bin/fed-responder.py "from/$them" "release/all"
    start_probe "$s" "$them" agreed "/var/lib/goat-federation/$them/pki/peering-outward.pem" "/var/lib/goat-federation/$them/pki/peering-outward-key.pem" "$(probe_port "$s" "$them" 8101)"
    start_probe "$s" "$them" forged /etc/fed-e2e/forged.pem /etc/fed-e2e/forged-key.pem "$(probe_port "$s" "$them" 8102)"
    start_probe "$s" "$them" impersonate "/etc/fed-e2e/impersonate-$them.pem" "/etc/fed-e2e/impersonate-$them-key.pem" "$(probe_port "$s" "$them" 8103)"
  done
  accept_pair "$n" "$first" "$second" "$avenue" "" "$avenue2"
}

accept_pair() { # $1 scenario, $2 a, $3 b, $4 avenue, $5 label suffix, [$6 b's avenue, default $4]
  local n="$1" a="$2" b="$3" avenue="$4" sfx="$5" avenue2="${6:-}" s them
  for s in "$a" "$b"; do
    them="$([ "$s" = "$a" ] && echo "$b" || echo "$a")"
    rec "s$n-acceptance-as-$s-with-$them$sfx" --expect-in "acceptance-counts:" --expect-in "skip=0" --expect-in "fail=0" --expect-not-in "ACCEPTANCE FAILED" --expect-not-in "ACCEPTANCE INCOMPLETE" \
      -- bash -c "accept_as '$s' '$them' '$(side_avenue "$s" "$a" "$avenue" "$avenue2")'"
  done
}

round_trip() { # $1 sender, $2 receiver, $3 seconds: one try
  BASE="http://$(core_ip "$1"):8000" "$SRC/ops/federation/roundtrip/fedcheck.sh" release/all "from/$2" "$3"
}
# The link between two sovereigns as it stands: each edge's WireGuard handshakes, its edge
# router's connection lines, its republisher's last lines, and the partner CA against the one
# placed at the exchange (and any .unconfirmed file). $1 first, $2 second.
link_state() {
  local s them w
  for s in "$1" "$2"; do
    them="$(other "$s")"; w="/var/lib/goat-federation/$them"
    echo "--- $s edge: latest handshakes"; docker exec "$HP-$s-edge" wg show "$(iface "$s" "$them")" latest-handshakes 2>&1
    echo "--- $s edge router toward $them: connection lines"
    docker exec "$HP-$s-edge" docker logs --tail 400 "goat-zenoh-edge-$them" 2>&1 | grep -iE 'unable to connect|tls|handshake|new session|close session|closed|lease|reconnect|connected' | tail -15 | cut -c1-300
    echo "--- $s republisher toward $them: last lines"; docker exec "$HP-$s-core" docker logs --tail 15 "goat-fed-republisher-$them" 2>&1 | cut -c1-300
    echo "--- $s edge: TCP sessions on the fabric ports (7448 to the partner, 7447 to its core)"
    docker exec "$HP-$s-edge" ss -tn '( sport = :7448 or dport = :7448 or sport = :7447 or dport = :7447 )' 2>&1 | head -20
    echo "--- $s edge: the tunnel's nft table"
    docker exec "$HP-$s-edge" nft list table inet "goat_peering_wg_$(iface "$s" "$them" | sed 's/^wg-//')" 2>&1 | head -40
    echo "--- $s partner CA: placed $(cat "$WORK/ca-sha-$s-$them" 2>/dev/null || echo unknown), now $(docker exec "$(drv_host "$s")" sha256sum "$w/theirs-ca.pem" 2>/dev/null | cut -d' ' -f1); unconfirmed: $(docker exec "$(drv_host "$s")" sh -c "ls $w/*.unconfirmed 2>/dev/null" | tr '\n' ' ')"
  done
}

round_trip_eventually() { # $1 sender, $2 receiver
  local out s
  for _ in 1 2 3 4 5 6; do out="$(round_trip "$1" "$2" 20)" && { echo "$out"; return 0; }; sleep 10; done
  echo "$out"
  # Why it did not come back: the tunnels in full, then the link as it stands.
  for s in "$1" "$2"; do echo "--- $s edge: wg show all"; docker exec "$HP-$s-edge" wg show all 2>&1 | head -40; done
  link_state "$1" "$2"
  return 1
}

# The failures that make the passes mean something, for a two-party scenario.
failures() { # $1 scenario, $2 first, $3 second
  local n="$1" first="$2" second="$3" s them i
  i="$(iface "$first" "$second")"
  # F-424: a partner authority on a core router IS an authorization grant.
  # Both subjects are printed by the runner's openssl: the host image's openssl
  # may format names differently (3.5 drops the spaces around '=').
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    rec "s$n-$s-core-trusts-only-its-own-ca" -- bash -c \
      "docker exec $HP-$s-core sh -c 'grep -c BEGIN $(core_ca "$s")' | grep -qx 1 && [ \"\$(docker exec $HP-$s-core cat $(core_ca "$s") | openssl x509 -noout -subject)\" = \"\$(openssl x509 -in '$WORK/$s/keys/ca.pem' -noout -subject)\" ]"
    rec "s$n-$s-tunnel-carried-it" -- bash -c \
      "docker exec $HP-$s-edge wg show $(iface "$s" "$them") transfer | awk '{print; if (\$2 < 1 || \$3 < 1) exit 1}'"
  done
  # A round trip that cannot fail is not a check: cut on one side, and it fails.
  # The republisher is the only writer of our wire name: stop it, and nothing crosses.
  rec "s$n-stop-the-republisher" -- docker exec "$HP-$first-core" docker stop "goat-fed-republisher-$second"
  rec "s$n-round-trip-fails-without-the-republisher" --expect-exit 1 --expect-in "FAIL" -- bash -c "round_trip '$first' '$second' 15"
  rec "s$n-start-the-republisher" -- docker exec "$HP-$first-core" docker start "goat-fed-republisher-$second"
  rec "s$n-round-trip-passes-with-the-republisher" --expect-in "PASS" -- bash -c "round_trip_eventually '$first' '$second'"
  rec "s$n-cut-the-link" -- docker exec "$HP-$second-edge" systemctl stop "goat-peering-wg@$(iface "$second" "$first")"
  rec "s$n-round-trip-fails-when-cut" --expect-exit 1 --expect-in "FAIL" -- bash -c "round_trip '$first' '$second' 15"
  rec "s$n-restore-the-link" -- docker exec "$HP-$second-edge" systemctl start "goat-peering-wg@$(iface "$second" "$first")"
  # Evidence, not a check: the link right after the restore.
  link_state "$first" "$second" > "$RECORD/s$n-link-after-restore.txt" 2>&1 || true
  rec "s$n-round-trip-passes-again" --expect-in "PASS" -- bash -c "round_trip_eventually '$first' '$second'"
  # F-495: the role refuses without a recorded reason, and refuses any other transport.
  for s in "$first" "$second"; do
    them="$([ "$s" = "$first" ] && echo "$second" || echo "$first")"
    docker exec "$HP-$s-edge" cat "/var/log/goat-peering-wg-$(iface "$s" "$them")-state.json" > "$RECORD/s$n-$s-$them-wg-state.json" 2>&1 || true
  done
  local ans="cd /opt/goat/ops/ansible && GOAT_AWS_MODE=none GOAT_ANSIBLE_TRUNK_REMOTE=origin ../scripts/with-aws none -- ../scripts/ansible-preflight.sh -i inventory/peering-edges.ini --limit ${first}_edge -e fed_edge_group=${first}_edge -e fed_work=/var/lib/goat-federation/$first -e fed_counterparty=/var/lib/goat-federation/$first/theirs.canonical.json"
  rec "s$n-wireguard-refused-without-a-waiver" --expect-exit 2 --expect-in "goat-peering-wg refuses" -- docker exec "$HP-$second-edge" bash -c "$ans -e peering_wg_fips_waived_reason= peering-wg.yml"
  rec "s$n-wireguard-refused-under-another-transport" --expect-exit 2 --expect-in "goat-peering-wg refuses" -- docker exec "$HP-$second-edge" bash -c "$ans -e goat_peering_transport_kind=ipsec-fips -e peering_wg_kind=ipsec-fips peering-wg.yml"
  # The guards run on what this sovereign generated, in its own repository.
  for g in check-spire-federated-trust-files.sh check-federated-trust-retirement.sh; do
    rec "s$n-guard-${g%.sh}" -- bash -c "docker cp -q $HP-${A}-edge:/var/lib/goat-federation/${B}/applied/ops/ansible/group_vars/${B}_edge/. '$WORK/${A}/clone/ops/ansible/group_vars/${B}_edge/' && git -C '$WORK/${A}/clone' add -A && git -C '$WORK/${A}/clone' -c user.name=e2e -c user.email=e2e@localhost commit -q --allow-empty -m generated && '$WORK/${A}/clone/ops/ci/$g'"
  done
}

collect() { # $1 scenario
  local n="$1" s them
  for s in $(partner_list); do
    docker exec "$HP-$s-core" sh -c "docker logs $s-zenoh-router 2>&1 | tail -200" > "$RECORD/s$n-$s-core-router.log" 2>&1 || true
    docker exec "$HP-$s-core" sh -c "docker logs spire-server 2>&1 | tail -100" > "$RECORD/s$n-$s-spire.log" 2>&1 || true
    for them in $(partners "$s"); do
      docker exec "$HP-$s-edge" sh -c "docker logs goat-zenoh-edge-$them 2>&1 | tail -400" > "$RECORD/s$n-$s-$them-edge-router.log" 2>&1 || true
      docker exec "$HP-$s-core" sh -c "docker logs goat-fed-republisher-$them 2>&1 | tail -200" > "$RECORD/s$n-$s-$them-republisher.log" 2>&1 || true
      docker exec "$HP-$s-edge" wg show "$(iface "$s" "$them")" > "$RECORD/s$n-$s-$them-wg.txt" 2>&1 || true
    done
  done
}

scenario() { # $1 number, $2 first side (it also listens), $3 avenue
  local n="$1" first="$2" avenue="$3" second; second="$(other "$first")"
  set_partners "$A" "$B"; set_partners "$B" "$A"; set_partners "$C" ""; NODIR=""
  export_helpers
  say "scenario $n: $first listens and goes first; avenue $avenue"
  setup_hosts "$n"
  peer_up "$n" "$first" "$second" "$avenue"
  say "scenario $n: the failures that make the passes mean something"
  failures "$n" "$first" "$second"
  collect "$n"
}

# --- scenario 3: one party, two peerings, one edge host and one core host ---------------

# What a peering owns on the shared hosts, printed so that two prints compare: its
# interface (key, port, peer, address), its firewall table without counters, its files,
# its containers' start times and images, and every SPIRE forward unit that is not named
# for the peering being changed. $1 us, $2 the peering to print, $3 the peering being changed.
snap() {
  local s="$1" them="$2" changing="$3" i t
  i="$(iface "$s" "$them")"; t="goat_peering_$(echo "$i" | tr -c 'a-zA-Z0-9_\n' _)"
  docker exec "$HP-$s-edge" bash -c "
    wg show $i dump | awk 'NR==1{print \"iface\", \$2, \$3} NR>1{print \"peer\", \$1, \$3, \$4, \$8}'
    ip -o -4 addr show dev $i | awk '{print \"addr\", \$4}'
    nft list table inet $t | sed -E 's/counter packets [0-9]+ bytes [0-9]+/counter/'
    sha256sum /etc/goat-peering-wg/$i.env /etc/goat-peering-wg/$i.nft /etc/goat-zenoh-edge-$them/config.json5 /opt/goat-zenoh-edge-$them/docker-compose.yml
    docker inspect -f '{{.Name}} {{.State.StartedAt}} {{.Image}}' goat-zenoh-edge-$them
    for u in /etc/systemd/system/goat-peering-bundle-*; do
      case \"\$u\" in *-$changing.*) continue ;; esac
      [ -e \"\$u\" ] || continue
      sha256sum \"\$u\"; systemctl show -p ActiveEnterTimestamp -p ActiveState \"\$(basename \"\$u\")\"
    done" 2>&1
  docker exec "$HP-$s-core" bash -c "
    docker inspect -f '{{.Name}} {{.State.StartedAt}} {{.Image}}' goat-fed-republisher-$them
    sha256sum /etc/goat-fed-republisher-$them/* /opt/goat-fed-republisher-$them/docker-compose.yml" 2>&1
}

# A staged sample crosses to the partner whose agreement offers its set, and only there.
set_isolation() { # $1 scenario, $2 us, $3 label
  local n="$1" s="$2" label="$3" nonce t u
  nonce="iso$(date +%s)$$"
  for t in $(partners "$s"); do
    curl -s -m 8 -X PUT -d "$t-$nonce" "http://$(core_ip "$s"):8000/release/$t/$nonce" -o /dev/null
  done
  for t in $(partners "$s"); do
    rec "s$n-$label-$t-receives-its-own-set" -- bash -c \
      "for _ in \$(seq 1 30); do r=\$(curl -s -m 5 'http://$(core_ip "$t"):8000/from/$s/$t/$nonce'); case \"\$r\" in *value*) echo \"\$r\"; exit 0 ;; esac; sleep 1; done; echo 'not received'; exit 1"
  done
  sleep 5
  for t in $(partners "$s"); do
    for u in $(partners "$s"); do
      [ "$t" = "$u" ] && continue
      rec "s$n-$label-$t-never-receives-$u-set" -- bash -c \
        "r=\$(curl -s -m 5 'http://$(core_ip "$t"):8000/from/$s/$u/**'); echo \"\$r\"; case \"\$r\" in *value*) exit 1 ;; esac; exit 0"
    done
  done
}

guard_refusals() { # $1 scenario: the refusals that keep two peerings on one host apart
  local n="$1" a="cd /opt/goat/ops/ansible && GOAT_AWS_MODE=none GOAT_ANSIBLE_TRUNK_REMOTE=origin ../scripts/with-aws none -- ../scripts/ansible-preflight.sh -i inventory/peering-edges.ini"
  local pd="-e fed_work=/var/lib/goat-federation/${C} -e fed_counterparty=/var/lib/goat-federation/${C}/theirs.canonical.json -e fed_edge_group=${C}_edge"
  rec "s$n-a-second-peering-may-not-take-the-first-ones-interface" --expect-exit 2 --expect-in "carries the peering with ${B}" -- \
    docker exec $HP-${A}-edge bash -c "$a --limit ${C}_edge $pd -e peering_wg_interface=wg-fed0 peering-wg.yml"
  rec "s$n-a-second-peering-may-not-take-the-first-ones-port" --expect-exit 2 --expect-in "listen port 51820" -- \
    docker exec $HP-${A}-edge bash -c "$a --limit ${C}_edge $pd -e peering_wg_listen_port=51820 peering-wg.yml"
  rec "s$n-a-second-republisher-may-not-take-the-first-ones-metrics-port" --expect-exit 2 --expect-in "goat-fed-republisher-${B}" -- \
    docker exec $HP-${A}-edge bash -c "$a --limit ${C}_core $pd -e goat_fed_republisher_metrics_port=9310 peering-republisher.yml"
  # One inventory name in two peering groups: the merge the per-peering names prevent.
  rec "s$n-preflight-refuses-one-inventory-name-in-two-peerings" --expect-exit 1 --expect-in "${A}-edge-${B} is in" -- bash -c \
    "rm -rf '$WORK/merged' && cp -R '$WORK/${A}/clone' '$WORK/merged' && sed -i 's/^${A}-edge-${C} /${A}-edge-${B} /' '$WORK/merged/ops/ansible/inventory/peering-edges.ini' && python3 '$WORK/merged/ops/federation/standup/preflight.py' ${C} --work '$WORK/merged-work' --edge-group ${C}_edge --repo '$WORK/merged'"
}

scenario3() { # [$1 avenue of the first peering, default goatbuilder] [$2 of the second, default script]
  local n=3 av1="${1:-goatbuilder}" av2="${2:-script}"
  # Both peerings through the directory, each on its own slot: A–B on goatbuilder's default,
  # A–C (the script avenue) with FED_DIRECTORY_PER_COUNTERPARTY=1.
  set_partners "$A" "$B $C"; set_partners "$B" "$A"; set_partners "$C" "$A"; NODIR=""; PERCP="$A:$C $C:$A"
  export_helpers
  say "scenario 3: ${A} federates with ${B} and with ${C} on one edge host and one core host"
  setup_hosts "$n"

  # The first peering, through the driver's $av1 avenue and the directory.
  peer_up "$n" ${A} ${B} $av1
  snap ${A} ${B} ${C} > "$RECORD/s3-${B}-before-${C}.txt"
  docker exec $HP-${A}-edge sha256sum /var/lib/goat-federation/${B}/agreement.json | cut -d' ' -f1 > "$WORK/${A}-${B}-agreement.sha"
  docker exec $HP-${A}-edge sha256sum /var/lib/goat-federation/${B}/ours.canonical.json | cut -d' ' -f1 > "$WORK/${A}-${B}-package.sha"

  # The second peering, added beside it: peering-standup.sh, packages by hand.
  peer_up "$n" ${A} ${C} $av2
  snap ${A} ${B} ${C} > "$RECORD/s3-${B}-after-${C}.txt"
  # Phase 10 for ${C} restarts ${A}'s core on the joined ACL, so the ${B}
  # peering reconnects; nothing of its own may have changed.
  rec "s3-adding-${C}-left-${B}-untouched" -- diff "$RECORD/s3-${B}-before-${C}.txt" "$RECORD/s3-${B}-after-${C}.txt"
  rec "s3-adding-${C}-left-${B}-agreement-digest" --expect-in "$(cat "$WORK/${A}-${B}-agreement.sha")" -- docker exec $HP-${A}-edge sha256sum /var/lib/goat-federation/${B}/agreement.json
  # One package per partner: A's slots for B and for C hold different packages, each A's own
  # for that peering; each pair composed against its own package, to one digest on both sides.
  slot_holds_ours 3 ${A} ${B} "-after-${C}"; slot_holds_ours 3 ${A} ${C} "-after-${C}"
  rec "s3-${A}-slots-for-${B}-and-${C}-differ" -- docker exec $HP-${A}-edge sh -c \
    "d='curl -fsS --cacert /etc/fed-e2e/directory-ca.pem https://$DIRECTORY_IP:8443/v1/parties/${A}/packages'; x=\$(\$d/${B} | sha256sum); y=\$(\$d/${C} | sha256sum); echo \"${B}: \$x\"; echo \"${C}: \$y\"; [ \"\$x\" != \"\$y\" ]"
  local t
  for t in ${B} ${C}; do
    rec "s3-${A}-${t}-one-agreement-digest-on-both-sides" -- bash -c \
      "a=\$(docker exec $(drv_host ${A}) sha256sum /var/lib/goat-federation/$t/agreement.json | cut -d' ' -f1); b=\$(docker exec $(drv_host $t) sha256sum /var/lib/goat-federation/${A}/agreement.json | cut -d' ' -f1); echo \"${A}: \$a, $t: \$b\"; [ -n \"\$a\" ] && [ \"\$a\" = \"\$b\" ]"
  done
  accept_pair "$n" ${A} ${B} $av1 "-after-${C}"

  say "scenario 3: each partner receives the sets its own agreement offers, and no other"
  set_isolation "$n" ${A} both-up
  # Each offered set is lifted once per peering that offers it: two writers of a set
  # both agreements offer. A measurement, not a check.
  for p in 9310 9311; do
    docker exec $HP-${A}-core curl -s "http://127.0.0.1:$p/metrics" 2>&1 | grep -E 'published_total' || true
  done > "$RECORD/s3-shared-set-writers.txt"

  say "scenario 3: re-running one peering's phases leaves the other untouched"
  snap ${A} ${C} ${B} > "$RECORD/s3-${C}-before-${B}-rerun.txt"
  rec "s3-rerun-${B}-phase-2" -- bash -c "drive ${A} ${B} $av1 2 2"
  rec "s3-rerun-${B}-phases-7-to-9" -- bash -c "drive ${A} ${B} $av1 7 9"
  rec "s3-rerun-${B}-phases-11-to-13" -- bash -c "drive ${A} ${B} $av1 11 13"
  snap ${A} ${C} ${B} > "$RECORD/s3-${C}-after-${B}-rerun.txt"
  rec "s3-${B}-rerun-left-${C}-untouched" -- diff "$RECORD/s3-${C}-before-${B}-rerun.txt" "$RECORD/s3-${C}-after-${B}-rerun.txt"
  rec "s3-${C}-round-trip-after-${B}-rerun" --expect-in "PASS" -- bash -c "round_trip_eventually ${A} ${C}"

  snap ${A} ${B} ${C} > "$RECORD/s3-${B}-before-${C}-rerun.txt"
  rec "s3-rerun-${C}-phase-2" -- bash -c "drive ${A} ${C} $av2 2 2"
  rec "s3-rerun-${C}-phases-7-to-9" -- bash -c "drive ${A} ${C} $av2 7 9"
  rec "s3-rerun-${C}-phases-11-to-13" -- bash -c "drive ${A} ${C} $av2 11 13"
  snap ${A} ${B} ${C} > "$RECORD/s3-${B}-after-${C}-rerun.txt"
  rec "s3-${C}-rerun-left-${B}-untouched" -- diff "$RECORD/s3-${B}-before-${C}-rerun.txt" "$RECORD/s3-${B}-after-${C}-rerun.txt"
  rec "s3-${B}-round-trip-after-${C}-rerun" --expect-in "PASS" -- bash -c "round_trip_eventually ${A} ${B}"
  accept_pair "$n" ${A} ${B} $av1 "-after-reruns"
  accept_pair "$n" ${A} ${C} $av2 "-after-reruns"
  set_isolation "$n" ${A} after-reruns

  say "scenario 3: the refusals that keep two peerings on one host apart"
  guard_refusals "$n"

  say "scenario 3: the directory still names the package ${B} composed against"
  local dir_ptr="curl -fsS --cacert /etc/fed-e2e/directory-ca.pem https://$DIRECTORY_IP:8443/v1/parties/${A}"
  rec "s3-directory-names-the-${B}-package" --expect-in "$(cat "$WORK/${A}-${B}-package.sha")" -- docker exec $HP-${A}-edge bash -c "$dir_ptr"
  # What ${B} would see if ${A} published its ${C} package as its one entry:
  # the entry and its transport offer change; ${B}'s running peering does not.
  rec "s3-what-${B}-sees-if-${A}-republishes" --expect-in "$(boundary_ip ${A}):$(wgport ${A} ${C})" -- docker exec $HP-${A}-edge bash -c \
    "SSL_CERT_FILE=/etc/fed-e2e/directory-ca.pem python3 /opt/goat/ops/federation/standup/directory.py --url https://$DIRECTORY_IP:8443 --ours /var/lib/goat-federation/${C}/ours.canonical.json --key /etc/fed-e2e/signing.key --ca /etc/fed-e2e/ca.pem --their-id ${B} --work /tmp/republish-demo >/dev/null; $dir_ptr; echo; curl -fsS --cacert /etc/fed-e2e/directory-ca.pem https://$DIRECTORY_IP:8443/v1/parties/${A}/package | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"transport_offer\"])'"
  # What the first partner composes when it reruns phases 5 to 7 against that entry.
  rec "s3-${B}-rerun-5-to-7-composes-the-same-agreement" --expect-in "$(cat "$WORK/${A}-${B}-agreement.sha")" -- bash -c \
    "drive ${B} ${A} $av1 5 7 >/dev/null 2>&1; docker exec $HP-${B}-edge sha256sum /var/lib/goat-federation/${A}/agreement.json"
  rec "s3-${B}-still-carries-after-the-republish" --expect-in "PASS" -- bash -c "round_trip_eventually ${A} ${B}"
  collect "$n"
}
