#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Every package a stand-up or a join can install, one per line (docs/design/site-bundle.md section 4).

The set is each package list (a list in a role's defaults/main.yml whose name
says `packages`, as tests/test_role_packages_declared.py requires) of every role
a playbook goatbuilder runs applies, with the roles those depend on or include,
and the packages and package lists of each class in
ops/goatbuilder/node-classes.yaml. With --json it prints, for each package, where
it comes from. `goatbuilder bundle` reads it to build the bundle's apt/ mirror."""
import argparse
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


def load(path):
    try:
        with open(path) as fh:
            return yaml.load(fh, Loader=Loader)
    except (OSError, yaml.YAMLError):
        return None


def run_playbooks(root):
    """Top-level playbooks goatbuilder runs: those named in its sources and scripts."""
    ansible = root / "ops/ansible"
    names = {p.name for p in ansible.glob("*.yml")}
    text = ""
    for pattern in ("crates/goatbuilder/src/**/*.rs", "ops/scripts/goat-standup.sh", "ops/goatbuilder/**/*.yaml"):
        for f in glob.glob(str(root / pattern), recursive=True):
            if Path(f).is_file():
                text += Path(f).read_text(errors="replace")
    return sorted(ansible / n for n in names if re.search(r"(?<![\w.-])" + re.escape(n) + r"\b", text))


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


def package_set(root):
    roles_dir = root / "ops/ansible/roles"
    found = {}

    def add(pkg, source):
        found.setdefault(pkg, set()).add(source)

    for r in reached_roles(root):
        for var, pkgs in package_lists(load(roles_dir / r / "defaults/main.yml")).items():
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


def main():
    ap = argparse.ArgumentParser(description="Every package a stand-up or a join can install, one per line.")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]), help="the goatcore checkout (default: this one)")
    ap.add_argument("--json", action="store_true", help="print each package with where it comes from")
    a = ap.parse_args()
    got = package_set(Path(a.repo))
    print(json.dumps(got, indent=2) if a.json else "\n".join(got))
    return 0


if __name__ == "__main__":
    sys.exit(main())
