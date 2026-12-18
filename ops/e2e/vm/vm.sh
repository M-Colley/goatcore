# shellcheck shell=bash
# vm.sh: one throwaway Ubuntu VM from a published cloud image, for the target-type
# harness (ops/e2e/vm/run.sh, gate J1). Sourced. Needs no root and changes nothing
# on the machine outside its work directory and its image cache.
#
# VM_TAP_MODEL: a card that reports a link speed, as a wired port does (virtio has none).
VM_TAP_MODEL="${VM_TAP_MODEL:-e1000}"
# Set before vm_up: VM_WORK, VM_ARCH (amd64|arm64), VM_UBUNTU (24.04, 26.04), VM_PORT,
# VM_MEM, VM_CPUS, VM_TAPS (how many extra wired interfaces), VM_IMAGES (the cache).
# VM_TAP_FAREND=<udp port base>: each extra interface's hub also carries two far ends,
# a and b (ops/e2e/vm/tap-farend.py).
# VM_LINK=<local udp port>:<remote udp port>, VM_LINK_ADDR=<address/prefix> and
# VM_LINK_MAC=<n>: one more interface, link0, a wire to another VM of this machine
# whose VM_LINK names the same two ports the other way round.
# Sets: VM_ACCEL (kvm|tcg), VM_PID.

VM_BASE="${VM_BASE:-https://cloud-images.ubuntu.com/releases}"
# VM_PIN: the dated Ubuntu every machine is built from (ops/e2e/vm/ubuntu-snapshot).
# VM_SNAPSHOT=none leaves a guest's apt on the image's own sources.
VM_PIN="${VM_PIN:-$(dirname "${BASH_SOURCE[0]}")/ubuntu-snapshot}"
vm_pin() { # KEY [RELEASE]: the pin file's value for KEY (and RELEASE)
  awk -v k="$1" -v r="${2:-}" '$1 == k && (r == "" || $2 == r) {print $NF; exit}' "$VM_PIN"
}

vm_die() { echo "vm: $*" >&2; return 1; }

# vm_image: the published image, its SHA-256 held to the release's SHA256SUMS on
# every use, a cached one included; SHA256SUMS held to Ubuntu's signature where
# gpgv and the cloud-image keyring are here. VM_SIGNED says whether it was.
vm_image() {
  local f="ubuntu-$VM_UBUNTU-server-cloudimg-$VM_ARCH.img" d="$VM_IMAGES/$VM_UBUNTU" base dated want got
  dated="$(vm_pin image "$VM_UBUNTU")"
  [ -n "$dated" ] || vm_die "$VM_PIN pins no image for $VM_UBUNTU" || return 1
  base="$VM_BASE/$VM_UBUNTU/$dated"
  mkdir -p "$d"
  curl -fsSL --retry 3 -o "$VM_WORK/SHA256SUMS" "$base/SHA256SUMS" || vm_die "cannot read $base/SHA256SUMS" || return 1
  export VM_SIGNED=no
  local ring=/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg
  if command -v gpgv >/dev/null && [ -f "$ring" ]; then
    curl -fsSL --retry 3 -o "$VM_WORK/SHA256SUMS.gpg" "$base/SHA256SUMS.gpg" || vm_die "cannot read $base/SHA256SUMS.gpg" || return 1
    gpgv --keyring "$ring" "$VM_WORK/SHA256SUMS.gpg" "$VM_WORK/SHA256SUMS" >/dev/null 2>&1 || vm_die "$base/SHA256SUMS is not signed by Ubuntu's cloud-image key" || return 1
    export VM_SIGNED=yes
  fi
  want="$(sed -n "s/^\([0-9a-f]\{64\}\) [ *]$f\$/\1/p" "$VM_WORK/SHA256SUMS")"
  [ -n "$want" ] || vm_die "$base/SHA256SUMS lists no $f" || return 1
  got="$( [ -f "$d/$f" ] && sha256sum "$d/$f" | cut -d' ' -f1 || true)"
  if [ "$got" != "$want" ]; then
    curl -fsSL --retry 3 -o "$d/$f.$$.partial" "$base/$f" || vm_die "cannot fetch $base/$f" || return 1
    got="$(sha256sum "$d/$f.$$.partial" | cut -d' ' -f1)"
    [ "$got" = "$want" ] || vm_die "$f is sha256 $got, and SHA256SUMS lists $want" || return 1
    mv "$d/$f.$$.partial" "$d/$f"
  fi
  VM_IMAGE="$d/$f"; export VM_IMAGE_SHA256="$want" VM_DISK_SHA256="$want"
  # A prepared image (prepare-image.sh) stands in for the base it was made from,
  # at the digest its record holds, where the run asks for one.
  local p="$d/prepared-$VM_ARCH-${want:0:16}"
  if [ "${VM_PREPARED:-no}" = yes ]; then
    [ -f "$p.qcow2" ] && [ -f "$p.json" ] || vm_die "no prepared image for $f: ops/e2e/vm/prepare-image.sh --arch $VM_ARCH" || return 1
    VM_DISK_SHA256="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["sha256"] if d["base_sha256"] == sys.argv[2] else "")' "$p.json" "$want")"
    [ -n "$VM_DISK_SHA256" ] && [ "$(sha256sum "$p.qcow2" | cut -d' ' -f1)" = "$VM_DISK_SHA256" ] || vm_die "$p.qcow2 is not the image its record names" || return 1
    VM_IMAGE="$p.qcow2"
  fi
}

