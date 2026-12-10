# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# A synthetic overlay type whose services: list one component of each kind (gate
# J27; docs/design/goatbuilder-build-targets.md section 3.9). join-node phase 13
# deploys each to this machine alone through goatbuilder deploy, and doctor
# --target --live holds the machine to all four:
#   - svc-image, an image whose play is in the tree (a synthetic row; the image is
#     nginx pinned by digest, as the repository's compose files pin it);
#   - svc-sibling, an image whose play is in a synthetic repository at a full
#     commit (source:), run from the copy kept at that commit;
#   - node-exporter, the public opt-in image row, which this goatnet lists;
#   - goat-processors-runner, the public opt-in release row, verified against its
#     Sigstore bundle, its fabric router eclipse/zenoh in a container on this
#     machine, which the VM reaches at QEMU's host address.
# deploy refuses a goatnet whose signed intent does not verify (GB-383), so the
# synthetic goatnet's pins are rendered and its intent signed here by a harness key
# made for this run alone, as tests/common/signed_intent.rs does (es_sign_intent). Last, the goatnet stops opting in to node-exporter, and
# phase 13 is refused before it changes anything (GB-384).
HOST_VARS="platform_family: host-class"
PUBLIC="node-exporter goat-processors-runner"
OPT_IN="node-exporter goat-processors-runner"
ES_IMAGE="nginx:1.30.6-alpine@sha256:583b7f2fce1cdb8da5ad5c39ebd3c33b98b87d493190e548bdee1fa8c619c311"
COMPONENTS="  svc-image:
    var: example_svc_image
    fleet: \"$ES_IMAGE\"
    owns_state: false
    rollback: pin-revert
