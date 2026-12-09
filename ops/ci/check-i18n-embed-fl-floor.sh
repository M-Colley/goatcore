#!/usr/bin/env bash
# ops/ci/check-i18n-embed-fl-floor.sh: no released binary is built with
# i18n-embed-fl below 0.10 (ADR 1316, docs/design/reproducible-builds-checked.md §3).
#
# i18n-embed-fl 0.9 emits fl! named arguments in hash-map order, which is seeded
# at random on each compile, so a binary built with it differs from build to
# build. 0.10 sorts them by name. goat-cli's test of records written by age 0.11
# keeps 0.9 as a dev-dependency, so the check reads only the normal and build
# dependency edges of each released package, for every target.
#
# Usage: ops/ci/check-i18n-embed-fl-floor.sh [package ...]
#   default packages: goat-cli goatbuilder (the crates _release-binary.yml releases)
# Exit: 0 none found; 1 a released package reaches i18n-embed-fl 0.x below 0.10;
#       2 cargo tree failed.
set -euo pipefail

cd "$(dirname "$0")/../../crates"
[ "$#" -gt 0 ] || set -- goat-cli goatbuilder

bad=0
for pkg in "$@"; do
  if ! tree=$(cargo tree --locked -p "$pkg" -e normal,build --target all --prefix none -f '{p}'); then
    echo "check-i18n-embed-fl-floor: cargo tree failed for $pkg" >&2
    exit 2
  fi
  low=$(printf '%s\n' "$tree" | awk '$1 == "i18n-embed-fl" { split(substr($2, 2), v, "."); if (v[1] == 0 && v[2] < 10) print $2 }' | sort -u)
  if [ -n "$low" ]; then
    echo "check-i18n-embed-fl-floor: $pkg is built with i18n-embed-fl $(printf '%s' "$low" | tr '\n' ' '): fl! arguments come out in hash-map order (ADR 1316). Path:" >&2
    for v in $low; do cargo tree --locked -p "$pkg" -e normal,build --target all -i "i18n-embed-fl@${v#v}" >&2 || true; done
    bad=1
  else
    echo "ok: $pkg reaches no i18n-embed-fl below 0.10 ($(printf '%s\n' "$tree" | awk '$1 == "i18n-embed-fl" {print $2}' | sort -u | tr '\n' ' '))"
  fi
done
exit "$bad"
