#!/usr/bin/env bash
# goat-auditd: the deploy play parses, and the rule set renders per architecture
# with no syscall name the architecture lacks (render.yml).
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[goat-auditd/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[goat-auditd/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../goat-auditd-deploy.yml -e target=localhost --syntax-check
echo "[goat-auditd/syntax-check] render the rule set for x86_64 and aarch64"
ansible-playbook -i 'localhost,' -c local render.yml
