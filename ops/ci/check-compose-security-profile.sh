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

# Files whose names match a compose file's but which are not compose files. They are skipped
# by their full path; every other matched file must hold a service the check can read.
NOT_COMPOSE = {
    'ops/ansible/roles/mgmt-host-compose-watch/templates/mgmt-host-compose-watch.service.j2',
    'ops/compose/mgmt-host/monitoring/rules/compose-orphans.yml',
}

FLOW = []  # line numbers of a services key written in flow style, which this check does not read

STRAY = []  # line numbers under services holding text that is neither a service key nor in one

# A line under services that holds only an expression must be one of these: a profile filter
# call and nothing else, or a call of a macro this file defines that writes only list entries,
# placed under ports, with no backslash in its arguments.
PROFILE_CALL = re.compile(r'^\s*\{\{\s*[\'"][^\'"{}]+[\'"]\s*\|\s*'
                          r'(container_service_profile(\([^(){}~]*\))?'
                          r'|container_service_profile_pids\(\s*[a-z0-9_]+_service_profile_pids_limit\s*\))'
                          r'\s*\}\}\s*$')
MACRO_CALL = re.compile(r'^\s*\{\{\s*([A-Za-z_]\w*)\([^(){}~\\]*\)\s*(\|\s*trim(\([^(){}]*\))?\s*)?\}\}\s*$')
MASK = '{{ }}'  # an expression, its text set aside, so a colon inside it is not read as a key
EXPRESSION_LINE = re.compile(r'^\s*(\{\{ \}\}\s*)+$')
# The Jinja statements main's compose templates use under services; any other is refused there.
STATEMENTS = {'if', 'elif', 'else', 'endif', 'for', 'endfor', 'set'}
LOAD_STATEMENTS = {'include', 'import', 'from', 'extends'}
# The statement words main's compose templates use anywhere in the file; any other is refused.
FILE_STATEMENTS = STATEMENTS | {'macro', 'endmacro'}

def jinja_spans(text):
    """(kind, start, end) of each Jinja expression ('{'), statement ('%') and comment ('#').
    Quotes inside an expression or a statement are honoured, so a marker in a string is text."""
    out, i, n = [], 0, len(text)
    while True:
        j = text.find('{', i)
        if j < 0 or j + 1 >= n:
            return out
        kind = text[j + 1]
        if kind not in '{%#':
            i = j + 1
            continue
        close, k, q, depth = {'{': '}}', '%': '%}', '#': '#}'}[kind], j + 2, None, 0
        while k < n:
            c = text[k]
            if q:
                if c == '\\':
                    k += 1
                elif c == q:
                    q = None
            elif kind != '#' and c in '"\'':
                q = c
            elif depth == 0 and text.startswith(close, k):
                break
            elif kind != '#' and c in '([{':
                depth += 1  # brackets balance inside an expression or statement, as in Jinja
            elif kind != '#' and c in ')]}':
                depth = max(depth - 1, 0)
            k += 1
        out.append((kind, j, min(k + 2, n)))
        i = min(k + 2, n)

def statement_word(tag):
    m = re.match(r'\{%[-+]?\s*(\w*)', tag)
    return m.group(1) if m else ''

def views(lines):
    """Three readings of the file, line for line: with statements and comments removed (plain);
    the same with each expression's text masked (masked); and the statements as (line, tag, end
    line, the text after the tag on its end line)."""
    text = '\n'.join(lines)
    plain, masked, statements, last = [], [], [], 0
    for kind, a, b in jinja_spans(text):
        gap = text[last:a]
        plain.append(gap)
        masked.append(gap)
        tag, keep = text[a:b], '\n' * text[a:b].count('\n')
        if kind == '{':
            plain.append(tag)
            masked.append(MASK + keep)
        else:
            plain.append(keep)
            masked.append(keep)
            if kind == '%':
                rest = text[b:].split('\n', 1)[0]
                statements.append((text.count('\n', 0, a), tag, text.count('\n', 0, b), rest))
        last = b
    plain.append(text[last:])
    masked.append(text[last:])
    return ''.join(plain).split('\n'), ''.join(masked).split('\n'), statements

