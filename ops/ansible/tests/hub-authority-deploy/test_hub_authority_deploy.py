"""hub-authority-deploy.yml: the pinned install of the hub-authority guard (ADR 1205 D10).

Each case runs the play in place against one localhost host (connection local, no
privilege) with a stub `docker` first on PATH. The stub records every call and the
SQL it is given, and answers the ownership checks as a healthy site would. The
ledger goes to a temporary directory.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[1]
PLAY = ANSIBLE / "hub-authority-deploy.yml"
SQL = ANSIBLE.parent / "postgres/spock/hub-authority/kratos.sql"
PIN = "hub-authority@sha256:" + hashlib.sha256(SQL.read_bytes()).hexdigest()

STUB = r"""#!/bin/sh
# Records each call (argv on one line, then stdin) and answers like a healthy site.
log="$STUB_LOG"
printf 'CALL %s\n' "$*" >> "$log"
case "$*" in
  *" -i "*) cat >> "$log"; printf '\nEND\n' >> "$log" ;;
esac
case "$*" in
  *datdba*) echo postgres ;;
  *"count(*)"*) echo 0 ;;
esac
exit 0
"""


def run(host_vars, extra_vars=None):
    """Returns (returncode, docker log, ledger rows, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "bin").mkdir()
        stub = root / "bin/docker"
        stub.write_text(STUB)
        stub.chmod(0o755)
        log = root / "docker.log"
        log.write_text("")
        ledger = root / "ledger"
        hv = dict({"ansible_connection": "local", "ansible_python_interpreter": sys.executable}, **host_vars)
        (root / "inventory.yml").write_text(json.dumps({"all": {"hosts": {"site-a": hv}}}))
        ev = dict({"target": "all", "ansible_become": False, "hub_authority_ref": PIN,
                   "rollback_ledger_dir": str(ledger),
                   "rollback_ledger_owner": os.getuid(), "rollback_ledger_group": os.getgid()},
                  **(extra_vars or {}))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml",
                   PATH=f"{root / 'bin'}:{os.environ['PATH']}", STUB_LOG=str(log))
        for k in ("GOAT_DEPLOY_SOURCE_TREE", "GOAT_DEPLOY_OFFLINE", "GOAT_DEPLOY_LADDER_SKIP"):
            env.pop(k, None)
        p = subprocess.run(["ansible-playbook", "-i", str(root / "inventory.yml"), str(PLAY),
                            "-e", json.dumps(ev)], capture_output=True, text=True, env=env, cwd=ANSIBLE)
        rows_file = ledger / "deploy-history.jsonl"
        rows = [json.loads(l) for l in rows_file.read_text().splitlines()] if rows_file.exists() else []
        return p.returncode, log.read_text(), rows, p.stdout + p.stderr


SITE = {"router_role": "A", "participates_in_spock": True, "goatnet_hub_site": "zagros_a"}


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class HubAuthorityDeploy(unittest.TestCase):
    def test_installs_the_pinned_sql_writes_the_hub_and_a_ledger_row(self):
        rc, log, rows, out = run(SITE)
        self.assertEqual(rc, 0, out)
        self.assertIn("CREATE TRIGGER goat_platform_admin_ceiling", log)
        self.assertIn("--single-transaction", log)
        self.assertIn("hub=zagros_a", log)
        self.assertIn("ALTER SYSTEM SET goat.hub_site", log)
        self.assertNotIn("CREATE TABLE IF NOT EXISTS public.goat_revocations", log)
        self.assertEqual([r.get("ref") for r in rows], [PIN], out)
        self.assertEqual(rows[0].get("action"), "deploy", rows)

    def test_an_inventory_path_for_the_sql_does_not_change_what_is_installed(self):
        with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False) as f:
            f.write("SELECT 'not the pinned sql';\n")
        try:
            rc, log, rows, out = run(dict(SITE, ory_spock_platform_admin_ceiling_sql=f.name))
        finally:
            os.unlink(f.name)
        self.assertEqual(rc, 0, out)
        self.assertIn("CREATE TRIGGER goat_platform_admin_ceiling", log)
        self.assertNotIn("not the pinned sql", log)
        self.assertEqual([r.get("ref") for r in rows], [PIN], out)

    def test_checks_ownership_of_kratos_only_before_installing(self):
        rc, log, _, out = run(SITE)
        self.assertEqual(rc, 0, out)
        calls = [l for l in log.splitlines() if l.startswith("CALL ")]
        owner = next(i for i, c in enumerate(calls) if "datdba" in c)
        install = next(i for i, c in enumerate(calls) if "--single-transaction" in c)
        self.assertLess(owner, install)
        self.assertIn("datname = 'kratos'", calls[owner])
        self.assertFalse(any("hydra" in c for c in calls), calls)

    def test_a_b_standby_is_left_alone(self):
        rc, log, rows, out = run(dict(SITE, router_role="B"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(log, "")
        self.assertEqual(rows, [])

    def test_a_parked_host_is_refused_before_anything_changes(self):
        rc, log, rows, out = run(dict(SITE, parked_host=True))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("parked_host: true", out)
        self.assertEqual(log, "")
        self.assertEqual(rows, [])

    def test_a_pin_that_is_not_the_sql_is_refused(self):
        rc, log, rows, out = run(SITE, {"hub_authority_ref": "hub-authority@sha256:" + "0" * 64})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("the pin is hub-authority@sha256:" + "0" * 64, out)
        self.assertEqual(log, "")
        self.assertEqual(rows, [])

    def test_a_site_outside_spock_is_refused(self):
        rc, log, rows, out = run(dict(SITE, participates_in_spock=False))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("both must be true", out)
        self.assertEqual(log, "")
        self.assertEqual(rows, [])

    def test_a_site_that_names_no_hub_is_reported_and_its_hub_row_cleared(self):
        site = dict(SITE)
        del site["goatnet_hub_site"]
        rc, log, _, out = run(site)
        self.assertEqual(rc, 0, out)
        self.assertIn("sets no goatnet_hub_site", out)
        self.assertIn("DELETE FROM public.goat_hub_site", log)
        self.assertIn("ALTER SYSTEM RESET goat.hub_site", log)


if __name__ == "__main__":
    unittest.main()
