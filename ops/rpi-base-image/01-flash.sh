#!/usr/bin/env bash
# The colour variables are fixed escape codes, so they are safe in printf formats.
# shellcheck disable=SC2059
set -euo pipefail

# =============================================================
# Flash Ubuntu + cloud-init to SD card for the Pi 5 base image
# Runs on macOS or Linux.
# =============================================================
# Usage:
#   ./01-flash.sh [--dry-run] [--allow-non-removable] <disk> <image.img.xz|image.img>
#
#   macOS:  ./01-flash.sh /dev/diskN  ~/Downloads/ubuntu-24.04-preinstalled-server-arm64+raspi.img.xz
#   Linux:  ./01-flash.sh /dev/sdX    ~/Downloads/ubuntu-24.04-preinstalled-server-arm64+raspi.img.xz
#           (also /dev/mmcblkN for a built-in SD reader, /dev/nvmeXnY)
#
# Find the SD card with `diskutil list` (macOS) or
# `lsblk -d -o NAME,SIZE,RM,TRAN,MODEL` (Linux).
#
# Before anything is written, the script refuses a target that:
#   - is not a whole disk of the form above,
#   - is not removable, USB or an SD card (override: --allow-non-removable),
#   - holds the running system's root filesystem `/`,
#   - (Linux) has any partition mounted. Unmount it first, e.g.
#     `udisksctl unmount -b /dev/sdX1` or `sudo umount /dev/sdX1`.
#
# --dry-run runs every check above, prints what would be written and
# copied, and exits without unmounting, writing or asking for sudo.
#
# With AUTHORIZED_KEYS_FILE set to a key list (goatbuilder image sets it),
# every key of the list goes on the card's user-data in place of the
# placeholder line, and this checkout's user-data is left as it is. A key list
# holds one OpenSSH public key a line (type, base64 key, optional comment);
# blank lines and lines starting with # are skipped. A line that is not exactly
# one key stops the run, naming the file and line. Without it, the checkout's
# user-data must carry a key already (00-prerequisites.sh can put one there).
#
# A real run asks for root once: after you confirm, the whole step (the write,
# the boot files, the read-back with 01b-verify-image.sh, and the unmount)
# runs as one root process, so nothing in it asks again. On macOS the card is
# unmounted at the end, not ejected: /dev/diskN stays, so goatbuilder's
# verify-image can read it again, and the card can be removed. With no
# terminal (a launcher or an agent driving it) sudo asks through SUDO_ASKPASS.
#
# Prerequisites:
#   - Ubuntu Server 24.04 ARM64 preinstalled image (for Raspberry Pi)
#     Download: https://ubuntu.com/download/raspberry-pi
#   - SD card inserted
#   - A key list in AUTHORIZED_KEYS_FILE, or your SSH public key in
#     user-data (00-prerequisites.sh can set it)
#   - xz; on macOS also pv (progress bar)
#   - Linux: util-linux (lsblk, findmnt, mount); parted (partprobe) or
#     blockdev; udevadm where udev runs
# =============================================================

# --- Colors & helpers ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

info()  { printf "${CYAN}>${NC} %s\n" "$*"; }
step()  { printf "\n${BOLD}${BLUE}=== %s ===${NC}\n" "$*"; }
ok()    { printf "${GREEN}[ok]${NC} %s\n" "$*"; }
warn()  { printf "${YELLOW}[warn]${NC} %s\n" "$*" >&2; }
error() { printf "${RED}[error]${NC} %s\n" "$*" >&2; }

banner() {
    echo ""
    printf "${BOLD}%s${NC}\n\n" "$1"
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYS_BLOCK=/sys/block

# What lands on the boot partition: "<source relative to SCRIPT_DIR> <destination
# relative to the boot partition root>". Every line is required; a missing
# source stops the run instead of being skipped. The helper scripts go both to
# the root (the console path runs /mnt/boot/encrypt-rootfs.sh) and under
# helper-scripts/ (the headless path runs /mnt/boot/helper-scripts/encrypt-rootfs.sh).
BOOT_COPY_LIST='
cloud-init-configs/user-data user-data
02-clone-to-nvme.sh 02-clone-to-nvme.sh
03-prepare-encryption.sh 03-prepare-encryption.sh
03b-headless-dropbear-unlock.sh 03b-headless-dropbear-unlock.sh
04-enroll-yubikey.sh 04-enroll-yubikey.sh
04-bind-tang.sh 04-bind-tang.sh
05-enable-fips.sh 05-enable-fips.sh
helper-scripts/encrypt-rootfs.sh encrypt-rootfs.sh
helper-scripts/encrypt-rootfs-unlock.sh encrypt-rootfs-unlock.sh
'
# Copied when present: the WiFi config is optional.
BOOT_OPTIONAL_LIST='
cloud-init-configs/network-config network-config
'

# --- OS and disk checks (each returns non-zero with the reason on stderr) ---

host_os() {
    case "$(uname -s)" in
        Darwin) echo darwin ;;
        Linux)  echo linux ;;
        *)      error "Unsupported OS: $(uname -s) (macOS or Linux only)"; return 1 ;;
    esac
}

