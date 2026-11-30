#!/usr/bin/env bash
# The onboard-runner's --goat-bin inside the partition harness (admin-stores.sh).
#
# The runner mints by running `goat admin onboard <handle> --native --env <env>
# --repo-root <root>` and reads the key from the line "setup key: <key>". This
# stand-in makes no write itself: it appends the request to <root>/mints.tsv
# (handle, email from the manifest the runner wrote, key) and prints the line.
# The harness then makes the mint's two writes at the runner's site, a NetBird
# setup key and a Kratos identity (admin_stores_apply_mints), with the helpers
# every other scenario uses. Two runners that both mint one proposal therefore
# leave two keys and two identities, as two real mints would.
set -euo pipefail
if [[ "${1:-}" != admin || "${2:-}" != onboard || $# -lt 3 ]]; then
  echo "mint-standin: only 'admin onboard <handle> ...' is supported, got: $*" >&2
  exit 2
fi
handle="$3"
shift 3
env="" root=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env) env="${2:-}"; shift 2 ;;
    --repo-root) root="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done
[[ -n "$env" && -n "$root" ]] || { echo "mint-standin: --env and --repo-root are required" >&2; exit 2; }
manifest="$root/ops/operators/$env/$handle.yml"
[[ -f "$manifest" ]] || { echo "mint-standin: no manifest at $manifest" >&2; exit 1; }
email="$(awk '$1 == "email:" { gsub(/"/, "", $2); print $2; exit }' "$manifest")"
[[ -n "$email" ]] || { echo "mint-standin: $manifest names no email" >&2; exit 1; }
key="$(head -c 32 /dev/urandom | base64 | tr -d '\n')"
printf '%s\t%s\t%s\n' "$handle" "$email" "$key" >> "$root/mints.tsv"
echo "native onboard of $handle (partition harness stand-in)"
echo "  setup key:    $key  (key \`$handle\`)"
