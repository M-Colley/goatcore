#!/usr/bin/env python3
"""List each file the roles and the playbooks goatbuilder runs download, for one
architecture, with the digest the repository declares for it.

These are the binaries a site bundle carries under bin/<sha256>
(docs/design/site-bundle.md section 3; ADR 1279 decisions 1 and 5). Each
get_url task (ops/scripts/ansible_downloads.py) gives one row:

  {"file", "task", "item", "kind": "binary" | "key" | "deb", "url", "sha256",
   "dest", "check": "declared" | "verified-after" | "run-time" | "unselected"}

The URL and the digest are rendered with the role's defaults, the site's
variables (--vars, a YAML mapping such as its group_vars), the file's set_fact
entries, the play's and the block's vars and the facts of a host of the
architecture. A looped task gives a row per item; where the loop is known only
at run time, its items are the keys the declared digest map holds. A URL the
role learns at run time (a release API, a mirror probe) is null: the digest is
what the bundle checks the file against. A download the gate lists as verified
after it, or measured at run time, has no declared digest (sha256 null). A
download whose digest the site's variables select none of (an empty version or
tag) is "unselected". A get_url with no declared checksum stops the list: it
names the file and the task, prints nothing on standard output, and exits 1.

Usage: bundle-binaries.py --arch amd64|arm64 [--vars <site vars.yml>] [--root <checkout>]
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import jinja2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ansible_downloads as dl  # noqa: E402

# The facts a role reads to pick a file, for a host of each architecture.
FACTS = {
    "amd64": {"ansible_architecture": "x86_64"},
    "arm64": {"ansible_architecture": "aarch64"},
}
COMMON_FACTS = {
    "ansible_system": "Linux",
    "ansible_os_family": "Debian",
    "ansible_distribution": "Ubuntu",
    "ansible_distribution_release": "noble",
}
# What a command a role registers prints on a host of each architecture.
ARCH_COMMANDS = {"dpkg --print-architecture": {"amd64": "amd64", "arm64": "arm64"}}
# Values every goatnet shares (ops/ansible/group_vars/all.yml), under the site's own.
SHARED = {}
DEB = re.compile(r"\.deb$")
KEY = re.compile(r"(\.asc|\.gpg|/gpg)$|/keyrings/")


def regex_replace(value, pattern, replacement=""):
    return re.sub(pattern, replacement, str(value))


def ternary(value, a, b):
    return a if value else b


def mandatory(value, msg=None):
    if isinstance(value, jinja2.Undefined):
        value._fail_with_undefined_error()
    return value


def lookup(kind, name, *rest, **kw):
    """Ansible's lookup, for the one kind the roles' download variables use."""
    if kind != "env":
        raise jinja2.exceptions.TemplateError(f"lookup({kind!r}) is not available here")
    return os.environ.get(name, "")


# Renders URLs and digests, not HTML: autoescape stays on only for .html, as in Ansible.
ENV = jinja2.Environment(undefined=jinja2.StrictUndefined,
                         autoescape=jinja2.select_autoescape(enabled_extensions=("html",), default_for_string=False))
ENV.globals["lookup"] = lookup
ENV.filters.update(regex_replace=regex_replace, ternary=ternary, mandatory=mandatory,
                   bool=lambda v: str(v).lower() in ("1", "true", "yes", "on"))


def render(value, ctx):
    if isinstance(value, str) and "{{" in value:
        return ENV.from_string(value).render(ctx)
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    return value


def registered(node, arch, out):
    """The registered result of each command in ARCH_COMMANDS under node."""
    if isinstance(node, list):
        for x in node:
            registered(x, arch, out)
    elif isinstance(node, dict):
        reg = node.get("register")
        for m in ("command", "shell", "ansible.builtin.command", "ansible.builtin.shell"):
            cmd = node.get(m)
            cmd = cmd.get("cmd", "") if isinstance(cmd, dict) else cmd
            if reg and isinstance(cmd, str):
                for c, by_arch in ARCH_COMMANDS.items():
                    if cmd.strip() == c:
                        out[reg] = {"stdout": by_arch[arch], "rc": 0}
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            registered(node.get(k), arch, out)
    return out


def context(arch, f, doc, scope, site):
    """The variables a task in file f sees on a host of the architecture, each
    rendered against the others until nothing more resolves."""
    ctx = dict(COMMON_FACTS, **FACTS[arch])
    ctx.update(dl.role_defaults(f))
    ctx.update(SHARED)
    ctx.update(site)
    ctx.update(registered(doc, arch, {}))
    ctx.update({k: v for k, v in dl.set_facts(doc, {}).items() if k not in site})
    ctx.update(scope)
    for _ in range(8):
        changed = False
        for k, v in list(ctx.items()):
            try:
                r = render(v, ctx)
            except jinja2.exceptions.TemplateError:
                continue
            if r != v:
                ctx[k], changed = r, True
        if not changed:
            break
    return ctx


def kind(url, dest):
    if DEB.search(url):
        return "deb"
    if KEY.search(url) or KEY.search(str(dest)):
        return "key"
    return "binary"


DIGEST_PICK = re.compile(r"^sha256:\{\{\s*(\w+(?:\[[^\]]+\])*)\[item\]\s*\}\}$")


def items(task, ck, ctx):
    """The loop's items: rendered, or the keys of the digest map the checksum picks from."""
    loop = task.get("loop", task.get("with_items"))
    if loop is None:
        return [None]
    try:
        if isinstance(loop, str):
            expr = re.fullmatch(r"\s*\{\{(.*)\}\}\s*", loop, re.S)
            if not expr:
                raise ValueError(f"loop {loop!r} is not one expression")
            return list(ENV.compile_expression(expr.group(1), undefined_to_none=False)(**ctx))
        return [render(x, ctx) for x in loop]
    except (jinja2.exceptions.TemplateError, TypeError, ValueError):
        m = DIGEST_PICK.match(ck)
        if not m:
            raise
        return sorted(ENV.compile_expression(m.group(1), undefined_to_none=False)(**ctx))


