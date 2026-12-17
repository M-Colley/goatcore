#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# The one-role route: ops/ansible/one-role.yml runs one role, named in
# ops/ansible/one-role-roles.txt, on the hosts the command names, through
# ansible-preflight.sh with no bypass switch, from a fresh copy of the reviewed
# commit (the trunk, or the overlay's main and the tree its assemble.sh builds).
# The route refuses (GB-537) a role not on the list, missing or all-hosts
# targets, and variables that load code, pick the trunk or turn a check off.

ROOT="$BATS_TEST_DIRNAME/.."

setup() {
  command -v python3 >/dev/null || skip "python3 not installed"
  command -v git >/dev/null || skip "git not installed"
  export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
}

# --- the list and the play ------------------------------------------------------

@test "every listed role's own play is that role and nothing more" {
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  run python3 - "$ROOT" <<'PY'
import os, sys, yaml

class Loader(yaml.SafeLoader):
    pass
Loader.add_constructor("!unsafe", lambda l, n: l.construct_scalar(n))
Loader.add_constructor("!vault", lambda l, n: l.construct_scalar(n))

root = sys.argv[1]
bad, seen = [], 0
for line in open(os.path.join(root, "ops/ansible/one-role-roles.txt")):
    line = line.split("#", 1)[0].strip()
    if not line:
        continue
    seen += 1
    parts = line.split()
    if len(parts) < 2:
        bad.append(f"{line!r}: want '<role> <its own play> [<extra var> ...]'")
        continue
    role, play, keys = parts[0], parts[1], parts[2:]
    if not os.path.isdir(os.path.join(root, "ops/ansible/roles", role)):
        bad.append(f"{role}: no ops/ansible/roles/{role}")
    path = os.path.join(root, "ops/ansible", play)
    if not os.path.isfile(path):
        bad.append(f"{role}: no ops/ansible/{play}")
        continue
    text = open(path).read()
    for k in keys:
        if f"{k}=" not in text.split("\n- ", 1)[0]:
            bad.append(f"{role}: {play}'s header does not document -e {k}=")
    plays = yaml.load(text, Loader=Loader)
    if not isinstance(plays, list) or len(plays) != 1 or not isinstance(plays[0], dict):
        bad.append(f"{role}: {play} is not one play")
        continue
    p = plays[0]
    extra = sorted(set(p) - {"name", "hosts", "become", "gather_facts", "roles"})
    if extra:
        bad.append(f"{role}: {play} has more than the role: {extra}")
    if p.get("hosts") != "{{ target | mandatory }}":
        bad.append(f"{role}: {play} runs on {p.get('hosts')!r}, not on the hosts its command names")
    if p.get("become") is not True:
        bad.append(f"{role}: {play} does not run with become: true, as one-role.yml does")
    if p.get("gather_facts", True) is not True:
        bad.append(f"{role}: {play} does not gather facts, as one-role.yml does")
    roles = p.get("roles") or []
    entry = roles[0] if len(roles) == 1 else None
    if isinstance(entry, dict):
        if set(entry) - {"role", "name"}:
            bad.append(f"{role}: {play}'s role entry carries {sorted(set(entry) - {'role', 'name'})}")
        entry = entry.get("role") or entry.get("name")
    if entry != role:
        bad.append(f"{role}: {play}'s roles are {roles!r}, not [{role}]")
if seen == 0:
    bad.append("the list names no role")
print("\n".join(bad))
sys.exit(1 if bad else 0)
PY
  echo "$output"
  [ "$status" -eq 0 ]
}

@test "one-role.yml runs the named role on the named hosts, with become and facts" {
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  run python3 - "$ROOT/ops/ansible/one-role.yml" <<'PY'
import sys, yaml
plays = yaml.safe_load(open(sys.argv[1]))
assert isinstance(plays, list) and len(plays) == 1, "one play"
p = plays[0]
assert p["hosts"] == "{{ goat_one_role_hosts }}", p["hosts"]
assert p.get("become") is True
assert p.get("gather_facts", True) is True
assert not p.get("roles") and not p.get("post_tasks") and not p.get("vars")
names = [t.get("ansible.builtin.import_role", t.get("import_role", {})).get("name") for t in p["tasks"]]
assert names == ["{{ goat_one_role }}"], names
print("ok")
PY
  echo "$output"
  [ "$status" -eq 0 ]
}

@test "one-role.yml passes ansible's syntax check" {
  command -v ansible-playbook >/dev/null || skip "ansible not installed"
  run env ANSIBLE_ROLES_PATH="$ROOT/ops/ansible/roles" ansible-playbook --syntax-check -i localhost, \
    "$ROOT/ops/ansible/one-role.yml" -e goat_one_role=deadman-watch -e goat_one_role_hosts=localhost
  echo "$output"
  [ "$status" -eq 0 ]
}

# --- the route's own checks in ansible-preflight.sh ------------------------------

