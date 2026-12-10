#!/usr/bin/env python3
"""The downloads in ops/ansible: each get_url task in a role's tasks or handlers
and in each playbook goatbuilder runs, with the variables in scope.

Shared by the download gate (tests/test_downloads_declare_checksum.py), which
checks that each declares its digest, and by ops/scripts/bundle-binaries.py,
which lists each declared download for a site bundle (docs/design/site-bundle.md)."""
import glob
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "ops/ansible"
MODULES = ("get_url", "ansible.builtin.get_url")

# (file under ops/ansible, task name): the task in the same file that verifies the download.
VERIFIED_AFTER = {
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | download each goatbuilder asset to the staging directory"):
        "goat-get | goatbuilder | every staged file agrees with the verified SHA256SUMS",
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | fetch SHA256SUMS and its bundle to the controller"):
        "goat-get | goatbuilder | verify the signature over SHA256SUMS with goatbuilder's own verifier",
}


# (file under ops/ansible, task name): why the digest is measured at run time, not declared.
RUN_TIME_DIGEST = {
    ("goat-relay-deploy.yml", "Download the goat-relay image archive from its presigned URL"):
        "the archive is the operator's own `docker save` output; the first play measures its "
        "sha256 on the controller before it uploads it",
}


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))


def load(path):
    with open(path) as fh:
        return yaml.load(fh, Loader=Loader)


def run_playbooks():
    """Top-level playbooks goatbuilder runs: those named in its sources and scripts."""
    names = {p.name for p in ANSIBLE.glob("*.yml")}
    text = ""
    for pattern in ("crates/goatbuilder/src/**/*.rs", "ops/scripts/goat-standup.sh", "ops/goatbuilder/**/*.yaml"):
        for f in glob.glob(str(ROOT / pattern), recursive=True):
            if Path(f).is_file():
                text += Path(f).read_text(errors="replace")
    return sorted(ANSIBLE / n for n in names if re.search(r"(?<![\w.-])" + re.escape(n) + r"\b", text))


def files():
    roles = [Path(f) for d in ("tasks", "handlers")
             for f in glob.glob(str(ANSIBLE / f"roles/*/{d}/**/*.yml"), recursive=True)]
    return sorted(roles) + run_playbooks()


def walk(node, vars_, out):
    """(task name, get_url spec, the vars in scope) for each get_url task under node."""
    found = []
    walk_tasks(node, vars_, found)
    out.extend((name, spec, scope) for name, spec, scope, _task in found)


def walk_tasks(node, vars_, out):
    """As walk, with the task itself last: (task name, get_url spec, vars in scope, task)."""
    if isinstance(node, list):
        for x in node:
            walk_tasks(x, vars_, out)
        return
    if not isinstance(node, dict):
        return
    scope = dict(vars_)
    if isinstance(node.get("vars"), dict):
        scope.update(node["vars"])
    for m in MODULES:
        if isinstance(node.get(m), dict):
            out.append((node.get("name", "(unnamed)"), node[m], scope, node))
    for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
        walk_tasks(node.get(k), scope, out)


def set_facts(node, out):
    """Every set_fact entry in the file, by name: a checksum may be picked through one."""
    if isinstance(node, list):
        for x in node:
            set_facts(x, out)
    elif isinstance(node, dict):
        for m in ("set_fact", "ansible.builtin.set_fact"):
            if isinstance(node.get(m), dict):
                out.update(node[m])
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            set_facts(node.get(k), out)
    return out


def role_defaults(path):
    parts = path.relative_to(ANSIBLE).parts
    if parts[0] != "roles":
        return {}
    p = ANSIBLE / "roles" / parts[1] / "defaults/main.yml"
    return (load(p) or {}) if p.exists() else {}
