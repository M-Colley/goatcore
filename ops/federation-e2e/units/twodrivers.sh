#!/usr/bin/env bash
# units/twodrivers.sh — gate row B10 (docs/design/goatbuilder-v1-gate.md), against the contract
# in docs/design/federation-two-drivers.md: two drivers per sovereign.
#
#   the controller   ($HP-<s>-ops)   holds the CA key, the plan, every approval and the journal;
#                                    reaches the core host, and has no route to the edge host
#   the edge driver  ($HP-<s>-edrv)  holds no CA key and no lab key but its ssh key; reaches the
#                                    edge host only, on a network it shares with nothing else
#
# Both are enforced by the network: the edge driver sits on its own network with the edge host,
# and the controller's route to the edge host is a blackhole. Each side then follows the
# hand-offs the command gives, from phase 1 to phase 14.
#
# Steps: the topology checks, then the controller's phase 1 must stop with a hand-off naming the
# edge driver's `--side edge` run, and the edge driver's goatbuilder must offer `--side`; while
# either fails the unit stops there, and the contract's end-state checks (catalog:
# two-drivers-per-sovereign) read BLOCKED. Then each side follows every hand-off, each stop's
# text checked against its object; on the first side the edge half of phase TD_KILL_PHASE (11)
# is killed while its play runs (TD_KILL_MARK, ansible-playbook) and run again (lib/edgekill.sh).
# The end state is read from each controller's `federate status -o json` (lib/handoff.py
# journal, at14).
# shellcheck source=/dev/null
. "$HERE/units/workspace.sh"

for _p in $PARTIES; do HOSTS+=("$HP-$_p-edrv"); NETS+=("$NP-$_p-edrv"); done
edrv_ip() { echo "$NB.$(($(octet "$1") + 60)).30"; }
edrv_edge_ip() { echo "$NB.$(($(octet "$1") + 60)).20"; }
export -f edrv_ip edrv_edge_ip

# The edge driver: the host image, its own network with the edge host, and only an ssh key.
td_edge_driver() { # $1 sovereign
  local s="$1" o k="$WORK/$1/edrv-keys"; o="$(octet "$s")"
  mkdir -p "$k"; cp "$WORK/$s/keys/id_ed25519" "$WORK/$s/keys/id_ed25519.pub" "$k/"; chmod 0600 "$k/id_ed25519"
  docker network create "${LABEL[@]}" --internal --subnet "$NB.$((o + 60)).0/24" "$NP-$s-edrv" >/dev/null
  docker network connect --ip "$(edrv_edge_ip "$s")" "$NP-$s-edrv" "$HP-$s-edge"
  docker run -d --name "$HP-$s-edrv" --hostname "$HP-$s-edrv" "${LABEL[@]}" "${NOPROXY[@]}" --privileged --cgroupns=private \
    --network "$NP-$s-edrv" --ip "$(edrv_ip "$s")" \
    --tmpfs /run --tmpfs /run/lock -v /var/lib/docker \
    -v "$k:/etc/fed-e2e:ro" -v "$WORK/$s/origin.git:/srv/goat.git:ro" \
    -v "$(goat_of "$s"):/usr/local/bin/goat:ro" -v "$GB:/usr/local/bin/goatbuilder:ro" \
    -e container=docker "$HOST_IMAGE" >/dev/null
  wait_ready "$HP-$s-edrv"
  # The inventory names the edge host by its address on the sovereign's network, as goatbuilder's
  # probe and plays use it; the edge driver reaches that address through its own network only.
  docker exec "$HP-$s-edrv" ip route add "$(edge_ip "$s")/32" via "$(edrv_edge_ip "$s")"
  # The controller has no route to the edge host.
  docker exec "$HP-$s-ops" ip route add blackhole "$(edge_ip "$s")/32"
}

