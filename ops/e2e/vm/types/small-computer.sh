# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# small-computer (gate row J12, design section 3.1): a machine of the small-computer
# family taken through the Raspberry Pi 5 builder's encryption, unlock and FIPS steps
# (ops/rpi-base-image), then held by `doctor --target --live` to what the rpi5 model
# delivers. The machine is held as a break-glass node, a type of that family with
# nothing of its own to install, so the rows read are the small-computer ones.
#
# What stands in for the Pi: the cloud image booted by GRUB (no cmdline.txt), its root
# partition 1 on an emulated NVMe controller (/dev/nvme0n1p1; the Pi's is p2, so each
# step is given ROOT_PART). What runs as on the Pi:
#   - the initramfs reached over SSH (dropbear-initramfs, as 03b), with cryptsetup,
#     e2fsck and resize2fs in it (as 03's luks_hooks), and the network by DHCP;
#   - helper-scripts/encrypt-rootfs.sh run there: the root encrypted in place, LUKS2,
#     AES-256-XTS, PBKDF2-SHA256 with 600000 iterations, its key from a .lek file;
#   - 04-bind-tang.sh: Clevis bound to a tangd on this machine, trusted by thumbprint,
#     and the machine then unlocks at boot with no one there;
#   - 05-enable-fips.sh: the OpenSSL FIPS Provider 3.1.2 (CMVP 4985) built and enforced
#     (the default provider not loaded, fips=yes the default property), fips=1 set, SSH
#     held to FIPS-approved algorithms; after the reboot goat-fips-check proves it.
# The one thing added for the VM: an initramfs script that, while `goat.hold` is on the
# kernel command line, waits for /run/goat-continue, so the harness can do over SSH what
# a person does at the Pi's initramfs prompt. It is taken away before Tang is bound.
#
# What a VM cannot be: the board row reads /proc/device-tree/model and the machine's
# architecture, and this is not a Raspberry Pi 5, so that row fails, as declared below.
# The bench Pi is a later hardware row.
TARGET=breakglass
# With RUN_HOST these cases run on a real machine (gate row J12 on hardware): its root on
# NVMe partition 1 as here, its initramfs reached at its own address on port 22, and the
# Tang server at an address it reaches (TANG_BIND, TANG_HOST, TANG_PORT).
VM_ROOT_BUS=nvme
# The whole root partition is encrypted: a smaller disk is a shorter run.
VM_DISK_SIZE=8G
VM_MEM=2048
ROOT_PART=/dev/nvme0n1p1
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — breakglass requires an encrypted root")
HOST_VARS="platform_family: small-computer"
SC="$REPO/ops/rpi-base-image"
# The root's passphrase, made for this run alone; the recovery keyslot keeps it.
SC_PASS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"

# The VM's initramfs, reached as root through dropbear on the VM's SSH port. A real
# machine's (RUN_HOST) is reached at its address on port 22 with RUN_HOST_KEY, held to the
# dropbear host key sc_prepare read on it over its verified SSH (initramfs_known_hosts).
sc_initramfs() {
  local -a kh=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null) at=(-i "$VM_WORK/key" -p "$VM_PORT" root@127.0.0.1)
  if [ -n "${RUN_HOST:-}" ]; then
    [ -s "$VM_WORK/initramfs_known_hosts" ] || { echo "no dropbear host key read on ${RUN_HOST#*@}"; return 1; }
    kh=(-o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$VM_WORK/initramfs_known_hosts")
    at=(-i "$RUN_HOST_KEY" -p 22 "root@${RUN_HOST#*@}")
  fi
  ssh "${kh[@]}" -o LogLevel=ERROR -o ConnectTimeout=5 -o BatchMode=yes "${at[@]}" "$@"
}

# sc_wait <initramfs|system> <seconds>: wait until that answers on the VM's SSH port.
sc_wait() {
  local i
  for i in $(seq 1 $(($2 / 5))); do
    if [ "$1" = initramfs ]; then
      sc_initramfs 'test -f /scripts/functions && grep -qw goat.hold /proc/cmdline' 2>/dev/null && { echo "the initramfs answers ($((i * 5)) s)"; return 0; }
    else
      vm_ssh true 2>/dev/null && { echo "the system answers ($((i * 5)) s)"; return 0; }
    fi
    sleep 5
  done
  echo "no $1 on SSH after $2 s"; tail -20 "$VM_WORK/console.log"; return 1
}

