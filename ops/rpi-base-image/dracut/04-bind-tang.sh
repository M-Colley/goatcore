#!/usr/bin/env bash
set -euo pipefail

# =============================================================
# dracut/04-bind-tang.sh: step 04 (Tang) for Ubuntu 26.04
# Bind the encrypted root to a Tang server with Clevis, so the Pi
# unlocks at boot, without a person, while it is on the network
# that can reach that server. Off that network it waits for the
# recovery passphrase, which stays in its own keyslot.
#
# 26.04's raspi image builds its initramfs with dracut and opens
# LUKS with systemd-cryptsetup, so this is the 26.04 form of
# ../04-bind-tang.sh (the 24.04 step, on initramfs-tools). The
# binding on the device is the same, and so are its rules:
#
# The server is trusted by its key thumbprint, given here: the
# binding never trusts a key on first sight. Read the thumbprint
# on the Tang server itself (`tang-show-keys`, or
# `jose jwk thp -i <signing key>`), not over the network. A
# binding already there is kept only if it trusts that thumbprint.
#
# The keyslot Clevis adds is converted to PBKDF2-SHA256 with
# 600000 iterations, as every other keyslot of the root is, so the
# header keeps only FIPS-approved primitives. The key passes
# through a pipe only.
#
# At boot: systemd-cryptsetup asks for the root the command line
# names (rd.luks.name=<UUID>=rootfs, which encrypt-rootfs.sh
# writes), and clevis-dracut's agent (clevis-luks-askpass) answers
# through Tang once the initramfs's network is up: rd.neednet=1,
# and ip=dhcp unless the command line has an ip= already (03b's
# static address). The initramfs carries the clevis and
# clevis-pin-tang dracut modules (/etc/dracut.conf.d/91-goat-tang.conf);
# clevis-pin-tang brings dracut's network module with it. On the 26.04 Pi 5,
# flash-kernel (piboot-try) writes the rebuild to new/, the copy
# 'piboot-try --reboot' boots once: the step requires the unlock there and leaves current/, the
# copy a failed try boots, as it is (lib/boot-files.sh).
#
# Run AFTER the root is encrypted (helper-scripts/encrypt-rootfs.sh)
# and unlocked.
#
# Usage:
#   sudo TANG_URL=http://192.0.2.10 TANG_THP=<thumbprint> bash 04-bind-tang.sh
# Environment:
#   TANG_URL       the Tang server's URL: http://<host>[:<port>]       required
#   TANG_THP       its signing key's thumbprint                        required
#   ROOT_PART      the root's LUKS2 partition (/dev/nvme0n1p2)
#   LUKS_KEY_FILE  a file holding the existing passphrase; without
#                  it Clevis asks for the passphrase
# Flags:
#   --device-only  bind the device and nothing else: no packages,
#                  command line or initramfs (the CI test's mode)
# =============================================================

# boot_file, boot_tryboot, boot_tryboot_pending, boot_tryboot_note: the boot files the firmware reads.
# shellcheck source-path=SCRIPTDIR source=lib/boot-files.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib/boot-files.sh"

info()  { printf '> %s\n' "$*"; }
step()  { printf '\n=== %s ===\n' "$*"; }
ok()    { printf '[ok] %s\n' "$*"; }
error() { printf '[error] %s\n' "$*" >&2; }

# The dracut configuration this step writes: clevis and its Tang pin in the
# initramfs. The encryption step's configuration (03) carries the rest.
tang_dracut_conf() {
    cat <<'CONF'
# goat (ops/rpi-base-image/dracut/04-bind-tang.sh): the root unlocks through a
# Tang server; clevis-pin-tang brings dracut's network module with it.
add_dracutmodules+=" clevis clevis-pin-tang "
CONF
}

