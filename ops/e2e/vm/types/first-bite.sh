# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# first-bite (design section 3.2): a decoder on one capture interface. Phase 13 installs
# first-bite's published release, each archive verified against its own GitHub artifact
# attestation by first-bite's release workflow at the pin's tag, with
# ops/ansible/first-bite-deploy.yml: the archive's own install.sh. Then a heartbeat of the
# release's weather-station dictionary, sent on the capture link, is decoded.
# Then the rollback (gate J20): the pin moves to a second attested release, 1.2.0-rc.2,
# which phase 13 verifies and installs; `goatbuilder rollback first-bite` puts 1.1.0
# back from the copy kept on the machine, and it decodes again.
VM_TAPS=1
FB_PIN="USAREUR-AF/first-bite@v1.1.0@sha256:b8776f12584ae4bf283ca647b87c86d21b5e0835ff3ae153c4d8e7d89f4bc499"
FB_amd64="first-bite-1.1.0-x86_64-linux-gnu.tar.gz"
FB_arm64="first-bite-1.1.0-aarch64-linux-gnu.tar.gz"
FB_FILE="$(eval echo "\$FB_$VM_ARCH")"
# The second attested release: v1.2.0-rc.2, its SHA256SUMS's digest.
FB_PIN2="USAREUR-AF/first-bite@v1.2.0-rc.2@sha256:2259c13ee71e79e37d7c35fb4b3e62c3fe6186f965d5fa2bbc8428e18bf466a9"
FB2_amd64="first-bite-1.2.0-rc.2-x86_64-linux-gnu.tar.gz"
FB2_arm64="first-bite-1.2.0-rc.2-aarch64-linux-gnu.tar.gz"
FB_FILE2="$(eval echo "\$FB2_$VM_ARCH")"
# The platform family: run.sh --family names it; else host-class on amd64 and
# small-computer on arm64.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
HOST_VARS="platform_family: $VM_FAMILY
first_bite_interface: tap0
first_bite_dictionary: weather-station"
# doctor --target first-bite --live reads the machine (its release, settings and service).
# On the small-computer family, the machine's board and root rows say the VM is
# not a board the builder made, so doctor exits 1 there while the first-bite row passes.
FB_LIVE_EXIT=0; [ "$VM_FAMILY" != small-computer ] || FB_LIVE_EXIT=1
COMPONENTS="  first-bite:
    var: first_bite_release
    artifact_type: release
    owns_state: true
    rollback: pin-revert
    fleet: \"$FB_PIN\"
    release:
      checksums: SHA256SUMS
      bundle: attestation
      files: {amd64: $FB_amd64, arm64: $FB_arm64}
      signer: https://github.com/USAREUR-AF/first-bite/.github/workflows/release.yml"
GROUP_PINS="first_bite_release: \"$FB_PIN\""

join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# The weather-station dictionary's heartbeat vector, as a UDP datagram on the capture
# link (documentation addresses; the far end is a static neighbour, so it is sent).
fb_feed() {
  vm_ssh 'sudo sh -eu' <<'VM'
ip link set tap0 up
ip -4 addr replace 198.51.100.1/24 dev tap0
ip neigh replace 198.51.100.2 lladdr 02:00:00:00:00:02 dev tap0  # opsec-allow: a synthetic, locally administered neighbour on a VM link
python3 - <<'PY'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
for _ in range(3):
    s.sendto(bytes.fromhex("01000c4b5837000001518060"), ("198.51.100.2", 40100))
PY
sleep 3
tail -n 50 /var/log/first-bite/mind.log
VM
}

