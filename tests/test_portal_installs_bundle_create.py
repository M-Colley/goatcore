#!/usr/bin/env python3
"""The portal role installs bundle-create where the portal bind-mounts it, or refuses.

With portal_bundle_create_bin set (the zagros example group_vars set it), the
compose file bind-mounts that host path into the portal. Docker makes an empty
directory at a missing bind-mount source, and every machine enrolment then answers
500 {"code": "mint"} ("fork/exec .../bundle-create: permission denied"). The role
builds and installs a missing binary before it renders the compose file, as it does
for cert-sign, and refuses a directory."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/goat-zenoh-portal/tasks"


def tasks(name):
    return yaml.safe_load((TASKS / name).read_text())


def named(ts, prefix):
    return next(t for t in ts if t.get("name", "").startswith(prefix))


class ThePortalInstallsBundleCreate(unittest.TestCase):
    def setUp(self):
        self.main = tasks("main.yml")
        self.block = named(self.main, "Assert the host bundle-create binary exists and is a FILE")

    def test_it_runs_only_when_the_portal_mounts_bundle_create(self):
        self.assertEqual(self.block["when"], ["portal_bundle_create_bin | length > 0",
                                              "not (portal_cert_sign_fake | bool)"])

    def test_the_binary_is_built_every_run_and_a_directory_refused(self):
        steps = self.block["block"]
        self.assertEqual(steps[0]["ansible.builtin.stat"]["path"], "{{ portal_bundle_create_bin }}")
        self.assertEqual(steps[1]["ansible.builtin.include_tasks"], "bundle-create-install.yml")
        self.assertEqual(steps[1]["when"], "not (portal_bundle_create_stat.stat.isdir | default(false))")
        that = steps[3]["ansible.builtin.assert"]["that"]
        self.assertIn("portal_bundle_create_stat_after.stat.isreg | default(false)", that)

    def test_it_comes_before_the_compose_file_is_rendered(self):
        names = [t.get("name", "") for t in self.main]
        self.assertLess(names.index(self.block["name"]), names.index("Render docker-compose for portal"))

    def test_the_install_builds_bundle_create_and_puts_it_at_the_mounted_path(self):
        ts = tasks("bundle-create-install.yml")
        argv = ts[0]["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[-1], "./cmd/bundle-create")
        self.assertIn("nopiv", argv)
        self.assertEqual(ts[0]["environment"]["CGO_ENABLED"], "0")
        self.assertEqual(ts[1]["ansible.builtin.copy"]["dest"], "{{ portal_bundle_create_bin }}")
        self.assertEqual(ts[1]["ansible.builtin.copy"]["mode"], "0755")

    def test_a_new_binary_recreates_the_portal_and_the_build_is_reproducible(self):
        # A restart keeps the mount the container was made with: one made over the
        # directory docker left fails "not a directory". The copy changes the host only
        # when the build does, which -trimpath and -buildvcs=false keep to source changes.
        ts = tasks("bundle-create-install.yml")
        self.assertEqual(ts[1]["register"], "portal_bundle_create_installed")
        self.assertNotIn("notify", ts[1])
        self.assertIn("-trimpath", ts[0]["ansible.builtin.command"]["argv"])
        self.assertIn("-buildvcs=false", ts[0]["ansible.builtin.command"]["argv"])
        up = named(self.main, "Bring up portal")["community.docker.docker_compose_v2"]
        self.assertIn("portal_bundle_create_installed.changed", up["recreate"])
        self.assertIn("'always'", up["recreate"])

    @unittest.skipUnless(shutil.which("go"), "needs go")
    def test_that_build_compiles(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(["env", "GOFIPS140=v1.0.0-c2097c7c", "go", "build", "-tags", "nopiv", "-o", str(Path(d) / "bundle-create"), "./cmd/bundle-create"],
                               cwd=ROOT / "ops/enrollment", env={**__import__("os").environ, "CGO_ENABLED": "0", "GOOS": "linux"},
                               capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
