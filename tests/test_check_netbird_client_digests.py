"""ops/ci/check-netbird-client-digests.py: every netbird client version pinned has both release digests.

The netbird-client-pin role installs NetBird's release .deb on a host whose apt
repository lacks the pinned version, and only when the role declares that
version's digest for the host's architecture. A pin with no digest stops a
stand-up at the role. The check reads the role's digest table and the versions
pinned in this repository (the VM harness's NB_VERSION and every
`netbird_version:` in a YAML file under ops/ansible), plus any version or
values directory given on its command line, and refuses each version without
both the amd64 and the arm64 digest.

Run: python3 -m pytest tests/test_check_netbird_client_digests.py
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "ops/ci/check-netbird-client-digests.py"

DEFAULTS = """netbird_version: ""
netbird_client_pin_deb_sha256:
  "0.75.1":
    amd64: "{a}"
    arm64: "{a}"
  "0.70.0":
    amd64: "{a}"
""".format(a="0" * 64)


class CheckNetbirdClientDigests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.d)])
        role = self.d / "ops/ansible/roles/netbird-client-pin/defaults"
        role.mkdir(parents=True)
        (role / "main.yml").write_text(DEFAULTS)
        (self.d / "ops/e2e/vm").mkdir(parents=True)
        (self.d / "ops/e2e/vm/founder.sh").write_text('NB_VERSION="0.75.1"   # the client\n')
        gv = self.d / "ops/ansible/group_vars/_examples/zagros_alpha_hosts"
        gv.mkdir(parents=True)
        (gv / "vars.yml").write_text('netbird_version: "0.75.1"\n')

    def run_check(self, *args, root=None):
        return subprocess.run([sys.executable, str(CHECK), "--root", str(root or self.d), *args],
                              capture_output=True, text=True, timeout=60)

    def test_versions_with_both_digests_pass(self):
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0.75.1", r.stdout)

    def test_a_pinned_version_with_no_digest_is_refused_with_where_it_is_pinned(self):
        p = self.d / "ops/ansible/group_vars/_examples/zagros_alpha_hosts/vars.yml"
        p.write_text('site_id: alpha\nnetbird_version: "0.76.3"\n')
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("0.76.3", r.stdout)
        self.assertIn("zagros_alpha_hosts/vars.yml:2", r.stdout)
        self.assertIn("netbird_0.76.3_checksums.txt", r.stdout)

    def test_the_harness_pin_is_read(self):
        (self.d / "ops/e2e/vm/founder.sh").write_text('NB_VERSION="0.76.3"\n')
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("ops/e2e/vm/founder.sh:1", r.stdout)

    def test_a_version_missing_one_architecture_is_refused(self):
        r = self.run_check("--version", "0.70.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("arm64", r.stdout)

    def test_an_empty_pin_is_no_pin(self):
        p = self.d / "ops/ansible/group_vars/_examples/zagros_alpha_hosts/vars.yml"
        p.write_text('netbird_version: ""\n')
        self.assertEqual(self.run_check().returncode, 0)

    def test_a_deployments_values_directory_is_read(self):
        overlay = self.d / "overlay/group_vars/beta_hosts"
        overlay.mkdir(parents=True)
        (overlay / "vars.yml").write_text("netbird_version: 0.76.3\n")
        r = self.run_check("--values", str(self.d / "overlay"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("beta_hosts/vars.yml:1", r.stdout)

    def test_this_repository_passes(self):
        r = self.run_check(root=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_role_carries_netbird_0_76_3(self):
        # A goatnet pinning 0.76.3 on hosts whose apt repository lacks it
        # installs the release .deb; both digests from
        # https://github.com/netbirdio/netbird/releases/download/v0.76.3/netbird_0.76.3_checksums.txt
        r = self.run_check("--version", "0.76.3", root=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
