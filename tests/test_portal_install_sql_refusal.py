#!/usr/bin/env python3
"""The portal store refuses, by name, a portal image that has no installer.

roles/goat-zenoh-portal-store installs the registry schema with the portal
image's `install-sql` when portal_store_install_sql is true. A deployment's own
pins can keep the portal on an image built before the installer (ADR 1288),
which this repository's checks cannot see. Before it runs `install-sql`, the
role asks the image for `install-sql --schema-version`; an image that prints
no version stops the play with GB-586, naming the image and both ways out,
not with the image's usage text. These cases run the role's task file under a
stand-in docker."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-zenoh-portal-store"
TASKS = ROLE / "tasks/schema-install.yml"
CATALOG = ROOT / "ops/errors/catalog.d/GB-586.yaml"

FAKE_DOCKER = r'''#!/usr/bin/env bash
printf 'docker %s\n' "$*" >> "$FAKE_LOG"
# docker exec -i reads all of its stdin, as the role's script copy needs; a stand-in
# that exits without reading it fails that task with a broken pipe whenever it exits
# before Ansible has written the script.
case "$1 $2" in "exec -i") cat > /dev/null ;; esac
case "$*" in
  *"install-sql --schema-version"*)
    if [ "$FAKE_HAS_INSTALLER" = 1 ]; then echo 22; exit 0; fi
    echo 'usage: goat-zenoh-portal [serve|migrate]' >&2; exit 2 ;;
  *install-sql*) echo 'stop-after-version-check' >&2; exit 97 ;;
esac
exit 0
'''

PLAY = """
- hosts: localhost
  gather_facts: false
  vars:
    portal_image: ghcr.io/example/goat-zenoh-portal@sha256:{digest}
    portal_db_container: postgres-a
    portal_db_name: portal_registry
    portal_db_owner: portal_owner
    portal_db_user: portal
    portal_registry_install_upto: 0
  tasks:
    - name: the role's schema install
      ansible.builtin.include_tasks: {tasks}
"""


def task_names(path):
    return [t.get("name", "") for t in yaml.safe_load(path.read_text())]


class Order(unittest.TestCase):
    def test_the_version_check_comes_before_the_install_sql_run(self):
        names = task_names(TASKS)
        check = [i for i, n in enumerate(names) if "has the installer" in n]
        run = [i for i, n in enumerate(names) if "the install SQL from the portal image" in n]
        self.assertEqual(len(check), 1, names)
        self.assertEqual(len(run), 1, names)
        self.assertLess(check[0], run[0])

    def test_the_catalog_names_gb_586(self):
        entry = yaml.safe_load(CATALOG.read_text())
        self.assertEqual(entry["code"], "GB-586")
        self.assertIn("GB-586: ", entry["matches"])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
class Run(unittest.TestCase):
    def run_play(self, has_installer):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            docker = d / "bin/docker"
            docker.write_text(FAKE_DOCKER)
            docker.chmod(0o755)
            play = d / "play.yml"
            play.write_text(PLAY.format(digest="d" * 64, tasks=TASKS))
            env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", FAKE_LOG=str(d / "log"),
                       FAKE_HAS_INSTALLER="1" if has_installer else "0", ANSIBLE_NOCOLOR="1")
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
                               env=env, capture_output=True, text=True)
            log = (d / "log").read_text() if (d / "log").exists() else ""
            return r, log

    def test_an_image_without_the_installer_stops_with_gb_586(self):
        r, log = self.run_play(False)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("GB-586: ", out)
        self.assertIn("d" * 12, out)
        self.assertIn("portal_store_install_sql", out)
        self.assertNotIn("--owner", log, "install-sql ran after the version check failed")

    def test_an_image_with_the_installer_goes_on_to_install_sql(self):
        r, log = self.run_play(True)
        self.assertNotIn("GB-586", r.stdout + r.stderr)
        self.assertIn("install-sql --owner", log)


if __name__ == "__main__":
    unittest.main()
