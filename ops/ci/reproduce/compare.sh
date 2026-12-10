#!/usr/bin/env bash
# ops/ci/reproduce/compare.sh: are two builds of one binary the same bytes?
# (ADR 1316, docs/design/reproducible-builds-checked.md §4)
#
# Usage: ops/ci/reproduce/compare.sh RELEASED REBUILT
#
# Exit 0 when the SHA-256 digests match. Exit 1 when they differ, after writing to
# standard output, and to $GITHUB_STEP_SUMMARY when it is set: each ELF section's
# size and SHA-256 in both binaries, and the strings (8 characters or more) found in
# only one of them. Exit 2 on bad usage or a missing file.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "usage: $0 RELEASED REBUILT" >&2
  exit 2
fi
a=$1 b=$2
for f in "$a" "$b"; do
  [ -f "$f" ] || { echo "compare.sh: no file $f" >&2; exit 2; }
done

sha() { sha256sum "$1" | awk '{print $1}'; }
da=$(sha "$a") db=$(sha "$b")
if [ "$da" = "$db" ]; then
  echo "compare.sh: same bytes, sha256 $da"
  [ -z "${GITHUB_STEP_SUMMARY:-}" ] || echo "- \`$(basename "$a")\` reproduced: sha256 \`$da\`" >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# One line per section: name, size, sha256. readelf -SW prints "[Nr] Name Type ...";
# section 0 has no name and is skipped.
sections() {
  local bin=$1 tag=$2 name
  readelf -SW "$bin" | sed -n 's/^ *\[ *[1-9][0-9]*\] *\([^ ]*\) .*/\1/p' | while read -r name; do
    [ -n "$name" ] || continue
    if objcopy -O binary --only-section="$name" "$bin" "$work/$tag.sec" 2>/dev/null && [ -s "$work/$tag.sec" ]; then
      printf '%s %s %s\n' "$name" "$(wc -c < "$work/$tag.sec" | tr -d ' ')" "$(sha "$work/$tag.sec")"
    else
      printf '%s 0 -\n' "$name"
    fi
  done
}

{
  echo "### \`$(basename "$a")\` did not reproduce"
  echo
  echo "released \`$da\`, rebuilt \`$db\`"
  echo
  echo "| Section | Released size | Rebuilt size | Same bytes |"
  echo "|---|---:|---:|---|"
  sections "$a" a > "$work/a.txt"
  sections "$b" b > "$work/b.txt"
  # Every section of either binary, in the released binary's order, then any only
  # the rebuild has; a section missing from one side shows "?".
  awk 'NR == FNR { bs[$1] = $2; bh[$1] = $3; next }
       { seen[$1] = 1; s = ($1 in bs) ? bs[$1] : "?"; h = ($1 in bh) ? bh[$1] : "?"
         printf "| `%s` | %s | %s | %s |\n", $1, $2, s, ($3 == h ? "yes" : "no") }
       END { for (n in bs) if (!(n in seen)) printf "| `%s` | ? | %s | no |\n", n, bs[n] }' \
    "$work/b.txt" "$work/a.txt"
  echo
  strings -n 8 "$a" > "$work/a.str"
  strings -n 8 "$b" > "$work/b.str"
  echo "Strings in only one binary (first 100 of each):"
  echo
  echo '```'
  only() { awk 'NR == FNR { s[$0] = 1; next } !($0 in s) && !d[$0]++' "$2" "$1"; }
  only "$work/a.str" "$work/b.str" | sed -n '1,100s/^/released: /p'
  only "$work/b.str" "$work/a.str" | sed -n '1,100s/^/rebuilt:  /p'
  echo '```'
} > "$work/report.md"

cat "$work/report.md"
[ -z "${GITHUB_STEP_SUMMARY:-}" ] || cat "$work/report.md" >> "$GITHUB_STEP_SUMMARY"
exit 1
