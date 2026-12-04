#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-postgres-psql-search-path: queries run as postgres resolve names only from pg_catalog.

A psql session run as postgres in a database resolves unqualified names (functions,
aggregates, operators, tables) through that database's search_path. The owner of a
database sets its search_path and owns its public schema. So a psql run as postgres in
a database that another login owns, or in a database named by a variable, starts its
session with

    PGOPTIONS=-c search_path=pg_catalog,pg_temp
              -c restrict_nonsystem_relation_kind=view,foreign-table
              -c standard_conforming_strings=on
              -c role=none

(startup options, which win over the database's own settings; one line in practice) and
names every object outside pg_catalog with its schema (public.accounts,
spock.subscription). The session reads no view or foreign table outside the system
catalogs, reads a backslash in a string literal as itself, and runs as the user it
connected as, whatever role setting the database carries.

This check reads every file under ops/ansible, ops/postgres, ops/scripts, ops/relay,
ops/e2e and ops/goat-id-console/scripts (not tests/ directories, test_*.py or *.md) and refuses a
psql command run as postgres that:
  - names a database (-d, --dbname or the first positional argument) other than
    postgres, template1 or a database listed in ops/ci/postgres-search-path-databases.yaml
    for its cluster, or names one through a variable, or
  - is a wrapper that names no database because its callers add one: a shell function
    or bash array, a command ending in "$@", or a YAML list kept in a variable,
and does not carry all four options in the same command: a PGOPTIONS=... assignment or
docker exec -e argument (text inside the SQL does not count), or a docker exec --env-file
whose file the same source writes with that line (a comment does not count).

A session that must read an extension's own view (spock.tables, which the
restrict option refuses) may leave restrict_nonsystem_relation_kind out only where
`view_listings` in the database list names its file with the exact SQL of that
listing and a reason, and only when the command's one -c argument is that SQL,
character for character, and it gives psql no file input (-f, --file). An option
name is read as the server reads it, in any case and with '-' for '_'
(Search-Path= is search_path=). Where an option is given more than once in a
command, the last setting is the one the session gets, and the one checked.

It also refuses, whatever the option:
  - a psql run as postgres that reads a pg_restore or pg_dump stream: a restore
    switches (\\connect) to each database it creates. Such a command is accepted only
    where the database list's `restores` names its file.
  - an Ansible community.postgresql module run as postgres (login_user postgres, a
    variable, or none given) in a database that is not listed, unless its task's
    environment sets PGOPTIONS with the option.

"Run as postgres": -U postgres (or --username), PGUSER=postgres (also from the env file),
docker exec -u postgres, sudo -u postgres or an Ansible become_user postgres with no -U,
or a user given by a variable (which may be postgres). A variable user that the code
itself refuses to be postgres carries a `psql-search-path: not postgres — <reason>`
comment; that comment is ignored on a command that names postgres literally.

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
SCOPE = ("ops/ansible", "ops/postgres", "ops/scripts", "ops/relay", "ops/e2e", "ops/goat-id-console/scripts")
DATABASES_FILE = "ops/ci/postgres-search-path-databases.yaml"
ALWAYS_ALLOWED = {"postgres", "template1"}
OPTION_VALUE = "search_path=pg_catalog,pg_temp"
RESTRICT_VALUE = "restrict_nonsystem_relation_kind=view,foreign-table"
OPTION_PARTS = (OPTION_VALUE, RESTRICT_VALUE, "standard_conforming_strings=on", "role=none")
OPTIONS_TEXT = " ".join("-c " + o for o in OPTION_PARTS)
# The option as a line of an env file: a line of its own, in the source's text.
ENV_FILE_LINE = re.compile(r"(?:^|\\n|[\s\"'])PGOPTIONS=(-c " + re.escape(OPTION_VALUE) + r"[^\"'\n\\]*)(?:\\n|[\"']|$)")
# Views an extension installs; a non-system view, so the restrict option refuses them.
EXTENSION_VIEWS = re.compile(r"\bspock\.(?:tables|lag_tracker|channel_summary_stats|channel_table_stats)\b")
# One option setting in a PGOPTIONS value: -c name=value, -cname=value or --name=value.
OPTION_SETTING = re.compile(r"(?:-c\s*|--)([A-Za-z_][\w.-]*)=(\S+)")


def option_name(key: str) -> str:
    """An option name as the server reads it: case folded, '-' as '_'."""
    return key.lower().replace("-", "_")