def list_macros(lines, statements):
    """Names of the macros whose every definition, Jinja tags aside, is only list entries, and
    which no set or for statement in the file binds again."""
    ok, text, opened = {}, '\n'.join(lines), []
    # Each macro's body runs to its own endmacro statement, as the tokenizer finds them.
    for kind, a, b in jinja_spans(text):
        word = statement_word(text[a:b]) if kind == '%' else ''
        if word == 'macro':
            m = re.match(r'\{%[-+]?\s*macro\s+(\w+)\s*\(([^)]*)\)?', text[a:b])
            opened.append((m.group(1) if m else '', b))
            # A name in the parameter list stands for whatever the caller passes in that body.
            for name in re.findall(r'(\w+)\s*(?:=[^,]*)?(?:,|$)', m.group(2) or '') if m else []:
                ok[name] = False
        elif word == 'endmacro' and opened:
            name, start = opened.pop()
            body = [l for l in views(text[start:a].split('\n'))[0] if l.strip()]
            listed = bool(body) and all(re.match(r'^\s*- ', l) for l in body)
            ok[name] = ok.get(name, True) and listed
    for _, tag, _, _ in statements:
        m = re.match(r'\{%[-+]?\s*(set|for)\s+([\w\s,()]+?)\s*(=|\bin\b|%)', tag)
        if m:
            for name in re.findall(r'\w+', m.group(2)):
                ok[name] = False
    return {name for name, listed in ok.items() if listed}

def resumes(statements, masked, i, base):
    """Lines of the elif, else, endif and endfor statements of each if or for block opened after
    line i that holds a top-level key, where the first text after the statement is indented under
    services: there a key that ends services for this check is skipped when the template renders."""
    out, stack = [], []
    for n, tag, end, rest in statements:
        word = statement_word(tag)
        if n <= i:
            continue
        if word in ('if', 'for'):
            stack.append([n, []])
        elif stack and word in ('elif', 'else', 'endif', 'endfor'):
            stack[-1][1].append((n, end, rest))
            if word in ('endif', 'endfor'):
                start, marks = stack.pop()
                last = marks[-1][1]
                holds = any((k := KEY.match(masked[x])) and len(k.group(1)) <= base
                            and not EXPRESSION_LINE.match(uncomment(masked[x]))
                            for x in range(start, last + 1))
                if holds:
                    for line, at, after in marks:
                        text = views([after])[1][0]
                        if not uncomment(text).strip():
                            text = next((uncomment(t) for t in masked[at + 1:] if uncomment(t).strip()), '')
                        if text and (len(text) - len(text.lstrip()) > base
                                     or EXPRESSION_LINE.match(text)):
                            # Indented text, or a line of expressions, which can write a service.
                            out.append(line + 1)
    return out