# vm_seed: a cloud-init seed. The VM's SSH host keys and the only login are the run's own.
vm_seed() {
  local s="$VM_WORK/seed"; mkdir -p "$s"
  [ -f "$VM_WORK/key" ] || ssh-keygen -q -t ed25519 -N '' -C goat-vm-harness -f "$VM_WORK/key"
  # The VM's address is its own machine's loopback: every identity here is the run's.
  cat > "$s/user-data" <<EOF
#cloud-config
hostname: $VM_NAME
users:
  - name: goatvm
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    shell: /bin/bash
    ssh_authorized_keys: ["$(cat "$VM_WORK/key.pub")"]
ssh_pwauth: false
EOF
  # amd64 apt reads the pinned snapshot: a fixed archive whose indexes and pool agree.
  local snap="${VM_SNAPSHOT:-$(vm_pin snapshot)}"
  if [ "$VM_ARCH" = amd64 ] && [ "$snap" != none ]; then
    [[ "$snap" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || vm_die "snapshot '$snap' is not a YYYYMMDDTHHMMSSZ time" || return 1
    printf 'apt:\n  primary:\n    - arches: [default]\n      uri: https://snapshot.ubuntu.com/ubuntu/%s\n  security:\n    - arches: [default]\n      uri: https://snapshot.ubuntu.com/ubuntu/%s\n' "$snap" "$snap" >> "$s/user-data"
  fi
  printf 'instance-id: %s-%s\nlocal-hostname: %s\n' "$VM_NAME" "$(date +%s)" "$VM_NAME" > "$s/meta-data"
  # The extra interfaces come up with no address and are not waited for at boot.
  # They are named by their place on the bus, the management one first.
  {
    printf 'version: 2\nethernets:\n  mgmt0:\n    match: {macaddress: "%s"}\n    set-name: mgmt0\n    dhcp4: true\n' "$(vm_mac 0)"
    local i
    for i in $(seq 1 "$VM_TAPS"); do
      printf '  tap%s:\n    match: {macaddress: "%s"}\n    set-name: tap%s\n    optional: true\n' "$((i - 1))" "$(vm_mac "$i")" "$((i - 1))"
    done
    [ -z "${VM_LINK:-}" ] || printf '  link0:\n    match: {macaddress: "%s"}\n    set-name: link0\n    addresses: [%s]\n' "$(vm_mac "$VM_LINK_MAC")" "$VM_LINK_ADDR"
  } > "$s/network-config"
  if command -v cloud-localds >/dev/null; then
    cloud-localds -N "$s/network-config" "$VM_WORK/seed.iso" "$s/user-data" "$s/meta-data"
  else
    xorriso -as mkisofs -quiet -V cidata -J -r -o "$VM_WORK/seed.iso" "$s/user-data" "$s/meta-data" "$s/network-config" 2>/dev/null
  fi
}

# vm_tap_farend_base: sets VM_TAP_FAREND to a base whose far-end ports (base+10N+0..3
# for interfaces 1 and 2) are free, and holds it for this shell's life. The bases lie
# below the kernel's ephemeral range (32768 and up on Ubuntu): a port there can be
# handed mid-run to any socket bound to port 0, such as a QEMU user network
# forwarding its guest's UDP. QEMU binds a
# dgram netdev's port with SO_REUSEADDR, so two VMs on one base both start and take
# each other's frames; a base only checked free is free again for the next run until
# this run's QEMU binds it. The hold is a lock on /tmp/goat-vm-tap-farend/<base>.lock,
# taken on file descriptor 7 of this shell, which the kernel lets go when the run and
# what it started have ended. Call it in the run's own shell, never in $(...).
vm_tap_farend_base() {
  local dir=/tmp/goat-vm-tap-farend base
  # Any account's runs share the directory and its locks.
  mkdir -p "$dir" 2>/dev/null && chmod 1777 "$dir" 2>/dev/null
  for base in $(seq 24000 100 32600); do
    # Create the lock file once, open to every account, then open it read-only:
    # flock needs no write access, and in a sticky directory the kernel refuses an
    # open with O_CREAT of another account's file (fs.protected_regular=2, Ubuntu's
    # default), which `>>` would be. The braces keep 2>/dev/null to the redirections.
    [ -e "$dir/$base.lock" ] || { ( umask 0; : >>"$dir/$base.lock" ); } 2>/dev/null
    { exec 7<"$dir/$base.lock"; } 2>/dev/null || continue
    if python3 - "$base" <<'EOF'
import fcntl, socket, sys
base = int(sys.argv[1])
try:
    fcntl.flock(7, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)
held = []
try:
    for p in [base + 10 * h + e for h in (1, 2) for e in range(4)]:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", p))
        held.append(s)
except OSError:
    fcntl.flock(7, fcntl.LOCK_UN)
    sys.exit(1)
EOF
    then
      VM_TAP_FAREND="$base"
      return 0
    fi
    exec 7<&-
  done
  vm_die "no free far-end ports from 24000 to 32699 (each base held by a run, or in use)"
}

# vm_tap_net N: the netdev and device arguments of extra interface N, one a line: one
# end of hub N, with VM_TAP_FAREND its far ends a and b, each a UDP datagram peer on
# the loopback (one frame a datagram): end a is QEMU's port base+10N, whose peer is
# base+10N+1; end b is base+10N+2, whose peer is base+10N+3.
vm_tap_net() {
  local p e
  printf '%s\n' -netdev "hubport,id=t$1,hubid=$1" -device "$VM_TAP_MODEL,netdev=t$1,mac=$(vm_mac "$1")"
  [ -n "${VM_TAP_FAREND:-}" ] || return 0
  for e in 0 2; do
    p=$((VM_TAP_FAREND + 10 * $1 + e))
    printf '%s\n' -netdev "dgram,id=f$1$e,local.type=inet,local.host=127.0.0.1,local.port=$p,remote.type=inet,remote.host=127.0.0.1,remote.port=$((p + 1))" \
      -netdev "hubport,id=h$1$e,hubid=$1,netdev=f$1$e"
  done
}

# vm_mac N: QEMU's own locally administered prefix, and the interface's number.
vm_mac() { printf '%s:%02x' "$(printf '%s:' 52 54 00 00 00 | sed 's/:$//')" "$1"; }

# vm_accel ARCH: kvm where this machine runs ARCH itself and /dev/kvm is usable, else tcg.
vm_accel() {
  if [ "$1" = "$(dpkg --print-architecture 2>/dev/null || echo amd64)" ] && [ -r /dev/kvm ] && [ -w /dev/kvm ]; then echo kvm; else echo tcg; fi
}

# vm_machine ARCH ACCEL: sets VM_QEMU to the emulator and its machine line for ARCH, the
# one every harness VM boots with (vm_up, founder.sh, ops/vm-image/build.sh and
# zero-saas/lab.sh): q35 for amd64; virt with UEFI firmware (VM_UEFI) for arm64.
vm_machine() {
  case "$1" in
    amd64) VM_QEMU=(qemu-system-x86_64 -machine "q35,accel=$2" -cpu "$([ "$2" = kvm ] && echo host || echo max)") ;;
    arm64) VM_QEMU=(qemu-system-aarch64 -machine "virt,accel=$2" -cpu "$([ "$2" = kvm ] && echo host || echo cortex-a72)" -bios "${VM_UEFI:-/usr/share/qemu-efi-aarch64/QEMU_EFI.fd}") ;;
    *) vm_die "no architecture $1"; return 1 ;;
  esac
}

