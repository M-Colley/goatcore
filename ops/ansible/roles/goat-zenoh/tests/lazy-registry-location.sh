#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The lazy-storage pre-flight reads the portal registry where
# goat-zenoh-portal-store's defaults put it (ADR 1296):
# admin_stores_shared_database false, the portal_registry database with the
# session's default path (the command as before); true, goat_admin with
# search_path portal_registry. The task's own script (tasks/main.yml,
# "read the live slot set") is rendered by ansible-playbook with the role's
# defaults after the same include the role makes, then run against a stand-in
# docker that records its argv and answers two slot ids. Localhost only.
set -u
cd "$(dirname "$0")" || exit 1
export ANSIBLE_ROLES_PATH="$PWD/../.." ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
# The task's script, as written in the role.
python3 - "$PWD/../tasks/main.yml" "$work/preflight.py.j2" <<'PY'
import sys, yaml
tasks = yaml.safe_load(open(sys.argv[1]))
t = [t for t in tasks if t.get("name") == "Pre-flight | lazy storage — read the live slot set from the portal registry"]
assert len(t) == 1, "the pre-flight task is not in tasks/main.yml"
argv = t[0]["ansible.builtin.command"]["argv"]
assert argv[:2] == ["python3", "-c"], argv[:2]
open(sys.argv[2], "w").write(argv[2])
PY
cat > "$work/play.yml" <<'YML'
- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    portal_store: postgres
  tasks:
    - ansible.builtin.include_role:
        name: goat-zenoh-portal-store
        tasks_from: location.yml
        public: true
    - ansible.builtin.include_vars:
        file: "{{ role_dir }}/defaults/main.yml"
    - ansible.builtin.template:
        src: "{{ src }}"
        dest: "{{ out }}"
        mode: "0600"
YML
mkdir "$work/bin"
cat > "$work/bin/docker" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$FAKE_LOG"
cat > /dev/null
printf 'slot-b\nslot-a\n'
SH
chmod +x "$work/bin/docker"
check() { # check <flag> <want db> <want PGOPTIONS>
  local py="$work/preflight-$1.py"
  if ! ansible-playbook -i localhost, "$work/play.yml" -e "admin_stores_shared_database=$1" \
       -e "src=$work/preflight.py.j2" -e "out=$py" -e "role_dir=$PWD/.." > "$work/log-$1" 2>&1; then
    echo "  FAIL flag $1: the render failed"; sed -n '1,60p' "$work/log-$1"; fail=1; return
  fi
  local got
  got=$(PATH="$work/bin:$PATH" FAKE_LOG="$work/argv-$1" python3 "$py" 2>&1)
  if [[ "$got" == $'slot-a\nslot-b' ]] \
     && grep -qx -- "$2" <(sed -n '/^-d$/{n;p;}' "$work/argv-$1") \
     && grep -qx -- "$3" "$work/argv-$1"; then
    echo "  ok   flag $1: -d $2, $3"
  else
    echo "  FAIL flag $1: output '$got'; argv:"; sed 's/^/       /' "$work/argv-$1"; fail=1
  fi
}
check false portal_registry "PGOPTIONS=-c default_transaction_read_only=on"
check true goat_admin "PGOPTIONS=-c default_transaction_read_only=on -c search_path=portal_registry"
exit "$fail"
