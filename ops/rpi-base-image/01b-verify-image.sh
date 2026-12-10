#!/usr/bin/env bash
# The colour variables are fixed escape codes, so they are safe in printf formats.
# shellcheck disable=SC2059
set -euo pipefail

# =============================================================
# 01b-verify-image.sh
# Run on your workstation after 01-flash.sh, before the card goes into the Pi.
# Reads the card back and proves it holds what 01-flash.sh wrote:
#
#   1. the card's partition table is the Ubuntu image's;
#   2. the root partition is the image's, byte for byte;
#   3. on the boot partition, every file of the image's own is the image's,
#      every file 01-flash.sh copies is this checkout's, byte for byte, there
#      is nothing else (macOS's own metadata aside: .Spotlight-V100,
#      .fseventsd, .Trashes, .TemporaryItems and .metadata_never_index at the
#      top, .DS_Store and ._ files anywhere), and user-data names an SSH
#      public key.
#
# With AUTHORIZED_KEYS_FILE set to a key list (as 01-flash.sh takes it), the
# card's user-data is held to this checkout's with the list in place of its
# placeholder, and its ssh_authorized_keys to exactly the listed keys: a listed
# key missing, or a key that is not listed, fails. A list that is not one
# public key a line cannot be checked against (exit 2).
#
# It writes nothing. Reading a card needs root: when you cannot read the disk
# yourself, it runs itself again as root, once, so sudo asks one time for every
# read (01-flash.sh runs it as root already, so a flash asks nothing more). A
# regular file (an image written for a test) is read the same way.
#
# Usage: ./01b-verify-image.sh <disk> /path/to/ubuntu-image.img.xz
# Exit: 0 every check holds, 1 a check does not, 2 it could not run.
# =============================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# The copy list is 01-flash.sh's own, so the two cannot differ. Sourcing it
# runs nothing of it but its definitions.
# shellcheck source=ops/rpi-base-image/01-flash.sh
. "$SCRIPT_DIR/01-flash.sh"

# One byte order for sort and comm, whatever the caller's locale.
export LC_ALL=C

bad()   { printf "${RED}[FAIL]${NC} %s\n" "$*" >&2; FAILED=$((FAILED + 1)); }
die()   { printf "${RED}[error]${NC} %s\n" "$*" >&2; exit 2; }

FAILED=0

sha256() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d' ' -f1
    else shasum -a 256 | cut -d' ' -f1
    fi
}

# image_stream: the image, decompressed. A reader that stops early ends it
# with SIGPIPE, which is not a failure: the file's integrity is tested first.
image_stream() {
    case "$IMAGE" in
        *.xz) xz -dc "$IMAGE" || true ;;
        *)    cat "$IMAGE" || true ;;
    esac
}

# bytes <offset> <length>: that range of standard input. head stopping first
# ends tail with SIGPIPE, which is not a failure.
bytes() { { tail -c +"$(( $1 + 1 ))" || true; } | head -c "$2"; }

# disk_range <disk> <offset> <length>: that range of the card. macOS's
# /dev/diskN is buffered and moves 16 KB a transfer; its raw /dev/rdiskN is
# read here by dd in 4 MiB blocks instead. A partition need not start
# on a 4 MiB boundary (Ubuntu's root starts at 513 MiB), so the range is read
# in three parts: up to the first 4 MiB boundary, the whole 4 MiB blocks, and
# what is left, each part in the largest block that fits it. A file or a Linux
# device is read as it is.
disk_range() {
    local disk="$1" off="$2" len="$3" big=4194304 raw lead bulk
    if [ "$(host_os)" = darwin ] && [[ "$disk" =~ ^/dev/disk[0-9]+$ ]]; then
        raw="/dev/r${disk#/dev/}"
        lead=$(( (big - off % big) % big ))
        [ "$lead" -le "$len" ] || lead="$len"
        bulk=$(( (len - lead) / big * big ))
        raw_part "$raw" "$off" "$lead" || return 1
        raw_part "$raw" $(( off + lead )) "$bulk" || return 1
        raw_part "$raw" $(( off + lead + bulk )) $(( len - lead - bulk ))
    else
        { tail -c +"$(( off + 1 ))" "$disk" || true; } | head -c "$len"
    fi
}

