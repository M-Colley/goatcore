#!/usr/bin/env bash
# deploy-component.sh — put the pin main declares onto one goatnet, and prove it.
#
# The leg fastlane.sh used to print and rc.sh needs twice (dev, then preprod):
# resolve the component's deploy playbook and the goatnet's member groups from
# fleet-pins, pick the transport that reaches that goatnet from this laptop
# without touching the NetBird profile (docs/design/env-doors.md), run the
# playbook through ansible-preflight.sh, then read the deploy ledger back from
# every host and refuse to call it done unless the ledger's newest row names
# the ref the rendered pin carries.
#
# usage:
#   deploy-component.sh <component> --goatnet <fleet-pins goatnet key> \
#                       [--group <member group> [--node <machine>]] [--dry-run] [--verify-only] [--preflight] [--offline]
#                       [--skip-rung --reason "<why>" --ack "<operator>"]
#
# A release component (fleet-pins artifact_type: release, gate J23) ships as a
# file: it is fetched and verified here before any host (GB-381, by goatbuilder's
# `release-file` verb, the code goatbuilder deploy runs; GOATBUILDER_BIN names the
# binary, else goatbuilder on PATH), the release-file role installs it, and verify
# holds each host's file to the pin. rollback.sh calls this with
# --release-rollback, --release-list or --release-status for one.
#
# Release ladder (ADR 1120, GB-373): on a rung above the lowest, the digest being
# deployed must already be what the rung below pins, and that rung's hosts must
# have converged on it (read live with this script's --verify-only on that rung).
# ops/release/ladder_gate.py decides; an open hotfix record for the ref, or
# --skip-rung with a reason and an operator ack (written into the ledger row as
# ladder_skip), are the only ways past it. Checked before any host is touched.
#
# Before the first host is touched, ops/scripts/fresh-source.sh refuses a
# checkout behind the trunk in ops/ansible or ops/pins (contract C3, GB-064) or
# one it cannot fetch the trunk for (GB-065); --offline (an islanded site)
# judges against the cached trunk and the ledger row records it.
#
# Runs from a clone of the trunk or from an ASSEMBLED tree (goatcore at the
# commit in goatcore.ref, an environment overlay copied over it, `.goat-assembled`
# at the root). The assembled tree is judged against that pair of commits, not a
# trunk remote, and each ledger row names the pair (`source_tree`).
#
# Transport, decided per goatnet:
#   - every host the run reads answers at its mesh address, or the laptop's NetBird
#     profile IS this goatnet, Connected, and no mesh address is recorded
#       -> -i mgmt-hosts.ini -i mgmt-hosts-mesh.ini   (mesh SSH)
#   - env-door.sh registers a door for it
#       -> door-open.sh <name>; -i mgmt-hosts.ini -i doors-groupvars.ini
#   - some of the hosts answer on the mesh
#       -> the mesh, for those
#   - otherwise
#       -> -i mgmt-hosts.ini                          (direct)
# mgmt-hosts.ini always loads first: a service deploy needs the site group_vars
# and router_role, and doors.ini alone fails the ADR 1084 §D3 guard by design.
#
# Before the first write, every host of the run is asked for its name over that
# transport (confirm_run). A host with another name stops the run. One that does not
# answer stops the deploy of its group; a rollback leaves it behind and moves the
# others. --node <machine> names one, in a deploy and in both rollback modes.
# GOAT_DEPLOY_TRANSPORT_OUT=<file>: the run writes the chosen transport's
# inventory arguments there, one line, before any typed group's file is added,
# for a caller that runs its own commands over the same transport.
set -euo pipefail
# Hold the Mac awake for the whole run (#2122; ops/scripts/lib/keep-awake.sh).
_keep_awake="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/keep-awake.sh"
# shellcheck source=ops/scripts/lib/keep-awake.sh
if [ -f "$_keep_awake" ]; then . "$_keep_awake"; goat_keep_awake; fi
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
PINS="$REPO/ops/pins/fleet-pins.yaml"
die() { echo "deploy-component: $*" >&2; exit 1; }
note() { printf '    %s\n' "$*"; }
COMP=""; GOATNET=""; ONLY_GROUP=""; DRY=0; VERIFY_ONLY=0; OFFLINE=0; PREFLIGHT_ONLY=0
SKIP_RUNG=0; SKIP_REASON=""; SKIP_ACK=""; RELEASE_MODE=""; PLAY_MODE=""; NODE=""; ROLL_TO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --goatnet) GOATNET="$2"; shift 2 ;;
    --group)   [ -n "${2:-}" ] || die "--group needs a group's name"; ONLY_GROUP="$2"; shift 2 ;;
    --node)    [ -n "${2:-}" ] || die "--node needs a machine's inventory name"; NODE="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    --verify-only) VERIFY_ONLY=1; shift ;;
    --preflight) PREFLIGHT_ONLY=1; shift ;;
    --offline) OFFLINE=1; shift ;;
    --release-rollback|--release-list|--release-status) RELEASE_MODE="${1#--release-}"; shift ;;
    --to) ROLL_TO="${2:-}"; [ -n "$ROLL_TO" ] || { echo "deploy-component: --to names the image a play rollback goes to" >&2; exit 2; }; shift 2 ;;
    --play-rollback|--play-list|--play-status) PLAY_MODE="${1#--play-}"; shift ;;
    --skip-rung) SKIP_RUNG=1; shift ;;
    --reason)  SKIP_REASON="$2"; shift 2 ;;
    --ack)     SKIP_ACK="$2"; shift 2 ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    -*) die "unknown flag $1" ;;
    *) [ -z "$COMP" ] && COMP="$1" || die "unexpected argument $1"; shift ;;
  esac
done
[ -n "$COMP" ] && [ -n "$GOATNET" ] || die "usage: deploy-component.sh <component> --goatnet <key> [--group g] [--dry-run] [--verify-only] [--preflight]"
# The component and goatnet resolution below reads fleet-pins.yaml with PyYAML.
# Check it up front with the install command, as rc.sh does, rather than die in
# a traceback with an empty reason.
# The Python with PyYAML: python3 when it has it, else Ansible's own interpreter,
# which always does (#2120) — the same choice goatbuilder makes, so neither avenue
# stops where the other runs.
PY="${GOATBUILDER_PYTHON:-python3}"
if ! "$PY" -c 'import yaml' 2>/dev/null; then
  _ap="$(head -1 "$(command -v ansible-playbook 2>/dev/null || echo /dev/null)" 2>/dev/null | sed 's/^#!//' | awk '{print $NF}' || true)"
  if [ -n "$_ap" ] && "$_ap" -c 'import yaml' 2>/dev/null; then PY="$_ap"; fi
fi
"$PY" -c 'import yaml' 2>/dev/null || die "python dep missing — this needs PyYAML. Install once:  pip install pyyaml  (or pipx/venv), then re-run."
# typed_inventories <group ...> — a typed group's machines are listed only in the
# inventory its target type's `inventory:` names (network-jump:
# inventory/{site}-network-jump.ini), so every transport also loads that file for
# each member group, when the checkout has it. goatbuilder's transport does the same
# (crates/goatbuilder/src/push.rs).
typed_inventories() {
  "$PY" - "$REPO" "$@" <<'PY'
import glob, os, sys, yaml
repo, members = sys.argv[1], sys.argv[2:]
types = []
for d in ("ops/goatbuilder/targets", "ops/goatbuilder/overlay/targets"):
    for f in sorted(glob.glob(os.path.join(repo, d, "*.yaml"))):
        with open(f) as fh:
            t = yaml.safe_load(fh) or {}
        if t.get("inventory"):
            name = str(t.get("type") or os.path.basename(f)[:-5])
            types.append((t.get("group") or "{site_us}_" + name.replace("-", "_") + "_hosts", t["inventory"]))
def render(template, site):
    return template.replace("{site_us}", site.replace("-", "_")).replace("{site}", site)
def site_of(template, group):
    for key in ("{site_us}", "{site}"):
        at = template.find(key)
        if at < 0:
            continue
        pre, post = template[:at], template[at + len(key):]
        if group.startswith(pre) and group.endswith(post) and len(group) > len(pre) + len(post):
            mid = group[len(pre):len(group) - len(post)]
            return mid.replace("_", "-") if key == "{site_us}" else mid
        return None
    return None
out = []
for g in members:
    for template, inventory in types:
        site = site_of(template, g)
        if site is None or render(template, site) != g:
            continue
        i = render(inventory, site)
        if os.path.isfile(os.path.join(repo, "ops/ansible", i)) and i not in out:
            out.append(i)
print(" ".join(out))
PY
}
if [ -n "$NODE" ]; then
  # It is an Ansible pattern below: one host's name, and nothing wider.
  printf '%s' "$NODE" | grep -qE '^[A-Za-z0-9][A-Za-z0-9._-]*$' && [ -n "$ONLY_GROUP" ] && [ "$NODE" != all ] && [ "$NODE" != ungrouped ] \
    || die "--node \"$NODE\" is one machine's inventory name, with the --group it is in"
  # And a host of that group in the base inventory or the group's typed one, before
  # any door opens or play runs: a group's name would play on all its hosts. Child
  # groups' hosts count, a name that is a group is refused. goatbuilder reads the
  # base inventory the same way (push::node_refusal).
  _node_typed="$(typed_inventories "$ONLY_GROUP")" || die "the typed inventory of $ONLY_GROUP could not be read from ops/goatbuilder/targets"
  # shellcheck disable=SC2086 # one argument per inventory
  _node_why="$("$PY" - "$REPO/ops/ansible" "$ONLY_GROUP" "$NODE" inventory/mgmt-hosts.ini $_node_typed <<'PY'
import os, sys
ansible, group, node = sys.argv[1:4]
text, base = "", " or ".join("ops/ansible/" + i for i in sys.argv[4:])
for i in sys.argv[4:]:
    try:
        text += open(os.path.join(ansible, i), encoding="utf-8").read() + "\n"
    except OSError as e:
        print(f"--node {node} cannot be checked: ops/ansible/{i} cannot be read ({e.strerror})")
        sys.exit()
hosts, children, section = {}, {}, None
for line in (l.strip() for l in text.splitlines()):
    if not line or line[0] in "#;":
        continue
    if line.startswith("[") and line.endswith("]"):
        g, _, kind = line[1:-1].partition(":")
        hosts.setdefault(g, [])
        section = (g, "children" if kind == "children" else "hosts" if not kind else "vars")
        continue
    word = line.split()[0]
    if section and section[1] == "hosts":
        hosts.setdefault(section[0], []).append(word)
    elif section and section[1] == "children":
        children.setdefault(section[0], []).append(word)
if node in hosts or node in children:
    print(f"--node {node} is a group in {base}, not one machine: name a host of {group}")
    sys.exit()
seen, todo, members = set(), [group], set()
while todo:
    g = todo.pop()
    if g not in seen:
        seen.add(g)
        members.update(hosts.get(g, []))
        todo.extend(children.get(g, []))
if node not in members:
    print(f"--node {node} is not a host of {group} in {base}: name one machine of the group")
PY
)"
  [ -z "$_node_why" ] || die "$_node_why"