# cmdline.txt: the network up in the initramfs, and systemd waits for it.
# The root must be the one the encryption named. Other words are kept, in
# order; an ip= already there is kept (03b's static address); a second run
# changes nothing.
tang_cmdline() {
    local f="$1" uuid="$2" w out="" named="" has_ip=0
    local -a words
    read -r -a words < "$f"
    for w in "${words[@]}"; do
        case "$w" in
            rd.luks.name=*=rootfs) named="${w#rd.luks.name=}"; named="${named%=rootfs}"; out="$out $w" ;;
            rd.neednet=*|ip=dhcp) ;;
            ip=*) has_ip=1; out="$out $w" ;;
            *) out="$out $w" ;;
        esac
    done
    if [ -z "$named" ]; then
        error "$f has no rd.luks.name=<UUID>=rootfs: encrypt the root first (helper-scripts/encrypt-rootfs.sh names it there)"
        return 1
    fi
    if [ "$named" != "$uuid" ]; then
        error "$f names the LUKS root $named, and this root is $uuid"
        return 1
    fi
    out="${out# } rd.neednet=1"
    [ "$has_ip" = 1 ] || out="$out ip=dhcp"
    printf '%s\n' "$out" > "$f.goat-new" && mv "$f.goat-new" "$f"
}

# Whether an initramfs holds clevis, its Tang pin, curl and the agent that
# answers systemd-cryptsetup's prompt.
initramfs_has_tang() {
    local list want
    list="$(lsinitrd "$1")" || { error "cannot list $1"; return 1; }
    for want in ' usr/bin/clevis$' ' usr/bin/clevis-decrypt-tang$' ' usr/bin/curl$' '/clevis-luks-askpass\.path$'; do
        grep -qE "$want" <<< "$list" || { error "$1 has no ${want//[\\$]/}"; return 1; }
    done
}

# Rebuild every installed kernel's initramfs, copy the newest to the boot
# partition with flash-kernel (the Pi path: dracut does not copy it there
# itself), and read back the copy the next boot loads (boot_file next): on
# piboot-try's layout the tryboot copy in new/, which must also be pending, so
# piboot-try --reboot boots it. flash-kernel copies the newest kernel's image, which
# is not the running kernel's after an upgrade without a reboot, so every
# kernel is rebuilt.
tang_rebuild() {
    local fw="$1" img
    dracut --regenerate-all -f || { error "dracut did not rebuild the initramfs"; return 1; }
    flash-kernel || { error "flash-kernel did not copy the initramfs to $fw"; return 1; }
    img="$(boot_file "$fw" next initrd.img)"
    [ -f "$img" ] || { error "$img is missing after flash-kernel"; return 1; }
    initramfs_has_tang "$img" || return 1
    if boot_tryboot "$fw" && ! boot_tryboot_pending "$fw"; then
        error "$(boot_file "$fw" next state) does not read 'unknown': the next boot will not try $(boot_file "$fw" next '')"
        return 1
    fi
}

# tang_cmdline on the command line the next boot reads. current/'s is left as
# it boots.
tang_next_cmdline() {
    local f
    f="$(boot_file "$1" next cmdline.txt)"
    [ -f "$f" ] || { error "$f not found"; return 1; }
    tang_cmdline "$f" "$2"
}

# On piboot-try's layout: whether current/ holds the unlock too, and the
# tryboot command and its console fallback.
tang_report() {
    local fw="$1" cur
    boot_tryboot "$fw" || return 0
    cur="$(boot_file "$fw" current '')"
    if initramfs_has_tang "${cur}initrd.img" 2>/dev/null; then
        ok "${cur} holds the Tang unlock too"
    else
        printf '[!] %s\n' "${cur} does not hold the Tang unlock yet: until the new copy has booted, a boot of it waits at the console"
    fi
    boot_tryboot_note "$fw"
}

# The last lines: how to boot the change. On piboot-try's layout, when
# current/ holds no unlock, a plain reboot waits at the console (it boots
# current/ first), so the line names piboot-try --reboot.
tang_done() {
    local fw="$1" url="$2"
    if boot_tryboot "$fw" && ! initramfs_has_tang "$(boot_file "$fw" current initrd.img)" 2>/dev/null; then
        ok "Done. On the network that reaches $url, run: sudo piboot-try --reboot"
        echo "   The Pi boots the new copy and unlocks without a person."
    else
        ok "Done. Reboot on the network that reaches $url: the Pi unlocks without a person."
    fi
    echo "   Off that network, it waits for the recovery passphrase at the console."
}

main() {
DEVICE_ONLY=0
case "${1:-}" in
    "") ;;
    --device-only) DEVICE_ONLY=1 ;;
    *) error "unknown argument $1 (the only flag is --device-only)"; exit 2 ;;
esac

TANG_URL="${TANG_URL:-}"
TANG_THP="${TANG_THP:-}"
ROOT_PART="${ROOT_PART:-/dev/nvme0n1p2}"
LUKS_KEY_FILE="${LUKS_KEY_FILE:-}"