def services(lines):
    """(name, first line number, body lines) for each key under services:."""
    bare, masked, statements = views(lines)
    for n, line in enumerate(lines):
        if re.match(r'^\s*\{[{%#]', line):
            continue  # a Jinja line
        text = uncomment(line).strip()
        if text.startswith('---'):
            text = text[3:].strip()  # a document start may carry the document on its line
        if not text:
            continue
        if text.startswith('{'):
            FLOW.append(n + 1)  # the whole document is a flow mapping
        break
    macros = list_macros(lines, statements)
    out, i = [], 0
    while i < len(lines):
        m = KEY.match(masked[i])
        if m and m.group(2).strip().strip('"\'') == 'services' \
                and uncomment(masked[i][m.end() - len(m.group(3)):]).strip():
            FLOW.append(i + 1)
            i += 1
        elif m and m.group(2).strip().strip('"\'') == 'services' and not m.group(3).strip():
            base = len(m.group(1))
            j, child, parent = i + 1, None, None
            while j < len(lines):
                # Keys are read on the line with Jinja statements and comments removed and each
                # expression's text masked.
                k = KEY.match(masked[j])
                if k:
                    ind = len(k.group(1))
                    name = k.group(2).strip()
                    if ind <= base:
                        if MASK in name:
                            STRAY.append(j + 1)  # a key written by an expression ends services
                        break
                    if child is None:
                        child = ind
                    if ind == child:
                        # A service name may hold expressions, but no other text beside them.
                        if re.search(r'\s', name.replace(MASK, '')):
                            STRAY.append(j + 1)
                        out.append([name.strip('"\''), j + 1, []])
                        parent = None
                        j += 1
                        continue
                    parent = (name, uncomment(masked[j][k.end() - len(k.group(3)):]).strip())
                elif EXPRESSION_LINE.match(uncomment(masked[j])):
                    # A line that is only an expression can write anything into the file.
                    text = uncomment(bare[j])
                    call = MACRO_CALL.match(text)
                    if not (PROFILE_CALL.match(text) or (
                            call and call.group(1) in macros and parent == ('ports', ''))):
                        STRAY.append(j + 1)
                else:
                    # Text at a service's indent that is not a key (after a Jinja tag on its
                    # line, or an expression) can render a service this check never reads.
                    text = uncomment(masked[j])
                    ind = len(text) - len(text.lstrip())
                    after_tag = re.match(r'^\s*\{[%#]', lines[j]) is not None
                    if text.strip() and not PROFILE_CALL.match(text) and (
                            (child is None and ind > base) or ind == child
                            or (after_tag and child is not None and ind <= child)):
                        STRAY.append(j + 1)
                if out and child is not None:
                    out[-1][2].append(lines[j])
                j += 1
            # Under services only the statements main's templates use may stand, each without
            # whitespace control, and no tag may trim the text around it.
            for n, tag, _, _ in statements:
                if i < n < j and (statement_word(tag) not in STATEMENTS
                                  or (statement_word(tag) == 'set' and '=' not in tag)
                                  or re.match(r'\{%[-+]', tag) or re.search(r'[-+]%\}$', tag)):
                    STRAY.append(n + 1)
            # A top-level key inside an if or for block after one of whose branches services
            # goes on is refused.
            STRAY.extend(resumes(statements, masked, i, base))
            # A statement or comment alone on its line stands at column 0 with nothing after it:
            # with trim_blocks the line's other spaces would move the next line's text.
            for n in range(i + 1, j):
                if lines[n].strip() and masked[n] and not masked[n].strip() \
                        and re.search(r'\{[%#]|[%#]\}', lines[n]):
                    STRAY.append(n + 1)
            text = '\n'.join(lines[i + 1:j])
            for kind, a, b in jinja_spans(text):
                tag = text[a:b]
                if re.match(r'\{[{#][-+]', tag) or re.search(r'[-+][}#]\}$', tag):
                    STRAY.append(i + 2 + text.count('\n', 0, a))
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

def flow_keys(flow):
    """The keys of a one-line flow mapping, its own level only: {a: 1, g: {b: 2}} gives a, g."""
    keys, depth, q, start = [], 0, None, 1
    for n, c in enumerate(flow):
        if q:
            q = None if c == q else q
        elif c in '"\'':
            q = c
        elif c in '{[':
            depth += 1
        elif c in '}]':
            if depth == 1:
                keys.append(flow[start:n])
            depth -= 1
        elif c == ',' and depth == 1:
            keys.append(flow[start:n])
            start = n + 1
    return [k.split(':', 1)[0].strip().strip('"\'') for k in keys if ':' in k]

def defaults_entry(text, var, svc):
    """True when var is a mapping in the defaults text holding key svc."""
    m = re.search(r'^' + re.escape(var) + r':[ \t]*(\{[^\n]*\})?[ \t]*$', text, re.M)
    if not m:
        return False
    if m.group(1):
        return svc in flow_keys(m.group(1))
    block = text[m.end():].split('\n')
    child = None
    for line in block[1:]:
        if line.strip() == '' or line.lstrip().startswith('#'):
            continue
        if not line.startswith((' ', '\t')):
            break
        ind = len(line) - len(line.lstrip())
        if child is None:
            child = ind
        # Only a direct key of the map: the filter looks the service up there.
        if ind == child and re.match(r'^\s+["\']?' + re.escape(svc) + r'["\']?\s*:', line):
            return True
    return False

def check_template(rel, svc, body):
    # A call inside a Jinja comment or on a commented-out YAML line renders nothing.
    text = '\n'.join(l for l in views(body)[0] if not l.lstrip().startswith('#'))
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

def uncomment(line):
    """The line without a trailing YAML comment (a # after a space, outside quotes)."""
    q = None
    for n, c in enumerate(line):
        if q:
            q = None if c == q else q
        elif c in '"\'':
            q = c
        elif c == '#' and (n == 0 or line[n - 1] in ' \t'):
            return line[:n].rstrip()
    return line.rstrip()

def child(lines, key):
    """(inline value, child lines) of key at the shallowest indent of lines, or None."""
    real = [l for l in lines if l.strip()]
    if not real:
        return None
    top = min(len(l) - len(l.lstrip()) for l in real)
    for n, l in enumerate(lines):
        if len(l) - len(l.lstrip()) == top and re.match(r'^\s*' + re.escape(key) + r':(\s|$)', l):
            kids = []
            for k in lines[n + 1:]:
                if k.strip() and len(k) - len(k.lstrip()) <= top:
                    break
                kids.append(k)
            return l.split(':', 1)[1].strip(), kids
    return None