fi
# The AWS profile and the image organisation are the project's, not this
# script's: GOAT_AWS_PROFILE / GHCR_ORG for one command, then what the checkout
# declares in ops/goatbuilder/goatbuilder.yaml (deploy.aws_profile and
# repo.image_namespace, read by project-setting.sh), then `default`, the name
# the AWS tools fall back to themselves. The builder reads the same three in
# the same order (crate::settings), so both avenues run under one profile.
AWS_PROFILE_DEPLOY="${GOAT_AWS_PROFILE:-$("$HERE/project-setting.sh" --repo "$REPO" deploy aws_profile 2>/dev/null || true)}"
[ -n "$AWS_PROFILE_DEPLOY" ] || AWS_PROFILE_DEPLOY=default
IMAGE_ORG="${GHCR_ORG:-}"
if [ -z "$IMAGE_ORG" ]; then
  _ns="$("$HERE/project-setting.sh" --repo "$REPO" repo image_namespace 2>/dev/null || true)"
  case "$_ns" in ghcr.io/*) IMAGE_ORG="${_ns#ghcr.io/}" ;; esac
fi

# --- prep phase: the rollout readiness/reversibility readout (ADR 1211) --------
# The three declared facts, printed first, before anything is cut — the script
# avenue of `goatbuilder preflight`'s prep phase (ADR 1201; the CLI is the richer,
# supported path that also measures readiness and validates the rollback fact).
# Informational here: it never fails the deploy. `--preflight` prints it and stops.
if [ -z "$RELEASE_MODE" ] && [ -z "$PLAY_MODE" ]; then
  echo "prep — rollout preflight ($COMP):"
  "$PY" "$HERE/rollout-preflight.py" "$COMP" --repo "$REPO" 2>&1 | sed 's/^/    /' || true
fi
if [ "$PREFLIGHT_ONLY" = 1 ]; then
  "$PY" "$HERE/rollout-preflight.py" "$COMP" --repo "$REPO" >/dev/null 2>&1; exit $?
fi

# --- resolve component + goatnet facts from fleet-pins -------------------------
J="$("$PY" - "$PINS" "$COMP" "$GOATNET" "$ONLY_GROUP" <<'PY'
import sys, yaml, json
# A refusal goes to stdout, which die() in the shell prints after "deploy-component: "
# (sys.exit(<text>) would print it on stderr, unprefixed, and leave die() empty).
def refuse(text):
    print(text)
    sys.exit(1)
pins = yaml.safe_load(open(sys.argv[1])); comp = (pins.get("components") or {}).get(sys.argv[2])
if not comp: refuse(f"unknown component {sys.argv[2]!r}")
g = (pins.get("goatnets") or {}).get(sys.argv[3])
if not g: refuse(f"unknown goatnet {sys.argv[3]!r}; known: {sorted(pins.get('goatnets') or {})}")
deviations = comp.get("deviations") or {}
absent = {k for k, v in deviations.items() if isinstance(v, dict) and v.get("absent")}
declared = list(g.get("members") or [])
# An opt-in component runs only on a goatnet whose row lists it under opt_in:
# (resolve.py opted_out; push.rs declared).
if comp.get("opt_in") is True and sys.argv[2] not in (g.get("opt_in") or []):
    refuse(f"goatnet {json.dumps(sys.argv[3])} does not run component {json.dumps(sys.argv[2])}: it is opt-in, and the goatnet does not list it under opt_in:")  # push.rs words it so (GB-003)
requested = sys.argv[4]
if requested:
    if requested not in declared:
        refuse(f"--group {requested!r} is not a member of goatnet {sys.argv[3]!r}")
    effective = next((deviations[scope] for scope in (requested, sys.argv[3]) if scope in deviations), {})
    if isinstance(effective, dict) and effective.get("absent"):
        refuse(f"--group {requested!r} does not run component {sys.argv[2]!r} (absent: true)")
    members, skipped = [requested], []
else:
    members = [m for m in declared if m not in absent]
    skipped = [m for m in declared if m in absent]
print(json.dumps({"var": comp["var"], "ledger": comp.get("ledger_component") or sys.argv[2],
                  "play": comp.get("deploy_playbook") or "", "source": "source" in comp, "carried": bool((comp.get("release") or {}).get("play")),
                  # push::placement: a router_role letter, or host:<var> for a
                  # component on the one host a group variable names.
                  "write_role": ("host:" + comp["one_host_var"]) if comp.get("one_host_var") else (comp.get("single_homed_role") or ""),
                  "release": (comp.get("artifact_type") or "image") == "release",
                  # GB-373: a streaming standby carries it from its primary (push::Resolved).
                  "replicated_standby": comp.get("replicated_standby") is True,
                  "members": members, "skipped": skipped}))
PY
)" || die "$J"
VAR="$(printf '%s' "$J" | python3 -c 'import json,sys; print(json.load(sys.stdin)["var"])')"
# The value of $VAR in a member group's pins.yml as YAML reads it, which is what
# Ansible installs: quotes removed and a trailing `# comment` dropped. A value
# that is not a YAML string prints as written, and GB-382 refuses it. goatbuilder
# reads the line the same way (push::pin_value).
pin_ref() {   # <group>
  [ -f "$REPO/ops/ansible/group_vars/$1/pins.yml" ] || return 0
  "$PY" - "$REPO/ops/ansible/group_vars/$1/pins.yml" "$VAR" <<'PY'
import sys, yaml
var = sys.argv[2]
for line in open(sys.argv[1], encoding="utf-8"):
    if line.startswith(var + ":"):
        raw = line[len(var) + 1:].strip()
        try:
            value = yaml.safe_load(raw)
        except yaml.YAMLError:
            value = None
        print(value if isinstance(value, str) else raw)
        break
PY
}
LEDGER="$(printf '%s' "$J" | python3 -c 'import json,sys; print(json.load(sys.stdin)["ledger"])')"
DECLARED_PLAY="$(printf '%s' "$J" | python3 -c 'import json,sys; print(json.load(sys.stdin)["play"])')"
# A single-homed surface (ADR 1084 §D3) lives on ONE host per goatnet — the one
# whose router_role matches. The deploy plays enforce this via
# tasks/assert-admin-write-host.yml; verification did not, so a correctly
# configured two-node goatnet reported NOT converged forever and a permanent
# red became indistinguishable from a real one.
WRITE_ROLE="$(printf '%s' "$J" | python3 -c 'import json,sys; print(json.load(sys.stdin)["write_role"])')"
MEMBERS="$(printf '%s' "$J" | python3 -c 'import json,sys; print(" ".join(json.load(sys.stdin)["members"]))')"
SKIPPED="$(printf '%s' "$J" | python3 -c 'import json,sys; print(" ".join(json.load(sys.stdin)["skipped"]))')"
RELEASE="$(printf '%s' "$J" | python3 -c 'import json,sys; print(1 if json.load(sys.stdin)["release"] else 0)')"
REPLICATED_STANDBY="$(printf '%s' "$J" | python3 -c 'import json,sys; print(1 if json.load(sys.stdin)["replicated_standby"] else 0)')"
if [ -n "$RELEASE_MODE" ] && [ "$RELEASE" = 0 ]; then die "$COMP is not a release component; use rollback.sh"; fi
# A rollback or a read of a release component deploys nothing: no ladder, no secrets.
if [ -n "$RELEASE_MODE" ]; then VERIFY_ONLY=1; fi
# A play-rolled component (fleet-pins rollback_via: play): its rollback runs its own play.
if [ -n "$PLAY_MODE" ]; then
  [ "$("$PY" -c 'import sys, yaml; c = ((yaml.safe_load(open(sys.argv[1])) or {}).get("components") or {}).get(sys.argv[2]) or {}; print(c.get("rollback_via") or "")' "$REPO/ops/pins/fleet-pins.yaml" "$COMP")" = play ] \
    || die "$COMP does not declare rollback_via: play in ops/pins/fleet-pins.yaml; use rollback.sh"
  VERIFY_ONLY=1
fi
if [ -n "$ROLL_TO" ]; then
  [ "$PLAY_MODE" = rollback ] && [ -n "$NODE" ] || die "--to names the image for a play rollback of one machine: rollback.sh <component> 1 --site <goatnet> --group <group> --node <host> --to <image>@sha256:<digest>"
  printf '%s' "$ROLL_TO" | grep -qE '^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[0-9a-f]{64}$' || die "--to $ROLL_TO is not an image pinned by digest (<image>@sha256:<64 hex digits>)"
fi
# A component whose playbook is named after neither its ledger nor itself
# declares it: zenoh-router is deployed by zenoh-deploy.yml, while its ledger is
# <site>-zenoh and its key is zenoh-router, so neither convention finds it.
SOURCE="$(printf '%s' "$J" | python3 -c 'import json,sys; print(1 if json.load(sys.stdin)["source"] else 0)')"
PLAY_WORD=""
NO_PLAY=""; HOSTS_PLAY=""; TARGET_FLAG=""; GROUP_LIMIT=""; ROUTER_VARS=()
# Ansible reads group_vars and host_vars beside the play or an inventory file: a play
# kept elsewhere is run with one that names no host and is beside this checkout's own.
PLAY_INV=""
CARRIED="$(printf '%s' "$J" | python3 -c 'import json,sys; print(1 if json.load(sys.stdin)["carried"] else 0)')"
if [ "$SOURCE" = 1 ]; then
  # Its play is in another repository, at a pinned commit (gate J26): goatbuilder's
  # source-play verb fetches it, the code goatbuilder deploy runs (GB-385).
  GOATBUILDER_BIN="${GOATBUILDER_BIN:-goatbuilder}"
  # A tag taken is recorded only by a run that goes on to run the play.
  _rec=""; if [ "$DRY" != 1 ] && [ "$VERIFY_ONLY" != 1 ] && [ "$PREFLIGHT_ONLY" != 1 ]; then _rec="--record"; fi
  # shellcheck disable=SC2086 # _rec is one word or none
  _src="$("$GOATBUILDER_BIN" -C "$REPO" source-play "$COMP" $_rec 2>/dev/null || true)"
  case "$_src" in "{"*) ;; *) die "GB-385 refused before any host: $COMP's play is in its source repository, and $GOATBUILDER_BIN is not here or is too old to fetch it; install goatbuilder, or set GOATBUILDER_BIN (check: goatbuilder)" ;; esac
  _why="$(printf '%s' "$_src" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("refused") or "")')"
  [ -z "$_why" ] || die "$_why"
  PLAY="$(printf '%s' "$_src" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["play"])')"
  ANSIBLE_ROLES_PATH="$(printf '%s' "$_src" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["roles_path"])')"; export ANSIBLE_ROLES_PATH
  PLAY_WORD="$PLAY"; PLAY_INV=" -i vars-here.ini"
elif [ "$CARRIED" = 1 ]; then
  # Its release's archive carries its play (release.play): release-file fetch unpacks it
  # and names it in the variables it writes.
  PLAY="$REPO/ops/ansible/release-archive-play.yml"
  [ -f "$PLAY" ] || die "$COMP's play is in its release, and ops/ansible/release-archive-play.yml is not here"
elif [ -n "$DECLARED_PLAY" ]; then
  PLAY="$REPO/ops/ansible/$DECLARED_PLAY"
  [ -f "$PLAY" ] || die "$COMP declares deploy_playbook: $DECLARED_PLAY, which is not in ops/ansible/"
else
  PLAY="$REPO/ops/ansible/${LEDGER}-deploy.yml"; [ -f "$PLAY" ] || PLAY="$REPO/ops/ansible/${COMP}-deploy.yml"
  # A release component with no play of its own runs the one that installs a release file.
  if [ "$RELEASE" = 1 ] && [ ! -f "$PLAY" ]; then PLAY="$REPO/ops/ansible/release-file-deploy.yml"; fi
  _no_play="no deploy playbook for $COMP (looked for ${LEDGER}-deploy.yml, ${COMP}-deploy.yml; declare deploy_playbook in fleet-pins.yaml if it is named otherwise)"
  # A verify-only run reads the ledgers on the members and runs no play, so a
  # component with no deploy play of its own (one a stand-up deploys, such as
  # admit-audit) is read like any other, as goatbuilder verify reads it (#1793).
  if [ ! -f "$PLAY" ] && [ "$VERIFY_ONLY" = 1 ]; then NO_PLAY="$_no_play"; else [ -f "$PLAY" ] || die "$_no_play"; fi
fi
if [ -z "$NO_PLAY" ]; then
[ -n "$PLAY_WORD" ] || PLAY_WORD="$(basename "$PLAY")"
# The target mode is decided by the play that actually declares `hosts:`. A
# fleet-standard <component>-deploy.yml may be an alias that only imports the
# real play (microscope-deploy.yml -> microscope.yml), so follow
# import_playbook first; deciding on the alias
# read it as a plain `-l` play, and the imported `hosts: "{{ target | mandatory }}"`
# refused the run before any task ("Mandatory variable 'target' not defined",
# F-587). A play whose hosts is a mandatory variable gets `-e <that var>=<group>`,
# whichever variable it names; a play with literal hosts gets `-l <group>`.
# Portable regex ([[:space:]], not \s): this runs on operators' macOS (BSD grep
# and sed) as well as on Linux.
HOSTS_PLAY="$PLAY"
for _hop in 1 2 3; do
  grep -qE '^[[:space:]]*hosts:' "$HOSTS_PLAY" && break
  _imp="$(grep -oE 'import_playbook:[[:space:]]*[^[:space:]]+' "$HOSTS_PLAY" | head -1 | awk '{print $2}')"
  [ -n "$_imp" ] || break
  HOSTS_PLAY="$(dirname "$HOSTS_PLAY")/$_imp"
  [ -f "$HOSTS_PLAY" ] || die "$(basename "$PLAY") imports $_imp, which is not in ops/ansible/"
done
grep -qE '^[[:space:]]*hosts:' "$HOSTS_PLAY" || die "$(basename "$PLAY") resolves to no play with a hosts: line (followed import_playbook to $(basename "$HOSTS_PLAY"))"
# `|| true`: a play with LITERAL hosts has no `{{` to match, grep returns 1, and
# under set -e the assignment would end the run silently with exit 1.
HOSTS_VAR="$(grep -m1 -E '^[[:space:]]*hosts:[[:space:]]*"?\{\{[[:space:]]*[a-z_]+' "$HOSTS_PLAY" | sed -E 's/.*\{\{[[:space:]]*([a-z_]+).*/\1/' || true)"
if [ -n "$HOSTS_VAR" ]; then TARGET_FLAG="-e ${HOSTS_VAR}="; else TARGET_FLAG="-l "; fi
# A play targeted by -e also gets -l <group>: the same hosts, and the limit the
# rehearsal gate in ansible-preflight.sh resolves the run's hosts with
# (ops/release/rehearsal_gate.py), so it judges this group and not the inventory.
if [ -n "$HOSTS_VAR" ]; then GROUP_LIMIT=1; fi
# The data router's play asks for its first-render check, as goatbuilder deploy,
# standup phase 9 and join-node do: the bootstrap goes on only where a render
# without the portal's fragment takes access from no one
# (tasks/zenoh-slot-fragment-first-render.yml).
if [ "$(basename "$PLAY")" = zenoh-deploy.yml ]; then ROUTER_VARS=(-e zenoh_slot_fragment_bootstrap_if_unassigned=true); fi
fi
NAME="${GOATNET//_/-}"
[ -n "$SKIPPED" ] && note "skipping (absent: true, topology not skew): $SKIPPED"

# What a dry run found that a real run refuses before any host. A dry run runs
# every check that touches no host, notes each refusal, goes on to print the
# whole plan, and exits 1 at the end; goatbuilder deploy --dry-run does the same.
DRY_REFUSED=""
dry_refuse() { DRY_REFUSED="${DRY_REFUSED:+$DRY_REFUSED }$1"; }

# --- release ladder (ADR 1120, GB-373) ----------------------------------------------
# Before any transport or host: the digest each member group is about to receive
# must be what the rung below pins (ops/release/ladder_gate.py), and that rung must
# have converged on it, read live with --verify-only. A verify-only run deploys
# nothing and is not gated.
if [ "$SKIP_RUNG" = 0 ] && { [ -n "$SKIP_REASON" ] || [ -n "$SKIP_ACK" ]; }; then
  die "--reason/--ack are for --skip-rung; pass --skip-rung with both, or neither"
