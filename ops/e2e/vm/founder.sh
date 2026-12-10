#!/usr/bin/env bash
# founder.sh: a goatnet's founder and one more machine, in VMs, for the phases
# run.sh cannot run because nothing there can enrol a machine (gates J1 and J3;
# ops/e2e/vm/README.md).
#
#   founder.sh --work DIR --image GOATLITE.qcow2 --record DIR [--phase-11-stand-in --joiner-site NAME [--then obs|breakglass|network-jump|simple-boundary|vendor-gateway|goat-processors|federation-boundary|overlay|network-tap|first-bite]]
#              [--avenue cli|scripts] [--mode sequential|max-speed] [--acceptance] [--assay] [--keep]
#              [--arch amd64|arm64] [--ubuntu 24.04]
#   founder.sh ... --phase-11-stand-in --joiner-site NAME --write-classes N[,N...]
#   founder.sh ... --phase-11-stand-in --joiner-site NAME --then network-tap|network-jump|breakglass|federation-boundary --node-address USER@ADDRESS
#   founder.sh ... --phase-11-self --joiner-site NAME
#   founder.sh ... --phase-11-stand-in --joiner-site NAME --class phone --node-image debian-13
#
# DIR/laptop.qcow2 is `ops/vm-image/zero-saas/lab.sh prepare-laptop --work DIR`;
# the image is ops/vm-image/build.sh's, both built for the run's --arch (amd64 unless
# given; arm64 boots QEMU's virt machine with UEFI firmware, ops/e2e/vm/vm.sh vm_machine,
# and needs an arm64 machine with KVM). The node and every --then machine are Ubuntu
# --ubuntu (24.04 unless given) for that architecture. The phone's stand-in and
# --then first-bite are amd64 only. Three VMs on one private segment, which is the
# box's and the node's only network, as a site's LAN is:
#   laptop 10.88.0.1   runs goatbuilder, from the checkout it was prepared with, and is
#                      the segment's way out, for packages
#   box    10.88.0.2   the founder: a goatlite
#   node   10.88.0.3   a published Ubuntu cloud image, which joins
#
# The founder stands up to phase 10. Phase 11 is a person's step. By default it is
# the DECLARED STOP: nothing here answers it, and what needs an administrator after
# it is not run. With --phase-11-stand-in the lab's stand-in for that person answers
# it (ops/vm-image/zero-saas/laptop-phase11.sh: a browser signs in with the one-time
# password, the phase-10 re-run promotes the account, the service user and its token
# are made in the dashboard and stored under the declared posture; LAB ONLY, and the
# record names it), the founder stands up from phase 12, and the node runs every
# join-node phase, then doctor --target. An answer to phase 11 needs --joiner-site: the
# node is the first core machine of a new site that joins the founder's goatnet (the
# harness declares the site as a person would). A second core machine at the founder's
# own site would be its streaming standby, which the harness does not declare, and
# join-node phase 13 refuses it (GB-440), so the run refuses that before any VM. Without
# an answer to phase 11 the node is a second core machine at the founder's site and joins
# up to phase 12. The node runs join-node phase by phase. With --then obs a fourth VM (10.88.0.4) is an
# observability machine that joins the joining site once its core has passed doctor:
# the harness declares it as a person adds one (has_obs_host, its [<site>_obs_hosts]
# group, the core as its scrape target), and it runs join-node --class obs phase by
# phase, then doctor --target obs.
# With --class phone --node-image debian-13 (and --joiner-site) the node is a phone's
# Linux VM, as gate row J2's CI tier: a Debian 13 cloud VM pinned by its SHA-512 stands
# in for the Debian VM a phone's Terminal app runs, and a stand-in for the Android debug
# bridge on the laptop carries SSH to it, so join-node runs --class phone --via usb.
# Phase 2 (preparing that VM over the debug bridge) is not run: it is the phone's own,
# measured on hardware in gate rows H7 and H8. The arm64 kernel facts are measured there
# too; this tier proves the core joiner set converging on Debian.
# With --then breakglass a fifth VM (10.88.0.5) is a break-glass machine (ADR 1114) that
# joins the founder's site once the node has passed doctor: its second interface is an
# out-of-band link with its own way out (198.51.100.0/24, a higher route metric), and
# the harness declares it as a person adds one (has_breakglass_node, the class at the
# founder's site, its line in the type's inventory, its out-of-band interface). It runs
# join-node --class breakglass phase by phase, into the BREAKGLASS group the goatlite's
# ACL carries, through the acceptance rows of phase 15 (the mesh row and ADR 1114
# section 5's dual-homing rows), then doctor --target breakglass.
# With --then network-jump a sixth VM (10.88.0.6) is a network-gear jump box (ADR 1131)
# that joins the founder's site the same way: its NetBird group is NETWORK-JUMP alone,
# which nothing reaches (ADR 1280), so join-node finishes it at its declared LAN address.
# Its play and role are goatstuff's at the commit the jump box's VM type pins, and it runs
# goatstuff's published connector against goatstuff's console stub, which writes the test
# SPIFFE material and SSH key before phase 13 and, after phase 15 and doctor, checks the
# connector's hello, a shell round trip and a refused undeclared host key (ADR 1299).
# With --then simple-boundary a seventh VM (10.88.0.7) is a simple boundary (ADR 1253)
# that joins the founder's site the same way, into its own SIMPLE-BOUNDARY group (ADR
# 1275 2a). A goatlite's ACL has no such class, so the harness adds it as a person adds
# a class: the group in the goatlite's taxonomy and the rule that lets the administrator
# reach it on SSH, applied by standup phase 12 again. Its group declares simple_bn at
# encryption stage 0 with notional input, and the partner's receiver is a UDP listener
# on the machine itself. Phase 15 runs the simple-boundary acceptance rows; after
# doctor --target simple-boundary the run reads that every feed reached the receiver.
# With --then vendor-gateway a tenth VM (10.88.0.10) is a vendor gateway (gate J19, ADR
# 1255) that joins the founder's site the same way, into its own VENDOR-GATEWAY group
# (ADR 1275 2f), which the harness adds to the goatlite's ACL as a person adds a class.
# Its group declares the picogrid-ecn bridge's configuration, and the goatnet lists the
# bridge's release component, so phase 13 installs it at the pinned, signed release.
# The fabric it reads is a Zenoh router in a container on the goatlite's box, on the
# LAN: a stand-in for the goatnet's own. After doctor --target vendor-gateway the run
# publishes a weather-station position record there and reads the CoT event the bridge
# sends to a listener on the machine.
# With --then goat-processors the fourth VM is a goat-processors machine (gate J11)
# that joins the joining site as the obs machine does: the harness grows the goatnet's
# ACL with the type's NetBird group, FUSION, which PLATFORM-ADMIN and INFRA reach on SSH (ADR
# 1275 2d), declares the machine and lists the goat-processors-runner release
# component for the goatnet, and the machine runs join-node --class goat-processors
# phase by phase and doctor --target, then the row's acceptance: the conformance vectors
# the installed package carries are the engines' repository's at the release's commit,
# byte for byte, and the runner replays every one and matches each.
# With --then federation-boundary an eighth VM (10.88.0.8) is a federation boundary (ADR
# 1219) that joins the founder's site the same way: the harness adds the PEERING-EDGE
# class to the goatlite's ACL, and the site's membership declaration places the
# machine's peer in PEERING-EDGE alone, which join-node phase 10 waits for (GB-456); the
# laptop runs the declaration's converger (goat warrant apply) while phase 10 runs, as a
# governed goatnet's management host does on a timer. Phase 13 is the type's declared
# skip; then doctor --target federation-boundary.
# With --then overlay (gate J26) the fourth VM is a machine of a private overlay's type
# at the joining site, declared as a goatnet's owner keeps one
# (ops/e2e/vm/laptop-overlay.sh): its type file in ops/goatbuilder/overlay/targets/,
# its play in a synthetic repository pinned by a tag signed with a key made for the
# run. Every public type's plan and the standup plan are the same bytes with the
# overlay's type file in place; a source that is not reachable, a missing tag, a tag
# with no signer and a tag signed by another key are each refused before any phase;
# its type declares EXAMPLE-OVERLAY, a group of the site's own taxonomy (ADR 1275 row
# 2e), which the harness adds to the goatnet's ACL with PLATFORM-ADMIN reaching it on
# SSH, one way, as a person would; it runs join-node phases 1 to 15 and doctor
# --target; phase 13 runs its play from the fetched copy, the run reads back what it
# wrote, and a kept copy changed afterwards is refused before its play (GB-420).
# With --then network-tap a ninth VM (10.88.0.9) is a network tap (gate J21) that joins
# the founder's site the same way, into its own TAP group (ADR 1275 2b), which the harness
# adds to the goatlite's ACL as for a simple boundary. Besides its LAN interface it has two
# wired links, tap0 and tap1, each a QEMU hub whose two far ends are UDP endpoints on this
# machine (vm.sh's VM_TAP_FAREND, ops/e2e/vm/tap-farend.py), and QEMU's i6300esb watchdog,
# which its host_vars declare. It is declared in listen mode, recording both ports, and
# goatrope's public release row is listed for the goatnet. It runs join-node --class
# network-tap phase by phase (phase 13 puts tcpdump, ethtool and the watchdog on it, then
# installs goatrope from its signed release) and doctor --target network-tap --live, then
# the row's checks: a known feed on each port reaches its far end and is recorded on that
# port only, nothing crosses to the other port, the tap sends no frame, and with the tap
# stopped the far end still gets the whole feed.
# With --then first-bite an eleventh VM (10.88.0.11) is a first-bite machine (gate J20) that
# joins the founder's site the same way, into FIRST-BITE alone (ADR 1284), which the
# harness adds to the goatlite's ACL as for a simple boundary. Besides its LAN interface it
# has one wired link, tap0, a QEMU hub with no far end, which its host_vars declare as its
# capture interface, with the release's weather-station dictionary. The run lists the public
# pins' opt-in first-bite row (ops/pins/fleet-pins.yaml) for the goatnet. It runs join-node --class
# first-bite phase by phase (phase 13 verifies the release's attestation and installs it),
# doctor --target first-bite --live, and reads the machine's NetBird groups: FIRST-BITE alone.
# Each phase is recorded with its result; the phases not run are named, with the
# reason.
#
# --preset (or FOUNDER_PRESET) is lite, the default, or full. A full founder takes the
# path a person takes to the full preset (docs/design/goatlite-growth.md section 6): the
# four facts with the checkout's repo and components, rendered by goatlite-render.py,
# handed over by `goatbuilder grow --yes`, the goatnet's secrets by `goatbuilder secrets
# init`, and every standup with --site. It runs the cli avenue only (goat-standup.sh takes
# no --site). two-goatnets.sh passes FOUNDER_PRESET through to both founders.
# --avenue picks who stands the founder up (ADR 1201: both avenues run the founder
# golden path): cli (the default) is `goatbuilder standup`; scripts is
# ops/scripts/goat-standup.sh, phase for phase the same plays; the stand-in's phase-10
# re-run takes the same avenue. --acceptance runs a goatlite's acceptance phase (13,
# --check on either avenue): gate row C1's founder clock ends when the standup prints
# its result. After it, `goatbuilder status` runs, for the record only, and the phase
# timings are copied into the record. --assay then does what tutorial 00 sections 6 and
# 7 have the person do to prove a goatlite finished: the laptop trusts the goatnet's
# root, the assay's values and probe identity are written, and `goatbuilder assay` runs;
# every applicable row PASS and none UNKNOWN is exit 0. It runs before the node is
# named, so nothing the harness gives the box later (its resolver, the root) is in it.
#
# --phase-11-self is the run with no stand-in at all (gate row J7): phase 11 is the
# standup's own step on the goatlite, a declared founder (ADR 1274), and must print no
# MANUAL row. After the standup the run checks the bootstrap token through the API,
# runs phase 11 again and requires that it mints nothing (the service user's token count
# through the API is unchanged), and searches the record and the laptop's state for the
# stored token, printing only how many files hold it, which must be none. The rest is
# as --phase-11-stand-in.
#
# --node-address USER@ADDRESS (with --then network-tap, network-jump, breakglass or
# federation-boundary, gate rows J22, J16, J14 and J9 on hardware): the --then machine is the real machine at ADDRESS, reached from this
# machine over SSH as USER, which is the lab's first-reach account, ubuntu (join-node
# reaches every new machine as the project's deploy.ssh_user), with key login and
# NOPASSWD sudo there; no VM is made for it. There is no
# default: the run reaches only the machine named. It joins the lab's segment at the
# address its VM would have (10.88.0.9 for a tap, 10.88.0.6 for a jump box) through
# ops/e2e/vm/node-link.py: on this machine the segment end, a process with no root and
# no bridge, carries the segment's frames to the machine and back as UDP datagrams on
# FOUNDER_NODE_LINK_PORT (default the segment port + 200); on the machine the unit
# goat-lab-link runs the tap end, a tap device lan0, at every boot. The laptop's key is
# added to USER's authorized keys there, and the machine is declared as USER, with the
# small-computer family when its board is a Raspberry Pi and host-class otherwise; its
# disk is left as it is, declared excluded (GB-481), unless FOUNDER_NODE_DATA_DISK names its
# data disk (/dev/nvme1n1): that disk is declared a LUKS volume join-node formats in phase 5
# and the machine's TPM opens at boot, and at the run's end the machine is rebooted once and
# the volume read open and mounted with no passphrase given (not for a tap). LAB ONLY: frames cross the network between the two
# unencrypted. A real tap's declaration takes its ports from FOUNDER_TAP_PORTS (one or
# two names, two inline), its mode from FOUNDER_TAP_MODE (listen, the default, or
# inline), a watchdog module from FOUNDER_TAP_WATCHDOG_MODULE (none by default) and its
# management port from FOUNDER_TAP_MANAGEMENT: the port the machine's default route leaves
# by, such as eth0 (default lan0, goat-lab-link's tap, which is right only for a machine
# with no other route; doctor --target network-tap --live checks it); its
# row checks on QEMU's far ends are not run: on hardware the link is fed and counted by
# gate row J22's bench session (ops/e2e/bench/tap-run.sh), on the machine as the run left
# it, so such a run is a --keep run. Without --keep, the run's end takes goat-lab-link,
# its files and the laptop's key off the machine again. FOUNDER_NODE_KNOWN_HOSTS names the
# known-hosts file that holds the machine's host key (default: SSH's own); the host key
# is never accepted unseen. A real jump box is read before any VM is made: a TCP listener
# besides SSH and loopback, which phase 15's network-jump-accepts-only-ssh refuses, stops the run there.
#
# FOUNDER_HOOK names a command to run on this machine after the VMs are up and before
# the standup, for an experiment; the record names it. A run with one is not a run of
# the checkout as it is.
#
# FOUNDER_NET names the goatnet (default zagros): lowercase letters and digits, starting
# with a letter. Two runs with different names, ports and segments are two goatnets
# (ops/e2e/vm/two-goatnets.sh). FOUNDER_BOX_WIRE="<local udp port>:<remote udp port>
# <address>/<prefix>" gives the box one more interface, wire0, at that address and with
# no route: a wire to another run's box whose FOUNDER_BOX_WIRE names the same two ports
# the other way round. The wire NIC's MAC ends in the address's last byte, so the two
# ends differ. Unset, the box has its LAN alone.
#
# --write-classes N[,N...] (with --joiner-site) opens those write classes on the
# goatnet: island_write_classes, in the one line group_vars/all.yml has for it,
# which every host of the goatnet reads, so join-node builds the joining site's admin surfaces
# (gate rows I3 and I4). Whether a class may be opened is the gate G3 record's
# (ops/ansible/files/island-write-class-g3.json): join-node refuses one it has not
# passed (GB-475), and the harness leaves that record as it is. Each site declares
# its onboard runner (onboard_runner_enabled), the founder's after its console with
# standup phase 12 again, and the laptop installs its own goat on each site's core
# node, which the runner bind-mounts.
#
# Needs Linux, qemu, KVM (emulation is refused: it would show nothing in the time),
# about 14 GB of memory. No root. Exit 0: every phase that ran passed; 1: one did
# not; 2: usage or environment.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK=""; IMAGE=""; RECORD=""; WRITE_CLASSES=""; KEEP=0; ANSWER11=0; JSITE=""; CLASS=core; AVENUE=cli; CHECK=""; ASSAY=0; PRESET="${FOUNDER_PRESET:-lite}"; THEN=""; SELF11=0; NODE_IMAGE=""; MODE=""; REAL=""; ARCH=amd64; UBUNTU=24.04
while [ $# -gt 0 ]; do
  case "$1" in
    --work) WORK="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    --record) RECORD="$2"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --write-classes) WRITE_CLASSES="${2:-}"; shift 2 ;;
    --phase-11-stand-in) ANSWER11=1; shift ;;
    --phase-11-self) SELF11=1; shift ;;
    --joiner-site) JSITE="$2"; shift 2 ;;
    --then) THEN="${2:-}"; shift 2 ;;
    --class) CLASS="${2:-}"; shift 2 ;;
    --node-image) NODE_IMAGE="${2:-}"; shift 2 ;;
    --node-address) REAL="${2:-}"; shift 2 ;;
    --avenue) AVENUE="${2:-}"; shift 2 ;;
    --mode) MODE="${2:-}"; shift 2 ;;
    --acceptance) CHECK=" --check"; shift ;;
    --assay) ASSAY=1; shift ;;
    --preset) PRESET="${2:-}"; shift 2 ;;
    --arch) ARCH="${2:-}"; shift 2 ;;
    --ubuntu) UBUNTU="${2:-}"; shift 2 ;;
    -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "$0"; exit 0 ;;
    *) echo "founder: unknown argument $1" >&2; exit 2 ;;
  esac
done
die() { echo "founder: $*" >&2; exit 2; }
case "$ARCH" in amd64|arm64) ;; *) die "--arch is amd64 or arm64: $ARCH" ;; esac
printf '%s' "$UBUNTU" | grep -Eqx '[0-9]{2}\.[0-9]{2}' || die "--ubuntu is a release number such as 24.04: $UBUNTU"
[ "$ARCH" = amd64 ] || [ -z "$NODE_IMAGE" ] || die "--node-image debian-13 is an amd64 image (the phone's stand-in): it takes no --arch $ARCH"
[ "$ARCH" = amd64 ] || [ "$THEN" != first-bite ] || die "--then first-bite runs the release's amd64 file: it takes no --arch $ARCH"
if [ -n "$WRITE_CLASSES" ]; then
  printf '%s' "$WRITE_CLASSES" | grep -Eqx '[1-5](,[1-5])*' || die "--write-classes is a comma-separated list of write classes 1 to 5: $WRITE_CLASSES"
  [ -n "$JSITE" ] || die "--write-classes needs --joiner-site <site>: it opens the classes at both sites of a two-site goatnet"
fi
NET="${FOUNDER_NET:-zagros}"
printf '%s' "$NET" | grep -Eqx '[a-z][a-z0-9]{1,15}' || die "FOUNDER_NET is lowercase letters and digits, starting with a letter: $NET"
# --preset (FOUNDER_PRESET): lite, the default, stands the founder up as a goatlite; full
# takes the path a person takes to the full preset (docs/design/goatlite-growth.md
# section 6): the four facts rendered, `goatbuilder grow --yes`, the goatnet's secrets
# generated, and every standup naming its site.
case "$PRESET" in
  lite) SITEARG=""; ORIGIN="the goatlite" ;;
  full) SITEARG=" --site $NET"; ORIGIN="the founder's render, handed over by goatbuilder grow" ;;
  *) die "--preset is lite or full" ;;
esac
[ "$PRESET" = lite ] || [ "${AVENUE:-cli}" = cli ] || die "a full founder runs the cli avenue: ops/scripts/goat-standup.sh takes no --site"
WIRE_PORTS=""; WIRE_ADDR=""; WIRE_MAC=""
if [ -n "${FOUNDER_BOX_WIRE:-}" ]; then
  WIRE_PORTS="${FOUNDER_BOX_WIRE%% *}"; WIRE_ADDR="${FOUNDER_BOX_WIRE#* }"
  printf '%s' "$WIRE_PORTS" | grep -Eqx '[0-9]{4,5}:[0-9]{4,5}' && printf '%s' "$WIRE_ADDR" | grep -Eqx '([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}' \
    || die "FOUNDER_BOX_WIRE is \"<local udp port>:<remote udp port> <address>/<prefix>\": $FOUNDER_BOX_WIRE"
  # The two ends of a wire are two boxes: each NIC's MAC ends in its address's last byte.
  WIRE_HOST="${WIRE_ADDR%/*}"; WIRE_MAC="$(printf '52:54:00:01:00:%02x' "${WIRE_HOST##*.}")"   # opsec-allow: QEMU's own prefix
fi
[ -n "$WORK" ] && [ -f "$WORK/laptop.qcow2" ] || die "--work holds laptop.qcow2 (ops/vm-image/zero-saas/lab.sh prepare-laptop --work DIR)"
[ "$(cat "$WORK/laptop-arch" 2>/dev/null || echo amd64)" = "$ARCH" ] || die "$WORK/laptop.qcow2 is an $(cat "$WORK/laptop-arch") VM: run with --arch $(cat "$WORK/laptop-arch")"
[ -n "$IMAGE" ] && [ -f "$IMAGE" ] || die "--image names the goatlite image (ops/vm-image/build.sh)"
[ -n "$RECORD" ] || die "--record names the directory for the run's record"
[ "$SELF11$ANSWER11" != 11 ] || die "--phase-11-self and --phase-11-stand-in are two answers to phase 11: give one"
[ "$SELF11" = 0 ] || ANSWER11=1   # what runs after phase 11 is the same
# Past phase 12 a second core at the founder's site is its streaming standby, which the
# harness does not declare: join-node phase 13 refuses it (GB-440).
[ "$ANSWER11" = 0 ] || [ -n "$JSITE" ] || die "--phase-11-stand-in and --phase-11-self need --joiner-site <site>: the node joins as the first core of a new site (a second core at $NET's own site is its standby, which this harness does not declare; join-node refuses it, GB-440)"
for t in qemu-img ssh scp curl python3 sha256sum xorriso; do command -v "$t" >/dev/null || die "$t is needed"; done
[ -r /dev/kvm ] && [ -w /dev/kvm ] || die "no usable /dev/kvm"
WORK="$(cd "$WORK" && pwd)"; IMAGE="$(cd "$(dirname "$IMAGE")" && pwd)/$(basename "$IMAGE")"
mkdir -p "$RECORD"; RECORD="$(cd "$RECORD" && pwd)"
BOX_MEM="${FOUNDER_BOX_MB:-8192}"; BOX_DISK=""; LAPTOP_MEM="${FOUNDER_LAPTOP_MB:-2560}"; NODE_MEM="${FOUNDER_NODE_MB:-3072}"
# A full-preset founder runs every component of the full preset on the one box: more
# memory than a goatlite, and an 80G disk (cloud-init grows the root to it on first boot).
if [ "$PRESET" = full ]; then BOX_MEM="${FOUNDER_BOX_MB:-12288}"; BOX_DISK=80G; fi
NB_VERSION="0.75.1"   # the NetBird client every machine of the run is pinned to
NODE_N=3; NODE_ADDR="10.88.0.$NODE_N"   # the node VM: seed() gives it 10.88.0.<n>
PORT="${FOUNDER_SSH_PORT:-2331}"; SEG="${FOUNDER_SEGMENT_PORT:-23310}"; NODE=$NET-node-2
# --mode passes the run mode to every standup and join-node the harness runs
# (docs/design/goatbuilder-run-graph.md): sequential or max-speed. Unset: each
# verb's own default.
MODEARG=""
case "$MODE" in
  "") ;;
  sequential|max-speed) MODEARG=" --mode $MODE" ;;
  *) die "--mode is sequential or max-speed" ;;
esac
case "$AVENUE" in
  cli) TO10="goatbuilder -v --offline standup $NET$SITEARG$MODEARG --to 10 --ack vm-founder --yes"; P11="goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 11 --to 11 --ack vm-founder --yes"; FROM12="goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --ack vm-founder --yes$CHECK" ;;
  scripts) TO10="bash ops/scripts/goat-standup.sh $NET$MODEARG --offline --to 10"; P11="bash ops/scripts/goat-standup.sh $NET$MODEARG --offline --from 11 --to 11"; FROM12="bash ops/scripts/goat-standup.sh $NET$MODEARG --offline --from 12$CHECK" ;;
  *) die "--avenue is cli or scripts" ;;
esac
UPN="$(printf '%s' "$NET" | tr '[:lower:]' '[:upper:]')"
# A joining site's node joins its own site; otherwise the node joins the founder's.
if [ -n "$JSITE" ]; then
  case "$JSITE" in *[!a-z0-9-]*|"$NET") die "--joiner-site names a new site: lower-case letters, digits and hyphens, not $NET" ;; esac
  [ "$ANSWER11" = 1 ] || die "--joiner-site needs --phase-11-stand-in: a joining site's node enrols only once the founder has stood up whole"
  NODE="$JSITE-$CLASS-1"; NODE_SITE="$JSITE"
else
  NODE_SITE="$NET"
fi
# --class phone --node-image debian-13: gate row J2's stand-in for a phone's Linux VM.
case "$CLASS:$NODE_IMAGE" in
  core:) ;;
  phone:debian-13) [ -n "$JSITE" ] || die "--class phone needs --joiner-site: a phone converges as the first core machine of a joining site" ;;
  *) die "--class takes core, or phone with --node-image debian-13 (the stand-in for a phone's Linux VM, gate row J2)" ;;
