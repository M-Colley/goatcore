#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Every mc run in the covered files sets all three of MC_CONFIG_DIR,
SSL_CERT_FILE and SSL_CERT_DIR, so the site storage CA is the only root it
trusts. One or two is not enough: with only MC_CONFIG_DIR or only
SSL_CERT_FILE, a root in the system trust (/etc/ssl/certs) is still accepted.

What counts as an mc run, per file type:
  shell and shell templates  a command line that runs `mc` (not a comment, not
                             `command -v mc`); the three are assignments on
                             that line. A one-line wrapper function
                             (`mc_site() { A= B= C= mc "$@"; }`) is checked as
                             such a line; its callers are not mc runs
  Ansible YAML               a task whose command/shell runs mc; the three are
                             keys of its `environment:`
  Python                     a file that runs mc in a container
                             (`--entrypoint`, `mc`); the three appear as
                             NAME= settings in that file

Usage: check-mc-trust.py [FILE ...]   (no files: the covered set below)
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
THREE = ("MC_CONFIG_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR")

# The scheduled mc clients. Widen this as each further role's mc runs move to
# the three settings; never narrow it.
COVERED = [
    "ops/ansible/roles/audit-fifo-evict",
    "ops/ansible/roles/pubsub-state-repo",
    "ops/ansible/pubsub-state-mirror-deploy.yml",
]

MC_CMD = re.compile(r"(?:^|[\s;&|(`{]|/)mc\s+[\"'$a-z-]")


def shell_problems(path: Path, text: str) -> list:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        code = line.split(" #", 1)[0]
        if not MC_CMD.search(code) or re.search(r"command\s+-v\s+mc\b", code):
            continue
        missing = [name for name in THREE if name + "=" not in code]
        if missing:
            out.append(f"{path}:{n}: mc run without {', '.join(missing)}")
    return out


def task_runs_mc(task: dict) -> bool:
    for key in ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell"):
        if key in task:
            v = task[key]
            text = " ".join(map(str, v.get("argv", []))) + " " + str(v.get("cmd", "")) if isinstance(v, dict) else str(v)
            if isinstance(v, dict) and v.get("argv"):
                if Path(str(v["argv"][0])).name == "mc":
                    return True
            if MC_CMD.search(" " + text):
                return True
    return False


def yaml_problems(path: Path, text: str) -> list:
    out = []
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return out

    def walk(node, where):
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{where}[{i}]")
        elif isinstance(node, dict):
            if task_runs_mc(node):
                env = node.get("environment") or {}
                missing = [n for n in THREE if not isinstance(env, dict) or n not in env]
                if missing:
                    out.append(f"{path}: task '{node.get('name', where)}': mc run without {', '.join(missing)} in environment:")
            for k, v in node.items():
                if k in ("block", "rescue", "always", "tasks", "pre_tasks", "post_tasks", "handlers"):
                    walk(v, f"{where}.{k}")
    for d in docs:
        walk(d, path.name)
    return out


def python_problems(path: Path, text: str) -> list:
    if not re.search(r'"--entrypoint"\s*,\s*"mc"', text):
        return []
    missing = [n for n in THREE if f'"{n}=' not in text]
    return [f"{path}: runs mc in a container without {', '.join(missing)}"] if missing else []


def problems(path: Path) -> list:
    text = path.read_text(errors="replace")
    name = path.name
    if name.endswith((".yml", ".yaml")):
        return yaml_problems(path, text)
    if name.endswith(".py"):
        return python_problems(path, text)
    if name.endswith((".sh", ".sh.j2")) or text.startswith("#!/bin/") or text.startswith("#!/usr/bin/env bash"):
        return shell_problems(path, text)
    return []


def files(args) -> list:
    if args:
        return [Path(a) for a in args]
    out = []
    for c in COVERED:
        p = ROOT / c
        out += sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
    return out


def main(argv) -> int:
    found = [p for f in files(argv[1:]) for p in problems(f)]
    for line in found:
        print(line)
    if found:
        print(f"check-mc-trust: {len(found)} mc run(s) without all of {', '.join(THREE)}", file=sys.stderr)
        return 1
    print("check-mc-trust: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