def items(found):
    """The entries of a list value, flow or block style, quotes removed."""
    if found is None:
        return []
    inline, kids = found
    if inline.startswith('['):
        vals = inline.strip('[]').split(',')
    else:
        vals = [k.strip()[1:] for k in kids if k.strip().startswith('-')]
    return [v.strip().strip('"\'') for v in vals if v.strip()]

def check_plain(svc, body):
    # A value counts, a comment does not: comments are removed before reading.
    lines = [uncomment(l) for l in body if not l.lstrip().startswith('#')]
    ro = child(lines, 'read_only')
    limits = None
    deploy = child(lines, 'deploy')
    if deploy:
        resources = child(deploy[1], 'resources')
        if resources:
            limits = child(resources[1], 'limits')
    pids = child(limits[1], 'pids') if limits else None
    have = {
        'cap_drop ALL': 'ALL' in items(child(lines, 'cap_drop')),
        'security_opt no-new-privileges:true': 'no-new-privileges:true' in items(child(lines, 'security_opt')),
        'read_only: true': ro is not None and ro[0] == 'true',
        'tmpfs /tmp': '/tmp' in items(child(lines, 'tmpfs')),
        'pids under deploy.resources.limits': pids is not None and pids[0].isdigit(),
    }
    missing = [k for k, ok in have.items() if not ok]
    return ('lacks ' + ', '.join(missing)) if missing else None

allow_path = os.path.join(root, ALLOW)
allow = {}
if os.path.exists(allow_path):
    for n, line in enumerate(open(allow_path, encoding='utf-8'), 1):
        entry = line.split('#', 1)[0].strip()
        if entry:
            allow[entry] = n

fails, files_bad, nsvc, nprof, not_compose = [], set(), 0, 0, []
files = sorted(compose_files())
for rel in files:
    if rel in NOT_COMPOSE:
        not_compose.append(rel)
        continue
    content = open(os.path.join(root, rel), encoding='utf-8', errors='replace').read()
    lines = content.split('\n')
    # Some .yml files are rendered by a play too; Jinja in a file makes it a template.
    jinja = rel.endswith('.j2') or '{%' in content or '{{' in content
    FLOW.clear()
    STRAY.clear()
    found = services(lines)
    if lines and lines[0].startswith('#jinja2:'):
        # A first line of this form lets Ansible change the template's delimiters.
        files_bad.add(rel)
        fails.append(f'{rel}:1: sets Jinja options on its first line; a compose template uses the defaults')
    for n, tag, _, _ in views(lines)[2]:
        word = statement_word(tag)
        if word not in FILE_STATEMENTS | LOAD_STATEMENTS | {'raw'}:
            # A statement main's compose templates do not use can bind or write what this
            # check reads otherwise.
            files_bad.add(rel)
            fails.append(f'{rel}:{n + 1}: uses the Jinja statement {word or tag[:20]!r}; a compose template '
                         'uses only ' + ', '.join(sorted(FILE_STATEMENTS)))
        if statement_word(tag) == 'raw':
            # Text inside a raw block is output as written, where this check reads Jinja.
            files_bad.add(rel)
            fails.append(f'{rel}:{n + 1}: holds a raw block; a compose template writes its text plainly')
        if statement_word(tag) in LOAD_STATEMENTS:
            # Another template's text is not read here; a compose template stands alone.
            files_bad.add(rel)
            fails.append(f'{rel}:{n + 1}: loads another template; write the compose file in this one')
    for n in STRAY:
        # Refused in a listed file too: a service the check cannot see would pass with the file.
        files_bad.add(rel)
        fails.append(f'{rel}:{n}: text under services the check cannot read; write each service '
                     'as a key on its own line and each Jinja tag on a line of its own; an expression '
                     'on its own line is a profile filter call, or a list-entry macro under ports')
    for n in FLOW:
        # Refused in a listed file too: the check would read no service there.
        files_bad.add(rel)
        fails.append(f'{rel}:{n}: services is written in flow style; write it as a block mapping')
    if not found and not FLOW:
        # Refused in a listed file too: with no service read, nothing in the file is checked.
        files_bad.add(rel)
        fails.append(f'{rel}:1: no service found: the check reads services written as a block '
                     'mapping under a top-level services key, and a file that defines none '
                     '(one that only includes others, say) has nothing it can check')
    for svc, lineno, body in found:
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
for rel in not_compose:
    print(f'skipped: {rel} is not a compose file (named in the check)')