esac
# A phone's line carries no LAN address (group_vars/class_phone.yml): join-node reaches it
# over the debug bridge until it has a mesh address.
# and its machine class's values reach it through the [class_phone] section, as a person
# declares a phone node (the config preflight refuses it otherwise, GB-301).
NODE_AT="ansible_host=$NODE_ADDR "; CLASS_SECTION=""
[ "$CLASS" != phone ] || { NODE_AT=""; CLASS_SECTION="\\n[class_phone]\\n$NODE\\n"; }
# --then obs: an observability machine at the joining site, after its core.
OBS_N=4; OBS_ADDR="10.88.0.$OBS_N"; OBS_MEM="${FOUNDER_OBS_MB:-3072}"; HOSTS="2 3"
# --then breakglass: a break-glass machine at the founder's site, after the node.
BG_N=5; BG_ADDR="10.88.0.$BG_N"; BG_MEM="${FOUNDER_BG_MB:-2048}"; BG="$NET-breakglass-1"
# --then network-jump: a network-gear jump box at the founder's site, after the node.
NJ_N=6; NJ_ADDR="10.88.0.$NJ_N"; NJ_MEM="${FOUNDER_NJ_MB:-2048}"; NJ="$NET-network-jump-1"
# --then simple-boundary: a simple boundary at the founder's site, after the node.
SB_N=7; SB_ADDR="10.88.0.$SB_N"; SB_MEM="${FOUNDER_SB_MB:-2048}"; SB="$NET-simple-boundary-1"
# --then vendor-gateway: a vendor gateway at the founder's site, after the node.
VG_N=10; VG_ADDR="10.88.0.$VG_N"; VG_MEM="${FOUNDER_VG_MB:-2048}"; VG="$NET-vendor-gateway-1"
# --then federation-boundary: a federation boundary at the founder's site, after the node.
# Its VM's host name is its node name: the membership declaration names its peer by it.
FB_N=8; FB_ADDR="10.88.0.$FB_N"; FB_MEM="${FOUNDER_FB_MB:-2048}"; FB="$NET-federation-boundary-1"
# --then network-tap: a network tap at the founder's site, after the node. Its links' far
# ends are UDP ports on this machine's loopback, from FOUNDER_TAP_FAREND (vm.sh's layout).
TP_N=9; TP_ADDR="10.88.0.$TP_N"; TP_MEM="${FOUNDER_TP_MB:-2048}"; TP="$NET-network-tap-1"
TP_FAREND="${FOUNDER_TAP_FAREND:-$((SEG + 100))}"
# --then first-bite: a first-bite machine at the founder's site, after the node. Its VM's
# host name is its node name: the run reads its peer's groups by it.
BT_N=11; BT_ADDR="10.88.0.$BT_N"; BT_MEM="${FOUNDER_BT_MB:-2048}"; BT="$NET-first-bite-1"
case "$THEN" in
  "") ;;
  vendor-gateway)
    [ -n "$JSITE" ] || die "--then vendor-gateway needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $VG_N" ;;
  obs)
    [ -n "$JSITE" ] || die "--then obs needs --joiner-site: the obs machine joins the joining site, after its core"
    HOSTS="2 3 $OBS_N" ;;
  breakglass)
    [ -n "$JSITE" ] || die "--then breakglass needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $BG_N" ;;
  network-jump)
    [ -n "$JSITE" ] || die "--then network-jump needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $NJ_N" ;;
  simple-boundary)
    [ -n "$JSITE" ] || die "--then simple-boundary needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $SB_N" ;;
  goat-processors)
    [ -n "$JSITE" ] || die "--then goat-processors needs --joiner-site: the machine joins the joining site, after its core"
    HOSTS="2 3 $OBS_N" ;;
  federation-boundary)
    [ -n "$JSITE" ] || die "--then federation-boundary needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $FB_N" ;;
  overlay)
    [ -n "$JSITE" ] || die "--then overlay needs --joiner-site: the overlay's machine joins the joining site, after its core"
    HOSTS="2 3 $OBS_N" ;;
  network-tap)
    [ -n "$JSITE" ] || die "--then network-tap needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $TP_N" ;;
  first-bite)
    [ -n "$JSITE" ] || die "--then first-bite needs --joiner-site: the harness declares the founder's site, where the machine joins, only with a joining site"
    HOSTS="2 3 $BT_N" ;;
  *) die "--then takes obs, breakglass, network-jump, simple-boundary, vendor-gateway, goat-processors, federation-boundary, overlay, network-tap or first-bite" ;;
esac
# --node-address: the --then machine is the real machine named, not a VM (gate rows J22,
# J16, J14 and J9 on hardware). Its user is the one the laptop reaches it as.
TP_USER=ubuntu; NJ_USER=ubuntu; BG_USER=ubuntu; FB_USER=ubuntu; REAL_USER=""; REAL_ADDR=""; REAL_N=""
# The break-glass machine's out-of-band interface: the VM's oob0, or the real machine's
# second interface, which the person names (FOUNDER_OOB_INTERFACE).
BG_OOB=oob0
TAP_MODE="${FOUNDER_TAP_MODE:-listen}"; TAP_PORTS="${FOUNDER_TAP_PORTS:-}"; TAP_WATCHDOG="${FOUNDER_TAP_WATCHDOG_MODULE:-}"; TAP_MGMT="${FOUNDER_TAP_MANAGEMENT:-lan0}"
LINK_PORT="${FOUNDER_NODE_LINK_PORT:-$((SEG + 200))}"
# The real machine's data disk (FOUNDER_NODE_DATA_DISK): declared as join-node encrypts one
# and opened at boot by its TPM; unset, the machine's disks are left as they are.
REAL_DISK="${FOUNDER_NODE_DATA_DISK:-}"
[ -z "$REAL_DISK" ] || [ -n "$REAL" ] || die "FOUNDER_NODE_DATA_DISK names a real machine's data disk: it needs --node-address"
if [ -n "$REAL" ]; then
  REAL_USER="${REAL%%@*}"; REAL_ADDR="${REAL#*@}"
  { [ "$REAL_USER@$REAL_ADDR" = "$REAL" ] && printf '%s' "$REAL_USER" | grep -Eqx '[a-z_][a-z0-9_-]{0,31}' \
    && printf '%s' "$REAL_ADDR" | grep -Eqx '([0-9]{1,3}\.){3}[0-9]{1,3}'; } \
    || die "--node-address is <user>@<IPv4 address> of the real machine, not $REAL"
  # join-node reaches every new machine as the project's deploy.ssh_user, the lab's
  # ubuntu, from its phase 2 on: another account fails there, after the founder's run.
  [ "$REAL_USER" = ubuntu ] || die "--node-address's user is the lab's first-reach account, ubuntu (join-node reaches every new machine as deploy.ssh_user), not $REAL_USER: give the machine an ubuntu account with key login and NOPASSWD sudo"
  case "$THEN" in
    network-tap) REAL_N=$TP_N; TP_USER=$REAL_USER ;;
    network-jump) REAL_N=$NJ_N; NJ_USER=$REAL_USER ;;
    breakglass)
      REAL_N=$BG_N; BG_USER=$REAL_USER; BG_OOB="${FOUNDER_OOB_INTERFACE:-}"
      printf '%s' "$BG_OOB" | grep -Eqx '[a-z][a-z0-9]{0,14}' \
        || die "--node-address with --then breakglass needs FOUNDER_OOB_INTERFACE: the real machine's out-of-band interface, its second one, such as ens6" ;;
    federation-boundary) REAL_N=$FB_N; FB_USER=$REAL_USER ;;
    *) die "--node-address takes the machine of --then network-tap, network-jump, breakglass or federation-boundary: the real machine joins in place of its VM" ;;
  esac
  printf '%s' "$LINK_PORT" | grep -Eqx '[0-9]{4,5}' || die "FOUNDER_NODE_LINK_PORT is a UDP port: $LINK_PORT"
  if [ -n "$REAL_DISK" ]; then
    printf '%s' "$REAL_DISK" | grep -Eqx '/dev/[a-z][a-z0-9]{1,31}' \
      || die "FOUNDER_NODE_DATA_DISK is a whole disk's device path on the real machine, such as /dev/nvme1n1, not $REAL_DISK"
    [ "$THEN" != network-tap ] || die "FOUNDER_NODE_DATA_DISK is for the real machine of --then network-jump, breakglass or federation-boundary: a tap's declaration names no data disk"
  fi
  if [ "$THEN" = network-tap ]; then
    printf '%s' "$TAP_PORTS" | grep -Eqx '[a-z][a-z0-9]{0,14}( [a-z][a-z0-9]{0,14})?' \
      || die "--node-address with --then network-tap needs FOUNDER_TAP_PORTS: the real tap's one or two port names, such as \"eth1 eth2\""
    case "$TAP_MODE" in
      listen) ;;
      inline) [ "${TAP_PORTS#* }" != "$TAP_PORTS" ] || die "FOUNDER_TAP_MODE inline needs two ports in FOUNDER_TAP_PORTS: the link crosses the tap" ;;
      *) die "FOUNDER_TAP_MODE is listen or inline" ;;
    esac
    [ -z "$TAP_WATCHDOG" ] || printf '%s' "$TAP_WATCHDOG" | grep -Eqx '[a-z0-9_]{1,32}' || die "FOUNDER_TAP_WATCHDOG_MODULE is a kernel module name"
    printf '%s' "$TAP_MGMT" | grep -Eqx '[a-z][a-z0-9]{0,14}' || die "FOUNDER_TAP_MANAGEMENT is one interface name, such as eth0: $TAP_MGMT"
    case " $TAP_PORTS " in *" $TAP_MGMT "*) die "FOUNDER_TAP_MANAGEMENT is not one of FOUNDER_TAP_PORTS: the tap's management port is never a port it records" ;; esac
  fi
fi
R="$WORK/founder"; rm -rf "$R"; mkdir -p "$R"
export VM_WORK="$R" VM_ARCH="$ARCH" VM_UBUNTU="$UBUNTU" VM_IMAGES="${VM_IMAGES:-$HOME/.cache/goat-vm-images}"
# shellcheck source=ops/e2e/vm/vm.sh
. "$HERE/vm.sh"
vm_machine "$VM_ARCH" kvm || die "no machine line for $VM_ARCH"
command -v "${VM_QEMU[0]}" >/dev/null || die "${VM_QEMU[0]} is needed"
vm_image || die "the node's cloud image"
# The phone's stand-in: Debian 13's cloud image, held to the SHA-512 Debian published for
# this build (cloud.debian.org), as the phone's Terminal app runs Debian 13.
NODE_BASE="$VM_IMAGE"; NODE_BASE_DIGEST="$VM_IMAGE_SHA256"
if [ "$NODE_IMAGE" = debian-13 ]; then
  DEB_BUILD=20261123-2671; DEB_FILE="debian-13-genericcloud-amd64-$DEB_BUILD.qcow2"
  DEB_SHA512=76488ba3bea2349cc595fedad7748b8ba98d6b36da398eaf2bbbae3db896ba1017d4ff41cd277926784cef2c1c11145a0d600f9b4afde9b8f174d698db0cda03
  NODE_BASE="$VM_IMAGES/debian-13/$DEB_FILE"; mkdir -p "$VM_IMAGES/debian-13"
  if [ "$( [ -f "$NODE_BASE" ] && sha512sum "$NODE_BASE" | cut -d' ' -f1)" != "$DEB_SHA512" ]; then
    curl -fsSL --retry 3 -o "$NODE_BASE.$$.partial" "https://cloud.debian.org/images/cloud/trixie/$DEB_BUILD/$DEB_FILE" || die "cannot fetch $DEB_FILE"
    [ "$(sha512sum "$NODE_BASE.$$.partial" | cut -d' ' -f1)" = "$DEB_SHA512" ] || die "$DEB_FILE is not the build its SHA-512 names"
    mv "$NODE_BASE.$$.partial" "$NODE_BASE"
  fi
  NODE_BASE_DIGEST="sha512:$DEB_SHA512"
fi
SSH_O=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=30)
on_laptop() { ssh "${SSH_O[@]}" -i "$WORK/laptop-key" -p "$PORT" lab@127.0.0.1 "$@"; }
# gb_yaml [GROUP...] < goatbuilder.yaml: the run's goatbuilder.yaml, from stdin. A goatlite
# has none, so it is written whole. A full-preset founder has the one goatbuilder grow
# wrote: the run's sites go into it, grow's preset, secrets store and deploy facts stay,
# and each GROUP joins the goatnet's groups.
gb_yaml() {
  if [ "$PRESET" = full ]; then
    local g a=""; for g in "$@"; do a="$a --group $g"; done
    on_laptop "cd ~/goatcore && python3 ops/e2e/vm/goatbuilder-yaml-merge.py ops/goatbuilder/goatbuilder.yaml$a"
  else
    on_laptop "cd ~/goatcore && cat > ops/goatbuilder/goatbuilder.yaml"
  fi
}
PIDS=()
mask() { sed -E -i 's/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}/<uuid-masked>/g; s/nbp_[A-Za-z0-9]+/<token-masked>/g' "$1"; }
finish() {
  local rc=$?
  # A throwaway goatnet's keys open nothing outside the run, but the record is read by others.
  for f in "$RECORD"/*.log; do [ ! -f "$f" ] || mask "$f"; done
  # The dead-man token of an obs run is the run's own; no log should hold it, and none keeps it.
  if [ -s "$WORK/deadman-token" ]; then
    for f in "$RECORD"/*; do [ ! -f "$f" ] || sed -i "s/$(cat "$WORK/deadman-token")/<token-masked>/g" "$f"; done
  fi
  if [ "$KEEP" = 1 ]; then echo "kept: ssh -i $WORK/laptop-key -p $PORT lab@127.0.0.1 (pids ${PIDS[*]:-none})"
    [ -z "$REAL" ] || echo "kept: $REAL keeps goat-lab-link (10.88.0.$REAL_N on the segment) and the laptop's key"
  else
    [ -z "$REAL" ] || real_node_unlink || echo "founder: goat-lab-link or the laptop's key could not be taken off $REAL" >&2
    for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
    for p in "${PIDS[@]}"; do wait "$p" 2>/dev/null || true; done
    # The disks hold the goatnet's secrets store, its admin token among them, and the
    # box's one-time password: they go with the VMs.
    rm -f "$R"/*.qcow2
  fi
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mac() { printf '52:54:00:00:%02x:%02x' "$1" "$2"; }   # opsec-allow: QEMU's own prefix
seed() { # seed <name> <user> <n>: the key is the laptop's, the LAN address 10.88.0.<n>
  local s="$R/seed-$1"; mkdir -p "$s"
  printf '#cloud-config\nhostname: %s\nusers:\n  - name: %s\n    sudo: "ALL=(ALL) NOPASSWD:ALL"\n    shell: /bin/bash\n    ssh_authorized_keys: ["%s"]\nssh_pwauth: false\nwrite_files:\n  - path: /etc/systemd/resolved.conf.d/out.conf\n    content: "[Resolve]\\nDNS=10.0.2.3\\nDomains=~.\\n"\nruncmd: [[systemctl, restart, systemd-resolved]]\n' "$1" "$2" "$(cat "$WORK/laptop-admin.pub")" > "$s/user-data"
  printf 'instance-id: %s-%s\nlocal-hostname: %s\n' "$1" "$(date +%s)" "$1" > "$s/meta-data"
  printf 'version: 2\nethernets:\n  lan:\n    match: {macaddress: "%s"}\n    set-name: lan0\n    addresses: [10.88.0.%s/24]\n    routes: [{to: default, via: 10.88.0.1}]\n' "$(mac "$3" 2)" "$3" > "$s/network-config"
  xorriso -as mkisofs -quiet -output "$R/$1-seed.iso" -volid cidata -joliet -rock "$s/user-data" "$s/meta-data" "$s/network-config" 2>/dev/null
}
boot() { # boot <name> <disk> <n> <memory> <cpus> <the way out, or nothing> [more qemu arguments]
  local -a out=() more=("${@:7}")
  [ -z "$6" ] || out=(-netdev "user,id=out,$6" -device "virtio-net-pci,netdev=out,mac=$(mac "$3" 1)")
  local -a wire=()
  [ "$1" != box ] || [ -z "$WIRE_PORTS" ] || wire=(-netdev "dgram,id=wire,local.type=inet,local.host=127.0.0.1,local.port=${WIRE_PORTS%%:*},remote.type=inet,remote.host=127.0.0.1,remote.port=${WIRE_PORTS##*:}" -device "virtio-net-pci,netdev=wire,mac=$WIRE_MAC")
  "${VM_QEMU[@]}" -m "$4" -smp "$5" -display none -serial "file:$RECORD/$1.console" \
    -drive "file=$2,if=virtio,format=qcow2" -drive "file=$R/$1-seed.iso,if=virtio,format=raw,readonly=on" \
    ${out[@]+"${out[@]}"} ${more[@]+"${more[@]}"} \
    -netdev "socket,id=lan,mcast=230.0.0.1:$SEG,localaddr=127.0.0.1" -device "virtio-net-pci,netdev=lan,mac=$(mac "$3" 2)" \
    ${wire[@]+"${wire[@]}"} \
    > "$R/$1.qemu" 2>&1 &
  PIDS+=("$!")
}
# The real machine (--node-address), reached from this machine; its host key is never
# accepted unseen.
on_real() { ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes ${FOUNDER_NODE_KNOWN_HOSTS:+-o "UserKnownHostsFile=$FOUNDER_NODE_KNOWN_HOSTS"} "$REAL" "$@"; }
# host_user <n>: the user the laptop reaches machine 10.88.0.<n> as.
host_user() { if [ -n "$REAL" ] && [ "$1" = "$REAL_N" ]; then echo "$REAL_USER"; else echo ubuntu; fi; }
# real_node_link: the real machine on the lab's segment at 10.88.0.<REAL_N> (node-link.py):
# the segment end here, the tap end there as the unit goat-lab-link, the laptop's key in
# its user's authorized keys, and its board read for its family.
real_node_link() {
  local here
  here="$(ip -4 route get "$REAL_ADDR" | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
  [ -n "$here" ] || { echo "founder: no route from this machine to $REAL_ADDR" >&2; return 1; }
  python3 "$HERE/node-link.py" segment --group "230.0.0.1:$SEG" --node "$REAL_ADDR:$LINK_PORT" --listen "$here:$LINK_PORT" > "$RECORD/node-link-segment.log" 2>&1 &
  PIDS+=("$!")
  on_real 'sudo install -d -m 755 /usr/local/lib/goat-lab-link && sudo tee /usr/local/lib/goat-lab-link/node-link.py >/dev/null' < "$HERE/node-link.py" || return 1
  python3 "$HERE/node-link.py" unit --script /usr/local/lib/goat-lab-link/node-link.py --dev lan0 --mac "$(mac "$REAL_N" 2)" \
    --address "10.88.0.$REAL_N/24" --peer "$here:$LINK_PORT" --port "$LINK_PORT" | on_real 'sudo tee /etc/systemd/system/goat-lab-link.service >/dev/null' || return 1
  on_real 'k=$(cat); mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && { grep -qxF "$k" ~/.ssh/authorized_keys || printf "%s\n" "$k" >> ~/.ssh/authorized_keys; }' < "$WORK/laptop-admin.pub" || return 1
  on_real 'sudo systemctl daemon-reload && sudo systemctl enable -q goat-lab-link && sudo systemctl restart goat-lab-link' || return 1
  on_real 'printf "board: %s\n" "$(tr -d "\0" < /proc/device-tree/model 2>/dev/null || echo unknown)"; printf "arch: %s\n" "$(uname -m)"; printf "root: %s\n" "$(findmnt -no SOURCE /)"' > "$RECORD/real-node.txt" || return 1
  if grep -q '^board: Raspberry Pi' "$RECORD/real-node.txt"; then REAL_FAMILY=small-computer; else REAL_FAMILY=host-class; fi
}
# real_node_unlink: the run's end without --keep: goat-lab-link, its files and the
# laptop's key off the real machine.
real_node_unlink() {
  on_real 'sudo systemctl disable -q --now goat-lab-link; sudo rm -f /etc/systemd/system/goat-lab-link.service; sudo rm -rf /usr/local/lib/goat-lab-link /etc/systemd/system/goat-lab-link.service.d; sudo systemctl daemon-reload; k=$(cat); grep -vxF "$k" ~/.ssh/authorized_keys > ~/.ssh/authorized_keys.goat-lab || true; cat ~/.ssh/authorized_keys.goat-lab > ~/.ssh/authorized_keys; rm -f ~/.ssh/authorized_keys.goat-lab' < "$WORK/laptop-admin.pub"
}
# real_node_listeners: the jump box's TCP listeners, read before any VM is made, with
# phase 15's own row network-jump-accepts-only-ssh, its command read from the manifest as
# the acceptance runner runs it: 0 when the row would pass; 1 when it would not, printing
# its count and each listener it counts (address, process); 2 when the machine
# cannot be read.
real_node_listeners() {
  local cmd out
  cmd=$(python3 -c 'import sys, yaml
rows = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))["tests"]
print(next(r for r in rows if r["id"] == "network-jump-accepts-only-ssh")["params"]["cmd"])' "$HERE/../../validation/acceptance-tests.yaml") || return 2
  out=$(on_real "sudo -n $cmd") || return 2
  [ "$out" != none ] || return 0
  case "$out" in *" besides SSH") ;; *) return 2 ;; esac
  printf '%s\n' "$out"
  # The listing skips what the row skips: SSH, loopback, and NetBird's own resolver on
  # the machine's mesh address.
  on_real "$(cat <<'LIST'
m=$(ip -4 -o addr show dev wt0 2>/dev/null | awk '{split($4, x, "/"); print x[1]}')
sudo -n ss -Hltnp | awk -v m="$m" '
  $4 ~ /^(127\.[0-9.]+|\[::1\])(%[^:]*)?:/ || $4 ~ /:22$/ { next }
  m != "" && $4 == m ":53" && $0 ~ /users:\(\("netbird",/ && $0 !~ /\),\("/ { next }
  { p = $6; sub(/^users:\(\("/, "", p); sub(/".*/, "", p); print $4 " " p }'
LIST
)"
  return 1
}
# A jump box that already listens on TCP besides SSH fails phase 15's
# network-jump-accepts-only-ssh at the run's end: it is refused here, before any VM.
LISTEN_RC=0; LISTENERS=$([ "$THEN" != network-jump ] || [ -z "$REAL" ] || real_node_listeners) || LISTEN_RC=$?
[ "$LISTEN_RC" != 1 ] || die "the jump box $REAL already listens on TCP besides SSH, which phase 15's network-jump-accepts-only-ssh refuses at the run's end: $(printf '%s' "$LISTENERS" | paste -sd ';' -). Stop those services, or use a freshly installed machine, and run again; no VM was made"
[ "$LISTEN_RC" = 0 ] || [ "$LISTEN_RC" = 1 ] || die "the jump box $REAL: its TCP listeners could not be read (sudo -n ss -Hltnp over SSH), so phase 15's network-jump-accepts-only-ssh cannot be checked before the run; no VM was made"
# real_disk_blank: the real machine's FOUNDER_NODE_DATA_DISK is a whole disk (lsblk TYPE
# disk: not a partition, an md array or a loop device), carries no signature (wipefs -n
# lists, never erases: no filesystem, partition table or LUKS header from an earlier run),
# and nothing is mounted from it. Phase 5 formats a disk that holds no LUKS header, so
# only a blank disk is ever named. Prints what the machine said; 1 when it is not blank.
real_disk_blank() {
  local kind out
  kind="$(on_real "lsblk -dno TYPE $REAL_DISK")" || { echo "lsblk could not read $REAL_DISK over SSH"; return 1; }
  [ "$kind" = disk ] || { echo "$REAL_DISK is a $kind, not a whole disk"; return 1; }
  out="$(on_real "sudo -n wipefs -n $REAL_DISK && lsblk -no MOUNTPOINT $REAL_DISK")" || { echo "wipefs or lsblk could not read $REAL_DISK over SSH"; return 1; }
  echo "$out"; [ -z "$(printf '%s' "$out" | tr -d '[:space:]')" ]
}
[ -z "$REAL_DISK" ] || DISK_SAYS="$(real_disk_blank)" || die "FOUNDER_NODE_DATA_DISK $REAL_DISK on $REAL is not a blank whole disk, so phase 5 would format a disk in use: $(printf '%s' "$DISK_SAYS" | paste -sd ';' -). Name a blank whole disk, or wipe this one, and run again; no VM was made"
REAL_FAMILY=host-class; TP_FAMILY=host-class; NJ_FAMILY=host-class; BG_FAMILY=small-computer; FB_FAMILY=host-class
qemu-img create -q -f qcow2 -F qcow2 -b "$WORK/laptop.qcow2" "$R/laptop.qcow2"
qemu-img create -q -f qcow2 -F qcow2 -b "$IMAGE" "$R/box.qcow2" ${BOX_DISK:+"$BOX_DISK"}
qemu-img create -q -f qcow2 -F qcow2 -b "$NODE_BASE" "$R/node.qcow2" 30G
seed box ubuntu 2; seed node ubuntu "$NODE_N"
if [ -n "$WIRE_PORTS" ]; then
  printf '  wire:\n    match: {macaddress: "%s"}\n    set-name: wire0\n    addresses: [%s]\n' "$WIRE_MAC" "$WIRE_ADDR" >> "$R/seed-box/network-config"
  xorriso -as mkisofs -quiet -output "$R/box-seed.iso" -volid cidata -joliet -rock "$R/seed-box/user-data" "$R/seed-box/meta-data" "$R/seed-box/network-config" 2>/dev/null