# raw_part <raw device> <offset> <length>: one dd, in the largest block from
# 4 MiB down to a 512-byte sector that both offset and length are multiples of.
# A read that fails returns non-zero: the card could not be read, which is
# not the same as a card that holds something else.
raw_part() {
    local bs=4194304
    [ "$3" -gt 0 ] || return 0
    while [ "$bs" -gt 512 ] && { [ $(( $2 % bs )) -ne 0 ] || [ $(( $3 % bs )) -ne 0 ]; }; do bs=$(( bs / 2 )); done
    dd if="$1" bs="$bs" skip=$(( $2 / bs )) count=$(( $3 / bs )) 2>/dev/null
}

# entry <mbr file> <n>: "<type> <first sector> <sectors>" of primary partition n (1-4).
entry() {
    local at=$(( 446 + ($2 - 1) * 16 ))
    od -An -tu1 -j "$at" -N 16 "$1" | tr -s ' \n' ' ' | awk '{
        printf "%d %d %d\n", $5, $9 + $10*256 + $11*65536 + $12*16777216, $13 + $14*256 + $15*65536 + $16*16777216 }'
}

WORK=""
cleanup_work() { [ -z "$WORK" ] || rm -rf "$WORK"; }

# card_keys <user-data>: every item of its ssh_authorized_keys lists, one a
# line, without the quotes around it.
card_keys() {
    awk '
        /^[ \t]*ssh_authorized_keys:[ \t]*$/ { inlist = 1; next }
        inlist && /^[ \t]*(#.*)?$/ { next }
        inlist && /^[ \t]*-[ \t]/ {
            item = $0
            sub(/^[ \t]*-[ \t]+/, "", item); sub(/[ \t]+$/, "", item)
            if (item ~ /^".*"$/ || item ~ /^\047.*\047$/) item = substr(item, 2, length(item) - 2)
            print item
            next
        }
        { inlist = 0 }
    ' "$1"
}

# key_label <type> <base64> <comment>: a key as a person can find it, never the
# whole key: its type and comment, or its SHA-256 fingerprint without one.
# A comment or key read off a card is printed only when it is in the key list's
# safe characters: a card can carry anything, terminal escapes included.
key_label() {
    local fp="" safe='^[A-Za-z0-9 ._@+=:,/()-]+$' b64='^[A-Za-z0-9+/]+={0,2}$'
    if [ -n "$3" ] && [[ "$3" =~ $safe ]]; then
        printf '%s %s' "$1" "$3"
        return
    fi
    if [[ "$2" =~ $b64 ]]; then
        fp="$(printf '%s %s\n' "$1" "$2" | ssh-keygen -l -f - 2>/dev/null | awk '{print $2}')" || fp=""
        case "$fp" in SHA256:*) printf '%s %s' "$1" "$fp"; return ;; esac
        printf '%s key ending %s' "$1" "${2: -8}"
        return
    fi
    printf '%s key that is not base64' "$1"
}

