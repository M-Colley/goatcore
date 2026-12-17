#!/usr/bin/env bash
# test-rollback-coverage.sh — check-rollback-coverage.sh sees a role that brings
# a compose service up with its command given as a YAML list, and fails it
# when the role drops the rollback-ledger dependency; and the per-host report,
# ops/scripts/rollback-coverage.sh, refuses to report on a host it cannot read.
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
mkdir -p "$W/tree/ops/ansible/roles/listform/tasks" "$W/tree/ops/ansible/roles/listform/meta"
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

# The per-host report, run from the fixture tree with a stand-in ssh on PATH that
# prints $SSH_OUT and exits $SSH_RC.
mkdir -p "$W/bin" "$W/tree/ops/scripts"
cp "$HERE/../scripts/rollback-coverage.sh" "$W/tree/ops/scripts/"
cat > "$W/bin/ssh" <<'SH'
#!/usr/bin/env bash
[ -z "$SSH_OUT" ] || printf '%s\n' "$SSH_OUT"
[ "$SSH_RC" -eq 0 ] || echo "stand-in ssh: read failed" >&2
exit "$SSH_RC"
SH
chmod +x "$W/bin/ssh"
report() { # <ssh exit status> <ssh output> [host]; sets rc
  rc=0
  SSH_RC="$1" SSH_OUT="$2" PATH="$W/bin:$PATH" \
    bash "$W/tree/ops/scripts/rollback-coverage.sh" zagros "${3:-192.0.2.10}" > "$W/out" 2>&1 || rc=$?
}

# 255: ssh could not connect. 2: ssh connected and ls could not read the directory.
for s in 255 2; do
  report "$s" ""
  if [ "$rc" -ne 0 ] && grep -q '^UNKNOWN: host ledger unreadable' "$W/out" && ! grep -q 'deployed-but-unwired' "$W/out"; then
    ok "a host read that fails with $s is UNKNOWN and non-zero, with no gap reported"; else bad "a host read that fails with $s is UNKNOWN and non-zero, with no gap reported (rc=$rc)"; fi
done

report 0 ""
if [ "$rc" -eq 0 ] && grep -q '^host ledger read: ' "$W/out" && grep -q ' 0 deployed-but-unwired' "$W/out"; then
  ok "a host read that succeeds and lists nothing reports a gap of zero"; else bad "a host read that succeeds and lists nothing reports a gap of zero (rc=$rc)"; fi

report 0 listform
if [ "$rc" -eq 0 ] && grep -q ' 1 deployed-but-unwired' "$W/out" && grep -qx '  listform' "$W/out"; then
  ok "a role deployed on the host without a hosts entry is the gap, named"; else bad "a role deployed on the host without a hosts entry is the gap, named (rc=$rc)"; fi

# The hosts entry is 192.0.2.10. 192.0.2.1 is only the start of it, and
# 192.0.2.77 is only in a comment.
cat > "$W/tree/ops/ansible/roles/listform/deploy-history.yml" <<'YAML'
hosts:
  - host: 192.0.2.10  # first box; 192.0.2.77 is its spare
    site: zagros
YAML
report 0 listform
if [ "$rc" -eq 0 ] && grep -q ' 1 targetable; 0 deployed-but-unwired' "$W/out"; then
  ok "a role with a hosts entry for this host is wired"; else bad "a role with a hosts entry for this host is wired (rc=$rc)"; fi
for h in 192.0.2.1 192.0.2.77; do
  report 0 listform "$h"
  if [ "$rc" -eq 0 ] && grep -q ' 1 deployed-but-unwired' "$W/out" && grep -qx '  listform' "$W/out"; then
    ok "a hosts entry for 192.0.2.10 does not wire $h"; else bad "a hosts entry for 192.0.2.10 does not wire $h (rc=$rc)"; fi
done

echo "rollback-coverage: $pass passed, $failn failed"
(( failn == 0 ))