fi
if [ "$THEN" = obs ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/obs.qcow2" 30G; seed obs ubuntu "$OBS_N"; fi
if [ "$THEN" = network-jump ] && [ -z "$REAL" ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/nj.qcow2" 30G; seed nj ubuntu "$NJ_N"; fi
if [ "$THEN" = simple-boundary ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/sb.qcow2" 30G; seed sb ubuntu "$SB_N"; fi
if [ "$THEN" = vendor-gateway ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/vg.qcow2" 30G; seed vg ubuntu "$VG_N"; fi
if [ "$THEN" = goat-processors ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/gp.qcow2" 30G; seed gp ubuntu "$OBS_N"; fi
if [ "$THEN" = federation-boundary ] && [ -z "$REAL" ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/fb.qcow2" 30G; seed "$FB" ubuntu "$FB_N"; fi
if [ "$THEN" = overlay ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/ov.qcow2" 30G; seed ov ubuntu "$OBS_N"; fi
TP_NET=()
if [ "$THEN" = network-tap ] && [ -z "$REAL" ]; then
  # Its two wired links come up with no address, are not waited for at boot, and are named
  # tap0 and tap1 by their MAC (vm.sh's vm_mac 1 and 2, its tap interfaces' own).
  qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/tp.qcow2" 30G; seed tp ubuntu "$TP_N"
  for i in 1 2; do
    printf '  tap%s:\n    match: {macaddress: "%s"}\n    set-name: tap%s\n    optional: true\n' "$((i - 1))" "$(vm_mac "$i")" "$((i - 1))" >> "$R/seed-tp/network-config"
    while IFS= read -r a; do TP_NET+=("$a"); done < <(VM_TAP_FAREND="$TP_FAREND" vm_tap_net "$i")
  done
  xorriso -as mkisofs -quiet -output "$R/tp-seed.iso" -volid cidata -joliet -rock "$R/seed-tp/user-data" "$R/seed-tp/meta-data" "$R/seed-tp/network-config" 2>/dev/null
  TP_NET+=(-device i6300esb -action watchdog=none)
fi
BT_NET=()
if [ "$THEN" = first-bite ]; then
  # Its capture link comes up with no address, is not waited for at boot, and is named tap0
  # by its MAC (vm.sh's vm_mac 1); its hub has no far end.
  qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/bt.qcow2" 30G; seed "$BT" ubuntu "$BT_N"
  printf '  tap0:\n    match: {macaddress: "%s"}\n    set-name: tap0\n    optional: true\n' "$(vm_mac 1)" >> "$R/seed-$BT/network-config"
  while IFS= read -r a; do BT_NET+=("$a"); done < <(VM_TAP_FAREND="" vm_tap_net 1)
  xorriso -as mkisofs -quiet -output "$R/$BT-seed.iso" -volid cidata -joliet -rock "$R/seed-$BT/user-data" "$R/seed-$BT/meta-data" "$R/seed-$BT/network-config" 2>/dev/null
fi
if [ "$THEN" = breakglass ] && [ -z "$REAL" ]; then
  # Its second interface is the out-of-band link, a bearer with its own way out: QEMU's
  # user network on 198.51.100.0/24, its default route above the LAN's (ADR 1114 §5).
  qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/bg.qcow2" 30G; seed bg ubuntu "$BG_N"
  printf '  oob:\n    match: {macaddress: "%s"}\n    set-name: oob0\n    dhcp4: true\n    dhcp4-overrides: {route-metric: 2000}\n' "$(mac "$BG_N" 1)" >> "$R/seed-bg/network-config"
  xorriso -as mkisofs -quiet -output "$R/bg-seed.iso" -volid cidata -joliet -rock "$R/seed-bg/user-data" "$R/seed-bg/meta-data" "$R/seed-bg/network-config" 2>/dev/null
fi
# The laptop's network is the one laptop-provision.sh wrote.
mkdir -p "$R/seed-laptop"
printf '#cloud-config\nusers:\n  - name: lab\n    sudo: "ALL=(ALL) NOPASSWD:ALL"\n    ssh_authorized_keys: ["%s"]\n' "$(cat "$WORK/laptop-key.pub")" > "$R/seed-laptop/user-data"
printf 'instance-id: laptop-%s\nlocal-hostname: laptop\n' "$(date +%s)" > "$R/seed-laptop/meta-data"; printf 'version: 2\n' > "$R/seed-laptop/network-config"
xorriso -as mkisofs -quiet -output "$R/laptop-seed.iso" -volid cidata -joliet -rock "$R/seed-laptop/user-data" "$R/seed-laptop/meta-data" "$R/seed-laptop/network-config" 2>/dev/null
boot laptop "$R/laptop.qcow2" 1 "$LAPTOP_MEM" 2 "hostfwd=tcp:127.0.0.1:$PORT-:22"
boot box "$R/box.qcow2" 2 "$BOX_MEM" 4 ""
boot node "$R/node.qcow2" 3 "$NODE_MEM" 2 ""
[ "$THEN" != obs ] || boot obs "$R/obs.qcow2" "$OBS_N" "$OBS_MEM" 2 ""
[ "$THEN" != goat-processors ] || boot gp "$R/gp.qcow2" "$OBS_N" "$OBS_MEM" 2 ""
[ "$THEN" != overlay ] || boot ov "$R/ov.qcow2" "$OBS_N" "$OBS_MEM" 2 ""
[ "$THEN" != breakglass ] || [ -n "$REAL" ] || boot bg "$R/bg.qcow2" "$BG_N" "$BG_MEM" 2 "net=198.51.100.0/24"
[ "$THEN" != network-jump ] || [ -n "$REAL" ] || boot nj "$R/nj.qcow2" "$NJ_N" "$NJ_MEM" 2 ""
[ "$THEN" != simple-boundary ] || boot sb "$R/sb.qcow2" "$SB_N" "$SB_MEM" 2 ""
[ "$THEN" != vendor-gateway ] || boot vg "$R/vg.qcow2" "$VG_N" "$VG_MEM" 2 ""
[ "$THEN" != federation-boundary ] || [ -n "$REAL" ] || boot "$FB" "$R/fb.qcow2" "$FB_N" "$FB_MEM" 2 ""
[ "$THEN" != network-tap ] || [ -n "$REAL" ] || boot tp "$R/tp.qcow2" "$TP_N" "$TP_MEM" 2 "" "${TP_NET[@]}"
[ "$THEN" != first-bite ] || boot "$BT" "$R/bt.qcow2" "$BT_N" "$BT_MEM" 2 "" "${BT_NET[@]}"
wait_for() { local _i; for _i in $(seq 1 120); do "$@" >/dev/null 2>&1 && return 0; sleep 5; done; die "not after 10 minutes: $*"; }
if [ -n "$REAL" ]; then
  real_node_link || die "the real machine $REAL on the lab's segment (node-link.py; its log: $RECORD/node-link-segment.log)"
  TP_FAMILY=$REAL_FAMILY; NJ_FAMILY=$REAL_FAMILY; BG_FAMILY=$REAL_FAMILY; FB_FAMILY=$REAL_FAMILY
fi
wait_for on_laptop true
# The laptop's own resolver is the box, which serves no name yet, and phase 5 builds
# a Go program: names outside resolve the way out.
on_laptop 'out=$(ip -o -4 addr | awk "/10.0.2.15/{print \$2}"); lan=$(ip -o -4 addr | awk "/10.88.0.1\//{print \$2}"); sudo resolvectl dns "$lan" ""; sudo resolvectl dns "$out" 10.0.2.3; sudo sysctl -qw net.ipv4.ip_forward=1; sudo iptables -t nat -A POSTROUTING -s 10.88.0.0/24 -o "$out" -j MASQUERADE; sudo iptables -P FORWARD ACCEPT'
for h in $HOSTS; do wait_for on_laptop "ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=5 -o BatchMode=yes $(host_user "$h")@10.88.0.$h 'cloud-init status --wait >/dev/null 2>&1; true'"; done

STEPS="$RECORD/steps.jsonl"; : > "$STEPS"; FAILS=0; STOPPED=""; NOT_RUN=(); STAND_INS=(); DECLS=()
# lab_clock <n>: set lab VM 10.88.0.<n>'s clock from this machine's, once, before the
# standup. A QEMU guest boots from an emulated RTC that counts whole seconds, so a box can
# start up to a second out. Chrony first starts in phase 5 (site-bootstrap.yml, role
# ntp-hygiene), which steps the clock only while no container runs, so a lab box could
# meet phase 5's smoke-test ceiling (0.1 s, unchanged) still slewing. The time goes on
# standard input after both ssh hops are open, so connection time is not in it. The
# box answers with its own time on receipt, which the record keeps as the offset after
# the set (it includes one pipe crossing). LAB ONLY: the real machine keeps its clock.
lab_clock() {
  [ -n "$REAL" ] && [ "$1" = "$REAL_N" ] && return 0
  local out
  out=$({ sleep 3; date -u +%s.%N; sleep 1; date -u +%s.%N; } | on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 $(host_user "$1")@10.88.0.$1 'read t && sudo -n date -u -s @\$t >/dev/null && read t2 && echo \"\$t2 \$(date -u +%s.%N)\"'") || die "could not set lab VM 10.88.0.$1's clock from this machine's"
  echo "10.88.0.$1 $out" | awk '{ printf "%s clock set from this machine; offset after the set %+.3f s\n", $1, $3 - $2 }' >> "$RECORD/lab-clock.log"
}
for h in $HOSTS; do lab_clock "$h"; done
DECLS+=("each lab VM's clock was set from this machine's clock after boot, before the standup ($RECORD/lab-clock.log; this machine: $(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo unknown) NTP-synchronized): a QEMU guest boots from a whole-second RTC, and phase 5's 0.1 s NTP smoke-test ceiling is unchanged")
[ -z "$REAL" ] || STAND_INS+=("the real machine's link to the lab's LAN segment: ops/e2e/vm/node-link.py carries the segment's frames between this machine (the segment end, port $LINK_PORT) and $REAL_ADDR, where the unit goat-lab-link makes lan0 at 10.88.0.$REAL_N; the machine is otherwise as it was, $(tr '\n' ';' < "$RECORD/real-node.txt")")
# step <name> <command on the laptop>
step() {
  local rc=0 t0; t0=$(date +%s)
  on_laptop "bash -lc 'cd ~/goatcore && timeout ${FOUNDER_STEP_TIMEOUT:-3600} $2'" > "$RECORD/$1.log" 2>&1 </dev/null || rc=$?
  python3 -c 'import json,sys; print(json.dumps({"step": sys.argv[1], "ok": sys.argv[2] == "0", "exit": int(sys.argv[2]), "seconds": int(sys.argv[3])}))' "$1" "$rc" "$(( $(date +%s) - t0 ))" >> "$STEPS"
  if [ "$rc" = 0 ]; then echo "PASS $1 ($(( $(date +%s) - t0 )) s)"; else echo "FAIL $1: exit $rc"; mask "$RECORD/$1.log"; tail -25 "$RECORD/$1.log" | cut -c1-240 | sed 's/^/     | /'; FAILS=$((FAILS + 1)); return 1; fi
}
# host_step <name> <command and its arguments>: as step, for a check this host runs
# itself (one that reads a public source the laptop need not reach).
host_step() {
  local rc=0 t0 name="$1"; t0=$(date +%s); shift
  "$@" > "$RECORD/$name.log" 2>&1 </dev/null || rc=$?
  python3 -c 'import json,sys; print(json.dumps({"step": sys.argv[1], "ok": sys.argv[2] == "0", "exit": int(sys.argv[2]), "seconds": int(sys.argv[3])}))' "$name" "$rc" "$(( $(date +%s) - t0 ))" >> "$STEPS"
  if [ "$rc" = 0 ]; then echo "PASS $name ($(( $(date +%s) - t0 )) s)"; else echo "FAIL $name: exit $rc"; mask "$RECORD/$name.log"; tail -25 "$RECORD/$name.log" | cut -c1-240 | sed 's/^/     | /'; FAILS=$((FAILS + 1)); return 1; fi
}
# The goat-processors machine's conformance (gate J11's acceptance): the vectors the
# installed package carries are byte for byte the engines' repository's at the release's
# own commit, and the installed runner replays every one of them and matches each.
# runner-v0.8.1, the version the public pins hold, is this commit of that repository.
GP_VERSION=0.8.1
GP_COMMIT=4a7ed49b6873b31de0145ebbaac421a24bd91b56
on_gp() { on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$OBS_ADDR '$1'"; }
gp_vectors_same() {
  local d="$R/gp-src"
  mkdir -p "$d"
  curl -fsSL --retry 3 "https://codeload.github.com/USAREUR-AF/goat-processors/tar.gz/$GP_COMMIT" | tar -xz -C "$d" --strip-components=1 --wildcards '*/packs/*/vectors/*.json' || return 1
  (cd "$d" && find packs -path '*/vectors/*.json' -type f | LC_ALL=C sort | xargs sha256sum) > "$R/gp-repo.sha256"
  echo "repository vectors at $GP_COMMIT: $(wc -l < "$R/gp-repo.sha256")"
  on_gp 'cd /usr/share/goat-processors && find packs -path "*/vectors/*.json" -type f | LC_ALL=C sort | xargs sha256sum' > "$R/gp-host.sha256" || return 1
  echo "installed vectors: $(wc -l < "$R/gp-host.sha256")"
  [ -s "$R/gp-repo.sha256" ] && diff "$R/gp-repo.sha256" "$R/gp-host.sha256" && echo "the same vectors"
}
gp_replay() {
  on_gp 'goat-processors selftest -o json' > "$R/gp-selftest.json"
  cat "$R/gp-selftest.json"
  python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); n=int(sys.argv[2]); ok=n > 0 and r["failed"]==[] and r["vectors"]==n and r["passed"]==n; print("selftest: %s of %s vectors, failed %s, the repository has %s" % (r["passed"], r["vectors"], r["failed"], n)); sys.exit(0 if ok else 1)' "$R/gp-selftest.json" "$(wc -l < "$R/gp-repo.sha256")"
}
# The runner on its site's own fabric: it holds a session with a router, and what it
# publishes under its granted prefix is read back through that router (its REST
# plugin on the node, port 8000, as node_diag reads it).
gp_fabric_read() {
  local key="volatile/goat-processors/stream/processors/$GP"
  on_gp 'sudo goat-processors status' > "$R/gp-status.txt" 2>&1
  cat "$R/gp-status.txt"
  grep -Eq 'fabric routers [1-9]' "$R/gp-status.txt" || { echo "the runner holds no router session"; return 1; }
  on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$NODE_ADDR 'timeout 20 curl -sN -H \"Accept: text/event-stream\" \"http://127.0.0.1:8000/$key/**\"'" > "$R/gp-fabric-read.txt" 2>&1
  grep -m1 -F "\"$key/status\"" "$R/gp-fabric-read.txt" || { echo "no sample under $key read through the router at $NODE_ADDR"; return 1; }
  echo "read through $NODE_ADDR's router: $(grep -o "\"$key/[a-z]*\"" "$R/gp-fabric-read.txt" | LC_ALL=C sort | uniq -c | tr -s ' \n' ' ')"
}
# tap_decl: the network tap's host_vars. The VM's: listen from a bypass relay on its two
# QEMU links, with QEMU's watchdog. A real tap's (--node-address): its ports, mode and
# watchdog module from FOUNDER_TAP_PORTS, FOUNDER_TAP_MODE and FOUNDER_TAP_WATCHDOG_MODULE.
# Management is the VM's LAN, lan0; on the real machine, FOUNDER_TAP_MANAGEMENT (default lan0).
tap_decl() {
  local mode=listen ports="tap0, tap1" wd=i6300esb mgmt=lan0
  [ -z "$REAL" ] || { mode="$TAP_MODE"; ports="$(printf '%s' "$TAP_PORTS" | sed 's/ /, /')"; wd="$TAP_WATCHDOG"; mgmt="${TAP_MGMT:-lan0}"; }
  printf 'tap:\n  mode: %s\n' "$mode"
  [ "$mode" != listen ] || printf '  source: bypass-relay\n'
  printf '  ports: [%s]\n  management: %s\ngoatrope_record:\n  ports: [%s]\n  filter: ""\n  file_mb: 5\n  files: 4\n' "$ports" "$mgmt" "$ports"
  [ -z "$wd" ] || printf 'tap_watchdog_module: %s\n' "$wd"
}
# --then network-jump's checks: goatstuff's console stub on the jump box, over the laptop
# (herd-stub.sh, as the jump box's VM type runs it), standing in for the herd console
# and an SSH device on the connector's own container network.
# shellcheck source=ops/e2e/vm/herd-stub.sh
. "$HERE/herd-stub.sh"
nj_on() { on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 $NJ_USER@$NJ_ADDR 'sudo sh -eu'"; }
nj_stub_material() { herd_stub_material "$NJ_STUB_IMAGE" "$NJ_CONSOLE_ID" "$NJ_CONNECTOR_ID" "$NJ_STUB" | nj_on; }
# nj_stub <file> <exit wanted> <text>...: the stub's run, its output in the file, with
# that exit and each text.
nj_stub() {
  local f="$1" want="$2" rc=0; shift 2
  herd_stub_run "$NJ_STUB_IMAGE" "$NJ_CONNECTOR_ID" "$NJ_STUB" | nj_on > "$f" 2>&1 || rc=$?
  tp_expect "$f" "$@" || return 1
  [ "$rc" = "$want" ] || { echo "the stub exited $rc, not $want"; return 1; }
}
nj_console_stub() {
  nj_stub "$R/nj-console-stub.txt" 0 "PASS  hello" "PASS  shell round trip" "PASS  unsupported mode refused" || return 1
  ! grep -q FAIL "$R/nj-console-stub.txt" || { echo "a check of the stub failed"; return 1; }
}
# The device presents a key other than the one known_hosts declares for it: the
# connector refuses the session. The declared key is put back after.
nj_host_key_mismatch() {
  local rc=0
  herd_stub_other_host_key "$NJ_STUB" | nj_on || return 1
  nj_stub "$R/nj-host-key-mismatch.txt" 1 "PASS  hello" "FAIL  shell round trip" "hostkey_mismatch" "PASS  unsupported mode refused" || rc=1
  herd_stub_declared_host_key | nj_on || return 1
  return "$rc"
}
# registry_digest <registry/name:tag>: the digest the registry's API gives for the tag,
# the last Docker-Content-Digest after the redirects. ghcr.io answers a public image
# only with a token, which it gives anyone for pull.
registry_digest() {
  local registry="${1%%/*}" path="${1#*/}" auth=() tok
  if [ "$registry" = ghcr.io ]; then
    tok="$(curl -fsS -m 30 "https://ghcr.io/token?scope=repository:${path%:*}:pull" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')" || return 1
    auth=(-H "Authorization: Bearer $tok")
  fi
  curl -sSIL -m 30 ${auth[@]+"${auth[@]}"} -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' "https://$registry/v2/${path%:*}/manifests/${path##*:}" | tr -d '\r' | awk 'tolower($1) == "docker-content-digest:" { d = $2 } END { print d }'
}
# The network tap's checks (gate J21): on the tap, over the laptop; the far ends of its
# links are on this machine.
TP_FEED=(python3 "$HERE/tap-farend.py" "$TP_FAREND" feed)
tp_on() { on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 $TP_USER@$TP_ADDR 'sudo sh -eu'"; }
# tp_expect <file> <text>...: the file holds each text.
tp_expect() {
  local f="$1" w; shift
  cat "$f"
  for w in "$@"; do grep -qF -- "$w" "$f" || { echo "missing: $w"; return 1; }; done
}
# What join-node phase 13 put there before goatrope: tcpdump, ethtool, the watchdog module
# loaded at every boot, and the watchdog device.
tp_machine() {
  tp_on > "$R/tp-machine.txt" <<'TAP' || return 1
dpkg-query -W -f '${Package} ${Status}\n' tcpdump ethtool
printf 'loaded at boot: %s\n' "$(systemctl is-enabled --quiet goat-tap-watchdog.service && sed -n 's/^ExecStart=.*modprobe -- //p' /etc/systemd/system/goat-tap-watchdog.service)"
test -c /dev/watchdog0 && echo "watchdog device: /dev/watchdog0"
TAP
  tp_expect "$R/tp-machine.txt" "tcpdump install ok installed" "ethtool install ok installed" "loaded at boot: i6300esb" "watchdog device: /dev/watchdog0"
}
# goatrope's own comparison of the machine with its declaration.
tp_goatrope_check() {
  tp_on <<'TAP'
goatrope check
TAP
}
# A listening tap sends nothing: no frame leaves either port in 30 seconds.
tp_silent() {
  tp_on > "$R/tp-silent.txt" <<'TAP' || return 1
a=$(cat /sys/class/net/tap0/statistics/tx_packets /sys/class/net/tap1/statistics/tx_packets | tr '\n' ' ')
sleep 30
b=$(cat /sys/class/net/tap0/statistics/tx_packets /sys/class/net/tap1/statistics/tx_packets | tr '\n' ' ')
echo "frames sent by tap0, tap1: before $a, after $b"
[ "$a" != "$b" ] || echo "no frame sent"
TAP
  tp_expect "$R/tp-silent.txt" "no frame sent"
}
# tp_recorded <feed step> <line>...: how many frames of that step's feed the tap recorded
# on each port, once each recorder has written out what it holds (tcpdump writes its
# buffer on SIGUSR2; to tcpdump alone, since `goatrope record` would end on it).
tp_recorded() {
  local run feed="$1"; shift
  run="$(sed -n 's/^run \([0-9a-f]\{16\}\):.*/\1/p' "$RECORD/$feed.log")"
  [ -n "$run" ] || { echo "no run id in $feed's log"; return 1; }
  on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 $TP_USER@$TP_ADDR 'sudo pkill -USR2 -x tcpdump && sleep 2 && sudo python3 - $run tap0 tap1'" < "$HERE/tap-count.py" > "$R/$feed-count.txt" || return 1
  tp_expect "$R/$feed-count.txt" "$@"
}
# The tap stops: every recorder stopped and both ports down; the link is the far ends'.
tp_stop() {
  tp_on > "$R/tp-stop.txt" <<'TAP' || return 1
systemctl stop goatrope-record@tap0 goatrope-record@tap1
ip link set tap0 down
ip link set tap1 down
for p in tap0 tap1; do printf '%s %s\n' "$p" "$(cat /sys/class/net/$p/operstate)"; done
if systemctl is-active -q goatrope-record@tap0 || systemctl is-active -q goatrope-record@tap1; then echo "a recorder still runs"; else echo "the tap is stopped"; fi
TAP
  tp_expect "$R/tp-stop.txt" "tap0 down" "tap1 down" "the tap is stopped"
}
# The first-bite machine's NetBird groups (ADR 1284), read from the founder's NetBird
# database: its peer, found by its host name, is in FIRST-BITE alone, besides All, which
# holds every peer.
bt_groups() {
  on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@10.88.0.2 'sudo docker exec -i postgres-a psql -v ON_ERROR_STOP=1 -tA -U postgres -d netbird'" > "$R/bt-groups.txt" <<SQL || return 1
SELECT p.meta_hostname || ': ' || COALESCE(string_agg(g.name, ',' ORDER BY g.name) FILTER (WHERE g.name <> 'All'), '')
FROM peers p LEFT JOIN group_peers gp ON gp.peer_id = p.id LEFT JOIN groups g ON g.id = gp.group_id
WHERE p.meta_hostname = '$BT' GROUP BY p.id;
SQL
  cat "$R/bt-groups.txt"
  [ "$(cat "$R/bt-groups.txt")" = "$BT: $UPN-FIRST-BITE" ] || { echo "want: one peer, $BT: $UPN-FIRST-BITE"; return 1; }
}
# node_diag <step>: from phase 13 on the node runs the site's data plane, so a failed
# phase there keeps what the node looked like (its router's state, log and REST
# answers; node-diag.sh, which redacts credentials) in the record, before the VMs go.
node_diag() {
  on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$NODE_ADDR 'bash -s -- 8000'" < "$HERE/node-diag.sh" > "$RECORD/$1-node-diag.log" 2>&1 || true
  echo "     | the node's state at the failure: $RECORD/$1-node-diag.log"
}
# sign_intent_script <file>: on the laptop, ~/<file> signs the goatnet's intent again
# with the goatnet's CA, by the goatlite render's own step (after `goatbuilder pins`
# renders a new member's pins and the intent).
sign_intent_script() {
  on_laptop "cat > ~/$1" <<'PY'
# The goatnet's intent, signed again with the goatnet's CA, by the goatlite render's own step.
import importlib.util, json, sys
net = sys.argv[1]
spec = importlib.util.spec_from_file_location("goatlite_render", "ops/scripts/goatlite-render.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
FACTS = __import__("pathlib").Path.home() / "vm-founder-facts.yaml"  # goatlite.yaml, kept: a full founder's grow removes it
f = m.facts(m.load_config(FACTS, net))
f["ca_id"] = json.loads((m.REPO / "ops/consistency/intent" / f["name_us"] / "intent.json").read_text())["ca_id"]
rep = m.Report()
m.sign_intent(f, rep)
for row in rep.rows:
    print(*row)
PY
}
# lab_disk_unencrypted <group>: the machine's disk, as the goatlite declares its own: no
# LUKS volume (the lab's cloud image is not encrypted). join-node refuses a machine of a
# family that encrypts with LUKS at phase 5 unless it declares its entries or its group
# this exclusion (GB-481). A file of its own in the group's directory; a second run
# changes nothing.
lab_disk_unencrypted() {
  on_laptop "cd ~/goatcore/ops/ansible && mkdir -p group_vars/$1 && printf '%s\n' '# The lab machine'\''s disk: the cloud image is not encrypted (GB-481).' 'luks_volumes_mgmt_host: []' > group_vars/$1/zz-vm-disk.yml" || return 1
  DECLS+=("group_vars/$1/zz-vm-disk.yml: luks_volumes_mgmt_host: [], the lab machine's disk, as $ORIGIN declares its own: no LUKS volume (the lab's cloud image is not encrypted; GB-481)")
}
# real_disk_unmanaged <group>: the real machine's (--node-address) disk is left as it is,
# whatever it holds: its group declares the exclusion as the lab's VMs do (GB-481), so
# join-node does not manage it. The run measures the machine's enrolment, not its
# encryption; the record names its root device (real-node.txt).
real_disk_unmanaged() {
  on_laptop "cd ~/goatcore/ops/ansible && mkdir -p group_vars/$1 && printf '%s\n' '# The real machine'\''s disk is not managed by this run: join-node leaves it as it is (GB-481).' 'luks_volumes_mgmt_host: []' > group_vars/$1/zz-real-disk.yml" || return 1
  DECLS+=("group_vars/$1/zz-real-disk.yml: luks_volumes_mgmt_host: [], the real machine's disk ($REAL) left as it is: join-node is told not to manage it, whatever it holds; the run measures the machine's enrolment, not its encryption; its root device is in real-node.txt (GB-481)")
}
# real_disk_tpm2 <group>: the real machine's data disk (FOUNDER_NODE_DATA_DISK) declared as
# join-node encrypts one: a LUKS volume that phase 5 formats when the disk holds no LUKS
# header, opened at boot by the machine's TPM, its passphrase slot the break-glass. The
# passphrase is made on the laptop for this run and stays in that group_vars file, the
# laptop user's alone; neither the command text nor the record holds it. LAB ONLY: a
# later run on the same disk needs that passphrase or a disk wiped again.
real_disk_tpm2() {
  on_laptop "cd ~/goatcore/ops/ansible && mkdir -p group_vars/$1 && (umask 077 && printf '%s\n' '# The real machine'\''s data disk: encrypted by join-node phase 5, opened at boot by its TPM.' 'luks_volumes_mgmt_host:' '  - name: goat-data' '    device: $REAL_DISK' '    mount_point: /opt/goat-data' '    filesystem: ext4' '    unlock_modes: [passphrase, tpm2]' '    format_if_unformatted: true' \"    passphrase: lab-\$(openssl rand -hex 24)\" > group_vars/$1/zz-real-disk.yml)"
  DECLS+=("group_vars/$1/zz-real-disk.yml: luks_volumes_mgmt_host, one volume goat-data on the real machine's $REAL_DISK at /opt/goat-data (ext4), unlock modes passphrase and tpm2, formatted in phase 5 if it holds no LUKS header; its passphrase made on the laptop for this run (openssl rand) and kept out of the record")
}
# real_disk <group>: the real machine's disk, by the setting: its data disk encrypted and
# opened by its TPM, or every disk left as it is.
real_disk() {
  if [ -n "$REAL_DISK" ]; then real_disk_tpm2 "$1"; else real_disk_unmanaged "$1"; fi
}
# real_disk_tpm2_check: the real machine rebooted once, then its data volume read open and
# mounted with no passphrase given, its LUKS header holding a TPM2 token; the boot's
# journal lines for the volume go to the record. The volume is read only once the
# machine answers from a new boot (its boot id changed): phase 5 left it open with its
# passphrase, so a reboot that never ran would leave every read passing.
real_disk_tpm2_check() {
  local i out before now=""
  before="$(on_real 'cat /proc/sys/kernel/random/boot_id')" && [ -n "$before" ] || { echo "the real machine's boot id could not be read before its reboot"; return 1; }
  on_real 'sudo -n systemctl reboot' || true
  sleep "${FOUNDER_REBOOT_SETTLE:-30}"
  for i in $(seq 1 30); do
    now="$(on_real 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null)" && [ -n "$now" ] && [ "$now" != "$before" ] && break
    [ "$i" = 30 ] && { echo "the real machine did not answer from a new boot: boot id still $before"; return 1; }
    sleep 10
  done
  echo "boot id $before -> $now"
  out="$(on_real "sudo -n cryptsetup status goat-data | head -1; echo \"mount: \$(findmnt -no SOURCE /opt/goat-data)\"; echo \"tpm2 tokens: \$(sudo -n cryptsetup luksDump $REAL_DISK | grep -c systemd-tpm2)\"; sudo -n journalctl -b -o short-monotonic --no-pager | grep -iE 'goat-data|tpm2' | tail -12")" || true
  printf '%s\n' "$out"
  printf '%s\n' "$out" | grep -q '^/dev/mapper/goat-data is active' \
    && printf '%s\n' "$out" | grep -qx 'mount: /dev/mapper/goat-data' \
    && printf '%s\n' "$out" | grep -Eqx 'tpm2 tokens: [1-9][0-9]*'
}
# class_acl <SUFFIX> <what the class is>: a class the goatlite's ACL does not carry, added
# as a person adds one: the group in the goatlite's taxonomy block, and in its rule
# intents PLATFORM-ADMIN reaching it on tcp 22, one way, which join-node requires before
# it gives a machine the group (GB-431) and uses to finish the machine in phases 11 to 14.
# The matrix is regenerated; standup phase 12 applies it. A second run changes nothing.
class_acl() {
  on_laptop "cd ~/goatcore && python3 - ops/ansible/netbird_acl_taxonomy.yml ops/warrant/rule-intents/netbird-acl.yaml $NET $1 '$2' && python3 ops/warrant/generate.py" <<'PY'
import sys
tax, intents, net, suffix, what = sys.argv[1:6]
name = f"platform-admin → {suffix.lower()} (ssh)"
def last_block(lines, end):
    # The goatlite's own block: the last one for this goatnet (its render appends it).
    return max(i for i in range(end) if lines[i] == f"  {net}:")
lines = open(tax).read().split("\n")
start = last_block(lines, len(lines))
at = next(i for i in range(start + 1, len(lines)) if lines[i] == "    groups:")
if not any(l == f"    - suffix: {suffix}" for l in lines[start:]):
    lines[at + 1:at + 1] = [f"    - suffix: {suffix}", f"      description: \"{what}\""]
open(tax, "w").write("\n".join(lines))
lines = open(intents).read().split("\n")
end = lines.index("netbird_acl_tests:") if "netbird_acl_tests:" in lines else len(lines)
start = last_block(lines, end)
at = next(i for i in range(start + 1, end) if lines[i] == "    rules:")
if not any(name in l for l in lines[start:end]):
    lines[at + 1:at + 1] = [
        f"      - name: \"{name}\"",
        f"        description: \"The administrator reaches the class on SSH, one way: join-node finishes a machine of it so.\"",
        "        sources: [PLATFORM-ADMIN]",
        f"        destinations: [{suffix}]",
        "        protocol: tcp",
        "        port_set: shell",
        "        action: accept",
        "        bidirectional: false",
        "",
    ]
open(intents, "w").write("\n".join(lines))
PY
}
zone="$NET.lan"
on_laptop "cat > ~/goatcore/goatlite.yaml" <<EOF
schema: goatbuilder/v1
preset: lite
lite:
  name: $NET
  host: 10.88.0.2
  ssh_user: ubuntu
  admin: admin@example.org
  disk_encryption: false
EOF
if [ "$PRESET" = full ]; then
  # The checkout's repo and components, which a grown configuration must declare (as the
  # harness's other configs do), then the render, the hand-over and the secrets.
  on_laptop "cat >> ~/goatcore/goatlite.yaml" <<EOF
repo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}
components:
  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}
EOF
fi
on_laptop "cd ~/goatcore && cp goatlite.yaml ~/vm-founder-facts.yaml"
if [ "$PRESET" = full ]; then
  on_laptop "bash -lc 'cd ~/goatcore && python3 ops/scripts/goatlite-render.py --site $NET --config goatlite.yaml && goatbuilder grow --yes && goatbuilder secrets init --env $NET && echo export GOAT_SECRET_STORE=env-file >> ~/.profile'" > "$RECORD/full-preset.log" 2>&1 || die "the full preset: render, grow or secrets init failed ($RECORD/full-preset.log)"
  # Phase 13's vantage is this laptop, and relay-cert-system-trust (ops/validation/
  # acceptance-tests.yaml) asks its system store. A lab goatnet has no public CA, so the
  # laptop trusts the goatnet's own root, as 00-goatlite section 6 has the person do; the
  # row still checks the chain, the name and the dates. founder-trusts-root below does the
  # same later, for --assay and --then, and finds it done.
  on_laptop "cd ~/goatcore && sudo -n cp ops/enrollment/ca/$NET/root-cert.pem /usr/local/share/ca-certificates/$NET-root.crt && sudo -n update-ca-certificates" >> "$RECORD/full-preset.log" 2>&1 || die "the goatnet's root CA did not go into the laptop's system trust store ($RECORD/full-preset.log)"
  DECLS+=("the laptop's system trust store holds the goatnet's own root (ops/enrollment/ca/$NET/root-cert.pem): relay-cert-system-trust passes under a lab-managed trust store, not a public CA, so this run does not show F-188 is avoided")
  # standup reads the bootstrap owner from $OWNER_EMAIL under full (goatlite.yaml is gone):
  # the address grow wrote as deploy.owner, in the profile each step's bash -lc reads.
  on_laptop "cd ~/goatcore && o=\$(sed -n 's/^  owner: //p' ops/goatbuilder/goatbuilder.yaml) && [ -n \"\$o\" ] && echo \"export OWNER_EMAIL=\$o\" >> ~/.profile" >> "$RECORD/full-preset.log" 2>&1 || die "no deploy.owner in the goatbuilder.yaml grow wrote"
  DECLS+=("the full preset: goatlite.yaml with the checkout's repo and components, rendered (ops/scripts/goatlite-render.py), handed over by goatbuilder grow --yes to ops/goatbuilder/goatbuilder.yaml (preset: full), the goatnet's secrets by goatbuilder secrets init --env $NET, GOAT_SECRET_STORE=env-file; every standup names --site $NET")
fi
on_laptop "echo '10.88.0.2 dashboard.$NET.$zone auth.$NET.$zone oauth2.$NET.$zone portal.$NET.$zone mgmt.$NET.$zone netbird.$zone' | sudo tee -a /etc/hosts >/dev/null"
# What a person declares for a LAN site whose machines join a mesh: where they enrol,
# and the client they enrol with.
on_laptop "mkdir -p ~/goatcore/ops/ansible/group_vars/${NET}_hosts && cat > ~/goatcore/ops/ansible/group_vars/${NET}_hosts/zz-vm-founder.yml" <<EOF
mesh_enrollment_url: "https://netbird.$zone:443"
netbird_version: "$NB_VERSION"
# Only this harness writes this key; ops/e2e/vm/seed-platform-admin.py runs on no goatnet without it (GB-556).
goat_lab_harness: vm-founder
goat_lab_harness_zone: $zone
EOF
# A full founder declares its disk as the goatlite does (no time on disk encryption,
# decided 4 Dec 2026): the lab's cloud image is not encrypted (GB-481).
if [ "$PRESET" = full ]; then
  on_laptop "cd ~/goatcore/ops/ansible && echo 'luks_volumes_mgmt_host: []' >> group_vars/${NET}_hosts/zz-vm-founder.yml"
  DECLS+=("group_vars/${NET}_hosts/zz-vm-founder.yml: luks_volumes_mgmt_host: [], the full founder's disk as $ORIGIN declares its own: not encrypted (GB-481)")
fi
# --write-classes: the goatnet is born on goat_admin (ADR 1296 D1). Its admin stores
# are schemas of that one database from the founder's first deploy, and the joining
# site's stores are too, so goat_admin is the database the two sites replicate (named
# in spock_mesh_databases below; a goatnet on the stores' own databases does not
# replicate them). Written before the standup: turning the flag on after a store has
# rows in its own database is refused (GB-593). The joining site takes this file with
# the founder's group_vars copy.
if [ -n "$WRITE_CLASSES" ]; then
  on_laptop "cat > ~/goatcore/ops/ansible/group_vars/${NET}_hosts/zz-vm-goat-admin.yml" <<'EOF'
# Born on goat_admin: the admin stores are schemas of one database (ADR 1296 D1).
admin_stores_shared_database: true
EOF
  DECLS+=("admin_stores_shared_database: true at $NET before its standup (group_vars/${NET}_hosts/zz-vm-goat-admin.yml), and at a joining site by the copy of the founder's group_vars: the goatnet is born on goat_admin, its admin stores schemas of that one database (ADR 1296 D1)")
fi
# With --then network-jump the jump box's SPIRE agent attests to the founder's SPIRE server
# over the LAN they share (ADR 1164; join-node refuses otherwise, GB-490), so the server
# publishes its attestation port on the founder's LAN address. The founder's host_vars
# declare it, before the standup builds the server: a joining site, which takes the
# founder's group_vars, keeps its own server on loopback.
if [ "$THEN" = network-jump ]; then
  on_laptop "mkdir -p ~/goatcore/ops/ansible/host_vars && printf 'spire_server_bind_address: 10.88.0.2\n' > ~/goatcore/ops/ansible/host_vars/mgmt-$NET-01.yml"
  DECLS+=("the founder's SPIRE server publishes its attestation port on its LAN address 10.88.0.2, which the network-jump machine shares with it: spire_server_bind_address in host_vars/mgmt-$NET-01.yml, before the standup")
fi
if [ -n "${FOUNDER_HOOK:-}" ]; then FOUNDER_PORT="$PORT" FOUNDER_KEY="$WORK/laptop-key" $FOUNDER_HOOK || die "FOUNDER_HOOK"; fi
step founder-to-10 "$TO10" || STOPPED="the founder did not reach phase 10"
[ "$ANSWER11" = 1 ] || NOT_RUN+=("standup phases 11 to 15: phase 11 is a person's step, the declared stop")

# The person at standup phase 11, then the rest of the standup, before any line names the
# node: a phase run over the site's group would reach a machine that has not joined.
if [ -z "$STOPPED" ] && [ "$SELF11" = 1 ]; then
  # Phase 11 is the standup's own step on a declared founder (ADR 1274): no stand-in, and
  # no MANUAL row may appear in it.
  step founder-11 "$P11" || STOPPED="standup phase 11"
  if [ -z "$STOPPED" ] && grep -q 'MANUAL' "$RECORD/founder-11.log"; then
    STOPPED="standup phase 11 printed a MANUAL row"; FAILS=$((FAILS + 1)); echo "FAIL founder-11: a MANUAL row"
  fi
  [ -n "$STOPPED" ] || step founder-from-12 "$FROM12" || STOPPED="the founder from phase 12"
  if [ -z "$STOPPED" ]; then
    # Gate row J7's checks, each a recorded step. The token is never read here: the
    # API check and the count run on the laptop under the posture, and the record's
    # files are searched there for the stored value, printing only how many match.
    step j7-token-through-api "python3 ops/scripts/netbird-service-identities.py $NET --group ${NET}_hosts --live --only netbird-infra" || STOPPED="J7: the token through the API"
    before="$(on_laptop "cd ~/goatcore && python3 ops/secrets/posture.py exec -- python3 ops/e2e/vm/nb-token-count.py $NET ${NET}_hosts" 2>/dev/null || true)"
    [ -n "$STOPPED" ] || step j7-phase-11-again "$P11" || STOPPED="J7: phase 11 run again"
    after="$(on_laptop "cd ~/goatcore && python3 ops/secrets/posture.py exec -- python3 ops/e2e/vm/nb-token-count.py $NET ${NET}_hosts" 2>/dev/null || true)"
    case "$before:$after" in
      [1-9]*:[1-9]*) [ "$before" = "$after" ] && grep -q 'nothing to do' "$RECORD/j7-phase-11-again.log" ;;
      *) false ;;
    esac && echo "PASS j7-rerun-mints-nothing (tokens before $before, after $after)" \
      || { STOPPED="J7: the re-run of phase 11 minted (tokens before '$before', after '$after')"; FAILS=$((FAILS + 1)); echo "FAIL j7-rerun-mints-nothing"; }
    hits="$(tar -C "$RECORD" -cf - . | on_laptop "cd ~/goatcore && d=\$(mktemp -d) && tar -C \"\$d\" -xf - && python3 ops/secrets/posture.py exec -- sh -c 'grep -rlF -e \"\$${UPN}_NB_API_TOKEN\" \"\$1\" ~/.goat/state 2>/dev/null | wc -l' sh \"\$d\"; rm -rf \"\$d\"" 2>/dev/null || echo unknown)"
    [ "$hits" = 0 ] && echo "PASS j7-token-in-no-log (0 files in the record or the laptop's state hold it)" \
      || { STOPPED="J7: the token is in $hits file(s) of the record or the laptop's state"; FAILS=$((FAILS + 1)); echo "FAIL j7-token-in-no-log: $hits"; }
    python3 -c 'import json,sys; print(json.dumps({"step": "j7-checks", "ok": sys.argv[1] == "", "tokens_before": sys.argv[2], "tokens_after": sys.argv[3], "files_holding_the_token": sys.argv[4]}))' "$STOPPED" "$before" "$after" "$hits" >> "$STEPS"
  fi
fi
if [ -z "$STOPPED" ] && [ "$ANSWER11" = 1 ] && [ "$SELF11" = 0 ]; then
  # LAB STAND-IN for the person; the record says so. The harness's own copy runs.
  scp "${SSH_O[@]}" -q -i "$WORK/laptop-key" -P "$PORT" "$HERE/../../vm-image/zero-saas/laptop-phase11.sh" "$HERE/../../vm-image/zero-saas/phase11-answer.mjs" lab@127.0.0.1:/tmp/ || die "copying the phase 11 stand-in"
  step founder-11-stand-in "env GB_FLAGS=--offline PHASE10_AVENUE=$AVENUE bash /tmp/laptop-phase11.sh $NET $zone admin@example.org /tmp/phase11-answer.mjs" || STOPPED="the phase 11 stand-in"
  STAND_INS+=("the person at standup phase 11: ops/vm-image/zero-saas/laptop-phase11.sh (lab only), which signs in at the dashboard with the one-time password, re-runs phase 10 once and makes the service user and its token in the dashboard")
  [ -n "$STOPPED" ] || step founder-from-12 "$FROM12" || STOPPED="the founder from phase 12"
fi
if [ "$ANSWER11" = 1 ]; then
  step founder-status "goatbuilder -v --offline status --env $NET" || true
  on_laptop "cat ~/.goat/state/standup-$NET-timings.tsv 2>/dev/null" > "$RECORD/timings.tsv" || true
  # The operator machine trusts the goatnet's root, as 00-goatlite section 6 has the person
  # do: the assay reads the site over TLS, and so does phase 15 of a joining leg (the
  # break-glass leg runs the founder's own rows, whose relay row judges the certificate
  # by the system's trust).
  if [ -z "$STOPPED" ] && { [ "$ASSAY" = 1 ] || [ -n "$THEN" ]; }; then
    step founder-trusts-root "sudo cp ops/enrollment/ca/$NET/root-cert.pem /usr/local/share/ca-certificates/$NET-root.crt && sudo update-ca-certificates" || STOPPED="the laptop trusting the root"
  fi
  if [ -z "$STOPPED" ] && [ "$ASSAY" = 1 ]; then
    step founder-assay-values "python3 ops/validation/generate-values.py $NET && ops/scripts/create-assay-probe-identity.sh $NET" || STOPPED="the assay values and probe identity"
    [ -n "$STOPPED" ] || step founder-assay "goatbuilder -v --offline assay $NET" || STOPPED="goatbuilder assay"
  fi
fi
# The compromised-neighbour probe (docs/design/compromised-neighbour-probe.md), report-only:
# with FOUNDER_NEIGHBOUR_PROBE=1 and the probe image built on this runner, it runs on the
# goatlite now, before the node is named, and never stops the run. Its records go beside
# this one's (neighbour-probe-*.json).
if [ -z "$STOPPED" ] && [ "$ANSWER11" = 1 ] && [ "${FOUNDER_NEIGHBOUR_PROBE:-0}" = 1 ]; then
  host_step neighbour-probe bash "$HERE/../neighbour-probe/run-founder.sh" "$WORK" "$PORT" "$NET" "$RECORD" || true
fi

if [ -z "$STOPPED" ]; then
  # What a person declares before the node joins: its line, where it enrols, and the
  # configuration join-node reads (a goatlite has none).
  if [ -n "$JSITE" ]; then
    # A joining site, as a person declares one for a goatlite's goatnet, which a goatlite
    # does not make (ops/goatbuilder/fixtures/join-node-third-site has the shape). The
    # record lists each of these as a declaration.
    JUP="$(printf '%s' "$JSITE" | tr '[:lower:]-' '[:upper:]_')"; JG="$(printf '%s' "$JSITE" | tr '-' '_')_hosts"
    gb_yaml "$JG" <<EOF
schema: goatbuilder/v1
repo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}
components:
  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}
environments:
  - name: $NET
    converger: push-ansible
    sites:
      - {name: $NET, role: founder, classes: {core: {}}}
      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}}}
