#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# check-compose-security-profile.sh — every service in a compose file or role
# compose template names a container service profile
# (docs/design/container-service-profiles.md).
#
# WHY: a profile takes away what a service does not use (capabilities,
# privilege gain, a writable root filesystem, an unbounded process count). A
# profile that some services carry and others quietly do not is not a
# baseline. This check makes every service either carry one or be listed as
# not converted yet.
#
# WHAT A SERVICE MUST HAVE:
#   - In a Jinja template (*.j2, or any file holding Jinja): both filters called with the same service
#     name, `'<svc>' | container_service_profile` and
#     `'<svc>' | container_service_profile_pids(<prefix>_service_profile_pids_limit)`.
#     The role's defaults/main.yml sets `<prefix>_service_profile: false` and
#     has `<svc>` in `<prefix>_service_profile_pids_limit`.
#   - In a plain compose file: the settings written out, cap_drop ALL,
#     security_opt no-new-privileges:true, read_only: true, tmpfs /tmp, and
#     `pids:` under deploy.resources.limits.
#   A service-level `pids_limit:` is refused everywhere: Compose rejects it
#   beside deploy.resources.limits, so the limit lives in one place.
#
# NOT CONVERTED YET: files listed in ops/ci/compose-security-profile.allow, one
# path per line. A file leaves the list when its services are converted: the
# check fails while a converted or missing file is still listed. The check does
# not refuse a line added to the list (it has no base to compare with); an added
# line shows in review. Test fixtures (tests/, testdata/) are not deployed and
# are skipped.
#
# Usage: check-compose-security-profile.sh [--self-test]
#   CHECK_ROOT overrides the tree scanned (default: the repository root).
set -euo pipefail

