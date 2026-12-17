#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Every package a stand-up or a join can install, one per line (docs/design/site-bundle.md section 4).

The set is each package list (a list in a role's defaults/main.yml whose name
says `packages`, as tests/test_role_packages_declared.py requires) of every role
a playbook goatbuilder runs applies, with the roles those depend on or include,
and the packages and package lists of each class in
ops/goatbuilder/node-classes.yaml. With --json it prints, for each package, where
it comes from. `goatbuilder bundle` reads it to build the bundle's apt/ mirror.

With the site's variables (--group, its group_vars; --vars, a YAML mapping), a
role's list is left out when every task that uses it is gated on a condition
those variables make false, in the task, a block around it, or the include of
its task file: the site never installs it. Without them every list is in.

--sources prints, as JSON, each apt source other than the Ubuntu archive
(ops/goatbuilder/apt-sources.yaml) whose package list is in the set, with the
sha256 its role pins for the source's signing key."""
import argparse
import functools
import glob
import json
import re
import sys
from pathlib import Path

import yaml


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))
ROLE_MODULES = ("include_role", "import_role", "ansible.builtin.include_role", "ansible.builtin.import_role")
NESTED = ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always")


@functools.lru_cache(maxsize=None)
def load(path):
    """The parsed YAML of path, or None. Cached: a role's task files are read once
    for the role graph and again for each package list, both by the same string
    path (a Path is another key); callers never change the result."""
    try:
        with open(path) as fh:
            return yaml.load(fh, Loader=Loader)
    except (OSError, yaml.YAMLError):
        return None


def run_playbooks(root):
    """Top-level playbooks goatbuilder runs: those named in its sources and scripts."""
    ansible = root / "ops/ansible"
    names = {p.name for p in ansible.glob("*.yml")}
    parts = []
    for pattern in ("crates/goatbuilder/src/**/*.rs", "ops/scripts/goat-standup.sh", "ops/goatbuilder/**/*.yaml"):
        for f in glob.glob(str(root / pattern), recursive=True):
            if Path(f).is_file():
                parts.append(Path(f).read_text(errors="replace"))
    text = "".join(parts)
    return sorted(ansible / n for n in names if mentioned(text, n))


def word_char(c):
    """A character the regular expression class \\w matches."""
    return c.isalnum() or c == "_"


def mentioned(text, name):
    """name occurs in text as a whole name: not preceded by a word character, a dot
    or a hyphen, and not followed by a word character, the same test as the
    pattern (?<![\\w.-])<name>\\b for a name that ends in a word character, as
    every *.yml does. str.find makes this one pass over text per name; the
    lookbehind-led regular expression tried a match at every position."""
    i = text.find(name)
    while i != -1:
        end = i + len(name)
        if (i == 0 or not (word_char(text[i - 1]) or text[i - 1] in ".-")) and \
                (end == len(text) or not word_char(text[end])):
            return True
        i = text.find(name, i + 1)
    return False


def role_name(ref):
    name = ref if isinstance(ref, str) else (ref or {}).get("role") or (ref or {}).get("name")
    return name if isinstance(name, str) and "{{" not in name else None


def named_roles(node, out):
    """Roles a play or task list names: roles:, include_role, import_role."""
    if isinstance(node, list):
        for x in node:
            named_roles(x, out)
    elif isinstance(node, dict):
        for r in node.get("roles") or []:
            if role_name(r):
                out.add(role_name(r))
        for m in ROLE_MODULES:
            if isinstance(node.get(m), dict) and role_name(node[m]):
                out.add(role_name(node[m]))
        for k in NESTED:
            named_roles(node.get(k), out)
    return out


