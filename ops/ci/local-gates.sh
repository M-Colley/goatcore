#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# local-gates.sh — run here, before a push, the CI gates this change will face.
#
# The selection is CI's own: ops/ci/local-gates-plan.py reads every workflow's
# trigger and paths filter, evaluates each job's `if:`, runs the jobs that
# decide the others (ci.yml's `changes`, contract-gates.yml's `changes`,
# goatbuilder-pr.yml's `scope`) as written, and plans each selected job's
# `run:` steps. Steps that need the runner (root, containers, the GitHub API)
# are listed as ci-only and not run. docs/design/ci-discipline.md, "Local gates".
#
# Usage:
#   ops/ci/local-gates.sh                 run every gate the change faces
#   ops/ci/local-gates.sh --list          print each gate, its job and why; run nothing
#   ops/ci/local-gates.sh --only <gate>   run one gate (a name from --list, or a
#                                         workflow or job prefix: docs-guards.yml,
#                                         ci.yml/ops-ci-guards, rust-clippy); exit 2
#                                         when no gate of this change matches it
#   ops/ci/local-gates.sh --fast          skip the slow suites (cargo test, pytest,
#                                         bats, go test) and name each one skipped
#   ops/ci/local-gates.sh --base <ref>    the change is since the merge base with
#                                         <ref> (default origin/main)
#   ops/ci/local-gates.sh --queue         the merge queue's selection instead of the
#                                         pull request's (ci.yml by the entry's inputs)
#   ops/ci/local-gates.sh --keep          keep the plan and logs directory
#
# Exit: 0 every gate run passed · 1 a gate failed · 2 usage or planning error,
# --only with a name that selects nothing among them.
# Logs: one file per gate step under the run directory it prints.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT" || exit 2

base=origin/main
list=no
fast=no
queue=no
keep=no
only=""
while [ $# -gt 0 ]; do
  case "$1" in
    --list) list=yes ;;
    --fast) fast=yes ;;
    --queue) queue=yes ;;
    --keep) keep=yes ;;
    --only) [ $# -ge 2 ] || { echo "local-gates: --only needs a gate name" >&2; exit 2; }; only="$2"; shift ;;
    --base) [ $# -ge 2 ] || { echo "local-gates: --base needs a ref" >&2; exit 2; }; base="$2"; shift ;;
    -h|--help) sed -n '3,29p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "local-gates: unknown argument $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

git rev-parse -q --verify "$base^{commit}" >/dev/null || {
  echo "local-gates: no commit $base here (git fetch origin main, or pass --base)" >&2
  exit 2
}

run_dir="$(mktemp -d "${TMPDIR:-/tmp}/local-gates.XXXXXX")"
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() { [ "$keep" = yes ] || rm -rf "$run_dir"; }
trap cleanup EXIT

plan_args=(--out "$run_dir" --base "$base")
[ "$queue" = yes ] && plan_args+=(--queue)
python3 -c 'import yaml' 2>/dev/null || { echo "local-gates: python3 needs PyYAML (python3 -m pip install pyyaml)" >&2; exit 2; }
# PYTHONSAFEPATH: Python 3.11 and later put no script or working directory on the module path.
if ! PYTHONSAFEPATH=1 python3 ops/ci/local-gates-plan.py "${plan_args[@]}"; then
  echo "local-gates: planning failed (its error is above)" >&2
  exit 2
fi
step_bash="$(cat "$run_dir/bash")"
nchanged=$(wc -l < "$run_dir/changed.txt" | tr -d ' ')

# A gate matches --only when its name or job is the argument, or starts with it
# followed by "/" or " (".
matches_only() {
  [ -z "$only" ] && return 0
  case "$1" in "$only"|"$only/"*|"$only ("*) return 0 ;; esac
  case "$2" in "$only"|"$only/"*) return 0 ;; esac
  return 1
}

# An --only that selects nothing is an error: exit 0 would read as a pass.
if [ -n "$only" ]; then
  matched=no
  same=""
  while IFS="$(printf '\t')" read -r id gate job status speed name why sel; do
    matches_only "$gate" "$job" || continue
    if [ "$status" != duplicate ]; then matched=yes; break; fi
    case ", $same, " in *", $why, "*) ;; *) same="${same:+$same, }$why" ;; esac
  done < "$run_dir/plan.tsv"
  if [ "$matched" = no ]; then
    known=no
    while IFS= read -r gate; do
      if matches_only "$gate" "$gate"; then known=yes; break; fi
    done < "$run_dir/gates.txt"
    if [ -n "$same" ]; then
      echo "local-gates: --only $only: its steps are the same as those of $same; pass that name. Nothing ran." >&2
    elif [ "$known" = yes ]; then
      echo "local-gates: --only $only: a known gate, but this change does not select it (--list shows what it selects). Nothing ran." >&2
    else
      echo "local-gates: --only $only: no gate is named that. A gate name is an unindented line of --list; a step name is not one. Nothing ran." >&2
    fi
    exit 2
  fi
fi

if [ "$list" = yes ]; then
  echo "change since $(git merge-base "$base" HEAD | cut -c1-12) ($base): $nchanged file(s)"
  echo "Each gate, then its steps: local = runs here, ci-only = runs in CI alone (and why), slow = skipped by --fast."
  last=""
  while IFS="$(printf '\t')" read -r id gate job status speed name why sel; do
    matches_only "$gate" "$job" || continue
    [ "$status" = duplicate ] && continue
    [ "$why" = - ] && why=""
    [ "$sel" = - ] && sel=""
    if [ "$gate" != "$last" ]; then
      echo
      echo "$gate${sel:+  ($sel)}"
      last="$gate"
    fi
    if [ "$status" = run ]; then
      tag="local"; [ "$speed" = slow ] && tag="local, slow"
      printf '  %-12s %s\n' "$tag" "$name"
    else
      printf '  %-12s %s  (%s)\n' "$status" "$name" "$why"
    fi
  done < "$run_dir/plan.tsv"
  exit 0