fi
if [ "$SKIP_RUNG" = 1 ]; then GATE_SKIP=(--skip-reason "${SKIP_REASON:- }" --skip-ack "${SKIP_ACK:- }"); else GATE_SKIP=(); fi
LADDER_GATE="$REPO/ops/release/ladder_gate.py"
LADDER_LOWER=""
if [ "$VERIFY_ONLY" = 0 ]; then
  ladder_refuse() {
    [ "$DRY" = 1 ] || die "$1"
    note "ladder: REFUSE — a real run stops here, before any host: $1"; dry_refuse ladder
  }
  _ladder_groups="$MEMBERS"
  if [ ! -f "$LADDER_GATE" ]; then
    ladder_refuse "$LADDER_GATE is missing: the release-ladder gate cannot run, refusing (fail-closed)"; _ladder_groups=""
  fi
  for G in $_ladder_groups; do
    _want="$(pin_ref "$G")"
    [ -n "$_want" ] || continue
    _gate="$("$PY" "$LADDER_GATE" component --repo "$REPO" --component "$COMP" --goatnet "$GOATNET" --ref "$_want" ${GATE_SKIP[@]+"${GATE_SKIP[@]}"})" && _grc=0 || _grc=$?
    _msg="$(printf '%s' "$_gate" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["message"])' 2>/dev/null || printf '%s' "$_gate")"
    case "$_grc" in
      0) note "$G: $_msg"
         if printf '%s' "$_gate" | grep -q '"exception": "skip-rung"'; then
           GOAT_DEPLOY_LADDER_SKIP="$("$PY" -c 'import json,sys; print(json.dumps({"reason": sys.argv[1], "ack": sys.argv[2]}))' "$SKIP_REASON" "$SKIP_ACK")"
           export GOAT_DEPLOY_LADDER_SKIP
         fi ;;
      3) note "$G: $_msg"
         _lg="$(printf '%s' "$_gate" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["lower_goatnet"])')"
         case " $LADDER_LOWER " in *" $_lg "*) ;; *) LADDER_LOWER="$LADDER_LOWER $_lg" ;; esac ;;
      *) ladder_refuse "$G: $_msg"; break ;;
    esac
  done
  for _lg in $LADDER_LOWER; do
    if [ "$DRY" = 1 ]; then note "DRY: would confirm $COMP converged on $_lg (deploy-component.sh $COMP --goatnet $_lg --verify-only)"; continue; fi
    [ "$OFFLINE" = 0 ] || die "GB-373 ladder: an --offline run cannot read $_lg's ledgers to confirm $COMP converged there; pass --skip-rung --reason \"<why>\" --ack \"<operator>\""
    note "ladder: confirming $COMP converged on $_lg before touching $GOATNET"
    if ! GOAT_DEPLOY_LADDER_NESTED=1 "$0" "$COMP" --goatnet "$_lg" --verify-only; then
      die "GB-373 ladder: $COMP has not converged on $_lg (the rung below $GOATNET): its hosts' ledgers do not name the pinned ref. Run ops/scripts/deploy-component.sh $COMP --goatnet $_lg first, or pass --skip-rung --reason \"<why>\" --ack \"<operator>\""
    fi
  done
  export GOAT_LADDER_CHECKED=1
fi

# --- fresh source (contract C3) ------------------------------------------------
# One check before the first host, pinned for every play of this run (each play
# goes through ansible-preflight.sh, which judges against the same commit). A dry
# run runs it too: it reads the checkout and the trunk, never a host.
# A release rollback (VERIFY_ONLY=1, RELEASE_MODE=rollback) runs it too, before
# its door and play; it is never a dry run here.
if [ "$VERIFY_ONLY" = 0 ] || { { [ "$RELEASE_MODE" = rollback ] || [ "$PLAY_MODE" = rollback ]; } && [ "$DRY" = 0 ]; }; then
  if [ "$OFFLINE" = 1 ]; then export GOAT_DEPLOY_OFFLINE=1; fi
  if [ "$DRY" = 1 ]; then
    if ! "$HERE/fresh-source.sh" --repo "$REPO" >/dev/null; then
      note "fresh-source: REFUSE — a real run stops here, before any host: this checkout is not current with the source of record (above)"
      dry_refuse fresh-source
    fi
  else
    GOAT_FRESH_SOURCE_TRUNK="$("$HERE/fresh-source.sh" --repo "$REPO")" \
      || die "refusing before any host is touched: this checkout is not current with the source of record (above)"
    export GOAT_FRESH_SOURCE_TRUNK
  fi
fi

# --- a digest-pinned ref (contract C1, GB-382) ------------------------------------
# Deploy installs only a ref pinned by its digest, whatever fresh-source said of
# the tree: a pins.yml value with no @sha256:<64 hex> part is refused before any
# host. goatbuilder reads the same value and the same part of it.
if [ "$VERIFY_ONLY" = 0 ]; then
  _digest_refused=0
  for G in $MEMBERS; do
    _want="$(pin_ref "$G")"
    [ -n "$_want" ] || continue
    # Digest-pinned: the text after the last @ is sha256: and exactly 64
    # lowercase hex characters, and the value holds no # (a comment kept
    # because the value was not a YAML string pins nothing). push::digest_pinned.
    case "$_want" in *'#'*) _last="" ;; *@*) _last="${_want##*@}" ;; *) _last="" ;; esac
    _hex="${_last#sha256:}"
    if [ "$_hex" != "$_last" ] && [ "${#_hex}" = 64 ]; then
      case "$_hex" in *[!0123456789abcdef]*) ;; *) continue ;; esac
    fi
    _line="GB-382 REFUSE — $VAR in group_vars/$G/pins.yml is $_want, with no @sha256: digest; deploy installs only a digest-pinned ref (contract C1)"
    [ "$DRY" = 1 ] || die "$G: $_line"
    note "$G: $_line"
    _digest_refused=1
  done
  [ "$_digest_refused" = 0 ] || dry_refuse digest
fi

# --- the goatnet's signed intent (GB-383) -----------------------------------------
# As generate-pins.py --check verifies it, for this goatnet: offline, from the
# checkout, before any host. What is deployed is then what the goatnet's CA
# signed. goatbuilder deploy makes the same checks in its own code.
if [ "$VERIFY_ONLY" = 0 ]; then
  if _intent="$("$PY" "$REPO/ops/pins/generate-pins.py" --check --goatnet "$GOATNET" 2>&1)"; then
    note "signed intent verified: ${_intent#ok: }"
  else
    _why="$(printf '%s\n' "$_intent" | sed -E 's/^(FAIL|ERROR): //' | awk 'NF{printf "%s%s", s, $0; s="; "}')"
    _line="GB-383 REFUSE — the signed intent of goatnet $GOATNET does not verify; nothing is deployed that its CA did not sign: $_why"
    [ "$DRY" = 1 ] || die "$_line"
    note "$_line"
    dry_refuse intent
  fi
fi

# --- a release component's files (GB-381) --------------------------------------------
# Fetched and verified on this machine before any host: goatbuilder's release-file
# verb, the code goatbuilder deploy runs, so both avenues refuse in the same words.
# A dry run does the same and says what a real run would refuse; a verify-only run
# compares each host's file with them, and its dry run reads nothing.
GOATBUILDER_BIN="${GOATBUILDER_BIN:-goatbuilder}"
# release_fetch <pin>: one JSON object, {line, vars} or {refused, not_compared}.
release_fetch() {
  local out why
  if ! command -v "$GOATBUILDER_BIN" >/dev/null 2>&1; then
    why="$COMP's release $1: $GOATBUILDER_BIN is not here to fetch and verify it; install goatbuilder, or set GOATBUILDER_BIN (check: goatbuilder)"
  else
    out="$("$GOATBUILDER_BIN" -C "$REPO" release-file fetch "$COMP" --pin "$1" 2>/dev/null || true)"
    case "$out" in "{"*) printf '%s' "$out"; return 0 ;; esac
    why="$COMP's release $1: $GOATBUILDER_BIN answered nothing to release-file; a newer goatbuilder is needed (check: goatbuilder)"
  fi
  "$PY" -c 'import json,sys; print(json.dumps({"refused": "GB-381 refused before any host: " + sys.argv[1], "not_compared": "GB-381 " + sys.argv[1]}))' "$why"
}
release_field() { printf '%s' "$1" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$2"; }
# RELEASE_VARS holds "<group> <vars file>" lines, RELEASE_WHY "<group> <reason>" lines.
RELEASE_VARS=""; RELEASE_WHY=""
release_vars() { printf '%s' "$RELEASE_VARS" | sed -n "s/^$1 //p" | head -1; }
if [ "$RELEASE" = 1 ] && [ -z "$RELEASE_MODE" ] && ! { [ "$DRY" = 1 ] && [ "$VERIFY_ONLY" = 1 ]; }; then
  _release_refused=0
  for G in $MEMBERS; do
    _want="$(pin_ref "$G")"
    [ -n "$_want" ] || continue
    _got="$(release_fetch "$_want")"
    if [ -n "$(release_field "$_got" vars)" ]; then
      note "$G: $(release_field "$_got" line)"
      RELEASE_VARS="$RELEASE_VARS$G $(release_field "$_got" vars)"$'\n'
    elif [ "$VERIFY_ONLY" = 1 ]; then
      RELEASE_WHY="$RELEASE_WHY$G $(release_field "$_got" not_compared)"$'\n'
    else
      [ "$DRY" = 1 ] || die "$G: $(release_field "$_got" refused)"
      note "$G: $(release_field "$_got" refused)"; _release_refused=1
    fi
  done
  [ "$_release_refused" = 0 ] || dry_refuse release
fi

# --- the play after the component's own -----------------------------------------
# id-admin-console's Traefik router is rendered only by the group's Traefik
# play, from id_admin_console_enabled, so the console's play is followed by it on
# the same group and hosts (id-admin-console-deploy.yml, step 4 of its
# pre-flight): traefik-acme.yml where the group takes its certificate by ACME
# (dashboard_cert_delivery_mode: acme), lan-traefik-routes.yml, the internal-CA
# routes, elsewhere. goatbuilder names the same plays (push::then_play).
THEN_ACME_PLAY="traefik-acme.yml"; THEN_LAN_PLAY="lan-traefik-routes.yml"
THEN_ACME=""; THEN_LAN=""
if [ "$COMP" = id-admin-console ] && [ "$VERIFY_ONLY" = 0 ]; then
  # shellcheck disable=SC2086 # one argument per member group
  _then="$("$PY" - "$REPO" $MEMBERS <<'PY'
import glob, os, sys, yaml
repo, members = sys.argv[1], sys.argv[2:]
gv = os.path.join(repo, "ops/ansible/group_vars")
on, off = [], []
for g in members:
    files = [os.path.join(gv, g + ".yml"), os.path.join(gv, g + ".yaml")]
    files += sorted(f for f in glob.glob(os.path.join(gv, g, "*")) if f.endswith((".yml", ".yaml")))
    found = None
    for f in files:
        try:
            with open(f) as fh:
                doc = yaml.safe_load(fh)
        except (OSError, yaml.YAMLError):
            continue
        v = doc.get("dashboard_cert_delivery_mode") if isinstance(doc, dict) else None
        if isinstance(v, str) and "{{" not in v:
            found = v
    (on if found == "acme" else off).append(g)
print(" ".join(on))
print(" ".join(off))
PY
)" || die "the member groups' dashboard_cert_delivery_mode could not be read from ops/ansible/group_vars"
  THEN_ACME="$(printf '%s\n' "$_then" | sed -n 1p)"; THEN_LAN="$(printf '%s\n' "$_then" | sed -n 2p)"
  if [ -n "$THEN_ACME" ] && [ ! -f "$REPO/ops/ansible/$THEN_ACME_PLAY" ]; then
    die "$COMP's router is rendered by ops/ansible/$THEN_ACME_PLAY, which is not here"
  fi
  if [ -n "$THEN_LAN" ] && [ ! -f "$REPO/ops/ansible/$THEN_LAN_PLAY" ]; then
    die "$COMP's router is rendered by ops/ansible/$THEN_LAN_PLAY, which is not here"
  fi
fi

# --- secrets --------------------------------------------------------------------
# The play templates this component's secrets out of the deployer's environment
# (group_vars binds `<component>_…: lookup('env', NAME)`). A fresh clone has none,
# and previously the first anyone heard of it was an assert on the host,
# one variable per run. Derive the whole set now and refuse before any host is
# touched, naming every variable and the one command that resolves them.
# A component read with no play templates nothing, so it needs no secret.
if [ -n "$NO_PLAY" ]; then SECRETS_REPORT=""; SECRETS_RC=0
else SECRETS_REPORT="$(python3 "$HERE/deploy-secrets-needed.py" --repo "$REPO" --component "$COMP" --ledger "$LEDGER" --play "$HOSTS_PLAY" $MEMBERS 2>&1)" && SECRETS_RC=0 || SECRETS_RC=$?
fi
# The play after the component's own templates its own secrets, named here with
# the component's, before any host.
for _then_pair in "$THEN_ACME_PLAY:$THEN_ACME" "$THEN_LAN_PLAY:$THEN_LAN"; do
  _then_play="${_then_pair%%:*}"; _then_groups="${_then_pair#*:}"
  if [ -n "$_then_groups" ] && [ "$SECRETS_RC" != 2 ]; then
    # shellcheck disable=SC2086 # one argument per group
    _then_report="$(python3 "$HERE/deploy-secrets-needed.py" --repo "$REPO" --component traefik --ledger traefik --play "$REPO/ops/ansible/$_then_play" $_then_groups 2>&1)" && _then_rc=0 || _then_rc=$?
    if [ "$_then_rc" = 2 ]; then SECRETS_REPORT="$_then_report"; SECRETS_RC=2
    else
      SECRETS_REPORT="$(printf '%s\n%s\n' "$SECRETS_REPORT" "$_then_report" | awk 'NF && !seen[$0]++')"
      [ "$_then_rc" = 0 ] || SECRETS_RC=1
    fi
  fi
