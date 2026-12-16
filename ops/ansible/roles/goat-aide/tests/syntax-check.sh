#!/usr/bin/env bash
# goat-aide: the host-security-services play parses, and the role's checks pass.
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[goat-aide/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[goat-aide/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../host-security-services.yml -e target=localhost --syntax-check
echo "[goat-aide/syntax-check] render"
ansible-playbook -i 'localhost,' -c local render.yml