# tangd and tangd-keygen on this machine, the host that runs the VM (package tang).
sc_tang_find() {
  local p
  tangd=""; keygen=""
  for p in /usr/libexec/tangd /usr/lib/x86_64-linux-gnu/tangd /usr/lib/aarch64-linux-gnu/tangd /usr/lib/tang/tangd; do [ -x "$p" ] && tangd="$p" && break; done
  for p in /usr/libexec/tangd-keygen /usr/lib/x86_64-linux-gnu/tangd-keygen /usr/lib/aarch64-linux-gnu/tangd-keygen /usr/lib/tang/tangd-keygen; do [ -x "$p" ] && keygen="$p" && break; done
  [ -n "$tangd" ] && [ -n "$keygen" ] || { echo "no tangd or tangd-keygen on this machine (package tang)"; return 1; }
}

# Read by run.sh before the VM is made: what the tang-server step needs on this machine.
type_preflight() {
  local tangd keygen t
  # A real machine reaches no loopback here: it needs the address the server listens at
  # (TANG_BIND) and the one it reaches (TANG_HOST), before anything is encrypted.
  sc_tang_where || return 1
  sc_tang_find || return 1
  for t in jose socat; do command -v "$t" >/dev/null 2>&1 || { echo "no $t on this machine (package $t)"; return 1; }; done
}

sc_tang_where() {
  if [ -n "${RUN_HOST:-}" ] && { [ -z "${TANG_HOST:-}" ] || [ -z "${TANG_BIND:-}" ]; }; then
    echo "a real machine needs TANG_HOST and TANG_BIND: the address it reaches the Tang server at, and the one the server listens at"; return 1
  fi
}

