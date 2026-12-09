#!/usr/bin/env bash
# Probe for relay-probe on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/relay-probe/tests/probe.sh <relay-probe binary>
#
# This probe checks the module only. It runs `relay-probe publish` with an empty
# environment: the command logs the module's state, then stops on its missing
# configuration before it dials anything.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG
#             of fips140=only; a running relay-probe logs FIPS mode, enforced;
#             it refuses to start with GODEBUG=fips140=off.
#   approved, refused, group: one N/A line each (the hop checks are designed).
#
# Needs: go (to read build settings), bash 3.2. Exit 0 when every check passed,
# 1 when one failed, 2 on bad arguments.
set -uo pipefail

MODULE="v1.0.0-c2097c7c"

BIN="${1:-}"
if [ -z "$BIN" ] || [ "$#" -ne 1 ]; then
    echo "usage: probe.sh <relay-probe binary>" >&2
    exit 2
fi
[ -x "$BIN" ] || { echo "probe.sh: $BIN is not an executable file" >&2; exit 2; }

W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
na() { printf 'N/A   %s\n' "$*"; }

# --- module ---------------------------------------------------------------------
BI="$(go version -m "$BIN" 2>/dev/null)"
if printf '%s\n' "$BI" | grep -qx "	build	GOFIPS140=$MODULE"; then
    pass "module: build setting GOFIPS140=$MODULE (go version -m)"
else
    fail "module: build setting GOFIPS140=$MODULE (go version -m: $(printf '%s\n' "$BI" | grep -m1 GOFIPS140 || echo none))"
fi
if printf '%s\n' "$BI" | grep -E '^	build	DefaultGODEBUG=' | grep -qE '(=|,)fips140=only(,|$)'; then
    pass "module: the binary's default GODEBUG carries fips140=only (go version -m)"
else
    fail "module: the binary's default GODEBUG carries fips140=only"
fi
env -i PATH="$PATH" HOME="$W" "$BIN" publish > "$W/on.log" 2>&1
LINE="$(grep -m1 'FIPS 140-3:' "$W/on.log" | sed 's/.*FIPS 140-3:/FIPS 140-3:/')"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the running relay-probe runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running relay-probe runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
env -i PATH="$PATH" HOME="$W" GODEBUG=fips140=off "$BIN" publish > "$W/off.log" 2>&1
OFFRC=$?
if [ "$OFFRC" -eq 2 ] && grep -q 'refusing to start: the Go Cryptographic Module is not in FIPS mode' "$W/off.log"; then
    pass "module: relay-probe refuses to start with GODEBUG=fips140=off (exit 2: the Go Cryptographic Module is not in FIPS mode)"
else
    fail "module: relay-probe refuses to start with GODEBUG=fips140=off (exit $OFFRC, no refusal logged)"
fi

# --- approved, refused, group ---------------------------------------------------
na "approved: hops (this probe checks the module only; the hop checks are designed)"
na "refused: hops (this probe checks the module only; the hop checks are designed)"
na "group: hops (this probe checks the module only; the hop checks are designed)"

if [ "$FAILS" -eq 0 ]; then
    echo "relay-probe probe: every part passed"
    exit 0
fi
echo "relay-probe probe: $FAILS part(s) failed"
exit 1
