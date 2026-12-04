#!/usr/bin/env python3
"""Every role's declared packages install from the site bundle's package mirror alone
(docs/design/site-bundle.md section 4, item 3).

ops/ci/check-roles-install-offline.py takes the package set and where each package
comes from (ops/scripts/bundle-packages.py --json), mirrors the set with
ops/scripts/bundle-apt.sh, then installs each declared list (a role's package
variable, or a node class's packages) in its own container with no network and the
mirror as its only package source. A list whose package or dependency is not in the
mirror fails, naming the list and the package. A package the Ubuntu archive does not
carry (from a third-party source) is left out of the install and listed.

Without docker: how the lists are formed from the package set, and the sources the
container reads from a mirror's dists/. With GOAT_BUNDLE_APT_TEST=1 (the
site-bundle-no-network workflow): the whole check, against Ubuntu's archive.

Run: python3 tests/test_roles_install_offline.py
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/check-roles-install-offline.py"


def check():
    spec = importlib.util.spec_from_file_location("check_roles_install_offline", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Lists(unittest.TestCase):
    def test_each_list_holds_the_packages_that_name_it(self):
        got = check().lists({"chrony": ["ntp-hygiene:ntp_hygiene_packages", "node-classes.yaml:x86-tpm2"],
                             "tpm2-tools": ["node-classes.yaml:x86-tpm2"]})
        self.assertEqual(got, {"node-classes.yaml:x86-tpm2": ["chrony", "tpm2-tools"],
                               "ntp-hygiene:ntp_hygiene_packages": ["chrony"]})

    def test_a_package_the_archive_does_not_carry_is_split_out(self):
        install, absent = check().split(["docker-ce", "ca-certificates"], {"docker-ce"})
        self.assertEqual((install, absent), (["ca-certificates"], ["docker-ce"]))


class Sources(unittest.TestCase):
    def test_the_container_reads_each_suite_and_component_the_mirror_holds(self):
        with tempfile.TemporaryDirectory() as d:
            apt = Path(d) / "apt"
            for suite, comp in (("noble", "main"), ("noble", "universe"), ("noble-security", "main")):
                (apt / "dists" / suite / comp / "binary-amd64").mkdir(parents=True)
                (apt / "dists" / suite / "InRelease").write_text("signed")
            self.assertEqual(check().sources(apt, "/out/apt"), [
                "deb file:/out/apt noble main universe",
                "deb file:/out/apt noble-security main",
            ])

    def test_a_mirror_with_no_suite_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                check().sources(Path(d) / "apt", "/out/apt")


@unittest.skipUnless(os.environ.get("GOAT_BUNDLE_APT_TEST") == "1", "needs docker and Ubuntu's archive: set GOAT_BUNDLE_APT_TEST=1")
class Offline(unittest.TestCase):
    def test_every_declared_list_installs_with_no_network(self):
        self.assertTrue(shutil.which("docker"), "docker is not on PATH")
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o755)
            r = subprocess.run([sys.executable, str(SCRIPT), "--out", d], capture_output=True, text=True)
            print(r.stdout, r.stderr[-3000:])
            self.assertEqual(r.returncode, 0, "a declared list did not install from the mirror alone")
            self.assertIn("installed with no network", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