def missing_options(values) -> list[str] | None:
    """The options a PGOPTIONS value lacks, for the best of `values`; None when none
    of them carries the search_path option at all."""
    best = None
    path_key, path_val = OPTION_VALUE.split("=", 1)
    for v in values:
        settings = [(option_name(k), val.rstrip("'\"")) for k, val in OPTION_SETTING.findall(v)]
        if (path_key, path_val) not in settings:
            continue
        # a later setting of the same option wins (-c role=none -c role=x runs as x)
        last: dict[str, str] = {}
        for key, val in settings:
            last[key] = val
        m = [o for o in OPTION_PARTS if last.get(o.split("=", 1)[0]) != o.split("=", 1)[1]]
        if best is None or len(m) < len(best):
            best = m
    return best


def command_sql(args: list[str]) -> list[str] | None:
    """Every -c / --command argument of a psql argv, in order; None when the argv
    also gives a file input (-f / --file)."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            # psql takes a unique prefix of a long option name (--comm, --fil)
            if len(name) >= 3 and "command".startswith(name):
                name = "command"
            elif len(name) >= 3 and "file".startswith(name):
                name = "file"
            if name in LONG_WITH_VALUE and not eq:
                val = args[i + 1] if i + 1 < len(args) else ""
                i += 1
            if name == "command":
                out.append(val)
            elif name == "file":
                return None
        elif a.startswith("-") and len(a) > 1:
            for j in range(1, len(a)):
                if a[j] in SHORT_WITH_VALUE:
                    val = a[j + 1:]
                    if not val:
                        val = args[i + 1] if i + 1 < len(args) else ""
                        i += 1
                    if a[j] == "c":
                        out.append(val)
                    elif a[j] == "f":
                        return None
                    break
        i += 1
    return out
ENV_FILE_USER = re.compile(r"(?:^|\\n|[\s\"'])PGUSER=postgres(?:\\n|[\"']|$)")
RESTORE_WORDS = ("pg_restore", "pg_dump", "pg_dumpall")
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
        # the command feeding this one through a pipe, up to the previous operator
        piped = []
        if start > 0 and toks[start - 1] == ("op", "|"):
            b = start - 2
            while b >= 0 and not (toks[b][0] == "op" and toks[b][1] not in ("<", ">", ">>", "|")):
                if toks[b][0] == "w":
                    piped.append(toks[b][1])
                b -= 1
        found.append({"prefix": prefix, "args": args, "wrapper_hint": array, "func_hint": func,
                      "piped": piped, "offset": text.count("\n", 0, starts[k])})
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


def code_lines(text: str) -> str:
    """The source without its comment lines."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def sudo_user(prefix: list[str]) -> str | None:
    if "sudo" not in prefix:
        return None
    rest = prefix[prefix.index("sudo") + 1:]
    for i, p in enumerate(rest):
        if p in ("-u", "--user") and i + 1 < len(rest):
            return rest[i + 1]
        if p.startswith("--user="):
            return p.split("=", 1)[1]
        if p.startswith("-u") and len(p) > 2:
            return p[2:]
    return "root"


def judge(prefix: list[str], args: list[str], wrapper: bool, source_text: str,
          allowed: dict[str, set[str]], become: str | None = None,
          piped: list[str] | None = None) -> tuple[bool, str, str]:
    """(applies, verdict, database) for one psql command. verdict is '' when it passes."""
    p = parse_psql_args(args)
    dx = docker_exec_opts(prefix)
    env = dx["env"] + [a for a in prefix if a.startswith("PGUSER=") or a.startswith("PGOPTIONS=")]
    code = code_lines(source_text)
    user = p["user"]
    if user is None:
        for e in env:
            if e.startswith("PGUSER="):
                user = e.split("=", 1)[1]
    if user is None and dx["env_file"] and ENV_FILE_USER.search(code):
        user = "postgres"
    if user is None and dx["user"] is not None:
        user = dx["user"]
    if user is None:
        user = sudo_user(prefix)
    if user is None and become is not None:
        user = become
    if user is None:
        return False, "", ""
    if not (user == "postgres" or is_var(user)):
        return False, "", ""
    # the option counts only where it reaches the session: an environment
    # assignment or docker exec -e, never text inside the SQL argument
    values = [e.split("=", 1)[1] for e in env if e.startswith("PGOPTIONS=")]
    if dx["env_file"]:
        values += ENV_FILE_LINE.findall(code)
    missing = missing_options(values)
    LAST["missing"] = missing
    carries = missing == []
    db = p["db"]
    if any(Path(w).name in RESTORE_WORDS for w in piped or []):
        return True, "a restore stream", "(restore)"
    cluster_dbs = allowed.get(cluster_of(dx["container"]), set())
    if db is None:
        if wrapper or p["passthrough"]:
            return True, "" if carries else "a wrapper that its callers give a database", "(wrapper)"
        return True, "", "(default)"
    shown = "(variable)" if is_var(db) else db
    if not is_var(db) and (db in ALWAYS_ALLOWED or db in cluster_dbs):
        return True, "", shown
    return True, "" if carries else f"database {shown}", shown


