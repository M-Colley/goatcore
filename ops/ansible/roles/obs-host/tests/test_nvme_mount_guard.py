#!/usr/bin/env python3
"""Run the obs-host role's NVMe mount check against localhost, on each tier.

The emmc tier keeps its data root on the root filesystem, so it must not be
refused for a missing /opt/docker-data; the nvme tier must be."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
import yaml

ROLE = Path(__file__).resolve().parents[1]
GUARD = ROLE / "tasks/nvme-mount-guard.yml"
MOUNT = Path("/opt/docker-data")


def run(tier):
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
             "vars": {"obs_storage_tier": tier},
             "tasks": [{"ansible.builtin.import_tasks": str(GUARD)}]}]
    with tempfile.TemporaryDirectory() as tmp:
        playbook = Path(tmp) / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(playbook)],
                              capture_output=True, text=True, env=env, timeout=120)


class NvmeMountGuard(unittest.TestCase):
    def test_the_emmc_tier_is_not_refused_for_a_missing_nvme_mount(self):
        if MOUNT.exists():
            self.skipTest("this machine has /opt/docker-data")
        p = run("emmc")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("skipped=2", p.stdout, "both the stat and the assert are skipped")
        self.assertIn("failed=0", p.stdout)

    def test_the_nvme_tier_is_refused_without_its_mount(self):
        if MOUNT.exists():
            self.skipTest("this machine has /opt/docker-data")
        p = run("nvme")
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertIn("/opt/docker-data is missing on this host", p.stdout)

    def test_the_role_runs_the_check_only_through_the_guard_file(self):
        main = (ROLE / "tasks/main.yml").read_text()
        self.assertIn("ansible.builtin.import_tasks: nvme-mount-guard.yml", main)
        self.assertNotIn("path: /opt/docker-data", main, "the check is not repeated unconditionally")


if __name__ == "__main__":
    unittest.main()
