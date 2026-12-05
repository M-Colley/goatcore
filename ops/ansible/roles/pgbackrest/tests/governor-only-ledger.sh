#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# wal-retention-governor-deploy.yml installs the governor and none of the
# pgbackrest configuration, so it writes no pgbackrest rollback-ledger row.
# Runs the play on this machine with no privilege: the governor switched off
# (so nothing is installed and no unit touched), the ledger under a temporary
# directory. A control run of the same play with pgbackrest_governor_only false
# must write a row, so the test can see one.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ANS="$(cd "$HERE/../../.." && pwd)"
AP="${ANSIBLE_PLAYBOOK:-ansible-playbook}"
command -v "$AP" >/dev/null 2>&1 || { echo "[governor-only-ledger] FAIL: ansible-playbook not on PATH"; exit 1; }
PY="$(head -n 1 "$(command -v "$AP")" | sed -E 's/^#! *//; s/ .*//')"
[[ -x "$PY" ]] || PY="$(command -v python3)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
cat > "$W/inventory.ini" <<EOF
[zagros_hosts]
zagros-core-a ansible_connection=local
[zagros_hosts:vars]
ansible_python_interpreter=$PY
ansible_become=false
pgbackrest_stanza=zagros-netbird
wal_retention_governor_enabled=false
rollback_ledger_dir=$W/ledger
rollback_ledger_owner=$(id -un)
rollback_ledger_group=$(id -gn)
consistency_stamp_enabled=false
EOF
play() { ANSIBLE_ROLES_PATH="$ANS/roles" ANSIBLE_NOCOLOR=1 "$AP" -i "$W/inventory.ini" "$ANS/wal-retention-governor-deploy.yml" -e target=zagros_hosts "$@" > "$W/play.log" 2>&1; }
fails=0
if play && [[ ! -e "$W/ledger/deploy-history.jsonl" ]]; then
  echo "ok   a governor-only run writes no pgbackrest ledger row"
else
  echo "FAIL a governor-only run wrote a ledger row, or failed"; tail -15 "$W/play.log"; fails=$((fails+1))
fi
rm -rf "$W/ledger"
if play -e pgbackrest_governor_only=false && grep -q '"component": *"pgbackrest"' "$W/ledger/deploy-history.jsonl" 2>/dev/null; then
  echo "ok   control: with the flag off the same run writes the pgbackrest row"
else
  echo "FAIL control: no pgbackrest row with the flag off, so the first case proves nothing"; tail -15 "$W/play.log"; fails=$((fails+1))
fi
[[ "$fails" == 0 ]] && echo "[governor-only-ledger] PASS" || { echo "[governor-only-ledger] FAIL ($fails)"; exit 1; }
