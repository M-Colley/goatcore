#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The role's env file names the portal registry where goat-zenoh-portal-store's
# defaults put it (ADR 1296): admin_stores_shared_database false, the
# portal_registry database and schema public; true, goat_admin and schema
# portal_registry; and no registry where the portal is not on Postgres.
# Renders templates/spock-hub-directives.env.j2 on localhost after the same
# include tasks/main.yml makes, with the role's defaults. Needs ansible-playbook.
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
    site_id: zagros
    goatnet_hub_site: zagros_a
    spock_hub_directives_site: zagros_b
  tasks:
    - ansible.builtin.include_role:
        name: goat-zenoh-portal-store
        tasks_from: location.yml
        public: true
    - ansible.builtin.include_vars:
        file: "{{ role_dir }}/defaults/main.yml"
    - ansible.builtin.template:
        src: "{{ role_dir }}/templates/spock-hub-directives.env.j2"
        dest: "{{ out }}"
        mode: "0600"
YML
fail=0
check() { # check <name> <portal_store> <flag> <want db> <want schema>
  local out="$work/env-$1"
  if ! ansible-playbook -i localhost, "$work/play.yml" -e "portal_store=$2" -e "admin_stores_shared_database=$3" \
       -e "out=$out" -e "role_dir=$PWD/.." > "$work/log-$1" 2>&1; then
    echo "  FAIL $1: the render failed"; sed -n '1,80p' "$work/log-$1"; fail=1; return
  fi
  if grep -qx "HUB_DIRECTIVES_PORTAL_DB=$4" "$out" && grep -qx "HUB_DIRECTIVES_PORTAL_SCHEMA=$5" "$out"; then
    echo "  ok   $1: HUB_DIRECTIVES_PORTAL_DB=$4, HUB_DIRECTIVES_PORTAL_SCHEMA=$5"
  else
    echo "  FAIL $1: $(grep PORTAL "$out")"; fail=1
  fi
}
check flag-false postgres false portal_registry public
check flag-true  postgres true  goat_admin portal_registry
check sqlite     sqlite   false "''" public
exit "$fail"