def rows(arch, site):
    out, problems = [], []
    for f in dl.files():
        doc = dl.load(f)
        found = []
        dl.walk_tasks(doc, {}, found)
        rel = str(f.relative_to(dl.ANSIBLE))
        for name, spec, scope, task in found:
            key = (rel, name)
            check = ("verified-after" if key in dl.VERIFIED_AFTER
                     else "run-time" if key in dl.RUN_TIME_DIGEST else "declared")
            ck = str(spec.get("checksum", "")).strip()
            if check == "declared" and not ck:
                problems.append(f"{rel}: {name!r} downloads {spec.get('url')!r} with no declared checksum")
                continue
            base = {"file": rel, "task": name, "check": check, "sha256": None, "item": None}
            if check != "declared":
                out.append(dict(base, kind="binary", url=None, dest=str(spec.get("dest"))))
                continue
            ctx = context(arch, f, doc, scope, site)
            try:
                loop = items(task, ck, ctx)
            except jinja2.exceptions.TemplateError:
                out.append(dict(base, check="unselected", kind="binary", url=None, dest=str(spec.get("dest"))))
                continue
            for item in loop:
                c = dict(ctx, item=item) if item is not None else ctx
                try:
                    digest = render(ck, c).split(":", 1)[1].strip()
                except jinja2.exceptions.TemplateError:
                    out.append(dict(base, check="unselected", item=item, kind="binary", url=None,
                                    dest=str(spec.get("dest"))))
                    continue
                try:
                    url = render(str(spec.get("url")), c)
                except jinja2.exceptions.TemplateError:
                    url = None
                if url is not None and "{{" in url:
                    problems.append(f"{rel}: {name!r}: its URL does not resolve for {arch}: {url}")
                    continue
                try:
                    dest = render(str(spec.get("dest", "")), c)
                except jinja2.exceptions.TemplateError:
                    dest = str(spec.get("dest", ""))
                out.append(dict(base, item=item, sha256=digest, url=url, dest=dest,
                                kind=kind(url or str(item or ""), dest)))
    return out, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--arch", required=True, choices=sorted(FACTS))
    ap.add_argument("--vars", help="a YAML mapping of the site's variables (its group_vars)")
    ap.add_argument("--root", help="the goatcore checkout to read (default: this one)")
    a = ap.parse_args()
    if a.root:
        dl.ROOT = Path(a.root).resolve()
        dl.ANSIBLE = dl.ROOT / "ops/ansible"
    shared = dl.ANSIBLE / "group_vars/all.yml"
    if shared.exists():
        SHARED.update(dl.load(shared) or {})
    site = {}
    if a.vars:
        import yaml
        site = yaml.safe_load(Path(a.vars).read_text()) or {}
    out, problems = rows(a.arch, site)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    json.dump(out, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