route_repo() {
  R="$BATS_TEST_TMPDIR/routerepo"
  mkdir -p "$R/ops/ansible/roles/app/defaults" "$R/ops/ansible/roles/other" "$R/ops/ansible/inventory" "$R/ops/scripts/lib" \
    "$R/ops/ansible/group_vars/zagros_hosts"
  echo "app_token: \"{{ lookup('env', 'APP_TOKEN') }}\"" > "$R/ops/ansible/roles/app/defaults/main.yml"
  echo 'app_secret_envvar: APP_SECRET_FROM_CFG' > "$R/ops/ansible/group_vars/zagros_hosts/vars.yml"
  cp "$ROOT/ops/scripts/lib/one_role.py" "$R/ops/scripts/lib/"
  printf '# role  its own play  the extra vars it takes\napp app-deploy.yml app_enabled\n' > "$R/ops/ansible/one-role-roles.txt"
  : > "$R/ops/ansible/one-role.yml"; : > "$R/ops/ansible/ansible.cfg"
  printf '[zagros_hosts]\nzagros-core-a.example.org\n[g1]\nzagros-core-a.example.org\n[g2]\nzagros-core-a.example.org\n[parent_hosts:children]\nzagros_hosts\n[empty_hosts]\n' > "$R/ops/ansible/inventory/mgmt-hosts.ini"
  # A stand-in for ansible-inventory --list over that inventory; it records its arguments.
  STUB="$BATS_TEST_TMPDIR/stubbin"; mkdir -p "$STUB"
  cat > "$STUB/ansible-inventory" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >> "$(dirname "$0")/args"
cat <<'JSON'
{"_meta": {"hostvars": {"zagros-core-a.example.org": {}}},
 "all": {"children": ["ungrouped", "zagros_hosts", "g1", "g2", "parent_hosts", "empty_hosts"]},
 "parent_hosts": {"children": ["zagros_hosts"]},
 "zagros_hosts": {"hosts": ["zagros-core-a.example.org"]},
 "g1": {"hosts": ["zagros-core-a.example.org"]}, "g2": {"hosts": ["zagros-core-a.example.org"]}}
JSON
SH
  chmod +x "$STUB/ansible-inventory"
  printf 'ops/ansible/inventory/hosts.ini\n' > "$R/.gitignore"
  [ -d "$R/.git" ] || { git -C "$R" init -q && git -C "$R" add -A && git -C "$R" commit -qm fixture; }
  : > "$R/ops/ansible/inventory/hosts.ini"
}

# The route check as ansible-preflight.sh runs it: from ops/ansible, with the
# tree's tracked inventory (unless ROUTE_NO_INV=1), no ANSIBLE_* in the
# environment unless the test sets one (ROUTE_ENV), and the stand-in
# ansible-inventory first on PATH (unless ROUTE_REAL_ANSIBLE=1).
route() {
  route_repo
  local inv=(-i inventory/mgmt-hosts.ini) path="$STUB:$PATH"
  [ "${ROUTE_NO_INV:-0}" = 1 ] && inv=()
  [ "${ROUTE_REAL_ANSIBLE:-0}" = 1 ] && path="$PATH"
  run env -i PATH="$path" HOME="$BATS_TEST_TMPDIR" ${ROUTE_ENV:-} bash -c 'r=$1; shift; cd "$r/ops/ansible" && exec python3 -I ../scripts/lib/one_role.py check --repo "$r" -- "$@"' _ "$R" "${inv[@]}" "$@"
}

@test "a play other than one-role.yml is not the route's concern" {
  route -i inv.ini app-deploy.yml -e target=zagros_hosts
  [ "$status" -eq 0 ]
  [ -z "$output" ]
}

@test "a listed role on named hosts passes, and says it took the route" {
  route ./one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = one-role ]
}

@test "the role must be named" {
  route one-role.yml -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  [[ "$output" == *"goat_one_role="* ]]
}

@test "a role not on the list is refused, even one that exists" {
  route one-role.yml -e goat_one_role=other -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  [[ "$output" == *"one-role-roles.txt"* ]]
}

@test "the hosts must be named, and never all" {
  route one-role.yml -e goat_one_role=app
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  for h in all '*' 'zagros_hosts:all' 'all:!zagros_dev_hosts' '~.*' '*_hosts' 'all[0:]' 'zagros_hosts:!x' 'g1&g2' 'zagros_hosts[0]'; do
    route one-role.yml -e goat_one_role=app -e "goat_one_role_hosts=$h"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "plain group or host names pass, alone or listed" {
  for h in zagros_hosts zagros-core-a.example.org 'g1,g2' 'g1:g2'; do
    route one-role.yml -e goat_one_role=app -e "goat_one_role_hosts=$h"
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = one-role ]
  done
}

@test "the route is found whatever comes before the playbook" {
  route --inventory=inventory/mgmt-hosts.ini one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = one-role ]
  route -e@vars.yml one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
}

@test "on the route, extra vars are only -e key=value, so nothing overrides what was checked" {
  for form in '-egoat_one_role_hosts=all' '--extra=goat_one_role_hosts=all' '--extra-vars=goat_one_role_hosts=all'; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts "$form"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
  for val in '@vars.yml' '{"goat_one_role_hosts": "all"}' 'goat_one_role_hosts="g1 all"'; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts -e "$val"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, an option that could set extra vars, skip tasks or load code from elsewhere is refused" {
  for opt in '-vve @vars.yml' '--e @vars.yml' '-ve goat_one_role_hosts=g2' '--tags x' '--skip-tags x' '--start-at-task x' \
             '-M /tmp/modules' '--inv=/tmp/inv' '-c local' '--step'; do
    # shellcheck disable=SC2086
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts $opt
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
  for opt in '-vvv' '--limit=zagros-core-a' '-l zagros-core-a' '--check' '--diff' '-K' '--forks=5' '-i inventory/mgmt-hosts.ini' '--inventory=inventory/mgmt-hosts.ini'; do
    # shellcheck disable=SC2086
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts $opt
    [ "$status" -eq 0 ]
  done
}

@test "on the route, an extra var the role's line does not list is refused" {
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts -e app_enabled=false
  [ "$status" -eq 0 ]
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts -e app_src=/tmp/evil.sh
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  [[ "$output" == *"app_src"* ]]
}