# tangd on this machine, on a free loopback port, which the VM reaches at 10.0.2.2; for a
# real machine at TANG_BIND (and TANG_PORT, when given), which it reaches at TANG_HOST.
sc_tang() {
  local tangd keygen p
  sc_tang_where || return 1
  sc_tang_find || return 1
  mkdir -p "$WORK/tang"; "$keygen" "$WORK/tang" >/dev/null
  TANG_PORT="${TANG_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')}"
  setsid socat "TCP-LISTEN:$TANG_PORT,bind=${TANG_BIND:-127.0.0.1},reuseaddr,fork" "EXEC:$tangd $WORK/tang" 2>/dev/null &
  TANG_PID=$!
  for p in "$WORK"/tang/*.jwk; do
    grep -q '"sign"' "$p" && TANG_THP="$(jose jwk thp -i "$p")"
  done
  [ -n "${TANG_THP:-}" ] || { echo "tangd-keygen made no signing key in $WORK/tang"; return 1; }
  for p in $(seq 1 20); do curl -sf "http://${TANG_BIND:-127.0.0.1}:$TANG_PORT/adv" >/dev/null && break; sleep 0.5; done
  curl -sf "http://${TANG_BIND:-127.0.0.1}:$TANG_PORT/adv" >/dev/null || { echo "tangd does not answer"; return 1; }
  echo "tangd at http://${TANG_HOST:-10.0.2.2}:$TANG_PORT for the machine, signing key thumbprint $TANG_THP"
}

# As 03 and 03b prepare the Pi: cryptsetup, e2fsck and resize2fs in the initramfs,
# dropbear there with the run's key, the network by DHCP; and the hold.
sc_prepare() {
  vm_ssh "sudo sh -eu" <<VM
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq cryptsetup cryptsetup-initramfs dropbear-initramfs busybox >/dev/null
cat > /etc/initramfs-tools/hooks/luks_hooks <<'H'
#!/bin/sh -e
case \$1 in prereqs) echo ""; exit 0;; esac
. /usr/share/initramfs-tools/hook-functions
copy_exec /sbin/e2fsck /sbin
copy_exec /sbin/resize2fs /sbin
copy_exec /sbin/cryptsetup /sbin
copy_file script /usr/local/share/goat/encrypt-rootfs.sh /sbin/encrypt-rootfs.sh
H
chmod +x /etc/initramfs-tools/hooks/luks_hooks
grep -q '^CRYPTSETUP=y' /etc/initramfs-tools/initramfs.conf || echo 'CRYPTSETUP=y' >> /etc/initramfs-tools/initramfs.conf
sed -i '/^IP=/d' /etc/initramfs-tools/initramfs.conf; echo 'IP=dhcp' >> /etc/initramfs-tools/initramfs.conf
mkdir -p /etc/dropbear/initramfs /usr/local/share/goat
printf '%s\n' '$(cat "$KEY_PUB")' > /etc/dropbear/initramfs/authorized_keys
chmod 600 /etc/dropbear/initramfs/authorized_keys
cat > /etc/initramfs-tools/scripts/init-premount/goat-vm-hold <<'H'
#!/bin/sh
case \$1 in prereqs) echo "dropbear"; exit 0;; esac
grep -qw goat.hold /proc/cmdline || exit 0
i=0
while [ ! -e /run/goat-continue ] && [ \$i -lt 1800 ]; do sleep 1; i=\$((i + 1)); done
H
chmod +x /etc/initramfs-tools/scripts/init-premount/goat-vm-hold
printf 'GRUB_CMDLINE_LINUX="\$GRUB_CMDLINE_LINUX goat.hold"\n' > /etc/default/grub.d/91-goat-vm-hold.cfg
VM
  # A real machine: its initramfs's dropbear host key, read here over the verified SSH.
  if [ -n "${RUN_HOST:-}" ]; then
    vm_ssh 'sudo dropbearkey -y -f /etc/dropbear/initramfs/dropbear_ed25519_host_key' | grep '^ssh-ed25519 ' | awk -v h="${RUN_HOST#*@}" '{print h, $1, $2}' > "$VM_WORK/initramfs_known_hosts"
    [ -s "$VM_WORK/initramfs_known_hosts" ] || { echo "no dropbear host key read on ${RUN_HOST#*@}"; return 1; }
  fi
  vm_ssh 'sudo tee /usr/local/share/goat/encrypt-rootfs.sh >/dev/null' < "$SC/helper-scripts/encrypt-rootfs.sh"
  vm_ssh 'sudo sh -eu' <<'VM'
update-grub 2>&1 | tail -1
update-initramfs -u 2>&1 | tail -1
lsinitramfs /boot/initrd.img | grep -E 'sbin/(cryptsetup|encrypt-rootfs.sh|resize2fs)$|bin/dropbear$|init-premount/goat-vm-hold$' | sort
VM
}

# Reboot the running system into its held initramfs.
sc_to_initramfs() {
  vm_ssh 'sudo systemctl reboot' 2>/dev/null || true
  sleep 10
  sc_wait initramfs 600
}

# helper-scripts/encrypt-rootfs.sh in the initramfs, as on the Pi; it reboots when done.
sc_encrypt() {
  printf '%s' "$SC_PASS" | sc_initramfs 'cat > /tmp/vm.lek'
  echo YES | sc_initramfs "ROOT_PART=$ROOT_PART sh /sbin/encrypt-rootfs.sh" 2>&1 || true
}

# The reboot after encryption stops in the held initramfs: open the root with the
# passphrase, as a person does at the Pi's prompt, and let the boot go on.
sc_open() {
  sc_wait initramfs 600 || return 1
  printf '%s' "$SC_PASS" | sc_initramfs "cryptsetup open --key-file - $ROOT_PART rootfs && touch /run/goat-continue && echo 'the root is open'"
  sleep 10
  sc_wait system 600 || return 1
  vm_ssh 'findmnt -n -o SOURCE /; sudo cryptsetup status rootfs | sed -n "1p;/type:/p;/cipher:/p;/keysize:/p;/device:/p"'
}

# 04-bind-tang.sh, as on the Pi, given the partition, the server and the passphrase in a file.
sc_bind_tang() {
  vm_ssh 'sudo tee /usr/local/share/goat/04-bind-tang.sh >/dev/null' < "$SC/04-bind-tang.sh"
  printf '%s' "$SC_PASS" | vm_ssh 'sudo sh -c "umask 077; cat > /root/vm.lek"'
  local rc=0
  vm_ssh "sudo rm -f /etc/default/grub.d/91-goat-vm-hold.cfg && sudo update-grub >/dev/null 2>&1 && sudo TANG_URL=http://${TANG_HOST:-10.0.2.2}:$TANG_PORT TANG_THP=$TANG_THP ROOT_PART=$ROOT_PART LUKS_KEY_FILE=/root/vm.lek bash /usr/local/share/goat/04-bind-tang.sh" || rc=$?
  vm_ssh 'sudo rm -f /root/vm.lek'
  return "$rc"
}

# A reboot with no one at the machine: Clevis answers cryptroot through Tang.
sc_reboot_unattended() {
  vm_ssh 'sudo systemctl reboot' 2>/dev/null || true
  sleep 10
  sc_wait system 900 || return 1
  vm_ssh 'findmnt -n -o SOURCE /; cat /proc/cmdline; sudo journalctl -b -o cat 2>/dev/null | grep -iE "clevis|cryptsetup:.*rootfs" | head -5'
}

# sc_one_refusal <node>: judge doctor's output on stdin. The VM must pass every row but
# the board's: exactly one row refused, and that one the board.
sc_one_refusal() {
  local out refused
  out="$(cat)"; printf '%s\n' "$out"
  refused="$(printf '%s\n' "$out" | sed -n 's/^FAIL  \(.*[^ ]\)  .*/\1/p; s/^FAIL  \([^ ].*[^ ]\)$/\1/p')"
  if [ "$refused" = "small-computer $1 board" ]; then
    echo "the one refused row: $refused"; return 0
  fi
  echo "refused rows, where only the board's may be:"
  if [ -n "$refused" ]; then printf '%s\n' "$refused" | sed 's/^/  /'; else echo "  none: the board's row was not refused"; fi
  return 1
}

