"""The postgres-spock roles accept the pin ops/pins/fleet-pins.yaml carries.

roles/postgres-spock-plan and roles/postgres-spock-image each open with an
assert that postgres_spock_image is pinned by digest. The fleet value is
written registry/repo:tag@sha256:<digest>, and a registry may carry a port
(a goatnet's own registry), so the assert takes an optional port and an
optional tag and still requires the digest. This test runs each role's own
assert task through ansible-playbook with the fleet value, rendered as a play
renders it, so a change to the pin's form that the roles refuse fails here.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "ops/pins/fleet-pins.yaml"
ROLES = ("postgres-spock-plan", "postgres-spock-image")
TASK = "the pin is a digest"
DIGEST = "sha256:" + "0" * 64


def assert_task(role: str) -> dict:
    tasks = yaml.safe_load((ROOT / f"ops/ansible/roles/{role}/tasks/main.yml").read_text())
    found = [t for t in tasks if isinstance(t, dict) and t.get("name") == f"{role} | {TASK}"]
    if len(found) != 1:
        raise AssertionError(f"roles/{role}/tasks/main.yml: {len(found)} tasks named '{role} | {TASK}'; want one")
    return found[0]


def fleet_value() -> str:
    rows = [r for r in yaml.safe_load(PINS.read_text())["components"].values()
            if isinstance(r, dict) and r.get("var") == "postgres_spock_image"]
    if len(rows) != 1:
        raise AssertionError(f"{PINS}: {len(rows)} rows pin postgres_spock_image; want one")
    return rows[0]["fleet"]


def run_assert(role: str, image: str) -> subprocess.CompletedProcess:
    play = [{
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "vars": {"ghcr_org": "usareur-af", "postgres_spock_image": image},
        "tasks": [assert_task(role)],
    }]
    with tempfile.TemporaryDirectory() as d:
        pb = Path(d) / "play.yml"
        pb.write_text(yaml.safe_dump(play, sort_keys=False))
        env = dict(os.environ, ANSIBLE_STDOUT_CALLBACK="default", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(pb)],
                              capture_output=True, text=True, env=env, timeout=120)


class PinFormat(unittest.TestCase):
    def check(self, image: str, accepted: bool):
        for role in ROLES:
            with self.subTest(role=role, image=image):
                r = run_assert(role, image)
                self.assertEqual(r.returncode == 0, accepted, f"{role}: {image}\n{r.stdout}\n{r.stderr}")

    def test_the_fleet_pin_passes_both_asserts(self):
        self.check(fleet_value(), True)

    def test_a_registry_port_and_a_tag(self):
        self.check(f"registry.example:5000/usareur-af/postgres-spock:sha-0123456@{DIGEST}", True)

    def test_digest_only(self):
        self.check(f"ghcr.io/usareur-af/postgres-spock@{DIGEST}", True)

    def test_a_tag_without_a_digest_is_refused(self):
        self.check("ghcr.io/usareur-af/postgres-spock:sha-0123456", False)

    def test_no_registry_is_refused(self):
        self.check(f"postgres-spock:sha-0123456@{DIGEST}", False)

    def test_a_short_digest_is_refused(self):
        self.check("ghcr.io/usareur-af/postgres-spock:sha-0123456@sha256:00", False)

    def test_both_roles_check_the_same_pattern(self):
        plan, image = (assert_task(r)["ansible.builtin.assert"]["that"] for r in ROLES)
        self.assertEqual(plan, image)


if __name__ == "__main__":
    unittest.main()