LAST: dict = {"missing": None}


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
    RESTORES.clear()
    for path, why in (doc.get("restores") or {}).items():
        if not isinstance(why, str) or not why.strip():
            raise ValueError(f"{DATABASES_FILE}: restores.{path} has no reason")
        RESTORES[path] = why.strip()
    VIEW_LISTINGS.clear()
    for path, entry in (doc.get("view_listings") or {}).items():
        if not isinstance(entry, dict):
            raise ValueError(f"{DATABASES_FILE}: view_listings.{path} needs sql and why")
        sql, why = entry.get("sql"), entry.get("why")
        if not isinstance(why, str) or not why.strip():
            raise ValueError(f"{DATABASES_FILE}: view_listings.{path} has no reason")
        if not isinstance(sql, str) or not EXTENSION_VIEWS.search(sql):
            raise ValueError(f"{DATABASES_FILE}: view_listings.{path}.sql names no extension view")
        VIEW_LISTINGS[path] = (sql, why.strip())
    return out


# ---------------------------------------------------------------- sources

def yaml_loader():
    import yaml

    class L(yaml.SafeLoader):
        pass
    for tag in ("!unsafe", "!vault"):
        L.add_constructor(tag, lambda ld, node: ld.construct_scalar(node))
    return L


PG_MODULE = re.compile(r"^(?:community\.postgresql\.)?postgresql_\w+$")


def scan_yaml(text: str):
    """(line, prefix, args, wrapper, extra) for every psql list and every string naming
    psql; extra carries become_user, the pipe feeding the command, and for a
    community.postgresql module its task's settings."""
    import yaml
    try:
        roots = list(yaml.compose_all(text, Loader=yaml_loader()))
    except yaml.YAMLError:
        roots = None
    if roots is None:
        yield from scan_text(text)
        return

    def scalar(node):
        return node.value if isinstance(node, yaml.ScalarNode) else (VAR if node is not None else None)

    def walk(node, key, become):
        if isinstance(node, yaml.MappingNode):
            keys = {getattr(k, "value", None): v for k, v in node.value}
            if "become_user" in keys:
                bu = scalar(keys["become_user"])
                become = var_sub(bu) if isinstance(bu, str) else VAR
            for k, v in node.value:
                name = getattr(k, "value", None)
                if isinstance(name, str) and PG_MODULE.match(name) and isinstance(v, yaml.MappingNode):
                    margs = {getattr(a, "value", None): scalar(b) for a, b in v.value}
                    env = keys.get("environment")
                    env_text = yaml.serialize(env) if env is not None else ""
                    modules.append((v.start_mark.line + 1, name, margs, env_text, become))
                walk(v, name, become)
        elif isinstance(node, yaml.SequenceNode):
            items = [i.value if isinstance(i, yaml.ScalarNode) else VAR for i in node.value]
            if any(isinstance(i, str) and Path(i).name == "psql" for i in items):
                yield_list.append((node.start_mark.line + 1, items, key, become))
            for i in node.value:
                walk(i, key, become)
        elif isinstance(node, yaml.ScalarNode) and isinstance(node.value, str):
            if PSQL_WORD.search(node.value) and node.tag != "tag:yaml.org,2002:null":
                yield_text.append((node.start_mark.line + 1, node.value, node.style, become))
    yield_list: list = []
    yield_text: list = []
    modules: list = []
    for r in roots:
        if r is not None:
            walk(r, None, None)
    for line, items, key, become in yield_list:
        items = [var_sub(i) if isinstance(i, str) else VAR for i in items]
        k = next(n for n, i in enumerate(items) if Path(i).name == "psql")
        yield line, items[:k], items[k + 1:], key != "argv", {"become": become}
    for line, value, style, become in yield_text:
        first = line + (1 if style in ("|", ">") else 0)
        for cmd in commands_in_text(JINJA_STMT.sub("", var_sub(value))):
            yield first + (cmd["offset"] if style == "|" else 0), cmd["prefix"], cmd["args"], \
                cmd["wrapper_hint"] or cmd["func_hint"], {"become": become, "piped": cmd["piped"]}
    for line, name, margs, env_text, become in modules:
        yield line, None, None, False, {"module": name, "margs": margs, "env": env_text, "become": become}