td_topology_checks() { # $1 sovereign
  local s="$1" ssh="ssh -o BatchMode=yes -o ConnectTimeout=5 -i /etc/fed-e2e/id_ed25519"
  rec "td-$s-edge-driver-reaches-the-edge" --expect-in "$HP-$s-edge" -- docker exec "$HP-$s-edrv" $ssh "goat@$(edge_ip "$s")" hostname
  rec "td-$s-edge-driver-cannot-reach-the-core" --expect-exit 1 -- docker exec "$HP-$s-edrv" bash -c "exec 3<>/dev/tcp/$(core_ip "$s")/22"
  rec "td-$s-controller-cannot-reach-the-edge" --expect-exit 1 -- docker exec "$HP-$s-ops" bash -c "timeout 5 bash -c 'exec 3<>/dev/tcp/$(edge_ip "$s")/22'"
  rec "td-$s-controller-reaches-the-core" --expect-in "$HP-$s-core" -- docker exec "$HP-$s-ops" ssh -o BatchMode=yes -o ConnectTimeout=5 "goat@$(core_ip "$s")" hostname
  rec "td-$s-edge-driver-holds-no-ca-key" -- docker exec "$HP-$s-edrv" sh -c \
    "found=\$(grep -rlE 'BEGIN (EC |RSA )?PRIVATE KEY' /etc /root /opt 2>/dev/null | grep -v '/etc/fed-e2e/id_ed25519\$' | grep -v '^/etc/ssh/' || true); [ -z \"\$found\" ] && echo 'no private key but its ssh key' || { echo \"\$found\"; exit 1; }"
}

unit_main() {
  local n=td s them
  [ "$AVENUE" = goatbuilder ] || die "the two-driver unit drives goatbuilder only, not $AVENUE"
  set_partners "$A" "$B"; set_partners "$B" "$A"; set_partners "$C" ""
  # shellcheck disable=SC2034 # NODIR is read by lib/engine.sh (nodir)
  NODIR="$A:$B $B:$A"
  export_helpers
  # TD_PHASE_14_ONLY=1: on a lab env up kept at phase 13, the acceptance steps alone, so a change
  # to phase 14 is tried in minutes, not by a new run.
  if [ "${TD_PHASE_14_ONLY:-0}" = 1 ]; then
    for s in "$A" "$B"; do td_acceptance_ready "$s"; done
    export TD_ACCEPT=1
    for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" 14 ""; done
    unset TD_ACCEPT
    for s in "$A" "$B"; do td_acceptance_done "$s"; done
    td_end_state
    return 0
  fi
  setup_hosts "$n"
  for s in "$A" "$B"; do td_edge_driver "$s"; done
  # The edge driver's key reaches the edge host (the goat account the inventory uses).
  for s in "$A" "$B"; do
    docker exec "$HP-$s-edge" sh -c "cat >> /home/goat/.ssh/authorized_keys" < "$WORK/$s/keys/id_ed25519.pub"
  done
  say "two drivers per sovereign: the topology the contract asks for, enforced by the network"
  for s in "$A" "$B"; do td_topology_checks "$s"; done

  # Each controller holds its operator's goat context (profile, CA roots, the declaration) and
  # its working directory, as peer_agree gives the one-driver units; A listens first.
  prepare_edge "$A" "$B" true
  prepare_edge "$B" "$A" false

  # The operator's declaration that this peering is run from two drivers: `drivers: two` on
  # its peerings: entry, in the controller's checkout, committed (a hand-off needs a clean tree).
  for s in "$A" "$B"; do td_declare_two "$s" "$(other "$s")"; done
  # The edge driver manages its edge over SSH from its own address.
  for s in "$A" "$B"; do td_fw_admit_edge_driver "$s"; done
  say "two drivers per sovereign: the controller hands off what only the edge reaches"
  local f0="$FAILS"
  for s in "$A" "$B"; do
    them="$(other "$s")"
    rec "td-$s-controller-phase-1-hands-off-to-the-edge-driver" --expect-in="--side edge" -- bash -c "drive '$s' '$them' goatbuilder 1 1"
    rec "td-$s-edge-driver-offers-side-edge" --expect-in="--side" -- docker exec "$HP-$s-edrv" goatbuilder federate --help
  done
  [ "$FAILS" = "$f0" ] || die "the two-driver run is not built: the controller's phase 1 gives no hand-off to an edge driver (docs/design/federation-two-drivers.md, What has to be built)"
  # Phase 5 stops for a person on each side; the signed packages, CA certificates and SPIFFE
  # bundles are exchanged by hand (FED_NO_DIRECTORY), as for the one-driver units.
  for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" "" 5; done
  exchange "$A" "$B" goatbuilder td
  # Phase 5 again on each side, over what the exchange placed: goatbuilder records the by-hand
  # step as done at --from 6 only while phase 5 reads what it read when it stopped (run.rs,
  # Run::begin), and the exchange changed that.
  for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" 5 5; done
  # Phase 10 stops for a person on each side: review what apply rendered, admit the edge on the core.
  for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" 6 10; done
  review_and_admit "$A" "$B" td
  review_and_admit "$B" "$A" td
  # Each side to phase 13 only: phase 14's acceptance needs both peerings up, the responders
  # and the probes, as the one-driver units give it before accept_as.
  for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" 11 "" 13; done
  for s in "$A" "$B"; do td_acceptance_ready "$s"; done
  export TD_ACCEPT=1
  for s in "$A" "$B"; do td_follow "$s" "$(other "$s")" 14 ""; done
  unset TD_ACCEPT
  for s in "$A" "$B"; do td_acceptance_done "$s"; done
  td_end_state
}