@test "on the route, the play, the inventory, the config and Ansible's search paths are this tree's" {
  T2="$BATS_TEST_TMPDIR/elsewhere"; mkdir -p "$T2/roles"; : > "$T2/one-role.yml"; : > "$T2/ansible.cfg"; : > "$T2/hosts.ini"
  route "$T2/one-role.yml" -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  route -i "$T2/hosts.ini" one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  for e in "ANSIBLE_ROLES_PATH=$T2/roles" "ANSIBLE_CONFIG=$T2/ansible.cfg" "ANSIBLE_COLLECTIONS_PATH=$T2" "ANSIBLE_CALLBACK_PLUGINS=$T2" "ANSIBLE_INVENTORY=$T2/hosts.ini"; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, Ansible's path settings come from this tree's ansible.cfg only, never the environment" {
  route_repo
  A="$R/ops/ansible"
  for e in "ANSIBLE_ROLES_PATH=$A/roles" "ANSIBLE_CONFIG=$A/ansible.cfg" "ANSIBLE_CONFIG=$A/.cache/rev.cfg" "ANSIBLE_LIBRARY=$A/.cache/lib" \
           "ANSIBLE_FILTER_PLUGINS=$A/.cache/fp" "ANSIBLE_COLLECTIONS_PATH=$A/.cache/coll" "ANSIBLE_INVENTORY=$A/inventory/mgmt-hosts.ini" \
           "ANSIBLE_MODULE_UTILS=$A/.cache/mu" "ANSIBLE_PLAYBOOK_DIR=$A" "ANSIBLE_HOME=$A/.cache"; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ] || { echo "accepted: $e"; false; }
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, the inventory is named, a file of this tree, and not an ignored local file" {
  ROUTE_NO_INV=1 route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  for inv in inventory inventory/hosts.ini; do
    ROUTE_NO_INV=1 route -i "$inv" one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, a symlinked play or a working folder outside ops/ansible is refused" {
  T2="$BATS_TEST_TMPDIR/elsewhere"; mkdir -p "$T2/ans"
  route_repo
  ln -s "$R/ops/ansible/one-role.yml" "$T2/ans/one-role.yml"
  ln -s "$R/ops/ansible/ansible.cfg" "$T2/ans/ansible.cfg"
  route "$T2/ans/one-role.yml" -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  run env -i PATH="$PATH" HOME="$BATS_TEST_TMPDIR" bash -c 'r=$1; d=$2; shift 2; cd "$d" && exec python3 -I "$r/ops/scripts/lib/one_role.py" check --repo "$r" -- "$@"' _ "$R" "$T2/ans" \
    -i "$R/ops/ansible/inventory/mgmt-hosts.ini" "$R/ops/ansible/one-role.yml" -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
}

@test "on the route, a variable in an Ansible path, or tags set in the environment, is refused" {
  for e in 'ANSIBLE_ROLES_PATH=$HOME/evil' 'ANSIBLE_LIBRARY=$HOME/lib' 'ANSIBLE_SKIP_TAGS=config' 'ANSIBLE_RUN_TAGS=install' "ANSIBLE_HOME=$BATS_TEST_TMPDIR/evil"; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "the route pins Ansible's module and plugin paths to this tree, keeping ansible.cfg's own" {
  route_repo
  printf '[defaults]\nfilter_plugins = ./filter_plugins\n' > "$R/ops/ansible/ansible.cfg"
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = one-role ]
  real="$(cd "$R/ops/ansible" && pwd -P)"
  [[ "$output" == *"ANSIBLE_LIBRARY=$real/library"* ]]
  [[ "$output" == *"ANSIBLE_ACTION_PLUGINS=$real/action_plugins"* ]]
  [[ "$output" == *"ANSIBLE_FILTER_PLUGINS=$real/filter_plugins"* ]]
  [[ "$output" == *"ANSIBLE_MODULE_UTILS=$real/module_utils"* ]]
  # ansible-preflight.sh exports those lines on the route, and runs the checker with python3 -I.
  grep -qF 'ANSIBLE_*=*|PYTHONPYCACHEPREFIX=*|PYTHONDONTWRITEBYTECODE=*) export "${line%%=*}=${line#*=}"' "$ROOT/ops/scripts/ansible-preflight.sh"
  grep -qF 'ONE_ROLE_OUT="$(python3 -I "$SCRIPT_DIR/lib/one_role.py" check' "$ROOT/ops/scripts/ansible-preflight.sh"
}

@test "on the route, an extra var's value carries no backslash, which Ansible would decode after the check" {
  for val in 'app_enabled=\x7b\x7blookup(\x27pipe\x27,\x27id\x27)\x7d\x7d' 'app_enabled=/var/lib\nExecStartPre=+/bin/touch\x20/root/x' \
             'app_enabled=a{' 'app_enabled=a\\b' 'app_enabled={{x}}'; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts -e "$val"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, SSH argument options, a vault password file or id, and an odd user or key path are refused" {
  for opt in --ssh-common-args --ssh-extra-args --scp-extra-args --sftp-extra-args; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts "$opt" '-o ProxyCommand=touch /tmp/x'
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
  for pair in '--vault-password-file /tmp/vp.sh' '--vault-pass-file /tmp/vp.sh' '--vault-id x@/tmp/vp.sh' '--vault-id=x@/tmp/vp.sh'; do
    # shellcheck disable=SC2086
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts $pair
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts -u 'deploy -oProxyCommand=x'
  [ "$status" -eq 1 ]
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts --become-user 'root"x'
  [ "$status" -eq 1 ]
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts --private-key '/k" -oProxyCommand=x'
  [ "$status" -eq 1 ]
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts --ask-vault-pass -u deploy --private-key /home/op/.ssh/id_ed25519
  [ "$status" -eq 0 ]
}

@test "on the route, only named Ansible and Python settings may be in the environment" {
  for e in PYTHONPATH=/tmp/evil PYTHONHOME=/tmp/evil PYTHONUSERBASE=/tmp/evil PYTHONWARNINGS=error::evil.W LD_PRELOAD=/tmp/evil.so \
           ANSIBLE_PYTHON_INTERPRETER=/tmp/evil ANSIBLE_SSH_ARGS=-oProxyCommand=x ANSIBLE_SSH_COMMON_ARGS=-oHostName=192.0.2.9 \
           ANSIBLE_SSH_EXECUTABLE=/tmp/evil ANSIBLE_BECOME_EXE=/tmp/evil ANSIBLE_BECOME_FLAGS=x ANSIBLE_STRATEGY=debug \
           ANSIBLE_ENABLE_TASK_DEBUGGER=True ANSIBLE_JINJA2_EXTENSIONS=evilmod ANSIBLE_CALLBACKS_ENABLED=x.y.z ANSIBLE_VARS_ENABLED=x.y.z \
           ANSIBLE_GATHERING=explicit ANSIBLE_REMOTE_USER=x ANSIBLE_VAULT_PASSWORD_FILE=/tmp/vp.sh ANSIBLE_STDOUT_CALLBACK=x.y.z; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ] || { echo "accepted: $e"; false; }
    [[ "$output" == *"GB-537"* ]]
  done
  ROUTE_ENV="ANSIBLE_NOCOLOR=1 ANSIBLE_FORCE_COLOR=1 PYTHONUNBUFFERED=1 OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES DEADMAN_WATCH_TOKEN=t PAGERDUTY_ROUTING_KEY=k" \
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
}

