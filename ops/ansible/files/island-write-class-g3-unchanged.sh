#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# island-write-class-g3-unchanged.sh FILES_DIR MEASURED_AT
#
# Gate G3 per write class (GB-475): whether the files that decide a partition
# harness run are, in the checkout that holds FILES_DIR (its ops/ansible/files),
# the same as at MEASURED_AT, the commit the G3 record
# (island-write-class-g3.json) was measured at. A class the record passes
# opens only when they are (docs/design/island-mode-multi-writer.md §9.2).
#
# The deciding files are those the pull_request paths filter of
# .github/workflows/partition-harness.yml names, at MEASURED_AT and in the
# checkout (both lists, so a filter shortened since opens nothing), and
# ops/ci/island-g3-record.py. The working tree is compared: committed,
# staged and unstaged changes, and untracked files the repository's .gitignore
# files do not name. Ignore rules of this machine alone (.git/info/exclude,
# core.excludesFile) hide nothing, and replace refs (git replace) are not read.
#
# Prints one line and exits 0: "unchanged", or "refused: <why>" naming the
# changed files (the first 10). Exits 2 on a usage error.
# Read by tasks/assert-island-write-class-g3.yml, tasks/assert-admin-write-host.yml,
# the surface env templates and ops/e2e/partition-drill.py.

set -u
export GIT_NO_REPLACE_OBJECTS=1

if [ "$#" -ne 2 ]; then
  echo "usage: island-write-class-g3-unchanged.sh FILES_DIR MEASURED_AT" >&2
  exit 2
fi
files_dir=$1
measured=$2
workflow=.github/workflows/partition-harness.yml
record_script=ops/ci/island-g3-record.py

refuse() {
  echo "refused: $*"
  exit 0
}

case "$measured" in
  *[!0-9a-f]*|'') refuse "the G3 record names no measured commit (measured_at is '$measured'), so no class is shown to have passed for these files" ;;
esac
[ "${#measured}" -eq 40 ] || refuse "the G3 record's measured_at '$measured' is not a 40-character commit id"
command -v git >/dev/null 2>&1 || refuse "git is not installed, so the files cannot be compared with the measured commit $measured"
[ -d "$files_dir" ] || refuse "$files_dir is not a directory"
prefix=$(git -C "$files_dir" rev-parse --show-prefix 2>/dev/null) \
  || refuse "this checkout has no git history (.git), so its files cannot be compared with the measured commit $measured"
[ "$prefix" = "ops/ansible/files/" ] \
  || refuse "$files_dir is not ops/ansible/files of a git checkout of this repository, so its files cannot be compared with the measured commit $measured"
top=$(git -C "$files_dir" rev-parse --show-toplevel 2>/dev/null) || refuse "the checkout's top directory cannot be found"
git -C "$top" cat-file -e "$measured^{commit}" 2>/dev/null \
  || refuse "the measured commit $measured is not in this checkout's history (fetch it, or the record's commit is not this repository's)"

# The pull_request paths filter of a workflow text on stdin, one pattern a
# line: exactly the block shape the workflow holds (on: / pull_request: /
# paths: / "- 'pattern'" items). Any other shape prints nothing and exits 1.
filter_paths() {
  awk '
    function fail() { bad = 1; exit 1 }
    /^on:[ \t]*$/ { if (seen_on++) fail(); state = "on"; next }
    state == "on" && /^  pull_request:[ \t]*$/ { if (seen_pr++) fail(); state = "pr"; next }
    state == "pr" && /^    paths:[ \t]*$/ { if (seen_paths++) fail(); state = "paths"; next }
    state == "paths" {
      if ($0 ~ /^[ \t]*$/) next
      if ($0 ~ /^      - /) {
        item = substr($0, 9)
        sub(/[ \t]+$/, "", item)
        if (item ~ /^\047[^\047]+\047$/ || item ~ /^"[^"\\]+"$/) item = substr(item, 2, length(item) - 2)
        else if (item !~ /^[^ \t#\047"&*!|>%@`{}\[\],]+$/) fail()
        print item; n++; next
      }
      if ($0 ~ /^     /) fail()
      state = "pr"
    }
    state == "pr" && /^  [^ #]/ { state = "on" }
    /^[^ #]/ { state = "" }
    END { if (bad || n == 0) exit 1 }
  '
}

at_measured=$(git -C "$top" show "$measured:$workflow" 2>/dev/null | filter_paths) \
  || refuse "$workflow at the measured commit $measured has no pull_request paths filter this check can read"
in_checkout=
if [ -f "$top/$workflow" ]; then
  in_checkout=$(filter_paths < "$top/$workflow") \
    || refuse "$workflow in this checkout has no pull_request paths filter this check can read"
fi

specs=()
while IFS= read -r p; do
  [ -n "$p" ] && specs+=(":(glob)$p")
done <<EOF
$at_measured
$in_checkout
$workflow
$record_script
EOF

changed=$(git -C "$top" diff --name-only --no-renames --no-ext-diff --no-textconv "$measured" -- "${specs[@]}" 2>&1) \
  || refuse "the checkout cannot be compared with the measured commit $measured: $changed"
untracked=$(git -C "$top" ls-files --others --exclude-per-directory=.gitignore -- "${specs[@]}" 2>&1) \
  || refuse "the checkout's untracked files cannot be listed: $untracked"
all=$(printf '%s\n%s\n' "$changed" "$untracked" | sed '/^$/d' | sort -u)
if [ -n "$all" ]; then
  count=$(printf '%s\n' "$all" | wc -l | tr -d ' ')
  first=$(printf '%s\n' "$all" | head -n 10 | paste -sd ',' - | sed 's/,/, /g')
  more=
  [ "$count" -gt 10 ] && more=" and $((count - 10)) more"
  refuse "deciding files changed since the measured commit $measured: $first$more"
fi
echo unchanged