done
if [ "$SECRETS_RC" = 1 ]; then
  MISSING="$(printf '%s\n' "$SECRETS_REPORT" | awk '$3=="MISSING"{print $2}' | tr '\n' ' ')"
  note "secrets: $COMP on $NAME templates $(printf '%s\n' "$SECRETS_REPORT" | grep -c .) variable(s) from your environment; NOT SET: $MISSING"
  # How to supply them depends on the team's declared secrets posture (ADR 1204).
  while IFS= read -r _hint; do note "         $_hint"; done < <(python3 "$REPO/ops/secrets/posture.py" hint $MISSING 2>/dev/null)
  [ "$DRY" = 1 ] || die "refusing before any host is touched: $COMP needs $MISSING in the environment (see above)"
  note "secrets: REFUSE — a real run stops here, before any host: $COMP needs $MISSING in the environment"
  dry_refuse secrets
elif [ "$SECRETS_RC" != 0 ]; then
  note "secrets: could not derive what $COMP needs ($SECRETS_REPORT) — continuing; the play will refuse on the host if a secret is empty"
fi

# --- transport ------------------------------------------------------------------
# `|| true`: with no netbird on PATH the pipeline fails and, under set -e, the
# assignment ended the run silently (a CI runner, or a laptop without the
# client) — the fourth silent exit goatbuilder's parity gate found in this file.
PROFILE="$(netbird status 2>/dev/null | awk -F': ' '/^Profile:/{print $2}' || true)"
MGMT="$(netbird status 2>/dev/null | awk -F': ' '/^Management:/{print $2}' || true)"
# The mesh is decided by REACHING it, not by the profile's name: every host this
# run reads (the pinned groups' hosts, or the --node machine) is asked at its mesh
# address, three seconds (lib/host_identity.py mesh). All answer: the mesh. Else
# the door, when there is one. Some answer and there is no door, or it does not
# open: the mesh, for the hosts that answer; confirm_hosts then says what a silent
# one means for this run. GOAT_MESH_PROBE=0 asks no host and goes by the profile's name.
HOST_IDENTITY="$HERE/lib/host_identity.py"
DOOR_WHY=""
# open_door — open (or re-open) this goatnet's door; a door idles out after
# about 20 minutes, so a long run re-opens it before each group and before
# reading the ledgers. Two attempts, a short pause between them.
open_door() {
  local n
  for n in 1 2; do
    DOOR_ERR="$(mktemp "${TMPDIR:-/tmp}/goat-deploy-door.XXXXXX")" || { DOOR_WHY="no temporary file could be made for its reason"; return 1; }
    # Its reason goes through a file: the door it leaves running would hold a pipe open.
    if "$HERE/door-open.sh" "$NAME" >/dev/null 2>"$DOOR_ERR"; then rm -f "$DOOR_ERR"; return 0; fi
    DOOR_WHY="$(grep -v '^[[:space:]]*$' "$DOOR_ERR" 2>/dev/null | head -3 | cut -c1-300 | paste -sd' ' - || true)"
    rm -f "$DOOR_ERR"
    [ "$n" = 2 ] || sleep "${GOAT_DOOR_RETRY_PAUSE:-5}"
  done
  return 1
}
# transport_failed <log> — the play lost its connection (a host UNREACHABLE, a
# door or SSM session that dropped), as opposed to a task that failed.
transport_failed() {
  grep -q -E 'UNREACHABLE!|unreachable=[1-9]|Connection (refused|reset|closed)|Session (terminated|closed)|TargetNotConnected' "$1"
}
# confirm_hosts <group> <node, or ""> <AWS mode, or "" for the play's own> — every
# host is the one the inventory names: /etc/hostname, read over the transport about
# to be used, equals the inventory name (lib/host_identity.py confirm). Says each
# host that is not confirmed, and sorts them:
#   CARRY      confirmed, and they carry the component
#   CONFIRMED  those, and the confirmed hosts that do not carry it
#   DOWN       no answer, and they carry it
#   AWAY       no answer, and they do not carry it or are not built yet
#   UNBUILT    of those, the ones that carry it: the inventory gives them no
#              address yet (TBD_...). They are left out, and the run ends non-zero
#   WRONG      another name, or an answer with no readable name
# Returns the helper's exit: 0 none wrong or down, 1 one wrong, 2 the names could
# not be read, 3 no host of the group here (the play then says so itself), 4 one down.
CARRY=""; CONFIRMED=""; DOWN=""; AWAY=""; UNBUILT=""; WRONG=""
# confirmed_rows <hosts> — of ansible's one-line answers on stdin, those hosts'.
confirmed_rows() { awk -v ok="$1 " 'index(ok, " " $1 " ")'; }
# sort_hosts <the helper's lines> [say] — into the lists above.
sort_hosts() {
  local v h w
  CARRY=""; CONFIRMED=""; DOWN=""; AWAY=""; UNBUILT=""; WRONG=""
  while IFS="$(printf '\t')" read -r v h w; do
    case "$v" in
      ok) CARRY="$CARRY $h"; CONFIRMED="$CONFIRMED $h"; continue ;;
      other) CONFIRMED="$CONFIRMED $h"; continue ;;
      wrong) WRONG="$WRONG $h" ;;
      down) DOWN="$DOWN $h" ;;
      away) AWAY="$AWAY $h" ;;
      unbuilt) AWAY="$AWAY $h"; UNBUILT="$UNBUILT $h" ;;
      *) continue ;;
    esac
    [ -z "${2:-}" ] || note "$h: $w"
  done <<< "$1"
}
confirm_hosts() {
  local rc
  # shellcheck disable=SC2086 # INV is words; the names in it hold no space
  NAMES="$( cd "$REPO/ops/ansible" && { [ -z "$3" ] || export GOAT_AWS_MODE="$3"; } && \
      "$PY" "$HOST_IDENTITY" confirm --group "$1" --node "$2" --write-role "$WRITE_ROLE" --group-vars "$REPO/ops/ansible/group_vars" \
        --wrap ../scripts/with-aws --profile "$AWS_PROFILE_DEPLOY" -- $INV 2>"$LOGDIR/goat-deploy-$COMP-$1-$TS.identity" )" \
    && rc=0 || rc=$?
  sort_hosts "$NAMES" say
  case "$rc" in
    0|3) ;;
    1|4) note "$1: what ansible said: $LOGDIR/goat-deploy-$COMP-$1-$TS.identity" ;;
    *) rc=2; note "$1: the hosts' names could not be read — log $LOGDIR/goat-deploy-$COMP-$1-$TS.identity" ;;
  esac
  return "$rc"
}
# confirm_run — before the first write of a deploy or a rollback: the hosts of every
# group are asked. One that is not the host the inventory names stops the whole run.
# names_of <group> then gives that answer until something is written (WROTE=1), and
# asks again after that: a door can have been re-opened since.
WROTE=0; NAMES=""; RUN_NAMES=""
confirm_run() {
  local g rc stop=0 bad="" good=""
  [ "$TRANSPORT_KIND" != door ] || open_door || note "door to $NAME did not re-open${DOOR_WHY:+: $DOOR_WHY}"
  for g in $MEMBERS; do
    [ -n "$(pin_ref "$g")" ] || continue
    confirm_hosts "$g" "$NODE" "" && rc=0 || rc=$?
    case "$rc" in 1|2) stop=1 ;; esac
    bad="$bad$WRONG"; [ -z "$CARRY" ] || good="$good${good:+;} $g:$CARRY"
    RUN_NAMES="$RUN_NAMES$(printf 'exit\t%s\n%s\n' "$rc" "$NAMES" | sed "s/^/$g	/")"$'\n'
  done
  [ "$stop" = 0 ] && return 0
  note "$COMP on $GOATNET: not every host is the one the inventory names${bad:+ (not confirmed:$bad)}, so nothing was written on any host"
  [ -z "$good" ] || note "to go on without it, name one confirmed host at a time with --group <group> --node <host>; confirmed:$good"
  exit 1
}
names_of() {
  local said
  said="$(awk -F'\t' -v OFS='\t' -v g="$1" '$1==g{print $2,$3,$4}' <<< "$RUN_NAMES")"
  if [ "$WROTE" = 0 ] && [ -n "$said" ]; then
    sort_hosts "$said"; return "$(awk -F'\t' '$1=="exit"{print $2; exit}' <<< "$said")"
  fi
  confirm_hosts "$1" "$NODE" ""
}
# way_on <group> — how to go on with the group's confirmed hosts, when there are any.
way_on() { [ -z "$CARRY" ] || printf '. To go on with one that is confirmed: --group %s --node <host> (confirmed:%s)' "$1" "$CARRY"; }
# comma_list <hosts> — as one Ansible pattern.
comma_list() { printf '%s' "$1" | tr -s ' ' '\n' | grep . | paste -sd, - || true; }
# may_play <group> [what became of its play] — a deploy may write to the group: every host that carries the
# component is confirmed. Sets LIMIT when a host that does not carry it is left out.
# Returns 1 when one is down (this group gets no play) and 2 when one is not the host
# the inventory names (no group gets one from here).
may_play() {
  local rc did="${2:-its play did not run and nothing changed}"
  names_of "$1" && rc=0 || rc=$?
  case "$rc" in
    1|2) note "$1: not every host is the one the inventory names, so $did, and no other group is deployed$(way_on "$1")"; return 2 ;;
    4) note "$1: no answer from$DOWN, so $did. To deploy to one that answers: --group $1 --node <host>${CARRY:+ (answering:$CARRY)}"; return 1 ;;
  esac
  # The group's own scope first: a host left out by an earlier answer may answer now.
  LIMIT=(); [ -z "$NODE" ] || LIMIT=(-l "$NODE")
  [ -n "$AWAY" ] || return 0
  [ -n "$CONFIRMED" ] || { note "$1:$AWAY cannot be deployed to (see above), so $did"; return 1; }
  note "$1: left out of the play:$AWAY"
  LIMIT=(-l "$(comma_list "$CONFIRMED")")
}
# may_roll <group> — which hosts a rollback moves: the confirmed ones that carry the
# component, WHO as a pattern and RB_LIMIT as the play's words. A host that is down is
# named and left behind (RC=1); it never holds back the others. Returns 1 when there
# is none to move here, 2 when one is not the host the inventory names.
may_roll() {
  local rc
  names_of "$1" && rc=0 || rc=$?
  WHO="$1"; RB_LIMIT=()
  case "$rc" in
    1|2) note "$1: not every host is the one the inventory names; nothing rolled back here or on any group after it$(way_on "$1")"; return 2 ;;
    3) return 0 ;;
  esac
  if [ -n "$DOWN" ]; then note "$1: left behind, NOT rolled back:$DOWN. Run the rollback again with --group $1 --node <host> once it answers"; RC=1; fi
  if [ -n "$UNBUILT" ]; then note "$1: not built yet, left out of the rollback:$UNBUILT"; RC=1; fi
  [ -n "$CARRY" ] || { note "$1: no host to roll back here"; return 1; }
  if [ -n "$NODE" ] || [ "$CARRY" != "$CONFIRMED" ] || [ -n "$DOWN$AWAY" ]; then WHO="$(comma_list "$CARRY")"; RB_LIMIT=(-l "$WHO"); fi
  return 0
}
# rolled_who — the hosts a rollback was asked to move, for its first and last line.
rolled_who() { if [ -n "$NODE" ]; then printf '%s' "$NODE"; elif [ -n "$ONLY_GROUP" ]; then printf 'every %s host' "$ONLY_GROUP"; else printf 'every host'; fi; }
# reconfirm <group> — the names once more before a rollback's result is read. A row
# counts only from a host that still gives its name: MOVING keeps the hosts the play
# was for, so one that does not is reported as not confirmed.
reconfirm() { MOVING="$CARRY"; confirm_hosts "$1" "$NODE" "$READONLY_AWS_MODE" || true; }
MESH_INV="-i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini"
ON_PROFILE=0; if [ "$PROFILE" = "$NAME" ] && [ "$MGMT" = "Connected" ]; then ON_PROFILE=1; fi
REACH=norows; REACH_WHAT=""
if [ "${GOAT_MESH_PROBE:-1}" != 0 ]; then
  READ_GROUPS=""
  for G in $MEMBERS; do [ -z "$(pin_ref "$G")" ] || READ_GROUPS="$READ_GROUPS $G"; done
  # A play rollback of one machine reads the group's other hosts too.
  _mesh_node="$NODE"; [ "$PLAY_MODE" != rollback ] || _mesh_node=""
  _reach="$("$PY" "$HOST_IDENTITY" mesh --ansible-dir "$REPO/ops/ansible" --groups "$READ_GROUPS" --node "$_mesh_node" --write-role "$WRITE_ROLE" --group-vars "$REPO/ops/ansible/group_vars")" \
    || die "which hosts answer on the mesh could not be read ($HOST_IDENTITY)"
  REACH="${_reach%%$'\t'*}"; REACH_WHAT="${_reach#*$'\t'}"
fi
INV="-i inventory/mgmt-hosts.ini"; TRANSPORT="direct (mgmt-hosts.ini)"; TRANSPORT_KIND="direct"
if [ "$REACH" = all ]; then
  INV="$MESH_INV"; TRANSPORT="mesh (this laptop reaches ${REACH_WHAT// /, }; netbird profile reads '$PROFILE')"; TRANSPORT_KIND="mesh"
elif [ "$ON_PROFILE" = 1 ] && [ "$REACH" = norows ]; then
  INV="$MESH_INV"; TRANSPORT="mesh (this laptop is on the $NAME profile)"; TRANSPORT_KIND="mesh"
