#!/usr/bin/env python3
"""Every Hydra OAuth2 client write in ops/ansible runs only at the hub.

An OAuth2 client is a class 5 write (island-mode-write-inventory.md K15): one
site writes it and it replicates. Each task that writes one (an
ansible.builtin.uri call to Hydra's /admin/clients with a method other than
GET) must come after an include of roles/ory/tasks/hub-only.yml, in the order
the tasks run: in the same task file, or, in a play, in its pre_tasks or
earlier in the same task list. That include refuses away from the hub, as the
site's own record says, before the write (GB-562, GB-563, GB-564).

A role whose client write is reached only through a play is still checked in
its own task file: the role is the writer.

    python3 ops/ci/check-hydra-client-writers.py              # the repository
    python3 ops/ci/check-hydra-client-writers.py --root DIR   # another tree
"""

import argparse
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SKIP_DIRS = {"tests", "test", "group_vars", "host_vars", "inventory", "files", "templates", "defaults", "vars", "meta"}
URI = ("uri", "ansible.builtin.uri")
INCLUDES = ("include_tasks", "ansible.builtin.include_tasks", "import_tasks", "ansible.builtin.import_tasks")
PLAY_LISTS = ("pre_tasks", "tasks", "post_tasks", "handlers")
NESTED = ("block", "rescue", "always")


class Loader(yaml.SafeLoader):
    """Safe YAML that reads Ansible's own tags (!unsafe, !vault) as plain values."""


Loader.add_multi_constructor("!", lambda loader, suffix, node: (
    loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else None))


def is_gate(task):
    for key in INCLUDES:
        target = task.get(key)
        if isinstance(target, dict):
            target = target.get("file")
        if isinstance(target, str) and target.rstrip('"').endswith("ory/tasks/hub-only.yml"):
            return True
        if isinstance(target, str) and target == "hub-only.yml":
            return True
    return False


def client_write(task):
    for key in URI:
        args = task.get(key)
        if not isinstance(args, dict):
            continue
        url = str(args.get("url", ""))
        method = str(args.get("method", "GET")).strip().upper()
        if "/admin/clients" in url and method != "GET":
            return task.get("name") or url
    return None


def walk(tasks, gated, found):
    """Tasks in the order they run; returns whether a gate has run by the end."""
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        if is_gate(task):
            gated = True
            continue
        before = gated
        for key in NESTED:
            if isinstance(task.get(key), list):
                after = walk(task[key], before, found)
                if key == "block":
                    gated = after
        name = client_write(task)
        if name and not gated:
            found.append(name)
    return gated


def is_play(item):
    """A play, or a playbook import in any spelling (import_playbook,
    ansible.builtin.import_playbook, ansible.legacy.import_playbook)."""
    return isinstance(item, dict) and (
        "hosts" in item or any(k == "import_playbook" or k.endswith(".import_playbook") for k in item))


def check_file(path):
    """Names of the Hydra client writes in this file that no gate precedes.
    A file that does not parse is reported: it cannot be shown to be gated."""
    try:
        doc = yaml.load(path.read_text(), Loader=Loader)  # noqa: S506 (a SafeLoader)
    except yaml.YAMLError as e:
        return [f"(the file does not parse: {str(e).splitlines()[0]})"]
    if not isinstance(doc, list):
        return []
    found = []
    if any(is_play(x) for x in doc):
        for play in doc:
            gated = False
            for key in PLAY_LISTS:
                gated = walk(play.get(key), gated, found)
    else:
        walk(doc, False, found)
    return found


def scan(root):
    base = root / "ops" / "ansible"
    bad = []
    for path in sorted(base.rglob("*.yml")):
        rel = path.relative_to(base)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        for name in check_file(path):
            if name.startswith("(the file does not parse"):
                bad.append(f"{path.relative_to(root)}: {name[1:-1]}")
                continue
            bad.append(f"{path.relative_to(root)}: {name!r} writes a Hydra OAuth2 client with no include of "
                       "roles/ory/tasks/hub-only.yml before it")
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=REPO)
    args = ap.parse_args(argv)
    bad = scan(args.root)
    for line in bad:
        print(line, file=sys.stderr)
    if bad:
        print(f"check-hydra-client-writers: {len(bad)} Hydra client write(s) not gated to the hub", file=sys.stderr)
        return 1
    print("check-hydra-client-writers: every Hydra client write in ops/ansible runs after the hub-only gate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