sc_doctor_live() {
  local rc=0 out
  out="$("${DOCTOR[@]}" --live 2>&1)" || rc=$?
  printf '%s\n' "$out" | sc_one_refusal "$NODE" || return 1
  [ "$rc" = 1 ] || { echo "doctor exited $rc, not 1 (refused)"; return 1; }
}

type_cleanup() {
  [ -z "${TANG_PID:-}" ] || kill -- -"$TANG_PID" 2>/dev/null || kill "$TANG_PID" 2>/dev/null || true
  TANG_PID=""
}

# 05-enable-fips.sh, as on the Pi.
sc_fips() {
  vm_ssh 'sudo tee /usr/local/share/goat/05-enable-fips.sh >/dev/null' < "$SC/05-enable-fips.sh"
  vm_ssh 'sudo DEBIAN_FRONTEND=noninteractive bash /usr/local/share/goat/05-enable-fips.sh 2>&1 | tail -40'
}

# goat-fips-check, as 05 installs it, on the rebooted machine: the module loaded and
# enforced, and a TLS handshake through it.
sc_fips_check() {
  vm_ssh 'sudo /usr/local/sbin/goat-fips-check 2>&1'
}

type_cases() {
  step tang-server 0 "signing key thumbprint" -- sc_tang
  step prepared-as-03 0 "sbin/cryptsetup" "sbin/encrypt-rootfs.sh" "bin/dropbear" "goat-vm-hold" -- sc_prepare
  step initramfs-reached 0 "the initramfs answers" -- sc_to_initramfs
  step encrypt-rootfs 0 "Reencryption complete" "Encryption complete!" "!ERROR" -- sc_encrypt
  step root-opened 0 "the root is open" "/dev/mapper/rootfs" "LUKS2" "aes-xts-plain64" "keysize: 512" -- sc_open
  step bind-tang 0 "keyslot" "pbkdf2-sha256, 600000 iterations" "the Tang binding opens" "holds clevis" -- sc_bind_tang
  step unlocked-unattended 0 "the system answers" "/dev/mapper/rootfs" "!goat.hold" -- sc_reboot_unattended
  step enable-fips 0 "This image is FIPS-ENFORCED" "goat-fips-check passes" "!FIPS provider still not active" -- sc_fips
  step unlocked-unattended-fips 0 "the system answers" "/dev/mapper/rootfs" "fips=1" -- sc_reboot_unattended
  step fips-enforced 0 "PASS the default provider is not loaded" "PASS MD5 is refused" "goat FIPS: OpenSSL FIPS Provider 3.1.2 enforced, CMVP certificate 4985" "!FAIL" -- sc_fips_check
  # Every row but the board: a VM is not a Raspberry Pi 5.
  step doctor-live 0 "the one refused row: small-computer $NODE board" -- sc_doctor_live
  type_cleanup
  not_run "goatbuilder image rpi5: the VM runs the builder's scripts directly, so the step proofs image.rs makes between them are not exercised here"
  not_run "00-prerequisites.sh, 01-flash.sh, 01b-verify-image.sh: a VM boots the published cloud image; there is no card to write or verify"
  not_run "02-clone-to-nvme.sh: the VM's root is on its NVMe from the start; nothing is cloned from a card"
  not_run "03-prepare-encryption.sh: it edits cmdline.txt, which a GRUB machine has none of; sc_prepare puts in place what it does (cryptsetup, e2fsck and resize2fs in the initramfs, CRYPTSETUP=y)"
  not_run "03b-headless-dropbear-unlock.sh: it sets a static address and reads the Pi's network driver; sc_prepare puts dropbear in the initramfs with the run's key and the network by DHCP"
  not_run "verify-box: a step of goatbuilder image rpi5, not run here; doctor --target --live reads the same end state"
  not_run "the board row: a VM is not a Raspberry Pi 5; the bench Pi is a later hardware row"
}