elif "$HERE/env-door.sh" "$NAME" --print >/dev/null 2>&1; then
  INV="-i inventory/mgmt-hosts.ini -i inventory/doors-groupvars.ini"; TRANSPORT="door ($HERE/door-open.sh $NAME)"; TRANSPORT_KIND="door"
  if [ "$DRY" = 0 ] && ! open_door; then
    [ "$REACH" = some ] || die "door to $NAME did not open (tried twice)${DOOR_WHY:+: $DOOR_WHY}"
    note "door to $NAME did not open (tried twice)${DOOR_WHY:+: $DOOR_WHY}; going over the mesh, where some hosts answer"
    TRANSPORT_KIND=""
  fi
fi
if [ "$REACH" = some ] && [ "$TRANSPORT_KIND" != door ]; then
  INV="$MESH_INV"; TRANSPORT="mesh (no answer there from ${REACH_WHAT// /, }; netbird profile reads '$PROFILE')"; TRANSPORT_KIND="mesh"
fi
# The transport's own inventory, before any typed group's file is added: what
# GOAT_DEPLOY_TRANSPORT_OUT receives.
TRANSPORT_INV="$INV"
# A typed group's own inventory (typed_inventories), on every transport.
# shellcheck disable=SC2086 # one argument per member group
TYPED_INV="$(typed_inventories $MEMBERS)" || die "the member groups' typed inventories could not be read from ops/goatbuilder/targets"
for _ti in $TYPED_INV; do
  case " $INV " in *" -i $_ti "*) ;; *) INV="$INV -i $_ti" ;; esac
done
# direct and mesh reach this goatnet over plain SSH; no AWS account is needed to
# list its inventory or tail its deploy ledger (GOAT_AWS_MODE=none, ADR 1204).
# Forcing those two read-only calls through with-aws anyway made a read-only
# inventory/ledger check on an SSH-only goatnet fail or stall for an operator
# with no AWS profile configured, for an AWS dependency the call never had
# (#1574). Scoped to those two calls only: door/SSM transports, and the
# mutating deploy play below, keep going through with-aws unchanged.
READONLY_AWS_MODE=""
case "$TRANSPORT_KIND" in direct|mesh) READONLY_AWS_MODE="none" ;; esac
# The source of record this run renders from, said once and recorded in every
# ledger row it writes (rollback-ledger `source_tree`): the commit of a clone, or
# goatcore.ref + the overlay commit of an assembled tree (source_of_record.py).
GOAT_DEPLOY_SOURCE_TREE="$(python3 "$HERE/lib/source_of_record.py" describe --repo "$REPO" 2>/dev/null || true)"
export GOAT_DEPLOY_SOURCE_TREE
note "source tree $(python3 "$HERE/lib/source_of_record.py" kind --repo "$REPO" 2>/dev/null || echo unknown) $GOAT_DEPLOY_SOURCE_TREE"
note "goatnet $GOATNET ($NAME): groups [$MEMBERS] via $TRANSPORT"
[ -z "${GOAT_DEPLOY_TRANSPORT_OUT:-}" ] || printf '%s\n' "$TRANSPORT_INV" > "$GOAT_DEPLOY_TRANSPORT_OUT"
if [ -n "$NO_PLAY" ]; then note "playbook none: $NO_PLAY; reading the ledgers runs no play; ledger component $LEDGER"
else note "playbook $(basename "$PLAY") ${TARGET_FLAG}<group>; ledger component $LEDGER"
fi
# The plan's line for the play after the component's own (push::then_line).
if [ -n "$THEN_ACME" ] && [ -n "$THEN_LAN" ]; then note "then playbook $THEN_ACME_PLAY -e target=<group> after it on [$THEN_ACME], $THEN_LAN_PLAY on [$THEN_LAN]: they render $COMP's router"
elif [ -n "$THEN_ACME" ]; then note "then playbook $THEN_ACME_PLAY -e target=<group> after it on [$THEN_ACME]: it renders $COMP's router"
elif [ -n "$THEN_LAN" ]; then note "then playbook $THEN_LAN_PLAY -e target=<group> after it on [$THEN_LAN]: it renders $COMP's router"
fi

# --- a release component: rollback.sh's three modes ------------------------------------
ansible_read() { # <group> <shell words> [ansible flag ...]
  local g="$1" words="$2"; shift 2
  ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES GOAT_AWS_MODE="$READONLY_AWS_MODE" ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
      ansible $INV "$g" -m shell -a "$words" "$@" )
}
RELEASE_CURRENT="/opt/goat/releases/$COMP/current"
if [ "$RELEASE_MODE" = list ] || [ "$RELEASE_MODE" = status ]; then
  RC=0
  if [ "$RELEASE_MODE" = list ]; then
    note "deploy history for $COMP (newest first):"; _words="tac /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || true"
  else
    note "$COMP — artifact_type=release reversible=true (one step: the file before the one in use)"
    _words="cat \$(dirname \$(readlink -e $RELEASE_CURRENT) 2>/dev/null)/.ref 2>/dev/null || echo none"
  fi
  for G in $MEMBERS; do
    _who="$G"; [ -z "$NODE" ] || _who="$NODE"
    ansible_read "$_who" "$_words" 2>/dev/null | rr_mode="$RELEASE_MODE" rr_net="$NAME" rr_comp="$COMP" "$PY" -c '
import json, os, re, sys
mode, name, comp, bad = os.environ["rr_mode"], os.environ["rr_net"], os.environ["rr_comp"], 0
for l in sys.stdin.read().splitlines():
    m = re.match(r"(\S+) \| ([A-Z!]+)", l)
    if m:
        if m.group(2) in ("CHANGED", "SUCCESS"): print("      (on-host @ %s, goatnet %s)" % (m.group(1), name))
        else: print("      %s: <unreachable>" % m.group(1)); bad = 1
    elif mode == "status":
        if l.strip(): print("      %s: %s" % (comp, l.strip()))
    else:
        try: r = json.loads(l)
        except ValueError: continue
        if not isinstance(r, dict): continue
        print("      %s  [%s]  %s%s%s  action=%s" % (r.get("ts") or "?", r.get("artifact_type") or "image", r.get("ref") or r.get("image") or "—",
              "  (reversible:false)" if r.get("reversible") is False else "", "  (finished %s)" % r["promoted_at"] if r.get("promoted_at") else "", r.get("action") or "deploy"))
sys.exit(bad)' || RC=1
  done
  exit $RC
fi

# --- run + verify per group ------------------------------------------------------
LOGDIR="${GOAT_DEPLOY_LOG_DIR:-${TMPDIR:-/tmp}}"; TS="$(date -u +%Y%m%dT%H%M%SZ)"; RC=0; VERIFIED=0
# --- a component whose rollback is its deploy play (fleet-pins rollback_via: play)
# rollback.sh hands it here: each host's previous image (its newest ledger row's
# prior_ref) is deployed through the component's own play, with
# rollback_row_action=rollback, so it moves in the play's order and is verified
# as a deploy is. goatbuilder rollback says the same words (src/play_rollback.rs).
PLAY_NAME="$(basename "$PLAY")"
play_short_py='
def short(r):
    r = str(r or "")
    n = r.split("@")[0].rsplit("/", 1)[-1]
    d = r.split("@", 1)[1] if "@" in r else ""
    return n + "@" + d[:19] if d.startswith("sha256:") and len(d) > 19 else n
def repo(r):
    # the image without its tag and digest
    head, sep, name = str(r or "").split("@")[0].rpartition("/")
    return head + sep + name.split(":")[0]
def digest(r): return str(r or "").split("@")[-1]
def rows(text):
    out = []
    for l in text.splitlines():
        if not l.strip(): continue
        host = l.split()[0]
        try: r = json.loads(l[l.index("{"):l.rindex("}") + 1])
        except ValueError: r = None
        out.append((host, l, r))
    return out
'
if [ "$PLAY_MODE" = list ] || [ "$PLAY_MODE" = status ]; then
  note "$COMP on $NAME: each host's newest ledger row (/var/lib/goat/$LEDGER/deploy-history.jsonl); a rollback deploys its prior_ref through $PLAY_NAME"
  RC=0
  for G in $MEMBERS; do
    _who="$G"; [ -z "$NODE" ] || _who="$NODE"
    _rows="$(ansible_read "$_who" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null)" && _rc=0 || _rc=$?
    pl_rows="$_rows" pl_mode="$PLAY_MODE" pl_comp="$COMP" "$PY" -c "import json, os
$play_short_py
for host, l, r in rows(os.environ['pl_rows']):
    if 'NO_LEDGER' in l or not isinstance(r, dict):
        print('%s: no %s ledger' % (host, os.environ['pl_comp'])); continue
    if os.environ['pl_mode'] == 'status':
        print('%s: runs %s (%s %s)' % (host, short(r.get('ref')), r.get('action') or '', r.get('ts') or ''))
    else:
        print('%s: %s %s %s (prior %s)' % (host, r.get('ts') or '', r.get('action') or '', short(r.get('ref')), short(r.get('prior_ref'))))
" | while IFS= read -r l; do note "$l"; done
    if [ "$_rc" != 0 ]; then note "$G: ledger read FAILED (exit $_rc)"; RC=1; fi
  done
  exit $RC
fi
if [ "$PLAY_MODE" = rollback ]; then
  note "rolling $COMP on $NAME back to each host's previous image, through $PLAY_NAME (its order and its verification)"
  MOVED=0
  [ "$DRY" = 1 ] || confirm_run
  # The ladder judges what is deployed; this goes back to what ran before.
  export GOAT_LADDER_CHECKED=1
  for G in $MEMBERS; do
    _want="$(grep -E "^${VAR}:" "$REPO/ops/ansible/group_vars/$G/pins.yml" 2>/dev/null | sed -E 's/^[^:]+:[[:space:]]*"?//; s/"?[[:space:]]*$//' || true)"
    if [ -z "$_want" ]; then
      note "$G: no $VAR in its pins.yml — $COMP was never deployed here, nothing rolled back, skipping"; continue
    fi
    if [ "$DRY" = 1 ]; then
      _vars="$("$PY" -c 'import json,sys; print(json.dumps({sys.argv[1]: "<prior_ref>", "rollback_row_action": "rollback"}))' "$VAR")"
      note "$G: DRY: would read /var/lib/goat/$LEDGER/deploy-history.jsonl on $G, take the one prior_ref its hosts name, and run"
      note "$G: DRY: (cd ops/ansible && ../scripts/with-aws $AWS_PROFILE_DEPLOY -- ../scripts/ansible-preflight.sh $INV$PLAY_INV $PLAY_WORD ${TARGET_FLAG}$G${GROUP_LIMIT:+ -l $G}${ROUTER_VARS[*]:+ ${ROUTER_VARS[*]}} -e '$_vars'${NODE:+ -l $NODE})"
      continue
    fi
    [ "$TRANSPORT_KIND" != door ] || [ "$WROTE" = 0 ] || open_door || true
    # One machine: the group's other hosts say which image an earlier rollback took them to.
    OTHERS=""; OTHERS_ROWS=""
    if [ -n "$NODE" ]; then
      confirm_hosts "$G" "" "$READONLY_AWS_MODE" && _rc=0 || _rc=$?
      [ "$_rc" != 2 ] || [ -n "$ROLL_TO" ] || die "GB-554 $G: the names of its other hosts could not be read, so it is not known which image the group was rolled back to. Name the image with --to <image>@sha256:<digest>; nothing moved"
      for _h in $CARRY $DOWN $WRONG; do [ "$_h" = "$NODE" ] || OTHERS="$OTHERS $_h"; done
      _read=""; for _h in $CARRY; do [ "$_h" = "$NODE" ] || _read="$_read $_h"; done
      [ -z "$_read" ] || OTHERS_ROWS="$(ansible_read "$(comma_list "$_read")" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null || true)"
    fi
    may_roll "$G" && _may=0 || _may=$?
    case "$_may" in 1) continue ;; 2) RC=1; break ;; esac
    BEFORE="$(ansible_read "$WHO" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null)" \
      || die "GB-554 $G: the ledgers could not be read, so the earlier image is not known; nothing moved"
    # The one earlier image: every host's newest row a deploy (or a pending one),
    # all naming the same prior_ref. Anything else is refused by name.
    TARGET="$(pl_to="$ROLL_TO" pl_others="$OTHERS_ROWS" pl_rows="$BEFORE" pl_comp="$COMP" pl_grp="$G" "$PY" -c "import json, os, sys
$play_short_py
comp, grp = os.environ['pl_comp'], os.environ['pl_grp']
rs = [x for x in rows(os.environ['pl_rows'])]
if not rs: sys.exit('%s: no host answered with a ledger row, so there is no earlier %s image to go back to' % (grp, comp))
to = os.environ['pl_to']
if to:
    # The operator named the image: only one that a ledger of this group names, so no
    # image runs here that was not deployed to the group before.
    has = {}
    for host, l, r in rs + rows(os.environ['pl_others']):
        for x in ((r.get('ref'), r.get('prior_ref')) if isinstance(r, dict) else ()):
            if '@' in str(x or ''): has[(repo(x), digest(x))] = x
    if (repo(to), digest(to)) not in has: sys.exit('%s: --to %s is not an image a ledger of this group names (they name %s)' % (grp, short(to), ', '.join(sorted(short(x) for x in has.values())) or 'none'))
    print(to); sys.exit()
priors = set()
for host, l, r in rs:
    r = r if isinstance(r, dict) else {}
    a, p = r.get('action') or '', r.get('prior_ref') or ''
    if a == 'rollback': sys.exit('%s: its newest %s row is already a rollback (to %s); a second would go back to the image it left. Deploy the pin to go forward, or deploy the earlier pin you want' % (host, comp, short(r.get('ref'))))
    if a not in ('deploy', 'pending'): sys.exit('%s: its newest %s ledger row is not a deploy (%s)' % (host, comp, l[:140]))
    if not p or p == 'null': sys.exit('%s: its newest %s row names no prior_ref, so there is no earlier image recorded' % (host, comp))
    priors.add(p)