TD_HANDOFF="$HERE/lib/handoff.py"
export TD_HANDOFF
# shellcheck source=/dev/null
. "$HERE/lib/edgekill.sh"
# The edge phases whose result the controller imports (docs/design/federation-two-drivers.md).
TD_EDGE_PHASES="1,2,3,11,12,13,14"

td_declare_two() { # $1 us, $2 them
  # A reviewed change merged into the sovereign's trunk and fast-forwarded on the controller
  # (core_declare): the plays' preflight refuses a local main that has diverged from origin.
  local s="$1" them="$2" f="$WORK/$1/td-goatbuilder.yaml"
  python3 - "$WORK/$s/clone/ops/goatbuilder/goatbuilder.yaml" "$them" "$f" <<'PY' || return 1
import sys, yaml
p, them, out = sys.argv[1:4]
cfg = yaml.safe_load(open(p))
peers = [e for e in (cfg.get("peerings") or []) if e.get("with") == them]
if len(peers) != 1:
    sys.exit(f"no single peerings: entry with {them} in {p}")
peers[0]["drivers"] = "two"
open(out, "w").write(yaml.safe_dump(cfg, sort_keys=False))
print(f"declared drivers: two for the peering with {them}")
PY
  core_declare "$s" ops/goatbuilder/goatbuilder.yaml "$f" "$s: the peering with $them is run from two drivers"
  docker exec "$HP-$s-ops" git -C /opt/goat log --oneline -1
}

# Phase 14's environment on the controller: what accept_as (lib/engine.sh) gives acceptance in
# the one-driver units, less what the two-driver contract replaces. Our edge's log is the edge
# driver's trace (phase 14's hand-off), so FED_EDGE_LOG_OURS is not given; FED_WORK and the
# rest are td_ctl_exec's own. The controller runs SPIRE's command on each core over SSH.
td_accept_args() { # $1 us, $2 them; sets TD_ACC
  local s="$1" them="$2" ssh="ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new -i /etc/fed-e2e/id_ed25519"
  TD_ACC=(
    -e "FED_ACCEPTANCE_STRICT=1" -e "FED_ACCEPTANCE_RESPONDER=0"
    -e "FED_OURS_REST=http://$(core_ip "$s"):8000" -e "FED_THEIRS_REST=http://$(core_ip "$them"):8000"
    -e "FED_PROBE_THEIRS_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8101)" -e "FED_PROBE_THEIRS_ZID=$(probe_zid "$them-$s" agreed)"
    -e "FED_PROBE_FORGED_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8102)" -e "FED_PROBE_FORGED_ZID=$(probe_zid "$them-$s" forged)"
    -e "FED_PROBE_IMPERSONATE_REST=http://$(edge_ip "$them"):$(probe_port "$them" "$s" 8103)" -e "FED_PROBE_IMPERSONATE_ZID=$(probe_zid "$them-$s" impersonate)"
    -e "FED_SPIRE_OURS=$ssh goat@$(core_ip "$s") docker exec spire-server /opt/spire/bin/spire-server"
    -e "FED_SPIRE_THEIRS=$ssh goat@$(core_ip "$them") docker exec spire-server /opt/spire/bin/spire-server"
  )
}

