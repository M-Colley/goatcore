"""The admit-audit role brings up admit-audit alone.

admit-audit's compose service depends on postgres-a. A `docker compose up`
that names admit-audit without --no-deps also recreates postgres-a whenever
postgres-a's definition in the compose files differs from the running
container, so every compose up in the role that names a service with
dependencies carries --no-deps.

Run: python3 -m pytest tests/test_admit_audit_up_no_deps.py
"""
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/admit-audit/tasks"


def commands(node):
    """Every command string of an ansible.builtin.command or shell task, nested blocks included."""
    if isinstance(node, list):
        for item in node:
            yield from commands(item)
    elif isinstance(node, dict):
        for key in ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell"):
            body = node.get(key)
            if isinstance(body, str):
                yield node.get("name", ""), body
            elif isinstance(body, dict):
                cmd = body.get("cmd") or body.get("argv")
                yield node.get("name", ""), " ".join(cmd) if isinstance(cmd, list) else str(cmd or "")
        for key in ("block", "rescue", "always"):
            yield from commands(node.get(key))


def compose_ups():
    found = []
    for path in sorted(TASKS.glob("*.yml")):
        for name, cmd in commands(yaml.safe_load(path.read_text())):
            flat = " ".join(cmd.split())
            if re.search(r"\bdocker compose\b.*\bup\b", flat):
                found.append((path.name, name, flat))
    return found


def test_the_role_has_a_compose_up():
    assert compose_ups(), "no docker compose up found in the admit-audit role's tasks"


def services_with_dependencies():
    overlay = yaml.safe_load((ROOT / "ops/compose/mgmt-host/docker-compose.admit-audit.yml").read_text())
    return {name for name, svc in overlay["services"].items() if (svc or {}).get("depends_on")}


def test_every_compose_up_of_a_dependent_service_carries_no_deps():
    dependent = services_with_dependencies()
    assert "admit-audit" in dependent
    missing = [f"{f}: {n}" for f, n, cmd in compose_ups()
               if set(cmd.split()) & dependent and "--no-deps" not in cmd.split()]
    assert not missing, "a compose up without --no-deps can recreate postgres-a: " + "; ".join(missing)


def test_postgres_a_is_a_dependency_of_admit_audit():
    """The reason for --no-deps: if this stops holding, revisit the test."""
    overlay = yaml.safe_load((ROOT / "ops/compose/mgmt-host/docker-compose.admit-audit.yml").read_text())
    assert "postgres-a" in (overlay["services"]["admit-audit"].get("depends_on") or {})