if len(priors) != 1:
    sys.exit('%s: the hosts go back to different images (%s); a rollback moves a site to one. Deploy the earlier pin instead' % (grp, ', '.join('%s -> %s' % (h, short((r or {}).get('prior_ref'))) for h, l, r in rs)))
print(priors.pop())
" 2>&1)" || die "GB-554 $TARGET; nothing moved"
    if [ -n "$NODE" ]; then
      _split="$(pl_rows="$OTHERS_ROWS" pl_others="$OTHERS" pl_want="$TARGET" pl_node="$NODE" pl_to="$ROLL_TO" "$PY" -c "import json, os
$play_short_py
want, node, seen, moved, unread, on = os.environ['pl_want'], os.environ['pl_node'], {}, [], [], set()
for host, l, r in rows(os.environ['pl_rows']):
    if isinstance(r, dict) and r.get('ref'): seen[host] = r
for h in os.environ['pl_others'].split():
    if h not in seen: unread.append(h)
    elif seen[h].get('action') == 'rollback':
        on.add(digest(seen[h]['ref']))
        if digest(seen[h]['ref']) != digest(want): moved.append((h, seen[h]['ref']))
# The others can have been rolled back to two images already: no image agrees with
# both, so the one the operator names is taken.
if moved and not (len(on) > 1 and os.environ['pl_to']):
    print('%s would go back to %s, and %s; the group would run two images. To take %s to the same image, add --to %s' % (
        node, short(want), ', '.join('%s was rolled back to %s' % (h, short(x)) for h, x in moved), node, moved[0][1]))
elif unread and not os.environ['pl_to']:
    print('the ledger of %s could not be read, so it is not known which image the group was rolled back to. Name the image for %s with --to <image>@sha256:<digest> (its own earlier image is %s)' % (', '.join(unread), node, want))
")"
      [ -z "$_split" ] || die "GB-554 $G: $_split; nothing moved"
    fi
    note "$G: back to $("$PY" -c "import json,sys
$play_short_py
print(short(sys.argv[1]))" "$TARGET")"
    [ -z "$DOWN" ] || note "$G: once$DOWN answers, take it to the same image: --group $G --node <host> --to $TARGET"
    _vars="$("$PY" -c 'import json,sys; print(json.dumps({sys.argv[1]: sys.argv[2], "rollback_row_action": "rollback"}))' "$VAR" "$TARGET")"
    LOG="$LOGDIR/goat-rollback-$COMP-$G-$TS.log"
    WROTE=1
    # shellcheck disable=SC2086 # INV is words; the names in it hold no space
    ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
        ../scripts/ansible-preflight.sh $INV$PLAY_INV "$PLAY_WORD" ${TARGET_FLAG}"$G" ${GROUP_LIMIT:+-l "$G"} ${ROUTER_VARS[@]+"${ROUTER_VARS[@]}"} -e "$_vars" ${RB_LIMIT[@]+"${RB_LIMIT[@]}"} ) > "$LOG" 2>&1 && PLAY_RC=0 || PLAY_RC=$?
    RECAP="$(grep -A8 'PLAY RECAP' "$LOG" | grep -E 'ok=' || true)"
    if [ -n "$RECAP" ]; then printf '%s\n' "$RECAP" | while IFS= read -r l; do note "$G: $l"; done; fi
    if [ "$PLAY_RC" != 0 ] || [ -z "$RECAP" ]; then
      note "$G: rollback FAILED: $(grep -E 'fatal:|REFUSE' "$LOG" | head -3 | cut -c1-300 | paste -sd'|' - | sed 's/|/ | /g') — log $LOG"; RC=1
    fi
    reconfirm "$G"
    ROWS="$(ansible_read "$WHO" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null)" && LEDGER_RC=0 || LEDGER_RC=$?
    ROWS="$(confirmed_rows "$CARRY" <<< "$ROWS")"
    _said="$(pl_rows="$ROWS" pl_before="$BEFORE" pl_want="$TARGET" pl_hosts="$MOVING" "$PY" -c "import json, os
$play_short_py
before, want, seen = set(os.environ['pl_before'].splitlines()), os.environ['pl_want'], set()
for host, l, r in rows(os.environ['pl_rows']):
    seen.add(host); r = r if isinstance(r, dict) else {}
    if r.get('action') == 'rollback' and r.get('ref') == want and l not in before:
        print('OK %s: rolled back: %s -> %s' % (host, short(r.get('prior_ref')), short(r.get('ref'))))
    else:
        print('NO %s: NOT rolled back — ledger tail: %s' % (host, (l.split('>>', 1)[1] if '>>' in l else l).strip()[:140]))
for h in os.environ['pl_hosts'].split():
    if h not in seen: print('NO %s: NOT confirmed — its name or its ledger row could not be confirmed after the play' % h)
")"
    if [ -n "$_said" ]; then printf '%s\n' "$_said" | while IFS= read -r l; do note "${l#?? }"; done; fi
    if printf '%s\n' "$_said" | grep -q '^NO '; then RC=1; fi
    if [ "$LEDGER_RC" != 0 ]; then note "$G: ledger read FAILED (exit $LEDGER_RC)"; RC=1; fi
    # One machine moved: say it when the group is not on one image now.
    if [ -n "$NODE" ] && printf '%s\n' "$_said" | grep -q '^OK '; then
      _mix="$(pl_rows="$OTHERS_ROWS" pl_others="$OTHERS" pl_node="$NODE" pl_want="$TARGET" "$PY" -c "import json, os
$play_short_py
on = {os.environ['pl_node']: os.environ['pl_want']}
for host, l, r in rows(os.environ['pl_rows']):
    if isinstance(r, dict) and r.get('ref'): on[host] = r['ref']
if len({digest(x) for x in on.values()}) > 1:
    print(', '.join('%s %s' % (h, short(on[h]) if h in on else 'not read') for h in sorted(set(on) | set(os.environ['pl_others'].split()))))
")"
      [ -z "$_mix" ] || note "$G: its hosts are on different images now: $_mix"
    fi
    MOVED=$((MOVED + $(printf '%s\n' "$_said" | grep -c '^OK ' || true)))
  done
  if [ "$DRY" = 1 ]; then note "$COMP on $GOATNET: DRY: nothing was read or changed"; exit 0; fi
  if [ "$MOVED" = 0 ] && [ "$RC" = 0 ]; then note "$COMP on $GOATNET: nothing was rolled back — no group had a host"; RC=1; fi
  if [ "$RC" = 0 ]; then note "$COMP on $GOATNET: $(rolled_who) is on the image before, verified by $PLAY_NAME; the pin still names the one it left"
  else note "$COMP on $GOATNET: NOT rolled back everywhere (see above)"; fi
  exit $RC
fi
if [ "$RELEASE_MODE" = rollback ]; then
  note "rolling $COMP (artifact_type=release) to the previous file on $(rolled_who) of $NAME"
  MOVED=0
  [ "$DRY" = 1 ] || confirm_run
  # The ladder judges what is deployed; this goes back to what ran before.
  export GOAT_LADDER_CHECKED=1
  for G in $MEMBERS; do
    RB_VARS="-e release_file_component=$COMP -e release_file_ledger=$LEDGER -e release_file_rollback=true"
    RB_PLAY=()
    # A group that does not pin the component had nothing deployed by deploy, so it
    # has nothing to go back to.
    _want="$(grep -E "^${VAR}:" "$REPO/ops/ansible/group_vars/$G/pins.yml" 2>/dev/null | sed -E 's/^[^:]+:[[:space:]]*"?//; s/"?[[:space:]]*$//' || true)"
    if [ -z "$_want" ]; then
      note "$G: no $VAR in its pins.yml — $COMP was never deployed here, nothing rolled back, skipping"; continue
    fi
    if [ "$CARRIED" = 1 ]; then
      # Its play is in the archive, the pin's: verified again first.
      _got="$(release_fetch "$_want")"
      [ -n "$(release_field "$_got" play)" ] || die "$G: $(release_field "$_got" refused)"
      # As JSON: a path is one value, whatever it holds.
      RB_PLAY=(-e "$(release_field "$_got" play | "$PY" -c 'import json,sys; print(json.dumps({"release_play": sys.stdin.read().rstrip("\n")}))')")
    fi
    if [ "$DRY" = 1 ]; then
      note "$G: DRY: (cd ops/ansible && ../scripts/with-aws $AWS_PROFILE_DEPLOY -- ../scripts/ansible-preflight.sh $INV$PLAY_INV $PLAY_WORD ${TARGET_FLAG}$G${GROUP_LIMIT:+ -l $G}${ROUTER_VARS[*]:+ ${ROUTER_VARS[*]}} $RB_VARS${RB_PLAY[*]:+ ${RB_PLAY[*]}}${NODE:+ -l $NODE})"
      note "$G: DRY: would read /var/lib/goat/$LEDGER/deploy-history.jsonl on $G and require a rollback row"
      continue
    fi
    LOG="$LOGDIR/goat-rollback-$COMP-$G-$TS.log"
    [ "$TRANSPORT_KIND" != door ] || [ "$WROTE" = 0 ] || open_door || true
    may_roll "$G" && _may=0 || _may=$?
    case "$_may" in 1) continue ;; 2) RC=1; break ;; esac
    # The rows before the play: a rollback row that was there already is not this run's.
    BEFORE="$(ansible_read "$WHO" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null || true)"
    WROTE=1
    # shellcheck disable=SC2086 # INV and RB_VARS are words; the names in them hold no space
    ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
        ../scripts/ansible-preflight.sh $INV$PLAY_INV "$PLAY_WORD" ${TARGET_FLAG}"$G" ${GROUP_LIMIT:+-l "$G"} ${ROUTER_VARS[@]+"${ROUTER_VARS[@]}"} $RB_VARS ${RB_PLAY[@]+"${RB_PLAY[@]}"} ${RB_LIMIT[@]+"${RB_LIMIT[@]}"} ) > "$LOG" 2>&1 && PLAY_RC=0 || PLAY_RC=$?
    RECAP="$(grep -A8 'PLAY RECAP' "$LOG" | grep -E 'ok=' || true)"
    if [ -z "$RECAP" ] && grep -q 'skipping: no hosts matched' "$LOG"; then
      note "$G: no host of this group in the loaded inventories (declared, not built?) — nothing rolled back, skipping"; continue
    fi
    if [ -n "$RECAP" ]; then printf '%s\n' "$RECAP" | while IFS= read -r l; do note "$G: $l"; done; fi
    if [ "$PLAY_RC" != 0 ] || [ -z "$RECAP" ]; then
      note "$G: rollback FAILED — log $LOG"; grep -n -E 'fatal:|REFUSE' "$LOG" | head -3 | sed 's/^/      /'; RC=1
    fi
    # Each host's own ledger says whether it moved, a failed play included.
    reconfirm "$G"
    ROWS="$(ansible_read "$WHO" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2>/dev/null)" && LEDGER_RC=0 || LEDGER_RC=$?
    ROWS="$(confirmed_rows "$CARRY" <<< "$ROWS")"
    _said="$(rb_hosts="$MOVING" rb_rows="$ROWS" rb_before="$BEFORE" "$PY" -c '
import json, os
def short(r):
    n, sep, h = r.partition("@sha256:")
    n = r.split("@")[0].rsplit("/", 1)[-1]
    return n + "@sha256:" + h[:12] if sep else r
seen, before = set(), set(os.environ["rb_before"].splitlines())
for line in os.environ["rb_rows"].splitlines():
    if not line.strip(): continue
    host = line.split()[0]; seen.add(host)
    try: row = json.loads(line[line.index("{"):line.rindex("}") + 1])
    except ValueError: row = {}
    if row.get("action") == "rollback" and line in before:
        print("NO %s: NOT rolled back — this run wrote no ledger row; its newest is an earlier rollback (%s)" % (host, row.get("ts") or ""))
    elif row.get("action") == "rollback":
        print("OK %s: rolled back: %s -> %s" % (host, short(str(row.get("prior_ref") or "")), short(str(row.get("ref") or ""))))
    else:
        tail = (line.split(">>", 1)[1] if ">>" in line else line).strip()[:140]
        print("NO %s: NOT rolled back — ledger tail: %s" % (host, tail))
for h in os.environ["rb_hosts"].split():
    if h not in seen: print("NO %s: NOT confirmed — its name or its ledger row could not be confirmed after the play" % h)
')"
    if [ -n "$_said" ]; then printf '%s\n' "$_said" | while IFS= read -r l; do note "${l#?? }"; done; fi
    if printf '%s\n' "$_said" | grep -q '^NO '; then RC=1; fi
    if [ "$LEDGER_RC" != 0 ]; then note "$G: ledger read FAILED (exit $LEDGER_RC)"; RC=1; fi
    MOVED=$((MOVED + $(printf '%s\n' "$_said" | grep -c '^OK ' || true)))
  done
  if [ "$DRY" = 1 ]; then note "$COMP on $GOATNET: DRY: nothing was read or changed"; exit 0; fi
  if [ "$MOVED" = 0 ] && [ "$RC" = 0 ]; then note "$COMP on $GOATNET: nothing was rolled back — no group had a host"; RC=1; fi
  if [ "$RC" = 0 ]; then note "$COMP on $GOATNET: $(rolled_who) is on the file before; the pin still names the one it left"
  else note "$COMP on $GOATNET: NOT rolled back everywhere (see above)"; fi
  exit $RC