# Tang needs no transport security, and the initramfs's client carries no CA
# bundle: plain http, to a host name or IPv4 address and an optional port.
if ! [[ $TANG_URL =~ ^http://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]]; then
    error "TANG_URL is the Tang server's URL, http://<host>[:<port>] with no path, got '${TANG_URL}'"
    exit 2
fi
# A JWK thumbprint is base64url: SHA-1 (27 characters) or SHA-256 (43), the whole value.
if ! [[ $TANG_THP =~ ^[A-Za-z0-9_-]{27}$|^[A-Za-z0-9_-]{43}$ ]]; then
    error "TANG_THP is the server's key thumbprint (base64url, 27 or 43 characters, nothing else), read on the server; the binding never trusts a key on first sight"
    exit 2
fi
[ "$(id -u)" -eq 0 ] || { error "Run as root (sudo bash 04-bind-tang.sh)"; exit 1; }
[ -b "$ROOT_PART" ] || { error "$ROOT_PART is not a block device"; exit 1; }
cryptsetup isLuks --type luks2 "$ROOT_PART" || { error "$ROOT_PART is not a LUKS2 device"; exit 1; }
META="$(cryptsetup luksDump --dump-json-metadata "$ROOT_PART")" || { error "cannot read the LUKS2 header of $ROOT_PART"; exit 1; }
if printf '%s' "$META" | python3 -c 'import json,sys; m=json.load(sys.stdin); sys.exit(0 if "online-reencrypt" in m.get("config",{}).get("requirements",{}).get("mandatory",[]) else 1)'; then
    error "LUKS reencryption incomplete. Resume from initramfs first."
    exit 1
fi
ok "$ROOT_PART is LUKS2, reencryption complete"

if [ "$DEVICE_ONLY" = 0 ]; then
    command -v dracut >/dev/null || { error "dracut is not installed: this is the Ubuntu 26.04 step; on 24.04 run ../04-bind-tang.sh"; exit 1; }
    step "Step 1/5: Install Clevis (LUKS and dracut)"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq clevis clevis-luks clevis-dracut
    ok "clevis, clevis-luks and clevis-dracut installed"
fi
for t in clevis jose python3; do command -v "$t" >/dev/null || { error "$t is not installed"; exit 1; }; done

slots() { cryptsetup luksDump --dump-json-metadata "$ROOT_PART" | python3 -c 'import json,sys; print(" ".join(sorted(json.load(sys.stdin)["keyslots"], key=int)))'; }
# The Tang binding(s) to this URL, as "<token id> <keyslot>" lines, from the
# tokens' JWE headers (cryptsetup token export).
tang_bindings() {
    local id
    for id in $(cryptsetup luksDump --dump-json-metadata "$ROOT_PART" | python3 -c 'import json,sys; [print(k) for k, t in json.load(sys.stdin).get("tokens", {}).items() if t.get("type") == "clevis"]'); do
        cryptsetup token export --token-id "$id" "$ROOT_PART" | python3 -c '
import base64, json, sys
t = json.load(sys.stdin)
p = t["jwe"]["protected"]
h = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
c = h.get("clevis", {})
if c.get("pin") == "tang" and c.get("tang", {}).get("url") == sys.argv[1]:
    print(sys.argv[2], " ".join(t.get("keyslots", [])))
' "$TANG_URL" "$id"
    done
}
# Whether token <id>'s stored advertisement holds a key with the thumbprint given.
trusts_thp() {
    cryptsetup token export --token-id "$1" "$ROOT_PART" | python3 -c '
import base64, json, sys
t = json.load(sys.stdin)
p = t["jwe"]["protected"]
h = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
adv = h["clevis"]["tang"]["adv"]
print(json.dumps(adv))
' | jose jwk thp -i- -f "$TANG_THP" >/dev/null
}

step "Step 2/5: Bind the root to Tang (trusted by thumbprint)"
SLOT=""
while read -r tok tslot; do
    [ -n "${tok:-}" ] || continue
    if trusts_thp "$tok"; then
        SLOT="$tslot"
    else
        error "keyslot $tslot (token $tok) is bound to $TANG_URL with a key that is not $TANG_THP: remove it (clevis luks unbind -d $ROOT_PART -s $tslot), then run this again"
        exit 1
    fi
done <<< "$(tang_bindings)"
if [ -n "$SLOT" ]; then
    ok "already bound to $TANG_URL with the key $TANG_THP, in keyslot $SLOT"
else
    BEFORE="$(slots)"
    # The pin's configuration as JSON, built by a JSON encoder from the two checked values.
    CFG="$(python3 -c 'import json,sys; print(json.dumps({"url": sys.argv[1], "thp": sys.argv[2]}))' "$TANG_URL" "$TANG_THP")"
    if [ -n "$LUKS_KEY_FILE" ]; then
        clevis luks bind -k "$LUKS_KEY_FILE" -d "$ROOT_PART" tang "$CFG"
    else
        info "Enter the EXISTING LUKS passphrase when asked:"
        clevis luks bind -d "$ROOT_PART" tang "$CFG"
    fi
    NEW=""
    for s in $(slots); do case " $BEFORE " in *" $s "*) ;; *) NEW="$s" ;; esac; done
    [ -n "$NEW" ] || { error "clevis added no keyslot to $ROOT_PART"; exit 1; }
    SLOT="$NEW"
    ok "bound to $TANG_URL in keyslot $SLOT"
