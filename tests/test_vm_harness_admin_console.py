#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --write-classes: the identity console at both sites.

Gate rows I3, I4 and I5 measure the identity console at the hub and at the joining
site. A goatlite leaves it off (LITE_ABSENT in ops/scripts/goatlite-render.py), so
with a write class open the harness turns it on before the join:
ops/e2e/vm/admin-console-declare.py writes group_vars/<site>_hosts/zz-vm-console.yml
for each site and lifts the goatlite's absent pin; then pins, secrets init, the
enrollment watcher's NetBird identity and the console's deploy at the hub; join-node phase 13 builds it at the joining site.

Each value the declaration names is checked against what the console's play
asserts, and each secret's name against the name its role or secrets init uses."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "ops/e2e/vm/admin-console-declare.py"
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")

LITE = """goatnets:
  zagros:
    members:
      - zagros_hosts
components:
  id-admin-console:
    deviations:
      # BEGIN goatlite zagros (pins: id-admin-console)
      zagros:
        absent: true
        reason: >-
          goatlite (ADR 1213): id-admin-console is above a goatlite's tier ceiling.
      # END goatlite zagros (pins: id-admin-console)
  peer-health:
    deviations:
      # BEGIN goatlite zagros (pins: peer-health)
      zagros:
        absent: true
        reason: >-
          goatlite (ADR 1213): peer-health is deployed by no standup phase.
      # END goatlite zagros (pins: peer-health)
"""


def checkout(d):
    root = Path(d)
    (root / "ops/pins").mkdir(parents=True)
    (root / "ops/pins/lite-pins.yaml").write_text(LITE)
    for g in ("zagros_hosts", "beta_hosts"):
        (root / "ops/ansible/group_vars" / g).mkdir(parents=True)
    return root


def declare(root, *args):
    return subprocess.run([sys.executable, str(HELPER), *args], cwd=root,
                          capture_output=True, text=True, timeout=30)


def env_of(value):
    m = re.fullmatch(r"\{\{ lookup\('env', '([A-Z0-9_]+)'\) \}\}", value)
    return m.group(1) if m else None


class TheDeclaration(unittest.TestCase):
    def test_the_hub_names_its_own_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            root = checkout(d)
            p = declare(root, "zagros", "zagros_hosts", "zagros")
            self.assertEqual(p.returncode, 0, p.stderr)
            got = yaml.safe_load((root / "ops/ansible/group_vars/zagros_hosts/zz-vm-console.yml").read_text())
            self.assertIs(got["id_admin_console_enabled"], True)
            self.assertIs(got["id_admin_console_oauth2_proxy_enabled"], True)
            self.assertEqual(got["id_admin_console_store"], "postgres")
            self.assertEqual({k: env_of(v) for k, v in got.items() if isinstance(v, str) and v.startswith("{{")}, {
                "id_admin_console_oauth2_proxy_client_secret": "ZAGROS_ID_ADMIN_CONSOLE_OAUTH2_PROXY_CLIENT_SECRET",
                "id_admin_console_oauth2_proxy_cookie_secret": "ZAGROS_ID_ADMIN_CONSOLE_OAUTH2_PROXY_COOKIE_SECRET",
                "id_admin_console_db_password": "ZAGROS_ID_CONSOLE_DB_PASS",
                "postgres_superuser_password": "ZAGROS_PG_PASS",
                "id_admin_console_enroll_watch_nb_token": "ZAGROS_ENROLLWATCH_NB_TOKEN",
            })

    def test_a_joining_site_takes_the_watcher_token_from_its_founder(self):
        with tempfile.TemporaryDirectory() as d:
            root = checkout(d)
            p = declare(root, "zagros", "beta_hosts", "beta", "zagros")
            self.assertEqual(p.returncode, 0, p.stderr)
            got = yaml.safe_load((root / "ops/ansible/group_vars/beta_hosts/zz-vm-console.yml").read_text())
            self.assertEqual(env_of(got["id_admin_console_db_password"]), "BETA_ID_CONSOLE_DB_PASS")
            self.assertEqual(env_of(got["postgres_superuser_password"]), "BETA_PG_PASS")
            self.assertEqual(env_of(got["id_admin_console_enroll_watch_nb_token"]), "ZAGROS_ENROLLWATCH_NB_TOKEN")

    def test_only_the_consoles_absent_pin_is_lifted_and_a_rerun_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = checkout(d)
            for _ in range(2):
                p = declare(root, "zagros", "zagros_hosts", "zagros")
                self.assertEqual(p.returncode, 0, p.stderr)
            text = (root / "ops/pins/lite-pins.yaml").read_text()
            self.assertNotIn("(pins: id-admin-console)", text)
            self.assertIn("# BEGIN goatlite zagros (pins: peer-health)", text)
            pins = yaml.safe_load(text)
            self.assertTrue(pins["components"]["peer-health"]["deviations"]["zagros"]["absent"])
            self.assertFalse(pins["components"]["id-admin-console"]["deviations"])

    def test_a_missing_group_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = checkout(d)
            p = declare(root, "zagros", "gamma_hosts", "gamma", "zagros")
            self.assertEqual(p.returncode, 1)
            self.assertIn("gamma_hosts", p.stderr)
            self.assertEqual((root / "ops/pins/lite-pins.yaml").read_text(), LITE)


