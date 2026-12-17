#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1 && python3 -c 'import pytest' >/dev/null 2>&1; then
  echo "[pkg-minimize/syntax-check] plan tests"
  python3 -m pytest -q test_plan.py
fi
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[pkg-minimize/syntax-check] SKIP (ansible-playbook not on PATH)"
  exit 0
fi
echo "[pkg-minimize/syntax-check] ansible-playbook --syntax-check"
ansible-playbook -i 'localhost,' -c local ../../../pkg-minimize.yml -e target=localhost --syntax-check
echo "[pkg-minimize/syntax-check] PASS"