fi
unbind_new() { [ -z "${NEW:-}" ] || clevis luks unbind -d "$ROOT_PART" -s "$NEW" -f || true; }

step "Step 3/5: The Tang keyslot uses PBKDF2-SHA256, 600000 iterations, as the others do"
kdf() { cryptsetup luksDump --dump-json-metadata "$ROOT_PART" | python3 -c 'import json,sys; k=json.load(sys.stdin)["keyslots"][sys.argv[1]]["kdf"]; print(k["type"], k.get("hash", "-"), k.get("iterations", 0))' "$SLOT"; }
read -r KTYPE KHASH KITER <<< "$(kdf)"
if [ "$KTYPE" != pbkdf2 ] || [ "$KHASH" != sha256 ] || [ "$KITER" -lt 600000 ]; then
    if ! clevis luks pass -d "$ROOT_PART" -s "$SLOT" \
        | cryptsetup luksConvertKey "$ROOT_PART" --key-slot "$SLOT" --key-file - \
            --pbkdf pbkdf2 --hash sha256 --pbkdf-force-iterations 600000; then
        error "converting keyslot $SLOT failed"; unbind_new; exit 1
    fi
    read -r KTYPE KHASH KITER <<< "$(kdf)"
    if [ "$KTYPE" != pbkdf2 ] || [ "$KHASH" != sha256 ] || [ "$KITER" -lt 600000 ]; then
        error "keyslot $SLOT is still $KTYPE-$KHASH with $KITER iterations"; unbind_new; exit 1
    fi
    ok "keyslot $SLOT converted"
fi
ok "keyslot $SLOT is $KTYPE-$KHASH, $KITER iterations"
# The binding opens the device now, through the server, before anything at boot depends on it.
if ! clevis luks pass -d "$ROOT_PART" -s "$SLOT" | cryptsetup --test-passphrase open --type luks2 "$ROOT_PART" --key-slot "$SLOT" --key-file -; then
    error "the Tang binding does not open $ROOT_PART"; unbind_new; exit 1
fi
ok "the Tang binding opens $ROOT_PART"

if [ "$DEVICE_ONLY" = 1 ]; then
    ok "--device-only: no command line or initramfs change"
    exit 0
fi

step "Step 4/5: The initramfs carries clevis and its Tang pin"
tang_dracut_conf > /etc/dracut.conf.d/91-goat-tang.conf
ok "Wrote /etc/dracut.conf.d/91-goat-tang.conf"
tang_rebuild /boot/firmware || exit 1
ok "the initramfs the next boot loads holds clevis, its Tang pin, curl and clevis-luks-askpass"

step "Step 5/5: The initramfs brings the network up, and waits for it"
UUID="$(cryptsetup luksUUID "$ROOT_PART")"
tang_next_cmdline /boot/firmware "$UUID" || exit 1
NEXT_CMDLINE="$(boot_file /boot/firmware next cmdline.txt)"
ok "$NEXT_CMDLINE: rd.neednet=1, and $(tr ' ' '\n' < "$NEXT_CMDLINE" | grep '^ip=')"
echo ""
tang_report /boot/firmware
tang_done /boot/firmware "$TANG_URL"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
