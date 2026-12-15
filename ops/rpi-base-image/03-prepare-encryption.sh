#!/usr/bin/env bash
set -euo pipefail

# =============================================================
# 03-prepare-encryption.sh
# YubiKey/FIDO2 variant of 03-prepare-encryption.sh.
# Run ON THE PI before rebooting into initramfs.
#
# Differences from 03:
#   - No USB keyfile drive (you'll use a passphrase, then enroll
#     the YubiKey via 04-enroll-yubikey.sh after first boot)
#   - No dropbear-initramfs (FIDO2 needs physical touch — local-only)
#   - No IP= line in initramfs.conf (no remote unlock path)
#
# Workflow:
#   1. Run this script (configures fstab, cmdline.txt, initramfs)
#   2. sudo reboot                  → Pi drops to (initramfs)
#   3. Run encrypt-rootfs.sh — it'll prompt for a passphrase
#   4. Pi auto-reboots → drops to (initramfs) again
#   5. Manually open with passphrase, exit → Pi boots Ubuntu
#   6. Run 04-enroll-yubikey.sh → enroll YubiKey, future boots use FIDO2
#
# Usage: sudo bash 03-prepare-encryption.sh
# =============================================================

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'
BOLD='\033[1m'; NC='\033[0m'

info()  { printf "${CYAN}>${NC} %s\n" "$*"; }
step()  { printf "\n${BOLD}${BLUE}=== %s ===${NC}\n" "$*"; }
ok()    { printf "${GREEN}[ok]${NC} %s\n" "$*"; }
warn()  { printf "${YELLOW}[warn]${NC} %s\n" "$*" >&2; }
error() { printf "${RED}[error]${NC} %s\n" "$*" >&2; }

banner() {
    echo ""
    printf "${BOLD}%s${NC}\n\n" "$1"
}

if [ "$(id -u)" -ne 0 ]; then
    error "Run as root (sudo bash 03-prepare-encryption.sh)"
    exit 1
fi

banner "YubiKey Encryption Prep"

step "Phase 1: Install cryptsetup + initramfs hooks"
info "Installing packages..."
apt-get update -qq
apt-get install -y -qq cryptsetup busybox

info "Configuring kernel modules in initramfs..."
sed -i 's/^MODULES=dep/MODULES=most/' /etc/initramfs-tools/initramfs.conf
# Strip any leftover IP= line from a previous USB-path build
sed -i '/^IP=/d' /etc/initramfs-tools/initramfs.conf

MODFILE="/etc/initramfs-tools/modules"
REQUIRED_MODS=(algif_skcipher aes_arm64 aes_ce_blk aes_ce_ccm aes_ce_cipher sha256_arm64 cbc dm-crypt)
for mod in "${REQUIRED_MODS[@]}"; do
    grep -q "^${mod}$" "$MODFILE" 2>/dev/null || echo "$mod" >> "$MODFILE"
done
ok "Kernel modules added"

info "Creating luks_hooks initramfs hook..."
cat > /etc/initramfs-tools/hooks/luks_hooks <<'HOOKEOF'
#!/bin/sh -e
PREREQS=""
case $1 in
  prereqs) echo "${PREREQS}"; exit 0;;
esac
. /usr/share/initramfs-tools/hook-functions
copy_exec /sbin/e2fsck /sbin
copy_exec /sbin/resize2fs /sbin
copy_exec /sbin/fdisk /sbin
copy_exec /sbin/cryptsetup /sbin
HOOKEOF
chmod +x /etc/initramfs-tools/hooks/luks_hooks

# Ensure cryptsetup is included in initramfs
if ! grep -q '^CRYPTSETUP=y' /etc/initramfs-tools/initramfs.conf; then
    echo 'CRYPTSETUP=y' >> /etc/initramfs-tools/initramfs.conf
fi
ok "luks_hooks created"

step "Phase 2: Detect root device + update fstab/cmdline.txt"