# Before phase 14 on either side: the core's REST relay (a role core's, lab only), the round-trip
# responder on each core, and the three probes on each edge, as the one-driver units start them.
# The agreed probe holds the edge's outward leaf, whose key the edge made and keeps
# (goat_zenoh_edge_keys_on_edge): its leaf, key and partner CA are read on the edge, where the
# edge's router reads them. The forged and impersonating identities are the lab's own.
td_acceptance_ready() { # $1 sovereign
  local s="$1" them tls; them="$(other "$1")"; tls="/etc/goat-zenoh-edge-$them/tls"
  [ "${FE2E_CORE:-hand}" != role ] || core_rest_relay "$s"
  # The partner's surfaces are read from the controller, as accept_as reads them from the lab's
  # own host (one party that owns both sides: a drill). For phase 14 only, the controller joins
  # the partner's network at its drill reach address (drill_reach_ip, the address the partner
  # edge's host firewall admits to its probe ports), and its key is let in on the partner's core
  # for the SPIRE checks; td_acceptance_done takes both back. Its route to its own edge stays a
  # blackhole.
  docker network connect --ip "$(drill_reach_ip "$them" "$s")" "$NP-$them" "$HP-$s-ops"
  # Phase 14's edge half reads the edge router's log over ssh and checks the edge host's key
  # (FED_SSH_KNOWN_HOSTS): the edge host's own host key, read on the edge host.
  printf '%s %s\n' "$(edge_ip "$s")" "$(docker exec "$HP-$s-edge" cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)" \
    | docker exec -i "$HP-$s-edrv" sh -c "cat > /root/fed-edge-known-hosts"
  printf '%s td-phase-14-%s\n' "$(cut -d' ' -f1,2 "$WORK/$s/keys/id_ed25519.pub")" "$s" \
    | docker exec -i "$HP-$them-core" sh -c "cat >> /home/goat/.ssh/authorized_keys"
  host_exec "$HP-$s-core" sh -c 'cat > /usr/local/bin/fed-responder.py' < "$SRC/ops/federation/roundtrip/responder.py"
  docker exec -d "$HP-$s-core" python3 /usr/local/bin/fed-responder.py "from/$them" "release/all"
  ( drv_host() { echo "$HP-$1-edge"; }
    start_probe "$s" "$them" agreed "/etc/goat-zenoh-edge-$them/tls/peering-outward.pem" "/etc/goat-zenoh-edge-$them/tls/peering-outward-key.pem" \
      "$(probe_port "$s" "$them" 8101)" "/etc/goat-zenoh-edge-$them/tls/partner-ca.pem" ) \
    || die "the agreed probe on $s did not start (its leaf, key and partner CA under $tls on the edge)"
  start_probe "$s" "$them" forged /etc/fed-e2e/forged.pem /etc/fed-e2e/forged-key.pem "$(probe_port "$s" "$them" 8102)"
  start_probe "$s" "$them" impersonate "/etc/fed-e2e/impersonate-$them.pem" "/etc/fed-e2e/impersonate-$them-key.pem" "$(probe_port "$s" "$them" 8103)"
}

# After phase 14: the controller leaves the partner's network, and its key leaves the partner's core.
td_acceptance_done() { # $1 sovereign
  local s="$1" them; them="$(other "$1")"
  docker network disconnect "$NP-$them" "$HP-$s-ops" 2>/dev/null || true
  docker exec "$HP-$them-core" sed -i "/ td-phase-14-$s\$/d" /home/goat/.ssh/authorized_keys || true
}

