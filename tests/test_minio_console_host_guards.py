#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_minio_console_host_guards.py: `goatbuilder deploy minio-console` runs
# minio-console-deploy.yml on every member group of a goatnet that lists it. The
# play therefore guards the host itself, in each of its two plays, before
# anything is written:
#   - a host at a joining site (goatnet_founder: false) ends with one line: the
#     console's OAuth2 client is a write to the identity service, which stays at
#     the founding site (gate row I4);
#   - a host that declares minio_enabled: false ends with one line;
#   - any other host goes on to the client role's own checks.
#
# The play runs for real against localhost (connection local, no become). Skips
# without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1.

import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
ANSIBLE = os.path.join(REPO, "ops", "ansible")
PLAY = "minio-console-deploy.yml"
JOINER_LINE = "it is at a joining site"
NO_MINIO_LINE = "it declares no MinIO (minio_enabled: false)"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def run(tmp, *extra):
    inv = os.path.join(tmp, "inv.ini")
    with open(inv, "w") as f:
        f.write("[zagros_hosts]\nlocalhost ansible_connection=local\n")
    # The client role's hub-only gate (roles/ory/tasks/hub-only.yml) reads the
    # site's hub record through docker; the stand-in answers as the hub.
    hub_record = os.path.join(ANSIBLE, "tests", "hub-record")
    env = dict(os.environ, PATH=hub_record + os.pathsep + os.environ.get("PATH", ""),
               ANSIBLE_ROLES_PATH=os.path.join(ANSIBLE, "roles"),
               ANSIBLE_LOCAL_TEMP=os.path.join(tmp, "ansible-tmp"), ANSIBLE_NOCOLOR="1",
               ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_CACHE_PLUGIN="memory")
    r = subprocess.run(
        ["ansible-playbook", "-i", inv, os.path.join(ANSIBLE, PLAY), "-e", "target=zagros_hosts",
         "-e", "ansible_become=false", "-e", "site_id=zagros",
         "-e", "rollback_ledger_dir=" + os.path.join(tmp, "ledger")] + list(extra),
        cwd=ANSIBLE, env=env, capture_output=True, text=True, timeout=300)
    return r, r.stdout + r.stderr


def tasks(out):
    return [l[len("TASK ["):l.rfind("]")] for l in out.splitlines() if l.startswith("TASK [")]


class Guards(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def ended_quietly(self, r, out, line):
        self.assertEqual(r.returncode, 0, out)
        self.assertRegex(out, r"localhost\s*:\s*ok=\d+\s+changed=0\s+unreachable=0\s+failed=0", out)
        self.assertIn(line, out)
        self.assertFalse([t for t in tasks(out) if t.startswith(("minio-oidc-client :", "minio :", "rollback-ledger :"))],
                         "nothing after the guard runs: %s" % tasks(out))

    def test_a_joining_site_is_left_as_it_is(self):
        r, out = run(self.tmp, "-e", "goatnet_founder=false")
        self.ended_quietly(r, out, JOINER_LINE)

    def test_a_host_with_no_minio_is_left_as_it_is(self):
        r, out = run(self.tmp, "-e", "minio_enabled=false")
        self.ended_quietly(r, out, NO_MINIO_LINE)

    def test_the_founding_site_goes_on_to_the_client_role(self):
        _, out = run(self.tmp)
        self.assertNotIn(JOINER_LINE, out)
        self.assertNotIn(NO_MINIO_LINE, out)
        self.assertIn("minio-oidc-client : Require MinIO OIDC client secret", tasks(out), out)


if __name__ == "__main__":
    unittest.main()