ROOT_SOURCE=$(findmnt -n -o SOURCE /)
# A run after encryption finds / on /dev/mapper/rootfs: detect from the partition under
# it, or the SD branch below would point crypttab at the SD card.
if [[ "$ROOT_SOURCE" == /dev/mapper/* ]]; then
    BACKING=$(lsblk -nrpso NAME,TYPE "$ROOT_SOURCE" | awk '$2=="part" {print $1; exit}')
    if [ -z "$BACKING" ]; then
        error "/ is on ${ROOT_SOURCE} and no partition under it was found (lsblk -s)"
        exit 1
    fi
    info "/ is on ${ROOT_SOURCE}, on ${BACKING} (a run after encryption)"
    ROOT_SOURCE="$BACKING"
fi
if [[ "$ROOT_SOURCE" == *"nvme"* ]]; then
    ROOT_PART="/dev/nvme0n1p2"
    BOOT_PART="/dev/nvme0n1p1"
    ROOT_DEVICE="NVMe"
else
    ROOT_PART="/dev/mmcblk0p2"
    BOOT_PART="/dev/mmcblk0p1"
    ROOT_DEVICE="SD card"
fi
ok "Root device: ${ROOT_DEVICE} (${ROOT_PART})"

info "Updating /etc/fstab..."
if grep -qE '^/dev/mapper/rootfs[[:space:]]+/[[:space:]]' /etc/fstab; then
    ok "fstab already mounts / from /dev/mapper/rootfs (a run before this one)"
elif grep -q 'LABEL=writable' /etc/fstab; then
    sed -i 's|LABEL=writable.*|/dev/mapper/rootfs / ext4 defaults 0 1|' /etc/fstab
elif grep -qP 'UUID=\S+\s+/\s' /etc/fstab; then
    sed -i 's|UUID=\S\+\s\+/.*|/dev/mapper/rootfs / ext4 defaults 0 1|' /etc/fstab
else
    warn "Could not find root mount in /etc/fstab — adding manually"
    echo "/dev/mapper/rootfs / ext4 defaults 0 1" >> /etc/fstab
fi
ok "fstab updated"

info "Updating cmdline.txt..."
CMDLINE="/boot/firmware/cmdline.txt"
[ -f "$CMDLINE" ] || CMDLINE="/boot/cmdline.txt"

sed -i 's|root=LABEL=writable|root=/dev/mapper/rootfs|' "$CMDLINE"
sed -i 's|root=UUID=[^ ]*|root=/dev/mapper/rootfs|' "$CMDLINE"
sed -i 's| splash||' "$CMDLINE"
if ! grep -q 'cryptdevice=' "$CMDLINE"; then
    sed -i "s|$| cryptdevice=${ROOT_PART}:rootfs|" "$CMDLINE"
fi
ok "cmdline.txt updated"

# The initramfs unlocks only what /etc/crypttab names: the cryptsetup hook copies
# into the initramfs the root's line and every line with the 'initramfs' option, and
# the boot script reads that copy or a cryptopts= word. It does not read
# cryptdevice=. The root is not LUKS yet when this rebuild runs, so the hook cannot
# find it as the root; 'initramfs' makes it copy the line anyway. Without the line
# nothing asks for the passphrase, cryptroot-unlock has nothing to answer, and the
# boot waits for /dev/mapper/rootfs and drops to the initramfs shell.
info "Writing /etc/crypttab..."
CRYPTTAB_LINE="rootfs ${ROOT_PART} none luks,discard,initramfs"
touch /etc/crypttab
if grep -qE '^rootfs[[:space:]].*keyscript=' /etc/crypttab; then
    ok "crypttab keeps its rootfs keyscript line (04-enroll-yubikey.sh ran)"
else
    sed -i '/^rootfs[[:space:]]/d' /etc/crypttab
    echo "$CRYPTTAB_LINE" >> /etc/crypttab
    ok "crypttab: ${CRYPTTAB_LINE}"
fi

step "Phase 3: Rebuild initramfs"
info "before encryption, expect 'cryptsetup: ERROR: rootfs: Source mismatch': the crypttab line is still copied in"
update-initramfs -u
ok "initramfs rebuilt"

printf "\n${GREEN}${BOLD}=========================================${NC}\n"
printf "${GREEN}${BOLD}  Preparation complete.${NC}\n"
echo ""
echo "  Next steps (HDMI console — WiFi won't work in initramfs):"
echo ""
printf "    1. ${CYAN}sudo reboot${NC}\n"
echo "    2. At (initramfs), run:"
printf "       ${CYAN}mkdir -p /mnt/boot && mount -t vfat ${BOOT_PART} /mnt/boot${NC}\n"
printf "       ${CYAN}sh /mnt/boot/encrypt-rootfs.sh${NC}\n"
echo "    3. encrypt-rootfs.sh prompts for a passphrase (use a strong one"
echo "       — you only need it for the build window; YubiKey replaces it)"
echo "    4. ~40 min encryption, then auto-reboot"
echo "    5. The initramfs asks for the passphrase (crypttab's rootfs line):"
echo "       type it at the console, or over dropbear (03b) run:"
printf "       ${CYAN}cryptroot-unlock${NC}\n"
echo "    6. Pi boots Ubuntu. Then enroll YubiKey:"
printf "       ${CYAN}sudo bash /boot/firmware/04-enroll-yubikey.sh${NC}\n"
printf "${GREEN}${BOLD}=========================================${NC}\n"
