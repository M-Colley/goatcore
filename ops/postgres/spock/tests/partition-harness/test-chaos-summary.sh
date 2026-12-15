#!/usr/bin/env bash
# Tests chaos-summary.sh's verdict (ADR 1322): a chaos job passes only when
# every scenario it was to run has a result and every failure is listed as
# known under its fault. No containers.
#
# Usage: bash ops/postgres/spock/tests/partition-harness/test-chaos-summary.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SUM="$HERE/chaos-summary.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fails=0
ok()   { echo "  ok    $1"; }
fail() { echo "  FAIL  $1"; fails=$((fails + 1)); }

R='spock.exception_log / spock.resolutions rows outside the expected set'
printf '%s\n' '# comment' "skew	s-known	$R	why" "skew	s-known-2	$R	why" "kill	s-other-fault	$R	why" \
  "skew	s-ids	a: queue entries for h<id>'s key: got '0', want '1'	why" > "$T/known.tsv"

# case <name> <want exit> <fault>: runs the summary on $T/<name>/, which the caller filled.
case_() {
  local rc=0
  bash "$SUM" "$T/$1" "$3" 0 "$T/known.tsv" > "$T/$1.out" 2>&1 || rc=$?
  if [[ "$rc" == "$2" ]]; then ok "$1: exit $rc"; else fail "$1: exit $rc, want $2"; sed 's/^/        /' "$T/$1.out"; fi
}
mk() { mkdir -p "$T/$1"; printf '%s\n' "${@:2}" > "$T/$1/scenarios.txt"; : > "$T/$1/results.tsv"; : > "$T/$1/fails.tsv"; }
res() { printf '%s\t%s\t%s\n' "$2" "$3" "${4:-}" >> "$T/$1/results.tsv"; }
fl()  { printf '%s\t%s\n' "$2" "$3" >> "$T/$1/fails.tsv"; }

mk all-pass a b; res all-pass a PASS; res all-pass b PASS
case_ all-pass 0 skew

mk known-only a s-known; res known-only a PASS; res known-only s-known FAIL "$R"; fl known-only s-known "$R"
case_ known-only 0 skew
grep -q '| s-known | FAIL | known |' "$T/known-only.out" && ok "known-only: the row is marked known" || fail "known-only: row not marked known"

mk new-failure a; res new-failure a FAIL "a: status: got 'x', want 'y'"; fl new-failure a "a: status: got 'x', want 'y'"
case_ new-failure 1 skew
grep -q 'Failures not known under `skew`: a' "$T/new-failure.out" && ok "new-failure: named" || fail "new-failure: not named"

mk known-plus-more s-known; res known-plus-more s-known FAIL "$R"; fl known-plus-more s-known "$R"; fl known-plus-more s-known "drift-watch: x differs"
case_ known-plus-more 1 skew

# A run's own names (8+ hex digits, 9+ decimal digits) are compared as <id>.
mk known-with-ids s-ids; res known-with-ids s-ids FAIL "x"; fl known-with-ids s-ids "a: queue entries for h32ab0bd36's key: got '0', want '1'"
case_ known-with-ids 0 skew
mk known-with-digits s-ids; res known-with-digits s-ids FAIL "x"; fl known-with-digits s-ids "a: queue entries for h1797116986's key: got '0', want '1'"
case_ known-with-digits 0 skew
mk short-id-differs s-ids; res short-id-differs s-ids FAIL "x"; fl short-id-differs s-ids "a: queue entries for h32ab's key: got '0', want '1'"
case_ short-id-differs 1 skew
mk ids-other-text s-ids; res ids-other-text s-ids FAIL "x"; fl ids-other-text s-ids "a: queue entries for h32ab0bd36's key: got '0', want '2'"
case_ ids-other-text 1 skew

mk known-other-fault s-other-fault; res known-other-fault s-other-fault FAIL "$R"; fl known-other-fault s-other-fault "$R"
case_ known-other-fault 1 skew

mk fail-no-lines s-known; res fail-no-lines s-known FAIL "$R"
case_ fail-no-lines 1 skew

mk missing a b; res missing a PASS
case_ missing 1 skew
grep -q 'Scenarios with no result: b' "$T/missing.out" && ok "missing: named" || fail "missing: not named"

mk listed-paths scenarios/a.sh scenarios/b.sh; res listed-paths a PASS
case_ listed-paths 1 skew
grep -q 'Scenarios with no result: b$' "$T/listed-paths.out" && ok "listed-paths: run.sh's HARNESS_LIST form is read" || fail "listed-paths: not read"

mk empty a
case_ empty 1 skew

mk stale s-known-2; res stale s-known-2 PASS
case_ stale 0 skew
grep -q 'Listed as known under `skew` but passed: s-known-2' "$T/stale.out" && ok "stale: reported" || fail "stale: not reported"

mk pipe a; res pipe a FAIL "x | y"; fl pipe a "x | y"
case_ pipe 1 skew
grep -qF 'x \| y' "$T/pipe.out" && ok "pipe: escaped in the table" || fail "pipe: not escaped"

# The shipped list parses: four tab-separated fields on every line that is not a comment.
bad="$(awk -F'\t' '!/^#/ && NF != 4' "$HERE/chaos-known.tsv")"
[[ -z "$bad" ]] && ok "chaos-known.tsv: every line has four fields" || fail "chaos-known.tsv lines without four fields: $bad"
# Every scenario it lists exists.
while IFS=$'\t' read -r _ s _ _; do
  [[ -f "$HERE/scenarios/$s.sh" ]] || fail "chaos-known.tsv names $s, which is not a scenario"
done < <(grep -v '^#' "$HERE/chaos-known.tsv")
ok "chaos-known.tsv: every scenario it names exists"

if [[ $fails -gt 0 ]]; then echo "test-chaos-summary: $fails failure(s)"; exit 1; fi
echo "test-chaos-summary: ok"
