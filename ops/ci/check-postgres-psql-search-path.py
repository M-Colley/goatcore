#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-postgres-psql-search-path: queries run as postgres resolve names only from pg_catalog.

A psql session run as postgres in a database resolves unqualified names (functions,
aggregates, operators, tables) through that database's search_path. The owner of a
database sets its search_path and owns its public schema. So a psql run as postgres in
a database that another login owns, or in a database named by a variable, starts its
session with

    PGOPTIONS=-c search_path=pg_catalog,pg_temp

(a startup option, which wins over the database's own setting) and names every object
outside pg_catalog with its schema (public.accounts, spock.subscription).

This check reads every file under ops/ansible and ops/postgres (not tests/ directories,
not *.md) and refuses a psql command run as postgres that:
  - names a database (-d, --dbname or the first positional argument) other than
    postgres, template1 or a database listed in ops/ci/postgres-search-path-databases.yaml
    for its cluster, or names one through a variable, or
  - is a wrapper that names no database because its callers add one: a shell function
    or bash array, a command ending in "$@", or a YAML list kept in a variable,
and does not carry the option in the same command: a PGOPTIONS=... assignment or
docker exec -e argument, or a docker exec --env-file whose file the same source writes
with that line.

"Run as postgres": -U postgres (or --username), PGUSER=postgres, docker exec -u postgres
with no -U, or a user given by a variable (which may be postgres).

A command is one YAML argv list, one Python list, or one shell command (backslash
continuations joined, up to the next |, ;, &&, || or closing parenthesis).

  check-postgres-psql-search-path.py              verdict; exit 1 on a finding
  check-postgres-psql-search-path.py --report     also print every command it judged
  check-postgres-psql-search-path.py --self-test
Exit 0 clean, 1 a finding, 2 a file or the database list could not be read.
"""
from __future__ import annotations

import ast
import os
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCOPE = ("ops/ansible", "ops/postgres")
DATABASES_FILE = "ops/ci/postgres-search-path-databases.yaml"
ALWAYS_ALLOWED = {"postgres", "template1"}
OPTION_VALUE = "search_path=pg_catalog,pg_temp"
OPTION_RE = re.compile(r"PGOPTIONS=.*" + re.escape(OPTION_VALUE))
VAR = "\x00V\x00"  # stands for any templated or shell-expanded value


def var_sub(text: str) -> str:
    """A templated value becomes a marker that keeps the template's text, so a
    container named by a variable still says which cluster it is."""
    return JINJA_EXPR.sub(lambda m: "\x00V" + re.sub(r"\W+", "_", m.group(0)) + "\x00", text)
PSQL_WORD = re.compile(r"(?<![\w.-])psql(?![\w-])")
JINJA_EXPR = re.compile(r"\{\{.*?\}\}", re.S)
JINJA_STMT = re.compile(r"\{%.*?%\}|\{#.*?#\}", re.S)

# psql options that take a value; every other short option is a flag.
SHORT_WITH_VALUE = set("cdfFhLoPpRTUv")
LONG_WITH_VALUE = {"command", "dbname", "file", "field-separator", "host", "log-file",
                   "output", "port", "pset", "record-separator", "table-attr", "username",
                   "set", "variable"}
OPS = {"|", "||", "&&", ";", "(", ")", "&", "{", "}", "`", "\n", "$("}


# ---------------------------------------------------------------- tokenizing

def tokenize(text: str, starts: list[int] | None = None) -> list[tuple[str, str]]:
    """Shell-ish tokens: ("w", word) or ("op", operator). Quotes are removed; a
    backslash-newline joins lines; $( inside double quotes is kept in the word and
    scanned again by commands_in_text."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(text)
    word: list[str] = []
    in_word = False

    word_start = 0

    def flush():
        nonlocal word, in_word
        if in_word:
            out.append(("w", "".join(word)))
            if starts is not None:
                starts.append(word_start)
        word, in_word = [], False

    def op(v: str, at: int):
        out.append(("op", v))
        if starts is not None:
            starts.append(at)

    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            if text[i + 1] == "\n":
                i += 2
                continue
            word.append(text[i + 1])
            word_start = word_start if in_word else i
            in_word = True
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            j = n if j < 0 else j
            word.append(text[i + 1:j])
            word_start = word_start if in_word else i
            in_word = True
            i = j + 1
            continue
        if c == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            word.append("".join(buf))
            word_start = word_start if in_word else i
            in_word = True
            i = j + 1
            continue
        if c == "$" and text.startswith("$(", i) and not text.startswith("$((", i):
            flush()
            op("$(", i)
            i += 2
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "#" and not in_word:
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        two = text[i:i + 2]
        if two in ("||", "&&", "<<", ">>"):
            flush()
            op(two, i)
            i += 2
            continue
        if c in "|;&(){}`\n<>":
            flush()
            op(c, i)
            i += 1
            continue
        word.append(c)
        word_start = word_start if in_word else i
        in_word = True
        i += 1
    flush()
    return out


def commands_in_text(text: str) -> list[dict]:
    """Every psql command in a piece of shell text: prefix words, the psql word, args."""
    starts: list[int] = []
    toks = tokenize(text, starts)
    found = []
    for k, (kind, val) in enumerate(toks):
        if kind == "w" and val != "psql" and "psql" in val and "$(" in val:
            for cmd in commands_in_text(val[val.index("$(") + 2:]):
                cmd["offset"] += text.count("\n", 0, starts[k])
                found.append(cmd)
            continue
        if kind != "w" or Path(val).name != "psql" or "/" in val and not val.endswith("/psql"):
            continue
        start = k
        while start > 0 and toks[start - 1][0] == "w":
            start -= 1
        prefix = [v for _, v in toks[start:k]]
        before = [v for _, v in toks[max(0, start - 2):start]]
        args = []
        m = k + 1
        while m < len(toks):
            kd, v = toks[m]
            if kd == "op":
                if v in ("<", ">", ">>", "<<"):
                    m += 2  # the redirection's target
                    continue
                break
            if v.isdigit() and m + 1 < len(toks) and toks[m + 1][1] in ("<", ">", ">>"):
                m += 1
                continue
            args.append(v)
            m += 1
        array = len(before) == 2 and before[1] == "(" and before[0].endswith("=")
        func = any(b == "{" for b in before) and "()" in text
        found.append({"prefix": prefix, "args": args, "wrapper_hint": array, "func_hint": func,
                      "offset": text.count("\n", 0, starts[k])})
    return found


# ---------------------------------------------------------------- judging

def parse_psql_args(args: list[str]) -> dict:
    user = db = None
    positional = []
    passthrough = False
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("$@", "$*"):
            passthrough = True
        elif a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name in LONG_WITH_VALUE and not eq:
                val = args[i + 1] if i + 1 < len(args) else ""
                i += 1
            if name == "username":
                user = val
            elif name == "dbname":
                db = val
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                ch = a[j]
                if ch in SHORT_WITH_VALUE:
                    val = a[j + 1:]
                    if not val:
                        val = args[i + 1] if i + 1 < len(args) else ""
                        i += 1
                    if ch == "U":
                        user = val
                    elif ch == "d":
                        db = val
                    break
                j += 1
        else:
            positional.append(a)
        i += 1
    if db is None and positional:
        db = positional[0]
    if user is None and len(positional) > 1:
        user = positional[1]
    return {"user": user, "db": db, "passthrough": passthrough}


def is_var(v: str) -> bool:
    return "\x00V" in v or "$" in v or "{{" in v


def docker_exec_opts(prefix: list[str]) -> dict:
    """User, env and env-file of a docker exec prefix."""
    res = {"user": None, "env": [], "env_file": False, "container": ""}
    if "exec" not in prefix:
        res["env"] = [p for p in prefix if "=" in p and not p.startswith("-")]
        return res
    i = prefix.index("exec") + 1
    while i < len(prefix):
        p = prefix[i]
        if p in ("-u", "--user"):
            res["user"] = prefix[i + 1] if i + 1 < len(prefix) else ""
            i += 2
            continue
        if p.startswith("--user="):
            res["user"] = p.split("=", 1)[1]
        elif p.startswith("-u") and len(p) > 2:
            res["user"] = p[2:]
        elif p in ("-e", "--env"):
            if i + 1 < len(prefix):
                res["env"].append(prefix[i + 1])
            i += 2
            continue
        elif p.startswith("--env="):
            res["env"].append(p.split("=", 1)[1])
        elif p == "--env-file":
            res["env_file"] = True
            i += 2
            continue
        elif p.startswith("--env-file="):
            res["env_file"] = True
        elif p in ("-w", "--workdir"):
            i += 2
            continue
        elif not p.startswith("-"):
            res["container"] = p
            break
        i += 1
    res["env"] += [p for p in prefix[:prefix.index("exec")] if "=" in p and not p.startswith("-")]
    return res


def judge(prefix: list[str], args: list[str], wrapper: bool, source_text: str,
          allowed: dict[str, set[str]]) -> tuple[bool, str, str]:
    """(applies, verdict, database) for one psql command. verdict is '' when it passes."""
    p = parse_psql_args(args)
    dx = docker_exec_opts(prefix)
    env = dx["env"] + [a for a in prefix if a.startswith("PGUSER=") or a.startswith("PGOPTIONS=")]
    user = p["user"]
    if user is None:
        for e in env:
            if e.startswith("PGUSER="):
                user = e.split("=", 1)[1]
    if user is None and dx["user"] is not None:
        user = dx["user"]
    if user is None:
        return False, "", ""
    if not (user == "postgres" or is_var(user)):
        return False, "", ""
    carries = any(OPTION_RE.search(e) for e in env + prefix + args)
    if not carries and dx["env_file"] and OPTION_RE.search(source_text):
        carries = True
    db = p["db"]
    cluster_dbs = allowed.get(cluster_of(dx["container"]), set())
    if db is None:
        if wrapper or p["passthrough"]:
            return True, "" if carries else "a wrapper that its callers give a database", "(wrapper)"
        return True, "", "(default)"
    shown = "(variable)" if is_var(db) else db
    if not is_var(db) and (db in ALWAYS_ALLOWED or db in cluster_dbs):
        return True, "", shown
    return True, "" if carries else f"database {shown}", shown


_CLUSTERS: list[tuple[str, list[str], set[str], bool]] = []


def cluster_of(container: str) -> str:
    default = ""
    for name, matches, _dbs, is_default in _CLUSTERS:
        if any(m in container for m in matches):
            return name
        if is_default:
            default = name
    return default


def load_databases(repo: Path) -> dict[str, set[str]]:
    import yaml
    doc = yaml.safe_load((repo / DATABASES_FILE).read_text(encoding="utf-8"))
    _CLUSTERS.clear()
    out = {}
    for name, c in (doc.get("clusters") or {}).items():
        dbs = set((c.get("databases") or {}).keys())
        for d, why in (c.get("databases") or {}).items():
            if not isinstance(why, str) or not why.strip():
                raise ValueError(f"{DATABASES_FILE}: {name}.{d} has no reason")
        _CLUSTERS.append((name, list(c.get("containers") or []), dbs, bool(c.get("default"))))
        out[name] = dbs
    if not any(c[3] for c in _CLUSTERS):
        raise ValueError(f"{DATABASES_FILE}: no cluster is marked default")
    return out


# ---------------------------------------------------------------- sources

def yaml_loader():
    import yaml

    class L(yaml.SafeLoader):
        pass
    for tag in ("!unsafe", "!vault"):
        L.add_constructor(tag, lambda ld, node: ld.construct_scalar(node))
    return L


def scan_yaml(text: str):
    """(line, kind, payload, key) for every psql list and every string naming psql."""
    import yaml
    try:
        roots = list(yaml.compose_all(text, Loader=yaml_loader()))
    except yaml.YAMLError:
        roots = None
    if roots is None:
        yield from scan_text(text)
        return

    def walk(node, key):
        if isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                walk(v, getattr(k, "value", None))
        elif isinstance(node, yaml.SequenceNode):
            items = [i.value if isinstance(i, yaml.ScalarNode) else VAR for i in node.value]
            if any(isinstance(i, str) and Path(i).name == "psql" for i in items):
                yield_list.append((node.start_mark.line + 1, items, key))
            for i in node.value:
                walk(i, key)
        elif isinstance(node, yaml.ScalarNode) and isinstance(node.value, str):
            if PSQL_WORD.search(node.value) and node.tag != "tag:yaml.org,2002:null":
                yield_text.append((node.start_mark.line + 1, node.value, node.style))
    yield_list: list = []
    yield_text: list = []
    for r in roots:
        if r is not None:
            walk(r, None)
    for line, items, key in yield_list:
        items = [var_sub(i) if isinstance(i, str) else VAR for i in items]
        k = next(n for n, i in enumerate(items) if Path(i).name == "psql")
        yield line, items[:k], items[k + 1:], key != "argv"
    for line, value, style in yield_text:
        first = line + (1 if style in ("|", ">") else 0)
        for cmd in commands_in_text(JINJA_STMT.sub("", var_sub(value))):
            yield first + (cmd["offset"] if style == "|" else 0), cmd["prefix"], cmd["args"], \
                cmd["wrapper_hint"] or cmd["func_hint"]


def scan_text(text: str):
    clean = JINJA_STMT.sub("", var_sub(text))
    for cmd in commands_in_text(clean):
        yield 1 + cmd["offset"], cmd["prefix"], cmd["args"], cmd["wrapper_hint"] or cmd["func_hint"]


def scan_python(text: str):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        yield from scan_text(text)
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            items = [e.value if isinstance(e, ast.Constant) and isinstance(e.value, str) else VAR
                     for e in node.elts]
            if "psql" in items:
                k = items.index("psql")
                yield node.lineno, items[:k], items[k + 1:], False
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and PSQL_WORD.search(node.value):
            for cmd in commands_in_text(node.value):
                yield node.lineno + cmd["offset"], cmd["prefix"], cmd["args"], cmd["wrapper_hint"] or cmd["func_hint"]


def files_in_scope(repo: Path):
    for top in SCOPE:
        for dirpath, dirnames, files in os.walk(repo / top):
            dirnames[:] = sorted(d for d in dirnames if d != "tests")
            for f in sorted(files):
                if f.endswith(".md"):
                    continue
                yield Path(dirpath) / f


def check(repo: Path, report: bool = False) -> tuple[list[str], int]:
    allowed = load_databases(repo)
    problems, seen = [], 0
    for f in files_in_scope(repo):
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if not PSQL_WORD.search(text):
            continue
        rel = f.relative_to(repo)
        if f.suffix in (".yml", ".yaml"):
            cmds = scan_yaml(text)
        elif f.suffix == ".py":
            cmds = scan_python(text)
        else:
            cmds = scan_text(text)
        lines = text.splitlines()
        for line, prefix, args, wrapper in cmds:
            applies, verdict, db = judge(prefix, args, wrapper, text, allowed)
            if not applies:
                continue
            seen += 1
            state = "FAIL" if verdict else "ok"
            if verdict:
                named = marker_dbs(lines, line, f.suffix in (".yml", ".yaml"))
                if named is not None:
                    cluster = allowed.get(cluster_of(docker_exec_opts(prefix)["container"]), set())
                    unlisted = [d for d in named if d not in cluster]
                    if not named:
                        verdict = "a psql-search-path marker that names no database"
                    elif unlisted:
                        verdict = f"a psql-search-path marker naming {', '.join(unlisted)}, not listed for its cluster"
                    elif not db.startswith("(") and db not in named:
                        verdict = f"database {db}, which its psql-search-path marker does not name"
                    else:
                        verdict, state = "", "ok (marker: only " + ", ".join(named) + ")"
            if report:
                print(f"  {rel}:{line}: {db}: {state}")
            if verdict:
                problems.append(f"{rel}:{line}: psql as postgres, {verdict}, without "
                                f"PGOPTIONS=-c {OPTION_VALUE} in the same command")
    return problems, seen


MARKER = re.compile(r"psql-search-path:\s*only\s+([a-z0-9_]+(?:\s*,\s*[a-z0-9_]+)*)?")
TASK_START = re.compile(r"^\s*-\s+name:")


def marker_dbs(lines: list[str], line: int, is_yaml: bool) -> list[str] | None:
    """The databases a `psql-search-path: only <db>[, <db>]` comment names for the command
    at `line`, or None when it has none. The comment sits in the command's own YAML task
    (or the comment lines just above the task), or, in other files, in the lines above the
    command up to the nearest blank line. Each name must be listed for the cluster."""
    i = min(line, len(lines)) - 1
    passed_task_start = False
    for _ in range(80):
        if i < 0:
            return None
        text = lines[i]
        m = MARKER.search(text) if text.lstrip().startswith("#") or " # " in text else None
        if m:
            return [d.strip() for d in (m.group(1) or "").split(",") if d.strip()]
        if is_yaml:
            if passed_task_start and not text.lstrip().startswith("#"):
                return None
            if TASK_START.match(text):
                passed_task_start = True
        elif not text.strip():
            return None
        i -= 1
    return None


# ---------------------------------------------------------------- self-test

DB_LIST = """clusters:
  postgres-a:
    default: true
    containers: [postgres-a]
    databases:
      netbird: made by postgres
      kratos: made by postgres
  operator-idp-postgres:
    containers: [operator-idp, operator_idp]
    databases: {}
"""


def self_test() -> int:
    opt = "PGOPTIONS=-c search_path=pg_catalog,pg_temp"
    cases = [
        # (what, file name, content, findings wanted)
        ("argv list, login-owned database", "r/tasks/a.yml",
         "- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, portal_registry, -tAc, 'SELECT 1']\n", 1),
        ("argv list, templated database", "r/tasks/a.yml",
         "- name: a\n  ansible.builtin.command:\n    argv:\n      - docker\n      - exec\n      - postgres-a\n      - psql\n      - -U\n      - postgres\n      - -d\n      - \"{{ item }}\"\n      - -tAc\n      - SELECT 1\n", 1),
        ("argv list carrying the option", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt}', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
        ("env file written with the option", "r/tasks/a.yml",
         f"- ansible.builtin.copy:\n    dest: /x\n    content: \"PGPASSWORD=x\\n{opt}\\n\"\n- ansible.builtin.command:\n    argv: [docker, exec, --env-file, /x, postgres-a, psql, -U, postgres, -d, '{{{{ db }}}}', -c, 'SELECT 1']\n", 0),
        ("env file without the option", "r/tasks/a.yml",
         "- ansible.builtin.copy:\n    dest: /x\n    content: \"PGPASSWORD=x\\n\"\n- ansible.builtin.command:\n    argv: [docker, exec, --env-file, /x, postgres-a, psql, -U, postgres, -d, '{{ db }}', -c, 'SELECT 1']\n", 1),
        ("listed database", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, netbird, -tAc, 'SELECT 1']\n", 0),
        ("listed name on another cluster", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, '{{ operator_idp_pg_container_name }}', psql, -U, postgres, -d, netbird, -tAc, 'SELECT 1']\n", 1),
        ("postgres database", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, postgres, -tAc, 'SELECT 1']\n", 0),
        ("no database, a direct call", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -tAc, 'SELECT 1']\n", 0),
        ("another login", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, portal, -d, portal_registry, -tAc, 'SELECT 1']\n", 0),
        ("docker exec -u postgres, no -U", "r/tasks/a.yml",
         "- ansible.builtin.command:\n    argv: [docker, exec, -u, postgres, postgres-a, psql, -X, -d, portal_registry, -tAc, 'SELECT 1']\n", 1),
        ("YAML list in a variable (wrapper)", "r/tasks/a.yml",
         "- ansible.builtin.set_fact:\n    _p: [docker, exec, -u, postgres, c, psql, -X, -U, postgres]\n- ansible.builtin.command:\n    argv: \"{{ _p + ['-d', item] }}\"\n", 1),
        ("YAML list in a variable with the option", "r/tasks/a.yml",
         f"- ansible.builtin.set_fact:\n    _p: [docker, exec, -e, '{opt}', -u, postgres, c, psql, -X, -U, postgres]\n", 0),
        ("shell cmd, positional database", "r/tasks/a.yml",
         "- ansible.builtin.shell:\n    cmd: docker exec postgres-a psql -U postgres portal_registry -tAc 'SELECT 1'\n", 1),
        ("shell block, continuation lines", "r/tasks/a.yml",
         "- ansible.builtin.shell:\n    cmd: |\n      set -eu\n      x=$(docker exec -u postgres \"$C\" \\\n        psql -X -U postgres -d \"$db\" -tAc 'SELECT 1')\n", 1),
        ("bash array (wrapper)", "r/files/a.sh",
         "#!/bin/bash\nP=(docker exec -u postgres \"$C\" psql -X -U postgres -tA)\n\"${P[@]}\" -d \"$db\" -c 'SELECT 1'\n", 1),
        ("bash array with the option", "r/files/a.sh",
         f"#!/bin/bash\nP=(docker exec -e '{opt}' -u postgres \"$C\" psql -X -U postgres -tA)\n", 0),
        ("shell function with \"$@\"", "r/files/a.sh",
         "#!/bin/bash\nq() { docker exec -u postgres \"$C\" psql -U postgres -X \"$@\"; }\nq -d \"$1\" -c 'SELECT 1'\n", 1),
        ("shell function with \"$@\" and the option", "r/files/a.sh",
         f"#!/bin/bash\nq() {{ docker exec -e \"{opt}\" -u postgres \"$C\" psql -U postgres -X \"$@\"; }}\n", 0),
        ("PGOPTIONS assignment before psql", "r/files/a.sh",
         f"#!/bin/bash\nout=$(PGPASSWORD=\"$pw\" {opt.split('=')[0]}='-c {OPTION_VALUE}' psql -h h -U \"$user\" -d \"$db\" -c 'SELECT 1')\n", 0),
        ("variable user, variable database", "r/files/a.sh",
         "#!/bin/bash\nout=$(PGPASSWORD=\"$pw\" psql -h h -U \"$user\" -d \"$db\" -c 'SELECT 1')\n", 1),
        ("PGUSER=postgres", "r/files/a.sh",
         "#!/bin/bash\nPGUSER=postgres psql -d portal_registry -c 'SELECT 1'\n", 1),
        ("$(...) inside double quotes", "r/files/a.sh",
         "#!/bin/bash\nn=\"$(docker exec c psql -U postgres -d \"$db\" -tAc 'SELECT 1')\"\n", 1),
        ("template database variable", "r/templates/a.sh.j2",
         "#!/bin/sh\ndocker exec {{ c }} psql -U postgres -d {{ db }} -c 'SELECT 1'\n", 1),
        ("python list", "r/files/a.py",
         "import subprocess\nsubprocess.run(['docker', 'exec', 'c', 'psql', '-U', 'postgres', '-d', db])\n", 1),
        ("python list, listed database", "r/files/a.py",
         "import subprocess\nsubprocess.run(['docker', 'exec', 'postgres-a', 'psql', '-U', 'postgres', '-d', 'netbird'])\n", 0),
        ("marker naming listed databases", "r/tasks/a.yml",
         "- name: a\n  # psql-search-path: only netbird, kratos — the database's own path\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, '{{ item }}', -c, 'SELECT 1']\n", 0),
        ("marker above the task", "r/tasks/a.yml",
         "# psql-search-path: only netbird — the database's own path\n- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, '{{ item }}', -c, 'SELECT 1']\n", 0),
        ("marker naming an unlisted database", "r/tasks/a.yml",
         "- name: a\n  # psql-search-path: only portal_registry — x\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, '{{ item }}', -c, 'SELECT 1']\n", 1),
        ("marker naming no database", "r/tasks/a.yml",
         "- name: a\n  # psql-search-path: only\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, '{{ item }}', -c, 'SELECT 1']\n", 1),
        ("marker without the literal database", "r/tasks/a.yml",
         "- name: a\n  # psql-search-path: only netbird — x\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("marker on another cluster", "r/tasks/a.yml",
         "- name: a\n  # psql-search-path: only kratos — x\n  ansible.builtin.command:\n    argv: [docker, exec, '{{ operator_idp_pg_container_name }}', psql, -U, postgres, -d, '{{ item }}', -c, 'SELECT 1']\n", 1),
        ("marker above a shell line", "r/files/a.sh",
         "#!/bin/bash\n# psql-search-path: only netbird — x\ndocker exec postgres-a psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 0),
        ("marker beyond a blank line", "r/files/a.sh",
         "#!/bin/bash\n# psql-search-path: only netbird — x\n\ndocker exec postgres-a psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 1),
        ("under tests/ is not read", "r/tests/a.sh",
         "#!/bin/bash\ndocker exec c psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 0),
        ("a .md file is not read", "r/README.md",
         "docker exec c psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 0),
    ]
    failures = []
    for what, name, content, want in cases:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "ops/ci").mkdir(parents=True)
            (repo / DATABASES_FILE).write_text(DB_LIST)
            f = repo / "ops/ansible/roles" / name
            f.parent.mkdir(parents=True)
            f.write_text(content)
            problems, _ = check(repo)
            if len(problems) != want:
                failures.append(f"{what}: {len(problems)} finding(s), want {want}: {problems}")
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        (repo / "ops/ci").mkdir(parents=True)
        (repo / DATABASES_FILE).write_text("clusters:\n  a:\n    default: true\n    databases:\n      netbird: ''\n")
        try:
            check(repo)
        except ValueError:
            pass  # refused, as it must be
        else:
            failures.append("a listed database with no reason: accepted")
    for f in failures:
        print(f"  FAIL {f}")
    if failures:
        print(f"check-postgres-psql-search-path: self-test FAILED ({len(failures)})")
        return 1
    print(f"check-postgres-psql-search-path: self-test passed ({len(cases) + 1} cases)")
    return 0


def main(argv: list[str]) -> int:
    try:
        import yaml  # noqa: F401
    except ImportError as e:
        print(f"check-postgres-psql-search-path: missing dependency: {e}", file=sys.stderr)
        return 2
    if argv[1:] == ["--self-test"]:
        return self_test()
    report = argv[1:] == ["--report"]
    try:
        problems, seen = check(REPO, report)
    except (OSError, ValueError) as e:
        print(f"check-postgres-psql-search-path: {e}", file=sys.stderr)
        return 2
    if seen == 0:
        print("check-postgres-psql-search-path: no psql command run as postgres found; refusing to report clean",
              file=sys.stderr)
        return 2
    for p in problems:
        print(p)
    if problems:
        print(f"check-postgres-psql-search-path: {len(problems)} of {seen} psql command(s) run as postgres "
              f"need PGOPTIONS=-c {OPTION_VALUE} (and schema-qualified SQL); see {DATABASES_FILE}")
        return 1
    print(f"check-postgres-psql-search-path: PASS, {seen} psql command(s) run as postgres: each names postgres, "
          f"template1 or a listed database, or starts with search_path pg_catalog, pg_temp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