fi
if [ "$VERIFY_ONLY" = 0 ] && [ "$DRY" = 0 ]; then confirm_run; fi
for G in $MEMBERS; do
  PINFILE="$REPO/ops/ansible/group_vars/$G/pins.yml"
  # `|| true`: a component with no pin line in this group (declared absent in
  # the pins, or never rendered) is "nothing declared", not a silent exit 1 —
  # under set -e a failed grep here ended the run with no message at all
  # (found by goatbuilder's parity gate).
  WANT="$(grep -E "^${VAR}:" "$PINFILE" 2>/dev/null | sed -E 's/^[^:]+:[[:space:]]*"?//; s/"?[[:space:]]*$//' || true)"
  [ -n "$WANT" ] || { note "$G: no $VAR in $PINFILE — nothing declared, skipping"; continue; }
  WANT_DIGEST="${WANT##*@}"
  LOG="$LOGDIR/goat-deploy-$COMP-$G-$TS.log"
  # What is played on and read back: the group, or the one machine of it.
  WHO="$G"; LIMIT=(); if [ -n "$NODE" ]; then WHO="$NODE"; LIMIT=(-l "$NODE"); fi
  RVARS="$(release_vars "$G")"
  if [ -n "$RVARS" ]; then EXTRA_VARS=(-e "@$RVARS"); else EXTRA_VARS=(); fi
  if [ "$VERIFY_ONLY" = 0 ]; then
    # Show the ref with ghcr_org resolved (GHCR_ORG, else the organisation the
    # checkout declares), so the note does not read like an unrendered/broken
    # variable. Ansible still renders the real value at apply time from the
    # goatnet's group_vars.
    SHOWN="$WANT"
    [ -z "$IMAGE_ORG" ] || SHOWN="$(printf '%s' "$WANT" | sed "s#{{ ghcr_org }}#${IMAGE_ORG}#g")"
    note "$G: deploying $SHOWN"
    if [ "$DRY" = 1 ]; then
      if [ "$RELEASE" = 0 ] && [ -f "$REPO/ops/ansible/ghcr-pull-preflight.yml" ]; then
        note "DRY: first (cd ops/ansible && ../scripts/with-aws $AWS_PROFILE_DEPLOY -- ../scripts/ansible-preflight.sh $INV$PLAY_INV ghcr-pull-preflight.yml -e target=$G -e ghcr_preflight_var=$VAR ${LIMIT[*]:--l $G}) > $LOGDIR/goat-deploy-$COMP-$G-$TS-ghcr.log"
      fi
      note "DRY: (cd ops/ansible && ../scripts/with-aws $AWS_PROFILE_DEPLOY -- ../scripts/ansible-preflight.sh $INV$PLAY_INV $PLAY_WORD ${TARGET_FLAG}$G${GROUP_LIMIT:+ -l $G}${ROUTER_VARS[*]:+ ${ROUTER_VARS[*]}}${EXTRA_VARS[*]:+ ${EXTRA_VARS[*]}}${LIMIT[*]:+ ${LIMIT[*]}}) > $LOG"
    else
      # confirm_run has just opened the door for the first group.
      [ "$TRANSPORT_KIND" != door ] || [ "$WROTE" = 0 ] || open_door || note "$G: door to $NAME did not re-open${DOOR_WHY:+: $DOOR_WHY}"
      may_play "$G" && _may=0 || _may=$?
      case "$_may" in 1) RC=1; continue ;; 2) RC=1; break ;; esac
      WROTE=1
      run_play() {
        # shellcheck disable=SC2086 # INV and PLAY_INV are words; the names in them hold no space
        ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
            ../scripts/ansible-preflight.sh $INV$PLAY_INV "$PLAY_WORD" ${TARGET_FLAG}"$G" ${GROUP_LIMIT:+-l "$G"} ${ROUTER_VARS[@]+"${ROUTER_VARS[@]}"} ${EXTRA_VARS[@]+"${EXTRA_VARS[@]}"} ${LIMIT[@]+"${LIMIT[@]}"} ) > "$1" 2>&1 \
          && DEPLOY_RC=0 || DEPLOY_RC=$?
      }
      # Before the component's play changes a host: each target host logs in to
      # ghcr.io and reads $VAR's pinned image (ops/ansible/ghcr-pull-preflight.yml).
      # A host the registry refuses fails here in seconds with GB-683, with nothing
      # on it changed and mgmt-host-compose-watch not paused. A release artifact
      # pulls no image; a tree without the play skips the read and says so.
      if [ "$RELEASE" = 0 ] && [ -f "$REPO/ops/ansible/ghcr-pull-preflight.yml" ]; then
        GHCR_LOG="$LOGDIR/goat-deploy-$COMP-$G-$TS-ghcr.log"
        # Limited to the group, or to the --node machine, so the gates in
        # ansible-preflight.sh (the rehearsal gate among them) judge these hosts.
        ghcr_read() {
          READ_LIMIT=(-l "$G"); [ "${#LIMIT[@]}" -eq 0 ] || READ_LIMIT=("${LIMIT[@]}")
          # shellcheck disable=SC2086 # INV and PLAY_INV are words; the names in them hold no space
          ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
              ../scripts/ansible-preflight.sh $INV$PLAY_INV ghcr-pull-preflight.yml -e "target=$G" -e "ghcr_preflight_var=$VAR" "${READ_LIMIT[@]}" ) > "$GHCR_LOG" 2>&1 \
            && GHCR_RC=0 || GHCR_RC=$?
        }
        ghcr_recap() { sed -n '/PLAY RECAP/,$p' "$GHCR_LOG" | grep -E ' ok=[0-9]' || true; }
        ghcr_read
        # Only a dropped connection is read again: a read in which any host was refused
        # stands as it is, so a host refused on the first read never passes as unreachable
        # on the second.
        if [ "$GHCR_RC" != 0 ] && [ "${GOAT_DEPLOY_TRANSPORT_RETRY:-1}" != 0 ] && transport_failed "$GHCR_LOG" \
            && ! grep -qE 'failed=[1-9]' <<< "$(ghcr_recap)"; then
          note "$G: the connection dropped during the image read (log $GHCR_LOG); re-opening the transport and reading once more"
          [ "$TRANSPORT_KIND" != door ] || open_door || true
          may_play "$G" && _may=0 || _may=$?
          case "$_may" in 1) RC=1; continue ;; 2) RC=1; break ;; esac
          mv "$GHCR_LOG" "$GHCR_LOG.first"
          ghcr_read
        fi
        # A read that failed only because hosts were unreachable does not stop the play:
        # the read covers every host of the group (or the --node machine), and a play
        # with literal hosts acts on fewer of them; the play reports an unreachable host
        # of its own as before. Any other failure, a refusal on any host (the group's
        # hosts share its pin) among them, fails the group with its play not run. Every
        # row of the recap is read, however many hosts the group has.
        GHCR_RECAP="$(ghcr_recap)"
        if [ "$GHCR_RC" != 0 ] && [ -n "$GHCR_RECAP" ] && ! printf '%s' "$GHCR_RECAP" | grep -qE 'failed=[1-9]' \
            && printf '%s' "$GHCR_RECAP" | grep -qE 'unreachable=[1-9]'; then
          note "$G: a host was unreachable during the image read, and no host was refused; the play runs and reports its own hosts — log $GHCR_LOG"
        elif [ "$GHCR_RC" != 0 ]; then
          note "$G: a target host cannot read $COMP's pinned image, so its play did not run and nothing changed — log $GHCR_LOG"
          { grep -oE 'GB-683: [^"]*|fatal:.*|REFUSE.*' "$GHCR_LOG" | head -3 | cut -c1-400 | sed 's/^/      /'; } || true
          RC=1; continue
        fi
      elif [ "$RELEASE" = 0 ]; then
        note "$G: this tree has no ops/ansible/ghcr-pull-preflight.yml; the hosts' read of the pinned image is skipped"
      fi
      run_play "$LOG"
      # A dropped connection, not a failed task: re-open the door (door transport)
      # and run the play once more. The play is idempotent, so a second run after
      # a partial one converges the same way (GOAT_DEPLOY_TRANSPORT_RETRY=0: off).
      if [ "$DEPLOY_RC" != 0 ] && [ "${GOAT_DEPLOY_TRANSPORT_RETRY:-1}" != 0 ] && transport_failed "$LOG"; then
        note "$G: the connection dropped (log $LOG); re-opening the transport and running the play once more"
        [ "$TRANSPORT_KIND" != door ] || open_door || true
        may_play "$G" "its play had started and did not run again (log $LOG)" && _may=0 || _may=$?
        case "$_may" in 1) RC=1; continue ;; 2) RC=1; break ;; esac
        mv "$LOG" "$LOG.first"
        run_play "$LOG"
      fi
      RECAP="$(grep -A8 'PLAY RECAP' "$LOG" | grep -E 'ok=' || true)"
      printf '%s\n' "$RECAP" | sed 's/^/      /'
      # A declared member group with no host in the loaded inventories (a site
      # declared in fleet-pins but not built yet, e.g. one whose
      # instance id is still TBD) runs no play. That is not a failed deploy; say
      # what it is and move on, rather than exiting 1 on a deploy that landed.
      if [ -z "$RECAP" ] && grep -q 'skipping: no hosts matched' "$LOG"; then
        note "$G: no host of this group in the loaded inventories (declared, not built?) — nothing deployed, skipping"; continue
      fi
      # A nonzero exit is a failed deploy even when a clean recap printed (#1545).
      if [ "$DEPLOY_RC" != 0 ] || [ -z "$RECAP" ] || printf '%s' "$RECAP" | grep -qE 'unreachable=[1-9]|failed=[1-9]'; then
        # fatal: lines from the play, and the wrapper's own refusal (a stale
        # checkout is refused by ansible-preflight before any play runs, and
        # that refusal used to stay in the log file, unread).
        note "$G: deploy FAILED — log $LOG"; grep -n -E 'fatal:|REFUSE' "$LOG" | head -3 | sed 's/^/      /'; RC=1; continue
      fi
    fi
    # The play after the component's own, on the same group and hosts, once
    # that play has landed.
    THEN_PLAY=""
    case " $THEN_ACME " in *" $G "*) THEN_PLAY="$THEN_ACME_PLAY" ;; esac
    case " $THEN_LAN " in *" $G "*) THEN_PLAY="$THEN_LAN_PLAY" ;; esac
    case "$THEN_PLAY" in
      ?*)
        THEN_LOG="$LOGDIR/goat-deploy-$COMP-$G-$TS-then.log"
        # The then-play targets the group by -e: limit it to the group too, or
        # to the --node machine when one is named.
        THEN_LIMIT=(-l "$G"); [ "${#LIMIT[@]}" -eq 0 ] || THEN_LIMIT=("${LIMIT[@]}")
        if [ "$DRY" = 1 ]; then
          note "DRY: then $THEN_PLAY: (cd ops/ansible && ../scripts/with-aws $AWS_PROFILE_DEPLOY -- ../scripts/ansible-preflight.sh $INV $THEN_PLAY -e target=$G ${LIMIT[*]:--l $G}) > $THEN_LOG"
        else
          note "$G: then $THEN_PLAY, for $COMP's router"
          # shellcheck disable=SC2086 # INV is words; the names in it hold no space
          ( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
              ../scripts/ansible-preflight.sh $INV "$THEN_PLAY" -e "target=$G" "${THEN_LIMIT[@]}" ) > "$THEN_LOG" 2>&1 && THEN_RC=0 || THEN_RC=$?
          THEN_RECAP="$(grep -A8 'PLAY RECAP' "$THEN_LOG" | grep -E 'ok=' || true)"
          printf '%s\n' "$THEN_RECAP" | sed 's/^/      /'
          if [ "$THEN_RC" != 0 ] || [ -z "$THEN_RECAP" ] || printf '%s' "$THEN_RECAP" | grep -qE 'unreachable=[1-9]|failed=[1-9]'; then
            # The component's ledger is still read below; the run is not converged.
            note "$G: $THEN_PLAY FAILED — log $THEN_LOG"; grep -n -E 'fatal:|REFUSE' "$THEN_LOG" | head -3 | sed 's/^/      /'; RC=1
          fi
        fi ;;
    esac
  fi
  # verify: the newest ledger row on every host of the group names the digest the pin carries
  # served-payloads.py imports PyYAML: the interpreter chosen once above (#2120).
  served_py="$PY"
  # Served payloads (goat-get, goat-docs): the releases the surface serves are
  # versioned by role vars, not by its image; the ledger row records them and
  # served-payloads.py judges them against main (goatbuilder calls the same module).
  served_want="$("$served_py" "$HERE/served-payloads.py" declared --repo "$REPO" --ledger "$LEDGER" --group "$G" 2>&1)" && served_rc=0 || served_rc=$?
  served_note=""
  if [ "$served_rc" != 0 ]; then served_note=" and served payloads UNRESOLVED ($served_want)"
  elif [ -n "$served_want" ] && [ "$served_want" != "{}" ]; then served_note=" and served payloads $served_want"; fi
  if [ "$DRY" = 1 ]; then
    note "DRY: would read /var/lib/goat/$LEDGER/deploy-history.jsonl on $WHO and require ref digest $WANT_DIGEST$served_note"
    if [ "$RELEASE" = 1 ]; then note "DRY: would read the file $COMP runs on each host of $G and require the pin's"; fi
    continue
  fi
  # Hosts in this group that are NOT the declared writer carry this surface by
  # design-absence, so a missing ledger there is the correct state, not drift.
  # The inventory read is also what says which hosts MUST answer: a failed read,
  # or a host that never returns a row, is not convergence (#1545).
  [ "$TRANSPORT_KIND" != door ] || open_door || true
  if ! INVENTORY="$( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES GOAT_AWS_MODE="$READONLY_AWS_MODE" ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
      ansible-inventory $INV --list 2> "$LOG.inventory" )"; then
    note "$G: inventory read FAILED — log $LOG.inventory"; RC=1; continue
  fi
  if ! HOSTSPLIT="$(printf '%s' "$INVENTORY" | WR="$WRITE_ROLE" GRP="$G" GV="$REPO/ops/ansible/group_vars" "$PY" -c '
