#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The role's env file names the portal registry where goat-zenoh-portal-store's
# defaults put it (ADR 1296): admin_stores_shared_database false, the
# portal_registry database and schema public; true, goat_admin and schema
# portal_registry. Renders templates/spock-drift-watch.env.j2 on localhost
# after the same include tasks/main.yml makes, with the role's defaults. Needs
# ansible-playbook.
set -u
cd "$(dirname "$0")" || exit 1
export ANSIBLE_ROLES_PATH="$PWD/../.." ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cat > "$work/play.yml" <<'YML'
- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    site_id: zagros  # drift-watch's own site label
  tasks:
    - ansible.builtin.include_role:
        name: goat-zenoh-portal-store
        tasks_from: location.yml
        public: true
    - ansible.builtin.include_vars:
        file: "{{ role_dir }}/defaults/main.yml"
    - ansible.builtin.template:
        src: "{{ role_dir }}/templates/spock-drift-watch.env.j2"
        dest: "{{ out }}"
        mode: "0600"
YML
fail=0
check() { # check <flag> <want db> <want schema>
  local out="$work/env-$1"
  if ! ansible-playbook -i localhost, "$work/play.yml" -e "admin_stores_shared_database=$1" -e "out=$out" -e "role_dir=$PWD/.." \
       > "$work/log-$1" 2>&1; then
    echo "  FAIL flag $1: the render failed"; sed -n '1,80p' "$work/log-$1"; fail=1; return
  fi
  if grep -qx "SPOCK_DRIFT_APPLY_DB=$2" "$out" && grep -qx "SPOCK_DRIFT_APPLY_SCHEMA=$3" "$out"; then
    echo "  ok   flag $1: SPOCK_DRIFT_APPLY_DB=$2, SPOCK_DRIFT_APPLY_SCHEMA=$3"
  else
    echo "  FAIL flag $1: $(grep APPLY "$out")"; fail=1
  fi
}
check false portal_registry public
check true goat_admin portal_registry

# The role's defaults alone, without goat-zenoh-portal-store's include (a
# static render, as render-diff makes): the same answers, not an undefined
# variable.
sed '/include_role:/,/public: true/d' "$work/play.yml" > "$work/play-static.yml"
check_static() { # check_static <flag> <want db> <want schema>
  local out="$work/static-$1"
  if ! ansible-playbook -i localhost, "$work/play-static.yml" -e "admin_stores_shared_database=$1" -e "out=$out" -e "role_dir=$PWD/.." \
       > "$work/slog-$1" 2>&1; then
    echo "  FAIL static, flag $1: the render failed"; grep -m3 -i "undefined\|error" "$work/slog-$1"; fail=1; return
  fi
  if grep -qx "SPOCK_DRIFT_APPLY_DB=$2" "$out" && grep -qx "SPOCK_DRIFT_APPLY_SCHEMA=$3" "$out"; then
    echo "  ok   static, flag $1: SPOCK_DRIFT_APPLY_DB=$2, SPOCK_DRIFT_APPLY_SCHEMA=$3"
  else
    echo "  FAIL static, flag $1: $(grep APPLY "$out")"; fail=1
  fi
}
check_static false portal_registry public
check_static true goat_admin portal_registry
exit "$fail"