promotion:
  path:
    - {name: $NET, kind: rung, environment: $NET}
deploy: {ssh_user: ubuntu}
EOF
    DECLS+=("goatbuilder.yaml names both sites")
    # Its line, in the management group (Spock finds peers there), with the facts a
    # management host's line carries. No mesh line: phase 12 writes it.
    on_laptop "cd ~/goatcore && sed -i '/^\[mgmt_hosts:children\]/a $JG' ops/ansible/inventory/mgmt-hosts.ini && printf '\n[$JG]\n$NODE ${NODE_AT}ansible_user=ubuntu site_name=$JSITE-a router_role=A signal_uri=netbird.$zone:443\n${CLASS_SECTION}' >> ops/ansible/inventory/mgmt-hosts.ini"
    DECLS+=("the node's inventory line, its group a child of [mgmt_hosts]")
    # The site's group_vars: the founder's, with what a joining site says differently.
    # join-node reads a site's facts from the top level of its vars.yml. The founder's
    # SPIRE trust domain is not copied: every site runs its own, derived from its
    # site_id (ADR 1164), and join-node refuses the founder's name at a joiner (GB-464).
    # Its SPIRE datastore password is its own, <SITE>_SPIRE_DB_PASS, not the founder's.
    # The router trust file and restart container that spire-trust-sync keeps current
    # follow the site's zenoh_stack, which its vars.yml takes from the founder's: they
    # are copied as they are, the names join-node requires for that stack (GB-465).
    # With --write-classes both sites replicate goat_admin, where their admin stores
    # are (zz-vm-goat-admin.yml above): the registry in its own set and the console's
    # two stores in id_console, each table named with its store's schema, as
    # spock-mesh-peering's spock_mesh_goat_admin_database lists them. The database and
    # its sets are spelled out: the store roles read the names, and they have no
    # spock-mesh-peering defaults to resolve that variable with.
    GOAT_ADMIN_REPL=""
    [ -z "$WRITE_CLASSES" ] || GOAT_ADMIN_REPL='
  - name: goat_admin
    replication_sets: [portal_registry, id_console]
    repsets: "{{ spock_mesh_goat_admin_database.repsets }}"'
    on_laptop "cd ~/goatcore/ops/ansible/group_vars && mkdir -p $JG && for f in ${NET}_hosts/*.yml; do [ \"\${f##*/}\" = vars.yml ] || cp \"\$f\" $JG/; done && sed -i -e '/^spire_trust_domain:/d' -e 's/[A-Z0-9_]*_SPIRE_DB_PASS/${JUP}_SPIRE_DB_PASS/' $JG/*.yml && cat > /tmp/joiner.yml" <<EOF
goatnet_founder: false
join_founder_site: $NET
# Its key service is a standby: the founder's is the one writer of keys/** (GB-487).
grant_keyd_standby: true
site_id: $JSITE
site_id_upper: $JUP
site_dns_zone: $zone
# No obs host of its own: its obs stack runs on the core node, which obs.yml
# builds only for a site mapped to its DNS zone here.
obs_colocated_site_zones:
  $JSITE: $zone
mesh_ip_a: TBD_${JUP}_MESH_IP_A
# The node's own LAN address for the LAN resolver; the router binds the node's mesh
# address, as a site's router does (zenoh-deploy.yml, ADR 0844), where the founder's
# copied override would name the founder's goatlite. goatlite_host stays the founder's
# goatlite (resolver, STUN, registry).
lan_bind_ip: $NODE_ADDR
zenoh_listen_host_override: "{{ mesh_ip_a }}"
has_breakglass_node: false
breakglass_absent_reason: the lab's operator machine sits on the same segment
has_network_jump_node: false
network_jump_absent_reason: the lab has no switch or router of its own
signal_proto: https
auth_audience: netbird-dashboard
netbird_mgmt_trust_certs:
  - "{{ playbook_dir }}/../enrollment/ca/$NET/root-cert.pem"
kratos_secrets_cookie_env: ${UPN}_KRATOS_COOKIE
site_enrollment_dns: netbird.$zone
mesh_enrollment_url: https://netbird.$zone:443
signal_federation_absent_reason: one management node at $JSITE holds every peer that signals through it
participates_in_spock: true
inter_site_spock_topology: explicit
inter_site_spock_peers: [$NET]
ory_spock_enabled: true
spock_mesh_publisher_host: $NODE_ADDR
spock_mesh_databases:
  - name: netbird
    replication_sets: [netbird_mgmt]
    repset:
      name: netbird_mgmt
      tables: "{{ spock_mesh_netbird_mgmt_tables }}"${GOAT_ADMIN_REPL}
# Its data router dials the founder router's mesh address, and the founder's dials it
# back (below), as tutorial 2 has an operator declare both (join-node refuses a joiner
# with none, GB-602).
goat_zenoh_connect_endpoints:
  - "tls/{{ hostvars['mgmt-$NET-01'].mesh_ip_a }}:7447"
EOF
    on_laptop "cd ~/goatcore/ops/ansible/group_vars && python3 - ${NET}_hosts/vars.yml /tmp/joiner.yml $JG/vars.yml" <<'PY'
import re, sys
src, extra, out = sys.argv[1:4]
add = open(extra).read()
keys = set(re.findall(r"^([a-z_][a-z0-9_]*):", add, re.M))
kept, skip = [], False
for line in open(src).read().split("\n"):
    m = re.match(r"^([a-z_][a-z0-9_]*):", line)
    if m:
        skip = m.group(1) in keys
    elif line and not line.startswith((" ", "-", "#")):
        skip = False
    if not skip:
        kept.append(line)
open(out, "w").write("\n".join(kept).rstrip("\n") + "\n\n# The joining site: what it says differently from the founder this was copied from.\n" + add)
PY
    DECLS+=("the site's group_vars: the founder's, with the joining site's own facts (founder, site, the node's own address for its binds, sign-in at the founder's public address, the goatnet's CA for management, signal federation off with its reason)")
    # Its LAN zone: the copied group_vars turn the site's LAN DNS on, and join-node
    # builds it from the site's own ops/dns/<site>/<zone>.hosts (GB-520, GB-584): the
    # founder's names, then every name the site serves at the node's own address, as
    # tutorial 2 has an operator write it. Its identity pages are its own, under
    # oauth2.<site>.<zone>: the site keeps the issuer its group_vars derive from site_id.
    on_laptop "cd ~/goatcore && python3 ops/e2e/vm/joiner-lan-zone.py ops/dns/$NET/$zone.hosts $JSITE $zone $NODE_ADDR ops/dns/$JSITE/$zone.hosts && grep -c ' oauth2.$JSITE.$zone\$' ops/dns/$JSITE/$zone.hosts | grep -qx 1"
    DECLS+=("the site's LAN zone ops/dns/$JSITE/$zone.hosts: the founder's zone file, with the site's own names (mgmt-$JSITE-01.$zone, oauth2.$JSITE.$zone and the rest the goatlite render lists) at $NODE_ADDR")
    # The joining site's own service names, as the founder's line above has them: its
    # acceptance (oidc-dashboard-login-flow) asks them from this laptop, and its Hydra
    # sends a login to auth.<site>.<zone>. The site's own node serves them.
    on_laptop "echo '$NODE_ADDR dashboard.$JSITE.$zone auth.$JSITE.$zone oauth2.$JSITE.$zone portal.$JSITE.$zone mgmt.$JSITE.$zone' | sudo tee -a /etc/hosts >/dev/null"
    # --then goat-processors: the runner publishes on this site's own router, which
    # grants a peer its own namespace by the seed-vendor rule (CN <vendor>-trial-peer
    # writes <vendor>/** and volatile/<vendor>/**). Declared before the core joins, so
    # the router join-node deploys in phase 13 carries the grant from its first render.
    if [ "$THEN" = goat-processors ]; then
      on_laptop "cd ~/goatcore && python3 - ops/ansible/roles/goat-zenoh/defaults/main.yml ops/ansible/group_vars/$JG/vars.yml goat-processors" <<'PY' || STOPPED="the site's router granting goat-processors its namespace"
