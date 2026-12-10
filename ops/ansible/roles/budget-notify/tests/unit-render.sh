#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The notifier's unit reads the portal registry where goat-zenoh-portal-store's
# defaults put it (ADR 1296): admin_stores_shared_database false, the
# portal_registry database and no --pg-schema, the unit exactly as BASE
# (default origin/main) renders it; true, goat_admin with --pg-schema
# portal_registry. Renders templates/budget-notify.service.j2 on localhost after
# the same include tasks/main.yml makes, with the role's defaults. Needs
# ansible-playbook.
set -u
cd "$(dirname "$0")" || exit 1
REPO="$(cd ../../../../.. && pwd)"
BASE="${BASE:-origin/main}"
export ANSIBLE_ROLES_PATH="$PWD/../.." ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
mkdir -p "$work/base/defaults" "$work/base/templates"
if ! { git -C "$REPO" show "$BASE:ops/ansible/roles/budget-notify/defaults/main.yml" > "$work/base/defaults/main.yml" \
       && git -C "$REPO" show "$BASE:ops/ansible/roles/budget-notify/templates/budget-notify.service.j2" > "$work/base/templates/budget-notify.service.j2"; }; then
  echo "  SETUP cannot read the role at $BASE"; exit 2
fi
cat > "$work/play.yml" <<'YML'
- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    portal_store: postgres
    fabric_crawler_json_out_host_path: /var/lib/fabric-crawler/bands.json
    site_id: zagros
    site_dns_zone: example.net
  tasks:
    - ansible.builtin.include_role:
        name: goat-zenoh-portal-store
        tasks_from: location.yml
        public: true
      when: include_location | bool
    - ansible.builtin.include_vars:
        file: "{{ role_dir }}/defaults/main.yml"
    - ansible.builtin.template:
        src: "{{ role_dir }}/templates/budget-notify.service.j2"
        dest: "{{ out }}"
        mode: "0600"
YML
render() { # render <name> <role dir> <include the store location: true|false> [-e ...]
  ansible-playbook -i localhost, "$work/play.yml" -e "role_dir=$2" -e "include_location=$3" -e "out=$work/$1.service" \
    "${@:4}" > "$work/$1.log" 2>&1 || { echo "  FAIL $1: the render failed"; sed -n '1,60p' "$work/$1.log"; fail=1; }
}
# The base renders with the store's location too: a base after the change that made the
# unit read it (portal_db_container and the rest) needs it, and one before ignores it.
render base "$work/base" true
render old "$PWD/.." true -e admin_stores_shared_database=false
render shared "$PWD/.." true -e admin_stores_shared_database=true
if cmp -s "$work/base.service" "$work/old.service"; then
  echo "  ok   flag false: the unit is the one $BASE renders"
else
  echo "  FAIL flag false: the unit differs from $BASE's"; diff "$work/base.service" "$work/old.service"; fail=1
fi
if grep -q -- '--pg-db portal_registry \\$' "$work/old.service" && ! grep -q -- '--pg-schema' "$work/old.service"; then
  echo "  ok   flag false: --pg-db portal_registry, no --pg-schema"
else
  echo "  FAIL flag false: $(grep -- '--pg-' "$work/old.service")"; fail=1
fi
if grep -q -- '--pg-db goat_admin \\$' "$work/shared.service" && grep -q -- '--pg-schema portal_registry \\$' "$work/shared.service"; then
  echo "  ok   flag true: --pg-db goat_admin --pg-schema portal_registry"
else
  echo "  FAIL flag true: $(grep -- '--pg-' "$work/shared.service")"; fail=1
fi
exit "$fail"