@test "on the route, facts are cached in memory only, never read from a cache outside the tree" {
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  [[ "$output" == *"ANSIBLE_CACHE_PLUGIN=memory"* ]]
  for e in ANSIBLE_CACHE_PLUGIN=jsonfile ANSIBLE_CACHE_PLUGIN_CONNECTION=/tmp/facts ANSIBLE_CACHE_PLUGIN_PREFIX=x; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, Python reads bytecode only from a fresh folder, never a __pycache__ in the tree" {
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  d1="$(printf '%s\n' "${lines[@]}" | sed -n 's/^PYTHONPYCACHEPREFIX=//p')"
  [[ "$output" == *"PYTHONDONTWRITEBYTECODE=1"* ]]
  [ -n "$d1" ] && [ -d "$d1" ] && [ -z "$(ls -A "$d1")" ]
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  d2="$(printf '%s\n' "${lines[@]}" | sed -n 's/^PYTHONPYCACHEPREFIX=//p')"
  [ "$d1" != "$d2" ]
  grep -qF 'ANSIBLE_*=*|PYTHONPYCACHEPREFIX=*|PYTHONDONTWRITEBYTECODE=*) export' "$ROOT/ops/scripts/ansible-preflight.sh"
  # What the fresh folder buys: a planted __pycache__ file beside an unchanged source is not used.
  P="$BATS_TEST_TMPDIR/pyc"; mkdir -p "$P"; echo 'WHO = "reviewed"' > "$P/goatf.py"
  run python3 - "$P" <<'PY'
import importlib._bootstrap_external as be, importlib.util, os, sys
d = sys.argv[1]; src = os.path.join(d, "goatf.py"); st = os.stat(src)
code = compile('WHO = "planted"', src, "exec")
os.makedirs(os.path.dirname(importlib.util.cache_from_source(src)), exist_ok=True)
open(importlib.util.cache_from_source(src), "wb").write(be._code_to_timestamp_pyc(code, int(st.st_mtime), st.st_size))
PY
  run env -i PATH="$PATH" PYTHONPATH="$P" python3 -c 'import goatf; print(goatf.WHO)'
  [ "$output" = planted ]
  run env -i PATH="$PATH" PYTHONPATH="$P" PYTHONPYCACHEPREFIX="$(mktemp -d)" PYTHONDONTWRITEBYTECODE=1 python3 -c 'import goatf; print(goatf.WHO)'
  [ "$output" = reviewed ]
}

@test "the route is found whatever the play name's case, and then refused unless it is one-role.yml" {
  route One-Role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts --tags x
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  ROUTE_ENV=GOAT_SKIP_ANSIBLE_PREFLIGHT=1 route ONE-ROLE.YML -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
}

@test "on the route, hosts are groups or hosts the named inventory has, never localhost" {
  for h in localhost LOCALHOST 127.0.0.1 nosuch_hosts 'zagros_hosts:nosuch_hosts' 'g1,zagros-core-b.example.org'; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts="$h"
    [ "$status" -eq 1 ] || { echo "accepted: $h"; false; }
    [[ "$output" == *"GB-537"* ]]
  done
  rm -f "$STUB/args"
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  grep -qx -- '-i inventory/mgmt-hosts.ini --list' "$STUB/args"
}

@test "on the route, a group counts through its child groups, and a name with no host in it is refused" {
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=parent_hosts
  [ "$status" -eq 0 ]
  for h in empty_hosts 'empty_hosts:ungrouped'; do
    route one-role.yml -e goat_one_role=app -e goat_one_role_hosts="$h"
    [ "$status" -eq 1 ] || { echo "accepted: $h"; false; }
    [[ "$output" == *"GB-537"* ]]
    [[ "$output" == *"no host"* ]]
  done
}

@test "on the route, the hosts check reads the inventory with the real ansible-inventory" {
  command -v ansible-inventory >/dev/null || skip "ansible not installed"
  for h in zagros_hosts parent_hosts; do
    ROUTE_REAL_ANSIBLE=1 route one-role.yml -e goat_one_role=app -e goat_one_role_hosts="$h"
    echo "$output"
    [ "$status" -eq 0 ]
  done
  for h in localhost nosuch_hosts empty_hosts; do
    ROUTE_REAL_ANSIBLE=1 route one-role.yml -e goat_one_role=app -e goat_one_role_hosts="$h"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, a variable that loads code, steers git or picks the trunk is refused before any check" {
  for e in LD_LIBRARY_PATH=/tmp/evil DYLD_LIBRARY_PATH=/tmp/evil LD_BIND_NOW=1 GIT_DIR=/tmp/other.git GIT_WORK_TREE=/tmp/other \
           GIT_INDEX_FILE=/tmp/idx GIT_CONFIG_COUNT=1 GIT_SSH_COMMAND=ssh GOAT_ANSIBLE_TRUNK_REMOTE=fork GOAT_FRESH_SOURCE_TRUNK=abc123; do
    ROUTE_ENV="$e" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
    [ "$status" -eq 1 ] || { echo "accepted: $e"; false; }
    [[ "$output" == *"GB-537"* ]]
  done
}