# check_card_keys <card user-data> <listed keys>: the card authorizes exactly the listed keys.
check_card_keys() {
    local ud="$1" listed="$2" line typ rest body comment bad_here=0
    card_keys "$ud" > "$WORK/card.keys"
    # "<type> <base64>" of each, to compare.
    cut -d' ' -f1-2 "$listed" | sort -u > "$WORK/listed.pairs"
    cut -d' ' -f1-2 "$WORK/card.keys" | sort -u > "$WORK/card.pairs"
    while IFS= read -r line; do
        typ="${line%% *}"; rest="${line#* }"; body="${rest%% *}"
        comment=""; [ "$rest" = "$body" ] || comment="${rest#* }"
        if ! grep -qxF -- "$typ $body" "$WORK/card.pairs"; then
            bad "boot partition: user-data does not authorize the listed key $(key_label "$typ" "$body" "$comment") (flash again from this checkout with this key list)"
            bad_here=1
        fi
    done < "$listed"
    while IFS= read -r line; do
        typ="${line%% *}"; rest="${line#* }"; body="${rest%% *}"
        comment=""; [ "$rest" = "$body" ] || comment="${rest#* }"
        if [ "$typ" = "$line" ] || ! key_type_known "$typ"; then
            bad "boot partition: user-data has an ssh_authorized_keys item that is not a public key (flash again from this checkout with this key list)"
            bad_here=1
        elif ! grep -qxF -- "$typ $body" "$WORK/listed.pairs"; then
            bad "boot partition: user-data authorizes a key that is not on the list: $(key_label "$typ" "$body" "$comment") (flash again from this checkout with this key list)"
            bad_here=1
        fi
    done < "$WORK/card.keys"
    [ "$bad_here" = 1 ] || ok "boot partition: user-data authorizes exactly the $(wc -l < "$listed" | tr -d '[:space:]') listed SSH public keys"
}