# The controller's goatbuilder, as an operator runs it there; $1 us, $2 them, then arguments.
# The controller is the operator's machine of record: each command there runs in the environment
# drive gives the one-driver avenue (lib/engine.sh), the same variables; the harness checks they match.
td_fw_admit_edge_driver() { # $1 sovereign
  # The edge's host firewall refuses (GB-213) a rule set that does not admit the managing SSH
  # session by source: with two drivers that session comes from the edge driver (edrv_ip).
  # Added to the management sources lib/hostfw.sh writes, through the trunk (core_declare).
  local s="$1" rel=ops/ansible/group_vars/peering_edges/host-firewall.yml f="$WORK/$1/td-host-firewall-edge.yml"
  [ -f "$WORK/$s/clone/$rel" ] || return 0
  python3 - "$WORK/$s/clone/$rel" "$(edrv_ip "$s")" "$f" <<'PY' || return 1
import sys
src, ip, out = sys.argv[1:]
lines = open(src).read().splitlines(keepends=True)
i = next(n for n, l in enumerate(lines) if l.startswith("goat_host_firewall_management_sources:"))
lines.insert(i + 1, f'  - "{ip}/32"  # the edge driver, which runs the edge plays over SSH (two drivers)\n')
open(out, "w").write("".join(lines))
PY
  core_declare "$s" "$rel" "$f" "$s: the edge driver manages the edge over SSH"
}

td_ctl_exec() { # $1 us, $2 them, then the argv to run on the controller
  local s="$1" them="$2"; shift 2
  local env=(
    -e "GOAT_CONTEXT=$(ctx_of "$s" "$them")"
    -e "FED_WORK=/var/lib/goat-federation/$them"
    -e "FED_SIGNING_KEY=/etc/fed-e2e/signing.key"
    -e "FED_CA_CERT=/etc/fed-e2e/ca.pem" -e "FED_CA_KEY=/etc/fed-e2e/ca-key.pem"
    -e "FED_CORE_CN=core-$s" -e "FED_CORE_SAN=$(core_ip "$s")"
    -e "FED_ROUTER_DOCKER_HOST=ssh://goat@$(core_ip "$s")"
    -e "FED_CORE_CONFIG_PATH=$(core_config "$s")"
    -e GOAT_AWS_MODE=none -e GOAT_BIN=/usr/local/bin/goat -e HOME=/root -e GOAT_ANSIBLE_TRUNK_REMOTE=origin
    -e "GOATBUILDER_LEVEL=${GOATBUILDER_LEVEL:-verbose}"
    -e "FED_COUNTERPARTY_ID=$them" -e SSL_CERT_FILE=/etc/fed-e2e/directory-ca.pem
  )
  if nodir "$s" "$them"; then env+=(-e FED_NO_DIRECTORY=1); else env+=(-e "FED_DIRECTORY_URL=https://$DIRECTORY_IP:8443"); fi
  # Phase 14: what acceptance reads, as accept_as gives it (td_accept_args).
  if [ "${TD_ACCEPT:-0}" = 1 ]; then td_accept_args "$s" "$them"; env+=("${TD_ACC[@]}"); fi
  docker exec "${env[@]}" -w /opt/goat "$HP-$s-ops" "$@"
}
td_ctl() {
  local s="$1" them="$2"; shift 2
  td_ctl_exec "$s" "$them" goatbuilder -C /opt/goat --yes "$@"
}
# The edge driver's, the same way.
td_edge() {
  local s="$1" them="$2"; shift 2
  docker exec -e "FED_WORK=/var/lib/goat-federation/$them" -e HOME=/root -e "GOATBUILDER_LEVEL=${GOATBUILDER_LEVEL:-verbose}" -w /opt/goat "$HP-$s-edrv" goatbuilder -C /opt/goat --yes "$@"
}