# vm_up: boot, and wait for SSH.
vm_up() {
  vm_image && vm_seed || return 1
  qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$VM_WORK/disk.qcow2" "${VM_DISK_SIZE:-20G}"
  # The root disk on a virtio controller, or on an NVMe one (VM_ROOT_BUS=nvme: /dev/nvme0n1,
  # as a small computer's root is). It boots first: the firmware tries a virtio disk before an
  # NVMe one, and stops at the seed, which holds no boot loader.
  local -a root=(-drive "file=$VM_WORK/disk.qcow2,if=virtio,format=qcow2")
  [ "${VM_ROOT_BUS:-virtio}" != nvme ] || root=(-drive "file=$VM_WORK/disk.qcow2,if=none,id=root,format=qcow2" -device "nvme,drive=root,serial=goatroot,bootindex=0")
  VM_ACCEL="$(vm_accel "$VM_ARCH")"
  local -a m net
  net=(-netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$VM_PORT-:22" -device "virtio-net-pci,netdev=n0,mac=$(vm_mac 0)")
  # Each extra interface is one end of a QEMU hub, with nothing else on it but the far
  # ends VM_TAP_FAREND puts there: a link that is up and carries what the test sends.
  local i a
  for i in $(seq 1 "$VM_TAPS"); do
    while IFS= read -r a; do net+=("$a"); done < <(vm_tap_net "$i")
  done
  # The wire to the other VM: its frames go as UDP datagrams between two loopback ports.
  [ -z "${VM_LINK:-}" ] || net+=(-netdev "dgram,id=l0,local.type=inet,local.host=127.0.0.1,local.port=${VM_LINK%%:*},remote.type=inet,remote.host=127.0.0.1,remote.port=${VM_LINK##*:}" -device "virtio-net-pci,netdev=l0,mac=$(vm_mac "$VM_LINK_MAC")")
  vm_machine "$VM_ARCH" "$VM_ACCEL" || return 1
  m=("${VM_QEMU[@]}" -device i6300esb -action watchdog=none)
  local -a wrap=()
  if ! command -v "${m[0]}" >/dev/null; then
    # A machine with no emulator for this architecture runs it from a container.
    docker image inspect goat-vm-qemu >/dev/null 2>&1 || docker build -q -t goat-vm-qemu "$(dirname "${BASH_SOURCE[0]}")" >/dev/null || vm_die "no ${m[0]}, and the container that has one did not build" || return 1
    VM_CONTAINER="goat-vm-$$"
    # On this machine's own network: through a published port the VM would see SSH come
    # from docker's bridge address, which the VM's own docker takes when it is installed,
    # and no reply would leave the VM again. The port is on the loopback only.
    wrap=(docker run --rm --name "$VM_CONTAINER" --network host -v "$VM_WORK:$VM_WORK" -v "$VM_IMAGES:$VM_IMAGES:ro" goat-vm-qemu)
  fi
  # shellcheck disable=SC2086 # no word of these holds a space
  ${wrap[@]+"${wrap[@]}"} "${m[@]}" -m "$VM_MEM" -smp "$VM_CPUS" -display none -serial "file:$VM_WORK/console.log" \
    "${root[@]}" -drive "file=$VM_WORK/seed.iso,if=virtio,format=raw,readonly=on" \
    "${net[@]}" > "$VM_WORK/qemu.log" 2>&1 &
  VM_PID=$!
  local tries=$((VM_BOOT_WAIT / 5))
  for i in $(seq 1 "$tries"); do
    kill -0 "$VM_PID" 2>/dev/null || { vm_die "the VM exited before SSH came up: $(tail -2 "$VM_WORK/qemu.log" | tr '\n' ' ')"; return 1; }
    if vm_ssh true 2>/dev/null; then vm_ssh 'sudo cloud-init status --wait >/dev/null 2>&1 || true'; vm_named; return; fi
    sleep 5
  done
  vm_die "no SSH after ${VM_BOOT_WAIT} s ($VM_WORK/console.log)"
}

# vm_named: every interface vm_seed names (mgmt0, tap<N>, link0) has its name. On the
# first boot cloud-init renames them; where an interface is already up it cannot (Ubuntu
# 26.04: "[busy] Error renaming"), and the netplan link files it wrote name it at the
# next boot, so the machine is restarted once. A name still missing is refused.
vm_named() {
  local names=(mgmt0) i missing boot
  for i in $(seq 1 "$VM_TAPS"); do names+=("tap$((i - 1))"); done
  [ -z "${VM_LINK:-}" ] || names+=(link0)
  vm_missing() {
    local have n out=""
    have=" $(vm_ssh 'ip -o link' | sed -n 's/^[0-9]*: \([^:@ ]*\).*/\1/p' | tr '\n' ' ') "
    for n in "${names[@]}"; do case "$have" in *" $n "*) ;; *) out="$out $n" ;; esac; done
    echo "${out# }"
  }
  missing="$(vm_missing)"
  [ -n "$missing" ] || return 0
  echo "vm: no interface named $missing after the first boot; restarting once so udev names it"
  boot="$(vm_ssh cat /proc/sys/kernel/random/boot_id)"
  vm_ssh 'sudo systemctl reboot' >/dev/null 2>&1 || true
  local now=""
  for i in $(seq 1 $((VM_BOOT_WAIT / 5))); do
    sleep 5
    now="$(vm_ssh cat /proc/sys/kernel/random/boot_id 2>/dev/null)" || now=""
    [ -z "$now" ] || [ "$now" = "$boot" ] || break
  done
  [ -n "$now" ] && [ "$now" != "$boot" ] || { vm_die "the restart did not come back over SSH within ${VM_BOOT_WAIT} s ($VM_WORK/console.log)"; return 1; }
  missing="$(vm_missing)"
  [ -z "$missing" ] || { vm_die "no interface named $missing, after a restart either ($VM_WORK/console.log)"; return 1; }
}

vm_ssh() {
  ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -o BatchMode=yes -i "$VM_WORK/key" -p "$VM_PORT" goatvm@127.0.0.1 "$@"
}

vm_down() {
  [ -z "${VM_CONTAINER:-}" ] || docker rm -f "$VM_CONTAINER" >/dev/null 2>&1 || true
  if [ -n "${VM_PID:-}" ]; then kill "$VM_PID" 2>/dev/null || true; wait "$VM_PID" 2>/dev/null || true; fi
  VM_PID=""
}
