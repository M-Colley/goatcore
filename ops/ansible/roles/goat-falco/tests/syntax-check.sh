#!/usr/bin/env bash
# goat-falco: the deploy play parses, the configuration and rules render
# (every rule detect-only and naming goat-edr's Falco fields), and a host with
# no readable BTF is skipped with its metric.
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[goat-falco/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[goat-falco/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../goat-falco-deploy.yml -e target=localhost --syntax-check
echo "[goat-falco/syntax-check] render the configuration and rules"
ansible-playbook -i 'localhost,' -c local render.yml
echo "[goat-falco/syntax-check] a no-BTF host is skipped"
ANSIBLE_ROLES_PATH=../.. ansible-playbook -i 'localhost,' -c local skip.yml -e goat_host_detection_tier=no-btf