# disk_path_valid <os> <disk>: a whole disk, never a partition.
disk_path_valid() {
    case "$1" in
        darwin) [[ "$2" =~ ^/dev/disk[0-9]+$ ]] ;;
        linux)  [[ "$2" =~ ^/dev/(sd[a-z]+|mmcblk[0-9]+|nvme[0-9]+n[0-9]+)$ ]] ;;
        *)      return 1 ;;
    esac
}

disk_path_hint() {
    case "$1" in
        darwin) echo "/dev/diskN" ;;
        *)      echo "/dev/sdX, /dev/mmcblkN or /dev/nvmeXnY" ;;
    esac
}

# boot_partition_of <disk>: /dev/sdb -> /dev/sdb1, /dev/mmcblk0 -> /dev/mmcblk0p1.
boot_partition_of() {
    case "$1" in
        /dev/disk*)                 echo "${1}s1" ;;
        *[0-9])                     echo "${1}p1" ;;
        *)                          echo "${1}1" ;;
    esac
}

is_block_device() { [ -b "$1" ]; }

# linux_disk_refusal <disk> <allow_non_removable 0|1>
linux_disk_refusal() {
    local disk="$1" allow="$2" name dtype rmflag tran sdcard=0 rootsrc line node mp mounted=""
    name="${disk#/dev/}"

    if ! is_block_device "$disk"; then
        error "$disk is not a block device"
        return 1
    fi
    dtype="$(lsblk -dnro TYPE "$disk" 2>/dev/null || true)"
    if [ "$dtype" != "disk" ]; then
        error "$disk is not a whole disk (lsblk TYPE: ${dtype:-unknown})"
        return 1
    fi

    # The disk holding / (through any partition, LUKS or LVM layer).
    rootsrc="$(findmnt -nvo SOURCE / 2>/dev/null || true)"
    if [ -n "$rootsrc" ] && lsblk -nrpso NAME "$rootsrc" 2>/dev/null | grep -qxF "$disk"; then
        error "$disk holds the running system's root filesystem / ($rootsrc). Refusing."
        return 1
    fi

    # Any mounted filesystem on the disk or its partitions.
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        node="${line%% *}"
        mp=""
        [ "$node" != "$line" ] && mp="${line#* }"
        [ -z "$mp" ] && continue
        if [ "$mp" = "/" ]; then
            error "$disk holds the running system's root filesystem / ($node). Refusing."
            return 1
        fi
        mounted="${mounted}  ${node} on ${mp}
"
    done < <(lsblk -nrpo NAME,MOUNTPOINT "$disk" 2>/dev/null || true)
    if [ -n "$mounted" ]; then
        error "$disk has mounted filesystems. Unmount them first (udisksctl unmount -b <partition>, or sudo umount <partition>):"
        printf '%s' "$mounted" >&2
        return 1
    fi

    rmflag="$(lsblk -dnro RM "$disk" 2>/dev/null || true)"
    tran="$(lsblk -dnro TRAN "$disk" 2>/dev/null || true)"
    case "$name" in
        mmcblk*)
            # Built-in readers often report RM=0; the card type says SD vs soldered eMMC.
            if [ "$(cat "$SYS_BLOCK/$name/device/type" 2>/dev/null || true)" = "SD" ]; then
                sdcard=1
            fi
            ;;
    esac
    if [ "$rmflag" != "1" ] && [ "$tran" != "usb" ] && [ "$sdcard" != "1" ]; then
        if [ "$allow" = "1" ]; then
            warn "$disk is not removable, USB or an SD card (RM=${rmflag:-?} TRAN=${tran:-none}); continuing because --allow-non-removable was given"
        else
            error "$disk is not removable, USB or an SD card (RM=${rmflag:-?} TRAN=${tran:-none}). Refusing; pass --allow-non-removable if this really is the target."
            return 1
        fi
    fi
    return 0
}

