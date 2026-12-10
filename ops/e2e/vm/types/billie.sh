# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# billie (design section 3.4; gate J17): a Billie node, built by push. Phase 13
# installs open-billie's published platform at its pinned, signed release with
# ops/ansible/billie-platform-deploy.yml (the package, then billie's own init,
# apply and verify), and the kid of each sensor the machine declares with
# ops/ansible/billie-kid-deploy.yml (billie's own kid install, configure and
# activate). With no sensor declared it runs no kid; with one, exactly that
# sensor's kid; a second run changes nothing; then doctor --target --live holds
# the machine to its declaration, and warns of a kid that runs undeclared.
VM_TAPS=1
VM_MEM=4096
# The platform family: run.sh --family names it; else host-class on amd64 and
# small-computer on arm64.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
HOST_VARS="platform_family: $VM_FAMILY"
# The public pins' rows, at open-billie 0.3.0's one signed SHA256SUMS.
PUBLIC="billie-platform billie-kid-weather-station-bite"
OPT_IN="billie-platform billie-kid-weather-station-bite"
KID=weather-station-bite
# The sensor: the example kid's one listener, on the VM's extra wired interface,
# documentation addresses (billie network configure gives the link its address).
SENSOR="billie_sensors:
  - {kid: $KID, listener: wx-udp, transport: udp, port: 40100, bind_address: 198.51.100.1, source_cidr: 198.51.100.0/24, interface: tap0, address: 198.51.100.1/24}"
# A type that requires an encrypted root reads UNKNOWN for it from the checkout.
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — billie requires an encrypted root" "not checked: --live reads on each machine of billie which kids run")

# Phase 13, and the plays' own output, which goatbuilder keeps in the run's logs.
join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# The machine's host_vars as given (one commit to the goatnet's checkout, as a
# person would make it), then phase 13.
declare_then_13() {
  printf '%s\n' "$1" > "ops/ansible/host_vars/$NODE.yml"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: $NODE's host_vars" || return 1
  git push -q origin HEAD:main || return 1
  join_13
}

# Every billie-kid unit systemd has on the machine and its state, or "none".
kid_units() {
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh 'u=$(systemctl list-units --all --plain --no-legend --type=service "billie-kid-*" | awk "{print \$1, \$3}"); echo "${u:-none}"'
}

# When the kid's service last started, and the node identity's checksum: a
# second phase 13 must leave both as they were.
kid_since() {
  vm_ssh "systemctl show -p ActiveEnterTimestampMonotonic --value billie-kid-$KID.service; sudo sha256sum /etc/billie/identity/node.yml"
}
kid_since_save() {
  kid_since > "$WORK/since.before" && cat "$WORK/since.before"
}
kid_since_kept() {
  kid_since > "$WORK/since.now" || return 1
  cat "$WORK/since.now"
  cmp "$WORK/since.before" "$WORK/since.now"
}

# doctor --target --live, held on the Billie rows: the type's two rows for the
# node read as given, and no Billie row fails. The machine's other rows (its
# encrypted root on a cloud image, a small computer's board) are printed, not held.
billie_doctor() {
  local out
  out="$("${DOCTOR[@]}" --live 2>&1)" || true
  printf '%s\n' "$out"
  # Names are padded to one width: the row is its first line that starts with the name.
  printf '%s\n' "$out" | grep -E "^ok +billie kids $NODE " | grep -qF -- "$1" || { echo "MISSING: ok billie kids $NODE: $1"; return 1; }
  printf '%s\n' "$out" | grep -E "^ok +billie verify $NODE " | grep -qF "billie verify passes" || { echo "MISSING: ok billie verify $NODE"; return 1; }
  ! printf '%s\n' "$out" | grep -E "^(FAIL|skip) +billie" || { echo "a Billie row is not ok"; return 1; }
  echo "the Billie rows read as declared"
}

type_cases() {
  # No sensor: the platform is installed and verified, and no kid.
  step phase-13-no-sensor 0 "billie-platform-deploy.yml" "billie-platform | verify (the platform's own pass or fail)" "no sensor of $NODE names the kid $KID" "failed=0" "!fatal:" -- join_13
  step no-kid 0 "none" -- kid_units
  step doctor-live-no-sensor 0 "the Billie rows read as declared" -- billie_doctor "no sensor is declared, and no kid runs"
  # One sensor declared: exactly its kid runs.
  step phase-13-one-sensor 0 "billie-kid-deploy.yml" "billie-kid | install the bundle" "failed=0" "!fatal:" -- declare_then_13 "$HOST_VARS
$SENSOR"
  step one-kid 0 "billie-kid-$KID.service active" -- kid_units
  step kid-status 0 "active" -- vm_ssh "sudo /usr/local/bin/billie kid status $KID"
  step doctor-live-one-sensor 0 "the Billie rows read as declared" -- billie_doctor "each declared sensor's kid runs: $KID, and no other kid"
  # A second run changes nothing: the kid is not restarted and the identity is kept.
  step since 0 -- kid_since_save
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  step kept 0 -- kid_since_kept
  # The sensor's declaration removed: join-node never stops a kid, and doctor warns of it.
  step phase-13-undeclared 0 "no sensor of $NODE names the kid $KID" "failed=0" "!fatal:" -- declare_then_13 "$HOST_VARS"
  step doctor-live-undeclared 0 "the Billie rows read as declared" -- billie_doctor "warning: no sensor is declared; and a kid no sensor declares runs: $KID"
}