fi

# Changed files that still exist: the argument list of the gates that scan files.
changed_args=()
while IFS= read -r f; do
  [ -e "$f" ] && changed_args+=("$f")
done < "$run_dir/changed.txt"

# bin/git answers as the pull request's merge commit would (local-gates-plan.py).
LG_SHIM_DIR="$run_dir/bin"
# Workflow steps are written for the runner's GNU tools (sed -i, grep -P, date -d).
# On macOS, Homebrew's GNU sed, grep, coreutils, findutils and tar go first when installed.
step_path="$LG_SHIM_DIR"
if [ "$(uname -s)" = Darwin ]; then
  missing=""
  for pkg in gnu-sed grep coreutils findutils gnu-tar; do
    d=""
    for prefix in /opt/homebrew /usr/local; do
      [ -d "$prefix/opt/$pkg/libexec/gnubin" ] && { d="$prefix/opt/$pkg/libexec/gnubin"; break; }
    done
    if [ -n "$d" ]; then step_path="$step_path:$d"; else missing="$missing $pkg"; fi
  done
  [ -z "$missing" ] || echo "local-gates: steps written for GNU tools may fail here; brew install$missing" >&2
fi
export RUNNER_TEMP="$run_dir/tmp" GITHUB_WORKSPACE="$ROOT" GITHUB_STEP_SUMMARY="$run_dir/summary.md" GITHUB_OUTPUT="$run_dir/output"
mkdir -p "$RUNNER_TEMP"

echo "local-gates: $nchanged changed file(s) since $base; run directory $run_dir"
results="$run_dir/results.tsv"
: > "$results"
failed=0
while IFS="$(printf '\t')" read -r id gate job status speed name why sel; do
  [ "$why" = - ] && why=""
  matches_only "$gate" "$job" || continue
  case "$status" in
    duplicate) continue ;;
    ci-only) printf '%s\t%s\tci-only\t-\t%s\n' "$gate" "$name" "$why" >> "$results"; continue ;;
  esac
  if [ "$fast" = yes ] && [ "$speed" = slow ]; then
    printf '%s\t%s\tskipped (--fast)\t-\t\n' "$gate" "$name" >> "$results"
    continue
  fi
  printf '  %-44s %s ... ' "$gate" "$name"
  start=$(date +%s)
  # The step's own bash, from the repository root, with git answering as the
  # pull request's merge commit would (local-gates-plan.py, GIT_SHIM).
  # Bounded by three times the step's timeout-minutes (else its job's, else 30).
  limit=$(cat "$run_dir/$id.timeout")
  PATH="$step_path:$PATH" "$step_bash" -eo pipefail "$run_dir/$id.sh" ${changed_args[@]+"${changed_args[@]}"} \
    > "$run_dir/$id.log" 2>&1 < /dev/null &
  pid=$!
  # The watcher acts only when its sleep ends on its own; ending the sleep below cancels it.
  ( trap - EXIT; sleep "$limit" && { echo "local-gates: stopped after ${limit}s, the step's timeout" >> "$run_dir/$id.log"
    pkill -TERM -P "$pid"; kill -TERM "$pid"; } ) 2>/dev/null &
  watcher=$!
  if wait "$pid"; then
    rc=pass
  else
    rc=FAIL
    failed=$((failed + 1))
  fi
  pkill -P "$watcher" 2>/dev/null
  kill "$watcher" 2>/dev/null
  wait "$watcher" 2>/dev/null
  secs=$(( $(date +%s) - start ))
  echo "$rc (${secs}s)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$gate" "$name" "$rc" "$secs" "$run_dir/$id.log" >> "$results"
done < "$run_dir/plan.tsv"

echo
echo "Summary (one row per gate; ci-only rows run in CI alone)"
printf '%-44s %-16s %5s %6s %s\n' GATE RESULT STEPS SECS NOTE
awk -F '\t' '
  { k = $1; if (!(k in seen)) { seen[k] = 1; order[++n] = k }
    steps[k]++
    if ($4 != "-") secs[k] += $4
    if ($3 == "FAIL") fail[k]++
    else if ($3 == "pass") pass[k]++
    else if ($3 ~ /^skipped/) skip[k]++
    else { ci[k]++; if (!(k in note)) note[k] = $5 } }
  END { for (i = 1; i <= n; i++) { k = order[i]
      r = fail[k] ? "FAIL" : pass[k] ? "pass" : skip[k] ? "skipped (--fast)" : "ci-only"
      extra = ""
      if (fail[k] || pass[k]) { if (ci[k]) extra = ci[k] " step(s) ci-only"; if (skip[k]) extra = extra (extra ? ", " : "") skip[k] " skipped (--fast)" }
      else if (ci[k]) extra = note[k]
      printf "%-44s %-16s %5d %6d %s\n", k, r, steps[k], secs[k], extra } }' "$results"

if [ "$failed" -gt 0 ]; then
  echo
  echo "Failed steps (logs kept in $run_dir):"
  awk -F '\t' '$3 == "FAIL" { printf "  %s: %s\n    %s\n", $1, $2, $5 }' "$results"
  keep=yes
  exit 1
fi
exit 0
