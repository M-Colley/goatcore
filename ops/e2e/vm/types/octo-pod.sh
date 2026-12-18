# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# octo-pod (design section 3.2): an edge gateway, built by push. Phase 13 installs
# octo-pod's published release, verified against this pin on the operator's
# machine, with ops/ansible/octo-pod-deploy.yml: the package, then octo-pod's own
# bootstrap, init, apply and verify. Then the goatnet's pin moves to the next
# release, and phase 13 updates the pod by push, keeping its identity.
OCTO_POD_PIN="USAREUR-AF/octo-pod@octo-pod-v0.6.0@sha256:9a6db6919fad34486a6643066a30e26b487e7e4f9307ac6b62d61d7dcc86a538"
OCTO_POD_DEB="octo-pod_0.6.0_all.deb"
# The release the pod is updated to: its signed checksums file's digest.
OCTO_POD_NEXT_PIN="USAREUR-AF/octo-pod@octo-pod-v0.6.1@sha256:391463346d3b33132af97e86c33a691b5fcaf9752abea349be84a8902ae22cfa"
OCTO_POD_NEXT_DEB="octo-pod_0.6.1_all.deb"
# The platform family: run.sh --family names it; else host-class on amd64 and
# small-computer on arm64.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
HOST_VARS="platform_family: $VM_FAMILY"
# The site that receives the pod's data; the play refuses a pod with none (GB-653).
GROUP_VARS="octo_pod_receiving_site: $SITE"
# The pod's containers and their images.
VM_MEM=4096
COMPONENTS="  octo-pod:
    var: octo_pod_release
    artifact_type: release
    owns_state: true
    rollback: pin-revert
    fleet: \"$OCTO_POD_PIN\"
    release:
      checksums: SHA256SUMS
      files: {amd64: $OCTO_POD_DEB, arm64: $OCTO_POD_DEB}
      signer: https://github.com/USAREUR-AF/octo-pod/.github/workflows/release.yml"
GROUP_PINS="octo_pod_release: \"$OCTO_POD_PIN\""
# A type that requires an encrypted root reads UNKNOWN for it from the checkout.
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — octo-pod requires an encrypted root")

# Phase 13, and the play's own output, which goatbuilder keeps in the run's logs.
join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# octo-pod 0.6.0 names its Zenoh image by a short name (eclipse/zenoh@sha256:...),
# which podman on a published Ubuntu 24.04 image does not resolve: its own
# registries.conf has no search registries. This VM is given one after the first
# phase 13, in a step of its own, so the record says so.
pod_base() {
  vm_ssh 'sudo mkdir -p /etc/containers/registries.conf.d && printf "unqualified-search-registries = [\"docker.io\"]\n" | sudo tee /etc/containers/registries.conf.d/40-octo-pod-base.conf'
}

# The goatnet's pin moves to the next release, in a change to its own pins committed
# to the run's source of record, as a person would make it; then phase 13 again.
pod_update_join() {
  python3 - "$CLONE" "$GROUP" "$OCTO_POD_PIN" "$OCTO_POD_NEXT_PIN" "$OCTO_POD_DEB" "$OCTO_POD_NEXT_DEB" <<'PY'
import sys
clone, group, old, new, old_deb, new_deb = sys.argv[1:7]
for p in ("%s/ops/pins/fleet-pins.yaml" % clone, "%s/ops/ansible/group_vars/%s/pins.yml" % (clone, group)):
    t = open(p).read()
    assert old in t, p
    open(p, "w").write(t.replace(old, new).replace(old_deb, new_deb))
PY
  git -C "$CLONE" add -A
  git -C "$CLONE" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "vm harness: the pod moves to the next octo-pod release"
  git -C "$CLONE" push -q origin HEAD:main
  join_13
}

# doctor --target --live after the update, held strictly: it exits 1, the node's
# automatic-updates row is ok, and the only rows that are not ok are the ones a cloud
# image's machine fails for its family, beside the end state doctor does not check: on
# host-class the encrypted root, which doctor reads UNKNOWN from the checkout (as for the
# network tap); on small-computer exactly the six small-computer rows that read a board
# the builder made (board, root, primitives, unlock, fips, ssh). Any other FAIL or skip fails.
pod_doctor_updated() {
  local rc=0 out
  out="$("${DOCTOR[@]}" --live 2>&1)" || rc=$?
  printf '%s\n' "$out"
  [ "$rc" = 1 ] || { echo "doctor exited $rc, not 1"; return 1; }
  printf '%s\n' "$out" | python3 -c '
import sys
node = sys.argv[1]
rows = [l for l in sys.stdin.read().splitlines() if l[:6] in ("ok    ", "FAIL  ", "skip  ", "warn  ", "WARN  ")]
bad = [l for l in rows if not l.startswith("ok    ")]
small = sys.argv[2] == "small-computer"
# On small-computer, exactly the rows that read a Pi the builder made, which a VM cannot pass.
vm_cannot = ("board", "root", "primitives", "unlock", "fips", "ssh")
def small_row(l):
    w = l.split()
    return l.startswith("FAIL  small-computer %s " % node) and len(w) > 3 and w[3] in vm_cannot
want_fail = [l for l in bad if (small_row(l) if small else (l.startswith("FAIL  encryption ") and "UNKNOWN" in l))]
want_skip = [l for l in bad if l.startswith("skip  end state ")]
ok_updates = [l for l in rows if l.startswith("ok    automatic security updates %s " % node)]
other = [l for l in bad if l not in want_fail + want_skip]
print("not ok: %d (%s %d, end state not checked %d, other %d); automatic updates ok: %d" % (len(bad), "small-computer rows" if small else "encrypted root UNKNOWN", len(want_fail), len(want_skip), len(other), len(ok_updates)))
for l in other: print("UNEXPECTED: " + l[:160])
sys.exit(0 if len(want_fail) == (len(vm_cannot) if small else 1) and len(ok_updates) == 1 and not other else 1)
' "$NODE" "$VM_FAMILY" && echo "only the rows its family fails on a cloud image are not ok"
}