import re, sys, yaml
defaults, site, vendor = sys.argv[1:4]
have = yaml.safe_load(open(site)) or {}
vendors = list(have.get("zenoh_seed_vendors", yaml.safe_load(open(defaults))["zenoh_seed_vendors"]))
if vendor not in vendors:
    vendors.append(vendor)
text = re.sub(r"(?ms)^zenoh_seed_vendors:.*?(?=^\S|\Z)", "", open(site).read()).rstrip("\n")
open(site, "w").write(text + "\n# The router's seed vendors: the role's, with goat-processors (--then goat-processors).\nzenoh_seed_vendors: [" + ", ".join(vendors) + "]\n")
PY
      DECLS+=("the site's router grants the goat-processors runner its namespace: zenoh_seed_vendors in group_vars/$JG/vars.yml is the goat-zenoh role's list with goat-processors, so CN goat-processors-trial-peer writes goat-processors/** and volatile/goat-processors/**")
    fi
    # Replication with the joining site, which a goatlite does not run: what growth
    # changes in the founder's group_vars first (docs/design/goatlite-growth.md §5).
    # Written after the copy above: a copied file sorts after the site's vars.yml and
    # would name the joining site as its own peer.
    on_laptop "cd ~/goatcore && printf 'participates_in_spock: true\ninter_site_spock_topology: explicit\ninter_site_spock_peers: [$JSITE]\nory_spock_enabled: true\n' >> ops/ansible/group_vars/${NET}_hosts/zz-vm-founder.yml"
    # The founder's router dials the joining site's mesh address, so its router-peer
    # subject admits the joining site's dial (GB-508). Written after the copy above, as
    # the replication lines are; the founder's router takes it once join-node has
    # recorded the site's mesh address (the founder-router-peers step after phase 12).
    on_laptop "cat > ~/goatcore/ops/ansible/group_vars/${NET}_hosts/zz-vm-router-peers.yml" <<EOF
goat_zenoh_connect_endpoints:
  - "tls/{{ hostvars['$NODE'].mesh_ip_a }}:7447"
EOF
    DECLS+=("the two data routers dial each other's mesh address: goat_zenoh_connect_endpoints at $JSITE names hostvars['mgmt-$NET-01'].mesh_ip_a, and at the founder (group_vars/${NET}_hosts/zz-vm-router-peers.yml) hostvars['$NODE'].mesh_ip_a; the founder's router is redeployed after $JSITE's phase 12")
    # The goatnet's hub (ADR 1205 D8, D10): the founder site, named the same in both sites'
    # group_vars, as every site of a goatnet names its hub. Without it ory-narrow-repset
    # leaves goat_hub_site empty and the Kratos store refuses every PLATFORM-ADMIN grant at
    # every site, the founder's own included (ops/postgres/spock/hub-authority/kratos.sql).
    # join-node phase 13 writes goat_hub_site from it at both sites: spock-mesh-wire, on the
    # founder (its mirror) and on the joiner, runs ory-narrow-repset.
    # Each site names itself beside the hub (goatnet_site): the portal store records
    # both, and refuses a run that names a hub and no site (goat-zenoh-portal-store
    # tasks/hub-record.yml; design island-mode-multi-writer.md, schema version 13).
    # Both are Spock node names, as spock-mesh-peering derives them: site_id with - as _.
    # A site with a name needs the goatnet's slot ranges too (goat-zenoh-portal, "Require
    # the goatnet's slot ranges when this host declares its site"): the same list at both
    # sites, keyed by those names, the founder's portal pool split in half.
    HUBN="$(printf '%s' "$NET" | tr '-' '_')"; JN="$(printf '%s' "$JSITE" | tr '-' '_')"
    on_laptop "cd ~/goatcore/ops/ansible/group_vars && pool=\$(sed -n 's/^portal_slot_pool_size: *//p' ${NET}_hosts/vars.yml | tail -1) && [ -n \"\$pool\" ] && half=\$((pool / 2)) && ranges=\"$HUBN:0-\$((half - 1)),$JN:\$half-\$((pool - 1))\" && for p in ${NET}_hosts:$HUBN $JG:$JN; do g=\${p%%:*}; f=\$g/zz-vm-hub.yml; grep -qs '^goatnet_hub_site:' \$f || printf 'goatnet_hub_site: $HUBN\n' >> \$f; grep -qs '^goatnet_site:' \$f || printf 'goatnet_site: %s\n' \${p#*:} >> \$f; grep -qs '^goatnet_slot_ranges:' \$f || printf 'goatnet_slot_ranges: \"%s\"\n' \$ranges >> \$f; done"
    DECLS+=("the goatnet's hub, the founder site $HUBN, and each site's own name: goatnet_hub_site, goatnet_site and the goatnet's slot ranges (goatnet_slot_ranges, the founder's portal pool split in half) in group_vars/${NET}_hosts and group_vars/$JG (zz-vm-hub.yml), which ory-narrow-repset writes into goat_hub_site at each site (ADR 1205 D8, D10)")
    # --write-classes: one island_write_classes for every host of the goatnet. The
    # admin-write guard reads the list from every host of the inventory, the obs
    # and network-jump hosts too, and refuses a play whose hosts carry different
    # lists, so it goes in group_vars/all.yml, which every one of them reads: that
    # file's one island_write_classes line is rewritten. Never a group_vars/all/
    # directory: with one present, Ansible does not read all.yml at all.
    if [ -n "$WRITE_CLASSES" ]; then
      on_laptop "cd ~/goatcore/ops/ansible/group_vars && grep -q '^island_write_classes:' all.yml && sed 's/^island_write_classes:.*/island_write_classes: [$WRITE_CLASSES]/' all.yml > all.yml.next && mv all.yml.next all.yml"
      DECLS+=("island_write_classes: [$WRITE_CLASSES] in group_vars/all.yml (its one island_write_classes line), read by every host of the goatnet: the goatnet opens those write classes, so join-node builds the joining site's admin surfaces; the gate G3 record decides whether each may open (GB-475)")
      # The joining site declares its onboard runner, which the founder's copied
      # group_vars leave off (its role's default), in a file of its own. The founder's
      # own runner is declared after its console, below (founder-onboard-runner). The runner needs a goat on its host: host-goat,
      # before join-node, installs the laptop's.
      on_laptop "cd ~/goatcore/ops/ansible/group_vars && printf 'onboard_runner_enabled: true\n' > $JG/zz-vm-admin-surfaces.yml"
      DECLS+=("onboard_runner_enabled: true at $JSITE (group_vars/$JG/zz-vm-admin-surfaces.yml): the joining site declares its onboard runner, which join-node builds with a write class open")
    fi
    # The joining site and the founder recognise each other's SPIRE trust domains by
    # federation (ADR 1164 D2; join-node refuses without it, GB-467): each publishes
    # its bundle endpoint on its mesh address and takes the other's bundle from the
    # other's server. Files of their own, after spire.yml, which sets federation off.
    on_laptop "cd ~/goatcore/ops/ansible/group_vars && printf 'spire_federation_enabled: true\nspire_federation_publish_bundle_endpoint: true\nspire_federation_bundle_host_bind: \"{{ mesh_ip_a }}\"\nspire_federates_with:\n  - trust_domain: $NET.$zone\n    endpoint_spiffe_id: \"spiffe://$NET.$zone/spire/server\"\n    bundle_endpoint_url: \"https://{{ hostvars[%s].mesh_ip_a }}:8444\"\n    bootstrap_from: mgmt-$NET-01\n' \"'mgmt-$NET-01'\" > $JG/zz-vm-spire-federation.yml && printf 'spire_federation_enabled: true\nspire_federation_publish_bundle_endpoint: true\nspire_federation_bundle_host_bind: \"{{ mesh_ip_a }}\"\nspire_federates_with:\n  - trust_domain: $JSITE.$zone\n    endpoint_spiffe_id: \"spiffe://$JSITE.$zone/spire/server\"\n    bundle_endpoint_url: \"https://{{ hostvars[%s].mesh_ip_a }}:8444\"\n    bootstrap_from: $NODE\n' \"'$NODE'\" > ${NET}_hosts/zz-vm-spire-federation.yml"
    DECLS+=("SPIRE federation between the two sites in each site's group_vars (ADR 1164 D2)")
    on_laptop "cd ~/goatcore && cat >> ops/ansible/group_vars/${NET}_hosts/zz-vm-founder.yml" <<EOF
spock_mesh_databases:
  - name: netbird
    replication_sets: [netbird_mgmt]
    repset:
      name: netbird_mgmt
      tables: "{{ spock_mesh_netbird_mgmt_tables }}"${GOAT_ADMIN_REPL}
EOF
    [ -z "$WRITE_CLASSES" ] || DECLS+=("goat_admin replicates between $NET and $JSITE: spock_mesh_databases at both sites names it, the registry in set portal_registry and the console's two stores in set id_console (spock-mesh-peering's spock_mesh_goat_admin_database), so the hub's slot ranges reach $JSITE's registry and its portal starts")
    DECLS+=("the founder's replication with the joining site (goatlite-growth.md section 5): participates_in_spock, an explicit topology naming $JSITE, ory_spock_enabled, and the NetBird tables in the netbird_mgmt replication set (spock_mesh_databases, ADR 1084 D1), on both sites")
    DECLS+=("the joining site's Spock publisher host, its own address $NODE_ADDR (spock_mesh_publisher_host): its signal_uri names the founder")
    # The joining site's group is a member of the goatnet in the goatlite's pin
    # sidecar: the end-state model then reads its services as the goatnet's (a
    # service the goatlite declares absent is absent here too), and goatbuilder
    # and the acceptance values (ops/validation/generate-values.py) read its deploy
    # ledgers under the goatnet's environment. The pins' members are the source
    # (docs/tutorials/01-new-goatnet.md, the goatnet's entries), under both presets:
    # grow leaves the goatnet's row where the render wrote it, and neither reads the
    # goatnet's groups in a full preset's goatbuilder.yaml (gb_yaml above).
    on_laptop "cd ~/goatcore && sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $JG/}}' ops/pins/lite-pins.yaml && grep -qx '      - $JG' ops/pins/lite-pins.yaml"
    DECLS+=("the joining site's group, $JG, a member of the goatnet $NET in ops/pins/lite-pins.yaml")
    # The joining site's ACL assertions: its group_vars are the founder's, so it declares
    # assay_probe_enabled, and phase 1 refuses a site with the probe on until
    # netbird_acl_tests holds assertions for it (docs/tutorials/01-new-goatnet.md, the
    # goatnet's ACL rules and assertions). Written as the render writes the founder's:
    # goatlite-render.py's acl_tests_block in its acl-tests block; a rerun changes nothing.
    on_laptop "cd ~/goatcore && python3 - $JSITE" <<'PY' || STOPPED="the joining site's ACL assertions"
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("goatlite_render", "ops/scripts/goatlite-render.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
site = sys.argv[1]
intents = r.REPO / "ops/warrant/rule-intents/netbird-acl.yaml"
r.ensure_acl_tests_key(intents, r.Report(), False)
r.marker_block(intents, site, r.acl_tests_block({"name": site}), r.Report(), False,
               tag="acl-tests", insert_after=r"^netbird_acl_tests:\s*$")
PY
    DECLS+=("the joining site's ACL assertions: netbird_acl_tests.$JSITE in ops/warrant/rule-intents/netbird-acl.yaml, from goatlite-render.py's acl_tests_block, as the render writes the founder's")
    # The founder's management host and the joining site's reach each other (ADR 1131:
    # a management host is INFRA, and INFRA reaches INFRA; ADR 1114): the rule growth
    # declares in the founder's rule intents, applied by standup phase 12 again,
    # before the node enrols.
    on_laptop "cd ~/goatcore && python3 - ops/warrant/rule-intents/netbird-acl.yaml $NET && python3 ops/warrant/generate.py" <<'PY'
import sys
path, net = sys.argv[1:3]
lines = open(path).read().split("\n")
# The block that takes effect: the last one for this goatnet in the matrix section
# (the render appends its own block after any the checkout already has).
end = lines.index("netbird_acl_tests:") if "netbird_acl_tests:" in lines else len(lines)
start = max(i for i in range(end) if lines[i] == f"  {net}:")
at = next(i for i in range(start + 1, end) if lines[i] == "    rules:")
rule = [
    "      - name: \"infra ↔ infra (management hosts, ADRs 1131 and 1114)\"",
    "        description: \"A goatnet's management hosts reach each other on any port: Spock, the routers, mesh DNS.\"",
    "        sources: [INFRA]",
    "        destinations: [INFRA]",
    "        protocol: all",
    "        action: accept",
    "        bidirectional: true",
    "",
]
if not any("infra ↔ infra" in l for l in lines[start:]):
    lines[at + 1:at + 1] = rule
open(path, "w").write("\n".join(lines))
PY
    step founder-acl-growth "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the founder's ACL with INFRA reaching INFRA"
    DECLS+=("the founder's rule intents: INFRA reaches INFRA on any port (ADRs 1131, 1114), regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    # Written after the joining site's copy, as the replication keys are: a copied
    # isitup_services would make the joining site a second writer of the goatnet's zone.
    # The goatnet's mesh DNS zone, which the joining site serves a replica of: a goatlite
    # has a LAN zone only. The founder declares its services, and the generator makes it.
    on_laptop "cd ~/goatcore && printf 'isitup_services:\n  - {name: dashboard, fqdn: dashboard.$NET.$zone}\n  - {name: portal, fqdn: portal.$NET.$zone}\n' >> ops/ansible/group_vars/${NET}_hosts/zz-vm-founder.yml && python3 ops/dns/generate-mesh-hosts.py --init $NET"
    DECLS+=("the goatnet's mesh DNS zone: two services in the founder's isitup_services, then ops/dns/generate-mesh-hosts.py --init $NET")
    # The goatnet's CA signs the joining site's leaves: the founder's manifest, for this site.
    on_laptop "cd ~/goatcore && sed -e 's/^site_id: $NET\([[:space:]]\|\$\)/site_id: $JSITE\1/' -e 's|^out_dir: \(.*\)/$NET-leaves|out_dir: \1/$JSITE-leaves|' -e 's/urn:goat:$NET:/urn:goat:$JSITE:/g' -e 's/\\.$NET\\.$zone/.$JSITE.$zone/g' ops/enrollment/manifests/$NET-certs.yaml > ops/enrollment/manifests/$JSITE-certs.yaml"
    DECLS+=("the site's certificate manifest: the founder's, under the goatnet's CA")
  else
  on_laptop "cd ~/goatcore && sed -i '/^mgmt-$NET-01 /a $NODE ansible_host=$NODE_ADDR ansible_user=ubuntu site_name=$NET-b router_role=B signal_uri=netbird.$zone:443' ops/ansible/inventory/mgmt-hosts.ini"
  gb_yaml <<EOF
schema: goatbuilder/v1
repo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}
components:
  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}
environments:
  - {name: $NET, converger: push-ansible}
promotion:
  path:
    - {name: $NET, kind: rung, environment: $NET}
deploy: {ssh_user: ubuntu}
EOF
  fi
  # The site's names, which a machine of the site has from its LAN: the zone resolves
  # on the box. The goatnet's root is not put in any system store: the NetBird client
  # gets it from mesh-enroll-host.yml, for that client alone.
  for h in $HOSTS; do
    if [ -n "$REAL" ] && [ "$h" = "$REAL_N" ]; then
      # lan0 is goat-lab-link's tap, not netplan's: resolved takes its names directly, and
      # again each time the unit starts.
      on_real "sudo mkdir -p /etc/systemd/system/goat-lab-link.service.d && printf '[Service]\nExecStartPost=/bin/sh -c \"sleep 2; resolvectl dns lan0 10.88.0.2; resolvectl domain lan0 ~$zone\"\n' | sudo tee /etc/systemd/system/goat-lab-link.service.d/dns.conf >/dev/null && sudo systemctl daemon-reload && sudo resolvectl dns lan0 10.88.0.2 && sudo resolvectl domain lan0 '~$zone'"
      continue
    fi
    on_laptop "ssh ubuntu@10.88.0.$h 'sudo mkdir -p /etc/systemd/network/10-netplan-lan.network.d && printf \"[Network]\nDNS=10.88.0.2\nDomains=~$zone\n\" | sudo tee /etc/systemd/network/10-netplan-lan.network.d/dns.conf >/dev/null && sudo networkctl reload'"
  done
  # The operator machine joins the goatnet's mesh as the founder's admin peer, which is
  # what join-node's default transport (--via mesh) assumes it is: from phase 12 on,
  # join-node reaches the node at its mesh address.
  # Its group exists once standup phase 12 has run, so only with the phase 11 stand-in.
  if [ -z "$STOPPED" ] && [ "$ANSWER11" = 1 ]; then
    scp "${SSH_O[@]}" -q -i "$WORK/laptop-key" -P "$PORT" "$HERE/laptop-mesh-enrol.sh" lab@127.0.0.1:/tmp/ || die "copying the laptop's mesh enrolment"
    step laptop-mesh "bash /tmp/laptop-mesh-enrol.sh $NET $zone $NB_VERSION" || STOPPED="the laptop joining the mesh"
    DECLS+=("the operator machine (the laptop) on the goatnet's mesh as the founder's admin peer: NetBird $NB_VERSION from its verified release, the goatnet's root for that client alone, a single-use key with $UPN-PLATFORM-ADMIN (ops/e2e/vm/laptop-mesh-enrol.sh)")
  fi
  # With the phase 11 stand-in the founder stands up whole, and standup phase 12 enrols
  # the site's own hosts and puts the founder's peer in the site's INFRA group
  # (netbird-infra-peers.yml), whose groups join-node phase 10 mints the node's key with.
  # Without it the founder stops at phase 10, so the run does both: the founder's
  # enrolment play, and a group with no policy written to the database.
  if [ -z "$STOPPED" ] && [ "$ANSWER11" = 0 ]; then
    step founder-enrol "env -C ops/ansible GOAT_AWS_MODE=none ../scripts/with-aws default -- ansible-playbook -i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini mesh-enroll-host.yml -e target=${NET}_hosts -l mgmt-$NET-01 -e mesh_ips_out=/tmp/founder-mesh-ips.json" || STOPPED="the founder's own enrolment"
    [ -n "$STOPPED" ] || on_laptop "ssh ubuntu@10.88.0.2 'sudo docker exec -i postgres-a psql -v ON_ERROR_STOP=1 -q -U postgres -d netbird'" <<'SQL' || STOPPED="the stand-in group"
INSERT INTO groups (id, account_id, name, issued) SELECT 'vm-founder-infra', id, 'VM-FOUNDER-INFRA', 'api' FROM accounts;
INSERT INTO group_peers (account_id, group_id, peer_id) SELECT account_id, 'vm-founder-infra', id FROM peers;
-- NetBird 0.78+ reads groups.public_id as a non-null string and backfills it only
-- when management starts with migrations on; fill it where the column exists.
DO $pid$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid = pg_catalog.to_regclass('public.groups')
             AND attname = 'public_id' AND NOT attisdropped) THEN
    UPDATE public.groups SET public_id = substr(md5(random()::text || clock_timestamp()::text || id), 1, 20)
      WHERE public_id IS NULL OR public_id = '';
  END IF;
END $pid$;
SQL
    STAND_INS+=("the group of the founder's peer, which standup phase 12 makes: one group with no policy, written to the database")
  fi
  # join-node reads the founder's owner from the environment, where standup reads
  # goatlite.yaml's admin: a person declares it.
  LAST=12; [ "$ANSWER11" = 0 ] || LAST=15
  REACH="--address $NODE_ADDR"
  if [ "$CLASS" = phone ] && [ -z "$STOPPED" ]; then
    # LAB STAND-IN for the phone's USB debug bridge: an adb on the laptop that answers
    # what ops/scripts/phone-node-ssh.sh asks (the device, the VM's address on the
    # phone's VM link, and a connection to its port 22) with the stand-in VM's.
    on_laptop "sudo tee /usr/local/bin/adb >/dev/null && sudo chmod 755 /usr/local/bin/adb" <<EOF || STOPPED="the debug bridge stand-in"
#!/bin/sh
# LAB STAND-IN (ops/e2e/vm/founder.sh --class phone): the phone's debug bridge.
case "\$*" in
  get-state) echo device ;;
  "shell -n ip neigh show dev avf_tap_fixed") echo "$NODE_ADDR dev avf_tap_fixed lladdr $(mac "$NODE_N" 2) REACHABLE" ;;
  "shell nc $NODE_ADDR 22") exec nc $NODE_ADDR 22 ;;
  *) echo "adb stand-in: not answered: \$*" >&2; exit 1 ;;
esac
EOF
    STAND_INS+=("the phone: a Debian 13 cloud VM ($DEB_FILE, sha512 ${DEB_SHA512:0:16}...) for its Linux VM, and /usr/local/bin/adb on the laptop for its USB debug bridge, answering get-state, the VM's address and a connection to its port 22 with the VM's")
    NOT_RUN+=("join-node phase 2: preparing the phone's Linux VM over the debug bridge (Debian's kernel with its boot settings, the integrity checks) is the phone's own; gate rows H7 and H8 measure it on hardware")
    REACH="--via usb"
  fi
  # --write-classes: the identity console at both sites, before the join, for the rows
  # that measure it (I3, I4, I5). A goatlite leaves it off; admin-console-declare.py
  # turns it on in a file of each site's own and lifts the goatlite's absent pin.
  # `goatbuilder pins` renders its image and the goatnet's CA signs the intent again
  # (GB-383); secrets init generates the values the declaration names; the founder's
  # NetBird mints the enrollment watcher's identity, which the joining site shares.
  # The console is deployed at the hub here; at the joining site join-node phase 13
  # builds it, with its OAuth2 client (id-console-<site_id>) written at the hub.
  if [ -z "$STOPPED" ] && [ -n "$WRITE_CLASSES" ] && [ -n "$JSITE" ]; then
    on_laptop "cd ~/goatcore && python3 ops/e2e/vm/admin-console-declare.py $NET ${NET}_hosts $NET && python3 ops/e2e/vm/admin-console-declare.py $NET $JG $JSITE $NET" || STOPPED="declaring the identity console at $NET and $JSITE"
    [ -n "$STOPPED" ] || sign_intent_script ac-sign-intent.py || STOPPED="the intent signer for $NET"
    [ -n "$STOPPED" ] || step console-pins "goatbuilder -v --offline pins --yes && python3 ~/ac-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^id_admin_console_image: ops/ansible/group_vars/${NET}_hosts/pins.yml" || STOPPED="the pins and the signed intent with the identity console"
    [ -n "$STOPPED" ] || step console-secrets "goatbuilder -v --offline secrets init --env $NET && goatbuilder -v --offline secrets init --env $JSITE" || STOPPED="the identity console's secrets"
    [ -n "$STOPPED" ] || step console-enrollwatch "python3 ops/scripts/netbird-service-identities.py $NET --group ${NET}_hosts --mint --only console-enrollwatch" || STOPPED="the console's NetBird service identity"
    [ -n "$STOPPED" ] || step console-hub "goatbuilder -v --offline --yes deploy --env $NET --component id-admin-console --group ${NET}_hosts --ack vm-admin-console" || STOPPED="the identity console at $NET"
    DECLS+=("the identity console at $NET and $JSITE (group_vars/<site>_hosts/zz-vm-console.yml, ops/e2e/vm/admin-console-declare.py): on, its sign-in proxy on, its store postgres, each secret read from the deployer's environment by the name secrets init generates; the goatlite's absent pin for it removed from lite-pins.yaml, the pins rendered and the intent signed again; the enrollment watcher's NetBird identity minted at $NET; deployed at $NET; at $JSITE, join-node phase 13 builds it with its client at the hub")
  fi
  # The onboard runner bind-mounts its host's goat and requires one at least its
  # role's minimum there. A goatnet serves goat from goat-get or pins a release; the
  # harness runs offline and serves none, so the laptop installs its own (built from
  # this checkout by its provisioning) on the joining site's node, and checks it runs.
  if [ -z "$STOPPED" ] && [ -n "$WRITE_CLASSES" ] && [ -n "$JSITE" ]; then
    step host-goat "test -x \$HOME/.local/bin/goat && ssh -o BatchMode=yes -o ConnectTimeout=10 $(host_user $NODE_N)@$NODE_ADDR \"sudo tee /usr/local/bin/goat >/dev/null && sudo chmod 0755 /usr/local/bin/goat\" < \$HOME/.local/bin/goat && ssh -n -o BatchMode=yes -o ConnectTimeout=10 $(host_user $NODE_N)@$NODE_ADDR \"/usr/local/bin/goat --version\"" || STOPPED="installing the laptop's goat on $NODE"
    STAND_INS+=("the served goat at $JSITE, which the onboard runner bind-mounts: a goatnet serves it from goat-get or pins a release; the laptop installs its own goat (~/.local/bin/goat, built from this checkout) at /usr/local/bin/goat on $NODE, offline")
  fi
  # The founding site goes live with its onboard runner too: the drill admits a person at
  # each site, and an approval at the founder is minted by the founder's runner. The role
  # keeps the runner down until onboard_runner_enabled is set (its go-live gate, SAFETY in
  # roles/onboard-runner/defaults/main.yml); the founder's copied group_vars leave it unset.
  # As an operator going live: the laptop's goat on the founder's core (the runner
  # bind-mounts it), the flag in a file of the founder's own, then standup phase 12 again,
  # whose onboard-runner row deploys it. After the founder's console (console-hub above).
  if [ -z "$STOPPED" ] && [ -n "$WRITE_CLASSES" ] && [ -n "$JSITE" ]; then
    step founder-host-goat "test -x \$HOME/.local/bin/goat && ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@10.88.0.2 \"sudo tee /usr/local/bin/goat >/dev/null && sudo chmod 0755 /usr/local/bin/goat\" < \$HOME/.local/bin/goat && ssh -n -o BatchMode=yes -o ConnectTimeout=10 ubuntu@10.88.0.2 \"/usr/local/bin/goat --version\"" || STOPPED="installing the laptop's goat on mgmt-$NET-01"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible/group_vars && printf 'onboard_runner_enabled: true\n' > ${NET}_hosts/zz-vm-admin-surfaces.yml" || STOPPED="declaring the founder's onboard runner"
    [ -n "$STOPPED" ] || step founder-onboard-runner "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the founder's onboard runner (standup phase 12)"
    DECLS+=("onboard_runner_enabled: true at $NET (group_vars/${NET}_hosts/zz-vm-admin-surfaces.yml), then standup phase 12 again: the founding site goes live with its onboard runner, which mints the approvals made at its console")
    STAND_INS+=("the served goat at $NET, which its onboard runner bind-mounts: the laptop installs its own goat at /usr/local/bin/goat on mgmt-$NET-01, offline")
  fi
  [ -n "$STOPPED" ] || for n in $(seq 1 "$LAST"); do
    [ "$CLASS:$n" != phone:2 ] || continue
    # Before a joining site's acceptance: a goat context for each site, its own pointed at its router (tutorial 2, checkpoint 2).
    if [ "$n" = 15 ] && [ -n "$JSITE" ] && [ "$NODE_SITE" = "$JSITE" ]; then step goat-contexts "bash ops/e2e/vm/joiner-goat-contexts.sh $NET $JSITE" || { STOPPED="the goat contexts for $NET and $JSITE"; break; }; fi
    step "join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NODE_SITE --node $NODE --class $CLASS $REACH --from $n --to $n" || { [ "$n" -lt 13 ] || node_diag "join-$n"; STOPPED="join-node phase $n"; break; }
    # The site's mesh address is recorded now: the founder's router takes its entry for it.
    if [ "$n" = 12 ] && [ -n "$JSITE" ]; then
      step founder-router-peers "ops/scripts/with-secrets env -C ops/ansible GOAT_AWS_MODE=none ../scripts/with-aws default -- ansible-playbook -i inventory/mgmt-hosts.ini zenoh-deploy.yml -e target=${NET}_hosts -l mgmt-$NET-01" || { STOPPED="the founder's router dialling $JSITE's"; break; }
    fi
  done
  [ -n "$STOPPED" ] || [ "$ANSWER11" = 0 ] || step doctor-target "goatbuilder -v --offline doctor --target $CLASS --site $NODE_SITE --node $NODE --all --live" || STOPPED="doctor --target $CLASS"
  # --then obs: an observability machine joins the site once its core has, declared as a
  # person adds one to an existing site: the site says it has one, its group (not a child
  # of [mgmt_hosts], as obs-host-bootstrap.yml requires) with its inventory line, and what
  # it scrapes: the core's exporter, which join-node binds to the core's mesh address only,
  # reached INFRA to INFRA as the founder's growth ACL declares. The address is the one
  # phase 12 wrote in the mesh inventory.
  if [ -z "$STOPPED" ] && [ "$THEN" = obs ]; then
    OBS="$JSITE-obs-1"; OG="$(printf '%s' "$JSITE" | tr '-' '_')_obs_hosts"
    CORE_MESH="$(on_laptop "awk -v h=$NODE '\$1 == h { for (i = 2; i <= NF; i++) if (\$i ~ /^ansible_host=/) { sub(/^ansible_host=/, \"\", \$i); print \$i; exit } }' ~/goatcore/ops/ansible/inventory/mgmt-hosts-mesh.ini" 2>/dev/null)"
    case "$CORE_MESH" in *[!0-9.]*|"") STOPPED="the core's mesh address in the mesh inventory (got '$CORE_MESH')" ;; esac
    # The site now has the obs class too (goatbuilder.yaml; join-node refuses a class its
    # site does not declare, GB-247), added only here so the core's phases read the site
    # as they did.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}\)}}\$/\1, obs: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}, obs: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the obs class at $JSITE"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '\n[$OG]\n$OBS ansible_host=$OBS_ADDR ansible_user=ubuntu\n' >> inventory/mgmt-hosts.ini && printf 'has_obs_host: true\n' > group_vars/$JG/zz-vm-obs.yml && mkdir -p group_vars/$OG && cat > group_vars/$OG/vars.yml" <<EOF || STOPPED="declaring the obs machine"