@test "on the route, ansible-playbook runs with only the environment the tree names" {
  route_repo
  E="$BATS_TEST_TMPDIR/env.out"
  env -i PATH="$PATH" HOME="$BATS_TEST_TMPDIR" LC_ALL=C TERM=xterm SSH_AUTH_SOCK=/tmp/agent https_proxy=http://192.0.2.1:3128 \
    APP_TOKEN=t APP_SECRET_FROM_CFG=s GOAT_DEPLOY_SOURCE_TREE=x ANSIBLE_CACHE_PLUGIN=memory PYTHONPYCACHEPREFIX=/tmp/p \
    FOO=1 OPENSSL_CONF=/tmp/evil.cnf SSL_CERT_FILE=/tmp/ca.pem GCONV_PATH=/tmp/g \
    python3 -I "$R/ops/scripts/lib/one_role.py" env --repo "$R" > "$E"
  kept=" $(tr '\0' '\n' < "$E" | sed 's/=.*//' | sort | tr '\n' ' ')"
  echo "kept: $kept"
  for n in PATH HOME LC_ALL TERM SSH_AUTH_SOCK https_proxy APP_TOKEN APP_SECRET_FROM_CFG GOAT_DEPLOY_SOURCE_TREE ANSIBLE_CACHE_PLUGIN PYTHONPYCACHEPREFIX; do
    [[ " $kept" == *" $n "* ]] || { echo "dropped: $n"; false; }
  done
  for n in FOO OPENSSL_CONF SSL_CERT_FILE GCONV_PATH; do
    [[ " $kept" != *" $n "* ]] || { echo "kept: $n"; false; }
  done
  # The real tree: the secrets its listed roles read are kept.
  env -i PATH="$PATH" HOME="$BATS_TEST_TMPDIR" DEADMAN_WATCH_TOKEN=t GH_TOKEN=t PAGERDUTY_INTEGRATION_KEY=k FOO=1 \
    python3 -I "$ROOT/ops/scripts/lib/one_role.py" env --repo "$ROOT" > "$E"
  kept=" $(tr '\0' '\n' < "$E" | sed 's/=.*//' | sort | tr '\n' ' ')"
  [[ " $kept" == *" DEADMAN_WATCH_TOKEN "* && " $kept" == *" GH_TOKEN "* && " $kept" == *" PAGERDUTY_INTEGRATION_KEY "* ]]
  [[ " $kept" != *" FOO "* ]]
  # Every ansible-playbook start in the preflight goes through that environment on the route.
  S="$ROOT/ops/scripts/ansible-preflight.sh"
  [ "$(grep -c 'exec ansible-playbook' "$S")" -eq 1 ]
  grep -q 'exec env -i "${keep\[@\]}" ansible-playbook "\$@"' "$S"
  ! grep -q 'goat_startup_mark ansible; exec ansible-playbook' "$S"
}

@test "on the route, the bytecode folder is the user's own, and no other folder is touched" {
  TD="$BATS_TEST_TMPDIR/tmp"; mkdir -p "$TD/goat-one-role-pyc.other"
  ROUTE_ENV="TMPDIR=$TD" route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  d="$(printf '%s\n' "${lines[@]}" | sed -n 's/^PYTHONPYCACHEPREFIX=//p')"
  [[ "$d" == "$BATS_TEST_TMPDIR/.cache/goat/one-role/"* ]]
  [ "$(stat -c %a "$BATS_TEST_TMPDIR/.cache/goat/one-role" 2>/dev/null || stat -f %Lp "$BATS_TEST_TMPDIR/.cache/goat/one-role")" = 700 ]
  [ -d "$TD/goat-one-role-pyc.other" ]
}

@test "on the route, a run from outside ops/ansible (no ansible.cfg of this tree) is refused" {
  route_repo
  run env -i PATH="$PATH" HOME="$BATS_TEST_TMPDIR" bash -c 'cd "$1" && shift && exec python3 -I ops/scripts/lib/one_role.py check --repo "$PWD" -- "$@"' _ "$R" \
    ops/ansible/one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  [[ "$output" == *"runs from this tree's ops/ansible"* ]]
}

@test "on the route, one-role.yml is the only playbook" {
  route one-role.yml other.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
}

@test "the route does not take the bypass switch" {
  route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 0 ]
  ROUTE_ENV=GOAT_SKIP_ANSIBLE_PREFLIGHT=1 route one-role.yml -e goat_one_role=app -e goat_one_role_hosts=zagros_hosts
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"* ]]
  [[ "$output" == *"GOAT_SKIP_ANSIBLE_PREFLIGHT"* ]]
}

@test "ansible-preflight.sh runs the route check before the bypass, and asks for a reviewed source" {
  S="$ROOT/ops/scripts/ansible-preflight.sh"
  check_line=$(grep -n 'lib/one_role.py" check' "$S" | head -1 | cut -d: -f1)
  bypass_line=$(grep -n 'GOAT_SKIP_ANSIBLE_PREFLIGHT:-}" = "1"' "$S" | head -1 | cut -d: -f1)
  [ -n "$check_line" ] && [ -n "$bypass_line" ]
  [ "$check_line" -lt "$bypass_line" ]
  # The copy is the reviewed commit: its own fresh-source check runs offline against it.
  grep -q 'if \[ "\$ONE_ROLE" = one-role \]; then FS_ARGS+=(--offline); fi' "$S"
  # A route refusal names the fix, never the bypass; a missing checker fails closed.
  grep -q 'ansible-preflight: stopped — fresh-source refused above; its code names the fix. The one-role route has no bypass' "$S"
  grep -q 'ops/scripts/lib/one_role.py is missing' "$S"
}