# darwin_disk_refusal <disk> <allow_non_removable 0|1>
darwin_disk_refusal() {
    local disk="$1" allow="$2" name details rootinfo location removable protocol
    name="${disk#/dev/}"

    if ! details="$(diskutil info "$disk" 2>/dev/null)"; then
        error "diskutil does not know $disk"
        return 1
    fi
    rootinfo="$(diskutil info / 2>/dev/null || true)"
    if printf '%s\n' "$rootinfo" | grep -Eq "^[[:space:]]*(Part of Whole|APFS Physical Store):[[:space:]]+${name}(s[0-9]+)?[[:space:]]*$"; then
        error "$disk holds the running system's root filesystem /. Refusing."
        return 1
    fi

    location="$(printf '%s\n' "$details" | sed -n 's/^[[:space:]]*Device Location:[[:space:]]*//p' | head -1)"
    removable="$(printf '%s\n' "$details" | sed -n 's/^[[:space:]]*Removable Media:[[:space:]]*//p' | head -1)"
    protocol="$(printf '%s\n' "$details" | sed -n 's/^[[:space:]]*Protocol:[[:space:]]*//p' | head -1)"
    case "$removable|$protocol|$location" in
        Removable\|*|*\|USB\|*|*\|Secure\ Digital\|*|*\|External) return 0 ;;
    esac
    if [ "$allow" = "1" ]; then
        warn "$disk is not removable, USB or an SD card (${location:-?}, ${removable:-?}, ${protocol:-?}); continuing because --allow-non-removable was given"
        return 0
    fi
    error "$disk is not removable, USB or an SD card (${location:-?}, ${removable:-?}, ${protocol:-?}). Refusing; pass --allow-non-removable if this really is the target."
    return 1
}

# disk_refusal <os> <disk> <allow>: path, then device checks. Non-zero = refuse.
disk_refusal() {
    if ! disk_path_valid "$1" "$2"; then
        error "Invalid disk path: $2 (expected $(disk_path_hint "$1"), a whole disk, not a partition)"
        return 1
    fi
    case "$1" in
        darwin) darwin_disk_refusal "$2" "$3" ;;
        linux)  linux_disk_refusal "$2" "$3" ;;
    esac
}

# --- The key list (AUTHORIZED_KEYS_FILE) ---

# The key types a key list may hold.
KEY_TYPES='ssh-ed25519 ecdsa-sha2-nistp256 ecdsa-sha2-nistp384 ecdsa-sha2-nistp521 sk-ssh-ed25519@openssh.com sk-ecdsa-sha2-nistp256@openssh.com ssh-rsa'
# A key list larger than this is not one.
KEYS_MAX_BYTES=65536
# The number of keys load_keys took.
KEYS_COUNT=0

key_type_known() {
    case " $KEY_TYPES " in *" $1 "*) return 0 ;; esac
    return 1
}

