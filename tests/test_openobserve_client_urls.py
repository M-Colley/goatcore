"""Where OpenObserve answers is the deployment's to say (the one-build rule).

otel-collector's otel_openobserve_endpoint and obs-log-receiver's
obs_log_receiver_openobserve_url have no default. Unset, or not an http(s)
URL, each role stops before it changes anything, with its catalog code:
X-ANSIBLE-008 and X-ANSIBLE-009 (ops/errors/catalog.d/). A valid URL gets past
the check. The roles' tasks run on localhost with their defaults and this
case's values; the later steps stop on what this machine lacks, which is not
the check under test. Every case points the roles' directories into its own
temporary directory, and the valid-URL case runs in check mode, so no case
writes to the machine even where a later step would otherwise succeed.

Run: python3 -m pytest tests/test_openobserve_client_urls.py (needs ansible-playbook).
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
CATALOG = ROOT / "ops/errors/catalog.d"

CASES = {
    "otel-collector": ("otel_openobserve_endpoint", "X-ANSIBLE-008",
                       "http://192.0.2.20:5080/api/default", {"site_id": "test-site"}),
    "obs-log-receiver": ("obs_log_receiver_openobserve_url", "X-ANSIBLE-009", "http://192.0.2.20:5080",
                         {"obs_log_receiver_enabled": True,
                          "obs_log_receiver_listen_addr": "192.0.2.20",
                          "obs_log_receiver_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper@sha256:" + "1" * 64,
                          "obs_log_receiver_openobserve_user": "u",
                          "obs_log_receiver_openobserve_password": "p"}),
}


class ClientUrls(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            self.skipTest("ansible-playbook required")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_role(self, role, extra, check=False):
        case = self.tmp / "case.yml"
        case.write_text(yaml.safe_dump(extra))
        play = self.tmp / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "vars_files": [str(ROLES / role / "defaults/main.yml"), str(case)],
            "tasks": [{"ansible.builtin.include_tasks": str(ROLES / role / "tasks/main.yml")}]}]))
        env = {**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "false"}
        cmd = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)] + (["--check"] if check else [])
        return subprocess.run(cmd,
                              capture_output=True, text=True, env=env, timeout=180)

    def dirs(self):
        """Every directory either role writes, inside this case's temporary directory."""
        made = str(self.tmp / "made")
        return {"otel_compose_dir": made, "otel_data_root": made,
                "obs_log_receiver_compose_dir": made, "obs_log_receiver_svid_dir": made + "/svid",
                "obs_log_receiver_data_dir": made + "/data"}

    def test_no_default(self):
        for role, (var, _, _, _) in CASES.items():
            with self.subTest(role=role):
                d = yaml.safe_load((ROLES / role / "defaults/main.yml").read_text())
                self.assertEqual(d[var], "")

    def test_unset_or_not_a_url_stops_with_the_catalog_code(self):
        for role, (var, code, _, base) in CASES.items():
            for bad in ("", "host.docker.internal:5080", "file:///tmp/x"):
                with self.subTest(role=role, value=bad):
                    r = self.run_role(role, {**base, var: bad, **self.dirs()})
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(code + ":", r.stdout)
                    self.assertIn("Nothing was changed", r.stdout)
                    self.assertFalse((self.tmp / "made").exists())

    def test_a_url_gets_past_the_check(self):
        for role, (var, code, good, base) in CASES.items():
            with self.subTest(role=role):
                r = self.run_role(role, {**base, var: good, **self.dirs()}, check=True)
                self.assertNotIn(code + ":", r.stdout)
                self.assertFalse((self.tmp / "made").exists())

    def test_each_code_is_in_the_catalog(self):
        for role, (_, code, _, _) in CASES.items():
            with self.subTest(code=code):
                entry = yaml.safe_load((CATALOG / f"{code}.yaml").read_text())
                self.assertEqual(entry["code"], code)
                self.assertEqual(entry["tool"], "ansible")


if __name__ == "__main__":
    unittest.main()