print(f'{len(files) - len(not_compose)} compose files, {nsvc} services, {nprof} with a profile, {len(allow)} files listed as not converted.')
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
  sed -i.bak -e "s/^{{ 'a' | container_service_profile }}$/{# {{ 'a' | container_service_profile }} #}/" -e "s/^{{ 'a' | container_service_profile_pids(r_service_profile_pids_limit) }}$/    # {{ 'a' | container_service_profile_pids(r_service_profile_pids_limit) }}/" "$t/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  expect 1 "a template whose filter calls are all commented out passed" || return 1
  cp "$t/tpl.bak" "$t/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  sed -i.bak 's/^    security_opt:.*/    security_opt: [] # no-new-privileges:true/' "$t/ops/compose/x/docker-compose.yml"
  expect 1 "a plain file whose no-new-privileges is only in a trailing comment passed" || return 1
  mv "$t/ops/compose/x/docker-compose.yml.bak" "$t/ops/compose/x/docker-compose.yml"
  cp "$t/ops/compose/x/docker-compose.yml" "$t/plain.bak"
  sed -i -e '/^          pids: 128/d' "$t/ops/compose/x/docker-compose.yml"
  printf 'x-limits:\n  limits:\n    pids: 128\n' >>"$t/ops/compose/x/docker-compose.yml"
  sed -i 's/^    tmpfs: \["\/tmp"\]/&\n    x-resources:\n      limits:\n        pids: 128/' "$t/ops/compose/x/docker-compose.yml"
  expect 1 "a plain file with pids outside deploy.resources.limits passed" || return 1
  cp "$t/plain.bak" "$t/ops/compose/x/docker-compose.yml"
  sed -i 's/^services:/"services":/' "$t/ops/compose/x/docker-compose.yml"
  expect 0 "a quoted services key was not read" || return 1
  sed -i.bak '/read_only/d' "$t/ops/compose/x/docker-compose.yml"
  expect 1 "a service under a quoted services key was not checked" || return 1
  cp "$t/plain.bak" "$t/ops/compose/x/docker-compose.yml"
  printf 'services: {e: {image: x}}\n' >"$t/ops/compose/x/compose.flow.yml"
  expect 1 "a services key in flow style passed" || return 1
  rm "$t/ops/compose/x/compose.flow.yml"
  printf '{"services": {"e": {"image": "x"}}}\n' >"$t/ops/compose/x/compose.flow.yml"
  expect 1 "a compose file written as a flow mapping passed" || return 1
  rm "$t/ops/compose/x/compose.flow.yml"
  printf -- '--- {services: {e: {image: x}}}\n' >"$t/ops/compose/x/compose.flow.yml"
  expect 1 "a flow mapping on the document-start line passed" || return 1
  printf -- '--- # a comment\n{services: {e: {image: x}}}\n' >"$t/ops/compose/x/compose.flow.yml"
  expect 1 "a flow mapping after a commented document start passed" || return 1
  printf 'volumes:\n  data: {}\n' >"$t/ops/compose/x/compose.flow.yml"
  expect 1 "a compose file with no service passed" || return 1
  rm "$t/ops/compose/x/compose.flow.yml"
  # A service the check cannot see after a profiled one fails the file.
  g="$t/ops/ansible/roles/r/templates/docker-compose.second.yml.j2"
  good() { printf "services:\n  a:\n    image: x\n{{ 'a' | container_service_profile }}\n    deploy:\n      resources:\n        limits:\n{{ 'a' | container_service_profile_pids(r_service_profile_pids_limit) }}\n"; }
  { good; printf '{%% if on %%}\n{%% endif %%}  # a comment after a tag\n'; } >"$g"
  expect 0 "a Jinja tag alone on its line, or followed by a comment, was refused" || return 1
  { good; printf '{%% if on %%}  f:\n    image: x\n{%% endif %%}\n'; } >"$g"
  expect 1 "a second service after a Jinja tag on its line passed" || return 1
  { good; printf '{# c #}  f:\n    image: x\n'; } >"$g"
  expect 1 "a second service after a Jinja comment on its line passed" || return 1
  { good; printf '  {{ extra_services }}\n'; } >"$g"
  expect 1 "services rendered from an expression passed" || return 1
  # Lines under services the check cannot read fail; the cases are numbered. Every service the
  # check can see carries a profile, so the line it cannot read is each case's only fault.
  cp "$t/ops/ansible/roles/r/defaults/main.yml" "$t/def2.bak"
  printf 'r_service_profile: false\nr_service_profile_pids_limit:\n  a: 128\n  f: 128\n' >"$t/ops/ansible/roles/r/defaults/main.yml"
  svc() { # name [profile-call line]: a profiled service
    call="${2:-}"
    [ -n "$call" ] || call="{{ '$1' | container_service_profile }}"
    printf '  %s:\n    image: x\n%s\n    deploy:\n      resources:\n        limits:\n' "$1" "$call"
    printf "{{ '%s' | container_service_profile_pids(r_service_profile_pids_limit) }}\n" "$1"
  }
  n=0
  unread() { # pre services-body post: the file is pre, services:, a profiled a, then post
    n=$((n + 1))
    { printf '%b' "$1"; printf 'services:\n'; printf '%b' "$2"; printf '%b' "$3"; } >"$g"
    expect 1 "unread case $n passed" || return 1
  }
  a="$(svc a)