verify_image_main() {
    [ $# -eq 2 ] || { echo "Usage: $0 <disk> /path/to/ubuntu-image.img.xz"; exit 2; }
    DISK="$1"; IMAGE="$2"
    [ -e "$DISK" ] || die "$DISK does not exist: put the card in the reader again, find it with diskutil list or lsblk, and read it again"
    if [ -b "$DISK" ] || [ -c "$DISK" ]; then
        # A card is a whole disk, as 01-flash.sh writes it: never a partition.
        disk_path_valid "$(host_os)" "$DISK" || die "$DISK is not a whole disk ($(disk_path_hint "$(host_os)"))"
    elif [ ! -f "$DISK" ]; then
        die "$DISK is neither a disk nor a file"
    fi
    [ -f "$IMAGE" ] || die "$IMAGE is not a file"
    local t
    for t in od tail head awk sort comm mcopy mdir; do
        command -v "$t" >/dev/null 2>&1 || die "$t is needed (mcopy, mdir: the mtools package; brew install mtools)"
    done
    case "$IMAGE" in *.xz) command -v xz >/dev/null 2>&1 || die "xz is needed" ;; esac
    command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 || die "sha256sum or shasum is needed"
    # A key list is checked before anything asks for root.
    if [ -n "${AUTHORIZED_KEYS_FILE:-}" ]; then
        case "$AUTHORIZED_KEYS_FILE" in /*) ;; *) AUTHORIZED_KEYS_FILE="$PWD/$AUTHORIZED_KEYS_FILE" ;; esac
        load_keys "$AUTHORIZED_KEYS_FILE" /dev/null || die "the key list cannot be checked against"
    fi
    if [ ! -r "$DISK" ]; then
        [ "$(id -u)" -eq 0 ] && die "$DISK cannot be read"
        info "Reading $DISK needs root: sudo asks once, for every read."
        local rc=0
        as_root env NO_COLOR="${NO_COLOR:-}" ${AUTHORIZED_KEYS_FILE:+"AUTHORIZED_KEYS_FILE=$AUTHORIZED_KEYS_FILE"} bash "$SCRIPT_DIR/01b-verify-image.sh" "$DISK" "$IMAGE" || rc=$?
        exit "$rc"
    fi
    MT="env MTOOLS_SKIP_CHECK=1"

    WORK="$(mktemp -d "${TMPDIR:-/tmp}/verify-image.XXXXXX")"
    trap cleanup_work EXIT
    # The list is read once, here; the card is held to what was read.
    if [ -n "${AUTHORIZED_KEYS_FILE:-}" ]; then
        load_keys "$AUTHORIZED_KEYS_FILE" "$WORK/keys" || die "the key list cannot be checked against"
        render_user_data "$SCRIPT_DIR/cloud-init-configs/user-data" "$WORK/keys" > "$WORK/user-data.want" || die "the card's user-data cannot be made from this checkout's"
        RENDERED_USER_DATA="$WORK/user-data.want"
    fi

    case "$IMAGE" in
        *.xz) xz -t "$IMAGE" 2>/dev/null || die "$IMAGE is not a whole xz file (a partial download?)" ;;
    esac

    # 1. The partition table.
    image_stream | head -c 512 > "$WORK/image.mbr"
    disk_range "$DISK" 0 512 > "$WORK/disk.mbr" || die "$DISK cannot be read"
    [ "$(wc -c < "$WORK/disk.mbr")" -eq 512 ] || die "$DISK cannot be read"
    if [ "$(bytes 446 66 < "$WORK/image.mbr" | sha256)" = "$(bytes 446 66 < "$WORK/disk.mbr" | sha256)" ]; then
        ok "partition table: the image's"
    else
        bad "partition table: $DISK's is not the image's (a different image, or the card was written over since)"
    fi
    local p1 p2 boot_type boot_start boot_size root_start root_size
    p1="$(entry "$WORK/image.mbr" 1)"; p2="$(entry "$WORK/image.mbr" 2)"
    read -r boot_type boot_start boot_size <<< "$p1"
    read -r _ root_start root_size <<< "$p2"
    [ "$root_size" -gt 0 ] || die "the image has no second partition: is $IMAGE a Raspberry Pi preinstalled image?"
    case "$boot_type" in 11|12|14) ;; *) die "the image's first partition is type $boot_type, not FAT" ;; esac

    # 2. The root partition, byte for byte.
    local want got
    want="$(image_stream | bytes $(( root_start * 512 )) $(( root_size * 512 )) | sha256)"
    got="$(disk_range "$DISK" $(( root_start * 512 )) $(( root_size * 512 )) | sha256)" || die "$DISK's root partition could not be read whole"
    if [ "$want" = "$got" ]; then
        ok "root partition: the image's ($(( root_size / 2048 )) MiB, sha256 ${want:0:16}...)"
    else
        bad "root partition: sha256 $got on $DISK, $want in the image (a failed write, a worn card, or the card has booted since: a desktop that mounts it changes it)"
    fi

    # 3. The boot partition: the image's own files unchanged, 01-flash.sh's
    #    copy list as this checkout has it, and nothing else.
    image_stream | bytes $(( boot_start * 512 )) $(( boot_size * 512 )) > "$WORK/boot.img"
    # The card's boot partition is read once, whole, and its files from that copy.
    disk_range "$DISK" $(( boot_start * 512 )) $(( boot_size * 512 )) > "$WORK/card-boot.img" || die "$DISK's boot partition could not be read whole"
    local card="$WORK/card-boot.img" src dst f
    # listing <mtools image>: its files, hidden ones too, one path a line, no directories.
    listing() { { $MT mdir -/ -a -b -i "$1" :: 2>/dev/null || echo "LISTING-FAILED"; } | { grep -v '/$' || true; } | sed 's#^::/##' | sort; }
    listing "$card" > "$WORK/card.all"
    # What a Mac writes on a FAT volume it mounts (Spotlight's index, file
    # events, the trash, its temporary items, the never-index marker, Finder's
    # .DS_Store and ._ AppleDouble files) is not the card's content: it is
    # set aside by name, and any other file still has to be the image's or
    # 01-flash.sh's.
    local mac='^(\.Spotlight-V100/|\.fseventsd/|\.TemporaryItems/|\.Trashes(/|$)|\.metadata_never_index$)|(^|/)(\._[^/]*|\.DS_Store)$'
    { grep -Ev "$mac" "$WORK/card.all" || true; } > "$WORK/card.list"
    local meta
    meta="$({ grep -Ec "$mac" "$WORK/card.all" || true; })"
    [ "$meta" -eq 0 ] || ok "boot partition: $meta macOS metadata files ignored (.Spotlight-V100, .fseventsd, .Trashes, .TemporaryItems, .metadata_never_index, .DS_Store, ._*)"
    MT="env MTOOLS_SKIP_CHECK=1" listing "$WORK/boot.img" > "$WORK/image.list"
    ! grep -qx "LISTING-FAILED" "$WORK/image.list" || die "the image's boot partition cannot be read as FAT"
    ! grep -qx "LISTING-FAILED" "$WORK/card.list" || bad "boot partition: $DISK's cannot be read as FAT"
    # The copy list: destination, and its source in this checkout.
    : > "$WORK/copy.list"
    while read -r src dst; do
        [ -z "$src" ] && continue
        printf '%s %s\n' "$dst" "$src" >> "$WORK/copy.list"
    done <<< "$BOOT_COPY_LIST"
    while read -r src dst; do
        [ -z "$src" ] && continue
        [ -f "$SCRIPT_DIR/$src" ] && printf '%s %s\n' "$dst" "$src" >> "$WORK/copy.list"
    done <<< "$BOOT_OPTIONAL_LIST"
    for src in "$SCRIPT_DIR"/helper-scripts/*; do
        printf 'helper-scripts/%s helper-scripts/%s\n' "$(basename "$src")" "$(basename "$src")" >> "$WORK/copy.list"
    done
    cut -d' ' -f1 "$WORK/copy.list" | sort > "$WORK/copied.list"
    while read -r dst src; do
        if ! $MT mcopy -i "$card" "::/$dst" - > "$WORK/copy" 2>/dev/null; then
            bad "boot partition: $dst is missing"
        elif [ "$(sha256 < "$WORK/copy")" = "$(sha256 < "$(boot_source "$src")")" ]; then
            ok "boot partition: $dst is this checkout's $src"
        else
            bad "boot partition: $dst is not this checkout's $src (flash again from this checkout)"
        fi
    done < "$WORK/copy.list"
    local same=0
    while read -r f; do
        grep -qxF -- "$f" "$WORK/copied.list" && continue
        if ! $MT mcopy -i "$card" "::/$f" - > "$WORK/copy" 2>/dev/null; then
            bad "boot partition: the image's $f is missing"
        elif [ "$(sha256 < "$WORK/copy")" != "$(env MTOOLS_SKIP_CHECK=1 mcopy -i "$WORK/boot.img" "::/$f" - 2>/dev/null | sha256)" ]; then
            bad "boot partition: $f is not the image's (it was changed after the flash)"
        else
            same=$((same + 1))
        fi
    done < "$WORK/image.list"
    ok "boot partition: $same of the image's own files are the image's"
    comm -23 "$WORK/card.list" "$WORK/image.list" | comm -23 - "$WORK/copied.list" > "$WORK/extra.list"
    while read -r f; do
        bad "boot partition: $f is in neither the image nor 01-flash.sh's copy list"
    done < "$WORK/extra.list"
    # user-data must let a key in: a placeholder or no key at all is a card nobody can log in to.
    $MT mcopy -i "$card" "::/user-data" - > "$WORK/user-data" 2>/dev/null || true
    if grep -q "REPLACE_WITH_YOUR_PUBLIC_KEY" "$WORK/user-data"; then
        bad "boot partition: user-data still has the SSH key placeholder, so no key can log in (run ./00-prerequisites.sh, then flash again)"
    elif ! grep -Eq '^[[:space:]]*-[[:space:]]*"?(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/]{20,}' "$WORK/user-data"; then
        bad "boot partition: user-data names no SSH public key, so no key can log in"
    fi
    if [ -n "$RENDERED_USER_DATA" ]; then
        check_card_keys "$WORK/user-data" "$WORK/keys"
    fi

    if [ "$FAILED" -eq 0 ]; then
        ok "$DISK holds the image and this checkout's files: put it in the Pi"
        exit 0
    fi
    exit 1
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    verify_image_main "$@"
fi