obs_scrape_targets:
  - {name: $NODE, addr: "$CORE_MESH:9100", job: node}
# The machine's disk, as the goatlite declares its own: no LUKS volume (the lab's
# cloud image is not encrypted) and Docker's data where the image keeps it. The
# config preflight requires both in an obs group (row 27).
luks_volumes_mgmt_host: []
docker_engine_data_root: "/var/lib/docker"
# The site's facts this machine's own plays read, which an obs group does not take
# from the site's core group (it is not a child of it): which site it is, the
# founder whose CA it enrols against, the zone, where it enrols and the client it
# enrols with (the values the harness declares for the site above).
site_id: $JSITE
join_founder_site: $NET
site_dns_zone: $zone
site_enrollment_dns: netbird.$zone
mesh_enrollment_url: "https://netbird.$zone:443"
netbird_version: "$NB_VERSION"
# The name of its LUKS passphrase variable, which mgmt-host-luks.yml otherwise builds
# from router_role, a management host's line fact an obs machine does not have. With
# no LUKS volume above it is never looked up.
luks_passphrase_envvar: ${JUP}_OBS_LUKS_PASS
# The lab's machine has one disk and no NVMe, so its storage is the obs-host role's
# emmc tier: the data on the root filesystem with a size ceiling on Prometheus's
# store, and no mount at /opt/docker-data required.
obs_storage_tier: emmc
prometheus_retention_size: "4GB"
obs_data_root: "/var/lib/goat-observability"
# The role's rule list names mesh-liveness.yml, which this tree does not carry; the
# lab has no mesh-health meter for it to read, so the machine declares it excluded.
obs_rule_files_exclude: [mesh-liveness.yml]
# Where its Alertmanager sends the always-firing Watchdog: the dead-man watcher on
# the founder's machine, a different site from this one, so the heartbeat leaves the
# site (deadman-receiver-is-off-site). The lab's placement: a goatnet puts its watcher
# on its relay-health box (standup phase 12), which the lab does not have. The token
# is the run's own, read from the environment, never written here.
deadman_webhook_url: "http://10.88.0.2:9099/{{ inventory_hostname }}"
deadman_webhook_token: "{{ lookup('env', 'DEADMAN_WATCH_TOKEN') }}"
EOF
    # The site runs the obs stack it now has: Prometheus, Alertmanager and Grafana are
    # on at the site, so phase 15 grades the observability rows (prometheus-scrape-
    # targets-up and the rest) instead of reading them N/A as services the site turned off.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf 'prometheus_enabled: true\nalertmanager_enabled: true\ngrafana_enabled: true\n' >> group_vars/$JG/zz-vm-obs.yml" || STOPPED="turning on the site's obs services"
    # The dead-man watcher: the founder's machine, declared off this site, judging the
    # obs machine by name, deployed by the play the core type runs for it, before the obs
    # machine's phase 13 points its Alertmanager there. The token is a per-run random
    # value, copied to the laptop with mode 600 and read there by each command; the
    # record never holds it (finish masks it as well).
    if [ -z "$STOPPED" ]; then
      ( umask 077; head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$WORK/deadman-token" )
      on_laptop "umask 077 && cat > ~/.vm-deadman-token" < "$WORK/deadman-token" || STOPPED="the dead-man token on the laptop"
    fi
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf 'deadman_watch_enabled: true\ndeadman_watch_off_site: true\ndeadman_watch_expected_sources: [$OBS]\n' > group_vars/${NET}_hosts/zz-vm-deadman.yml" || STOPPED="declaring the dead-man watcher"
    [ -n "$STOPPED" ] || step deadman-watch "env DEADMAN_WATCH_TOKEN=\$(cat ~/.vm-deadman-token) env -C ops/ansible GOAT_AWS_MODE=none ../scripts/with-aws default -- ansible-playbook -i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini deadman-watch-deploy.yml -e target=${NET}_hosts" || STOPPED="the dead-man watcher on the founder's machine"
    DECLS+=("Prometheus, Alertmanager and Grafana on at $JSITE (prometheus_enabled, alertmanager_enabled, grafana_enabled), so phase 15 grades the observability rows")
    DECLS+=("the dead-man watcher for $JSITE's obs machine on the founder's machine mgmt-$NET-01, a different site (deadman_watch_enabled, deadman_watch_off_site, deadman_watch_expected_sources [$OBS] for ${NET}_hosts; deadman-watch-deploy.yml), with $OBS's deadman_webhook_url at http://10.88.0.2:9099/$OBS and a per-run token: the lab's placement, where a goatnet uses its relay-health box (standup phase 12); it pages nobody, as no paging key is set")
    DECLS+=("the obs machine $OBS: the obs class at $JSITE in goatbuilder.yaml, has_obs_host for $JSITE, its line in [$OG] (not a child of [mgmt_hosts]), and group_vars/$OG with obs_scrape_targets naming $NODE at its mesh address $CORE_MESH:9100 (its exporter is bound there by join-node), no LUKS volume and Docker data at /var/lib/docker, as $ORIGIN declares its own, and the site facts its plays read (site_id, join_founder_site, site_dns_zone, site_enrollment_dns, mesh_enrollment_url, netbird_version, luks_passphrase_envvar; the emmc storage tier)")
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "obs-join-$n" "env OWNER_EMAIL=admin@example.org DEADMAN_WATCH_TOKEN=\$(cat ~/.vm-deadman-token) goatbuilder -v --offline --yes join-node $NET$MODEARG --site $JSITE --node $OBS --class obs --address $OBS_ADDR --from $n --to $n" || { STOPPED="join-node --class obs phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step obs-doctor-target "goatbuilder -v --offline doctor --target obs --site $JSITE --node $OBS --all --live" || STOPPED="doctor --target obs"
    # The dead-man token reached no log: neither the record nor the laptop's run state holds it.
    if [ -s "$WORK/deadman-token" ]; then
      # grep exits 1 when no file holds the token, the passing case; under pipefail and
      # set -e that would end the run here, so each grep's no-match is taken as an answer.
      dmhits="$( { grep -rlF -f "$WORK/deadman-token" "$RECORD" 2>/dev/null || true; on_laptop "grep -rlF -f ~/.vm-deadman-token ~/.goat/state 2>/dev/null || true" 2>/dev/null; } | wc -l | tr -d ' ')"
      python3 -c 'import json,sys; print(json.dumps({"step": "deadman-token-in-no-log", "ok": sys.argv[1] == "0", "files_holding_the_token": sys.argv[1]}))' "$dmhits" >> "$STEPS"
      if [ "$dmhits" = 0 ]; then echo "PASS deadman-token-in-no-log"; else echo "FAIL deadman-token-in-no-log: $dmhits file(s)"; FAILS=$((FAILS + 1)); [ -n "$STOPPED" ] || STOPPED="the dead-man token is in $dmhits file(s)"; fi
    fi
  fi
  # --then breakglass: a break-glass machine joins the founder's site, declared as a person
  # adds one (ADR 1183): the site says it has one, the class at the site, the machine's
  # line in the type's inventory with its out-of-band interface. Its NetBird group is the
  # BREAKGLASS tier the goatlite's ACL carries; join-node refuses it otherwise (GB-431).
  if [ -z "$STOPPED" ] && [ "$THEN" = breakglass ]; then
    BGG="$(printf '%s' "$NET" | tr '-' '_')_breakglass_hosts"
    BG_OOB_SAYS="QEMU's user network on 198.51.100.0/24 standing in for a bearer with its own way out"
    [ -z "$REAL" ] || BG_OOB_SAYS="the real machine's second interface, as the person named it in FOUNDER_OOB_INTERFACE"
    on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, breakglass: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, breakglass: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the breakglass class at $NET"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '[$BGG]\n$BG ansible_host=$BG_ADDR ansible_user=$BG_USER\n' > inventory/$NET-breakglass-nodes.ini && sed -i 's/^has_breakglass_node: false\$/has_breakglass_node: true/' group_vars/${NET}_hosts/vars.yml && grep -qx 'has_breakglass_node: true' group_vars/${NET}_hosts/vars.yml && mkdir -p group_vars/$BGG && printf 'site_id: $NET\nplatform_family: $BG_FAMILY\nbreakglass_oob_interface: $BG_OOB\nnetbird_version: \"$NB_VERSION\"\n' > group_vars/$BGG/vars.yml" || STOPPED="declaring the break-glass machine"
    DECLS+=("the break-glass machine $BG: the breakglass class at $NET in goatbuilder.yaml, has_breakglass_node: true for $NET in its vars.yml, where $ORIGIN declares false and where the acceptance values are read, its line in inventory/$NET-breakglass-nodes.ini under [$BGG], and group_vars/$BGG with its site (site_id, which mesh-enroll-host.yml reads to give the NetBird client the goatnet's root), the NetBird client the run pins ($NB_VERSION, which the host baseline installs only where the machine's group declares it), its out-of-band interface $BG_OOB ($BG_OOB_SAYS) and the $BG_FAMILY family")
    [ -n "$REAL" ] || STAND_INS+=("the break-glass machine's out-of-band bearer: QEMU's user network on its second interface, DHCP at route metric 2000; no separate overlay VPN rides it (ADR 1114 section 4's interim bad-day path is not installed in the lab)")
    [ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk "$BGG"; else lab_disk_unencrypted "$BGG"; fi || STOPPED="declaring $BGG's disk"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "bg-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $BG --class breakglass --address $BG_ADDR --from $n --to $n" || { STOPPED="join-node --class breakglass phase $n"; break; }
    done
    # breakglass requires an encrypted root and doctor --target reads the checkout, so on
    # the lab's unencrypted VM it refuses on that one check (as types/breakglass.sh
    # expects); the step passes when that is the only check it refuses.
    [ -n "$STOPPED" ] || step bg-doctor-target "goatbuilder -v --offline doctor --target breakglass --site $NET --node $BG --all > /tmp/bg-doctor.txt 2>&1; cat /tmp/bg-doctor.txt; [ \"\$(grep -c ^FAIL /tmp/bg-doctor.txt)\" = 1 ] && grep -q \"^FAIL  *encryption  *UNKNOWN\" /tmp/bg-doctor.txt" || STOPPED="doctor --target breakglass"
    BG_ROOT_SAYS="the lab VM has no encrypted root"
    [ -z "$REAL" ] || BG_ROOT_SAYS="the real machine's disk is left as it is and not measured (GB-481)"
    [ -n "$STOPPED" ] || NOT_RUN+=("doctor --target breakglass's encryption check: $BG_ROOT_SAYS, so it reads UNKNOWN and is the one check doctor refuses; a builder-made board is the check")
  fi
  # --then network-jump: a network-gear jump box joins the founder's site, declared as a
  # person adds one (ADR 1183): the site says it has one, the class at the site, the
  # machine's line in the type's inventory at its LAN address (where join-node finishes it,
  # GB-432), and its connector image. Its play and role come from goatstuff at the commit
  # the jump box's VM type pins, as an assembled tree has them, and it runs goatstuff's
  # published connector, pinned by its index digest, against goatstuff's console stub
  # (ADR 1299 decision 5), both as the VM type pins them.
  if [ -z "$STOPPED" ] && [ "$THEN" = network-jump ]; then
    NJG="$(printf '%s' "$NET" | tr '-' '_')_network_jump_hosts"
    GS_REF="$(sed -n 's/^GOATSTUFF_REF=//p' "$HERE/types/network-jump.sh")"
    GS_IMAGE="$(sed -n 's/^CONNECTOR_IMAGE="\(.*\)"$/\1/p' "$HERE/types/network-jump.sh")"
    NJ_STUB_IMAGE="$(sed -n 's/^STUB_IMAGE="\(.*\)"$/\1/p' "$HERE/types/network-jump.sh")"
    NJ_STUB="$(sed -n 's/^STUB=//p' "$HERE/types/network-jump.sh")"
    case "$GS_REF:$GS_IMAGE:$NJ_STUB_IMAGE:$NJ_STUB" in [0-9a-f]*:*@sha256:*:*@sha256:*:?*) ;; *) STOPPED="the pins of types/network-jump.sh (got '$GS_REF', '$GS_IMAGE', '$NJ_STUB_IMAGE', '$NJ_STUB')" ;; esac
    # The stub takes any SPIFFE IDs; these are in the trust domain phase 13's SPIRE agent
    # derives from the group's site_id and site_dns_zone.
    NJ_CONSOLE_ID="spiffe://$NET.$zone/herd/console"; NJ_CONNECTOR_ID="spiffe://$NET.$zone/herd/connector/$NET"
    # Each image's digest is the registry's own for its tag, read from its API, never only
    # the typed pin.
    for GS_PIN in "$GS_IMAGE" "$NJ_STUB_IMAGE"; do
      [ -n "$STOPPED" ] || GS_READ="$(registry_digest "${GS_PIN%@*}")" || GS_READ=""
      [ -n "$STOPPED" ] || [ "$GS_READ" = "${GS_PIN##*@}" ] || STOPPED="an image's digest: types/network-jump.sh pins ${GS_PIN##*@}, and the registry answers '${GS_READ}' for ${GS_PIN%@*}"
    done
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, network-jump: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, network-jump: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the network-jump class at $NET"
    [ -n "$STOPPED" ] || on_laptop "set -e; d=\$(mktemp -d); git init -q \$d; git -C \$d fetch -q --depth 1 https://github.com/usareur-af/goatstuff $GS_REF; git -C \$d -c advice.detachedHead=false checkout -q FETCH_HEAD; [ \"\$(git -C \$d rev-parse HEAD)\" = $GS_REF ]; cp \$d/ops/ansible/herd-connector-deploy.yml ~/goatcore/ops/ansible/; cp -R \$d/ops/ansible/roles/herd-connector ~/goatcore/ops/ansible/roles/; rm -rf \$d" || STOPPED="goatstuff's herd-connector play at $GS_REF"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '[$NJG]\n$NJ ansible_host=$NJ_ADDR ansible_user=$NJ_USER\n' > inventory/$NET-network-jump.ini && printf 'has_network_jump_node: true\n' >> group_vars/${NET}_hosts/zz-vm-founder.yml && mkdir -p group_vars/$NJG && printf 'site_id: $NET\nsite_dns_zone: $zone\nplatform_family: $NJ_FAMILY\nnetbird_version: \"$NB_VERSION\"\nherd_connector_enabled: true\nherd_connector_site: $NET\nherd_connector_console_ws_url: wss://$NJ_STUB:8443/ws/gear-connector\nherd_connector_console_spiffe_id: $NJ_CONSOLE_ID\nherd_connector_spiffe_id: $NJ_CONNECTOR_ID\n' > group_vars/$NJG/vars.yml" || STOPPED="declaring the network-jump machine"
    DECLS+=("the network-jump machine $NJ: the network-jump class at $NET in goatbuilder.yaml, has_network_jump_node for $NET, its line in inventory/$NET-network-jump.ini under [$NJG] at its LAN address $NJ_ADDR, and group_vars/$NJG with its site (site_id, which mesh-enroll-host.yml reads to give the NetBird client the goatnet's root), its zone (site_dns_zone, which phase 13's SPIRE agent reads with site_id for its trust domain), the NetBird client the run pins ($NB_VERSION), the $NJ_FAMILY family and the connector's values but its image, which is the pin table's (below): the stub's address as the console's, the console's SPIFFE ID and its own")
    STAND_INS+=("the herd console and an SSH device for the network-jump machine's connector ($GS_IMAGE): goatstuff's console stub ($NJ_STUB_IMAGE) on the connector's container network, which writes the test SPIFFE material, the device's host key and known_hosts and the connector's SSH key on the machine before phase 13, where none are there; goatstuff's play and role at $GS_REF brought into the tree")
    # Phase 13's SPIRE agent play reads the goatnet's SPIRE images (spire_server_image,
    # spire_agent_image), which goatbuilder pins writes only into a member group's
    # pins.yml. So the jump group joins the goatnet's members in the goatlite's pin
    # sidecar, as the other legs' groups do; pins renders its pins.yml and the
    # goatnet's intent, and the goatnet's CA signs that intent again (GB-383).
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { sed -n '/^  $NET:\$/,/^# END goatlite $NET\$/p' ops/pins/lite-pins.yaml | grep -qx '      - $NJG' || sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $NJG/}}' ops/pins/lite-pins.yaml; } && sed -n '/^  $NET:\$/,/^# END goatlite $NET\$/p' ops/pins/lite-pins.yaml | grep -qx '      - $NJG'" || STOPPED="making $NJG a member of $NET"
    # A member group's vars.yml may not pin a governed variable: `goatbuilder pins` refuses
    # herd_connector_image there, since vars.yml sorts after the generated pins.yml. The
    # connector image is the group's deviation of herd-connector in the pin sidecar instead,
    # naming what the goatnet resolves it to without it (over:, ADR 1256; GB-358).
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && python3 ops/e2e/vm/lite-pins-member-deviation.py herd-connector $NJG '$GS_IMAGE' 'VM harness network-jump leg: the herd-connector image goatstuff publishes (ADR 1299).'" || STOPPED="the connector image as $NJG's deviation of herd-connector in lite-pins.yaml"
    [ -n "$STOPPED" ] || sign_intent_script nj-sign-intent.py || STOPPED="the intent signer for $NET"
    [ -n "$STOPPED" ] || step nj-pins "goatbuilder -v --offline pins --yes && python3 ~/nj-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^spire_server_image: ops/ansible/group_vars/$NJG/pins.yml && grep -q ^spire_agent_image: ops/ansible/group_vars/$NJG/pins.yml && grep -q ^herd_connector_image: ops/ansible/group_vars/$NJG/pins.yml" || STOPPED="the pins and the signed intent with $NJG"
    DECLS+=("the network-jump machine's group $NJG a member of the goatnet $NET in lite-pins.yaml, the connector image as its deviation of herd-connector there, its pins.yml (spire_server_image, spire_agent_image, herd_connector_image) and the goatnet's intent rendered by goatbuilder pins, and the intent signed again with the goatnet's CA")
    [ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk "$NJG"; else lab_disk_unencrypted "$NJG"; fi || STOPPED="declaring $NJG's disk"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      if [ "$n" = 13 ]; then
        host_step nj-stub-material nj_stub_material || { STOPPED="the console stub's material on $NJ"; break; }
      fi
      step "nj-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $NJ --class network-jump --address $NJ_ADDR --from $n --to $n" || { STOPPED="join-node --class network-jump phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step nj-doctor-target "goatbuilder -v --offline doctor --target network-jump --site $NET --node $NJ --all" || STOPPED="doctor --target network-jump"
    # After phase 15's rows have read the machine's listeners: the stub publishes no port.
    [ -n "$STOPPED" ] || host_step nj-console-stub nj_console_stub || STOPPED="the connector's session through the console stub"
    [ -n "$STOPPED" ] || host_step nj-host-key-mismatch-caught nj_host_key_mismatch || STOPPED="the connector refusing a device's undeclared host key"
  fi
  # --then simple-boundary: a simple boundary joins the founder's site, declared as a person
  # adds one: the class at the site, the machine's line under its type's group, the group's
  # simple_bn (the private overlay's declaration, here notional) with the profiles file it
  # names, and the class in the goatlite's ACL, which carries none: the SIMPLE-BOUNDARY group
  # in its taxonomy and PLATFORM-ADMIN reaching it on SSH, one way, which join-node requires
  # before it mints the key (GB-431) and uses to finish the machine in phases 11 to 14.
  if [ -z "$STOPPED" ] && [ "$THEN" = simple-boundary ]; then
    SBG="$(printf '%s' "$NET" | tr '-' '_')_simple_boundary_hosts"
    SB_ENV="env OWNER_EMAIL=admin@example.org ${UPN}_SBN_RECEIVER=127.0.0.1:47001"
    on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, simple-boundary: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, simple-boundary: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the simple-boundary class at $NET"
    [ -n "$STOPPED" ] || class_acl SIMPLE-BOUNDARY "A simple boundary (ADR 1253, ADR 1275 2a): reached by the administrator on SSH only." || STOPPED="the SIMPLE-BOUNDARY class in the goatlite's ACL"
    [ -n "$STOPPED" ] || step sb-acl "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatlite's ACL with the SIMPLE-BOUNDARY class"
    DECLS+=("the SIMPLE-BOUNDARY class in the goatlite's ACL: the group in its taxonomy (ops/ansible/netbird_acl_taxonomy.yml) and the rule PLATFORM-ADMIN to SIMPLE-BOUNDARY on tcp 22, one way, in its rule intents, regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && mkdir -p ops/goatbuilder/overlay/simple-bn && printf '%s\n' '{\"radar-a\": {\"base\": \"hemispheric-cuas\", \"title\": \"Radar A (notional)\", \"sic\": 11, \"src_port\": 40011},' ' \"radar-b\": {\"base\": \"surveillance-3d\", \"title\": \"Radar B (notional)\", \"sic\": 12, \"src_port\": 40012}}' > ops/goatbuilder/overlay/simple-bn/profiles.json && printf '\n[$SBG]\n$SB ansible_host=$SB_ADDR ansible_user=ubuntu\n' >> ops/ansible/inventory/mgmt-hosts.ini && mkdir -p ops/ansible/group_vars/$SBG && cat > ops/ansible/group_vars/$SBG/vars.yml" <<EOF || STOPPED="declaring the simple boundary"
site_id: $NET
platform_family: host-class
netbird_version: "$NB_VERSION"
simple_bn:
  node: $SB
  crossing: {kind: simple-bn, mode: plain}
  receiver: {label: vm-receiver, dest_env: ${UPN}_SBN_RECEIVER, transport: udp}
  encryption: {stage: 0}
  feeds: [radar-a, radar-b]
  profiles: ops/goatbuilder/overlay/simple-bn/profiles.json
  sac: 7
  input: notional
EOF
    DECLS+=("the simple boundary $SB: the simple-boundary class at $NET in goatbuilder.yaml, its line under [$SBG] in inventory/mgmt-hosts.ini, and group_vars/$SBG with its site (site_id), the NetBird client the run pins ($NB_VERSION), the host-class family and its simple_bn: two notional feeds at encryption stage 0, the profiles file it names (ops/goatbuilder/overlay/simple-bn/profiles.json) and the receiver's address in ${UPN}_SBN_RECEIVER, as the secrets store would export it")
    STAND_INS+=("the simple boundary's partner receiver: a UDP listener on the machine itself at 127.0.0.1:47001 that counts the ASTERIX blocks it gets by category and source port, started before join-node phase 13")
    [ -n "$STOPPED" ] || lab_disk_unencrypted "$SBG" || STOPPED="declaring $SBG's disk as the lab's, not encrypted"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      if [ "$n" = 13 ]; then
        on_laptop "ssh -o BatchMode=yes ubuntu@$SB_ADDR 'sudo sh -eu'" <<'RECV' || { STOPPED="the partner receiver stand-in on $SB"; break; }
cat > /usr/local/bin/vm-receiver <<'R'
import collections, json, os, socket, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 47001)); s.settimeout(1)
seen = collections.Counter(); end = time.time() + 7200
while time.time() < end:
    try:
        b, a = s.recvfrom(65535)
    except socket.timeout:
        continue
    seen["cat%03d from %d" % (b[0], a[1])] += 1
    json.dump(seen, open("/run/vm-receiver.json.tmp", "w")); os.replace("/run/vm-receiver.json.tmp", "/run/vm-receiver.json")
R
cat > /usr/local/bin/vm-receiver-check <<'R'
import json, sys
seen = json.load(open("/run/vm-receiver.json"))
print(json.dumps(seen, sort_keys=True))
want = ["cat%03d from %d" % (c, p) for p in (40011, 40012) for c in (34, 48)]
missing = [w for w in want if not seen.get(w)]
print("every feed reached the receiver" if not missing else "missing: %s" % ", ".join(missing))
sys.exit(1 if missing else 0)
R
systemctl is-active -q vm-receiver || systemd-run --unit vm-receiver /usr/bin/python3 /usr/local/bin/vm-receiver
RECV
      fi
      step "sb-join-$n" "$SB_ENV goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $SB --class simple-boundary --address $SB_ADDR --from $n --to $n" || { STOPPED="join-node --class simple-boundary phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step sb-doctor-target "$SB_ENV goatbuilder -v --offline doctor --target simple-boundary --site $NET --node $SB --all" || STOPPED="doctor --target simple-boundary"
    [ -n "$STOPPED" ] || step sb-receiver "ssh -o BatchMode=yes ubuntu@$SB_ADDR sudo python3 /usr/local/bin/vm-receiver-check" || STOPPED="the feeds at the partner receiver"
  fi
  # --then vendor-gateway (gate J19): a vendor gateway joins the founder's site, declared
  # as a person adds one: the class at the site, the machine's line under its type's
  # group, the group's vendor_bridges (the goatnet's configuration of each bridge, which
  # the bridge's play refuses to go without: GB-469), and the class in the goatlite's ACL,
  # which carries none: the VENDOR-GATEWAY group in its taxonomy and PLATFORM-ADMIN
  # reaching it on SSH, one way, which join-node requires before it mints the key
  # (GB-431). Phase 13 installs a release component only on a member group of a goatnet
  # that lists and pins it, so the group joins the goatnet's members, the goatnet lists
  # vendor-bridge-picogrid-ecn, and the pins and the goatnet's intent are rendered and
  # the intent signed again, as the goatlite render signs it.
  if [ -z "$STOPPED" ] && [ "$THEN" = vendor-gateway ]; then
    VGG="$(printf '%s' "$NET" | tr '-' '_')_vendor_gateway_hosts"
    on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, vendor-gateway: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, vendor-gateway: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the vendor-gateway class at $NET"
    [ -n "$STOPPED" ] || class_acl VENDOR-GATEWAY "A vendor gateway (ADR 1255, ADR 1275 2f): reached by the administrator on SSH only." || STOPPED="the VENDOR-GATEWAY class in the goatlite's ACL"
    [ -n "$STOPPED" ] || step vg-acl "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatlite's ACL with the VENDOR-GATEWAY class"
    DECLS+=("the VENDOR-GATEWAY class in the goatlite's ACL: the group in its taxonomy (ops/ansible/netbird_acl_taxonomy.yml) and the rule PLATFORM-ADMIN to VENDOR-GATEWAY on tcp 22, one way, in its rule intents, regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    # The fabric the bridge reads: a router on the goatlite's box, on the LAN, at the
    # image the vendor-gateway VM type runs (ops/e2e/vm/types/vendor-gateway.sh).
    [ -n "$STOPPED" ] || step vg-router "ssh -o BatchMode=yes ubuntu@10.88.0.2 sudo docker run -d --name vm-vendor-gateway-zenoh -p 10.88.0.2:17447:7447 eclipse/zenoh@sha256:157965d71e0bfd0a044d76a985ff0e5c306ad3968929168fb9678cd2a7fec23f" || STOPPED="the fabric router stand-in on the goatlite's box"
    STAND_INS+=("the goatnet's fabric router for the vendor gateway: eclipse/zenoh at a pinned digest in a container on the goatlite's box, plain TCP on the LAN at 10.88.0.2:17447, where the bridge is a client; the CoT destination: a UDP listener on the machine at 127.0.0.1:6969, bound by the track check")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && printf '\n[$VGG]\n$VG ansible_host=$VG_ADDR ansible_user=ubuntu\n' >> ops/ansible/inventory/mgmt-hosts.ini && mkdir -p ops/ansible/group_vars/$VGG && cat > ops/ansible/group_vars/$VGG/vars.yml" <<EOF || STOPPED="declaring the vendor gateway"
site_id: $NET
platform_family: host-class
netbird_version: "$NB_VERSION"
vendor_bridges:
  picogrid-ecn:
    gateway:
      mappings: [/opt/vendor-bridges/picogrid-ecn/current/share/mappings]
      destinations:
        - {name: cot-local, adapter: cot, transport: udp, address: "127.0.0.1:6969"}
    fabric: '{ mode: "client", connect: { endpoints: ["tcp/10.88.0.2:17447"] } }'
    keys: [$NET/tracks/wx/**]
EOF
    DECLS+=("the vendor gateway $VG: the vendor-gateway class at $NET in goatbuilder.yaml, its line under [$VGG] in inventory/mgmt-hosts.ini, and group_vars/$VGG with its site (site_id), the NetBird client the run pins ($NB_VERSION), the host-class family and vendor_bridges.picogrid-ecn: a CoT destination on the machine, the fabric router stand-in as its Zenoh client endpoint and the key expression $NET/tracks/wx/**")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '    opt_in: \[vendor-bridge-picogrid-ecn\]' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/a\    opt_in: [vendor-bridge-picogrid-ecn]' ops/pins/lite-pins.yaml; } && grep -qx '    opt_in: \[vendor-bridge-picogrid-ecn\]' ops/pins/lite-pins.yaml" || STOPPED="listing vendor-bridge-picogrid-ecn for $NET"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '      - $VGG' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $VGG/}}' ops/pins/lite-pins.yaml; } && grep -qx '      - $VGG' ops/pins/lite-pins.yaml" || STOPPED="making $VGG a member of $NET"
    [ -n "$STOPPED" ] || on_laptop "cat > ~/vg-sign-intent.py" <<'PY' || STOPPED="the intent signer for $NET"
# The goatnet's intent, signed again with the goatnet's CA, by the goatlite render's own step.
import importlib.util, json, sys
net = sys.argv[1]
spec = importlib.util.spec_from_file_location("goatlite_render", "ops/scripts/goatlite-render.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
FACTS = __import__("pathlib").Path.home() / "vm-founder-facts.yaml"  # goatlite.yaml, kept: a full founder's grow removes it
f = m.facts(m.load_config(FACTS, net))
f["ca_id"] = json.loads((m.REPO / "ops/consistency/intent" / f["name_us"] / "intent.json").read_text())["ca_id"]
rep = m.Report()
m.sign_intent(f, rep)
for row in rep.rows:
    print(*row)
PY
    [ -n "$STOPPED" ] || step vg-pins "goatbuilder -v --offline pins --yes && python3 ~/vg-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^vendor_bridge_picogrid_ecn_release: ops/ansible/group_vars/$VGG/pins.yml" || STOPPED="the pins and the signed intent with $VGG"
    DECLS+=("vendor-bridge-picogrid-ecn listed under the goatnet's opt_in in lite-pins.yaml, the vendor gateway's group $VGG a member of the goatnet $NET there, its pins.yml (vendor_bridge_picogrid_ecn_release) and the goatnet's intent rendered by goatbuilder pins, and the intent signed again with the goatnet's CA by the goatlite render's own signing step")
    [ -n "$STOPPED" ] || lab_disk_unencrypted "$VGG" || STOPPED="declaring $VGG's disk as the lab's, not encrypted"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "vg-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $VG --class vendor-gateway --address $VG_ADDR --from $n --to $n" || { STOPPED="join-node --class vendor-gateway phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step vg-doctor-target "goatbuilder -v --offline doctor --target vendor-gateway --site $NET --node $VG --all" || STOPPED="doctor --target vendor-gateway"
    # What phase 13 installed, read on the machine: the version current names, the pin
    # the archive came from, and the service.
    vg_running() {
      on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$VG_ADDR 'set -e; readlink -f /opt/vendor-bridges/picogrid-ecn/current; cat \"\$(dirname \"\$(readlink -e /opt/goat/releases/vendor-bridge-picogrid-ecn/current)\")/.ref\"; echo; systemctl is-active vendor-bridges-picogrid-ecn.service'" > "$R/vg-running.txt" 2>&1
      cat "$R/vg-running.txt"
      grep -qx '/opt/vendor-bridges/picogrid-ecn/0.1.1' "$R/vg-running.txt" && grep -q '^USAREUR-AF/vendor-bridges@picogrid-ecn-v0.1.1@sha256:' "$R/vg-running.txt" && grep -qx active "$R/vg-running.txt"
    }
    # One weather-station position record, published under the goatnet's own name (the
    # key expression its group declares) on the fabric by a client of the
    # same router (the archive's own Zenoh library, as the bridge's user, writing no
    # bytecode), and the CoT event the bridge sends for it.
    vg_track() {
      on_laptop "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$VG_ADDR 'sudo -u vendor-bridges /usr/bin/python3 -I -B - /opt/vendor-bridges/picogrid-ecn/current/lib tcp/10.88.0.2:17447 6969 $NET'" <<'PY'
import json, socket, sys, time
sys.path.insert(0, "%s/%d.%d" % (sys.argv[1], *sys.version_info[:2]))  # lib/<X.Y>, this Python's
import zenoh
listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
listener.bind(("127.0.0.1", int(sys.argv[3])))
listener.settimeout(5)
conf = zenoh.Config()
conf.insert_json5("mode", '"client"')
conf.insert_json5("connect/endpoints", json.dumps([sys.argv[2]]))
session = zenoh.open(conf)
for _ in range(12):
    now = time.time()
    record = {"subsystem": "WX", "message_type": "Position", "dictionary": "weather-station",
              "timestamp": {"secs_since_epoch": int(now), "nanos_since_epoch": 0},
              "message": {"station_id": "WS-7", "latitude": -40.5, "longitude": -30.25, "altitude": 0.0}}
    session.put(sys.argv[4] + "/tracks/wx/WS-7", json.dumps(record))
    try:
        event, _ = listener.recvfrom(65535)
    except socket.timeout:
        continue
    print(event.decode())
    break
else:
    print("no CoT event in 60 s")
session.close()
PY
    }
    vg_track_seen() { vg_track > "$R/vg-track.txt" 2>&1; cat "$R/vg-track.txt"; grep -q "uid=\"WS-7\"" "$R/vg-track.txt" && grep -q "<point lat=\"-40.5\" lon=\"-30.25\"" "$R/vg-track.txt"; }
    [ -n "$STOPPED" ] || host_step vg-running vg_running || STOPPED="the bridge running at its pinned release"
    [ -n "$STOPPED" ] || host_step vg-track vg_track_seen || STOPPED="a fabric record reaching the bridge's CoT destination"
  fi
  # --then goat-processors (gate J11): a goat-processors machine joins the site once its
  # core has. Its type's NetBird group is FUSION (ADR 1275 2d), and join-node mints its
  # key only where the goatnet's taxonomy has FUSION and its rule intents let
  # PLATFORM-ADMIN and INFRA reach FUSION on SSH (GB-431). A goatlite declares neither, so the
  # harness grows both as a person would, and standup phase 12 applies them again.
  # Then the machine is declared: the class at its site, its own group, the site facts
  # its plays read, and the runner's release component listed for the goatnet. The
  # runner publishes on its site's own router: its leaf from the site's manifest, the
  # router's name in the goatnet's LAN zone, and (declared with the site, before its
  # core joins) the router's grant of the runner's namespace.
  if [ -z "$STOPPED" ] && [ "$THEN" = goat-processors ]; then
    GP="$JSITE-goat-processors-1"; GPG="$(printf '%s' "$JSITE" | tr '-' '_')_goat_processors_hosts"
    on_laptop "cd ~/goatcore && python3 - ops/ansible/netbird_acl_taxonomy.yml ops/warrant/rule-intents/netbird-acl.yaml $NET && python3 ops/warrant/generate.py" <<'PY' || STOPPED="the goatnet's ACL with FUSION"
import sys
taxonomy, intents, net = sys.argv[1:4]
def block(lines, end):
    # The block that takes effect: the last one for this goatnet before `end`.
    return max(i for i in range(end) if lines[i] == f"  {net}:")
t = open(taxonomy).read().split("\n")
start = block(t, len(t))
at = next(i for i in range(start + 1, len(t)) if t[i] == "    groups:")
if not any(l == "    - suffix: FUSION" for l in t[start:]):
    t[at + 1:at + 1] = [
        "    - suffix: FUSION",
        "      description: \"A goat-processors machine (ADR 1275 2d): publishes derived data; reached by the administrator on SSH.\"",
    ]
open(taxonomy, "w").write("\n".join(t))
r = open(intents).read().split("\n")
end = r.index("netbird_acl_tests:") if "netbird_acl_tests:" in r else len(r)
start = block(r, end)
at = next(i for i in range(start + 1, end) if r[i] == "    rules:")
if not any("admin → fusion" in l for l in r[start:]):
    r[at + 1:at + 1] = [
        "      - name: \"admin → fusion (SSH, ADR 1275 2d)\"",
        "        description: \"The administrator reaches a goat-processors machine on SSH, as join-node and a person need.\"",
        "        sources: [PLATFORM-ADMIN]",
        "        destinations: [FUSION]",
        "        protocol: tcp",
        "        port_set: shell",
        "        action: accept",
        "        bidirectional: false",
        "",
    ]
if not any("infra → fusion" in l for l in r[start:]):
    r[at + 1:at + 1] = [
        "      - name: \"infra → fusion (SSH, ADR 1275 2d)\"",
        "        description: \"The site's management hosts reach a goat-processors machine on SSH, as infra → all reaches every peer.\"",
        "        sources: [INFRA]",
        "        destinations: [FUSION]",
        "        protocol: tcp",
        "        port_set: shell",
        "        action: accept",
        "        bidirectional: false",
        "",
    ]
open(intents, "w").write("\n".join(r))
PY
    [ -n "$STOPPED" ] || step founder-acl-fusion "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatnet's ACL with FUSION"
    DECLS+=("the goatnet's ACL: the FUSION group in its taxonomy and PLATFORM-ADMIN and INFRA reaching FUSION on tcp 22, not bidirectional (ADR 1275 2d), regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}\)}}\$/\1, goat-processors: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}, goat-processors: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the goat-processors class at $JSITE"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '    opt_in: \[goat-processors-runner\]' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/a\    opt_in: [goat-processors-runner]' ops/pins/lite-pins.yaml; } && grep -qx '    opt_in: \[goat-processors-runner\]' ops/pins/lite-pins.yaml" || STOPPED="listing goat-processors-runner for $NET"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '\n[$GPG]\n$GP ansible_host=$OBS_ADDR ansible_user=ubuntu\n' >> inventory/mgmt-hosts.ini && mkdir -p group_vars/$GPG && cat > group_vars/$GPG/vars.yml" <<EOF || STOPPED="declaring the goat-processors machine"
platform_family: host-class
# The site's facts this machine's own plays read, which its group does not take from
# the site's core group (it is not a child of it).
site_id: $JSITE
join_founder_site: $NET
site_dns_zone: $zone
site_enrollment_dns: netbird.$zone
mesh_enrollment_url: "https://netbird.$zone:443"
netbird_version: "$NB_VERSION"
# The runner's whole configuration (GB-395: goatcore holds no default). It is a
# client of its site's own router, by the name in that router's certificate, over
# TLS with the goatnet's CA and its own leaf; it publishes under the namespace the
# router grants its certificate's name (zenoh_seed_vendors at $JSITE). The deploy
# play's health step refuses a doctor fail, and the runner's doctor fails a fabric
# output connected to no router.
goat_processors_runner_config:
  name: $GP
  site: $JSITE
  tick_ms: 500
  fabric:
    mode: client
    connect: ["tls/zenoh.$JSITE.$zone:7447"]
    tls:
      root_ca: /etc/goat-processors/tls/ca.pem
      certificate: /etc/goat-processors/tls/runner.pem
      private_key: /etc/goat-processors/tls/runner.key
  inputs:
    udp:
      - listen: 127.0.0.1:7600
  pipeline:
    - {function: correlate, pack: correlate-assign-time}
    - {function: quality, pack: quality-feed}
  outputs:
    fabric: {peer: goat-processors}
  api: {audit_max_mb: 64, audit_keep: 9}
# The files the deploy play writes to /etc/goat-processors/tls: the goatnet's CA and
# the runner's leaf, minted from $JSITE's manifest by mint-site-certs.sh.
goat_processors_runner_tls:
  ca: "{{ lookup('file', playbook_dir ~ '/../enrollment/ca/$NET/root-cert.pem') }}"
  certificate: "{{ lookup('file', 'goat-processors-cert.pem' | goat_leaf('$JSITE')) }}"
  private_key: "{{ lookup('file', 'goat-processors-key.pem' | goat_leaf('$JSITE')) }}"
EOF
    DECLS+=("the goat-processors machine $GP: the class at $JSITE in goatbuilder.yaml, goat-processors-runner listed under the goatnet's opt_in in lite-pins.yaml, its line in [$GPG], and group_vars/$GPG with platform_family host-class, the site facts its plays read, and the runner's configuration: a fabric client of tls/zenoh.$JSITE.$zone:7447 with the goatnet's CA and its own leaf (goat_processors_runner_tls), publishing as peer goat-processors, with the correlate and quality packs")
    # The runner's leaf: a row in the site's manifest, minted from the goatnet's CA as
    # join-node mints the site's other leaves. Its name is the one the router grants.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && python3 - ops/enrollment/manifests/$JSITE-certs.yaml $JSITE" <<'PY' || STOPPED="the runner's leaf in $JSITE's manifest"
import sys, yaml
path, site = sys.argv[1:3]
if "name: goat-processors\n" not in open(path).read():
    with open(path, "a") as f:
        f.write("  - name: goat-processors\n    cn: goat-processors-trial-peer\n    sans: [goat-processors-trial-peer]\n"
                f"    uri_sans: [\"urn:goat:{site}:infra:goat-processors\"]\n")
leaves = [l["name"] for l in yaml.safe_load(open(path))["leaves"]]
assert leaves.count("goat-processors") == 1, leaves
PY
    [ -n "$STOPPED" ] || step gp-leaf "bash ops/scripts/mint-site-certs.sh $JSITE --only goat-processors && openssl x509 -in \$HOME/.goat/state/$JSITE-leaves/goat-processors-cert.pem -noout -subject -nameopt RFC2253 | grep -F CN=goat-processors-trial-peer" || STOPPED="minting the runner's leaf"
    # Its router's name: the certificate join-node minted for $JSITE's router names
    # zenoh.$JSITE.$zone, and the runner checks that name. The goatnet's LAN zone gains
    # it at the router's address, and standup phase 10 serves the zone again.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && f=ops/dns/$NET/$zone.hosts && { grep -q ' zenoh.$JSITE.$zone\$' \$f || printf '%s    zenoh.%s.%s\n' $NODE_ADDR $JSITE $zone >> \$f; } && grep -c ' zenoh.$JSITE.$zone\$' \$f | grep -qx 1" || STOPPED="the router's name in the goatnet's LAN zone"
    [ -n "$STOPPED" ] || step gp-router-name "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 10 --to 10 --ack vm-founder --yes" || STOPPED="standup phase 10 serving the router's name"
    DECLS+=("the runner's leaf goat-processors (CN goat-processors-trial-peer, URI SAN urn:goat:$JSITE:infra:goat-processors) in ops/enrollment/manifests/$JSITE-certs.yaml, minted by mint-site-certs.sh --only goat-processors; and zenoh.$JSITE.$zone at $NODE_ADDR in ops/dns/$NET/$zone.hosts, served by standup phase 10 again")
    # Phase 13 installs a release component only on a member group of the goatnet that
    # pins it, so the machine's group joins the goatnet's members in the goatlite's pin
    # sidecar, as the joining site's core group does. `goatbuilder pins` then renders the
    # group's pins.yml (the runner's pin with it) and the goatnet's intent, and the
    # goatnet's CA signs that intent again, as the goatlite render signs it: phase 3 and
    # phase 13 run deploy, which verifies it (GB-383).
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '      - $GPG' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $GPG/}}' ops/pins/lite-pins.yaml; } && grep -qx '      - $GPG' ops/pins/lite-pins.yaml" || STOPPED="making $GPG a member of $NET"
    [ -n "$STOPPED" ] || sign_intent_script gp-sign-intent.py || STOPPED="the intent signer for $NET"
    [ -n "$STOPPED" ] || step gp-pins "goatbuilder -v --offline pins --yes && python3 ~/gp-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^goat_processors_runner_release: ops/ansible/group_vars/$GPG/pins.yml" || STOPPED="the pins and the signed intent with $GPG"
    DECLS+=("the goat-processors machine's group $GPG a member of the goatnet $NET in lite-pins.yaml, its pins.yml (goat_processors_runner_release) and the goatnet's intent rendered by goatbuilder pins, and the intent signed again with the goatnet's CA by the goatlite render's own signing step")
    [ -n "$STOPPED" ] || lab_disk_unencrypted "$GPG" || STOPPED="declaring $GPG's disk as the lab's, not encrypted"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "gp-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $JSITE --node $GP --class goat-processors --address $OBS_ADDR --from $n --to $n" || { STOPPED="join-node --class goat-processors phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step gp-doctor-target "goatbuilder -v --offline doctor --target goat-processors --site $JSITE --node $GP --all --live" || STOPPED="doctor --target goat-processors"
    [ -n "$STOPPED" ] || step gp-running "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$OBS_ADDR systemctl is-active goat-processors && ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@$OBS_ADDR goat-processors version | grep -F $GP_VERSION" || STOPPED="the runner running at $GP_VERSION"
    [ -n "$STOPPED" ] || host_step gp-conformance-vectors gp_vectors_same || STOPPED="the runner's conformance vectors"
    [ -n "$STOPPED" ] || host_step gp-conformance-replay gp_replay || STOPPED="the runner's replay of its conformance vectors"
    [ -n "$STOPPED" ] || host_step gp-fabric gp_fabric_read || STOPPED="the runner on $JSITE's own fabric"
  fi
  # --then federation-boundary: a federation boundary joins the founder's site, declared as
  # a person adds one: the class at the site, the machine's line under its type's group,
  # the class in the goatlite's ACL (the PEERING-EDGE group and PLATFORM-ADMIN reaching it
  # on SSH, one way: GB-431), and the site's membership declaration placing the machine's
  # peer in PEERING-EDGE alone (exact:), which phase 10 waits for (GB-456): its key
  # carries no group (ADR 1219; ADR 1275 Decision 4). The declaration's converger runs
  # on a timer on a governed goatnet's management host (warrant-membership.yml); a
  # goatlite runs none, so the laptop runs the same `goat warrant apply` every 15 s
  # (from ~/.local/bin, where the laptop's provisioning installs goat: this shell is
  # not a login shell, so its PATH does not have it)
  # while phase 10 runs, bounded to one change (any other change refuses the whole run).
  if [ -z "$STOPPED" ] && [ "$THEN" = federation-boundary ]; then
    FBG="$(printf '%s' "$NET" | tr '-' '_')_federation_boundary_hosts"
    MEMB="ops/warrant/membership/$NET"
    on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, federation-boundary: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, federation-boundary: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the federation-boundary class at $NET"
    [ -n "$STOPPED" ] || class_acl PEERING-EDGE "A federation edge router (ADR 1219): placed by the membership declaration; reached by the administrator on SSH only." || STOPPED="the PEERING-EDGE class in the goatlite's ACL"
    [ -n "$STOPPED" ] || step fb-acl "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatlite's ACL with the PEERING-EDGE class"
    DECLS+=("the PEERING-EDGE class in the goatlite's ACL: the group in its taxonomy (ops/ansible/netbird_acl_taxonomy.yml) and the rule PLATFORM-ADMIN to PEERING-EDGE on tcp 22, one way, in its rule intents, regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && printf '\n[$FBG]\n$FB ansible_host=$FB_ADDR ansible_user=$FB_USER\n' >> ops/ansible/inventory/mgmt-hosts.ini && mkdir -p ops/ansible/group_vars/$FBG && printf 'site_id: $NET\nplatform_family: $FB_FAMILY\nnetbird_version: \"$NB_VERSION\"\n' > ops/ansible/group_vars/$FBG/vars.yml && mkdir -p $MEMB && printf 'version: 1\nscope: $NET\nconverge: enforce\n' > $MEMB/_scope.yaml && printf 'version: 1\nscope: $NET\ngenerated_from: \"\"\nidentity_hashes: {}\npeople: {}\n' > $MEMB/_baseline.generated.yaml && printf 'version: 1\nentries:\n  - peer: $FB\n    exact: [$UPN-PEERING-EDGE]\n    owner: admin@example.org\n    reason: the federation boundary of $NET, placed in PEERING-EDGE alone (ADR 1219)\n' > $MEMB/substrate.yaml" || STOPPED="declaring the federation boundary"
    DECLS+=("the federation boundary $FB: the federation-boundary class at $NET in goatbuilder.yaml, its line under [$FBG] in inventory/mgmt-hosts.ini, group_vars/$FBG with its site (site_id), the NetBird client the run pins ($NB_VERSION) and the $FB_FAMILY family, and the site's membership declaration $MEMB (converge: enforce; no person baseline; one entry: $FB exact [$UPN-PEERING-EDGE])")
    STAND_INS+=("the membership declaration's converger, which a governed goatnet runs on its management host on a timer (warrant-membership.yml): the laptop runs the same goat warrant apply --mode enforce --max-changes 1 every 15 s while join-node phase 10 runs, in a goat context $NET that names the goatnet's root as its CA (ca-roots.pem), and the stored token under the declared posture; its log is fb-converger.log")
    [ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk "$FBG"; else lab_disk_unencrypted "$FBG"; fi || STOPPED="declaring $FBG's disk"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      if [ "$n" = 10 ]; then
        on_laptop "cd ~/goatcore && mkdir -p ~/.goat/contexts/$NET && cp ops/enrollment/ca/$NET/root-cert.pem ~/.goat/contexts/$NET/ca-roots.pem && rm -f /tmp/fb-converger.stop && : > /tmp/fb-converger.log && (nohup sh -c 'export PATH=\$HOME/.local/bin:\$PATH; while [ ! -e /tmp/fb-converger.stop ]; do python3 ops/secrets/posture.py exec -- env GOAT_CONTEXT=$NET goat warrant apply --membership --scope $NET --file $MEMB --acl-declaration ops/ansible --mode enforce --max-changes 1 --mgmt-url https://netbird.$zone --state-dir /tmp/fb-warrant-state >> /tmp/fb-converger.log 2>&1; echo \"-- \$(date -u +%H:%M:%SZ) exit \$?\" >> /tmp/fb-converger.log; sleep 15; done' > /dev/null 2>&1 &)" || { STOPPED="starting the membership converger"; break; }
      fi
      rc=0; step "fb-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $FB --class federation-boundary --address $FB_ADDR --from $n --to $n" || rc=1
      if [ "$n" = 10 ]; then
        on_laptop "touch /tmp/fb-converger.stop; sleep 1; cat /tmp/fb-converger.log" > "$RECORD/fb-converger.log" 2>&1 || true
        mask "$RECORD/fb-converger.log"
      fi
      [ "$rc" = 0 ] || { STOPPED="join-node --class federation-boundary phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step fb-doctor-target "goatbuilder -v --offline doctor --target federation-boundary --site $NET --node $FB --all" || STOPPED="doctor --target federation-boundary"
  fi
  # --then network-tap (gate J21): a network tap joins the founder's site, declared as a
  # person adds one: the class at the site and in the goatlite's ACL (TAP, ADR 1275 2b:
  # PLATFORM-ADMIN reaches it on SSH, one way, which join-node requires, GB-431), its line
  # under its type's group, its declaration in its host_vars, and goatrope's public release
  # row listed for the goatnet, with the tap's group a member and the intent signed again.
  if [ -z "$STOPPED" ] && [ "$THEN" = network-tap ]; then
    TPG="$(printf '%s' "$NET" | tr '-' '_')_network_tap_hosts"
    on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, network-tap: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, network-tap: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the network-tap class at $NET"
    [ -n "$STOPPED" ] || class_acl TAP "A network tap (section 3.8, ADR 1275 2b): records a link; reached by the administrator on SSH only." || STOPPED="the TAP class in the goatlite's ACL"
    [ -n "$STOPPED" ] || step tp-acl "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatlite's ACL with the TAP class"
    DECLS+=("the TAP class in the goatlite's ACL: the group in its taxonomy (ops/ansible/netbird_acl_taxonomy.yml) and the rule PLATFORM-ADMIN to TAP on tcp 22, one way, in its rule intents, regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '\n[$TPG]\n$TP ansible_host=$TP_ADDR ansible_user=$TP_USER\n' >> inventory/mgmt-hosts.ini && mkdir -p group_vars/$TPG host_vars && printf 'site_id: $NET\nplatform_family: $TP_FAMILY\nnetbird_version: \"$NB_VERSION\"\n' > group_vars/$TPG/vars.yml && cat > host_vars/$TP.yml" < <(tap_decl) || STOPPED="declaring the network tap"
    if [ -n "$REAL" ]; then
      DECLS+=("the network tap $TP, the real machine $REAL_ADDR: the network-tap class at $NET in goatbuilder.yaml, its line under [$TPG] in inventory/mgmt-hosts.ini as $TP_USER, group_vars/$TPG with its site (site_id), the $TP_FAMILY family and the NetBird client the run pins ($NB_VERSION), and host_vars/$TP.yml: $TAP_MODE on $TAP_PORTS, management on lan0, every port recorded in a ring of 4 files of 5 MB$([ -z "$TAP_WATCHDOG" ] || echo ", and its watchdog's module $TAP_WATCHDOG")")
    else
    DECLS+=("the network tap $TP: the network-tap class at $NET in goatbuilder.yaml, its line under [$TPG] in inventory/mgmt-hosts.ini, group_vars/$TPG with its site (site_id), the host-class family (an $ARCH VM) and the NetBird client the run pins ($NB_VERSION), and host_vars/$TP.yml: listen from a bypass relay on tap0 and tap1, management on lan0, both ports recorded in a ring of 4 files of 5 MB, and its watchdog's module i6300esb")
    STAND_INS+=("the network tap's monitored link: two QEMU hubs, tap0 and tap1, each with two far ends that are UDP endpoints on the run's host (ops/e2e/vm/tap-farend.py sends and counts a known feed of 500 frames); its watchdog is QEMU's i6300esb, and its root is the cloud image's, not encrypted")
    fi
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '    opt_in: \[goatrope\]' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/a\    opt_in: [goatrope]' ops/pins/lite-pins.yaml; } && grep -qx '    opt_in: \[goatrope\]' ops/pins/lite-pins.yaml" || STOPPED="listing goatrope for $NET"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '      - $TPG' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $TPG/}}' ops/pins/lite-pins.yaml; } && grep -qx '      - $TPG' ops/pins/lite-pins.yaml" || STOPPED="making $TPG a member of $NET"
    [ -n "$STOPPED" ] || sign_intent_script tp-sign-intent.py || STOPPED="the intent signer for $NET"
    [ -n "$STOPPED" ] || step tp-pins "goatbuilder -v --offline pins --yes && python3 ~/tp-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^goatrope_release: ops/ansible/group_vars/$TPG/pins.yml" || STOPPED="the pins and the signed intent with $TPG"
    DECLS+=("goatrope, the public pins' opt-in release row, listed under the goatnet's opt_in in lite-pins.yaml, the tap's group $TPG a member of $NET, its pins.yml (goatrope_release) and the goatnet's intent rendered by goatbuilder pins, and the intent signed again with the goatnet's CA by the goatlite render's own signing step")
    [ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk_unmanaged "$TPG"; else lab_disk_unencrypted "$TPG"; fi || STOPPED="declaring $TPG's disk"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "tp-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $TP --class network-tap --address $TP_ADDR --from $n --to $n" || { STOPPED="join-node --class network-tap phase $n"; break; }
    done
    if [ -z "$REAL" ]; then
      # The lab VM's root is the cloud image's, not encrypted, so doctor --live fails the tap's
      # root row (as types/network-tap.sh expects); the step passes when every row doctor
      # refuses is about that root, and the tap's own rows hold.
      [ -n "$STOPPED" ] || step tp-doctor-target "goatbuilder -v --offline doctor --target network-tap --site $NET --node $TP --all --live > /tmp/tp-doctor.txt 2>&1; cat /tmp/tp-doctor.txt; grep -q \"listen from a bypass-relay, fail-open\" /tmp/tp-doctor.txt && grep -q \"tap0, tap1 in no bridge, and every frame they would send is dropped\" /tmp/tp-doctor.txt && grep -q \"a hardware watchdog restarts a hung machine\" /tmp/tp-doctor.txt && grep -q \"^FAIL  *tap $TP root\" /tmp/tp-doctor.txt && ! grep \"^FAIL\" /tmp/tp-doctor.txt | grep -v -E \"^FAIL +(tap $TP root|encryption +UNKNOWN)\"" || STOPPED="doctor --target network-tap"
      [ -n "$STOPPED" ] || NOT_RUN+=("doctor --target network-tap's root row: the lab VM's root is the cloud image's, not encrypted, so that row fails and is the one doctor refuses; a builder-made board is the check")
      [ -n "$STOPPED" ] || host_step tp-machine tp_machine || STOPPED="what phase 13 put on the tap"
      [ -n "$STOPPED" ] || host_step tp-goatrope-check tp_goatrope_check || STOPPED="goatrope check on the tap"
      [ -n "$STOPPED" ] || host_step tp-sends-nothing tp_silent || STOPPED="the listening tap sends nothing"
      [ -n "$STOPPED" ] || host_step tp-feed-1 "${TP_FEED[@]}" --from 1a --to 1b || STOPPED="the feed on tap0's link"
      [ -n "$STOPPED" ] || host_step tp-feed-2 "${TP_FEED[@]}" --from 2a --to 2b || STOPPED="the feed on tap1's link"
      [ -n "$STOPPED" ] || host_step tp-feed-not-across "${TP_FEED[@]}" --from 1a --to 2a --expect 0 || STOPPED="nothing crosses from tap0's link to tap1's"
      [ -n "$STOPPED" ] || host_step tp-recorded-1 tp_recorded tp-feed-1 "port tap0: 500 frames" "port tap1: 0 frames" || STOPPED="the recording of tap0's feed"
      [ -n "$STOPPED" ] || host_step tp-recorded-2 tp_recorded tp-feed-2 "port tap1: 500 frames" "port tap0: 0 frames" || STOPPED="the recording of tap1's feed"
      [ -n "$STOPPED" ] || host_step tp-stopped tp_stop || STOPPED="stopping the tap"
      [ -n "$STOPPED" ] || host_step tp-feed-tap-stopped "${TP_FEED[@]}" --from 1a --to 1b || STOPPED="the feed on tap0's link with the tap stopped"
    else
      # A real tap: doctor reads its own root, and goatrope compares the machine with its
      # declaration; the link is fed and counted by gate row J22's bench session.
      [ -n "$STOPPED" ] || step tp-doctor-target "goatbuilder -v --offline doctor --target network-tap --site $NET --node $TP --all --live" || STOPPED="doctor --target network-tap"
      [ -n "$STOPPED" ] || host_step tp-goatrope-check tp_goatrope_check || STOPPED="goatrope check on the tap"
      [ -n "$STOPPED" ] || NOT_RUN+=("the network tap's link checks on QEMU's far ends: on a real tap the link is fed and counted by gate row J22's bench session (ops/e2e/bench/tap-run.sh), on this machine as the run leaves it")
    fi
  fi
  # --then first-bite (gate J20): a first-bite machine joins the founder's site, declared as
  # a person adds one: the class at the site and in the goatlite's ACL (FIRST-BITE, ADR
  # 1284: PLATFORM-ADMIN reaches it on SSH, one way, which join-node requires, GB-431), its
  # line under its type's group, its capture interface and dictionary in its host_vars, and
  # first-bite's release listed for the goatnet, with the machine's group a member and the
  # intent signed again: the public pins' opt-in row, as merged.
  if [ -z "$STOPPED" ] && [ "$THEN" = first-bite ]; then
    BTG="$(printf '%s' "$NET" | tr '-' '_')_first_bite_hosts"
    BT_AMD64="$(sed -n '/^  first-bite:$/,/^  [a-z]/s/^      files: {amd64: \([^,]*\), arm64: .*}$/\1/p' "$HERE/../../pins/fleet-pins.yaml")"
    case "$BT_AMD64" in first-bite-*.tar.gz) ;; *) STOPPED="first-bite's release row in the public pins, ops/pins/fleet-pins.yaml (got '$BT_AMD64')" ;; esac
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $NET, role: founder, classes: {core: {}\)}}\$/\1, first-bite: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $NET, role: founder, classes: {core: {}, first-bite: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the first-bite class at $NET"
    [ -n "$STOPPED" ] || class_acl FIRST-BITE "A first-bite machine (section 3.2, ADR 1284): decodes captured messages; reached by the administrator on SSH only." || STOPPED="the FIRST-BITE class in the goatlite's ACL"
    [ -n "$STOPPED" ] || step bt-acl "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatlite's ACL with the FIRST-BITE class"
    DECLS+=("the FIRST-BITE class in the goatlite's ACL: the group in its taxonomy (ops/ansible/netbird_acl_taxonomy.yml) and the rule PLATFORM-ADMIN to FIRST-BITE on tcp 22, one way, in its rule intents, regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '\n[$BTG]\n$BT ansible_host=$BT_ADDR ansible_user=ubuntu\n' >> inventory/mgmt-hosts.ini && mkdir -p group_vars/$BTG host_vars && printf 'site_id: $NET\nplatform_family: host-class\nnetbird_version: \"$NB_VERSION\"\n' > group_vars/$BTG/vars.yml && cat > host_vars/$BT.yml" <<EOF || STOPPED="declaring the first-bite machine"
first_bite_interface: tap0
first_bite_dictionary: weather-station
EOF
    DECLS+=("the first-bite machine $BT: the first-bite class at $NET in goatbuilder.yaml, its line under [$BTG] in inventory/mgmt-hosts.ini, group_vars/$BTG with its site (site_id), the host-class family (an amd64 VM) and the NetBird client the run pins ($NB_VERSION), and host_vars/$BT.yml: capture on tap0 with the release's weather-station dictionary")
    STAND_INS+=("the first-bite machine's capture link: tap0, a QEMU hub with no far end, so nothing reaches it; its root is the cloud image's, not encrypted")
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '    opt_in: \[first-bite\]' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/a\    opt_in: [first-bite]' ops/pins/lite-pins.yaml; } && grep -qx '    opt_in: \[first-bite\]' ops/pins/lite-pins.yaml" || STOPPED="listing first-bite for $NET"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && { grep -qx '      - $BTG' ops/pins/lite-pins.yaml || sed -i '/^  $NET:\$/,/^# END goatlite $NET\$/{/^    members:\$/{n;s/^      - ${NET}_hosts\$/      - ${NET}_hosts\n      - $BTG/}}' ops/pins/lite-pins.yaml; } && grep -qx '      - $BTG' ops/pins/lite-pins.yaml" || STOPPED="making $BTG a member of $NET"
    [ -n "$STOPPED" ] || sign_intent_script bt-sign-intent.py || STOPPED="the intent signer for $NET"
    [ -n "$STOPPED" ] || step bt-pins "goatbuilder -v --offline pins --yes && python3 ~/bt-sign-intent.py $NET && goatbuilder -v --offline pins --check && grep -q ^first_bite_release: ops/ansible/group_vars/$BTG/pins.yml" || STOPPED="the pins and the signed intent with $BTG"
    DECLS+=("first-bite, the public pins' opt-in release row, listed under the goatnet's opt_in in lite-pins.yaml, the machine's group $BTG a member of $NET, its pins.yml (first_bite_release) and the goatnet's intent rendered by goatbuilder pins, and the intent signed again with the goatnet's CA by the goatlite render's own signing step")
    [ -n "$STOPPED" ] || lab_disk_unencrypted "$BTG" || STOPPED="declaring $BTG's disk as the lab's, not encrypted"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "bt-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $NET --node $BT --class first-bite --address $BT_ADDR --from $n --to $n" || { STOPPED="join-node --class first-bite phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step bt-doctor-target "goatbuilder -v --offline doctor --target first-bite --site $NET --node $BT --all --live > /tmp/bt-doctor.txt 2>&1; rc=\$?; cat /tmp/bt-doctor.txt; [ \$rc = 0 ] && grep -qF \"installed and capturing: $BT_AMD64 is in place\" /tmp/bt-doctor.txt && ! grep -q \"^FAIL\" /tmp/bt-doctor.txt" || STOPPED="doctor --target first-bite"
    [ -n "$STOPPED" ] || host_step bt-groups bt_groups || STOPPED="the first-bite machine's NetBird groups"
  fi
  # --then overlay: a machine of a private overlay's type joins the joining site, declared
  # as a goatnet's owner keeps one: the type file in the overlay's directory, its play in
  # a repository the public tree does not name, pinned by a signed tag (laptop-overlay.sh).
  if [ -z "$STOPPED" ] && [ "$THEN" = overlay ]; then
    OVL="$JSITE-example-overlay-1"; OVG="$(printf '%s' "$JSITE" | tr '-' '_')_example_overlay_hosts"; OV="$NET $JSITE $OVL $OBS_ADDR"
    scp "${SSH_O[@]}" -q -i "$WORK/laptop-key" -P "$PORT" "$HERE/laptop-overlay.sh" lab@127.0.0.1:/tmp/ || STOPPED="copying the overlay's helper"
    [ -n "$STOPPED" ] || step overlay-source "bash /tmp/laptop-overlay.sh source" || STOPPED="the overlay's repository and signed tag"
    # Its type declares EXAMPLE-OVERLAY, a group of the site's own taxonomy (ADR 1275 row
    # 2e), and join-node mints its key only where the goatnet's taxonomy has it and its
    # rule intents let PLATFORM-ADMIN reach it on SSH, one way (GB-431). A goatlite
    # declares neither, so the harness grows both as a person would, and standup phase
    # 12 applies them again.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && python3 - ops/ansible/netbird_acl_taxonomy.yml ops/warrant/rule-intents/netbird-acl.yaml $NET && python3 ops/warrant/generate.py" <<'PY' || STOPPED="the goatnet's ACL with EXAMPLE-OVERLAY"
import sys
taxonomy, intents, net = sys.argv[1:4]
def block(lines, end):
    # The block that takes effect: the last one for this goatnet before `end`.
    return max(i for i in range(end) if lines[i] == f"  {net}:")
t = open(taxonomy).read().split("\n")
start = block(t, len(t))
at = next(i for i in range(start + 1, len(t)) if t[i] == "    groups:")
if not any(l == "    - suffix: EXAMPLE-OVERLAY" for l in t[start:]):
    t[at + 1:at + 1] = [
        "    - suffix: EXAMPLE-OVERLAY",
        "      description: \"A private overlay's machine (ADR 1275 row 2e): reached by the administrator on SSH.\"",
    ]
open(taxonomy, "w").write("\n".join(t))
r = open(intents).read().split("\n")
end = r.index("netbird_acl_tests:") if "netbird_acl_tests:" in r else len(r)
start = block(r, end)
at = next(i for i in range(start + 1, end) if r[i] == "    rules:")
if not any("admin → example-overlay" in l for l in r[start:]):
    r[at + 1:at + 1] = [
        "      - name: \"admin → example-overlay (SSH, ADR 1275 row 2e)\"",
        "        description: \"The administrator reaches a private overlay's machine on SSH, as join-node and a person need.\"",
        "        sources: [PLATFORM-ADMIN]",
        "        destinations: [EXAMPLE-OVERLAY]",
        "        protocol: tcp",
        "        port_set: shell",
        "        action: accept",
        "        bidirectional: false",
        "",
    ]
open(intents, "w").write("\n".join(r))
PY
    [ -n "$STOPPED" ] || step founder-acl-overlay "goatbuilder -v --offline standup $NET$SITEARG$MODEARG --from 12 --to 12 --ack vm-founder --yes" || STOPPED="the goatnet's ACL with EXAMPLE-OVERLAY"
    DECLS+=("the goatnet's ACL: the EXAMPLE-OVERLAY group in its taxonomy and PLATFORM-ADMIN reaching it on tcp 22, not bidirectional (ADR 1275 row 2e), regenerated (ops/warrant/generate.py) and applied by standup phase 12 again")
    DECLS+=("the overlay's play and role in a synthetic repository on the operator machine, tagged rel/v1 and signed with an SSH key made for the run; its type file names that tag and the key as its signer (ops/goatbuilder/overlay/targets/example-overlay.yaml, put in place by the overlay-public-plans step)")
    # The site has the overlay's class too (join-node refuses a class its site does not
    # declare, GB-247), added only here so the core's phases read the site as they did.
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore && sed -i 's/^\(      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}\)}}\$/\1, example-overlay: {}}}/' ops/goatbuilder/goatbuilder.yaml && grep -q '^      - {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}, example-overlay: {}}}\$' ops/goatbuilder/goatbuilder.yaml" || STOPPED="declaring the example-overlay class at $JSITE"
    [ -n "$STOPPED" ] || on_laptop "cd ~/goatcore/ops/ansible && printf '\n[$OVG]\n$OVL ansible_host=$OBS_ADDR ansible_user=ubuntu\n' >> inventory/mgmt-hosts.ini && mkdir -p group_vars/$OVG && cat > group_vars/$OVG/vars.yml" <<EOF || STOPPED="declaring the overlay's machine"
platform_family: host-class
# The site's facts this machine's own plays read, which its group does not take from
# the site's core group (it is not a child of it).
site_id: $JSITE
join_founder_site: $NET
site_dns_zone: $zone
site_enrollment_dns: netbird.$zone
mesh_enrollment_url: "https://netbird.$zone:443"
netbird_version: "$NB_VERSION"
EOF
    DECLS+=("the overlay's machine $OVL: the example-overlay class at $JSITE in goatbuilder.yaml, its line in [$OVG] (not a child of [mgmt_hosts]), and group_vars/$OVG with platform_family host-class and the site facts its plays read")
    [ -n "$STOPPED" ] || step overlay-public-plans "bash /tmp/laptop-overlay.sh public-plans $NET $JSITE" || STOPPED="the public plans with the overlay beside them"
    for c in unreachable missing unpinned wrong-signer; do
      [ -n "$STOPPED" ] || step "overlay-refused-$c" "bash /tmp/laptop-overlay.sh refused $c $OV" || STOPPED="the overlay's source refused when $c"
    done
    [ -n "$STOPPED" ] || lab_disk_unencrypted "$OVG" || STOPPED="declaring $OVG's disk as the lab's, not encrypted"
    [ -n "$STOPPED" ] || for n in $(seq 1 15); do
      step "overlay-join-$n" "env OWNER_EMAIL=admin@example.org goatbuilder -v --offline --yes join-node $NET$MODEARG --site $JSITE --node $OVL --class example-overlay --address $OBS_ADDR --from $n --to $n" || { STOPPED="join-node --class example-overlay phase $n"; break; }
    done
    [ -n "$STOPPED" ] || step overlay-doctor-target "goatbuilder -v --offline doctor --target example-overlay --site $JSITE --node $OVL --all --live" || STOPPED="doctor --target example-overlay"
    [ -n "$STOPPED" ] || step overlay-read-back "bash /tmp/laptop-overlay.sh read-back $OBS_ADDR" || STOPPED="reading back what the overlay's play wrote"
    [ -n "$STOPPED" ] || step overlay-changed-copy-refused "bash /tmp/laptop-overlay.sh changed-copy $OV" || STOPPED="a changed kept copy refused"
  fi
fi
# FOUNDER_NODE_DATA_DISK: one reboot of the real machine, then its data volume read open
# by its TPM, with no passphrase given.
[ -n "$STOPPED" ] || [ -z "$REAL_DISK" ] || host_step real-disk-tpm-unlock real_disk_tpm2_check || STOPPED="the real machine's data volume opened by its TPM after a reboot"
if [ -z "$STOPPED" ] && [ "$ANSWER11" = 0 ]; then
  NOT_RUN+=("join-node phase 13: a core machine at the founder's site runs the site's bootstrap again, which needs the administrator of standup phase 11")
  NOT_RUN+=("join-node phase 14: it reaches the node at its mesh address, and the mesh carries nothing before standup phase 12 applies the declared ACL")
  NOT_RUN+=("join-node phase 15: its rows read a whole site, and this one stops before standup phase 11")
fi
HARNESS="$(git -C "$HERE" rev-parse HEAD 2>/dev/null || echo unknown)"; git -C "$HERE" diff --quiet HEAD -- . 2>/dev/null || HARNESS="$HARNESS+changes"
MODE="$MODE" AVENUE="$AVENUE" CLASS="$CLASS" NODE_SITE="$NODE_SITE" ANSWER11="$ANSWER11" SELF11="$SELF11" HARNESS="$HARNESS" THEN="$THEN" python3 - "$RECORD" "$STOPPED" "$NODE_BASE_DIGEST" "$(sha256sum "$IMAGE" | cut -d' ' -f1)" "$(cat "$WORK/laptop-commit")" "$(printf '%s\n' ${STAND_INS[@]+"${STAND_INS[@]}"})" "$(printf '%s\n' ${DECLS[@]+"${DECLS[@]}"})" ${NOT_RUN[@]+"${NOT_RUN[@]}"} <<'PY'
import json, os, sys
rec, stopped, node, box, commit, stand, decls = sys.argv[1:8]
steps = [json.loads(l) for l in open(os.path.join(rec, "steps.jsonl"))]
json.dump({"schema": "goat-vm-founder-run/v1", "avenue": os.environ.get("AVENUE", "cli"), "mode": os.environ.get("MODE", ""), "class": os.environ.get("CLASS", "core"), "node_site": os.environ.get("NODE_SITE", ""), "then": os.environ.get("THEN", ""), "hook": os.environ.get("FOUNDER_HOOK", ""),
           "declared_stop": ("none: phase 11 is the standup's own step" if os.environ.get("SELF11") == "1" else "none: a lab stand-in answered standup phase 11") if os.environ.get("ANSWER11") == "1" else "standup phase 11, a person's step",
           "goatcore": commit, "harness": os.environ.get("HARNESS", ""), "box_image_sha256": box, "node_image_sha256": node, "steps": steps,
           "stopped_at": stopped, "stand_ins": stand.split("\n") if stand else [], "declarations": decls.split("\n") if decls else [], "not_run": sys.argv[8:], "passed": not stopped and all(s["ok"] for s in steps)},
          open(os.path.join(rec, "result.json"), "w"), indent=1)
PY
for n in ${NOT_RUN[@]+"${NOT_RUN[@]}"}; do echo "NOT RUN $n"; done
if [ "$SELF11" = 1 ]; then stop="phase 11 run by the standup itself, no stand-in"
elif [ "$ANSWER11" = 1 ]; then stop="phase 11 answered by the lab stand-in"; else stop="DECLARED STOP before standup phase 11"; fi
echo "founder: $(grep -c '"ok": true' "$STEPS") of $(wc -l < "$STEPS" | tr -d ' ') steps passed${STOPPED:+; stopped at $STOPPED}; $stop; record $RECORD/result.json"
[ "$FAILS" = 0 ] && [ -z "$STOPPED" ]
