#!/usr/bin/env python3
"""ops/ansible/tests/textfile-dir/test_textfile_dir_owner.py: node-exporter's
textfile directory has one owner, group and mode, set in one place.

Several roles drop .prom files into node-exporter's textfile directory, and
each used to create that directory itself. When two roles set a different
owner or mode on it, whichever ran last wins, and the other role's writer
loses access. The directory is now created only by the shared tasks file
ops/ansible/tasks/node-exporter-textfile-dir.yml.

This test fails when:
  1. a task file or playbook creates a textfile directory with
     ansible.builtin.file (state: directory) instead of the shared tasks file;
  2. the shared tasks file does not set owner root, group 65532, mode 01775;
  3. an include of the shared tasks file does not pass textfile_dir_path;
  4. in a directory with the shared file's owner, group and mode, a uid 65532
     process cannot replace its own file by tmp+rename (as mesh-health's
     meter does), or can remove a root-owned file.

Case 4 runs in a container (docker, pinned alpine image): group 65532 can
add files; each writer replaces only its own.

A path counts as a textfile directory when its expression, or the role
default of the variable it names, contains "textfile".

Run: python3 ops/ansible/tests/textfile-dir/test_textfile_dir_owner.py
Exit 0 = pass, 1 = fail.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

try:
    import yaml
except ImportError:
    sys.stderr.write("pip install pyyaml\n")
    sys.exit(2)

ANSIBLE = pathlib.Path(__file__).resolve().parents[2]
SHARED = ANSIBLE / "tasks" / "node-exporter-textfile-dir.yml"
WANT = {"owner": "root", "group": "65532", "mode": "01775"}
IMAGE = "alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf"

# Runs as root in the container, then as uid and gid 65532 through su.
WRITERS = r"""
set -u
addgroup -g 65532 writer && adduser -D -H -u 65532 -G writer writer
mkdir /textfile && chown root:65532 /textfile && chmod "$MODE" /textfile
echo 'root_metric 1' > /textfile/root-writer.prom
if su writer -s /bin/sh -c '
    for n in 1 2; do
      echo "goat_mesh_health $n" > /textfile/goat_mesh_health.prom.tmp &&
      mv -f /textfile/goat_mesh_health.prom.tmp /textfile/goat_mesh_health.prom || exit 1
    done'; then
  echo "OWN_REPLACE ok"
else
  echo "OWN_REPLACE failed"
fi
su writer -s /bin/sh -c 'rm -f /textfile/root-writer.prom' 2>/dev/null
if [ -e /textfile/root-writer.prom ]; then echo "ROOT_FILE kept"; else echo "ROOT_FILE removed"; fi
"""
FILE_KEYS = ("ansible.builtin.file", "file")
INCLUDE_KEYS = (
    "ansible.builtin.include_tasks",
    "include_tasks",
    "ansible.builtin.import_tasks",
    "import_tasks",
)
VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)")


def load(path: pathlib.Path):
    try:
        return yaml.safe_load(path.read_text())
    except (yaml.YAMLError, UnicodeDecodeError):
        return None


def role_defaults() -> dict[str, str]:
    out: dict[str, str] = {}
    for f in sorted(ANSIBLE.glob("roles/*/defaults/*.yml")):
        data = load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, str):
                    out[k] = v
    return out


def is_textfile_path(expr: str, defaults: dict[str, str]) -> bool:
    if "textfile" in expr:
        return True
    return any("textfile" in defaults.get(name, "") for name in VAR.findall(expr))


def walk(node, visit):
    if isinstance(node, list):
        for item in node:
            walk(item, visit)
    elif isinstance(node, dict):
        visit(node)
        for v in node.values():
            walk(v, visit)


def task_files() -> list[pathlib.Path]:
    files = set(ANSIBLE.glob("roles/*/tasks/**/*.yml"))
    files |= set(ANSIBLE.glob("roles/*/handlers/**/*.yml"))
    files |= set(ANSIBLE.glob("*.yml"))
    files |= set(ANSIBLE.glob("playbooks/**/*.yml"))
    files |= set(ANSIBLE.glob("tasks/*.yml"))
    files.discard(SHARED)
    return sorted(f for f in files if "/tests/" not in f.as_posix())


def writers_check(mode: str) -> list[str]:
    """Case 4: the directory's mode lets a 65532 writer replace its own file
    and not remove a root-owned one."""
    try:
        run = subprocess.run(
            ["docker", "run", "--rm", "--network", "none", "-e", f"MODE={mode}",
             IMAGE, "sh", "-c", WRITERS],
            capture_output=True, text=True, timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"writers check: docker run failed: {exc}"]
    out = run.stdout
    fails = []
    if "OWN_REPLACE ok" not in out:
        fails.append(f"mode {mode}: a uid 65532 writer cannot replace its own file by tmp+rename")
    if "ROOT_FILE kept" not in out:
        fails.append(f"mode {mode}: a uid 65532 writer removed a root-owned file")
    if fails and run.returncode != 0:
        fails.append(f"writers check: docker exit {run.returncode}: {run.stderr.strip()[-400:]}")
    return fails


def main() -> int:
    defaults = role_defaults()
    failures: list[str] = []
    includes = 0

    for f in task_files():
        rel = f.relative_to(ANSIBLE.parents[1])
        data = load(f)

        def visit(task: dict) -> None:
            nonlocal includes
            for key in FILE_KEYS:
                args = task.get(key)
                if not isinstance(args, dict) or args.get("state") != "directory":
                    continue
                path = str(args.get("path", ""))
                if is_textfile_path(path, defaults):
                    failures.append(
                        f"{rel}: '{task.get('name', '?')}' creates textfile dir {path} "
                        f"(owner={args.get('owner')} group={args.get('group')} "
                        f"mode={args.get('mode')}); include {SHARED.name} instead"
                    )
            for key in INCLUDE_KEYS:
                target = task.get(key)
                if isinstance(target, dict):
                    target = target.get("file", "")
                if isinstance(target, str) and target.endswith(SHARED.name):
                    includes += 1
                    if "textfile_dir_path" not in (task.get("vars") or {}):
                        failures.append(
                            f"{rel}: '{task.get('name', '?')}' includes {SHARED.name} "
                            "without vars.textfile_dir_path"
                        )

        walk(data, visit)

    shared = load(SHARED) if SHARED.exists() else None
    if not isinstance(shared, list):
        failures.append(f"{SHARED.relative_to(ANSIBLE.parents[1])}: missing or not a task list")
    else:
        found = []
        walk(shared, lambda t: found.extend(
            t[k] for k in FILE_KEYS
            if isinstance(t.get(k), dict) and t[k].get("state") == "directory"
        ))
        if len(found) != 1:
            failures.append(f"{SHARED.name}: expected one directory task, found {len(found)}")
        else:
            args = found[0]
            for k, v in WANT.items():
                got = str(args.get(k, ""))
                if (got != v) if k == "mode" else (v not in got):
                    failures.append(f"{SHARED.name}: {k} is {got!r}, want {v!r}")
            failures.extend(writers_check(str(args.get("mode", ""))))

    if includes == 0:
        failures.append(f"no task file includes {SHARED.name}")

    for line in failures:
        print(f"FAIL {line}")
    print(f"{len(failures)} failing, {includes} includes of {SHARED.name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