"
GROUP_PINS="example_svc_image: \"$ES_IMAGE\""
ES_GP_DEB_amd64="goat-processors_0.8.1_amd64.deb"
ES_GP_DEB_arm64="goat-processors_0.8.1_arm64.deb"
ES_GP_DEB="$(eval echo "\$ES_GP_DEB_$VM_ARCH")"
ES_ZENOH_IMAGE="eclipse/zenoh@sha256:157965d71e0bfd0a044d76a985ff0e5c306ad3968929168fb9678cd2a7fec23f"
ES_ZENOH_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
ES_ZENOH="goat-vm-zenoh-$$"
GROUP_VARS="goat_processors_runner_config:
  name: vm-runner
  site: zagros
  tick_ms: 500
  fabric:
    mode: client
    connect: [\"tcp/10.0.2.2:$ES_ZENOH_PORT\"]
  inputs:
    udp:
      - listen: 127.0.0.1:7600
  pipeline:
    - {function: correlate, pack: correlate-assign-time}
    - {function: quality, pack: quality-feed}
  outputs:
    fabric: {peer: zagros, trace: false}"
ES_SIBLING=""; ES_SIBLING_COMMIT=""

# The play of an image component: the pinned image runs as one container, replaced
# only when the pin changes, and the rollback-ledger role writes the row deploy
# reads back. $1 the component, $2 its pin variable.
es_play() {
  cat <<Y
- name: $1
  hosts: "{{ target | mandatory }}"
  become: true
  gather_facts: false
  tasks:
    - name: the pinned image runs as one container
      ansible.builtin.shell: |
        set -eu
        now="\$(docker inspect -f '{{ '{{' }}.Config.Image{{ '}}' }}' example-$1 2>/dev/null || true)"
        [ "\$now" = "{{ $2 }}" ] && exit 0
        docker rm -f example-$1 >/dev/null 2>&1 || true
        docker run -d --restart unless-stopped --name example-$1 "{{ $2 }}" >/dev/null
        echo replaced
      args: {executable: /bin/bash}
      register: es_run
      changed_when: "'replaced' in es_run.stdout"
    - name: the ledger row
      ansible.builtin.include_role:
        name: rollback-ledger
      vars:
        rollback_component: $1
        rollback_artifact_type: image
        rollback_ref: "{{ $2 }}"
Y
}

# Render the synthetic goatnet's pins and sign its intent with a key made for this
# run, as tests/common/signed_intent.rs does: the goatnet names the variable that
# holds its CA's id, each member group declares it, and the CA's public key is the
# checkout's. The key and everything that trusts it are in this run's own clone
# and work directory: it is no goatnet's, no file goatcore ships names it, and it
# is not a release signer (those are compiled into goatbuilder, ADR 1252). The
# private key is made 0600 inside a subshell, signs, and is removed when the
# subshell ends, however it ends; it is never printed. A second signing makes a
# new key.
es_sign_intent() {
  local clone="$1" ca=example-vm-ca g
  # run.sh's placeholder row (svc, fleet null) has no pin to render, so pins would
  # refuse it (GB-365); this type's goatnet does without it.
  python3 - "$clone/ops/pins/fleet-pins.yaml" <<'PY'
import sys
p = sys.argv[1]; t = open(p).read()
t = t.replace("  svc:\n    var: svc_image\n    fleet: null\n", "", 1)
if "ca_id_var" not in t:
    t = t.replace("    members: [", "    ca_id_var: example_ca_id\n    members: [", 1)
open(p, "w").write(t)
PY
  for g in "${ENV}_hosts" "$GROUP"; do
    mkdir -p "$clone/ops/ansible/group_vars/$g"
    printf 'example_ca_id: "%s"\n' "$ca" > "$clone/ops/ansible/group_vars/$g/ca.yml"
  done
  (cd "$clone" && HOME="$WORK/pins-home" "$GB" pins -C "$clone") || return 1
  mkdir -p "$clone/ops/enrollment/public-keys"
  (
    umask 077
    k="$(mktemp "$WORK/intent-key.XXXXXX")"
    trap 'rm -f "$k" "$k.sig"' EXIT
    openssl ecparam -name prime256v1 -genkey -noout -out "$k" 2>/dev/null
    openssl ec -in "$k" -pubout -out "$clone/ops/enrollment/public-keys/$ca.pem" 2>/dev/null
    for d in "$clone"/ops/consistency/intent/*/; do
      [ -f "$d/intent.json" ] || continue
      openssl dgst -sha256 -sign "$k" -out "$k.sig" "$d/intent.json"
      { base64 -w0 < "$k.sig"; printf '\n'; } > "$d/intent.json.sig"
    done
  )
}

type_tree() {
  local clone="$1"
  # The sibling repository: one play, goatcore's roles only.
  ES_SIBLING="$WORK/private/example-sibling"
  mkdir -p "$ES_SIBLING/deploy"
  es_play svc-sibling example_sibling_image > "$ES_SIBLING/deploy/svc-sibling.yml"
  git -C "$ES_SIBLING" init -q
  git -C "$ES_SIBLING" add -A
  git -C "$ES_SIBLING" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "a sibling repository's play"
  ES_SIBLING_COMMIT="$(git -C "$ES_SIBLING" rev-parse HEAD)"
  cat >> "$clone/ops/pins/fleet-pins.yaml" <<Y
  svc-sibling:
    var: example_sibling_image
    fleet: "$ES_IMAGE"
    owns_state: false
    rollback: pin-revert
    source:
      repository: file://$ES_SIBLING
      commit: "$ES_SIBLING_COMMIT"
      play: deploy/svc-sibling.yml
Y
  es_play svc-image example_svc_image > "$clone/ops/ansible/svc-image-deploy.yml"
  mkdir -p "$clone/ops/goatbuilder/overlay/targets"
  cat > "$clone/ops/goatbuilder/overlay/targets/example-services.yaml" <<'Y'
schema: goatbuilder-target/v1
type: example-services
families: [host-class]
services: [svc-image, svc-sibling, node-exporter, goat-processors-runner]
phases:
  - label: the machine itself
    skip: nothing beside its services
Y
  es_sign_intent "$clone"
}

join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

es_router() { docker run -d --name "$ES_ZENOH" -p "127.0.0.1:$ES_ZENOH_PORT:7447" "$ES_ZENOH_IMAGE"; }
es_router_gone() { docker rm -fv "$ES_ZENOH"; }

# Each image service runs its pinned image, node_exporter answers on the machine,
# and the runner's package is the release's.
es_on_machine() {
  vm_ssh "sudo docker inspect -f '{{.Name}} {{.Config.Image}} {{.State.Running}}' example-svc-image example-svc-sibling" || return 1
  vm_ssh 'curl -fsS --max-time 10 http://localhost:9100/metrics | grep -c "^node_"' || return 1
  vm_ssh "dpkg-query -W -f '\${Package} \${Version}\n' goat-processors"
}
es_started() { vm_ssh "sudo docker inspect -f '{{.State.StartedAt}}' example-svc-image example-svc-sibling"; }
# Both containers' start times, read before and after the second phase 13: two of
# them, unchanged. An empty reading fails rather than comparing equal.
es_unchanged() {
  local now; now="$(es_started)" || return 1
  printf 'before: %s\nafter:  %s\n' "$(printf '%s' "$ES_STARTED" | tr '\n' ' ')" "$(printf '%s' "$now" | tr '\n' ' ')"
  [ "$(printf '%s\n' "$now" | grep -c .)" = 2 ] || { echo "not two start times"; return 1; }
  [ "$now" = "$ES_STARTED" ] && echo "the containers were not restarted"
}

# The goatnet stops opting in to node-exporter, in a reviewed change of its pins
# re-signed as before: the type still requires it, so phase 13 is refused first.
es_opt_out_join() {
  # shellcheck disable=SC2153 # CLONE is run.sh's clone of the checkout, not the local clone above
  python3 - "$CLONE/ops/pins/fleet-pins.yaml" <<'PY'
import re, sys
p = sys.argv[1]; t = open(p).read()
t = re.sub(r"(    opt_in: \[)([^\]]*)\]", lambda m: m.group(1) + ", ".join(x.strip() for x in m.group(2).split(",") if x.strip() != "node-exporter") + "]", t, count=1)
open(p, "w").write(t)
PY
  es_sign_intent "$CLONE" || return 1
  git -C "$CLONE" add -A
  git -C "$CLONE" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "vm harness: the goatnet stops opting in to node-exporter"
  git -C "$CLONE" push -q origin HEAD:main
  "${JOIN[@]}" --from 13 --to 13
}

# What the record says of the intent deploy verifies here.
es_intent_note() {
  echo "the synthetic goatnet's intent is signed by a key this harness made for the run, as tests/common/signed_intent.rs does; no goatnet's key and no release signer"
  ls "$WORK"/intent-key.* 2>/dev/null && return 1
  echo "no private key is left in the work directory"
}

# doctor --target --live, held strictly: it exits 0, each of the four services has
# one row that is ok and converged on this machine, and no row is FAIL.
es_doctor_live() {
  local rc=0 out
  out="$("${DOCTOR[@]}" --live 2>&1)" || rc=$?
  printf '%s\n' "$out"
  [ "$rc" = 0 ] || { echo "doctor exited $rc, not 0"; return 1; }
  printf '%s\n' "$out" | python3 -c '
import re, sys
node = sys.argv[1]
lines = sys.stdin.read().splitlines()
fails = [l for l in lines if l.startswith("FAIL  ")]
missing = [c for c in sys.argv[2:] if len([l for l in lines if re.match(r"ok +service %s %s +converged on sha256:[0-9a-f]{64}" % (re.escape(c), re.escape(node)), l)]) != 1]
print("services converged: %d of %d; FAIL rows: %d" % (len(sys.argv[2:]) - len(missing), len(sys.argv[2:]), len(fails)))
for c in missing: print("NOT CONVERGED: " + c)
for l in fails: print("UNEXPECTED: " + l[:160])
sys.exit(0 if not missing and not fails else 1)
' "$NODE" svc-image svc-sibling node-exporter goat-processors-runner && echo "every service converged, nothing failed"
}

type_cases() {
  step intent-by-harness-key 0 "signed by a key this harness made for the run" "no private key is left" -- es_intent_note
  step router 0 -- es_router
  step phase-13 0 "--component svc-image" "--component svc-sibling" "--component node-exporter" "--component goat-processors-runner" "release verified: $ES_GP_DEB" "failed=0" "!fatal:" -- join_13
  step doctor-live 0 "every service converged, nothing failed" "!UNEXPECTED" "!NOT CONVERGED" -- es_doctor_live
  step on-machine 0 "/example-svc-image $ES_IMAGE true" "/example-svc-sibling $ES_IMAGE true" "goat-processors 0.8.1" -- es_on_machine
  ES_STARTED="$(es_started 2>/dev/null || true)"
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  step containers-kept 0 "the containers were not restarted" -- es_unchanged
  step opt-out-refused 2 "GB-384" "it is opt-in, and the goatnet does not list it under opt_in:" "!=== Phase 13" -- es_opt_out_join
  step no-key-left 0 "no private key is left" -- es_intent_note
  step router-gone 0 -- es_router_gone
}
