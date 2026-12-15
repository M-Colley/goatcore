#!/usr/bin/env bash
# flash-spare.sh: write a spare Raspberry Pi 5 NVMe that is ready to become any
# small-computer role. One run makes one board:
#   p1  FAT boot partition, the Ubuntu 24.04 raspi image's own
#   p2  LUKS2 (PBKDF2-SHA256, AES-XTS) holding the image's ext4 root, with a
#       passphrase made for this board alone
#   initramfs: cryptsetup + dropbear, unlocked over SSH with cryptroot-unlock;
#       crypttab names the root ('rootfs /dev/nvme0n1p2 none luks,discard,initramfs')
#   booted: the --user login with the given keys and no password login, DHCP on
#       Ethernet, an optional Wi-Fi link, Tailscale installed (logged in at first
#       boot when an auth key is given), NetBird installed and not joined,
#       hostname rpi5-spare-<last 6 of the MAC>
#   the board (SSH target only): EEPROM BOOT_ORDER=0xf416, NVMe first
# Every board gets its own LUKS volume key, passphrase, SSH host keys and dropbear
# host keys: nothing is shared through an image file.
#
# Usage:
#   flash-spare.sh [options] <target>
#   <target> is either
#     /dev/<disk>    a local disk (the NVMe in a USB enclosure), on a Linux arm64
#                    machine or one with qemu-user-static for aarch64; give --mac
#     <user>@<host>  SSH to Linux running on the Pi itself (Ubuntu from an SD
#                    card), whose NVMe is --remote-device; the MAC is read there
# Options:
#   --user NAME              the login user on the booted board (required)
#   --keys FILE              authorized_keys lines for that user and the initramfs (required)
#   --netbird-version V      NetBird client version from pkgs.netbird.io (required)
#   --mac MAC                the board's Ethernet MAC (required for a local disk)
#   --remote-device DEV      the NVMe on an SSH target (default /dev/nvme0n1)
#   --wifi-ssid SSID         a Wi-Fi link besides Ethernet; with --wifi-psk-file
#   --wifi-psk-file FILE     file holding the Wi-Fi passphrase
#   --tailscale-authkey-file FILE   a tagged auth key: tailscale up runs once at first
#                            boot with it, then the file is deleted
#   --tailscale-tags TAGS    tags the auth key carries, e.g. tag:spare (required with the key)
#   --out DIR                where the record is written (default ./spare-records)
#   --op-vault VAULT         create the 1Password item rpi5-spare-<mac6> there with `op`
#                            (signed-in op CLI); the passphrase is then not written to --out
#   --iter-time MS           PBKDF2 time on the formatting machine (default 2000)
#   --yes                    do not ask before erasing the target
# Output: the label text '<MAC>  spare  <date>' on the last line.
set -euo pipefail

BASE_URL=https://cdimage.ubuntu.com/ubuntu/releases/24.04/release/ubuntu-24.04.5-preinstalled-server-arm64+raspi.img.xz
BASE_SHA256=b23371a5c8d02f612c26e7c18cacb81c5a48f968c7c66a2645391320aa94351e
FK_MACHINE_NAME='Raspberry Pi 5 Model B Rev 1.0'
ROOT_PART_ON_PI=/dev/nvme0n1p2
CRYPTTAB_LINE="rootfs ${ROOT_PART_ON_PI} none luks,discard,initramfs"

say() { printf '%s %s\n' "$(date -u +%T)" "$*" >&2; }
die() { say "error: $*"; exit 1; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }

LOGIN_USER="" KEYS="" NB_VERSION="" MAC="" REMOTE_DEV=/dev/nvme0n1 WIFI_SSID="" WIFI_PSK_FILE="" TS_KEY_FILE="" TS_TAGS=""
OUT=./spare-records OP_VAULT="" ITER_TIME=2000 YES=0 TARGET="" PAYLOAD_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --user) LOGIN_USER="$2"; shift 2 ;;
        --keys) KEYS="$2"; shift 2 ;;
        --netbird-version) NB_VERSION="$2"; shift 2 ;;
        --mac) MAC="$2"; shift 2 ;;
        --remote-device) REMOTE_DEV="$2"; shift 2 ;;
        --wifi-ssid) WIFI_SSID="$2"; shift 2 ;;
        --wifi-psk-file) WIFI_PSK_FILE="$2"; shift 2 ;;
        --tailscale-authkey-file) TS_KEY_FILE="$2"; shift 2 ;;
        --tailscale-tags) TS_TAGS="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --op-vault) OP_VAULT="$2"; shift 2 ;;
        --iter-time) ITER_TIME="$2"; shift 2 ;;
        --yes) YES=1; shift ;;
        --payload-dir) PAYLOAD_DIR="$2"; shift 2 ;;   # internal: the run on an SSH target
        -h|--help) usage ;;
        -*) die "unknown option $1" ;;
        *) TARGET="$1"; shift ;;
    esac
