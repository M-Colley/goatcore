#!/usr/bin/env bash
set -euo pipefail

# =============================================================
# 04-bind-tang.sh
# Bind the encrypted root to a Tang server with Clevis, so the Pi
# unlocks at boot, without a person, while it is on the network
# that can reach that server. Off that network it waits for the
# recovery passphrase, which stays in its own keyslot.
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
# At boot: cryptroot prompts for the root (an /etc/crypttab line
# with no keyscript), and Clevis's initramfs hook answers the
# prompt through Tang once the initramfs has brought eth0 up by
# DHCP (ip=:::::eth0:dhcp on the kernel command line, unless the
# command line or initramfs.conf already configures the network,
# as 03b's static address does). The running system's netplan
# takes the interface over from the initramfs at hand-off.
# YubiKey (04-enroll-yubikey.sh) and Tang are alternatives: a
# crypttab line with a keyscript is refused here.
#
# Run AFTER the root is encrypted (encrypt-rootfs.sh) and unlocked.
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
#                  crypttab, initramfs or command line (the CI test's mode)
# =============================================================

info()  { printf '> %s\n' "$*"; }
step()  { printf '\n=== %s ===\n' "$*"; }
ok()    { printf '[ok] %s\n' "$*"; }
error() { printf '[error] %s\n' "$*" >&2; }

DEVICE_ONLY=0
case "${1:-}" in
    "") ;;
    --device-only) DEVICE_ONLY=1 ;;
    *) error "unknown argument $1 (the only flag is --device-only)"; exit 2 ;;
esac

[ "$(id -u)" -eq 0 ] || { error "Run as root (sudo bash 04-bind-tang.sh)"; exit 1; }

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
[ -b "$ROOT_PART" ] || { error "$ROOT_PART is not a block device"; exit 1; }
cryptsetup isLuks --type luks2 "$ROOT_PART" || { error "$ROOT_PART is not a LUKS2 device"; exit 1; }
META="$(cryptsetup luksDump --dump-json-metadata "$ROOT_PART")" || { error "cannot read the LUKS2 header of $ROOT_PART"; exit 1; }
if printf '%s' "$META" | python3 -c 'import json,sys; m=json.load(sys.stdin); sys.exit(0 if "online-reencrypt" in m.get("config",{}).get("requirements",{}).get("mandatory",[]) else 1)'; then
    error "LUKS reencryption incomplete. Resume from initramfs first."
    exit 1
fi
ok "$ROOT_PART is LUKS2, reencryption complete"

if [ "$DEVICE_ONLY" = 0 ]; then
    step "Step 1/5: Install Clevis (LUKS and initramfs)"
    apt-get update -qq
    apt-get install -y -qq clevis clevis-luks clevis-initramfs
    ok "clevis, clevis-luks and clevis-initramfs installed"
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
    ok "--device-only: no crypttab, initramfs or command line change"
    exit 0
fi

step "Step 4/5: cryptroot prompts for the root, and Clevis answers"
if grep -Eq '^[[:space:]]*rootfs[[:space:]].*keyscript=' /etc/crypttab 2>/dev/null; then
    error "/etc/crypttab unlocks rootfs by a keyscript; Clevis answers only cryptroot's own prompt. Tang and the YubiKey (04-enroll-yubikey.sh) are alternatives"
    exit 1
fi
touch /etc/crypttab
sed -i '/^[[:space:]]*rootfs[[:space:]]/d' /etc/crypttab
printf 'rootfs  %s  none  luks,initramfs\n' "$ROOT_PART" >> /etc/crypttab
ok "/etc/crypttab: rootfs $ROOT_PART none luks,initramfs"

step "Step 5/5: The initramfs brings the network up, with clevis in it"
CMDLINE="/boot/firmware/cmdline.txt"
[ -f "$CMDLINE" ] || CMDLINE="/boot/cmdline.txt"
if grep -q '^IP=' /etc/initramfs-tools/initramfs.conf 2>/dev/null || { [ -f "$CMDLINE" ] && tr ' ' '\n' < "$CMDLINE" | grep -q '^ip='; }; then
    ok "the network in the initramfs is configured already (an ip= on the command line, or IP= in initramfs.conf)"
else
    [ -f "$CMDLINE" ] || { error "cmdline.txt not found, and initramfs.conf sets no IP="; exit 1; }
    sed -i '1 s/$/ ip=:::::eth0:dhcp/' "$CMDLINE"
    ok "ip=:::::eth0:dhcp added to $CMDLINE"
fi
update-initramfs -u
# The initramfs the bootloader loads, as 03b reads it.
LOADED="/boot/firmware/initrd.img"
[ -f "$LOADED" ] || LOADED="/boot/initrd.img"
LIST="$(lsinitramfs "$LOADED")" || { error "cannot list $LOADED"; exit 1; }
for want in bin/clevis clevis-decrypt-tang bin/curl; do
    grep -q "$want" <<< "$LIST" || { error "$LOADED has no $want"; exit 1; }
done
ok "$LOADED holds clevis, its Tang pin and curl"
echo ""
ok "Done. Reboot on the network that reaches $TANG_URL: the Pi unlocks without a person."
echo "   Off that network, it waits for the recovery passphrase at the console."