def reached_roles(root):
    roles_dir = root / "ops/ansible/roles"
    todo = set()
    for p in run_playbooks(root):
        named_roles(load(p), todo)
    seen = set()
    while todo:
        r = todo.pop()
        if r in seen or not (roles_dir / r).is_dir():
            continue
        seen.add(r)
        meta = load(roles_dir / r / "meta/main.yml") or {}
        for d in (meta.get("dependencies") or []) if isinstance(meta, dict) else []:
            if role_name(d):
                todo.add(role_name(d))
        for f in glob.glob(str(roles_dir / r / "tasks/**/*.yml"), recursive=True):
            named_roles(load(f), todo)
    return seen


def package_lists(defaults):
    """{variable: [package]} for each declared package list."""
    if not isinstance(defaults, dict):
        return {}
    return {k: v for k, v in defaults.items()
            if "packages" in k and isinstance(v, list) and v and all(isinstance(x, str) and "{{" not in x for x in v)}


INCLUDES = ("include_tasks", "import_tasks", "ansible.builtin.include_tasks", "ansible.builtin.import_tasks")
SKIP_KEYS = ("name", "when", "block", "rescue", "always", "tags")
# A condition is decided only in the shapes a switch takes: `name`, `name | bool`,
# either under `not`, and those joined by `and`. A part whose parentheses do not
# balance, a `not` over parentheses, `or`, anything else, and a name the
# variables do not define or define by a template, leaves the condition
# undecided, and the list stays in.
SWITCH = re.compile(r"^(not\s+)?\(?\s*([A-Za-z_][A-Za-z0-9_]*)\s*(\|\s*bool\s*)?\)?$")
TRUE = ("1", "true", "yes", "on", "y", "t")
FALSE = ("0", "false", "no", "off", "n", "f", "")

def conditions(node, when, out):
    """(task, every condition it runs under in its file) for each task under node."""
    if isinstance(node, list):
        for x in node:
            conditions(x, when, out)
    elif isinstance(node, dict):
        w = node.get("when", [])
        here = when + (w if isinstance(w, list) else [w])
        nested = [k for k in ("block", "rescue", "always") if k in node]
        for k in nested:
            conditions(node[k], here, out)
        if not nested:
            out.append((node, here))
    return out


def switch(part, ctx):
    """True or False when part is a switch the variables decide, else None."""
    if part.count("(") != part.count(")"):
        return None
    m = SWITCH.match(part.strip())
    if not m or m.group(2) not in ctx:
        return None
    v = ctx[m.group(2)]
    if isinstance(v, bool):
        on = v
    elif m.group(3) and isinstance(v, (str, int)) and "{{" not in str(v) and str(v).strip().lower() in TRUE + FALSE:
        on = str(v).strip().lower() in TRUE
    else:
        return None
    return not on if m.group(1) else on


def false(cond, ctx):
    """The condition is decided false: one of its `and` parts is a switch that is off."""
    text = str(cond).strip()
    # "or", or a "not" over parentheses, joins parts the split on "and" below would
    # take apart: the condition is undecided.
    if re.search(r"\bor\b", text) or re.search(r"\bnot\s*\(", text):
        return False
    return any(switch(p, ctx) is False for p in re.split(r"\s+and\s+", text))

def switched_off(role_dir, var, ctx):
    """Every task of the role that uses var runs under a condition ctx makes false:
    its own, a block's, or one on every include of its task file."""
    tasks = role_dir / "tasks"
    files = {str(f.relative_to(tasks)): load(str(f)) for f in sorted(tasks.rglob("*.yml"))}
    gates = {}
    for doc in files.values():
        for task, when in conditions(doc, [], []):
            for m in INCLUDES:
                target = task.get(m)
                target = target.get("file") if isinstance(target, dict) else target
                if isinstance(target, str):
                    gates.setdefault(target, []).append(when)
    word = re.compile(r"(?<![\w])" + re.escape(var) + r"(?![\w])")
    uses = []
    for rel, doc in files.items():
        for task, when in conditions(doc, [], []):
            if word.search(json.dumps({k: v for k, v in task.items() if k not in SKIP_KEYS}, default=str)):
                outer = gates.get(rel) if rel != "main.yml" else None
                uses.append((when, outer))
    if not uses:
        return False

    def off(when, outer):
        if any(false(c, ctx) for c in when):
            return True
        return bool(outer) and all(any(false(c, ctx) for c in w) for w in outer)
    return all(off(w, o) for w, o in uses)


