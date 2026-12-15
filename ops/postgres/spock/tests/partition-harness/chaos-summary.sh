#!/usr/bin/env bash
# The nightly chaos run's job summary and verdict (ADR 1322;
# .github/workflows/chaos-nightly.yml), for one harness run under one fault class.
#
# Reads, from <dir>:
#   results.tsv    run.sh's RESULTS: scenario, PASS/FAIL/NOT RUN, first failure
#   converge.tsv   run.sh's HARNESS_CONVERGE: scenario, seconds from the heal
#   fails.tsv      run.sh's HARNESS_FAILS: scenario, failure (every one)
#   scenarios.txt  the scenarios the run was to take (run.sh with HARNESS_LIST=1:
#                  scenarios/<name>.sh per line; bare names are taken too)
# and the known failures, chaos-known.tsv beside this script (fault, scenario,
# failure, why). Prints a Markdown table to stdout, and exits 1 when:
#   - there is no result (the run stopped before the first scenario);
#   - a scenario in scenarios.txt has no result;
#   - a scenario failed with any failure that chaos-known.tsv does not list for
#     this fault and that scenario (a failed scenario with no lines in
#     fails.tsv counts as not known).
# A failure listed as known for a scenario that now passes is reported, so the
# line can be removed.
# Failures are compared with the names a run makes up replaced by <id>: every run
# of 8 or more hex digits, and of 9 or more decimal digits (a scenario's topic,
# key or identity name, a hash, a timestamp). chaos-known.tsv writes them as <id>.
#
# Usage: bash chaos-summary.sh <dir> <fault> <shard> [known.tsv]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
dir="$1" fault="$2" shard="$3" known="${4:-$HERE/chaos-known.tsv}"
res="$dir/results.tsv" conv="$dir/converge.tsv" fails="$dir/fails.tsv" want="$dir/scenarios.txt"
for f in "$conv" "$fails" "$want"; do [[ -f "$f" ]] || : > "$f"; done

echo "### Partition harness, fault \`$fault\`, shard $shard of 3"
echo
if [[ ! -s "$res" ]]; then
  echo "No scenario results: the run stopped before the first scenario (see the harness step's log)."
  exit 1
fi

# Per scenario: known (every failure listed for this fault), new, or blank.
verdicts="$(mktemp)"
trap 'rm -f "$verdicts"' EXIT
awk -F'\t' -v fault="$fault" '
  function ids(s) { gsub(/[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]+/, "<id>", s); gsub(/[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]+/, "<id>", s); return s }
  FILENAME == ARGV[1] { if ($0 !~ /^#/ && $1 == fault) k[$2 "\t" ids($3)] = 1; next }
  FILENAME == ARGV[2] { n[$1]++; if (!(($1 "\t" ids($2)) in k)) bad[$1] = 1; next }
  $2 == "FAIL" { print $1 "\t" ((($1 in n) && !($1 in bad)) ? "known" : "new"); next }
  { print $1 "\t" }
' "$known" "$fails" "$res" > "$verdicts"

awk -F'\t' '$2 == "PASS" { p++ } $2 == "FAIL" { f++ } $2 == "NOT RUN" { n++ }
  END { printf "%d passed, %d failed, %d not run.\n", p, f, n }' "$res"
awk -F'\t' '$2 == "known" { k++ } $2 == "new" { n++ }
  END { printf "Of the failures, %d are known under this fault (chaos-known.tsv) and %d are not.\n\n", k, n }' "$verdicts"

echo "| Scenario | Result | Known | Converged (s) | First failure |"
echo "|---|---|---|---|---|"
awk -F'\t' '
  FILENAME == ARGV[1] { c[$1] = $2; next }
  FILENAME == ARGV[2] { v[$1] = $2; next }
  { why = $3; gsub(/\|/, "\\|", why)
    printf "| %s | %s | %s | %s | %s |\n", $1, $2, v[$1], ($1 in c ? c[$1] : ""), why }
' "$conv" "$verdicts" "$res"
if [[ -s "$conv" ]]; then
  echo
  awk -F'\t' '$2 != "" { n++; s += $2; if ($2 > m) m = $2 }
    END { if (n) printf "Convergence over %d scenarios: mean %.1f s, max %d s.\n", n, s / n, m }' "$conv"
fi

rc=0
# scenarios.txt holds run.sh's HARNESS_LIST output, scenarios/<name>.sh, or bare names.
missing="$(awk -F'\t' 'FILENAME == ARGV[1] { r[$1] = 1; next }
  NF { n = $1; sub(/^.*\//, "", n); sub(/\.sh$/, "", n); if (!(n in r)) print n }' "$res" "$want")"
if [[ -n "$missing" ]]; then
  echo
  echo "Scenarios with no result: $(paste -sd' ' - <<<"$missing")"
  rc=1
fi
new="$(awk -F'\t' '$2 == "new" { print $1 }' "$verdicts")"
if [[ -n "$new" ]]; then
  echo
  echo "Failures not known under \`$fault\`: $(paste -sd' ' - <<<"$new")"
  rc=1
fi
stale="$(awk -F'\t' -v fault="$fault" '
  FILENAME == ARGV[1] { if ($0 !~ /^#/ && $1 == fault) k[$2] = 1; next }
  $2 == "PASS" && ($1 in k) { print $1 }' "$known" "$res")"
if [[ -n "$stale" ]]; then
  echo
  echo "Listed as known under \`$fault\` but passed: $(paste -sd' ' - <<<"$stale") (remove their chaos-known.tsv lines)"
fi
exit "$rc"