class TheNamesMatchTheRoles(unittest.TestCase):
    """A secret bound under another name than its role reads stays empty, and the
    console's play stops on it (the asserts in its roles)."""

    def role_defaults(self, role):
        return (ROOT / "ops/ansible/roles" / role / "defaults/main.yml").read_text()

    def test_the_store_password_is_the_name_the_store_role_documents(self):
        self.assertIn('id_admin_console_db_password_env: "{{ site_id | upper | replace(\'-\', \'_\') }}_ID_CONSOLE_DB_PASS"',
                      self.role_defaults("id-admin-console-store"))

    def test_the_watcher_token_is_the_registrys_name_for_the_founder(self):
        reg = yaml.safe_load((ROOT / "ops/netbird/service-identities.yaml").read_text())
        self.assertEqual(reg["identities"]["console-enrollwatch"]["token_env"], "{SITE}_ENROLLWATCH_NB_TOKEN")
        nsi = (ROOT / "ops/ansible/tasks/require-netbird-service-identity.yml").read_text()
        self.assertIn("join_founder_site | default(site_id, true)", nsi)

    def test_the_superuser_password_is_the_one_ory_deploy_binds(self):
        play = (ROOT / "ops/ansible/ory-deploy.yml").read_text()
        self.assertIn("postgres_superuser_password: \"{{ lookup('env', (site_id | upper | replace('-', '_')) ~ '_PG_PASS') }}\"", play)


class TheHarness(unittest.TestCase):
    def block(self):
        ls = SCRIPT.read_text().splitlines()
        start = next(i for i, l in enumerate(ls) if "admin-console-declare.py $NET ${NET}_hosts $NET" in l)
        end = next(i for i in range(start, len(ls)) if ls[i].strip() == "fi")
        return ls[start - 1:end + 1]

    def test_it_runs_only_with_a_write_class_and_a_joining_site(self):
        self.assertEqual(self.block()[0].strip(),
                         'if [ -z "$STOPPED" ] && [ -n "$WRITE_CLASSES" ] && [ -n "$JSITE" ]; then')

    def test_both_sites_are_declared_the_joiner_with_its_founder(self):
        line = self.block()[1]
        self.assertIn("admin-console-declare.py $NET ${NET}_hosts $NET", line)
        self.assertIn("admin-console-declare.py $NET $JG $JSITE $NET", line)

    def test_the_steps_come_in_order_and_the_console_is_deployed_at_the_hub_only(self):
        steps = [re.search(r"step ([a-z-]+) ", l).group(1) for l in self.block() if re.search(r"\|\| step [a-z-]+ ", l)]
        self.assertEqual(steps, ["console-pins", "console-secrets", "console-enrollwatch", "console-hub"])
        body = "\n".join(self.block())
        self.assertIn("--component id-admin-console --group ${NET}_hosts", body)
        self.assertNotIn("--component id-admin-console --group $JG", body)
        self.assertIn("secrets init --env $NET && goatbuilder -v --offline secrets init --env $JSITE", body)
        self.assertIn("--mint --only console-enrollwatch", body)

    def test_it_runs_before_the_join_so_join_node_builds_the_joiners_console(self):
        # Declared at both sites before join-node's phases, so phase 13 builds the
        # joining site's console, with its client written at the hub (#2599).
        text = SCRIPT.read_text()
        declare = text.index("admin-console-declare.py $NET ${NET}_hosts $NET")
        self.assertLess(declare, text.index("step host-goat "))
        self.assertLess(declare, text.index('step "join-$n" '))
        self.assertNotIn("the identity console's deploy at $JSITE", text)


if __name__ == "__main__":
    unittest.main()
