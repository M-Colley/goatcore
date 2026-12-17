"""obs.yml stops before it changes anything unless postgres-a reports healthy.

The pre-flight task is read from ops/ansible/obs.yml and run by Ansible against a
stand-in docker that prints a chosen health status.

Checked:
  - `healthy` passes;
  - `unhealthy` and `starting` are refused;
  - a docker error (no postgres-a container) is refused.

Run: python3 -m pytest tests/test_obs_postgres_a_health_preflight.py
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/obs.yml"


def preflight_task():
    play = yaml.safe_load(PLAY.read_text())[0]
    found = [t for t in play["pre_tasks"] if t.get("register") == "_pg_health"]
    assert len(found) == 1, "obs.yml has no single pre-flight task that reads postgres-a's health"
    return found[0]


@pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook is not installed")
@pytest.mark.parametrize(
    "status, docker_rc, passes",
    [
        ("healthy", 0, True),
        ("unhealthy", 0, False),
        ("starting", 0, False),
        ("", 1, False),
    ],
    ids=["healthy", "unhealthy", "starting", "no-container"],
)
def test_only_a_healthy_postgres_a_passes(tmp_path, status, docker_rc, passes):
    stand_in = tmp_path / "bin"
    stand_in.mkdir()
    docker = stand_in / "docker"
    docker.write_text(f"#!/bin/sh\necho '{status}'\nexit {docker_rc}\n")
    docker.chmod(0o755)
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "tasks": [preflight_task(), {"name": "reached", "ansible.builtin.debug": {"msg": "PREFLIGHT-PASSED"}}],
    }]))
    run = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", str(play)],
        env={**os.environ, "PATH": f"{stand_in}:{os.environ['PATH']}", "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp")},
        capture_output=True, text=True,
    )
    out = run.stdout + run.stderr
    assert (run.returncode == 0) is passes, out
    assert ("PREFLIGHT-PASSED" in run.stdout) is passes, out
    if not passes:
        assert "FAILED!" in out, out
