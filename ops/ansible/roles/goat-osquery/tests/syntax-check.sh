#!/usr/bin/env bash
# goat-osquery: the deploy play parses, the flags, configuration and both
# packs render, and the pack follows the measured tier.
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[goat-osquery/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[goat-osquery/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../goat-osquery-deploy.yml -e target=localhost --syntax-check
echo "[goat-osquery/syntax-check] render the flags, configuration and packs"
ansible-playbook -i 'localhost,' -c local render.yml
echo "[goat-osquery/syntax-check] the pack follows the tier"
for t in ebpf no-btf; do ansible-playbook -i 'localhost,' -c local tier.yml -e goat_host_detection_tier=$t; done
