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
# apt in the container uses UBUNTU_MIRROR when it is set (the mirror that
# .github/actions/apt-failover proved on the runner) in place of
# archive.ubuntu.com and security.ubuntu.com, which a runner can reach slowly
# enough to run the step out of its time; when apt fails on the mirror it runs
# once more on the image's own sources, as ops/ci/docker-build-mirror-
# fallback.sh does for docker builds. A fetch that makes no progress for 30 s
# is retried, three times at most. Each stage prints its elapsed time, and a
# failed apt prints the end of its own output.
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
t0=$(date +%s)
stage() { echo "$(( $(date +%s) - t0 ))s: $*"; }
printf '%s\n' 'Acquire::Retries "3";' 'Acquire::http::Timeout "30";' 'Acquire::https::Timeout "30";' > /etc/apt/apt.conf.d/80-ci-bounded
sources=/etc/apt/sources.list.d/ubuntu.sources
install_packages() {
    stage "apt sources: $(awk '/^URIs:/ {print $2}' "$sources" | sort -u | tr '\n' ' ')"
    apt-get update -qq >/tmp/apt.log 2>&1 || return 1
    stage "apt-get update"
    apt-get install -y -q --no-install-recommends dracut-core cryptsetup-bin systemd-cryptsetup dmsetup \
        clevis clevis-luks clevis-dracut "$kpkg" >>/tmp/apt.log 2>&1 || return 1
    stage "apt-get install: $(grep -m1 '^Need to get' /tmp/apt.log || echo 'download size not printed')"
}
if [ -n "${UBUNTU_MIRROR:-}" ] && [ -f "$sources" ]; then
    cp "$sources" /tmp/ubuntu.sources.image
    sed -i -E "s#https?://(archive|security)\.ubuntu\.com/ubuntu/?#$UBUNTU_MIRROR/#" "$sources"
fi
if ! install_packages; then
    tail -30 /tmp/apt.log >&2
    [ -f /tmp/ubuntu.sources.image ] || { echo "FAIL: could not install the packages" >&2; exit 2; }
    echo "apt failed on $UBUNTU_MIRROR; once more on the image's own sources" >&2
    cp /tmp/ubuntu.sources.image "$sources"
    install_packages || { tail -30 /tmp/apt.log >&2; echo "FAIL: could not install the packages" >&2; exit 2; }
fi
step=/src/ops/rpi-base-image/dracut/04-bind-tang.sh
[ -f "$step" ] || { echo "FAIL: $step is missing" >&2; exit 1; }
. "$step"
# A LUKS root's modules, as the 26.04 encryption step (03) configures them.
printf 'hostonly="no"\nadd_dracutmodules+=" crypt dm rootfs-block systemd-cryptsetup "\n' > /etc/dracut.conf.d/90-luks.conf
tang_dracut_conf > /etc/dracut.conf.d/91-goat-tang.conf
kver=$(ls /lib/modules | sort -V | tail -1)
echo "kernel: $kpkg $kver"
dracut -q -f /tmp/initrd.img "$kver" 2>/tmp/dracut.err || { cat /tmp/dracut.err >&2; echo "FAIL: dracut did not build the initramfs" >&2; exit 1; }
stage "dracut built the initramfs"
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
docker run --rm -e UBUNTU_MIRROR="${UBUNTU_MIRROR:-}" -v "$here:/src:ro" ubuntu:26.04 bash -c "$inside"