def scan_text(text: str):
    clean = JINJA_STMT.sub("", var_sub(text))
    for cmd in commands_in_text(clean):
        yield 1 + cmd["offset"], cmd["prefix"], cmd["args"], cmd["wrapper_hint"] or cmd["func_hint"], \
            {"piped": cmd["piped"]}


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
                yield node.lineno, items[:k], items[k + 1:], False, {}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and PSQL_WORD.search(node.value):
            for cmd in commands_in_text(node.value):
                yield node.lineno + cmd["offset"], cmd["prefix"], cmd["args"], cmd["wrapper_hint"] or cmd["func_hint"], \
                    {"piped": cmd["piped"]}


def files_in_scope(repo: Path):
    for top in SCOPE:
        for dirpath, dirnames, files in os.walk(repo / top):
            dirnames[:] = sorted(d for d in dirnames if d not in ("tests", "node_modules"))
            for f in sorted(files):
                if f.endswith(".md") or (f.startswith("test_") and f.endswith(".py")):
                    continue
                yield Path(dirpath) / f


def judge_module(extra: dict, allowed: dict[str, set[str]]) -> tuple[bool, str, str]:
    """A community.postgresql module task: login_user defaults to postgres."""
    m = extra["margs"]
    user = m.get("login_user") or m.get("login") or extra.get("become") or "postgres"
    if not (user == "postgres" or is_var(user)):
        return False, "", ""
    db = m.get("db") or m.get("login_db") or m.get("database")
    if db is None:
        return True, "", "(default)"
    shown = "(variable)" if is_var(db) else db
    if not is_var(db) and (db in ALWAYS_ALLOWED or db in allowed.get(cluster_of(""), set())):
        return True, "", shown
    # the serialized environment folds a long value onto indented lines
    env = re.sub(r"\n[ \t]+", " ", extra.get("env", ""))
    values = re.findall(r"PGOPTIONS['\"]?\s*[:=]\s*['\"]?([^\n]*)", env)
    missing = missing_options(values)
    LAST["missing"] = missing
    return True, "" if missing == [] else f"{extra['module']} in database {shown}", shown


def check(repo: Path, report: bool = False) -> tuple[list[str], int]:
    allowed = load_databases(repo)
    restores = RESTORES.copy()
    listings = VIEW_LISTINGS.copy()
    problems, seen = [], 0
    for f in files_in_scope(repo):
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if not PSQL_WORD.search(text) and "postgresql_" not in text:
            continue
        rel = f.relative_to(repo)
        if f.suffix in (".yml", ".yaml"):
            cmds = scan_yaml(text)
        elif f.suffix == ".py":
            cmds = scan_python(text)
        else:
            cmds = scan_text(text)
        lines = text.splitlines()
        for line, prefix, args, wrapper, extra in cmds:
            LAST["missing"] = None
            if "module" in extra:
                applies, verdict, db = judge_module(extra, allowed)
                prefix = []
            else:
                applies, verdict, db = judge(prefix, args, wrapper, text, allowed,
                                             become=extra.get("become"), piped=extra.get("piped"))
            if not applies:
                continue
            seen += 1
            state = "FAIL" if verdict else "ok"
            missing = LAST["missing"]
            if verdict and missing == [RESTRICT_VALUE] and str(rel) in listings \
                    and command_sql(args or []) == [listings[str(rel)][0]]:
                verdict, state = "", "ok (view_listings: " + listings[str(rel)][1] + ")"
            if verdict and db == "(restore)":
                if str(rel) in restores:
                    verdict, state = "", "ok (restores: " + restores[str(rel)] + ")"
            elif verdict and args is not None and not literal_postgres(prefix, args, extra) \
                    and not_postgres_marker(lines, line):
                verdict, state = "", "ok (marker: not postgres)"
            if verdict and db != "(restore)":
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
            if verdict and db == "(restore)":
                problems.append(f"{rel}:{line}: psql as postgres reading a pg_restore or pg_dump stream; "
                                f"the file is not under `restores` in {DATABASES_FILE}")
            elif verdict and missing:
                problems.append(f"{rel}:{line}: psql as postgres, {verdict}, with PGOPTIONS that lacks "
                                + " ".join("-c " + o for o in missing))
            elif verdict:
                problems.append(f"{rel}:{line}: psql as postgres, {verdict}, without "
                                f"PGOPTIONS={OPTIONS_TEXT} in the same command")
    return problems, seen


MARKER = re.compile(r"psql-search-path:\s*only\s+([a-z0-9_]+(?:\s*,\s*[a-z0-9_]+)*)?")
NOT_POSTGRES = re.compile(r"psql-search-path:\s*not postgres\b\s*\S")
RESTORES: dict[str, str] = {}
VIEW_LISTINGS: dict[str, tuple[str, str]] = {}