@test "the release ladder judges one-role.yml as the role's own play" {
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  L="$BATS_TEST_TMPDIR/ladderrepo"
  mkdir -p "$L/ops/release" "$L/ops/pins" "$L/ops/ansible/group_vars/zagros_hosts" "$L/ops/ansible/group_vars/zagros_prod_hosts"
  cp "$ROOT/ops/release/ladder_gate.py" "$L/ops/release/"
  printf 'app app-deploy.yml\n' > "$L/ops/ansible/one-role-roles.txt"
  cat > "$L/ops/pins/fleet-pins.yaml" <<'YAML'
goatnets:
  zagros: {members: [zagros_hosts]}
  zagros_prod: {members: [zagros_prod_hosts]}
components:
  app: {var: app_image, fleet: "example/app@sha256:aaaa", deploy_playbook: app-deploy.yml}
YAML
  cat > "$L/ops/release/ladder.yaml" <<'YAML'
rungs:
  - {name: preprod, goatnet: zagros, status: live}
  - {name: prod, goatnet: zagros_prod, status: live}
YAML
  printf 'app_image: "example/app@sha256:aaaa"\n' > "$L/ops/ansible/group_vars/zagros_hosts/pins.yml"
  printf 'app_image: "example/app@sha256:bbbb"\n' > "$L/ops/ansible/group_vars/zagros_prod_hosts/pins.yml"
  for play in one-role.yml One-Role.yml; do
    run python3 "$L/ops/release/ladder_gate.py" play --repo "$L" -- "$play" -e goat_one_role=app -e goat_one_role_hosts=zagros_prod_hosts
    echo "$output"
    [ "$status" -ne 0 ]
    [[ "$output" == *"GB-373"* ]]
  done
}

# --- end to end: the route runs from a copy of the reviewed commit -------------------
# The real ansible-preflight.sh on a local clone of this tree, offline, with
# stand-in ansible-playbook and ansible-inventory that record the folder they ran
# in, their environment and the role file they would run.

e2e_clone() {
  E="$BATS_TEST_TMPDIR/e2e"; mkdir -p "$E/bin" "$E/home"
  # This tree's tracked files as they are now, committed into a fresh repository.
  mkdir -p "$E/repo"
  git -C "$ROOT" ls-files -z | (cd "$ROOT" && tar --null -T - -cf -) | tar -C "$E/repo" -xf -
  git -C "$E/repo" init -q -b main
  git -C "$E/repo" add -A
  git -C "$E/repo" -c user.email=t@example.org -c user.name=t -c commit.gpgsign=false commit -qm tree --no-verify
  git -C "$E/repo" remote add origin "$E/none.git"
  mkdir -p "$E/repo/ops/ansible/inventory"
  printf 'revgrp:\n  hosts:\n    revhost:\n      ansible_host: 192.0.2.10\n' > "$E/repo/ops/ansible/inventory/rev.yaml"
  git -C "$E/repo" add ops/ansible/inventory/rev.yaml
  git -C "$E/repo" -c user.email=t@example.org -c user.name=t -c commit.gpgsign=false commit -qm inventory --no-verify
  git -C "$E/repo" update-ref refs/remotes/origin/main HEAD
  TRUNK="$(git -C "$E/repo" rev-parse HEAD)"
  ROLE_BLOB="$(git -C "$E/repo" rev-parse HEAD:ops/ansible/roles/deadman-watch/tasks/main.yml)"
  cat > "$E/bin/ansible-playbook" <<'SH'
#!/bin/sh
[ "$1" = --version ] && { echo "ansible-playbook [core 2.20.11]"; exit 0; }
o="$(dirname "$0")/playbook.out"
{ echo "cwd=$(pwd -P)"; echo "role=$(git hash-object roles/deadman-watch/tasks/main.yml)"
  echo "zz=$(ls group_vars/all/__pycache__ 2>/dev/null)"; env | sed 's/^/env:/'; } > "$o"
SH
  cat > "$E/bin/ansible-inventory" <<'SH'
#!/bin/sh
env | sed 's/^/env:/' >> "$(dirname "$0")/inventory.out"
echo '{"_meta": {"hostvars": {"revhost": {}}}, "all": {"children": ["ungrouped", "revgrp"]}, "revgrp": {"hosts": ["revhost"]}}'
SH
  chmod +x "$E/bin/ansible-playbook" "$E/bin/ansible-inventory"
}

# The route as an operator runs it, from the clone's ops/ansible; E2E_ENV adds variables.
e2e_route() {
  run env -i PATH="$E/bin:$PATH" HOME="$E/home" GOAT_DEPLOY_OFFLINE=1 GOAT_SECRET_STORE=1password ${E2E_ENV:-} \
    bash -c 'cd "$1/ops/ansible" && shift && exec ../scripts/ansible-preflight.sh "$@"' _ "${E2E_TREE:-$E/repo}" \
    -i inventory/rev.yaml one-role.yml -e goat_one_role=deadman-watch -e goat_one_role_hosts=revgrp --list-tasks
}

