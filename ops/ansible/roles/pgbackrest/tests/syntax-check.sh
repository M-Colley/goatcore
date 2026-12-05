#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[pgbackrest/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[pgbackrest/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local playbook.yml --syntax-check
# The governor's tasks live in their own file, played by the role and alone by
# wal-retention-governor-deploy.yml: both must still list them.
ansible-playbook -i 'localhost,' -c local ../../../wal-retention-governor-deploy.yml -e target=localhost --syntax-check
for play in playbook.yml ../../../wal-retention-governor-deploy.yml; do
  n="$(ANSIBLE_ROLES_PATH=../.. ansible-playbook -i 'localhost,' -c local "$play" -e target=localhost --list-tasks 2>/dev/null \
        | grep -c -E '(Install wal-retention-governor|Enable and start wal-retention-governor.timer)[[:space:]]+TAGS' || true)"
  if [ "$n" != 2 ]; then
    echo "[pgbackrest/syntax-check] FAIL: $play does not list the governor's install and timer tasks ($n of 2)" >&2
    exit 1
  fi
done
echo "[pgbackrest/syntax-check] PASS"