# The edge driver's checkout at the controller's commit: a bundle of the controller's checkout,
# fetched and checked out on the edge driver (the lab's origin is read-only to both).
td_sync_checkout() { # $1 us, $2 commit
  local s="$1" c="$2" b="$WORK/$1/td-checkout.bundle"
  # Every step's error stays in the step's log, and the first that fails ends the step. The
  # files sit under /root, not /tmp: systemd mounts a tmpfs at /tmp inside each host, and
  # docker cp reaches beneath it.
  docker exec "$HP-$s-ops" git -C /opt/goat bundle create /root/td.bundle --all || { echo "the controller's checkout gave no bundle"; return 1; }
  docker cp -q "$HP-$s-ops:/root/td.bundle" "$b" || return 1
  docker exec "$HP-$s-edrv" sh -c "[ -d /opt/goat/.git ] || git clone -q /srv/goat.git /opt/goat" || return 1
  docker cp -q "$b" "$HP-$s-edrv:/root/td.bundle" || return 1
  docker exec "$HP-$s-edrv" sh -c "cd /opt/goat && git fetch -q /root/td.bundle '+refs/*:refs/remotes/td/*' && git checkout -q --detach '$c' && test -z \"\$(git status --porcelain)\" && test \"\$(git rev-parse HEAD)\" = '$c'" \
    || { echo "the edge driver's checkout is not clean at $c"; return 1; }
  echo "the edge driver's checkout is at $c, clean"
}

# The driver's latest goatbuilder run (its run.json and logs/, where a failed play's fatal line
# is), copied into the record: $1 container, $2 record name.
td_run_logs() {
  local c="$1" name="$2" r
  r="$(docker exec "$c" sh -c 'ls -1dt /root/.goat/state/runs/*/ 2>/dev/null | head -1')" || return 0
  [ -n "$r" ] || return 0
  mkdir -p "$RECORD/$name"
  docker cp -q "$c:$r." "$RECORD/$name/" 2>/dev/null || true
}

