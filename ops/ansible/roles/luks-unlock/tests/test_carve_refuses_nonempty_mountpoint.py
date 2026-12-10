"""luks-unlock refuses, at its first step, to mount an encrypted LV where a mount
would hide something: over a directory that holds files and is not a mount (a node
whose baseline ran before its encryption has Docker's state there), over a symlink,
or where another device is already mounted. A mount point that is the LV itself
mounted (a re-run), absent, or empty passes.

The test takes the role's mount-point check (tasks/encrypted-lv-mount-point-check.yml)
and runs it on localhost only (connection local, no privilege, no LVM), against
temporary directories as mount points. For the mounted cases, mountpoint, findmnt and
lsblk are stand-ins on PATH. It also checks that main.yml runs the check before
anything else in the role: the apt install and the installer partition's keyslots.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
TASKS = HERE.parent / "tasks"
CHECK = TASKS / "encrypted-lv-mount-point-check.yml"


def tasks():
    return yaml.safe_load(CHECK.read_text())


def run(mount_points, mounted_from=None, check=False):
    """mount_points: {LV name: path}. mounted_from: None for real commands, or the
    MAJ:MIN findmnt reports for the mount point (the LV is 253:1)."""
    lvs = [{"name": n, "vg": "ubuntu-vg", "mount_point": mp} for n, mp in mount_points.items()]
    play = [{"hosts": "localhost", "gather_facts": False, "vars": {"luks_encrypted_lvs": lvs}, "tasks": tasks()}]
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False")
        if mounted_from:
            b = Path(tmp) / "bin"
            b.mkdir()
            for name, body in {"mountpoint": "exit 0",
                               "findmnt": f'case "$*" in *MAJ:MIN*) echo "{mounted_from}";; *) echo /dev/sdz1;; esac',
                               "lsblk": 'echo " 253:1"'}.items():
                (b / name).write_text(f"#!/bin/bash\n{body}\n")
                (b / name).chmod(0o755)
            env["PATH"] = f"{b}:{env['PATH']}"
        (Path(tmp) / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local",
                            "-e", json.dumps({"ansible_python_interpreter": sys.executable}),
                            f"{tmp}/play.yml"] + (["--check"] if check else []),
                           env=env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class MountPointCheck(unittest.TestCase):
    def test_the_role_checks_before_it_changes_anything(self):
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        first = main[0]
        self.assertEqual(first.get("ansible.builtin.include_tasks"), "encrypted-lv-mount-point-check.yml", first)
        self.assertIn("(luks_encrypted_lvs | default([])) | length > 0", str(first.get("when")), first)
        # The check is done once, there, and not again inside the carve.
        self.assertNotIn("probe each mount point", (TASKS / "encrypted-lv-carve.yml").read_text())

    def test_a_directory_holding_files_is_refused_naming_it(self):
        with tempfile.TemporaryDirectory() as d:
            held = Path(d) / "docker-data"
            (held / "docker").mkdir(parents=True)
            (held / "docker" / "state").write_text("x")
            empty = Path(d) / "empty"
            empty.mkdir()
            rc, out = run({"docker-data": str(held), "logs": str(empty)})
            self.assertNotEqual(rc, 0, out)
            self.assertIn(f"{held} holds files", out)
            self.assertNotIn(f"{empty} holds files", out)
            self.assertNotIn("Nothing was changed", out)

    def test_check_mode_still_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "f").write_text("x")
            rc, out = run({"docker-data": d}, check=True)
            self.assertNotEqual(rc, 0, out)

    def test_a_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "docker-data"
            link.symlink_to(Path(d) / "nowhere")
            rc, out = run({"docker-data": str(link)})
            self.assertNotEqual(rc, 0, out)
            self.assertIn(str(link), out)

    def test_another_device_mounted_there_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out = run({"docker-data": d}, mounted_from="8:17")
            self.assertNotEqual(rc, 0, out)
            self.assertIn("/dev/sdz1", out)

    def test_the_lv_itself_mounted_there_passes(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out = run({"docker-data": d}, mounted_from="253:1")
            self.assertEqual(rc, 0, out)

    def test_empty_and_absent_pass(self):
        with tempfile.TemporaryDirectory() as d:
            empty = Path(d) / "empty"
            empty.mkdir()
            rc, out = run({"a": str(empty), "b": str(Path(d) / "absent")})
            self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
