#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# A run with no NetBird API token leaves no token file, so the next netbird_push
# directive is refused with GB-575 (README, ops/errors/catalog.d/GB-575.yaml).
# Takes the token-file tasks from tasks/main.yml by name and runs them on
# localhost against a file in a temporary directory: once with a token (the file
# is written), then with none (the file must be gone). Needs ansible-playbook.
set -u
cd "$(dirname "$0")" || exit 1
export ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The role's tasks that name the token file, in a file of their own. Only
# owner and group are dropped, because the test does not run as root.
python3 - ../tasks/main.yml "$work/token-tasks.yml" <<'PY' || exit 1
import sys, yaml
tasks = yaml.safe_load(open(sys.argv[1]))
picked = [t for t in tasks if "spock_hub_directives_netbird_token_file" in yaml.safe_dump(t)]
if not picked:
    sys.exit("  FAIL no task in tasks/main.yml names spock_hub_directives_netbird_token_file")
for t in picked:
    for v in t.values():
        if isinstance(v, dict):
            v.pop("owner", None); v.pop("group", None)
yaml.safe_dump(picked, open(sys.argv[2], "w"), sort_keys=False)
print("  tasks taken: " + "; ".join(t["name"] for t in picked))
PY

cat > "$work/play.yml" <<'YML'
- hosts: localhost
  connection: local
  gather_facts: false
  tasks:
    - ansible.builtin.include_tasks: token-tasks.yml
YML

tokfile="$work/netbird-token"
run() { # run <name> <token>
  if ! ansible-playbook -i localhost, "$work/play.yml" -e ansible_become=false \
       -e "spock_hub_directives_netbird_token_file=$tokfile" \
       -e "spock_hub_directives_netbird_token=$2" > "$work/log-$1" 2>&1; then
    echo "  FAIL $1: the run failed"; sed -n '1,80p' "$work/log-$1"; exit 1
  fi
}

fail=0
run with-token example-token
if [[ -f "$tokfile" ]]; then
  echo "  ok   with a token: the token file is written"
else
  echo "  FAIL with a token: no token file"; fail=1
fi
run without-token ""
if [[ -e "$tokfile" ]]; then
  echo "  FAIL rerun with no token: the token file from the first run is still there"; fail=1
else
  echo "  ok   rerun with no token: the token file is gone"
fi
exit "$fail"
