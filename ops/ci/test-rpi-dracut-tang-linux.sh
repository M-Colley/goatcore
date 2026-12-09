#!/usr/bin/env bash
# ops/ci/test-rpi-dracut-tang-linux.sh: build a real initramfs with the Pi
# builder's Ubuntu 26.04 Tang step (ops/rpi-base-image/dracut/04-bind-tang.sh)
# and read it back.
#
# Runs inside an ubuntu:26.04 container (docker), so nothing on the machine
# running it changes: it installs dracut, clevis-dracut, cryptsetup and a
# kernel (the raspi kernel on arm64, the generic kernel elsewhere), writes the
# step's dracut configuration beside a LUKS root's, builds the initramfs for
# that kernel, and checks with lsinitrd that it holds clevis, its Tang pin,
# curl, the network and the agent that answers systemd-cryptsetup's prompt.
# Then it runs the step's command-line change on the encrypted root's command
# line, twice.
#
# Needs docker. -h prints the usage and does nothing else.
# Exit: 0 pass, 1 a check failed, 2 could not run.
set -euo pipefail

if [ "${1:-}" = -h ] || [ "${1:-}" = --help ]; then
    echo "Usage: $0"
    echo "Builds an initramfs with the 26.04 Pi Tang step's dracut configuration in an ubuntu:26.04 container and reads it back."
    exit 0
fi
command -v docker >/dev/null || { echo "FAIL: docker is not installed" >&2; exit 2; }
here=$(cd "$(dirname "$0")/../.." && pwd)

inside=$(cat <<'INSIDE'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
case "$(uname -m)" in aarch64) kpkg=linux-image-raspi ;; *) kpkg=linux-image-generic ;; esac
# The archive is fetched from inside the container on every run: retry a
# dropped or slow mirror connection rather than fail the step.
apt-get -o Acquire::Retries=3 update -qq >/dev/null
apt-get -o Acquire::Retries=3 install -y -qq --no-install-recommends dracut-core cryptsetup-bin systemd-cryptsetup dmsetup \
    clevis clevis-luks clevis-dracut "$kpkg" >/dev/null 2>&1 \
    || { echo "FAIL: could not install the packages" >&2; exit 2; }
step=/src/ops/rpi-base-image/dracut/04-bind-tang.sh
[ -f "$step" ] || { echo "FAIL: $step is missing" >&2; exit 1; }
. "$step"
# A LUKS root's modules, as the 26.04 encryption step (03) configures them.
printf 'hostonly="no"\nadd_dracutmodules+=" crypt dm rootfs-block systemd-cryptsetup "\n' > /etc/dracut.conf.d/90-luks.conf
tang_dracut_conf > /etc/dracut.conf.d/91-goat-tang.conf
kver=$(ls /lib/modules | sort -V | tail -1)
echo "kernel: $kpkg $kver"
dracut -q -f /tmp/initrd.img "$kver" 2>/tmp/dracut.err || { cat /tmp/dracut.err >&2; echo "FAIL: dracut did not build the initramfs" >&2; exit 1; }
lsinitrd /tmp/initrd.img > /tmp/list
lsinitrd -m /tmp/initrd.img > /tmp/mods
fail=0
check() { if grep -qE "$2" "$3"; then echo "ok: $1"; else echo "FAIL: $1" >&2; fail=1; fi; }
check "module clevis" '^clevis$' /tmp/mods
check "module clevis-pin-tang" '^clevis-pin-tang$' /tmp/mods
check "module network" '^network$' /tmp/mods
check "module systemd-cryptsetup" '^systemd-cryptsetup$' /tmp/mods
check "clevis" ' usr/bin/clevis$' /tmp/list
check "clevis-decrypt-tang" ' usr/bin/clevis-decrypt-tang$' /tmp/list
check "jose" ' usr/bin/jose$' /tmp/list
check "curl" ' usr/bin/curl$' /tmp/list
check "clevis-luks-askpass" 'clevis-luks-askpass\.path$' /tmp/list
# The step's own check of the image it built passes on this one.
initramfs_has_tang /tmp/initrd.img && echo "ok: the step's own check" || { echo "FAIL: the step's own check" >&2; fail=1; }
uuid=0b1e5e2a-6f0c-4f7e-9a51-3c2d8f4e7a10
printf '%s\n' "console=serial0,115200 console=tty1 root=/dev/mapper/rootfs rootfstype=ext4 rootwait fixrtc quiet rd.luks.name=$uuid=rootfs" > /tmp/cmdline.txt
tang_cmdline /tmp/cmdline.txt "$uuid"; tang_cmdline /tmp/cmdline.txt "$uuid"
check "cmdline network" " rd.luks.name=$uuid=rootfs rd.neednet=1 ip=dhcp$" /tmp/cmdline.txt
exit "$fail"
INSIDE
)
docker run --rm -v "$here:/src:ro" ubuntu:26.04 bash -c "$inside"
