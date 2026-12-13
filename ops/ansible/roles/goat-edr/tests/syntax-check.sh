#!/usr/bin/env bash
# goat-edr: the deploy play parses, and the configuration, unit and logrotate
# file render from fixture sensor declarations (render.yml).
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[goat-edr/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[goat-edr/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../goat-edr-deploy.yml -e target=localhost --syntax-check
echo "[goat-edr/syntax-check] render the configuration, unit and logrotate file"
ansible-playbook -i 'localhost,' -c local render.yml