type_cases() {
  step phase-13-undeclared 1 "GB-415 first-bite's capture is not declared" -- join_13_with "grep -v ^first_bite_"
  step phase-13 0 "release verified:" "$FB_FILE ($VM_ARCH) sha256" "first-bite-deploy.yml" "first-bite | 5 the service is active and has not restarted" "failed=0" "!fatal:" -- join_13
  # shellcheck disable=SC2016 # expanded on the VM
  step installed 0 "$FB_PIN" "\"artifact_type\": \"release\"" "FIRST_BITE_INTERFACE=tap0" "BITE_DICT_PATH=/etc/first-bite/dictionary" -- vm_ssh 'set -e; cat "$(dirname "$(readlink -e /opt/goat/releases/first-bite/current)")/.ref"; echo; cat /var/lib/goat/first-bite/deploy-history.jsonl; systemctl is-active first-bite; sudo grep -E "^(FIRST_BITE_INTERFACE|BITE_DICT_PATH)=" /etc/first-bite/first-bite.env'
  step decodes 0 '"message_type":"Heartbeat"' -- fb_feed
  step doctor-live "$FB_LIVE_EXIT" "installed and capturing: $FB_FILE is in place" "!FAIL  first-bite $NODE" -- "${DOCTOR[@]}" --live
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  # A dictionary the release does not have: refused before the installer; the running
  # first-bite stays, and no file is current, so verify says not converged.
  step phase-13-no-dictionary 1 "GB-415 the release has no no-such-dictionary" -- join_13_with "sed s/^first_bite_dictionary:.*/first_bite_dictionary:\ no-such-dictionary/"
  step no-current-kept-running 0 "active" -- vm_ssh 'set -e; test ! -e /opt/goat/releases/first-bite/current; systemctl is-active first-bite'
  # A settings file that captures on another interface: GB-416, until it is put right.
  step phase-13-other-interface 1 "GB-416 /etc/first-bite/first-bite.env captures on eth9" -- fb_env_then_13 "s/^FIRST_BITE_INTERFACE=.*/FIRST_BITE_INTERFACE=eth9/"
  step doctor-live-other-interface 1 "captures on eth9, not the declared tap0 (GB-416)" -- "${DOCTOR[@]}" --live
  # The wrong settings, restarted until systemd's start limit refuses the unit, as a
  # machine left on them does: putting them right must still install and start it.
  # shellcheck disable=SC2016 # expanded on the VM
  step start-limit-hit 0 "Start request repeated too quickly" -- vm_ssh 'for i in $(seq 20); do sudo systemctl restart first-bite 2>/dev/null || true; sleep 0.2; done; sudo journalctl -u first-bite --no-pager | grep -m1 "Start request repeated too quickly"'
  step phase-13-put-right 0 "failed=0" "!fatal:" -- fb_env_then_13 "s/^FIRST_BITE_INTERFACE=.*/FIRST_BITE_INTERFACE=tap0/"
  # The rollback: a second release installed, then the one before put back.
  step repin 0 "pinned $FB_PIN2" -- fb_repin
  step phase-13-second-release 0 "release verified:" "$FB_FILE2 ($VM_ARCH) sha256" "first-bite | 5 the service is active and has not restarted" "failed=0" "!fatal:" -- join_13
  step installed-second 0 "$FB_PIN2" "active" -- fb_running
  step decodes-second 0 '"message_type":"Heartbeat"' -- fb_feed
  step rollback 0 "rolling first-bite (artifact_type=release) to the previous file" "!NOT rolled back" -- "$GB" rollback first-bite 1 --site "$SITE" --yes
  step installed-after-rollback 0 "$FB_PIN" "!$FB_PIN2" "active" -- fb_running
  step decodes-after-rollback 0 '"message_type":"Heartbeat"' -- fb_feed
  step doctor-live-after-rollback "$FB_LIVE_EXIT" "installed and capturing: $FB_FILE is in place" "!FAIL  first-bite $NODE" -- "${DOCTOR[@]}" --live
}

# The ref the current archive was installed from, and the service's state.
fb_running() {
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh 'set -e; cat "$(dirname "$(readlink -e /opt/goat/releases/first-bite/current)")/.ref"; echo; systemctl is-active first-bite'
}

# The pin moves to the second release, as a reviewed change of the pins would: the row
# and the group's rendered pin, one commit, pushed to the goatnet's checkout.
fb_repin() {
  python3 - ops/pins/fleet-pins.yaml "ops/ansible/group_vars/$GROUP/pins.yml" "$FB_PIN" "$FB_PIN2" "$FB_amd64" "$FB2_amd64" "$FB_arm64" "$FB2_arm64" <<'PY' || return 1
import sys
table, pins, old, new = sys.argv[1:5]
pairs = sys.argv[5:]
for path, swaps in ((table, [(old, new)] + list(zip(pairs[0::2], pairs[1::2]))), (pins, [(old, new)])):
    text = open(path).read()
    for a, b in swaps:
        assert text.count(a) == 1, (path, a)
        text = text.replace(a, b)
    open(path, "w").write(text)
PY
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: first-bite pinned at its second release" || return 1
  git push -q origin HEAD:main || return 1
  echo "pinned $FB_PIN2"
}

fb_env_then_13() {
  vm_ssh "sudo sed -i '$1' /etc/first-bite/first-bite.env"
  join_13
}

# Phase 13 with the machine's host_vars passed through a filter (one commit), then put
# back (another): the play's refusals, on the real machine.
join_13_with() {
  local hv="ops/ansible/host_vars/$NODE.yml" rc=0
  cp "$hv" "$WORK/hv.keep"
  eval "$1" < "$WORK/hv.keep" > "$hv"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: host_vars changed for one run"
  git push -q origin HEAD:main
  join_13 || rc=$?
  cp "$WORK/hv.keep" "$hv"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: host_vars put back"
  git push -q origin HEAD:main
  return "$rc"
}