# One side, from a phase to the next stop for a person or the end, following every hand-off.
td_follow() { # $1 us, $2 them, [$3 the phase to start from], [$4 the phase that stops for a person], [$5 the last phase]
  # Each hand-off in turn, until a run hands none off: at a phase that stops for a person
  # (5, the packages exchanged by hand; 10, review and admission) the status must show that stop.
  local s="$1" them="$2" from="${3:-}" stop="${4:-}" to="${5:-}" i=0 out nx way run_on cmd commit res code imp thn rp f0 phase cl il tl
  out="$RECORD/td-$s-ctl-${from:-1}-0.json"
  rec "td-$s-controller-run-from-${from:-1}" -- bash -c "td_ctl '$s' '$them' -o json federate '$them' --as '$s' ${from:+--from $from} ${to:+--to $to} > '$out'; rc=\$?; tail -c 2000 '$out'; exit \$rc"
  while [ "$i" -lt 20 ]; do
    i=$((i + 1))
    nx="$(python3 "$TD_HANDOFF" next "$out")" || { rec "td-$s-handoff-$i-reads" -- false; return 0; }
    run_on="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["run_on"] or "")' "$nx")"
    if [ -z "$run_on" ]; then
      echo "$s: no hand-off after $((i - 1)) hand-off(s) from ${from:-1}" >> "$RECORD/td-$s-follow.txt"
      if [ -n "$stop" ]; then
        td_ctl "$s" "$them" -o json federate status "$them" > "$RECORD/td-$s-status-$stop${from:+-from-$from}.json" 2>&1 || true
        rec "td-$s-stops-at-phase-$stop${from:+-from-$from}" -- python3 "$TD_HANDOFF" stopped "$RECORD/td-$s-status-$stop${from:+-from-$from}.json" "$stop"
      fi
      return 0
    fi
    printf '%s\n' "$nx" >> "$RECORD/td-$s-handoffs.jsonl"
    # Steps and files are named by the hand-off's phase, unique across the follows of one side.
    phase="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["phase"])' "$nx")"
    # The person's text of this stop names the same argvs as its object.
    rec "td-$s-handoff-$phase-stop-text" -- python3 "$TD_HANDOFF" stop-text "$out"
    [ "$run_on" = edge ] || { rec "td-$s-handoff-$phase-run-on-$run_on" -- bash -c "echo 'a controller-side hand-off from the controller itself: $nx'; exit 1"; return 0; }
    cmd="$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1])["command"]))' "$nx")"
    commit="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["commit"])' "$nx")"
    # The controller's tree is clean before a hand-off: the command emits none otherwise.
    rec "td-$s-handoff-$phase-controller-clean" -- docker exec "$HP-$s-ops" sh -c "cd /opt/goat && test -z \"\$(git status --porcelain)\" && git rev-parse HEAD | grep -qx '$commit'"
    f0="$FAILS"
    rec "td-$s-handoff-$phase-edge-at-the-commit" -- bash -c "td_sync_checkout '$s' '$commit'"
    [ "$FAILS" = "$f0" ] || return 0
    : > "$RECORD/td-$s-carry-mismatch.txt"
    # Each carried work file, copied to the same path under the edge driver's <work> and checked.
    python3 -c 'import json,sys; [print(c["file"], c["sha256"]) for c in json.loads(sys.argv[1])["carry"] if c["in"] == "work"]' "$nx" | while read -r f h; do
      docker cp -q "$HP-$s-ops:/var/lib/goat-federation/$them/$f" "$WORK/$s/td-carry"
      docker exec "$HP-$s-edrv" mkdir -p "/var/lib/goat-federation/$them/$(dirname "$f")"
      docker cp -q "$WORK/$s/td-carry" "$HP-$s-edrv:/var/lib/goat-federation/$them/$f"
      [ "$(sha256sum "$WORK/$s/td-carry" | cut -d' ' -f1)" = "$h" ] || echo "carry $f: sha256 differs" >> "$RECORD/td-$s-carry-mismatch.txt"
    done
    rec "td-$s-handoff-$phase-carry-matches" -- bash -c "[ ! -s '$RECORD/td-$s-carry-mismatch.txt' ] || { cat '$RECORD/td-$s-carry-mismatch.txt'; exit 1; }"
    way="$RECORD/td-$s-edge-$phase.json"
    # Each argv as the operator types it, with --yes: the harness has no terminal (GB-008).
    cl="$(python3 "$TD_HANDOFF" run-line "$cmd")" || { rec "td-$s-handoff-$phase-command-reads" -- false; return 0; }
    f0="$FAILS"
    if [ "$s" = "$A" ] && [ "$phase" = "${TD_KILL_PHASE:-11}" ] && [ ! -e "$RECORD/td-kill-tried" ]; then
      # Killed during the edge half, then run again with the same --from on the same machine.
      : > "$RECORD/td-kill-tried"
      rec "td-edge-half-killed-and-resumed" -- bash -c \
        "td_kill_resume '$HP-$s-edrv' '$them' '$way' '${TD_KILL_MARK:-ansible-playbook}' $cl"
      rec "td-$s-handoff-$phase-edge-ran" -- test -s "$way"
    else
      rec "td-$s-handoff-$phase-edge-ran" -- bash -c \
        "docker exec -e FED_WORK=/var/lib/goat-federation/$them -e HOME=/root ${TD_ACCEPT:+-e FED_SSH_KNOWN_HOSTS=/root/fed-edge-known-hosts} -w /opt/goat $HP-$s-edrv $cl -o json > '$way'; rc=\$?; tail -c 2000 '$way'; exit \$rc"
    fi
    [ "$FAILS" = "$f0" ] || td_run_logs "$HP-$s-edrv" "td-$s-edge-$phase-run"
    # The confirm code from the edge run's own output, and nothing else.
    f0="$FAILS"
    rec "td-$s-handoff-$phase-way-back" -- python3 "$TD_HANDOFF" wayback "$way"
    [ "$FAILS" = "$f0" ] || return 0
    res="$(python3 "$TD_HANDOFF" wayback "$way")"
    rp="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["result_path"])' "$res")"
    code="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["confirm_code"])' "$res")"
    docker cp -q "$HP-$s-edrv:$rp" "$WORK/$s/td-result-$phase"
    docker cp -q "$WORK/$s/td-result-$phase" "$HP-$s-ops:/root/td-result-$phase"
    imp="$(python3 "$TD_HANDOFF" fill "$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1])["import"]))' "$nx")" --result "/root/td-result-$phase" --code "$code")"
    thn="$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1])["then"]))' "$nx")"
    # A hand-off's then runs from the next phase to the end; this follow ends at its last phase.
    [ -z "$to" ] || thn="$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1]) + ["--to", sys.argv[2]]))' "$thn" "$to")"
    il="$(python3 "$TD_HANDOFF" run-line "$imp")" && tl="$(python3 "$TD_HANDOFF" run-line "$thn")" \
      || { rec "td-$s-handoff-$phase-import-then-read" -- false; return 0; }
    rec "td-$s-handoff-$phase-imported" -- bash -c \
      "td_ctl_exec '$s' '$them' $il"
    out="$RECORD/td-$s-ctl-$phase.json"
    f0="$FAILS"
    rec "td-$s-handoff-$phase-then" -- bash -c \
      "td_ctl_exec '$s' '$them' $tl -o json > '$out' 2> '$out.err'; rc=\$?; cat '$out.err' >&2; tail -c 2000 '$out'; exit \$rc"
    [ "$FAILS" = "$f0" ] || td_run_logs "$HP-$s-ops" "td-$s-ctl-$phase-run"
  done
  rec "td-$s-hand-offs-ended" -- bash -c "echo 'more than 20 hand-offs on $s'; exit 1"
}

