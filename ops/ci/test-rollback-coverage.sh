#!/usr/bin/env bash
# test-rollback-coverage.sh — check-rollback-coverage.sh sees a role that brings
# a compose service up with its command given as a YAML list, and fails it
# when the role drops the rollback-ledger dependency.
#
#   bash ops/ci/test-rollback-coverage.sh
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); sed 's/^/      /' "$W/out"; }

if python3 "$HERE/rollback-coverage-argv.py" --self-test > "$W/out" 2>&1; then ok "the argv scanner's self-test"; else bad "the argv scanner's self-test"; fi

# A fixture tree: one role whose only deploy primitive is a block-list argv.
mkdir -p "$W/tree/ops/ci" "$W/tree/ops/ansible/roles/listform/tasks" "$W/tree/ops/ansible/roles/listform/meta"
: > "$W/tree/ops/ci/rollback-coverage-allowlist.txt"
cat > "$W/tree/ops/ansible/roles/listform/tasks/main.yml" <<'YAML'
---
- name: listform | recreate the service alone
  ansible.builtin.command:
    argv:
      - docker
      - compose
      - up
      - -d
      - --no-deps
      - listform
    chdir: /opt/listform
YAML
printf -- '---\ndependencies: []\n' > "$W/tree/ops/ansible/roles/listform/meta/main.yml"

if ! bash "$HERE/check-rollback-coverage.sh" "$W/tree" > "$W/out" 2>&1 && grep -q -- "- listform" "$W/out"; then
  ok "a list-form deploying role without the ledger dependency fails, named"; else bad "a list-form deploying role without the ledger dependency fails, named"; fi

printf -- '---\ndependencies:\n  - role: rollback-ledger\n    vars: {rollback_component: listform, rollback_artifact_type: image, rollback_ref: x}\n' \
  > "$W/tree/ops/ansible/roles/listform/meta/main.yml"
if bash "$HERE/check-rollback-coverage.sh" "$W/tree" > "$W/out" 2>&1 && grep -q "1 deploying roles, 1 covered" "$W/out"; then
  ok "the same role with the ledger dependency passes and is counted"; else bad "the same role with the ledger dependency passes and is counted"; fi

echo "rollback-coverage: $pass passed, $failn failed"
(( failn == 0 ))