def literal_postgres(prefix: list[str], args: list[str], extra: dict) -> bool:
    """The command names postgres itself, not through a variable."""
    return (parse_psql_args(args)["user"] == "postgres" or docker_exec_opts(prefix)["user"] == "postgres"
            or "PGUSER=postgres" in prefix or sudo_user(prefix) == "postgres"
            or extra.get("become") == "postgres")


def not_postgres_marker(lines: list[str], line: int) -> bool:
    """A `psql-search-path: not postgres — <reason>` comment in the lines above the
    command, up to the nearest blank line."""
    i = min(line, len(lines)) - 1
    while 0 <= i and lines[i].strip():
        if lines[i].lstrip().startswith("#") and NOT_POSTGRES.search(lines[i]):
            return True
        i -= 1
    return False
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
    opt = "PGOPTIONS=" + OPTIONS_TEXT
    cases = [
        # (what, file name, content, findings wanted)
        ("argv list, login-owned database", "r/tasks/a.yml",
         "- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, postgres-a, psql, -U, postgres, -d, portal_registry, -tAc, 'SELECT 1']\n", 1),
        ("argv list, templated database", "r/tasks/a.yml",
         "- name: a\n  ansible.builtin.command:\n    argv:\n      - docker\n      - exec\n      - postgres-a\n      - psql\n      - -U\n      - postgres\n      - -d\n      - \"{{ item }}\"\n      - -tAc\n      - SELECT 1\n", 1),
        ("argv list carrying the option", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt}', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
        ("argv list, role=none then a login's role", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt} -c role=lg', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 1),
        ("argv list, role=none then ROLE= a login's role", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt} -c ROLE=lg', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 1),
        ("argv list, the options with Role=none", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c Role=none', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
        ("argv list, the options with Search-Path=", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c Search-Path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
        ("argv list, the options with SEARCH_PATH=", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c SEARCH_PATH=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
        ("argv list, the options then search-path= another path", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt} -c search-path=public,pg_catalog', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 1),
        ("argv list, the options then SEARCH_PATH= another path", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, '{opt} -c SEARCH_PATH=public', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 1),
        ("argv list, a login's role then role=none", "r/tasks/a.yml",
         f"- name: a\n  ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c role=lg {OPTIONS_TEXT}', postgres-a, psql, -U, postgres, -d, '{{{{ item }}}}', -tAc, 'SELECT 1']\n", 0),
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
         f"#!/bin/bash\nout=$(PGPASSWORD=\"$pw\" {opt.split('=')[0]}='{OPTIONS_TEXT}' psql -h h -U \"$user\" -d \"$db\" -c 'SELECT 1')\n", 0),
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
        ("community.postgresql module as postgres", "r/tasks/a.yml",
         "- community.postgresql.postgresql_query:\n    login_user: postgres\n    db: portal_registry\n    query: SELECT 1\n", 1),
        ("community.postgresql module, no login_user (postgres)", "r/tasks/a.yml",
         "- community.postgresql.postgresql_query:\n    db: portal_registry\n    query: SELECT 1\n", 1),
        ("community.postgresql module with the option in its environment", "r/tasks/a.yml",
         f"- community.postgresql.postgresql_query:\n    db: portal_registry\n    query: SELECT 1\n  environment:\n    PGOPTIONS: '{OPTIONS_TEXT}'\n", 0),
        ("community.postgresql module with the search_path option alone", "r/tasks/a.yml",
         f"- community.postgresql.postgresql_query:\n    db: portal_registry\n    query: SELECT 1\n  environment:\n    PGOPTIONS: '-c {OPTION_VALUE}'\n", 1),
        ("community.postgresql module as another login", "r/tasks/a.yml",
         "- community.postgresql.postgresql_query:\n    login_user: portal\n    db: portal_registry\n    query: SELECT 1\n", 0),
        ("become_user postgres", "r/tasks/a.yml",
         "- become: true\n  become_user: postgres\n  ansible.builtin.command:\n    argv: [psql, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("sudo -u postgres", "r/files/a.sh",
         "#!/bin/bash\nsudo -u postgres psql -d portal_registry -c 'SELECT 1'\n", 1),
        ("PGUSER=postgres from the env file", "r/tasks/a.yml",
         "- ansible.builtin.copy:\n    dest: /x\n    content: \"PGUSER=postgres\\n\"\n- ansible.builtin.command:\n    argv: [docker, exec, --env-file, /x, c, psql, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("the option only inside the SQL", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, c, psql, -U, postgres, -d, portal_registry, -c, \"SELECT '{opt}'\"]\n", 1),
        ("env file, the option only in a comment", "r/tasks/a.yml",
         f"# {opt}\n- ansible.builtin.copy:\n    dest: /x\n    content: \"PGPASSWORD=x\\n\"\n- ansible.builtin.command:\n    argv: [docker, exec, --env-file, /x, c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("a restore stream into template1", "r/tasks/a.yml",
         "- ansible.builtin.shell:\n    cmd: pg_restore --create -f - < d.dump | docker exec -i -u postgres c psql -U postgres -d template1\n", 1),
        ("a variable user marked not postgres", "r/files/a.sh",
         "#!/bin/bash\n# psql-search-path: not postgres — the script refuses postgres above\ndocker exec c psql -U \"$u\" -d \"$db\" -c 'SELECT 1'\n", 0),
        ("not postgres marked on a literal postgres", "r/files/a.sh",
         "#!/bin/bash\n# psql-search-path: not postgres — wrong\ndocker exec c psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 1),
        ("under tests/ is not read", "r/tests/a.sh",
         "#!/bin/bash\ndocker exec c psql -U postgres -d \"$db\" -c 'SELECT 1'\n", 0),
        ("the search_path option alone", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE}', c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("without standard_conforming_strings", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c {RESTRICT_VALUE}', c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("without role=none", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c {RESTRICT_VALUE} -c standard_conforming_strings=on', c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("role set to a login in place of none", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c {RESTRICT_VALUE} -c standard_conforming_strings=on -c role=portal', c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("bash array without role=none", "r/files/a.sh",
         f"#!/bin/bash\nP=(docker exec -e 'PGOPTIONS=-c {OPTION_VALUE} -c {RESTRICT_VALUE} -c standard_conforming_strings=on' -u postgres \"$C\" psql -X -U postgres -tA)\n", 1),
        ("restrict option naming views only", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c restrict_nonsystem_relation_kind=view -c standard_conforming_strings=on', c, psql, -U, postgres, -d, portal_registry, -c, 'SELECT 1']\n", 1),
        ("env file with the search_path option alone", "r/tasks/a.yml",
         f"- ansible.builtin.copy:\n    dest: /x\n    content: \"PGPASSWORD=x\\nPGOPTIONS=-c {OPTION_VALUE}\\n\"\n- ansible.builtin.command:\n    argv: [docker, exec, --env-file, /x, postgres-a, psql, -U, postgres, -d, '{{{{ db }}}}', -c, 'SELECT 1']\n", 1),
        ("an extension view listing, file not under view_listings", "r/tasks/a.yml",
         f"- ansible.builtin.command:\n    argv: [docker, exec, -e, 'PGOPTIONS=-c {OPTION_VALUE} -c standard_conforming_strings=on', c, psql, -U, postgres, -d, '{{{{ db }}}}', -c, 'SELECT relid FROM spock.tables']\n", 1),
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
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        (repo / "ops/ci").mkdir(parents=True)
        (repo / DATABASES_FILE).write_text(DB_LIST + "restores:\n  ops/ansible/roles/r/tasks/a.yml: listed\n")
        f = repo / "ops/ansible/roles/r/tasks/a.yml"
        f.parent.mkdir(parents=True)
        f.write_text("- ansible.builtin.shell:\n    cmd: pg_restore -f - < d | psql -U postgres -d template1\n")
        problems, _ = check(repo)
        if problems:
            failures.append(f"a restore stream in a file under restores: {problems}")
    listing = f"PGOPTIONS=-c {OPTION_VALUE} -c standard_conforming_strings=on -c role=none"
    listed_sql = "SELECT relid FROM spock.tables WHERE set_name IS NOT NULL ORDER BY relid"
    listing_cases = [
        ("the listing in a file under view_listings, its exact SQL", [], listed_sql, listing, 0),
        ("a file under view_listings, the listing's SQL changed by one character", [],
         listed_sql.replace("relid", "relid ", 1), listing, 1),
        ("a file under view_listings, a read that names no extension view", [], "SELECT count(*) FROM public.t", listing, 1),
        ("a file under view_listings, a comment naming the view", [],
         "SELECT count(*) FROM public.ta /* spock.tables */", listing, 1),
        ("a file under view_listings, the view named in a -v argument", ["-v", "x=spock.tables"],
         "SELECT count(*) FROM public.ta", listing, 1),
        ("a file under view_listings, another extension view joined with a table", [],
         "SELECT relid FROM spock.lag_tracker, public.ta", listing, 1),
        ("a file under view_listings, the listing twice", ["-c", listed_sql], listed_sql, listing, 1),
        ("a file under view_listings, -f FILE beside the listing", ["-f", "/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, -fFILE beside the listing", ["-f/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, --file=FILE beside the listing", ["--file=/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, --file FILE beside the listing", ["--file", "/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, -f - beside the listing", ["-f", "-"], listed_sql, listing, 1),
        ("a file under view_listings, -Xf FILE beside the listing", ["-Xf", "/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, --fil=FILE beside the listing", ["--fil=/tmp/x.sql"], listed_sql, listing, 1),
        ("a file under view_listings, --comm SQL beside the listing", ["--comm", "SELECT 1"], listed_sql, listing, 1),
        ("a file under view_listings, without standard_conforming_strings", [], listed_sql,
         f"PGOPTIONS=-c {OPTION_VALUE}", 1),
        ("a file under view_listings, without role=none", [], listed_sql,
         f"PGOPTIONS=-c {OPTION_VALUE} -c standard_conforming_strings=on", 1),
        ("a file under view_listings, role=none then a login's role", [], listed_sql, listing + " -c role=portal", 1),
    ]
    for what, extra, sql, cmd_opt, want in listing_cases:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "ops/ci").mkdir(parents=True)
            (repo / DATABASES_FILE).write_text(
                DB_LIST + f"view_listings:\n  ops/ansible/roles/r/tasks/a.yml:\n    sql: \"{listed_sql}\"\n    why: listed\n")
            f = repo / "ops/ansible/roles/r/tasks/a.yml"
            f.parent.mkdir(parents=True)
            more = "".join(f"'{x}', " for x in extra)
            f.write_text(f"- ansible.builtin.command:\n    argv: [docker, exec, -e, '{cmd_opt}', c, psql, -U, postgres, "
                         f"-d, '{{{{ db }}}}', {more}-c, '{sql}']\n")
            problems, _ = check(repo)
            if len(problems) != want:
                failures.append(f"{what}: {len(problems)} finding(s), want {want}: {problems}")
    for f in failures:
        print(f"  FAIL {f}")
    if failures:
        print(f"check-postgres-psql-search-path: self-test FAILED ({len(failures)})")
        return 1
    print(f"check-postgres-psql-search-path: self-test passed ({len(cases) + 2 + len(listing_cases)} cases)")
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
              f"need PGOPTIONS={OPTIONS_TEXT} (and schema-qualified SQL); see {DATABASES_FILE}")
        return 1
    print(f"check-postgres-psql-search-path: PASS, {seen} psql command(s) run as postgres: each names postgres, "
          f"template1 or a listed database, or starts with {OPTIONS_TEXT}")
    return 0


# ---------------------------------------------------------------- whole row to text
#
# In a file holding a psql command run as postgres, a whole row turned into text by a
# cast is refused: `<alias>::text` or `CAST(<alias> AS text)` where <alias> names a
# table in a FROM or JOIN of the same file, and `ROW(...)::text`. A cast to text is
# looked up in pg_cast, which has no schema, and the owner of a table owns its row
# type and may add a cast from it. `format('%s', <row>)` gives the same text through
# the row type's output function and reads no cast. Run with the rest of the check,
# and by --self-test.

ROW_TEXT_KEYWORDS = {
    "and", "as", "cross", "except", "fetch", "for", "from", "full", "group", "having", "inner", "intersect",
    "join", "lateral", "left", "limit", "natural", "offset", "on", "only", "or", "order", "outer", "returning",
    "right", "select", "set", "tablesample", "union", "using", "values", "where", "window", "with",
}
# A lookahead, so a FROM inside a parenthesised FROM item is read too.
ROW_TEXT_ALIAS = re.compile(r"\b(?:FROM|JOIN)(?=\s+(?:ONLY\s+)?(?:[^\s,;()]|\([^()]*\))+\s+"
                            r"(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*)\b)", re.I)
ROW_TEXT_ROW = re.compile(r"\bROW\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*::\s*text\b", re.I)


def row_text_casts(text: str) -> list[tuple[int, str]]:
    """(line, text) of each whole-row cast to text in a file's SQL."""
    text = JINJA_EXPR.sub(lambda m: VAR + "\n" * m.group(0).count("\n"), text)
    aliases = {m.group(1) for m in ROW_TEXT_ALIAS.finditer(text)}
    aliases = {a for a in aliases if a.lower() not in ROW_TEXT_KEYWORDS}
    pats = [ROW_TEXT_ROW]
    if aliases:
        names = "|".join(sorted(re.escape(a) for a in aliases))
        pats.append(re.compile(r"(?<![\w.])(?:" + names + r")\s*::\s*text\b"))
        pats.append(re.compile(r"\bCAST\s*\(\s*(?:" + names + r")\s+AS\s+text\s*\)", re.I))
    found = []
    for pat in pats:
        for m in pat.finditer(text):
            found.append((1 + text.count("\n", 0, m.start()), m.group(0)))
    return sorted(found)


def check_row_text(repo: Path, report: bool = False) -> list[str]:
    allowed = load_databases(repo)
    problems = []
    for f in files_in_scope(repo):
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if not PSQL_WORD.search(text):
            continue
        if f.suffix in (".yml", ".yaml"):
            cmds = scan_yaml(text)
        elif f.suffix == ".py":
            cmds = scan_python(text)
        else:
            cmds = scan_text(text)
        as_postgres = False
        for _, prefix, args, wrapper, extra in cmds:
            if "module" in extra:
                as_postgres = as_postgres or judge_module(extra, allowed)[0]
            else:
                as_postgres = as_postgres or judge(prefix, args, wrapper, text, allowed, become=extra.get("become"),
                                                   piped=extra.get("piped"))[0]
        if not as_postgres:
            continue
        rel = f.relative_to(repo)
        for line, cast in row_text_casts(text):
            if report:
                print(f"  {rel}:{line}: whole row to text: FAIL")
            problems.append(f"{rel}:{line}: a whole row cast to text ({cast}) in a file that runs psql as "
                            f"postgres; use format('%s', <row>), which reads no cast")
    return problems


def self_test_row_text() -> int:
    opt = "PGOPTIONS=-c search_path=pg_catalog,pg_temp"
    cases = [
        ("a table alias cast to text", "r/files/a.sh",
         f"#!/bin/bash\ndocker exec -e '{opt}' c psql -U postgres -d \"$db\" -c \"SELECT md5(x::text) FROM $t x\"\n", 1),
        ("a table alias given AS, cast with CAST()", "r/files/a.sh",
         f"#!/bin/bash\ndocker exec -e '{opt}' c psql -U postgres -d \"$db\" -c 'SELECT CAST(t AS text) FROM public.\"items\" AS t'\n", 1),
        ("ROW(...)::text", "r/tasks/a.yml",
         f"- ansible.builtin.shell:\n    cmd: |\n      P=(docker exec -e '{opt}' c psql -U postgres -tA)\n      expr=\"ROW($pk)::text\"\n", 1),
        ("format('%s', alias) and a column cast to text", "r/files/a.sh",
         f"#!/bin/bash\ndocker exec -e '{opt}' c psql -U postgres -d \"$db\" -c \"SELECT count(*)::text, md5(format('%s', x)), x.id::text FROM $t x\"\n", 0),
        ("an alias inside a shell string, a quoted relation", "r/files/a.sh",
         f"#!/bin/bash\nP=(docker exec -e '{opt}' c psql -U postgres -tA)\nexpr=\"t::text\"\n"
         "sql=\"SELECT md5(t::text) FROM public.\\\"${table}\\\" t\"\n", 2),
        ("a templated relation, an alias in a subquery", "r/tasks/a.yml",
         f"- ansible.builtin.shell:\n    cmd: |\n      P=(docker exec -e '{opt}' c psql -U postgres -tA)\n"
         "      q=\"SELECT k FROM (SELECT t::text AS k FROM {{ t }} t) s; SELECT md5(x::text) FROM \\\"{{ t }}\\\" x\"\n", 2),
        ("a whole-row cast where psql runs as another login", "r/files/a.sh",
         "#!/bin/bash\npsql -U portal -d portal_registry -c \"SELECT md5(x::text) FROM public.items x\"\n", 0),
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
            problems = check_row_text(repo)
            if len(problems) != want:
                failures.append(f"{what}: {len(problems)} finding(s), want {want}: {problems}")
    for f in failures:
        print(f"  FAIL {f}")
    if failures:
        print(f"check-postgres-psql-search-path: whole-row self-test FAILED ({len(failures)})")
        return 1
    print(f"check-postgres-psql-search-path: whole-row self-test passed ({len(cases)} cases)")
    return 0


_search_path_main = main


def main(argv: list[str]) -> int:  # noqa: F811 - the search_path verdict, then the whole-row rule
    rc = _search_path_main(argv)
    if rc == 2:
        return rc
    if argv[1:] == ["--self-test"]:
        return max(rc, self_test_row_text())
    try:
        problems = check_row_text(REPO, argv[1:] == ["--report"])
    except (OSError, ValueError) as e:
        print(f"check-postgres-psql-search-path: {e}", file=sys.stderr)
        return 2
    for p in problems:
        print(p)
    if problems:
        print(f"check-postgres-psql-search-path: {len(problems)} whole row(s) cast to text; use format('%s', <row>)")
        return 1
    print("check-postgres-psql-search-path: PASS, no whole row cast to text in a file that runs psql as postgres")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
