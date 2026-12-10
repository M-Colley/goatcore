#!/usr/bin/env bash
# Probe for the enrollment binaries on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/enrollment/tests/probe.sh <directory of the eight binaries> <ops/enrollment source tree>
#
# Parts:
#   module    for each binary: it carries GOFIPS140=v1.0.0-c2097c7c; its default
#             GODEBUG carries its mode (bundle-extract fips140=only, the other seven
#             fips140=on); a run with no arguments logs the module's state before it
#             reads a flag; it refuses to start with GODEBUG=fips140=off.
#   approved  X.509 issuance (x509ca) under GOFIPS140 and GODEBUG=fips140=only:
#             TestFIPS140Issuance (module enabled and enforced, SHA-1 refused, a root,
#             an intermediate and leaves issued) and two issuance tests the tree has
#             carried since before the module, all passing in the source tree.
#   refused, group: N/A. The binaries are offline tools with no TLS hop; wg-cp0's
#             SSH to relays is the operator SSH hop of section 4.1.
#
# Needs: go, bash 3.2. Exit 0 when every check passed, 1 when one failed, 2 on bad
# arguments.
set -uo pipefail

MODULE="v1.0.0-c2097c7c"
ISSUE_TESTS="TestFIPS140Issuance|TestGenerateRootCert_Defaults|TestIssueCert_Happy"
BINARIES="bundle-create bundle-extract ca-init cert-sign intent-sign name-snapshot-sign wg-cp0 wg-cp0-bundle-apply"

BINDIR="${1:-}"
SRC="${2:-}"
if [ "$#" -ne 2 ] || [ ! -d "$BINDIR" ] || [ ! -f "$SRC/go.mod" ]; then
    echo "usage: probe.sh <directory of the eight binaries> <ops/enrollment source tree>" >&2
    exit 2
fi
for b in $BINARIES; do
    [ -x "$BINDIR/$b" ] || { echo "probe.sh: $BINDIR/$b is not an executable file" >&2; exit 2; }
done

W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
na() { printf 'N/A   %s\n' "$*"; }

mode_of() {
    if [ "$1" = bundle-extract ]; then echo only; else echo on; fi
}

# --- module ---------------------------------------------------------------------
for b in $BINARIES; do
    BIN="$BINDIR/$b"
    MODE="$(mode_of "$b")"
    if [ "$MODE" = only ]; then ENFORCED=true; else ENFORCED=false; fi
    BI="$(go version -m "$BIN" 2>/dev/null)"
    if printf '%s\n' "$BI" | grep -qx "	build	GOFIPS140=$MODULE"; then
        pass "module: $b: build setting GOFIPS140=$MODULE (go version -m)"
    else
        fail "module: $b: build setting GOFIPS140=$MODULE (go version -m: $(printf '%s\n' "$BI" | grep -m1 GOFIPS140 || echo none))"
    fi
    if printf '%s\n' "$BI" | grep -E '^	build	DefaultGODEBUG=' | grep -qE "(=|,)fips140=$MODE(,|$)"; then
        pass "module: $b: the binary's default GODEBUG carries fips140=$MODE (go version -m)"
    else
        fail "module: $b: the binary's default GODEBUG carries fips140=$MODE"
    fi
    ( cd "$W" && env -i PATH="$PATH" HOME="$W" "$BIN" < /dev/null > "$W/$b.on.log" 2>&1 )
    LINE="$(grep -m1 'FIPS 140-3:' "$W/$b.on.log" | sed 's/.*FIPS 140-3:/FIPS 140-3:/')"
    if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=$ENFORCED\$"; then
        pass "module: $b: a run logs the module in FIPS mode before it reads a flag ($LINE)"
    else
        fail "module: $b: a run logs the module in FIPS mode before it reads a flag (log: ${LINE:-no FIPS line})"
    fi
    ( cd "$W" && env -i PATH="$PATH" HOME="$W" GODEBUG=fips140=off "$BIN" < /dev/null > "$W/$b.off.log" 2>&1 )
    OFFRC=$?
    if [ "$OFFRC" -eq 2 ] && grep -q 'refusing to start: the Go Cryptographic Module is not in FIPS mode' "$W/$b.off.log"; then
        pass "module: $b: refuses to start with GODEBUG=fips140=off (exit 2: the Go Cryptographic Module is not in FIPS mode)"
    else
        fail "module: $b: refuses to start with GODEBUG=fips140=off (exit $OFFRC, no refusal logged)"
    fi
done

# --- approved -------------------------------------------------------------------
( cd "$SRC" && env GOFIPS140="$MODULE" GODEBUG=fips140=only ENROLLMENT_EXPECT_FIPS140=1 \
    go test -count=1 -v -run "^($ISSUE_TESTS)\$" ./x509ca/ ) > "$W/issue.log" 2>&1
ISSUERC=$?
if [ "$ISSUERC" -eq 0 ] && grep -q '^--- PASS: TestFIPS140Issuance' "$W/issue.log"; then
    pass "approved: x509ca issues a root, an intermediate and leaves under GOFIPS140=$MODULE and fips140=only, SHA-1 refused ($ISSUE_TESTS)"
else
    fail "approved: x509ca issues a root, an intermediate and leaves under GOFIPS140=$MODULE and fips140=only ($(grep -m1 '^panic:' "$W/issue.log" || grep -m1 '^--- FAIL' "$W/issue.log" || grep -m1 -E '^(ok|FAIL)' "$W/issue.log" || echo 'no result'))"
fi
na "approved: TLS hop (the enrollment binaries are offline tools with no TLS hop)"

# --- refused, group -------------------------------------------------------------
na "refused: TLS hop (the enrollment binaries are offline tools with no TLS hop)"
na "group: TLS hop (the enrollment binaries are offline tools with no TLS hop)"
na "approved: wg-cp0 SSH to relays (operator SSH, section 4.1; record-only)"

if [ "$FAILS" -eq 0 ]; then
    echo "enrollment probe: every part passed"
    exit 0
fi
echo "enrollment probe: $FAILS part(s) failed"
exit 1
