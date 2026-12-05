#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-portal-store-before-portal: the registry schema is installed before the portal starts.

The running portal changes no schema (ADR 1288): the goat-zenoh-portal-store role
installs it, so that role runs before anything starts or restarts the portal. This
check reads the Ansible tree and refuses:

  1. roles/goat-zenoh-portal/tasks/main.yml without an include of the
     goat-zenoh-portal-store role (its main tasks, with no `when`) before the first
     task that renders the portal's compose file or runs docker_compose_v2;
  2. roles/goat-zenoh-portal-store/tasks/main.yml without an include of schema.yml;
  3. a play under ops/ansible (a playbook file, not a role) that names both roles
     and reaches the goat-zenoh-portal role's main tasks before the
     goat-zenoh-portal-store role's.

  check-portal-store-before-portal.py              verdict; exit 1 on a finding
  check-portal-store-before-portal.py --self-test
Exit 0 clean, 1 a finding, 2 a file could not be read.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
STORE = "goat-zenoh-portal-store"
PORTAL = "goat-zenoh-portal"
INCLUDE_KEYS = (
    "ansible.builtin.include_role",
    "ansible.builtin.import_role",
    "include_role",
    "import_role",
)
COMPOSE_KEYS = ("community.docker.docker_compose_v2", "docker_compose_v2")
TEMPLATE_KEYS = ("ansible.builtin.template", "template")
TASK_FILE_KEYS = (
    "ansible.builtin.include_tasks",
    "ansible.builtin.import_tasks",
    "include_tasks",
    "import_tasks",
)


class Unreadable(Exception):
    pass


class _Loader(yaml.SafeLoader):
    """SafeLoader that reads Ansible's !unsafe and !vault values as plain text."""


for _tag in ("!unsafe", "!vault"):
    _Loader.add_constructor(_tag, lambda loader, node: loader.construct_scalar(node))


def load(path: Path):
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506 (a SafeLoader)
    except (OSError, yaml.YAMLError) as e:
        raise Unreadable(f"{path}: {e}") from e


def walk(tasks):
    """Every task in order, blocks, rescues and always sections included."""
    for t in tasks or []:
        if not isinstance(t, dict):
            continue
        yield t
        for k in ("block", "rescue", "always"):
            if k in t:
                yield from walk(t[k])


def role_ref(task):
    """(role name, tasks_from) for an include or import of a role, else None."""
    for k in INCLUDE_KEYS:
        v = task.get(k)
        if isinstance(v, dict) and isinstance(v.get("name"), str):
            return v["name"], v.get("tasks_from")
        if isinstance(v, str):
            return v, None
    return None


def is_main(tasks_from) -> bool:
    return tasks_from in (None, "main", "main.yml")


def check_portal_role(root: Path) -> list[str]:
    path = root / "ops/ansible/roles" / PORTAL / "tasks/main.yml"
    store_seen = False
    for t in walk(load(path)):
        ref = role_ref(t)
        if ref and ref[0] == STORE and is_main(ref[1]) and "when" not in t:
            store_seen = True
            continue
        starts = any(k in t for k in COMPOSE_KEYS)
        for k in TEMPLATE_KEYS:
            v = t.get(k)
            if isinstance(v, dict) and str(v.get("src", "")).startswith("docker-compose"):
                starts = True
        if starts and not store_seen:
            return [f"{path.relative_to(root)}: task {t.get('name', '?')!r} renders or starts the portal "
                    f"before an unconditional include of the {STORE} role"]
    if not store_seen:
        return [f"{path.relative_to(root)}: no unconditional include of the {STORE} role"]
    return []


def check_store_role(root: Path) -> list[str]:
    path = root / "ops/ansible/roles" / STORE / "tasks/main.yml"
    for t in walk(load(path)):
        for k in TASK_FILE_KEYS:
            if str(t.get(k, "")) == "schema.yml":
                return []
    return [f"{path.relative_to(root)}: does not include schema.yml"]


def play_refs(play) -> list[tuple[str, object]]:
    refs: list[tuple[str, object]] = []
    for section in ("pre_tasks",):
        for t in walk(play.get(section)):
            r = role_ref(t)
            if r:
                refs.append(r)
    for r in play.get("roles") or []:
        if isinstance(r, str):
            refs.append((r, None))
        elif isinstance(r, dict):
            name = r.get("role") or r.get("name")
            if isinstance(name, str):
                refs.append((name, r.get("tasks_from")))
    for section in ("tasks", "post_tasks"):
        for t in walk(play.get(section)):
            r = role_ref(t)
            if r:
                refs.append(r)
    return refs