# The contract's end state, once both sides have followed every hand-off.
td_end_state() {
  local s them
  for s in "$A" "$B"; do
    them="$(other "$s")"
    td_ctl "$s" "$them" -o json federate status "$them" > "$RECORD/td-$s-status.json" 2>&1 || true
    # status at phase 14 with its evidence: no hand-off waiting, and its acceptance passed whole.
    rec "td-$s-controller-status-at-phase-14" -- python3 "$TD_HANDOFF" at14 "$RECORD/td-$s-status.json"
    # The journal: every phase passed, each edge result imported with its sha256, still as imported.
    rec "td-$s-controller-journal-holds-every-phase-and-edge-digest" -- python3 "$TD_HANDOFF" journal "$RECORD/td-$s-status.json" --edge "$TD_EDGE_PHASES"
    # Phase 14's verdict: the controller's run after the import, which decides the edge's lines
    # (its acceptance-counts line is on stderr, kept beside its JSON).
    rec "td-acceptance-as-$s-with-$them" --expect-in "acceptance-counts:" --expect-in "skip=0" --expect-in "fail=0" \
      --expect-not-in "ACCEPTANCE FAILED" --expect-not-in "ACCEPTANCE INCOMPLETE" -- bash -c "cat '$RECORD/td-$s-ctl-14.json.err'"
  done
  # The edge's leaf keys were made on the edge driver: none is on a controller.
  rec "td-private-keys-stay-where-they-were-made" -- bash -c \
    "bad=0; for s in $A $B; do o=\$(other \$s); l=\$(docker exec $HP-\$s-ops sh -c \"ls /var/lib/goat-federation/\$o/pki/*outward-key.pem /var/lib/goat-federation/\$o/pki/*inward-key.pem 2>/dev/null\"); [ -z \"\$l\" ] || { echo \"\$s controller holds edge leaf keys: \$l\"; bad=1; }; done; exit \$bad"
  # TD_PHASE_14_ONLY never runs phase 11, where the kill is, so it records none either way.
  [ "${TD_PHASE_14_ONLY:-0}" = 1 ] || [ -e "$RECORD/td-kill-tried" ] || rec "td-edge-half-killed-and-resumed" -- bash -c \
    "echo 'phase ${TD_KILL_PHASE:-11}: $A never handed its edge half off, so nothing was killed'; exit 1"
}
export -f td_ctl_exec td_ctl td_edge td_sync_checkout td_kill_resume td_accept_args