done

# ---------------------------------------------------------------------------
# The build: runs as root on the machine the disk is attached to.
# Inputs in $P (a 0700 directory): keys, words (the LUKS passphrase), and when
# given wifi-psk and ts-key. Prints 'RECORD <field> <value>' lines on stdout.
# ---------------------------------------------------------------------------
build_on_this_machine() {
    local dev="$1" P="$2" mac="$3"
    [ "$(id -u)" -eq 0 ] || die "the build runs as root"
    [ -b "$dev" ] || die "$dev is not a block device"
    grep -q . <<< "$(lsblk -no MOUNTPOINT "$dev")" && die "$dev has mounted partitions; unmount them first"
    # A root on /dev/mapper/* does not match here; the mounted-partitions check above refuses that case.
    [ "$(findmnt -no SOURCE / | sed 's/p\?[0-9]*$//')" = "$dev" ] && die "$dev holds the running root"
    case "$(uname -m)" in
        aarch64) ;;
        *) [ -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ] || die "not arm64 and no qemu-aarch64 binfmt: install qemu-user-static" ;;
    esac
    local need=(curl xz sfdisk mkfs.ext4 cryptsetup rsync losetup ssh-keygen partx blkid)
    local missing=() t
    for t in "${need[@]}"; do command -v "$t" >/dev/null || missing+=("$t"); done
    [ -f /etc/ssl/certs/ca-certificates.crt ] || missing+=(ca-certificates)
    if [ ${#missing[@]} -gt 0 ]; then
        say "installing the build's tools (missing: ${missing[*]})"
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
            ca-certificates curl xz-utils fdisk e2fsprogs cryptsetup-bin rsync util-linux openssh-client >/dev/null
    fi

    # Globals, not locals: the EXIT trap runs after this function has returned.
    W="$(mktemp -d /var/tmp/flash-spare.XXXXXX)"; mounts=(); loops=(); mapper="spare-root-$(od -An -N4 -tx4 /dev/urandom | tr -d ' \n')"
    cleanup_build() {
        set +e
        local i
        # A package script can leave a daemon running inside the build root; it holds the root open.
        local p
        for p in /proc/[0-9]*; do
            case "$(readlink "$p/root" 2>/dev/null)" in
                "$W/root"|"$W/root/"*) say "stopping ${p#/proc/} ($(tr '\0' ' ' < "$p/cmdline" | cut -c1-80)), left running in the build root"
                                       kill -9 "${p#/proc/}" 2>/dev/null ;;
            esac
        done
        # A lazy unmount can leave the root busy, and a busy mapper does not close.
        for ((i=${#mounts[@]}-1; i>=0; i--)); do umount "${mounts[$i]}" 2>/dev/null || umount -l "${mounts[$i]}" 2>/dev/null; done
        if [ -e "/dev/mapper/$mapper" ]; then
            for i in 1 2 3 4 5; do cryptsetup close "$mapper" 2>"$W/close.err" && break; sleep 2; done
            if [ -e "/dev/mapper/$mapper" ]; then
                say "warning: $mapper is still open ($(tr '\n' ' ' < "$W/close.err")); close it: cryptsetup close $mapper"
                grep -E "/dev/mapper/$mapper|$W/root" /proc/mounts | sed 's/^/  still mounted: /' >&2
            fi
        fi
        for i in "${loops[@]}"; do losetup -d "$i" 2>/dev/null || say "warning: could not detach $i"; done
        rm -rf "$W"
    }
    trap cleanup_build EXIT
    mnt() { mkdir -p "$2"; mount "${@:3}" "$1" "$2"; mounts+=("$2"); }

    local cache=/var/cache/flash-spare; mkdir -p "$cache"
    local xzf img
    xzf="$cache/$(basename "$BASE_URL")"; img="$cache/$(basename "$BASE_URL" .xz)"
    if [ ! -f "$img" ] || [ "$(cat "$img.sha256-of-xz" 2>/dev/null)" != "$BASE_SHA256" ]; then
        say "fetching $(basename "$BASE_URL")"
        curl -fsSL -o "$xzf" "$BASE_URL"
        echo "$BASE_SHA256  $xzf" | sha256sum -c --quiet || die "base image sha256 differs from $BASE_SHA256"
        xz -dkfT0 "$xzf" && echo "$BASE_SHA256" > "$img.sha256-of-xz" && rm -f "$xzf"
    fi
    say "base image $(basename "$img") (xz sha256 $BASE_SHA256)"

    local s1 n1
    read -r s1 n1 < <(sfdisk -d "$img" | sed -n 's/.*start= *\([0-9]*\), *size= *\([0-9]*\).*/\1 \2/p' | head -1)
    [ -n "$s1" ] && [ -n "$n1" ] || die "could not read the base image's boot partition"
    say "partitioning $dev: p1 FAT (the image's), p2 LUKS2 (the rest)"
    wipefs -aq "$dev"
    printf 'label: dos\n%s,%s,c,*\n%s,,83\n' "$s1" "$n1" "$((s1 + n1))" | sfdisk -q "$dev"
    partx -u "$dev" 2>/dev/null || true; udevadm settle 2>/dev/null || true
    local p1 p2
    p1="$(lsblk -lnpo NAME,TYPE "$dev" | awk '$2=="part"{print $1}' | sed -n 1p)"
    p2="$(lsblk -lnpo NAME,TYPE "$dev" | awk '$2=="part"{print $1}' | sed -n 2p)"
    [ -b "$p1" ] && [ -b "$p2" ] || die "partitions of $dev did not appear (p1='$p1' p2='$p2')"

    local il; il="$(losetup -f --show -r -P "$img")"; loops+=("$il")
    partx -u "$il" 2>/dev/null || true; udevadm settle 2>/dev/null || true
    [ -b "${il}p2" ] || die "the base image's partitions did not appear on $il"
    dd if="${il}p1" of="$p1" bs=4M conv=fsync status=none

    say "LUKS2 on $p2 (pbkdf2 sha256, ${ITER_TIME} ms)"
    cryptsetup luksFormat -q --type luks2 --cipher aes-xts-plain64 --key-size 512 --hash sha256 \
        --pbkdf pbkdf2 --iter-time "$ITER_TIME" --label spare-root --key-file "$P/words" "$p2"
    cryptsetup open --allow-discards --key-file "$P/words" "$p2" "$mapper"
    mkfs.ext4 -q -L writable "/dev/mapper/$mapper"
    local R="$W/root"
    mnt "/dev/mapper/$mapper" "$R"
    mnt "${il}p2" "$W/base" -o ro
    say "copying the image's root into LUKS"
    rsync -aHAX "$W/base/" "$R/"
    umount "$W/base"
    mnt "$p1" "$R/boot/firmware"
    local d; for d in dev dev/pts proc sys run; do mnt "/$d" "$R/$d" --bind; done
    mv "$R/etc/resolv.conf" "$R/etc/resolv.conf.flash-spare"; cp /etc/resolv.conf "$R/etc/resolv.conf"
    printf '#!/bin/sh\nexit 101\n' > "$R/usr/sbin/policy-rc.d"; chmod 755 "$R/usr/sbin/policy-rc.d"
    # flash-kernel copies the initramfs to the boot partition; it skips in a chroot (FK_FORCE)
    # and when the building machine booted by EFI (FK_IGNORE_EFI). On the Pi neither applies.
    ch() { chroot "$R" env FK_MACHINE="$FK_MACHINE_NAME" FK_FORCE=yes FK_IGNORE_EFI=yes DEBIAN_FRONTEND=noninteractive LC_ALL=C "$@"; }

    say "packages: cryptsetup-initramfs, dropbear-initramfs, tailscale, netbird ${NB_VERSION}"
    ch apt-get update -qq
    ch apt-get install -y -qq --no-install-recommends ca-certificates curl gnupg >/dev/null
    curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg -o "$R/usr/share/keyrings/tailscale-archive-keyring.gpg"
    echo 'deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main' \
        > "$R/etc/apt/sources.list.d/tailscale.list"
    curl -fsSL https://pkgs.netbird.io/debian/public.key | ch gpg --dearmor > "$R/usr/share/keyrings/netbird-archive-keyring.gpg"
    echo 'deb [signed-by=/usr/share/keyrings/netbird-archive-keyring.gpg] https://pkgs.netbird.io/debian stable main' \
        > "$R/etc/apt/sources.list.d/netbird.list"
    ch apt-get update -qq
    ch apt-get install -y -qq --no-install-recommends cryptsetup cryptsetup-initramfs dropbear-initramfs \
        tailscale "netbird=${NB_VERSION}" >/dev/null
    ch apt-mark hold netbird >/dev/null
    ch systemctl disable netbird.service >/dev/null 2>&1 || true

    local mac6 host
    mac6="$(echo "$mac" | tr -d ':' | tr 'A-F' 'a-f' | tail -c 7)"
    host="rpi5-spare-${mac6}"
    say "configuring $host"
    echo "$CRYPTTAB_LINE" > "$R/etc/crypttab"
    sed -i 's|^LABEL=writable[[:space:]].*|/dev/mapper/rootfs / ext4 defaults,discard 0 1|' "$R/etc/fstab"
    grep -q '^/dev/mapper/rootfs ' "$R/etc/fstab" || die "fstab root line was not rewritten"
    # The copied boot partition keeps the image's system-boot label, as does the Ubuntu SD card:
    # mount /boot/firmware by the NVMe boot partition's own PARTUUID, so an inserted card is never taken.
    local boot_uuid
    boot_uuid="$(blkid -p -s PART_ENTRY_UUID -o value "$p1")" && [ -n "$boot_uuid" ] || die "no PARTUUID on $p1"
    sed -i "s|^LABEL=system-boot[[:space:]]\+/boot/firmware[[:space:]]|PARTUUID=$boot_uuid /boot/firmware |" "$R/etc/fstab"
    grep -qE "^PARTUUID=${boot_uuid}[[:space:]]+/boot/firmware[[:space:]]" "$R/etc/fstab" \
        || die "fstab /boot/firmware line was not rewritten to PARTUUID=$boot_uuid"
    local C="$R/boot/firmware/cmdline.txt" w
    sed -i -e 's|root=LABEL=writable|root=/dev/mapper/rootfs|' -e 's| splash||' -e 's| quiet||' "$C"
    # fips=1 only asks; the raspi kernel has no CONFIG_CRYPTO_FIPS, so it does not put the kernel in FIPS mode.
    for w in "cryptdevice=${ROOT_PART_ON_PI}:rootfs" fips=1; do grep -q " $w" "$C" || sed -i "s|\$| $w|" "$C"; done
    echo "$host" > "$R/etc/hostname"
    sed -i '/^127\.0\.1\.1[[:space:]]/d' "$R/etc/hosts"; echo "127.0.1.1 $host" >> "$R/etc/hosts"
    touch "$R/etc/cloud/cloud-init.disabled"

    local u="$LOGIN_USER"
    ch useradd -m -s /bin/bash -G sudo,adm "$u"
    ch passwd -l "$u" >/dev/null
    install -d -m 700 "$R/home/$u/.ssh"
    install -m 600 "$P/keys" "$R/home/$u/.ssh/authorized_keys"
    ch chown -R "$u:$u" "/home/$u/.ssh"
    echo "$u ALL=(ALL) NOPASSWD:ALL" > "$R/etc/sudoers.d/90-$u"; chmod 440 "$R/etc/sudoers.d/90-$u"
    printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' > "$R/etc/ssh/sshd_config.d/10-spare.conf"

    {
        echo 'network:'
        echo '  version: 2'
        echo '  ethernets:'
        echo '    wired:'
        echo '      match: {name: "e*"}'
        echo '      dhcp4: true'
        if [ -f "$P/wifi-psk" ]; then
            echo '  wifis:'
            echo '    wlan0:'
            echo '      dhcp4: true'
            echo '      dhcp4-overrides: {route-metric: 600}'
            echo '      access-points:'
            # YAML double-quoted scalars: a " or \ in the SSID or passphrase is escaped, never breaks the file.
            yq() { local v="${1//\\/\\\\}"; printf '"%s"' "${v//\"/\\\"}"; }
            printf '        %s:\n' "$(yq "$WIFI_SSID")"
            printf '          password: %s\n' "$(yq "$(cat "$P/wifi-psk")")"
        fi
    } > "$R/etc/netplan/50-spare.yaml"
    chmod 600 "$R/etc/netplan/50-spare.yaml"

    if [ -f "$P/ts-key" ]; then
        install -d -m 700 "$R/etc/flash-spare"
        install -m 600 "$P/ts-key" "$R/etc/flash-spare/tailscale-authkey"
        cat > "$R/etc/systemd/system/spare-tailscale-up.service" <<UNIT
[Unit]
Description=Log in to Tailscale once with the auth key flash-spare.sh left, then delete it
After=tailscaled.service network-online.target
Wants=network-online.target
ConditionPathExists=/etc/flash-spare/tailscale-authkey

[Service]
Type=oneshot
ExecStart=/usr/bin/tailscale up --auth-key=file:/etc/flash-spare/tailscale-authkey --advertise-tags=${TS_TAGS} --hostname=${host}
ExecStartPost=/bin/rm -f /etc/flash-spare/tailscale-authkey

[Install]
WantedBy=multi-user.target
UNIT
        ch systemctl enable spare-tailscale-up.service >/dev/null 2>&1
    fi
    ch systemctl enable tailscaled.service >/dev/null 2>&1 || true

    say "host keys for this board (SSH and dropbear)"
    rm -f "$R"/etc/ssh/ssh_host_* "$R"/etc/dropbear/initramfs/dropbear_*_host_key
    ch ssh-keygen -A >/dev/null
    ch dropbearkey -t ed25519 -f /etc/dropbear/initramfs/dropbear_ed25519_host_key >/dev/null 2>&1
    ch dropbearkey -t ecdsa -s 256 -f /etc/dropbear/initramfs/dropbear_ecdsa_host_key >/dev/null 2>&1
    install -m 600 "$P/keys" "$R/etc/dropbear/initramfs/authorized_keys"
    echo 'DROPBEAR_OPTIONS="-s -g -j -k -I 300 -p 22"' > "$R/etc/dropbear/initramfs/dropbear.conf"

    say "initramfs (flash-kernel copies it to the boot partition)"
    # dropbear needs the Ethernet driver before the root is open; the unlock needs dm-crypt.
    local mf="$R/etc/initramfs-tools/modules" mod
    for mod in macb dm-crypt; do grep -qx "$mod" "$mf" 2>/dev/null || echo "$mod" >> "$mf"; done
    ch update-initramfs -u -k all >"$W/update-initramfs.log" 2>&1 || { cat "$W/update-initramfs.log" >&2; die "update-initramfs"; }
    local kv; kv="$(find "$R/lib/modules" -mindepth 1 -maxdepth 1 -name '*-raspi' -printf '%f\n' | sort -V | tail -1)"
    cmp -s "$R/boot/initrd.img-$kv" "$R/boot/firmware/initrd.img" || die "boot partition initrd.img is not /boot/initrd.img-$kv"
    tail -n 5 "$W/update-initramfs.log"
    # Unpacked in the target, whose tools (zstd) wrote it; the build machine may lack them.
    rm -rf "$R/var/tmp/initrd-check"
    ch unmkinitramfs /boot/firmware/initrd.img /var/tmp/initrd-check >"$W/unmkinitramfs.log" 2>&1 \
        || { cat "$W/unmkinitramfs.log" >&2; die "unmkinitramfs could not unpack the boot partition's initrd.img"; }
    local X="$R/var/tmp/initrd-check" macb
    local M="$X"; [ -d "$X/main" ] && M="$X/main"
    grep -qE "^rootfs[[:space:]]+${ROOT_PART_ON_PI}[[:space:]]" "$M/cryptroot/crypttab" \
        || die "the initramfs crypttab lacks the root line: $(cat "$M/cryptroot/crypttab" 2>/dev/null)"
    [ -x "$M/usr/sbin/dropbear" ] || die "no dropbear in the initramfs"
    ls "$M"/root-*/.ssh/authorized_keys >/dev/null 2>&1 || die "no authorized_keys in the initramfs"
    # Modules sit in the uncompressed first archive (early/), the scripts and config in main/.
    if [ -n "$(find "$X" -name 'macb.ko*')" ]; then macb=module
    elif grep -q '/macb\.ko' "$R/lib/modules/$kv/modules.builtin" 2>/dev/null; then macb=built-in
    else die "no macb (Pi 5 Ethernet) driver: not in the initramfs, not built into $kv"; fi
    cmp -s "$M/etc/dropbear/dropbear_ed25519_host_key" "$R/etc/dropbear/initramfs/dropbear_ed25519_host_key" \
        || die "the initramfs dropbear host key is not this board's"
    rm -rf "$X"
    say "initramfs checked: crypttab root line, dropbear, keys, macb ($macb), this board's host key"

    echo "RECORD hostname $host"
    echo "RECORD ssh_host_ed25519 $(ssh-keygen -lf "$R/etc/ssh/ssh_host_ed25519_key.pub" | awk '{print $2}')"
    echo "RECORD ssh_host_ecdsa $(ssh-keygen -lf "$R/etc/ssh/ssh_host_ecdsa_key.pub" | awk '{print $2}')"
    echo "RECORD dropbear_ed25519 $(ch dropbearkey -y -f /etc/dropbear/initramfs/dropbear_ed25519_host_key | grep '^ssh-' | ssh-keygen -lf - | awk '{print $2}')"
    echo "RECORD luks_uuid $(cryptsetup luksUUID "$p2")"
    echo "RECORD kernel $kv"

    rm -f "$R/usr/sbin/policy-rc.d" "$R/etc/resolv.conf"; mv "$R/etc/resolv.conf.flash-spare" "$R/etc/resolv.conf"
    sync
    cleanup_build; trap - EXIT
}

# The board's EEPROM boot order, NVMe first (0xf416: read right to left, 6 NVMe, 1 SD,
# 4 USB, f restart). Runs on the Pi after the disk is written, so it never stops the
# run: the record carries what happened (RECORD boot_order_before / boot_order_set).
set_boot_order_nvme_first() {
    local want=0xf416 cur conf out
    if ! command -v rpi-eeprom-config >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq rpi-eeprom >/dev/null 2>&1 || true
    fi
    if ! cur="$(rpi-eeprom-config 2>/dev/null | sed -n 's/^BOOT_ORDER=//p' | tail -1)" || [ -z "$cur" ]; then
        say "warning: could not read the EEPROM boot order (rpi-eeprom-config); set BOOT_ORDER=$want on the board by hand"
        echo "RECORD boot_order_before unknown"; echo "RECORD boot_order_set no"; return 0
    fi
    echo "RECORD boot_order_before $cur"
    if [ "$cur" = "$want" ]; then echo "RECORD boot_order_set already"; return 0; fi
    if ! conf="$(mktemp)"; then
        say "warning: mktemp failed; set BOOT_ORDER=$want on the board by hand"
        echo "RECORD boot_order_set no"; return 0
    fi
    if ! rpi-eeprom-config > "$conf" 2>/dev/null; then
        say "warning: could not read the EEPROM config to change it; set BOOT_ORDER=$want on the board by hand"
        rm -f "$conf"; echo "RECORD boot_order_set no"; return 0
    fi
    # Each edit is checked, and the result must hold exactly one BOOT_ORDER line, the wanted one:
    # an old config is never applied as if it were the new one.
    if ! { sed -i "s/^BOOT_ORDER=.*/BOOT_ORDER=$want/" "$conf" \
           && { grep -q '^BOOT_ORDER=' "$conf" || echo "BOOT_ORDER=$want" >> "$conf"; } \
           && [ "$(grep '^BOOT_ORDER=' "$conf")" = "BOOT_ORDER=$want" ]; }; then
        say "warning: could not edit the EEPROM config; set BOOT_ORDER=$want on the board by hand"
        rm -f "$conf"; echo "RECORD boot_order_set no"; return 0
    fi
    if ! out="$(rpi-eeprom-config --apply "$conf" 2>&1)"; then
        say "warning: rpi-eeprom-config --apply failed: $(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
        rm -f "$conf"; echo "RECORD boot_order_set no"; return 0
    fi
    rm -f "$conf"
    # A pending update sits on this SD card's boot partition as pieeprom.upd until the
    # bootloader writes it at the next boot from this card (it then renames the file).
    # With no pieeprom.upd, rpi-eeprom-update wrote the EEPROM itself (flashrom).
    if [ -e /boot/firmware/pieeprom.upd ]; then
        say "boot order $cur -> $want staged: reboot once with this SD card in to write it"
        echo "RECORD boot_order_set at-next-boot-from-sd"
    else
        say "boot order $cur -> $want written"
        echo "RECORD boot_order_set written"
    fi
}

# The run on an SSH target: inputs arrive in a payload directory.
if [ -n "$PAYLOAD_DIR" ]; then
    m="$(cat /sys/class/net/eth0/address)"
    echo "RECORD mac $m"
    # The board's serial (the firmware's) and the NVMe's model, for the spare roster.
    sn="$(tr -d '\0' < /proc/device-tree/serial-number 2>/dev/null || true)"
    nm="$(tr -s ' ' '_' < "/sys/block/${TARGET#/dev/}/device/model" 2>/dev/null | sed 's/^_//; s/_$//' || true)"
    echo "RECORD serial ${sn:-UNKNOWN}"
    echo "RECORD nvme_model ${nm:-UNKNOWN}"
    build_on_this_machine "$TARGET" "$PAYLOAD_DIR" "$m"
    set_boot_order_nvme_first
    exit 0
fi

# ---------------------------------------------------------------------------
# The controlling side: checks the inputs, makes the passphrase, runs the build
# here or on the SSH target, writes the record.
# ---------------------------------------------------------------------------
[ -n "$TARGET" ] || usage
[ -n "$LOGIN_USER" ] || die "--user NAME is required"
echo "$LOGIN_USER" | grep -qE '^[a-z_][a-z0-9_-]{0,31}$' || die "--user '$LOGIN_USER' is not a login name"
[ -n "$KEYS" ] && [ -s "$KEYS" ] || die "--keys FILE is required"
grep -q 'PRIVATE KEY' "$KEYS" && die "$KEYS holds a private key"
# Every key line must be a supported type and parse as a public key, on the same line:
# a whole-file ssh-keygen check skips a bad line when another line parses.
nkeys=0
while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    printf '%s\n' "$line" | grep -qE '^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com) ' \
        || die "$KEYS line '${line:0:40}' is not a supported public key type"
    ssh-keygen -l -f <(printf '%s\n' "$line") >/dev/null 2>&1 \
        || die "$KEYS line '${line:0:40}' is not a public key ssh-keygen can read"
    nkeys=$((nkeys + 1))
done < "$KEYS"
[ "$nkeys" -gt 0 ] || die "$KEYS holds no SSH public key line"
[ -n "$NB_VERSION" ] || die "--netbird-version is required"
if [ -n "$WIFI_SSID$WIFI_PSK_FILE" ]; then
    [ -n "$WIFI_SSID" ] && [ -s "$WIFI_PSK_FILE" ] || die "--wifi-ssid and --wifi-psk-file go together"
    # netplan's YAML quoting escapes \ and "; a control character (a newline included) is refused here.
    [[ "$WIFI_SSID" == *[[:cntrl:]]* ]] && die "--wifi-ssid holds a control character"
    [[ "$(cat "$WIFI_PSK_FILE")" == *[[:cntrl:]]* ]] && die "$WIFI_PSK_FILE holds a control character"
fi
if [ -n "$TS_KEY_FILE" ]; then
    [ -s "$TS_KEY_FILE" ] || die "$TS_KEY_FILE is empty"
    [ -n "$TS_TAGS" ] || die "--tailscale-tags is required with --tailscale-authkey-file"
fi
REMOTE=0
case "$TARGET" in
    /dev/*) [ -n "$MAC" ] || die "--mac is required for a local disk" ;;
    *@*) REMOTE=1 ;;
    *) die "target is /dev/<disk> or <user>@<host>" ;;
esac
if [ -n "$MAC" ]; then
    echo "$MAC" | grep -qiE '^([0-9a-f]{2}:){5}[0-9a-f]{2}$' || die "--mac '$MAC' is not a MAC address"
fi

# The record directory is made and tested before anything is erased: the record is the
# passphrase's first home.
# $OUT must be a directory this user owns, not a link: another owner could swap files in it.
# mktemp names: a link planted in $OUT is never followed by this root run.
[ -L "$OUT" ] && die "the record directory $OUT is a symbolic link"
if ! { mkdir -p "$OUT" && [ -O "$OUT" ] && chmod 700 "$OUT" && probe="$(mktemp "$OUT/.write-test.XXXXXX")" && rm -f "$probe"; }; then
    die "cannot write the record directory $OUT (--out), or this user does not own it"
fi

if [ "$YES" -ne 1 ]; then
    where="$TARGET"; [ "$REMOTE" -eq 1 ] && where="$REMOTE_DEV on $TARGET"
    printf 'Erase %s and write a spare Pi there? Type yes: ' "$where" >&2
    read -r answer; [ "$answer" = yes ] || die "not confirmed"
fi

STAGE="$(mktemp -d)"; chmod 700 "$STAGE"
trap 'rm -rf "$STAGE"' EXIT
cp "$KEYS" "$STAGE/keys"
# No pipe into head: under pipefail the writer's SIGPIPE would end the run.
words="$(LC_ALL=C tr -dc 'A-Za-z0-9' < <(head -c 2048 /dev/urandom))"
[ ${#words} -ge 32 ] || die "could not make a passphrase"
printf '%s' "${words:0:32}" > "$STAGE/words"; unset words
[ -n "$WIFI_PSK_FILE" ] && cp "$WIFI_PSK_FILE" "$STAGE/wifi-psk"
[ -n "$TS_KEY_FILE" ] && cp "$TS_KEY_FILE" "$STAGE/ts-key"

REC="$STAGE/record"
if [ "$REMOTE" -eq 1 ]; then
    say "running the build on $TARGET ($REMOTE_DEV)"
    args=(--user "$LOGIN_USER" --netbird-version "$NB_VERSION" --iter-time "$ITER_TIME")
    [ -n "$WIFI_SSID" ] && args+=(--wifi-ssid "$WIFI_SSID")
    [ -n "$TS_TAGS" ] && args+=(--tailscale-tags "$TS_TAGS")
    q() { printf '%q ' "$@"; }
    {
        # shellcheck disable=SC2016  # $D is expanded by the remote shell
        echo 'set -euo pipefail; D="$(mktemp -d /run/flash-spare.XXXXXX)"; chmod 700 "$D"; trap "rm -rf \"$D\"" EXIT'
        echo "base64 -d <<'PAYLOAD' | tar -xz -C \"\$D\""
        files=(keys words); [ -f "$STAGE/wifi-psk" ] && files+=(wifi-psk); [ -f "$STAGE/ts-key" ] && files+=(ts-key)
        tar -cz -C "$STAGE" "${files[@]}" | base64
        echo 'PAYLOAD'
        echo "cat > \"\$D/flash-spare.sh\" <<'SCRIPT'"
        cat "$0"
        echo 'SCRIPT'
        echo "bash \"\$D/flash-spare.sh\" --payload-dir \"\$D\" $(q "${args[@]}") $(q "$REMOTE_DEV")"
    } | ssh -T "$TARGET" sudo bash -s | tee "$REC" | sed 's/^/  /' >&2
else
    build_on_this_machine "$TARGET" "$STAGE" "$MAC" | tee "$REC" | sed 's/^/  /' >&2
    {
        echo "RECORD mac $MAC"
        printf 'RECORD %s UNKNOWN\n' serial nvme_model
        echo "RECORD boot_order_set not-on-this-machine"
    } >> "$REC"
fi
field() { awk -v f="$1" '$1=="RECORD" && $2==f {print $3}' "$REC" | tail -1; }
MAC="$(field mac)"; HOST="$(field hostname)"
[ -n "$MAC" ] && [ -n "$HOST" ] || die "the build returned no record"
DATE="$(date -u +%F)"
TITLE="$HOST"   # rpi5-spare-<mac6>, the 1Password item title

# The record file is written first, with the passphrase, so a failed 1Password write never loses it:
# the EXIT trap removes $STAGE (and the passphrase in it) whatever happens after this point.
write_record() {   # $1 = 1: the file holds the passphrase
    local tmp
    tmp="$(mktemp "$OUT/.$TITLE.env.XXXXXX")" || return 1
    ( umask 077
      {
        echo "title=$TITLE"; echo "mac=$MAC"; echo "state=spare"; echo "hostname=$HOST"; echo "flashed=$DATE"
        for f in ssh_host_ed25519 ssh_host_ecdsa dropbear_ed25519 luks_uuid kernel serial nvme_model boot_order_before boot_order_set; do echo "$f=$(field "$f")"; done
        echo "base_image_xz_sha256=$BASE_SHA256"
        if [ "$1" = 1 ]; then
            pw="$(cat "$STAGE/words")" && [ -n "$pw" ] || exit 1
            echo "luks_passphrase=$pw"
        fi
      } > "$tmp" ) || return 1
    mv -f "$tmp" "$OUT/$TITLE.env" || return 1
}
if ! write_record 1; then
    trap - EXIT   # keep $STAGE: it holds the only copy of the passphrase
    die "could not write $OUT/$TITLE.env; the passphrase is kept in $STAGE/words (0700): store it, then delete $STAGE"
fi
OP_FAILED=0
if [ -n "$OP_VAULT" ]; then
    say "1Password: item $TITLE in vault $OP_VAULT"
    # The passphrase goes to op in a 0600 template file, never on its command line (visible in ps).
    # The record file holds the passphrase at this point, so stopping here loses nothing.
    pw="$(cat "$STAGE/words")" && [[ "$pw" =~ ^[A-Za-z0-9]{32}$ ]] \
        || die "the passphrase is not 32 characters of [A-Za-z0-9]; it is in $OUT/$TITLE.env"
    ( umask 077
      printf '{"fields":[{"id":"luks_passphrase","label":"luks_passphrase","type":"CONCEALED","value":"%s"}]}\n' \
          "$pw" > "$STAGE/op-template.json" ) || die "could not write the op template; the passphrase is in $OUT/$TITLE.env"
    unset pw
    if op item create --vault "$OP_VAULT" --category "Server" --title "$TITLE" --template "$STAGE/op-template.json" \
        "mac[text]=$MAC" "state[text]=spare" "hostname[text]=$HOST" \
        "ssh_host_ed25519[text]=$(field ssh_host_ed25519)" "ssh_host_ecdsa[text]=$(field ssh_host_ecdsa)" \
        "dropbear_ed25519[text]=$(field dropbear_ed25519)" "luks_uuid[text]=$(field luks_uuid)" \
        "serial[text]=$(field serial)" "nvme_model[text]=$(field nvme_model)" \
        "boot_order_set[text]=$(field boot_order_set)" "flashed[text]=$DATE" >/dev/null; then
        write_record 0
    else
        OP_FAILED=1
    fi
    rm -f "$STAGE/op-template.json"
fi
if [ -z "$OP_VAULT" ] || [ "$OP_FAILED" = 1 ]; then
    [ "$OP_FAILED" = 1 ] && say "warning: the 1Password write to vault $OP_VAULT failed; the passphrase is only in the record file"
    say "record: $OUT/$TITLE.env (holds the passphrase: move it to 1Password, then delete the file)"
else
    say "record: $OUT/$TITLE.env"
fi
case "$(field boot_order_set)" in
    already|written) ;;
    at-next-boot-from-sd) say "next: reboot the Pi once with the SD card in; the bootloader writes BOOT_ORDER=0xf416, then boots the NVMe" ;;
    *) say "warning: the board's boot order is not set by this run; on the Pi: rpi-eeprom-config, BOOT_ORDER=0xf416 (NVMe first)" ;;
esac
printf '%s  spare  %s\n' "$MAC" "$DATE"
[ "$OP_FAILED" = 0 ] || exit 3
