#!/usr/bin/env bash
# ops/ci/test-rpi-tang-linux.sh — run the Pi's Tang step --device-only against a
# real LUKS2 device (a loop device over a scratch file) and a real Tang server
# (tangd on this machine, on a free local port), and read what it did. It runs
# every check below once for each form of the step: ops/rpi-base-image/
# 04-bind-tang.sh (Ubuntu 24.04) and ops/rpi-base-image/dracut/04-bind-tang.sh
# (Ubuntu 26.04), which bind the device the same way.
#
#   1. Refusals, before the device changes: a URL that is not one, a thumbprint
#      that is not one, and a thumbprint of another key (Clevis does not trust
#      the server's advertisement, so nothing is bound).
#   2. A binding: the keyslot Clevis adds is converted to PBKDF2, the binding
#      opens the device through the server, and `clevis luks unlock` maps it.
#      A second run binds nothing more.
#   3. With the server stopped, the binding opens nothing: the unlock depends
#      on the network that reaches the server.
#
# Needs root through sudo, cryptsetup, clevis with its LUKS pin, jose, tang
# (tangd and tangd-keygen), socat and python3. Linux only.
#
# CI only: it runs sudo and makes a loop device and a LUKS mapping, so it
# refuses to start unless CI=true (GitHub Actions sets it) or --i-am-ci is
# given. -h prints the usage and does nothing else.
#
# Exit: 0 pass, 1 a check failed, 2 could not run.
set -euo pipefail

usage() {
    echo "Usage: $0 [--i-am-ci]"
    echo "Binds a scratch LUKS2 loop device to a local tangd with 04-bind-tang.sh and reads it back."
    echo "CI only: it runs sudo, so it starts only with CI=true or --i-am-ci."
}
i_am_ci=0
while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --i-am-ci) i_am_ci=1; shift ;;
        *) echo "FAIL: Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done
if [ "${CI:-}" != true ] && [ "$i_am_ci" = 0 ]; then
    echo "FAIL: CI only: this runs sudo and makes a loop device and a LUKS mapping; set CI=true or pass --i-am-ci" >&2
    exit 2
fi

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STEP_SCRIPTS="$REPO_ROOT/ops/rpi-base-image/04-bind-tang.sh $REPO_ROOT/ops/rpi-base-image/dracut/04-bind-tang.sh"

[ "$(uname -s)" = Linux ] || { echo "SKIP-NOT-POSSIBLE: Linux only" >&2; exit 2; }
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO=sudo
for t in cryptsetup clevis jose socat losetup python3 curl setsid; do
    command -v "$t" >/dev/null 2>&1 || { echo "FAIL: missing $t" >&2; exit 2; }
done
TANGD=""
for p in /usr/libexec/tangd /usr/lib/x86_64-linux-gnu/tangd /usr/lib/tang/tangd; do [ -x "$p" ] && TANGD="$p" && break; done
KEYGEN=""
for p in /usr/libexec/tangd-keygen /usr/lib/x86_64-linux-gnu/tangd-keygen /usr/lib/tang/tangd-keygen; do [ -x "$p" ] && KEYGEN="$p" && break; done
if [ -z "$TANGD" ] || [ -z "$KEYGEN" ]; then echo "FAIL: tangd or tangd-keygen not found" >&2; exit 2; fi

WORK="$(mktemp -d)"
MAP="tangtest-$$"
LOOP=""
SERVER=""
cleanup() {
    [ -n "$SERVER" ] && { kill -- "-$SERVER" 2>/dev/null || true; }
    $SUDO cryptsetup close "$MAP" 2>/dev/null || true
    [ -n "$LOOP" ] && { $SUDO losetup -d "$LOOP" 2>/dev/null || true; }
    $SUDO rm -rf "$WORK"
}
trap cleanup EXIT

FAILS=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; FAILS=$((FAILS + 1)); }

