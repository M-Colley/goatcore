"""A partner's bundle from group_vars (bundle_b64) is set once, while the SPIRE server
holds none for that trust domain, and never replaces a bundle it holds.

The bundle endpoint refreshes a partner's bundle after the one-time bootstrap. Once
the partner's CA rotates, the refreshed bundle is newer than the one written in
group_vars, and setting the group_vars one on every deploy took the server back to
it. The role now sets it only when the server answers NotFound for that trust
domain; any other answer stops the run.

Each case runs the role's tasks/partner-bundle-bootstrap.yml on localhost with
ansible-playbook and a stand-in docker that keeps the server's bundles in a file.

Checked:
  - none held: the decoded bundle is set;
  - one held: nothing is set, and the held bundle stays; when it differs from
    bundle_b64, the run says so and names the command that replaces it; when it is
    the same, it says nothing;
  - several partners, a trust domain written with spiffe://, and entries with no or an
    empty bundle_b64: each partner held is left, each one not held is set, the rest
    are not read;
  - the held check answers neither a bundle nor NotFound: refused, nothing set;
  - federation off: nothing is read or set.

Run: python3 -m pytest tests/test_spire_partner_bundle_bootstrap.py
"""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks/partner-bundle-bootstrap.yml"
TD = "partner-a.example.org"
NEW = "-----BEGIN CERTIFICATE-----\nTkVX\n-----END CERTIFICATE-----\n"
REFRESHED = "-----BEGIN CERTIFICATE-----\nUkVGUkVTSEVE\n-----END CERTIFICATE-----\n"

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    state = os.environ["FAKE_STATE"]
    held = json.load(open(state))
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(("list" if "list" in args else "set" if "set" in args else "?") + "\\n")
    if "list" in args:
        if os.environ.get("FAKE_LIST_ERROR"):
            sys.exit("rpc error: code = Unavailable desc = connection refused")
        pem = held.get(args[args.index("-id") + 1])
        if pem is None:
            sys.exit("rpc error: code = NotFound desc = no such bundle")
        sys.stdout.write(pem)
    elif "set" in args:
        if "-i" not in args:
            sys.exit("stand-in docker: bundle set without -i reads no stdin")
        held[args[args.index("-id") + 1]] = sys.stdin.read()
        json.dump(held, open(state, "w"))
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class PartnerBundleBootstrap(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(STAND_IN)
        docker.chmod(0o755)

    def run_with(self, held, enabled=True, list_error=False, entries=None):
        state, log = self.tmp / "state.json", self.tmp / "calls.log"
        state.write_text(json.dumps(held))
        log.write_text("")
        entries = entries or [{"trust_domain": TD, "bundle_endpoint_url": "https://192.0.2.9:8443",
                               "endpoint_spiffe_id": f"spiffe://{TD}/spire/server",
                               "bundle_b64": base64.b64encode(NEW.encode()).decode()}]
        play = self.tmp / "play.yml"
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                spire_bin_dir: /opt/spire/bin
                spire_federation_enabled: {json.dumps(enabled)}
                spire_federates_with: {json.dumps(entries)}
              tasks:
                - ansible.builtin.import_tasks: {TASKS}
            """))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   FAKE_STATE=str(state), FAKE_LOG=str(log), FAKE_LIST_ERROR="1" if list_error else "")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)], env=env, capture_output=True, text=True)
        return r, json.loads(state.read_text()), log.read_text().split()

    def test_none_held_sets_the_decoded_bundle(self):
        r, held, calls = self.run_with({})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{TD}": NEW})
        self.assertEqual(calls, ["list", "set"])

    def test_a_held_bundle_is_never_replaced(self):
        r, held, calls = self.run_with({f"spiffe://{TD}": REFRESHED})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{TD}": REFRESHED})
        self.assertEqual(calls, ["list"])

    def test_a_held_bundle_that_differs_is_named_with_the_command_that_replaces_it(self):
        r, _, _ = self.run_with({f"spiffe://{TD}": REFRESHED})
        self.assertIn("WARNING the bundle this server holds for " + TD, r.stdout)
        self.assertIn(f"bundle delete -id spiffe://{TD}", r.stdout)

    def test_a_held_bundle_that_is_the_same_says_nothing(self):
        r, held, calls = self.run_with({f"spiffe://{TD}": NEW})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("WARNING the bundle", r.stdout)
        self.assertEqual(calls, ["list"])

    def test_several_partners_each_take_their_own_bundle_once(self):
        b = "-----BEGIN CERTIFICATE-----\nQkJC\n-----END CERTIFICATE-----\n"
        entries = [
            {"trust_domain": TD, "bundle_b64": base64.b64encode(NEW.encode()).decode()},
            {"trust_domain": "spiffe://partner-b.example.org", "bundle_b64": base64.b64encode(b.encode()).decode()},
            {"trust_domain": "partner-c.example.org", "bundle_b64": ""},
            {"trust_domain": "partner-d.example.org"},
        ]
        r, held, calls = self.run_with({f"spiffe://{TD}": REFRESHED}, entries=entries)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{TD}": REFRESHED, "spiffe://partner-b.example.org": b})
        self.assertEqual(calls, ["list", "list", "set"])

    def test_a_held_check_that_answers_neither_is_refused(self):
        r, held, calls = self.run_with({}, list_error=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual((held, calls), ({}, ["list"]))

    def test_federation_off_reads_and_sets_nothing(self):
        r, held, calls = self.run_with({}, enabled=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((held, calls), ({}, []))


if __name__ == "__main__":
    unittest.main()