def site_vars(root, group, vars_file):
    """The variables a site's hosts see: group_vars/all.yml, then the group's, then --vars."""
    g = root / "ops/ansible/group_vars"
    out = dict(load(g / "all.yml") or {})
    if group:
        for f in [g / f"{group}.yml", g / f"{group}.yaml"] + sorted((g / group).glob("*.y*ml")):
            if f.is_file():
                out.update(load(f) or {})
    if vars_file:
        out.update(load(Path(vars_file)) or {})
    return out


def package_set(root, site=None):
    roles_dir = root / "ops/ansible/roles"
    found = {}

    def add(pkg, source):
        found.setdefault(pkg, set()).add(source)

    for r in reached_roles(root):
        defaults = load(roles_dir / r / "defaults/main.yml")
        ctx = dict(defaults if isinstance(defaults, dict) else {}, **(site or {}))
        for var, pkgs in package_lists(defaults).items():
            if site is not None and switched_off(roles_dir / r, var, ctx):
                continue
            for p in pkgs:
                add(p, f"{r}:{var}")
    classes = (load(root / "ops/goatbuilder/node-classes.yaml") or {}).get("classes") or {}
    for cname, c in classes.items():
        for p in c.get("packages") or []:
            add(p, f"node-classes.yaml:{cname}")
        for ref in c.get("package_lists") or []:
            role, _, var = ref.partition(":")
            for p in package_lists(load(roles_dir / role / "defaults/main.yml")).get(var, []):
                add(p, f"{role}:{var}")
    return {p: sorted(s) for p, s in sorted(found.items())}


def sources(root, got):
    """Each declared apt source whose package list is in the set, with its role's key pin."""
    roles_dir = root / "ops/ansible/roles"
    decl = (load(root / "ops/goatbuilder/apt-sources.yaml") or {}).get("sources") or {}
    out, problems = [], []
    for name, s in sorted(decl.items()):
        role, _, var = s["packages"].partition(":")
        pkgs = [p for p in package_lists(load(roles_dir / role / "defaults/main.yml")).get(var, []) if s["packages"] in got.get(p, [])]
        if not pkgs:
            continue
        krole, _, kvar = s["key_sha256"].partition(":")
        pin = str((load(roles_dir / krole / "defaults/main.yml") or {}).get(kvar, ""))
        if not re.fullmatch(r"[0-9a-f]{64}", pin):
            problems.append(f"apt source {name}: its key pin {s['key_sha256']} is not a sha256 in roles/{krole}/defaults/main.yml")
            continue
        out.append({"name": name, "uri": s["uri"], "suite": s["suite"], "components": list(s["components"]),
                    "key_url": s["key_url"], "key_sha256": pin, "packages": pkgs})
    return out, problems


def main():
    ap = argparse.ArgumentParser(description="Every package a stand-up or a join can install, one per line.")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]), help="the goatcore checkout (default: this one)")
    ap.add_argument("--json", action="store_true", help="print each package with where it comes from")
    ap.add_argument("--group", help="an inventory group whose group_vars are the site's variables")
    ap.add_argument("--vars", help="a YAML mapping of the site's variables")
    ap.add_argument("--sources", action="store_true", help="print the apt sources other than the archive the set needs, as JSON")
    a = ap.parse_args()
    root = Path(a.repo)
    site = site_vars(root, a.group, a.vars) if (a.group or a.vars) else None
    got = package_set(root, site)
    if a.sources:
        out, problems = sources(root, got)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        print(json.dumps(out, indent=1))
        return 0
    print(json.dumps(got, indent=2) if a.json else "\n".join(got))
    return 0


if __name__ == "__main__":
    sys.exit(main())