# key_line_valid <line>: exactly one public key, "<type> <base64>[ <comment>]",
# in characters that need no quoting in YAML's double quotes or in a shell: a
# comment holds only letters, digits, spaces and . _ - @ + = : , / ( ).
key_line_valid() {
    local re='^([a-z0-9@.-]+) ([A-Za-z0-9+/]+={0,2})( [A-Za-z0-9 ._@+=:,/()-]+)?$'
    local typ body comment w words
    [[ "$1" =~ $re ]] || return 1
    typ="${BASH_REMATCH[1]}"; body="${BASH_REMATCH[2]}"; comment="${BASH_REMATCH[3]}"
    key_type_known "$typ" || return 1
    [ "${#body}" -ge 16 ] && [ "${#body}" -le 16384 ] && [ $(( ${#body} % 4 )) -eq 0 ] || return 1
    [ "${#comment}" -le 256 ] || return 1
    # A second key in the comment is a second key on the line.
    read -r -a words <<< "$comment"
    for w in ${words[@]+"${words[@]}"}; do
        key_type_known "$w" && return 1
    done
    return 0
}

# load_keys <list> <out>: every key of the list, once each by type and key, as
# "<type> <base64>[ <comment>]" lines in <out>; sets KEYS_COUNT. A line that is
# not exactly one key stops it, naming the file and line and never the line's
# text (the list is read as root, so it prints none of what it read).
load_keys() {
    local file="$1" out="$2" n=0 line typ rest body seen="|"
    KEYS_COUNT=0
    if [ ! -f "$file" ] || [ ! -r "$file" ]; then
        error "Key list $file: not a file that can be read"
        return 1
    fi
    if [ "$(wc -c < "$file" | tr -d '[:space:]')" -gt "$KEYS_MAX_BYTES" ]; then
        error "Key list $file: larger than $KEYS_MAX_BYTES bytes, so not a key list"
        return 1
    fi
    : > "$out" || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        line="${line%$'\r'}"
        # Leading and trailing blanks.
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        case "$line" in ''|'#'*) continue ;; esac
        if ! key_line_valid "$line"; then
            error "Key list $file:$n: not exactly one OpenSSH public key (a key type, its base64 key, and a comment of letters, digits, spaces and . _ - @ + = : , / ( ) only; no options before the key)"
            return 1
        fi
        typ="${line%% *}"; rest="${line#* }"; body="${rest%% *}"
        case "$seen" in *"|$typ $body|"*) continue ;; esac
        seen="$seen$typ $body|"
        printf '%s\n' "$line" >> "$out"
        KEYS_COUNT=$((KEYS_COUNT + 1))
    done < <(head -c "$KEYS_MAX_BYTES" "$file")
    if [ "$KEYS_COUNT" -eq 0 ]; then
        error "Key list $file: no public key in it"
        return 1
    fi
}

# render_user_data <template> <keys>: the template with its one placeholder
# line replaced by one ssh_authorized_keys item a key, at its indent, each in
# YAML double quotes (load_keys lets no quote or backslash in).
render_user_data() {
    local tpl="$1" keys="$2" line indent k found=0
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            *"- REPLACE_WITH_YOUR_PUBLIC_KEY")
                indent="${line%%-*}"
                case "$indent" in *[!\ ]*) error "user-data: the key placeholder is not a list item of its own"; return 1 ;; esac
                found=$((found + 1))
                while IFS= read -r k; do
                    [ -z "$k" ] || printf '%s- "%s"\n' "$indent" "$k"
                done < "$keys"
                ;;
            *) printf '%s\n' "$line" ;;
        esac
    done < "$tpl"
    if [ "$found" -ne 1 ]; then
        error "user-data: $found key placeholder lines (- REPLACE_WITH_YOUR_PUBLIC_KEY), and the key list takes the place of exactly one"
        return 1
    fi
}

# boot_source <src>: the file that is copied for <src> of the copy list: the
# user-data rendered from the key list when there is one.
boot_source() {
    if [ "$1" = cloud-init-configs/user-data ] && [ -n "$RENDERED_USER_DATA" ]; then
        printf '%s\n' "$RENDERED_USER_DATA"
    else
        printf '%s\n' "$SCRIPT_DIR/$1"
    fi
}

# image_size <file>: bytes, on BSD and GNU alike.
image_size() { wc -c < "$1" | tr -d '[:space:]'; }