def check_plays(root: Path) -> list[str]:
    findings = []
    base = root / "ops/ansible"
    for path in sorted(base.rglob("*.yml")):
        rel = path.relative_to(root)
        if "roles" in path.relative_to(base).parts or "group_vars" in rel.parts or "host_vars" in rel.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if STORE not in text or PORTAL not in text.replace(STORE, ""):
            continue
        doc = load(path)
        if not isinstance(doc, list):
            continue
        for i, play in enumerate(doc):
            if not isinstance(play, dict) or "hosts" not in play:
                continue
            refs = play_refs(play)
            names = {n for n, _ in refs}
            if STORE not in names or PORTAL not in names:
                continue
            for name, tasks_from in refs:
                if name == STORE:
                    break
                if name == PORTAL and is_main(tasks_from):
                    findings.append(f"{rel}: play {play.get('name', i + 1)!r} runs the {PORTAL} role "
                                    f"before the {STORE} role")
                    break
    return findings


def run(root: Path) -> list[str]:
    return check_portal_role(root) + check_store_role(root) + check_plays(root)


def self_test() -> int:
    def tree(portal_main: str, store_main: str, plays: dict[str, str]) -> Path:
        d = Path(tempfile.mkdtemp())
        for rel, text in {
            f"ops/ansible/roles/{PORTAL}/tasks/main.yml": portal_main,
            f"ops/ansible/roles/{STORE}/tasks/main.yml": store_main,
            **{f"ops/ansible/{k}": v for k, v in plays.items()},
        }.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        return d

    good_portal = f"""
- name: store
  ansible.builtin.include_role:
    name: {STORE}
- name: compose
  ansible.builtin.template:
    src: docker-compose.yml.j2
    dest: /x
"""
    late_portal = f"""
- name: compose
  ansible.builtin.template:
    src: docker-compose.yml.j2
    dest: /x
- name: store
  ansible.builtin.include_role:
    name: {STORE}
"""
    skipped_portal = f"""
- name: store
  ansible.builtin.include_role:
    name: {STORE}
  when: false
- name: up
  community.docker.docker_compose_v2:
    project_src: /x
"""
    good_store = "- ansible.builtin.include_tasks: schema.yml\n"
    no_schema = "- ansible.builtin.include_tasks: gate.yml\n"
    good_play = f"""
- hosts: all
  tasks:
    - ansible.builtin.include_role:
        name: {STORE}
    - ansible.builtin.include_role:
        name: {PORTAL}
"""
    late_play = f"""
- hosts: all
  tasks:
    - block:
        - ansible.builtin.include_role:
            name: {PORTAL}
    - ansible.builtin.include_role:
        name: {STORE}
"""
    portal_file_first = f"""
- hosts: all
  tasks:
    - ansible.builtin.include_tasks:
        file: roles/{PORTAL}/tasks/x.yml
    - ansible.builtin.include_role:
        name: {PORTAL}
        tasks_from: storage-tls-gate.yml
    - ansible.builtin.include_role:
        name: {STORE}
    - ansible.builtin.include_role:
        name: {PORTAL}
"""
    roles_list_late = f"""
- hosts: all
  roles:
    - {PORTAL}
  post_tasks:
    - ansible.builtin.include_role:
        name: {STORE}
"""
    cases = [
        ("clean tree", tree(good_portal, good_store, {"p.yml": good_play}), 0),
        ("compose before the store include", tree(late_portal, good_store, {}), 1),
        ("store include under a when", tree(skipped_portal, good_store, {}), 1),
        ("store role without schema.yml", tree(good_portal, no_schema, {}), 1),
        ("play runs the portal first, inside a block", tree(good_portal, good_store, {"p.yml": late_play}), 1),
        ("a portal sub-file first is not the portal", tree(good_portal, good_store, {"p.yml": portal_file_first}), 0),
        ("portal in roles:, store in post_tasks", tree(good_portal, good_store, {"p.yml": roles_list_late}), 1),
    ]
    bad = 0
    for name, root, want in cases:
        got = len(run(root))
        ok = (got == 0) == (want == 0)
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {got} finding(s)")
        bad += not ok
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    if sys.argv[1:]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        findings = run(REPO)
    except Unreadable as e:
        print(f"check-portal-store-before-portal: cannot read {e}", file=sys.stderr)
        return 2
    for f in findings:
        print(f)
    if findings:
        print(f"check-portal-store-before-portal: {len(findings)} finding(s): {STORE} runs before the portal starts (ADR 1288)")
        return 1
    print(f"check-portal-store-before-portal: PASS, the {PORTAL} role installs the registry schema "
          f"({STORE}) before it starts the portal, and no play runs them the other way round")
    return 0


if __name__ == "__main__":
    sys.exit(main())