"
  unread '' "$a" '{{ extra }}\n' || return 1
  unread '' "$a" "$(svc f)\n    {{ more }}\n" || return 1
  unread "{% macro s(x) %}\n  {{ x }}:\n    image: x\n{% endmacro %}\n" "$a" "{{ s('f') }}\n" || return 1
  unread '' "$a" "{{ '' }}  f:\n    image: x\n" || return 1
  unread '' "$a" "{% include 'svc.j2' %}\n" || return 1
  unread '' "$a" '{% if on\n%}  f:\n    image: x\n{% endif %}\n' || return 1
  unread '' "$a" "{# one\nnote: x #}\n{{ {'k': 'f'}['k'] }}:\n    image: x\n" || return 1
  unread '' "$a" "{{ {'k': 'f'}['k'] }}:\n    image: x\n$(svc g)\n" || return 1
  unread '' "$(svc a "{{ 'a' | container_service_profile ~ extra }}")\n" '' || return 1
  unread '' "$a" '{# one\n two #}  f:\n    image: x\n' || return 1
  unread '' "$(svc a "{{ 'a' | container_service_profile }}{{ extra }}")\n" '' || return 1
  unread "{% macro p(x) %}\n    cap_add: [\"{{ x }}\"]\n{% endmacro %}\n" "$a" "$(svc f)\n{{ p('ALL') }}\n" || return 1
  unread "{% macro p(x) %}\n      - {{ x }}\n{% endmacro %}\n" "$a" "$(svc f)\n    cap_add:\n{{ p('ALL') }}\n" || return 1
  unread '' "$a" "{%\n  include 'svc.j2' %}\n" || return 1
  unread "{% macro p(x) %}\n      - {{ x }}\n{% endmacro %}\n{% macro p(x) %}\n  g:\n    image: x\n{% endmacro %}\n" "$a" "$(svc f)\n    ports:\n{{ p(80) }}\n" || return 1
  unread '' "$a" "{%+ include 'svc.j2' %}\n" || return 1
  unread "{% macro p(x) %}\n      - {{ x }}\n{% endmacro %}\n{%+ macro p(x) %}\n  g:\n    image: x\n{%+ endmacro %}\n" "$a" "$(svc f)\n    ports:\n{{ p(80) }}\n" || return 1
  sm="{% macro s(x) %}\n  {{ x }}:\n    image: x\n{% endmacro %}\n"
  pm="{% macro p(x) %}\n      - {{ x }}\n{% endmacro %}\n"
  unread '' "$a" "    {{ extra | default('a: b') }}\n" || return 1
  unread '' "$a" "    {{ {'labels': {'k': 'v'}} | to_nice_yaml }}\n" || return 1
  unread '' "$a" '  {% if on -%}\n      f:\n    image: x\n{% endif %}\n' || return 1
  unread "$sm$pm{% set p = s %}\n" "$a" "$(svc f)\n    ports:\n{{ p('f') }}\n" || return 1
  unread "$pm" "$a" "$(svc f)\n    ports:\n{{ p(\"80\\\\n  g:\") }}\n" || return 1
  unread '' "$a" '{% if off %}\nx-a:\n{% endif %}\n  f:\n    image: x\n' || return 1
  unread "$sm" "$a" "{% call s('f') %}{% endcall %}\n" || return 1
  unread '' "$a" '{% print extra %}\n' || return 1
  unread '' "$a" "{% filter replace('QQ', ':') %}\n      fQQ\n{% endfilter %}\n" || return 1
  unread '' "$a" "    environment:\n      A: \"{{ '{#' }}\"\n  f:\n    image: x\n    environment:\n      B: \"{{ '#}' }}\"\n" || return 1
  unread '' "$a" "    environment:\n      A: \"{{ '{%' }}\"\n  f:\n    image: x\n    environment:\n      B: \"{{ '%}' }}\"\n" || return 1
  unread '' "$a" '{% if off %}\nx-a:\n{% else %}\n  f:\n    image: x\n{% endif %}\n' || return 1
  unread '' "$a" '{% if off %}\nx-a:\n{% elif on %}\n  f:\n    image: x\n{% endif %}\n' || return 1
  unread '' "$a" '{% if off %}\nx-a:\n{% endif %}\n{% if off %}\nx-b:\n{% endif %}\n  f:\n    image: x\n' || return 1
  unread '' "$a" '{% if off %}x-a: 1\n{% endif %}\n  f:\n    image: x\n' || return 1
  unread '' "$a" '{% if off %}x-a: 1{% endif %}\n  f:\n    image: x\n' || return 1
  unread '' "$a" '  {% if on %}\nf:\n    image: x\n  {% endif %}\n' || return 1
  unread '{% raw %}\n# {#\n{% endraw %}\n' "  f:\n    image: x\n# #}\nx-k:\n  services:\n$(svc a | sed 's/^/  /')\n" '' || return 1
  unread "#jinja2: comment_start_string: '[#', comment_end_string: '#]'\n" "$a" '  # {#\n  f:\n    image: x\n  # #}\n' || return 1
  unread "$sm$pm{% set (q, p) = (1, s) %}\n" "$a" "$(svc f)\n    ports:\n{{ p('f') }}\n" || return 1
  unread '' "$a" '{% if off %}\nx-a: {}\n{% endif %}\n{{ extra }}\n' || return 1
  unread "{% macro p(x) %}\n      - \"{{ '{% endmacro' }}\"\n  g:\n    image: x\n{% endmacro %}\n" "$a" "$(svc f)\n    ports:\n{{ p(80) }}\n" || return 1
  unread "$sm$pm{% with p = s %}\n" "$a" "$(svc f)\n    ports:\n{{ p('g') }}\nnetworks:\n  n: {}\n{% endwith %}\n" || return 1
  unread "$sm$pm{% macro w() %}\n{{ caller(s) }}\n{% endmacro %}\n{% call(p) w() %}\n" "$a" "$(svc f)\n    ports:\n{{ p('g') }}\nnetworks:\n  n: {}\n{% endcall %}\n" || return 1
  unread "$sm$pm{% macro w(p) %}\n" "$a" "$(svc f)\n    ports:\n{{ p('g') }}\nnetworks:\n  n: {}\n{% endmacro %}\n{{ w(s) }}\n" || return 1
  # A load statement written inside a Jinja comment loads nothing.
  { printf '{# no {%% include "x.j2" %%} here #}\nservices:\n'; svc a; } >"$g"
  expect 0 "a load statement inside a Jinja comment was refused" || return 1
  # A macro that writes only list entries under ports stays legal.
  { printf '{%% macro publish(port) %%}\n      - "{{ port }}:{{ port }}"\n{%% endmacro %%}\nservices:\n'; svc a; svc f; printf '    ports:\n{{ publish(80) | trim("\\n") }}\n'; } >"$g"
  expect 0 "a macro writing port entries under ports was refused" || return 1
  cp "$t/def2.bak" "$t/ops/ansible/roles/r/defaults/main.yml"
  rm "$g"
  # A file in which no service is found fails, whatever its shape, unless the check names it.
  none() { # file description: the file alone fails
    expect 1 "$2" || return 1
    rm "$1"
  }
  f="$t/ops/compose/x/compose.none.yml"
  printf '\357\273\277services:\n  e:\n    image: x\n' >"$f"; none "$f" "a byte order mark before services passed" || return 1
  printf '!!map {services: {e: {image: x}}}\n' >"$f"; none "$f" "a tagged flow mapping passed" || return 1
  printf '&a {services: {e: {image: x}}}\n' >"$f"; none "$f" "an anchored flow mapping passed" || return 1
  printf '? services\n: {e: {image: x}}\n' >"$f"; none "$f" "an explicit services key passed" || return 1
  printf '%%YAML 1.2\n---\n{services: {e: {image: x}}}\n' >"$f"; none "$f" "a directive before a flow mapping passed" || return 1
  printf '"serv\\x69ces":\n  e:\n    image: x\n' >"$f"; none "$f" "an escaped quoted services key passed" || return 1
  printf 'include:\n  - other.yml\n' >"$f"; none "$f" "a file that only includes others passed" || return 1
  : >"$f"; none "$f" "an empty file passed" || return 1
  printf '# a comment only\n' >"$f"; none "$f" "a comment-only file passed" || return 1
  j="$t/ops/ansible/roles/r/templates/docker-compose.none.yml.j2"
  printf '{%% if x %%}services:\n  e:\n    image: x\n{%% endif %%}\n' >"$j"; none "$j" "a Jinja tag before services on its line passed" || return 1
  printf '{%% if x %%}{services: {e: {image: x}}}{%% endif %%}\n' >"$j"; none "$j" "a Jinja tag before a flow mapping passed" || return 1
  printf '{{ stack | to_nice_yaml }}\n' >"$j"; none "$j" "a template rendered from a variable passed" || return 1
  printf '{%% include "services.yml.j2" %%}\n' >"$j"; none "$j" "a template that includes another passed" || return 1
  printf '{# c #}services:\n  e:\n    image: x\n' >"$j"; none "$j" "a Jinja comment before services on its line passed" || return 1
  printf '{{ "services" }}:\n  e:\n    image: x\n' >"$j"; none "$j" "a services key written by an expression passed" || return 1
  printf 'groups:\n  - name: g\n    rules: []\n' >"$t/ops/compose/x/compose-rules.yml"
  none "$t/ops/compose/x/compose-rules.yml" "a file not named by the check with no service passed" || return 1
  # The two files the check names as not compose files are skipped, at their own paths only.
  mkdir -p "$t/ops/compose/mgmt-host/monitoring/rules" "$t/ops/ansible/roles/mgmt-host-compose-watch/templates"
  printf 'groups:\n  - name: g\n    rules: []\n' >"$t/ops/compose/mgmt-host/monitoring/rules/compose-orphans.yml"
  printf '[Unit]\nDescription=watch\n' >"$t/ops/ansible/roles/mgmt-host-compose-watch/templates/mgmt-host-compose-watch.service.j2"
  expect 0 "a file the check names as not a compose file was refused" || return 1
  rm -r "$t/ops/compose/mgmt-host" "$t/ops/ansible/roles/mgmt-host-compose-watch"
  sed -i 's/^services:$/services: # one space before the comment/' "$t/ops/compose/x/docker-compose.yml"
  expect 0 "a services key followed by a comment was read as flow style" || return 1
  cp "$t/plain.bak" "$t/ops/compose/x/docker-compose.yml"
  cp "$t/ops/ansible/roles/r/defaults/main.yml" "$t/def.bak"
  sed -i 's/^  a: 128/  group:\n    a: 128/' "$t/ops/ansible/roles/r/defaults/main.yml"
  expect 1 "a pids map entry that is not a direct key passed" || return 1
  cp "$t/def.bak" "$t/ops/ansible/roles/r/defaults/main.yml"
  printf 'r_service_profile: false\nr_service_profile_pids_limit: {group: {a: 128}}\n' >"$t/ops/ansible/roles/r/defaults/main.yml"
  expect 1 "a flow-style pids map entry that is not a direct key passed" || return 1
  printf 'r_service_profile: false\nr_service_profile_pids_limit: {"a": 128, b: 256}\n' >"$t/ops/ansible/roles/r/defaults/main.yml"
  expect 0 "a flow-style pids map with a direct key was refused" || return 1
  cp "$t/def.bak" "$t/ops/ansible/roles/r/defaults/main.yml"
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
  echo "OK: self-test (profiles pass; a missing setting, a missing pids entry, an unnamed service, a service-level pids_limit, a flow-style services key or document, a file with no service it can read, text under services that is not a service, a nested pids entry and a stale list line fail; comments are allowed and never count)"
)

if [ "${1:-}" = "--self-test" ]; then
  self_test
  exit $?
fi
scan "${CHECK_ROOT:-$(git rev-parse --show-toplevel)}"