# copy_boot_files <boot mount> [cmd prefix]: copy the list, then verify it landed.
copy_boot_files() {
    local dest="$1" pfx="${2:-}" src dst missing=0
    # Check every source first so a missing one stops before anything is copied.
    while read -r src dst; do
        [ -z "$src" ] && continue
        if [ ! -f "$SCRIPT_DIR/$src" ]; then
            error "Missing from the repo checkout: $SCRIPT_DIR/$src"
            missing=1
        fi
    done <<< "$BOOT_COPY_LIST"
    [ ! -d "$SCRIPT_DIR/helper-scripts" ] && { error "Missing: $SCRIPT_DIR/helper-scripts/"; missing=1; }
    [ "$missing" = 0 ] || return 1

    while read -r src dst; do
        [ -z "$src" ] && continue
        $pfx cp "$(boot_source "$src")" "$dest/$dst"
        ok "Copied $dst"
    done <<< "$BOOT_COPY_LIST"
    while read -r src dst; do
        [ -z "$src" ] && continue
        if [ -f "$SCRIPT_DIR/$src" ]; then
            $pfx cp "$SCRIPT_DIR/$src" "$dest/$dst"
            ok "Copied $dst"
        fi
    done <<< "$BOOT_OPTIONAL_LIST"
    $pfx mkdir -p "$dest/helper-scripts"
    $pfx cp -R "$SCRIPT_DIR/helper-scripts/." "$dest/helper-scripts/"
    ok "Copied helper-scripts/"

    while read -r src dst; do
        [ -z "$src" ] && continue
        [ -f "$dest/$dst" ] || { error "Not on the boot partition after copy: $dst"; missing=1; }
    done <<< "$BOOT_COPY_LIST"
    for src in "$SCRIPT_DIR"/helper-scripts/*; do
        [ -f "$dest/helper-scripts/$(basename "$src")" ] || { error "Not on the boot partition after copy: helper-scripts/$(basename "$src")"; missing=1; }
    done
    [ "$missing" = 0 ]
}

print_plan() {
    local os="$1" disk="$2" image="$3" target="$2"
    [ "$os" = darwin ] && target="/dev/r${disk#/dev/}"
    info "Would write $image to $target"
    if [ "$os" = linux ]; then
        info "  dd of=$target bs=4M conv=fsync status=progress iflag=fullblock"
        info "Would mount $(boot_partition_of "$disk") at a temporary directory"
    else
        info "  pv | dd of=$target bs=4m"
        info "Would mount the boot partition with diskutil mountDisk $disk"
    fi
    if [ -n "${AUTHORIZED_KEYS_FILE:-}" ]; then
        info "Would write user-data with the $KEYS_COUNT SSH public keys of $AUTHORIZED_KEYS_FILE in place of its placeholder"
    fi
    info "Would copy to the boot partition:"
    local src dst
    while read -r src dst; do
        [ -z "$src" ] && continue
        printf '    %s\n' "$dst"
    done <<< "$BOOT_COPY_LIST"
    while read -r src dst; do
        [ -z "$src" ] && continue
        printf '    %s (if present)\n' "$dst"
    done <<< "$BOOT_OPTIONAL_LIST"
    printf '    helper-scripts/\n'
}

usage() {
    echo "Usage: $0 [--dry-run] [--allow-non-removable] <disk> /path/to/ubuntu-image.img.xz"
    echo ""
    echo "  macOS disk: /dev/diskN          find it with: diskutil list"
    echo "  Linux disk: /dev/sdX, /dev/mmcblkN, /dev/nvmeXnY"
    echo "                                  find it with: lsblk -d -o NAME,SIZE,RM,TRAN,MODEL"
}

# --- State for cleanup ---
LINUX_MNT=""
LINUX_MOUNTED=0
SUDO=""
# Root's private copy of the key list and the card's user-data rendered from it.
KEYS_DIR=""
RENDERED_USER_DATA=""
# Where macOS mounts the card's boot partition.
BOOT_VOLUMES="${BOOT_VOLUMES:-/Volumes}"

cleanup() {
    local rc=$?
    if [ "$LINUX_MOUNTED" = 1 ]; then
        $SUDO umount "$LINUX_MNT" 2>/dev/null || warn "Could not unmount $LINUX_MNT"
    fi
    if [ -n "$LINUX_MNT" ]; then rmdir "$LINUX_MNT" 2>/dev/null || true; fi
    if [ -n "$KEYS_DIR" ]; then rm -rf "$KEYS_DIR"; fi
    if [ "$rc" -ne 0 ] && [ "${WRITE_STARTED:-0}" = 1 ]; then
        error "Script failed. SD card may be in an inconsistent state."
    fi
    return "$rc"
}

write_image() {
    local os="$1" target="$2" image="$3" size
    if [ "$os" = linux ]; then
        if [[ "$image" == *.xz ]]; then
            info "Decompressing and writing..."
            xz -dc "$image" | $SUDO dd of="$target" bs=4M conv=fsync status=progress iflag=fullblock
        else
            info "Writing image..."
            $SUDO dd if="$image" of="$target" bs=4M conv=fsync status=progress iflag=fullblock
        fi
        return
    fi
    if [[ "$image" == *.xz ]]; then
        # Get decompressed size for progress, decompress and write
        size=$(xz --robot --list "$image" 2>/dev/null | awk '/^totals/{print $5}')
        info "Decompressing and writing..."
        if [ -n "$size" ] && [ "$size" -gt 0 ] 2>/dev/null; then
            xz -dc "$image" | pv -s "$size" -petra | $SUDO dd of="$target" bs=4m
        else
            xz -dc "$image" | pv -petra | $SUDO dd of="$target" bs=4m
        fi
    else
        size=$(image_size "$image")
        info "Writing image..."
        pv -s "$size" -petra "$image" | $SUDO dd of="$target" bs=4m
    fi
}

main() {
    local dry_run=0 allow=0 os disk image user_data placeholder=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) dry_run=1; shift ;;
            --allow-non-removable) allow=1; shift ;;
            -h|--help) usage; exit 0 ;;
            --as-root)
                [ "$dry_run" = 0 ] || { error "--as-root writes the card: it does not take --dry-run"; exit 1; }
                shift; as_root_main "$@"; exit $? ;;
            --) shift; break ;;
            -*) error "Unknown option: $1"; usage; exit 1 ;;
            *) break ;;
        esac
    done
    disk="${1:-}"
    image="${2:-}"
    if [ -z "$disk" ] || [ -z "$image" ]; then
        usage
        exit 1
    fi

    trap cleanup EXIT
    banner "Base Image SD Card Flash"
    os="$(host_os)"

    case "$image" in
        *.img.xz|*.img) ;;
        *) error "Image must be .img or .img.xz: $image"; exit 1 ;;
    esac
    if [ ! -f "$image" ]; then
        error "Image not found: $image"
        exit 1
    fi

    step "Checking $disk"
    disk_refusal "$os" "$disk" "$allow" || exit 1
    ok "$disk passes the target checks"

    user_data="$SCRIPT_DIR/cloud-init-configs/user-data"
    if [ ! -f "$user_data" ]; then
        error "user-data not found at $user_data"
        exit 1
    fi
    grep -q "REPLACE_WITH_YOUR_PUBLIC_KEY" "$user_data" && placeholder=1

    # A key list: checked here, before anything asks for root, and again as
    # root, which reads it once and writes the card from what it read.
    if [ -n "${AUTHORIZED_KEYS_FILE:-}" ]; then
        case "$AUTHORIZED_KEYS_FILE" in /*) ;; *) AUTHORIZED_KEYS_FILE="$PWD/$AUTHORIZED_KEYS_FILE" ;; esac
        load_keys "$AUTHORIZED_KEYS_FILE" /dev/null || exit 1
        ok "Key list: $KEYS_COUNT SSH public keys from $AUTHORIZED_KEYS_FILE go on the card's user-data"
        placeholder=0
    fi

    if [ "$dry_run" = 1 ]; then
        if [ "$placeholder" = 1 ]; then
            warn "user-data still has the SSH key placeholder; a real run stops here"
        fi
        print_plan "$os" "$disk" "$image"
        ok "Dry run: nothing written"
        exit 0
    fi

    # Check SSH key is configured
    if [ "$placeholder" = 1 ]; then
        error "user-data still has the SSH key placeholder: give a key list in AUTHORIZED_KEYS_FILE (goatbuilder image does), or put your public key in user-data (00-prerequisites.sh can)"
        exit 1
    fi

    if [ "$os" = darwin ] && ! command -v pv &>/dev/null; then
        error "pv not found. Install it: brew install pv"
        exit 1
    fi
    if [[ "$image" == *.xz ]] && ! command -v xz &>/dev/null; then
        error "xz not found. Run ./00-prerequisites.sh"
        exit 1
    fi

    # Safety check: a person confirms at a terminal; goatbuilder's --yes confirms
    # by naming the same disk in FLASH_ERASE_CONFIRMED. With neither, nothing is written.
    printf "${YELLOW}${BOLD}WARNING:${NC} This will erase ${BOLD}%s${NC}\n" "$disk"
    if [ "${FLASH_ERASE_CONFIRMED:-}" = "$disk" ]; then
        info "Erasing $disk: confirmed with --yes"
    elif [ -t 0 ]; then
        echo "Press Ctrl+C to cancel, Enter to continue..."
        read -r
    else
        error "There is no terminal to confirm erasing $disk: run it at a terminal, or confirm it with goatbuilder's --yes"
        exit 1
    fi

    # One elevation for the whole step, asked before any progress output.
    if [ "$(id -u)" -ne 0 ]; then
        info "Writing the card and reading it back needs root: sudo asks once, for the whole step."
        flash_as_root "$os" "$disk" "$image" "$allow"
    else
        flash_step "$os" "$disk" "$image"
    fi

    printf "\n${GREEN}${BOLD}=== Done ===${NC}\n"
    echo "1. Insert SD card into Pi and boot"
    echo "2. Wait 3-5 minutes for cloud-init to complete"
    echo "3. Find Pi IP: nmap -sn 192.168.x.0/24 (or check router)"
    echo "4. SSH in: ssh goatnet@<PI_IP>  (or ubuntu@<PI_IP> as fallback)"
    echo ""
    echo "If deploying to NVMe (recommended for Pi 5):"
    printf "5. ${CYAN}sudo bash 02-clone-to-nvme.sh${NC}\n"
    echo "   Then remove SD card and boot from NVMe."
    echo ""
    echo "Then continue with encryption:"
    printf "6. ${CYAN}sudo bash 03-prepare-encryption.sh${NC}\n"
    echo ""
    echo "See README.md for full steps."
}

flash_darwin() {
    local disk="$1" image="$2" raw boot="" mount_point
    step "Step 1: Unmounting $disk"
    diskutil unmountDisk "$disk"
    ok "Unmounted"

    step "Step 2: Flashing image to $disk"
    raw="/dev/r${disk#/dev/}"
    WRITE_STARTED=1
    write_image darwin "$raw" "$image"
    ok "Flash complete"

    step "Step 3: Waiting for partitions to mount"
    sleep 3
    diskutil mountDisk "$disk"

    # Find the boot partition (system-boot)
    for mount_point in "$BOOT_VOLUMES/system-boot" "$BOOT_VOLUMES/BOOT" "$BOOT_VOLUMES/boot-firmware"; do
        if [ -d "$mount_point" ]; then
            boot="$mount_point"
            break
        fi
    done
    if [ -z "$boot" ]; then
        error "Could not find boot partition mount point"
        info "Check: ls $BOOT_VOLUMES/"
        exit 1
    fi
    ok "Boot partition: $boot"
    # Spotlight indexes a volume it sees mounted; off at once, so the card is
    # mounted for as short a time as the copy takes and indexed not at all.
    mdutil -i off "$boot" >/dev/null 2>&1 || warn "Could not turn Spotlight off on $boot"

    step "Step 4: Copying configs to $boot"
    # macOS cp writes a ._ file beside each copy that has extended attributes
    # on a FAT volume; COPYFILE_DISABLE stops it.
    COPYFILE_DISABLE=1 copy_boot_files "$boot"

    step "Step 5: Unmounting $disk"
    diskutil unmountDisk "$disk"
    ok "Unmounted"
}

flash_linux() {
    local disk="$1" image="$2" part i
    part="$(boot_partition_of "$disk")"

    step "Step 1: Flashing image to $disk"
    WRITE_STARTED=1
    write_image linux "$disk" "$image"
    sync
    ok "Flash complete"

    step "Step 2: Re-reading the partition table"
    if command -v partprobe &>/dev/null; then
        $SUDO partprobe "$disk" || warn "partprobe $disk failed"
    else
        $SUDO blockdev --rereadpt "$disk" || warn "blockdev --rereadpt $disk failed"
    fi
    if command -v udevadm &>/dev/null; then
        $SUDO udevadm settle || true
    fi
    for i in 1 2 3 4 5 6 7 8 9 10; do
        is_block_device "$part" && break
        [ "$i" = 10 ] && { error "Boot partition $part did not appear"; exit 1; }
        sleep 1
    done
    ok "Boot partition: $part"

    step "Step 3: Mounting $part"
    LINUX_MNT="$(mktemp -d "${TMPDIR:-/tmp}/rpi-boot.XXXXXX")"
    $SUDO mount "$part" "$LINUX_MNT"
    LINUX_MOUNTED=1
    ok "Mounted at $LINUX_MNT"

    step "Step 4: Copying configs to $part"
    copy_boot_files "$LINUX_MNT" "$SUDO"
    sync

    step "Step 5: Unmounting $part"
    $SUDO umount "$LINUX_MNT"
    LINUX_MOUNTED=0
    rmdir "$LINUX_MNT"
    LINUX_MNT=""
    ok "Unmounted"
}

# as_root <command...>: run it once as root. With no terminal, sudo can only ask
# through an askpass helper, so -A is given when SUDO_ASKPASS names one. sudo
# asks the helper again after an answer that fails, and a helper that times out
# gives an empty answer, so sudo is handed a one-time helper instead: it opens
# the real helper's dialog once, and every later ask fails at once. A dialog
# that timed out or was answered wrong ends the step; nothing asks again.
as_root() {
    if [ ! -t 0 ] && [ -n "${SUDO_ASKPASS:-}" ]; then
        local once rc=0
        if ! once="$(askpass_once "$SUDO_ASKPASS")"; then
            # Where no helper can run from TMPDIR (a noexec mount), sudo asks
            # through the real helper, as it would without this.
            sudo -A -- "$@"
            return
        fi
        SUDO_ASKPASS="$once/askpass" sudo -A -- "$@" || rc=$?
        rm -rf "$once"
        return "$rc"
    else
        sudo -- "$@"
    fi
}

# sq <text>: the text as one single-quoted shell word.
sq() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

# askpass_once <helper>: a private directory holding a helper that runs
# <helper> on its first call only; prints the directory.
askpass_once() {
    local d
    d="$(mktemp -d "${TMPDIR:-/tmp}/askpass-once.XXXXXX")" || return 1
    chmod 700 "$d"
    {
        printf '#!/bin/sh\n'
        printf '[ -e %s ] && exit 1\n' "$(sq "$d/asked")"
        printf ': > %s\n' "$(sq "$d/asked")"
        printf 'exec %s "$@"\n' "$(sq "$1")"
    } > "$d/askpass"
    chmod 700 "$d/askpass"
    # A TMPDIR mounted noexec runs nothing: then there is no one-time helper.
    printf '#!/bin/sh\nexit 0\n' > "$d/runs"
    chmod 700 "$d/runs"
    "$d/runs" 2>/dev/null || { rm -rf "$d"; return 1; }
    printf '%s\n' "$d"
}

# flash_as_root <os> <disk> <image> <allow>: the whole step as one root process,
# so sudo is asked once (a fresh sudo per command asks again where nothing
# caches). Only NO_COLOR and the key list's path are carried in: nothing in the
# caller's environment chooses where root writes. Root reads the key list once,
# checks it again, and prints none of it.
flash_as_root() {
    as_root env NO_COLOR="${NO_COLOR:-}" ${AUTHORIZED_KEYS_FILE:+"AUTHORIZED_KEYS_FILE=$AUTHORIZED_KEYS_FILE"} bash "$SCRIPT_DIR/01-flash.sh" --as-root "$1" "$2" "$3" "$4"
}

# as_root_main <os> <disk> <image> <allow>: the step, already root
# (01-flash.sh --as-root). The disk is checked again here: the person may have
# sat at the password prompt, and a disk number can change hands meanwhile.
as_root_main() {
    [ "$(id -u)" -eq 0 ] || { error "--as-root runs as root only: run 01-flash.sh <disk> <image>"; return 1; }
    [ $# -eq 4 ] || { error "--as-root takes <os> <disk> <image> <allow 0|1>"; return 1; }
    case "$1" in darwin|linux) ;; *) error "--as-root: unknown OS $1"; return 1 ;; esac
    case "$4" in 0|1) ;; *) error "--as-root: <allow> is 0 or 1"; return 1 ;; esac
    [ -f "$3" ] || { error "Image not found: $3"; return 1; }
    disk_refusal "$1" "$2" "$4" || return 1
    trap cleanup EXIT
    flash_step "$1" "$2" "$3"
}

# prepare_user_data, as root: with a key list, root's own copy of it and the
# card's user-data rendered from that copy, in a private directory removed on
# exit. The copy is what the read-back is held to, so a list changed during the
# step changes neither.
prepare_user_data() {
    [ -n "${AUTHORIZED_KEYS_FILE:-}" ] || return 0
    KEYS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/authorized-keys.XXXXXX")" || return 1
    chmod 700 "$KEYS_DIR" || return 1
    load_keys "$AUTHORIZED_KEYS_FILE" "$KEYS_DIR/keys" || return 1
    render_user_data "$SCRIPT_DIR/cloud-init-configs/user-data" "$KEYS_DIR/keys" > "$KEYS_DIR/user-data" || return 1
    RENDERED_USER_DATA="$KEYS_DIR/user-data"
    AUTHORIZED_KEYS_FILE="$KEYS_DIR/keys"
    export AUTHORIZED_KEYS_FILE
    ok "user-data for the card: $KEYS_COUNT SSH public keys from the key list"
}

# read_back <disk> <image>: 01b-verify-image.sh, which reads as root here without asking.
read_back() {
    bash "$SCRIPT_DIR/01b-verify-image.sh" "$1" "$2"
}

# flash_step <os> <disk> <image>, as root: write, copy the boot files, read the
# card back, then unmount it (macOS) without ejecting, so /dev/diskN stays for a
# later read-back. Exit 1 when the card does not hold the image.
flash_step() {
    local os="$1" disk="$2" image="$3" rc=0
    # The key list is read before anything is written.
    prepare_user_data || return 1
    if [ "$os" = darwin ]; then
        flash_darwin "$disk" "$image"
    else
        flash_linux "$disk" "$image"
    fi
    step "Reading $disk back"
    read_back "$disk" "$image" || rc=$?
    if [ "$os" = darwin ]; then
        if diskutil unmountDisk "$disk"; then
            ok "Unmounted $disk: it stays attached for a later read-back, and the SD card can be removed."
        else
            warn "Could not unmount $disk: unmount it (diskutil unmountDisk $disk) before removing the SD card"
        fi
    elif [ "$rc" = 0 ]; then
        ok "The SD card can be removed."
    fi
    return "$rc"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
