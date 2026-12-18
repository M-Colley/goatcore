#!/usr/bin/env python3
"""The founder's bootstrap setup key is one use, and the play reports the stored limit.

site-bootstrap.yml phase 3 mints the key with `mgmt-host-bootstrap
create-setup-key --role bootstrap`. The mint passes `--usage 1`, and the notice
the operator reads takes its usage limit from the `usage_limit:` line the CLI
prints for the row it stored, never from a constant in the play. A key the CLI
reports with any other limit stops the play before its plaintext is shown.

The second test runs the play's own three tasks (read, refuse, show) through a
real ansible-playbook against stand-in CLI output.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / "ops/ansible/site-bootstrap.yml"
MINT = "mint bootstrap setup-key (single-use, role=bootstrap)"
READ = "read the usage limit the CLI stored for the bootstrap setup key"
REFUSE = "refuse a bootstrap setup key that is not single-use"
SHOW = "show bootstrap setup key"
PLAINTEXT = "0A1B2C3D-0000-4000-8000-000000000001"


def tasks():
    """Every task of the playbook by name, blocks included."""
    found = {}

    def walk(node):
        if isinstance(node, dict):
            if "name" in node:
                found.setdefault(node["name"], node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for n in node:
                walk(n)

    walk(yaml.safe_load(PLAYBOOK.read_text()))
    return found


def cli_output(limit):
    lines = ["setup_key_id: sk_0123456789ab", f"plaintext:    {PLAINTEXT}", "expires_in:   24h0m0s"]
    if limit is not None:
        lines.append(f"usage_limit:  {limit}")
    return "\n".join(lines) + "\n"


class BootstrapKeyIsSingleUse(unittest.TestCase):
    def test_the_mint_asks_for_one_use_and_the_notice_holds_no_constant(self):
        t = tasks()
        self.assertIn(MINT, t, "site-bootstrap.yml has no bootstrap setup-key mint task")
        cmd = " ".join(t[MINT]["ansible.builtin.command"]["cmd"].split())
        self.assertIn("create-setup-key", cmd)
        self.assertIn("--role bootstrap", cmd)
        self.assertRegex(cmd, r"--usage 1(\s|$)", "the bootstrap key is minted without --usage 1")
        order = list(t)
        self.assertLess(order.index(MINT), order.index(READ))
        self.assertLess(order.index(READ), order.index(REFUSE))
        self.assertLess(order.index(REFUSE), order.index(SHOW),
                        "the refusal must run before the task that shows the plaintext")
        msg = t[SHOW]["ansible.builtin.debug"]["msg"]
        self.assertNotIn("Usage limit: 1 peer (single-use)", msg, "the notice still prints a constant limit")
        self.assertIn("Usage limit: {{ bootstrap_key_usage_limit }}", msg)

    @unittest.skipUnless(shutil.which("ansible-playbook") or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1",
                         "ansible-playbook is not installed (CI sets GOAT_TEST_REQUIRE_ANSIBLE=1)")
    def test_ansible_shows_the_stored_limit_and_refuses_any_other(self):
        t = tasks()
        cases = [  # (the limit the CLI reports, or None for an image with no such line; rc; text shown; text absent)
            ("1", 0, "Usage limit: 1 peer (single-use, as stored)", "requested"),
            ("200", 2, "stored with a usage limit of 200, not 1", PLAINTEXT),
            ("0", 2, "stored with a usage limit of 0, not 1", PLAINTEXT),
            (None, 0, "Usage limit: 1 peer requested (--usage 1)", "as stored"),
        ]
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
        for limit, rc, shown, absent in cases:
            with self.subTest(reported=limit), tempfile.TemporaryDirectory() as d:
                d = Path(d)
                (d / "play.yml").write_text(yaml.safe_dump([{
                    "hosts": "localhost", "gather_facts": False, "become": False,
                    "vars": {"site_id": "zagros", "site_account_id": "acc_zagros_00000000",
                             "site_enrollment_dns": "mesh.example.org",
                             "create_key": {"stdout": cli_output(limit)}},
                    "tasks": [t[READ], t[REFUSE], t[SHOW]]}]))
                env.update({"ANSIBLE_BECOME": "False", "ANSIBLE_CONFIG": str(d / "none.cfg"),
                            "ANSIBLE_LOCAL_TEMP": str(d / "tmp"), "ANSIBLE_HOME": str(d / "home"),
                            "ANSIBLE_NOCOLOR": "1", "ANSIBLE_CALLBACK_RESULT_FORMAT": "yaml"})
                r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(d / "play.yml")],
                                   cwd=d, env=env, capture_output=True, text=True, timeout=300)
                out = r.stdout + r.stderr
                self.assertEqual(r.returncode, rc, out[-3000:])
                self.assertIn(shown, " ".join(out.split()), out[-3000:])
                self.assertNotIn(absent, out, out[-3000:])


if __name__ == "__main__":
    unittest.main()