# The server's keys, and its signing key's thumbprint, read here, beside it.
mkdir -p "$WORK/db" "$WORK/other"
"$KEYGEN" "$WORK/db" >/dev/null
"$KEYGEN" "$WORK/other" >/dev/null
thp_of() {
    local k
    for k in "$1"/*.jwk; do
        if grep -q '"sign"' "$k"; then
            jose jwk thp -i "$k"; return 0
        fi
    done
    return 1
}
THP="$(thp_of "$WORK/db")"
OTHER_THP="$(thp_of "$WORK/other")"
if [ -z "$THP" ] || [ -z "$OTHER_THP" ] || [ "$THP" = "$OTHER_THP" ]; then echo "FAIL: could not read the keys' thumbprints" >&2; exit 2; fi

PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
URL="http://127.0.0.1:$PORT"
start_server() {
    # Its own process group, so the per-connection tangd children go with it.
    setsid socat "TCP-LISTEN:$PORT,bind=127.0.0.1,reuseaddr,fork" "EXEC:$TANGD $WORK/db" 2>/dev/null &
    SERVER=$!
    local _i
    for _i in $(seq 1 50); do curl -fsS "$URL/adv" >/dev/null 2>&1 && return 0; sleep 0.1; done
    echo "FAIL: tangd did not answer at $URL" >&2; exit 2
}
printf 'the recovery passphrase\n' > "$WORK/pass"

check_step() { # check_step <the step script>: every check, on a new device
STEP_SCRIPT="$1"
echo "== $STEP_SCRIPT"
[ -f "$STEP_SCRIPT" ] || { fail "$STEP_SCRIPT is missing"; return 0; }
start_server

# A LUKS2 device with its passphrase in keyslot 0, as encrypt-rootfs.sh leaves the root.
rm -f "$WORK/disk.img"
truncate -s 64M "$WORK/disk.img"
LOOP="$($SUDO losetup --find --show "$WORK/disk.img")"
$SUDO cryptsetup luksFormat --batch-mode --type luks2 --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file "$WORK/pass" "$LOOP"
run_step() { $SUDO env ROOT_PART="$LOOP" LUKS_KEY_FILE="$WORK/pass" "$@" bash "$STEP_SCRIPT" --device-only; }
slots() { $SUDO cryptsetup luksDump --dump-json-metadata "$LOOP" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["keyslots"]))'; }

# 1. Refusals, before the device changes.
refused() { # refused <what> <text it must print> <env assignments...>
    local what="$1" says="$2" rc=0; shift 2
    run_step "$@" > "$WORK/out" 2>&1 || rc=$?
    if [ "$rc" != 0 ] && grep -q "$says" "$WORK/out" && [ "$(slots)" = "$want_slots" ]; then pass "$what"; else fail "$what: exit $rc, $(slots) keyslots"; sed 's/^/    /' "$WORK/out"; fi
}
want_slots=1
refused "a URL that is not http is refused" "TANG_URL is the Tang server's URL" TANG_URL=ftp://127.0.0.1 TANG_THP="$THP"
refused "an https URL is refused (the initramfs's client has no CA bundle)" "TANG_URL is the Tang server's URL" TANG_URL="https://127.0.0.1:$PORT" TANG_THP="$THP"
refused "a URL with a path is refused" "TANG_URL is the Tang server's URL" TANG_URL="$URL/x" TANG_THP="$THP"
refused "a thumbprint that is not one is refused" "never trusts a key on first sight" TANG_URL="$URL" TANG_THP=short
# A value whose middle line alone looks like a thumbprint, and whose lines would
# make the JSON's thp empty if pasted into it: the whole value is checked.
refused "a multi-line thumbprint is refused" "never trusts a key on first sight" TANG_URL="$URL" TANG_THP="$(printf '","n":\n0e0000000000000000000000000\n,"m":"')"
# Clevis does not trust an advertisement no key of that thumbprint signed.
refused "another key's thumbprint binds nothing" "Unable to fetch advertisement" TANG_URL="$URL" TANG_THP="$OTHER_THP"

# 2. A binding.
rc=0; run_step TANG_URL="$URL" TANG_THP="$THP" > "$WORK/out" 2>&1 || rc=$?
if [ "$rc" = 0 ] && [ "$(slots)" = 2 ] && grep -q "the Tang binding opens" "$WORK/out"; then pass "bound in a second keyslot, and the binding opens the device"; else fail "binding: exit $rc, $(slots) keyslots"; sed 's/^/    /' "$WORK/out"; fi
kdfs="$($SUDO cryptsetup luksDump --dump-json-metadata "$LOOP" | python3 -c 'import json,sys; print(" ".join(sorted({k["kdf"]["type"] for k in json.load(sys.stdin)["keyslots"].values()})))')"
if [ "$kdfs" = pbkdf2 ]; then pass "every keyslot is pbkdf2"; else fail "keyslot KDFs: $kdfs"; fi
tang_kdf="$($SUDO cryptsetup luksDump --dump-json-metadata "$LOOP" | python3 -c 'import json,sys; k=json.load(sys.stdin)["keyslots"]; t=[v["kdf"] for s, v in k.items() if s != "0"]; print(len(t), t[0]["hash"], t[0]["iterations"]) if t else print(0)')"
if [ "$tang_kdf" = "1 sha256 600000" ]; then pass "the Tang keyslot is pbkdf2-sha256 with 600000 iterations"; else fail "the Tang keyslot: $tang_kdf"; fi
if $SUDO clevis luks unlock -d "$LOOP" -n "$MAP" && [ -b "/dev/mapper/$MAP" ]; then pass "clevis luks unlock maps the device through the server"; else fail "clevis luks unlock"; fi
$SUDO cryptsetup close "$MAP" 2>/dev/null || true
rc=0; run_step TANG_URL="$URL" TANG_THP="$THP" > "$WORK/out" 2>&1 || rc=$?
if [ "$rc" = 0 ] && [ "$(slots)" = 2 ] && grep -q "already bound to $URL" "$WORK/out"; then pass "a second run binds nothing more"; else fail "second run: exit $rc, $(slots) keyslots"; fi

# A run with another key's thumbprint finds the binding to this URL and refuses
# it by its keyslot, rather than reporting it bound.
want_slots=2
refused "a binding to this URL with another key is refused, named by its keyslot" "is bound to $URL with a key that is not $OTHER_THP" TANG_URL="$URL" TANG_THP="$OTHER_THP"

# 3. With the server stopped, the binding opens nothing.
kill -- "-$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true; SERVER=""
if $SUDO clevis luks unlock -d "$LOOP" -n "$MAP" 2>/dev/null; then fail "the device opened with the server stopped"; $SUDO cryptsetup close "$MAP" || true; else pass "with the server stopped, the binding opens nothing"; fi
if $SUDO cryptsetup --test-passphrase open --type luks2 "$LOOP" --key-file "$WORK/pass"; then pass "the recovery passphrase still opens it"; else fail "the recovery passphrase no longer opens it"; fi
$SUDO losetup -d "$LOOP" 2>/dev/null || true
LOOP=""
}

for s in $STEP_SCRIPTS; do check_step "$s"; done

echo "test-rpi-tang-linux: $FAILS failed"
[ "$FAILS" = 0 ]
