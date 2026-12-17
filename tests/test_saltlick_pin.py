"""The tested saltlick release is written in one place (ops/ci/check-saltlick-pin.py).

ops/release/saltlick.pin names the saltlick release goatcore is tested against. The
gate refuses a second copy of it anywhere in the tree, and a works-with.md that states
another release. This runs the gate and its own cases.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATE = REPO / "ops/ci/check-saltlick-pin.py"


def gate(*args):
    return subprocess.run([sys.executable, str(GATE), *args], capture_output=True, text=True, cwd=REPO)


def test_the_gates_own_cases_hold():
    r = gate("--self-test")
    assert r.returncode == 0, r.stdout + r.stderr


def test_this_tree_holds_one_pin():
    r = gate()
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_harness_reads_the_pin_file():
    engine = (REPO / "ops/federation-e2e/lib/engine.sh").read_text()
    assert "ops/release/saltlick.pin" in engine
    pin = dict(line.split("=", 1) for line in (REPO / "ops/release/saltlick.pin").read_text().splitlines()
               if line and not line.startswith("#"))
    assert sorted(pin) == ["SALTLICK_COMMIT", "SALTLICK_IMAGE", "SALTLICK_TAG"]


def test_every_pull_request_runs_the_gate():
    # A file that gains only a copy of the pinned commit names no saltlick image, so it
    # is not an input of python-tests-shards (ops/ci/python-inputs.py) and this file's
    # tests do not run on its pull request. ops-ci-guards runs on every pull request:
    # the gate runs there as a tree guard.
    import re

    import yaml

    commit = "a" * 40
    copy = {"ops/new.sh": f"REF={commit}\n"}
    spec = importlib.util.spec_from_file_location("check_saltlick_pin", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pin = (f"SALTLICK_TAG=v1.2.3\nSALTLICK_COMMIT={commit}\n"
           f"SALTLICK_IMAGE=ghcr.io/usareur-af/saltlick@sha256:{'b' * 64}\n")
    row = f"| saltlick | `v1.2.3` or later | {mod.PIN} |\n"
    assert mod.problems_in({**copy, mod.PIN: pin, mod.WORKS_WITH: row}, pin)
    assert not re.search(r"(?i)usareur-af/saltlick[:@]", copy["ops/new.sh"])

    job = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text())["jobs"]["ops-ci-guards"]
    assert "if" not in job, "ops-ci-guards must run on every pull request"
    runs = [s.get("run", "") for s in job["steps"]]
    guards = [r for r in runs if "set +e" in r and "for guard in" in r]
    assert len(guards) == 1 and "ops/ci/check-saltlick-pin.py" in guards[0].split()
    assert "python3 ops/ci/check-saltlick-pin.py --self-test" in runs