import glob, json, os, sys, yaml
inv = json.load(sys.stdin); want = os.environ["WR"].upper(); grp = os.environ["GRP"]
meta = (inv.get("_meta") or {}).get("hostvars") or {}
hosts, seen, todo = [], set(), [grp]
while todo:  # the group and its child groups, as an ansible pattern targets them
    g = todo.pop()
    if g in seen:
        continue
    seen.add(g)
    entry = inv.get(g) or {}
    hosts += [h for h in entry.get("hosts") or [] if h not in hosts]
    todo += entry.get("children") or []
if os.environ["WR"].startswith("host:"):
    # push::one_host: group_vars/<group>/*.yml in name order (a later file wins),
    # then group_vars/all.yml. Unset, empty or templated cannot be read here.
    var, value = os.environ["WR"][5:], None
    for f in sorted(glob.glob(os.path.join(os.environ["GV"], grp, "*.yml"))):
        d = yaml.safe_load(open(f)) or {}
        if isinstance(d, dict) and var in d:
            value = d[var]
    if value is None and os.path.exists(os.path.join(os.environ["GV"], "all.yml")):
        value = (yaml.safe_load(open(os.path.join(os.environ["GV"], "all.yml"))) or {}).get(var)
    host = value.strip() if isinstance(value, str) else ""
    if not host or "{{" in host:
        sys.stderr.write("%s for %s cannot be read from the checkout (unset, empty or templated)\n" % (var, grp)); sys.exit(3)
    if host not in hosts:
        sys.stderr.write("%s for %s names %s, which is not a host of %s in the loaded inventories\n" % (var, grp, host, grp)); sys.exit(3)
    skip = [h for h in hosts if h != host]
else:
    skip = [h for h in hosts if want and str(meta.get(h, {}).get("router_role", "A")).upper() != want]
print(" ".join(h for h in hosts if h not in skip))
print(" ".join(skip))
' 2>"$LOG.hostsplit")"; then
    if [ -s "$LOG.hostsplit" ]; then note "$G: inventory could not be read — $(tail -1 "$LOG.hostsplit")"; else note "$G: inventory could not be read — log $LOG.inventory"; fi
    RC=1; continue
  fi
  EXPECTED_HOSTS="$(printf '%s\n' "$HOSTSPLIT" | sed -n 1p)"
  SKIP_HOSTS="$(printf '%s\n' "$HOSTSPLIT" | sed -n 2p)"
  if [ -n "$NODE" ]; then
    case " $EXPECTED_HOSTS $SKIP_HOSTS " in *" $NODE "*) ;; *) note "$NODE: NOT converged — $NODE is not a host of $G in the loaded inventories"; RC=1; continue ;; esac
    case " $EXPECTED_HOSTS " in *" $NODE "*) EXPECTED_HOSTS="$NODE" ;; *) EXPECTED_HOSTS="" ;; esac
  fi
  case "$WRITE_ROLE" in
    host:*) PLACEMENT="on one host, ${WRITE_ROLE#host:}=$(printf '%s\n' "$HOSTSPLIT" | sed -n 1p)" ;;
    *) PLACEMENT="single-homed on router_role=$WRITE_ROLE" ;;
  esac
  [ -n "$SKIP_HOSTS" ] && note "$G: $PLACEMENT — not expected on: $SKIP_HOSTS"
  if [ -z "$EXPECTED_HOSTS" ]; then
    note "$G: no host of this group is expected to carry $LEDGER in the loaded inventories — nothing to verify"; continue
  fi
  # A host that is down and does not carry the component changes nothing here; one
  # that carries it, or one with another name, leaves the group not converged.
  confirm_hosts "$G" "$NODE" "$READONLY_AWS_MODE" && IDENTITY_OK=1 || IDENTITY_OK=0
  # Only the confirmed hosts are read, when some are not.
  if [ -z "$NODE" ] && [ -n "$DOWN$AWAY$WRONG" ]; then WHO="$(comma_list "$CONFIRMED")"; fi
  SEENFILE="$LOGDIR/.deploy-$COMP-$G-$TS.seen"; : > "$SEENFILE"
  STANDBYFILE="$LOGDIR/.deploy-$COMP-$G-$TS.standby"; : > "$STANDBYFILE"
  if [ -z "$CONFIRMED" ]; then ROWS=""; LEDGER_RC=0
  else ROWS="$( cd "$REPO/ops/ansible" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES GOAT_AWS_MODE="$READONLY_AWS_MODE" ../scripts/with-aws "$AWS_PROFILE_DEPLOY" -- \
      ansible $INV "$WHO" -m shell -a "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o 2> "$LOG.verify" )" \
    && LEDGER_RC=0 || LEDGER_RC=$?
  fi
  # A row counts only from a host confirmed by name; the others were named above.
  ROWS="$(confirmed_rows "$CONFIRMED" <<< "$ROWS")"
  # A release component's file, as each host has it installed.
  FILE_ROWS=""
  if [ "$RELEASE" = 1 ] && [ -n "$CONFIRMED" ]; then
    FILE_ROWS="$(ansible_read "$WHO" "readlink -e $RELEASE_CURRENT >/dev/null && echo GBFILE \$(uname -m) \$(sha256sum \$(readlink -e $RELEASE_CURRENT)) || echo GBFILE none" -o 2>> "$LOG.verify" || true)"
  fi
  printf '%s\n' "$ROWS" | while IFS= read -r line; do
    [ -n "$line" ] || continue
    host="${line%% *}"
    case " $SKIP_HOSTS " in *" $host "*)
      case "$WRITE_ROLE" in
        host:*) note "$host: skipped — runs $PLACEMENT" ;;
        *) note "$host: skipped — single-homed on router_role=$WRITE_ROLE (ADR 1084 §D3)" ;;
      esac
      continue ;;
    esac
    echo "$host" >> "$SEENFILE"
    # The row must name the digest AND say the deploy finished. rollback-ledger
    # writes "pending" up front and a handler promotes it to "deploy" only for
    # hosts that reached the end of the play — so a refused deploy leaves a row
    # carrying the right digest and the wrong action. Matching the digest alone
    # is what let three false rows read as converged.
    if printf '%s' "$line" | grep -q "$WANT_DIGEST" && printf '%s' "$line" | grep -qE '"action"[[:space:]]*:[[:space:]]*"deploy"'; then
      if [ "$RELEASE" = 1 ]; then
        file_rc=3; file_line="$(printf '%s' "$RELEASE_WHY" | sed -n "s/^$G //p" | head -1)"
        if [ -n "$RVARS" ]; then
          file_line="$(printf '%s\n' "$FILE_ROWS" | awk -v h="$host" '$1==h{print; exit}' | "$GOATBUILDER_BIN" -C "$REPO" release-file judge --vars "$RVARS" 2>/dev/null)" && file_rc=0 || file_rc=$?
        fi
        case "$file_rc" in
          0) note "$host: $file_line" ;;
          1) note "$host: NOT converged — ledger on $WANT_DIGEST, but $file_line"; echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"; continue ;;
          *) note "$host: unknown — ledger on $WANT_DIGEST, but its file was not compared: $file_line"; echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"; continue ;;
        esac
      fi
      served_line="$(printf '%s' "$line" | "$served_py" "$HERE/served-payloads.py" check --repo "$REPO" --ledger "$LEDGER" --group "$G" 2>&1)" && served_rc=0 || served_rc=$?
      if [ "$served_rc" = 0 ]; then
        note "$host: converged on $WANT_DIGEST"
        # if, not `&&`: a component that serves nothing prints nothing, and an
        # `&&` list ending false as the loop body's last command ended the
        # script silently under set -e + pipefail (the hermetic tier caught it).
        if [ -n "$served_line" ]; then note "$host: $served_line"; fi
      else
        note "$host: NOT converged — image on $WANT_DIGEST, but $served_line"
        echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"
      fi
    elif printf '%s' "$line" | grep -q "$WANT_DIGEST"; then
      # A rollback row names the declared digest as its prior_ref: the host was
      # moved AWAY from it, not left mid-play. goatbuilder prints the same words.
      note "$host: $(ndr_line="$line" ndr_digest="$WANT_DIGEST" ndr_tail="$(printf '%s' "$line" | sed -E 's/^[^|]*\| (CHANGED|SUCCESS)[^>]*>>\s*//' | cut -c1-140)" python3 -c '
import json, os
line, d, tail = os.environ["ndr_line"], os.environ["ndr_digest"], os.environ["ndr_tail"]
def short(r):
    n, sep, h = r.partition("@sha256:")
    return n + sep + h[:12] if sep else r
try:
    row = json.loads(line[line.index("{"):line.rindex("}") + 1])
except ValueError:
    row = {}
f = lambda k: str(row.get(k) or "")
if f("action") == "rollback":
    if d in f("ref"):
        print("NOT converged — rolled back TO the declared ref at %s (from %s); a rollback row is not a deploy: deploy it to record convergence" % (f("ts"), short(f("prior_ref"))))
    else:
        print("NOT converged — rolled back from %s to %s at %s; the host is not at the declared ref" % (short(f("prior_ref")), short(f("ref")), f("ts")))
else:
    print("NOT converged — ledger names the ref but the row is not action=deploy (the play did not finish on this host): " + tail)
')"
      echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"
    elif [ "$REPLICATED_STANDBY" = 1 ] && printf '%s' "$line" | grep -q 'NO_LEDGER'; then
      # Judged below, once every host has answered: it may be a streaming standby (GB-373).
      echo "$host" >> "$STANDBYFILE"
    else
      note "$host: NOT converged — ledger tail: $(printf '%s' "$line" | sed -E 's/^[^|]*\| (CHANGED|SUCCESS)[^>]*>>\s*//' | cut -c1-140)"
      echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"
    fi
  done
  # GB-373: a host with no row for a component its primary carries by physical
  # replication counts as converged only when, read live, its postgres-a is in
  # recovery and streaming from a host of this group whose own row names the pin.
  # A promoted standby is not in recovery and needs a row of its own.
  if [ -s "$STANDBYFILE" ]; then
    SB_ROWS="$LOGDIR/.deploy-$COMP-$G-$TS.sbrows"; SB_PROBE="$LOGDIR/.deploy-$COMP-$G-$TS.sbprobe"
    printf '%s\n' "$ROWS" > "$SB_ROWS"
    # With --node, the primary's row was not read above: read the group's.
    if [ -n "$NODE" ]; then
      ansible_read "$G" "tail -n 1 /var/lib/goat/$LEDGER/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER" -o > "$SB_ROWS" 2>> "$LOG.verify" || true
      confirm_hosts "$G" "" "$READONLY_AWS_MODE" || true
    fi
    ansible_read "$G" "$("$PY" "$HERE/lib/standby_judge.py" --print-probe)" -o > "$SB_PROBE" 2>> "$LOG.verify" || true
    for _f in "$SB_ROWS" "$SB_PROBE"; do confirmed_rows "$CONFIRMED" < "$_f" > "$_f.ok" && mv "$_f.ok" "$_f"; done
    "$PY" "$HERE/lib/standby_judge.py" --ledger "$LEDGER" --group "$G" --digest "$WANT_DIGEST" \
        --standbys "$(tr '\n' ' ' < "$STANDBYFILE")" --rows "$SB_ROWS" --probe "$SB_PROBE" > "$SB_PROBE.verdict" \
      || { echo "no	$(head -1 "$STANDBYFILE")	NOT converged — the standby judgment did not run" > "$SB_PROBE.verdict"; }
    while IFS="$(printf '\t')" read -r sb_v sb_h sb_w; do
      [ -n "$sb_h" ] || continue
      note "$sb_h: $sb_w"
      [ "$sb_v" = ok ] || echo FAIL > "$LOGDIR/.deploy-$COMP-$G-$TS.fail"
    done < "$SB_PROBE.verdict"
    rm -f "$SB_ROWS" "$SB_PROBE" "$SB_PROBE.verdict"
  fi
  rm -f "$STANDBYFILE"
  GROUP_OK="$IDENTITY_OK"
  [ -f "$LOGDIR/.deploy-$COMP-$G-$TS.fail" ] && { rm -f "$LOGDIR/.deploy-$COMP-$G-$TS.fail"; GROUP_OK=0; }
  if [ "$LEDGER_RC" != 0 ]; then
    note "$G: ledger read FAILED (exit $LEDGER_RC) — log $LOG.verify"; GROUP_OK=0
  fi
  # Every expected host must answer; silence is not proof. A host that answered with
  # the wrong row was already reported above.
  for h in $EXPECTED_HOSTS; do
    case " $CONFIRMED " in *" $h "*) ;; *) GROUP_OK=0; continue ;; esac  # named above
    grep -qxF "$h" "$SEENFILE" || { note "$h: NOT converged — no ledger row came back from this host"; GROUP_OK=0; }
  done
  rm -f "$SEENFILE"
  if [ "$GROUP_OK" = 1 ]; then VERIFIED=$((VERIFIED + 1)); else RC=1; fi
done
if [ "$DRY" = 0 ] && [ "$RC" = 0 ] && [ "$VERIFIED" = 0 ]; then
  note "$COMP on $GOATNET: nothing was verified — no group had a host expected to carry $LEDGER"; RC=1
fi
# A dry run reads no ledger, so it must not say every ledger agrees.
if [ "$DRY" = 1 ] && [ -n "$DRY_REFUSED" ]; then
  note "$COMP on $GOATNET: DRY: a real run would refuse before any host ($DRY_REFUSED); nothing was read"; exit 1
elif [ "$DRY" = 1 ]; then note "$COMP on $GOATNET: DRY: nothing was read; a real run reads every host's ledger"
elif [ "$RC" = 0 ]; then note "$COMP on $GOATNET: every host's ledger names the declared ref"
else note "$COMP on $GOATNET: NOT converged everywhere (see above)"; fi
exit $RC