type_cases() {
  # On the published image as it is, octo-pod's apply cannot get that image: the play
  # fails, and removes the component's current link first, so verify reads no file.
  step phase-13-stock 1 "short-name" "a pod that did not install or converge has no current file" "is removed, so verify reports this host not converged" -- join_13
  step no-current 0 "none" -- vm_ssh 'test ! -e /opt/goat/releases/octo-pod/current && echo none'
  step base-image 0 -- pod_base
  step phase-13 0 "release verified: $OCTO_POD_DEB" "octo-pod-deploy.yml" "octo-pod | verify (octo-pod's own pass or fail)" "failed=0" "!fatal:" -- join_13
  # shellcheck disable=SC2016 # expanded on the VM
  step installed 0 "$OCTO_POD_PIN" "\"artifact_type\": \"release\"" "0.6.0" -- vm_ssh 'cat "$(dirname "$(readlink -e /opt/goat/releases/octo-pod/current)")/.ref"; echo; cat /var/lib/goat/octo-pod/deploy-history.jsonl; dpkg-query --showformat "\${Version}\n" --show octo-pod; sudo octo-pod status'
  # A second run converges what is there and keeps the pod's identity.
  step identity 0 "/etc/octo-pod/inventory.ini" -- vm_ssh 'sudo sh -euc "find /etc/octo-pod -type f | sort > /root/identity.list; test -s /root/identity.list; xargs sha256sum < /root/identity.list | tee /root/identity.sha256"'
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  step identity-kept 0 -- vm_ssh 'sudo sh -euc "sha256sum --quiet -c /root/identity.sha256; find /etc/octo-pod -type f | sort | cmp - /root/identity.list"'
  step verify 0 "pod $NODE" -- vm_ssh 'sudo timeout 600 /opt/octo-pod/bin/octo-pod verify && sudo octo-pod status'
  # The type requires automatic security updates; on this machine they are not enabled.
  step doctor-live 1 "FAIL  automatic security updates $NODE" "not enabled: " "unattended-upgrades.service is masked" -- "${DOCTOR[@]}" --live
  # Updated by push: the next release, verified on the operator's machine, installed
  # over the pod by the same play; octo-pod turns automatic security updates back on
  # after its bootstrap from 0.6.1 (its CHANGELOG, 0.6.1).
  step phase-13-update 0 "release verified: $OCTO_POD_NEXT_DEB" "octo-pod | verify (octo-pod's own pass or fail)" "failed=0" "!fatal:" -- pod_update_join
  # shellcheck disable=SC2016 # expanded on the VM
  step updated 0 "$OCTO_POD_NEXT_PIN" "0.6.1" -- vm_ssh 'cat "$(dirname "$(readlink -e /opt/goat/releases/octo-pod/current)")/.ref"; echo; tail -1 /var/lib/goat/octo-pod/deploy-history.jsonl; dpkg-query --showformat "\${Version}\n" --show octo-pod'
  step identity-kept-updated 0 -- vm_ssh 'sudo sh -euc "sha256sum --quiet -c /root/identity.sha256; find /etc/octo-pod -type f | sort | cmp - /root/identity.list"'
  step verify-updated 0 "pod $NODE" -- vm_ssh 'sudo timeout 600 /opt/octo-pod/bin/octo-pod verify && sudo octo-pod status'
  step doctor-live-updated 0 "ok    automatic security updates $NODE  enabled: unattended-upgrades is installed and enabled" "only the rows its family fails on a cloud image are not ok" "!UNEXPECTED" -- pod_doctor_updated
  step phase-13-updated-again 0 "failed=0" "!fatal:" -- join_13
  step identity-kept-again 0 -- vm_ssh 'sudo sh -euc "sha256sum --quiet -c /root/identity.sha256; find /etc/octo-pod -type f | sort | cmp - /root/identity.list"'
}