scan() {
  python3 - "$1" <<'PY'
import os, re, sys

root = sys.argv[1]
ALLOW = 'ops/ci/compose-security-profile.allow'
NAME = re.compile(r'(docker-)?compose[^/]*\.ya?ml(\.j2)?$')
KEY = re.compile(r'^( *)((?!\{%|\{#|- )[^\s#][^:]*?|"[^"]*"|\'[^\']*\'):(\s|$)')

def compose_files():
    for d, dirs, files in os.walk(os.path.join(root, 'ops')):
        rel = os.path.relpath(d, root)
        parts = rel.split(os.sep)
        if {'tests', 'testdata', 'node_modules'} & set(parts):
            dirs[:] = []
            continue
        for f in files:
            if NAME.match(f) or ('templates' in parts and 'compose' in f and f.endswith('.j2')):
                yield os.path.join(rel, f)

def services(lines):
    """(name, first line number, body lines) for each key under services:."""
    out, i = [], 0
    while i < len(lines):
        m = KEY.match(lines[i])
        if m and m.group(2).strip() == 'services' and not m.group(3).strip():
            base = len(m.group(1))
            j, child = i + 1, None
            while j < len(lines):
                k = KEY.match(lines[j])
                if k:
                    ind = len(k.group(1))
                    if ind <= base:
                        break
                    if child is None:
                        child = ind
                    if ind == child:
                        out.append([k.group(2).strip().strip('"\''), j + 1, []])
                        j += 1
                        continue
                if out and child is not None:
                    out[-1][2].append(lines[j])
                j += 1
            i = j
        else:
            i += 1
    return out

def role_defaults(rel):
    parts = rel.split(os.sep)
    if 'roles' in parts and parts.index('roles') + 1 < len(parts):
        r = os.path.join(root, *parts[:parts.index('roles') + 2], 'defaults', 'main.yml')
        if os.path.exists(r):
            return open(r, encoding='utf-8').read()
    return None

def defaults_entry(text, var, svc):
    """True when var is a mapping in the defaults text holding key svc."""
    m = re.search(r'^' + re.escape(var) + r':[ \t]*(\{[^\n]*\})?[ \t]*$', text, re.M)
    if not m:
        return False
    if m.group(1):
        return re.search(r'[{,]\s*["\']?' + re.escape(svc) + r'["\']?\s*:', m.group(1)) is not None
    block = text[m.end():].split('\n')
    for line in block[1:]:
        if line.strip() == '' or line.lstrip().startswith('#'):
            continue
        if not line.startswith((' ', '\t')):
            break
        if re.match(r'^\s+["\']?' + re.escape(svc) + r'["\']?\s*:', line):
            return True
    return False

def check_template(rel, svc, body):
    # A call inside a Jinja comment or on a commented-out YAML line renders nothing.
    text = re.sub(r'\{#.*?#\}', '', '\n'.join(body), flags=re.S)
    text = '\n'.join(l for l in text.split('\n') if not l.lstrip().startswith('#'))
    p = re.findall(r"""['"]([^'"]+)['"]\s*\|\s*container_service_profile\b(?!_pids)""", text)
    q = re.findall(r"""['"]([^'"]+)['"]\s*\|\s*container_service_profile_pids\(\s*([a-z0-9_]+)_service_profile_pids_limit\s*[,)]""", text)
    if not p and not q:
        return 'names no profile'
    if len(p) != 1 or len(q) != 1:
        return 'must call container_service_profile and container_service_profile_pids once each'
    if p[0] != q[0][0]:
        return f"calls the filters with two service names ({p[0]!r}, {q[0][0]!r})"
    name, prefix = p[0], q[0][1]
    defaults = role_defaults(rel)
    if defaults is None:
        return 'calls the profile filters but its role has no defaults/main.yml'
    if not re.search(r'^' + re.escape(prefix) + r'_service_profile:\s*false\s*(#.*)?$', defaults, re.M):
        return f'its role defaults do not set {prefix}_service_profile: false'
    if not defaults_entry(defaults, prefix + '_service_profile_pids_limit', name):
        return f'{prefix}_service_profile_pids_limit in its role defaults has no entry for {name!r}'
    return None

def check_plain(svc, body):
    text = '\n'.join(l for l in body if not l.lstrip().startswith('#'))
    end = r'\s*(?:\s#.*)?$'  # a value may carry a comment, as the design document asks of pids
    need = {
        'cap_drop ALL': r'^\s+cap_drop:\s*\[\s*"?ALL"?\s*\]|^\s+cap_drop:\s*\n\s+-\s*"?ALL"?' + end,
        'security_opt no-new-privileges:true': r'^\s+security_opt:.*["\[\s]no-new-privileges:true\b|^\s+security_opt:\s*\n(\s+-.*\n)*?\s+-\s*"?no-new-privileges:true"?' + end,
        'read_only: true': r'^\s+read_only:\s*true' + end,
        'tmpfs /tmp': r'^\s+tmpfs:.*"/tmp"|^\s+tmpfs:\s*\n(\s+-.*\n)*\s+-\s*"?/tmp"?' + end,
        'pids under deploy.resources.limits': r'^\s+limits:\s*\n(\s+\S.*\n)*?\s+pids:\s*\d+' + end,
    }
    missing = [k for k, rx in need.items() if not re.search(rx, text + '\n', re.M)]
    return ('lacks ' + ', '.join(missing)) if missing else None

allow_path = os.path.join(root, ALLOW)
allow = {}
if os.path.exists(allow_path):
    for n, line in enumerate(open(allow_path, encoding='utf-8'), 1):
        entry = line.split('#', 1)[0].strip()
        if entry:
            allow[entry] = n

fails, files_bad, nsvc, nprof = [], set(), 0, 0
files = sorted(compose_files())
for rel in files:
    content = open(os.path.join(root, rel), encoding='utf-8', errors='replace').read()
    lines = content.split('\n')
    # Some .yml files are rendered by a play too; Jinja in a file makes it a template.
    jinja = rel.endswith('.j2') or '{%' in content or '{{' in content
    for svc, lineno, body in services(lines):
        nsvc += 1
        if any(re.match(r'^\s+pids_limit\s*:', l) for l in body):
            # Refused in a listed file too: Compose rejects it beside deploy.resources.limits.
            files_bad.add(rel)
            fails.append(f'{rel}:{lineno}: service {svc!r} sets a service-level pids_limit; '
                         'the limit goes in deploy.resources.limits as pids')
            continue
        why = check_template(rel, svc, body) if jinja else check_plain(svc, body)
        if why:
            files_bad.add(rel)
            if rel not in allow:
                fails.append(f'{rel}:{lineno}: service {svc!r} {why}')
        else:
            nprof += 1

missing_allow = sorted(a for a in allow if not os.path.exists(os.path.join(root, a)))
converted = sorted(a for a in allow if a not in missing_allow and a not in files_bad)
for f in fails:
    print('FAIL: ' + f)
for a in converted:
    print(f'FAIL: {ALLOW}:{allow[a]}: {a} carries a profile on every service now; delete its line')
for a in missing_allow:
    print(f'FAIL: {ALLOW}:{allow[a]}: {a} does not exist; delete its line')
print(f'{len(files)} compose files, {nsvc} services, {nprof} with a profile, {len(allow)} files listed as not converted.')
if fails or converted or missing_allow:
    print('A service carries a profile as docs/design/container-service-profiles.md describes; see the header of this script.')
    raise SystemExit(1)
print('compose security-profile check OK')
PY
}

