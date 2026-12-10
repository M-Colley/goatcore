#!/usr/bin/env bash
# The onboard-runner's --goat-bin inside the partition harness (admin-stores.sh).
#
# The runner mints by running `goat admin onboard <handle> --native --env <env>
# --repo-root <root>` and reads the key from the line "setup key: <key>". This
# stand-in makes no write itself: it appends the request to <root>/mints.tsv
# (handle, email from the manifest the runner wrote, key) and prints the line.
# The harness then makes the mint's two writes at the runner's site, a NetBird
# setup key and a Kratos identity (admin_stores_apply_mints), with the helpers
# every other scenario uses. With --revoke it records the handle in
# <root>/revokes.tsv instead, for admin_stores_apply_revokes, which makes the
# native revoke's writes as the CLI makes them today (`goat admin onboard
# --revoke --native`: the handle's setup keys revoked, its Kratos identity set
# inactive through PATCH /admin/identities/{id}). Two runners that both mint one proposal therefore
# leave two keys and two identities, as two real mints would.
set -euo pipefail
if [[ "${1:-}" == audit && "${2:-}" == emit ]]; then
  # The runner brackets an offboard with `goat audit emit` operator-action
  # records. The harness has no audit fabric: the record is accepted and dropped.
  exit 0
fi
if [[ "${1:-}" != admin || "${2:-}" != onboard || $# -lt 3 ]]; then
  echo "mint-standin: only 'admin onboard <handle> ...' is supported, got: $*" >&2
  exit 2
fi
handle="$3"
shift 3
env="" root="" revoke=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env) env="${2:-}"; shift 2 ;;
    --repo-root) root="${2:-}"; shift 2 ;;
    --revoke) revoke=1; shift ;;
    *) shift ;;
  esac
done
[[ -n "$env" && -n "$root" ]] || { echo "mint-standin: --env and --repo-root are required" >&2; exit 2; }
if [[ -n "$revoke" ]]; then
  # The runner's offboard runs `goat admin onboard <handle> --revoke --native`.
  # The harness makes the revoke's writes at the runner's site
  # (admin_stores_apply_revokes): the handle's setup keys revoked and its
  # Kratos identity made inactive, each a no-op when already done.
  printf '%s\n' "$handle" >> "$root/revokes.tsv"
  echo "native revoke of $handle (partition harness stand-in)"
  exit 0
fi
manifest="$root/ops/operators/$env/$handle.yml"
[[ -f "$manifest" ]] || { echo "mint-standin: no manifest at $manifest" >&2; exit 1; }
email="$(awk '$1 == "email:" { gsub(/"/, "", $2); print $2; exit }' "$manifest")"
[[ -n "$email" ]] || { echo "mint-standin: $manifest names no email" >&2; exit 1; }
key="$(head -c 32 /dev/urandom | base64 | tr -d '\n')"
printf '%s\t%s\t%s\n' "$handle" "$email" "$key" >> "$root/mints.tsv"
echo "native onboard of $handle (partition harness stand-in)"
echo "  setup key:    $key  (key \`$handle\`)"