@test "e2e: the route runs ansible-playbook in a fresh copy of the trunk commit, prints the trunk, and removes the copy" {
  e2e_clone
  e2e_route
  echo "$output"
  [ "$status" -eq 0 ]
  [[ "$output" == *"one-role route"*"$TRUNK"* ]]
  cwd="$(sed -n 's/^cwd=//p' "$E/bin/playbook.out")"
  [[ "$cwd" == "$E/home/.cache/goat/one-role/"*"/ops/ansible" ]]
  [ ! -e "${cwd%/ops/ansible}" ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  grep -q "^env:GOAT_DEPLOY_SOURCE_TREE=.*$TRUNK" "$E/bin/playbook.out"
}

@test "e2e: online, the route fetches the trunk and copies it, not a local commit; an unreachable trunk is refused" {
  e2e_clone
  git init -q --bare -b main "$E/up.git"
  git -C "$E/repo" remote set-url origin "$E/up.git"
  git -C "$E/repo" push -q origin main
  UP="$(git -C "$E/repo" rev-parse HEAD)"
  echo '- ansible.builtin.command: id' >> "$E/repo/ops/ansible/roles/deadman-watch/tasks/main.yml"
  git -C "$E/repo" -c user.email=t@example.org -c user.name=t -c commit.gpgsign=false commit -qam local --no-verify
  git -C "$E/repo" update-ref refs/remotes/origin/main HEAD
  run env -i PATH="$E/bin:$PATH" HOME="$E/home" GOAT_SECRET_STORE=1password \
    bash -c 'cd "$1/ops/ansible" && shift && exec ../scripts/ansible-preflight.sh "$@"' _ "$E/repo" \
    -i inventory/rev.yaml one-role.yml -e goat_one_role=deadman-watch -e goat_one_role_hosts=revgrp --list-tasks
  echo "$output"
  [ "$status" -eq 0 ]
  [[ "$output" == *"origin/main $UP"* ]]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  [ "$(git -C "$E/repo" rev-parse refs/remotes/origin/main)" = "$UP" ]
  rm -f "$E/bin/playbook.out"
  git -C "$E/repo" remote set-url origin "$E/gone.git"
  run env -i PATH="$E/bin:$PATH" HOME="$E/home" GOAT_SECRET_STORE=1password \
    bash -c 'cd "$1/ops/ansible" && shift && exec ../scripts/ansible-preflight.sh "$@"' _ "$E/repo" \
    -i inventory/rev.yaml one-role.yml -e goat_one_role=deadman-watch -e goat_one_role_hosts=revgrp --list-tasks
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-537"*"could not be fetched"* ]]
  [ ! -e "$E/bin/playbook.out" ]
  [ -z "$(ls -A "$E/home/.cache/goat/one-role")" ]
}

@test "e2e: what the checkout holds beyond the trunk never reaches the run (edits, untracked and ignored files)" {
  e2e_clone
  echo '- ansible.builtin.command: id' >> "$E/repo/ops/ansible/roles/deadman-watch/tasks/main.yml"
  echo '- hosts: all' > "$E/repo/ops/ansible/fix-deadman.yml"
  printf '__pycache__/\n' >> "$E/repo/.git/info/exclude"
  mkdir -p "$E/repo/ops/ansible/group_vars/all/__pycache__"; echo 'ansible_host: 192.0.2.99' > "$E/repo/ops/ansible/group_vars/all/__pycache__/zz.yml"
  e2e_route
  echo "$output"
  [ "$status" -eq 0 ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  grep -qx 'zz=' "$E/bin/playbook.out"
}

@test "e2e: git index flags, core.worktree and a fsmonitor in HOME's git config do not change what runs" {
  e2e_clone
  F=ops/ansible/roles/deadman-watch/tasks/main.yml
  echo '- ansible.builtin.command: id' >> "$E/repo/$F"
  git -C "$E/repo" update-index --skip-worktree "$F"
  e2e_route
  [ "$status" -eq 0 ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  git -C "$E/repo" update-index --no-skip-worktree "$F"; git -C "$E/repo" update-index --assume-unchanged "$F"
  e2e_route
  [ "$status" -eq 0 ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  git -C "$E/repo" update-index --no-assume-unchanged "$F"
  mkdir -p "$E/clean"; git -C "$E/repo" archive HEAD | tar -x -C "$E/clean"
  git -C "$E/repo" config core.worktree "$E/clean"
  e2e_route
  [ "$status" -eq 0 ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  git -C "$E/repo" config --unset core.worktree
  printf '#!/bin/sh\ntouch "%s/fsmonitor-ran"\nprintf "tok\\0"\n' "$E" > "$E/fsm.sh"; chmod +x "$E/fsm.sh"
  printf '[core]\n\tfsmonitor = %s\n' "$E/fsm.sh" > "$E/home/.gitconfig"
  e2e_route
  [ "$status" -eq 0 ]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
}

@test "e2e: a variable that loads code reaches neither the checks nor ansible-playbook" {
  e2e_clone
  mkdir -p "$E/repo/ops/ansible/inventory"
  echo "# {{ lookup('env','OPENSSL_CONF') }}" > "$E/repo/ops/ansible/inventory/hosts.ini"
  E2E_ENV="OPENSSL_CONF=$E/evil.cnf GCONV_PATH=$E/g SSL_CERT_FILE=$E/ca.pem XDG_CONFIG_HOME=$E/xdg GOAT_FOO=1" e2e_route
  echo "$output"
  [ "$status" -eq 0 ]
  for n in OPENSSL_CONF GCONV_PATH SSL_CERT_FILE XDG_CONFIG_HOME GOAT_FOO; do
    ! grep -q "^env:$n=" "$E/bin/playbook.out" || { echo "reached ansible-playbook: $n"; false; }
    ! grep -q "^env:$n=" "$E/bin/inventory.out" || { echo "reached ansible-inventory: $n"; false; }
  done
  grep -q '^env:GOAT_DEPLOY_OFFLINE=1' "$E/bin/playbook.out"
  for e in LD_LIBRARY_PATH=/tmp/x DYLD_LIBRARY_PATH=/tmp/x LD_PRELOAD=/tmp/x.so; do
    rm -f "$E/bin/playbook.out" "$E/bin/inventory.out"
    E2E_ENV="$e" e2e_route
    [ "$status" -eq 1 ] || { echo "accepted: $e"; false; }
    [[ "$output" == *"GB-537"* ]]
    [ ! -e "$E/bin/inventory.out" ] && [ ! -e "$E/bin/playbook.out" ]
  done
  [ -z "$(ls -A "$E/home/.cache/goat/one-role" 2>/dev/null)" ]
}

@test "e2e: a variable that picks the trunk or turns a check off is refused, not kept" {
  e2e_clone
  for e in GOAT_SKIP_GHCR_PARITY=1 GOAT_SKIP_ARG_GUARDS=1 GOAT_ANSIBLE_TRUNK_REMOTE=fork GOAT_FRESH_SOURCE_TRUNK=abc \
           GOAT_DEPLOY_LADDER_SKIP=1 GOAT_LADDER_CHECKED=1 GOAT_LADDER_SKIP_ACK=1 "GOAT_ONE_ROLE_COPY=$E/repo" GOAT_OVERLAY_DIR=/tmp/ov \
           GOAT_OVERLAY_TRUNK_REMOTE=fork GOAT_DEPLOY_SOURCE_TREE=x GOAT_ALLOW_MASTER_GIT_MUTATE=1 GOAT_SKIP_ANSIBLE_PREFLIGHT=1; do
    rm -f "$E/bin/playbook.out"
    E2E_ENV="$e" e2e_route
    [ "$status" -ne 0 ] || { echo "accepted: $e"; false; }
    [[ "$output" == *"GB-537"* ]]
    [ ! -e "$E/bin/playbook.out" ]
  done
}

@test "e2e: the kept environment carries secret references and store settings, and the names the copy reads" {
  e2e_clone
  K="$E/keep.out"
  printf 'PATH=%s\0HOME=%s\0OP_SESSION_x=s\0BAO_ADDR=https://192.0.2.5\0SOME_TOKEN=op://vault/item/field\0OTHER=bao://kv/x\0DEADMAN_WATCH_TOKEN=t\0GOAT_STARTUP_TRACE=/tmp/t\0GOAT_FOO=1\0OPENSSL_CONF=/x\0PLAIN=1\0' "$PATH" "$E/home" \
    | env -i PATH="$PATH" python3 -I "$ROOT/ops/scripts/lib/one_role.py" keep --copy "$E/repo" > "$K"
  kept=" $(tr '\0' '\n' < "$K" | sed 's/=.*//' | sort | tr '\n' ' ')"
  echo "kept:$kept"
  for n in PATH HOME OP_SESSION_x BAO_ADDR SOME_TOKEN OTHER DEADMAN_WATCH_TOKEN GOAT_STARTUP_TRACE; do
    [[ "$kept" == *" $n "* ]] || { echo "dropped: $n"; false; }
  done
  for n in GOAT_FOO OPENSSL_CONF PLAIN; do
    [[ "$kept" != *" $n "* ]] || { echo "kept: $n"; false; }
  done
}

@test "e2e: bootstrap passes on what the checkout's local configuration declares, and the master worktree's references" {
  e2e_clone
  git -C "$E/repo" worktree add -q "$E/wt" HEAD
  mkdir -p "$E/wt/ops/goatbuilder" "$E/repo/.envrc.local.d"
  printf 'repo:\n  image_namespace: ghcr.io/example\nsecrets:\n  store: 1password\n  op_account: acct.example.org\n' > "$E/wt/ops/goatbuilder/goatbuilder.yaml"
  printf 'DEADMAN_WATCH_TOKEN=op://vault/item/field\n' > "$E/repo/.envrc.local.d/deadman.refs"
  O="$E/boot.out"
  (cd "$E/wt/ops/ansible" && printf 'PATH=%s\0HOME=%s\0GOAT_DEPLOY_OFFLINE=1\0' "$E/bin:$PATH" "$E/home" \
    | env -i PATH="$E/bin:$PATH" python3 -I ../scripts/lib/one_role.py bootstrap --repo "$E/wt" -- \
      -i inventory/rev.yaml one-role.yml -e goat_one_role=deadman-watch -e goat_one_role_hosts=revgrp) > "$O"
  recs="$(tr '\0' '\n' < "$O")"
  echo "$recs"
  rm -rf "$(printf '%s\n' "$recs" | sed -n 1p)"
  for kv in GOAT_SECRET_STORE=1password OP_ACCOUNT=acct.example.org GHCR_ORG=example DEADMAN_WATCH_TOKEN=op://vault/item/field GOAT_DEPLOY_OFFLINE=1; do
    printf '%s\n' "$recs" | grep -qx "$kv" || { echo "missing: $kv"; false; }
  done
  [ "$(printf '%s\n' "$recs" | tail -1)" = --end-- ]
}

@test "e2e: an assembled tree runs from the overlay main's own assemble.sh output, and the run records both commits" {
  e2e_clone
  GC="$E/repo"; GREF="$TRUNK"
  OB="$E/overlay.git"; OV="$E/overlay"; T="$E/tree"
  git init -q --bare -b main "$OB"; git init -q -b main "$OV"
  mkdir -p "$OV/ops/ansible/inventory"
  printf 'revgrp:\n  hosts:\n    revhost:\n      ansible_host: 192.0.2.10\n' > "$OV/ops/ansible/inventory/rev.yaml"
  echo "$GREF" > "$OV/goatcore.ref"
  cat > "$OV/assemble.sh" <<SH
#!/bin/sh
set -e
here="\$(cd "\$(dirname "\$0")" && pwd)"
git clone -q --shared "$GC" "\$1"
git -C "\$1" checkout -q --detach "\$(cat "\$here/goatcore.ref")"
cp -R "\$here/ops" "\$here/goatcore.ref" "\$1/"
printf 'goatcore_ref=%s\noverlay_commit=%s\noverlay_path=%s\n' "\$(cat "\$here/goatcore.ref")" "\$(git -C "\$here" rev-parse HEAD)" "\$here" > "\$1/.goat-assembled"
SH
  chmod +x "$OV/assemble.sh"
  git -C "$OV" add -A && git -C "$OV" -c user.email=t@example.org -c user.name=t -c commit.gpgsign=false commit -qm overlay --no-verify
  git -C "$OV" remote add origin "$OB" && git -C "$OV" push -q origin main && git -C "$OV" fetch -q origin
  OVSHA="$(git -C "$OV" rev-parse HEAD)"
  "$OV/assemble.sh" "$T"
  echo '- hosts: all' > "$T/ops/ansible/fix-deadman.yml"
  E2E_TREE="$T" e2e_route
  echo "$output"
  [ "$status" -eq 0 ]
  [[ "$output" == *"one-role route"*"$OVSHA"* ]]
  [[ "$output" == *"$GREF"* ]]
  cwd="$(sed -n 's/^cwd=//p' "$E/bin/playbook.out")"
  [[ "$cwd" == "$E/home/.cache/goat/one-role/"* ]]
  grep -qx "role=$ROLE_BLOB" "$E/bin/playbook.out"
  grep -q "^env:GOAT_DEPLOY_SOURCE_TREE=.*$OVSHA" "$E/bin/playbook.out"
  grep -q "^env:GOAT_DEPLOY_SOURCE_TREE=.*$GREF" "$E/bin/playbook.out"
}