self_test() (
  t="$(mktemp -d)"
  trap 'rm -rf "$t"' EXIT
  mkdir -p "$t/ops/ansible/roles/r/templates" "$t/ops/ansible/roles/r/defaults" "$t/ops/ci" "$t/ops/compose/x"
  cat >"$t/ops/ansible/roles/r/defaults/main.yml" <<'EOF'
r_service_profile: false
r_service_profile_pids_limit:
  a: 128
EOF
  cat >"$t/ops/ansible/roles/r/templates/docker-compose.yml.j2" <<'EOF'
services:
  a:
    image: "{{ r_image }}"
{% if r_service_profile | bool %}
{{ 'a' | container_service_profile }}
{% endif %}
    deploy:
      resources:
        limits:
          memory: "{{ r_memory_limit }}"
{% if r_service_profile | bool %}
{{ 'a' | container_service_profile_pids(r_service_profile_pids_limit) }}
{% endif %}
EOF
  cat >"$t/ops/compose/x/docker-compose.yml" <<'EOF'
services:
  b:
    image: registry.example.org/b:1.0
    cap_drop: ["ALL"]
    security_opt: ["no-new-privileges:true"]
    read_only: true
    tmpfs: ["/tmp"]
    deploy:
      resources:
        limits:
          memory: "${B_MEMORY:-256M}"
          pids: 128
EOF
  : >"$t/ops/ci/compose-security-profile.allow"
  expect() { # want-exit description
    rc=0
    scan "$t" >"$t/out" || rc=$?
    if [ "$rc" -ne "$1" ]; then
      echo "self-test: $2 (exit $rc, wanted $1)" >&2
      cat "$t/out" >&2
      return 1
    fi
  }
  expect 0 "a template and a plain file that carry a profile were refused" || return 1
  sed -i.bak -e 's/read_only: true/read_only: true  # root filesystem/' -e 's/pids: 128/pids: 128  # 4 x measured peak, floor 128/' "$t/ops/compose/x/docker-compose.yml"
  expect 0 "a plain file whose settings carry comments was refused" || return 1
  mv "$t/ops/compose/x/docker-compose.yml.bak" "$t/ops/compose/x/docker-compose.yml"
  sed -i.bak 's/^    security_opt:.*/    # security_opt: ["no-new-privileges:true"]/' "$t/ops/compose/x/docker-compose.yml"
  expect 1 "a plain file whose security_opt is only in a comment passed" || return 1
  mv "$t/ops/compose/x/docker-compose.yml.bak" "$t/ops/compose/x/docker-compose.yml"
  cp "$t/ops/ansible/roles/r/templates/docker-compose.yml.j2" "$t/tpl.bak"
  printf '{#\n{{ %s | container_service_profile }}\n#}\n    # {{ %s | container_service_profile_pids(r_service_profile_pids_limit) }}\n' "'a'" "'a'" >>"$t/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  expect 0 "commented-out filter calls were counted" || return 1
  cp "$t/tpl.bak" "$t/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  sed -i.bak '/read_only/d' "$t/ops/compose/x/docker-compose.yml"
  expect 1 "a plain file without read_only passed" || return 1
  mv "$t/ops/compose/x/docker-compose.yml.bak" "$t/ops/compose/x/docker-compose.yml"
  sed -i.bak '/^  a: 128/d' "$t/ops/ansible/roles/r/defaults/main.yml"
  expect 1 "a service missing from the pids map passed" || return 1
  mv "$t/ops/ansible/roles/r/defaults/main.yml.bak" "$t/ops/ansible/roles/r/defaults/main.yml"
  printf 'services:\n  c:\n    image: x\n' >"$t/ops/compose/x/compose.extra.yml"
  expect 1 "a service with no profile passed" || return 1
  echo "ops/compose/x/compose.extra.yml   # not converted" >"$t/ops/ci/compose-security-profile.allow"
  expect 0 "a listed file was refused" || return 1
  rm "$t/ops/compose/x/compose.extra.yml"
  expect 1 "a listed file that no longer exists passed" || return 1
  echo "ops/compose/x/docker-compose.yml   # not converted" >"$t/ops/ci/compose-security-profile.allow"
  expect 1 "a listed file that carries a profile everywhere passed" || return 1
  printf 'services:\n  d:\n    image: x\n    pids_limit: 100\n' >"$t/ops/compose/x/compose.pids.yml"
  echo "ops/compose/x/compose.pids.yml   # not converted" >"$t/ops/ci/compose-security-profile.allow"
  expect 1 "a listed file with a service-level pids_limit passed" || return 1
  echo "OK: self-test (profiles pass; a missing setting, a missing pids entry, an unnamed service, a service-level pids_limit and a stale list line fail; comments are allowed)"
)

if [ "${1:-}" = "--self-test" ]; then
  self_test
  exit $?
fi
scan "${CHECK_ROOT:-$(git rev-parse --show-toplevel)}"
