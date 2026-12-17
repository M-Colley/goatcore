#!/usr/bin/env python3
"""first-boot.sh hands site-bootstrap.yml this host's name and every secret.

Runs the script's own text from the inventory check to the hand-off, with the
secrets typed on stdin and a play that records what reached it. An
ansible-playbook in front of the real one records the command line: no secret may
be on it, because ps shows it. The limit is checked against the real
site-bootstrap.yml with --list-hosts.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_first_boot_passes_secrets.py
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/bootstrap/first-boot/first-boot.sh"
ANSIBLE = shutil.which("ansible-playbook")
EXTRA_VARS = ("postgres_superuser_password", "netbird_encryption_key", "pgbackrest_cipher_pass",
              "bootstrap_owner_email")
# In the order the script asks. Every one holds a quote of each kind, a $ and a space,
# and starts and ends with a space and a tab.
COMMON = ["PG_PASS", "REPLICATOR_PASS"]
FULL = ["NB_ENCKEY", "BKP_KEY", "RELAY_SECRET", "KRATOS_COOKIE", "KRATOS_CIPHER", "HYDRA_SYSTEM", "HYDRA_COOKIE"]
OWNER = "owner@example.org"
INVENTORY = ("[zagros_hosts]\ncore-a ansible_host=192.0.2.1 ansible_connection=ssh\n"
             "core-b ansible_host=192.0.2.2\n[other_hosts]\nelsewhere ansible_host=192.0.2.3\n"
             "[mgmt_hosts:children]\nzagros_hosts\n")


def value(name):
    return f""" \t{name} ' " $HOME `id` \\ end\t """


def script_text():
    """The script from the inventory check up to the completion marker, as written."""
    text = SCRIPT.read_text()
    return text[text.index("# -- This host in the inventory"):text.index("# -- Phase 7:")]


@unittest.skipUnless(ANSIBLE or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"), "ansible-playbook not installed")
class FirstBoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "bin").mkdir()
        self.ansible = self.d / "repo/ops/ansible"

    def play(self):
        """A play for the site's group that records what it was given."""
        (self.ansible / "inventory").mkdir(parents=True)
        names = [f"ZAGROS_{n}" for n in COMMON + FULL + ["LUKS_PASS", "A_LUKS_PASS", "B_LUKS_PASS", "C_LUKS_PASS"]]
        fields = [f"'{n}': {n} | default('(unset)')" for n in EXTRA_VARS]
        fields += [f"'{n}': lookup('env', '{n}')" for n in names]
        (self.ansible / "site-bootstrap.yml").write_text(json.dumps([{
            "hosts": "zagros_hosts", "gather_facts": False, "tasks": [{"ansible.builtin.copy": {
                "dest": str(self.d / "seen.json"), "mode": "0600",
                "content": "{{ {'host': inventory_hostname, %s} | to_json }}" % ", ".join(fields)}}]}]))

    def run_script(self, profile="postgres-spock-only", role="", name="core-a", listing=False):
        (self.ansible / "inventory/hosts.ini").write_text("")
        (self.ansible / "inventory/mgmt-hosts.ini").write_text(INVENTORY)
        stub = self.d / "bin/ansible-playbook"
        stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{self.d}/argv"\n'
                        f'exec "{ANSIBLE}" "$@" {"--list-hosts" if listing else ""}\n')
        stub.chmod(0o755)
        luks = [f"{role}_LUKS_PASS" if role else "LUKS_PASS"]
        typed = [(n, value(n)) for n in COMMON + (FULL if profile == "full" else [])]
        lines = [v for _, v in typed for _ in range(2)]
        if profile == "full":
            lines.append(OWNER)
            luks += [f"{r}_LUKS_PASS" for r in "AB" if r != role]
        typed += [(n, value(n)) for n in luks]
        lines += [value(n) for n in luks for _ in range(2)]
        prelude = ('set -euo pipefail\nemit() { :; }\nchown() { :; }\n'
                   'die() { echo "die: $1" >&2; exit 1; }\n')
        run = subprocess.run(
            ["bash", "-c", prelude + script_text()], input="\n".join(lines) + "\n",
            capture_output=True, text=True, timeout=240,
            env={"PATH": f"{self.d}/bin:{os.environ['PATH']}", "HOME": str(self.d), "LC_ALL": "C.UTF-8",
                 "ANSIBLE_NOCOLOR": "1", "REPO_ROOT": str(self.d / "repo"), "ENVRC": str(self.d / "envrc"),
                 "SITE_ID": "zagros", "SITE_UPPER": "ZAGROS", "PROFILE": profile, "ROLE": role,
                 "INVENTORY_NAME": name, "SCENARIO": "total-loss", "HW_CLASS": "karbon-mgmt",
                 "WG_ENDPOINT": "relay.example.org:51820", "WG_PUBKEY": "A" * 43 + "=", "PEER_API": "", "PEER_PG": ""})
        return run, dict(typed)

    def seen(self, **kw):
        self.play()
        run, typed = self.run_script(**kw)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        argv = (self.d / "argv").read_text()
        for v in typed.values():
            self.assertNotIn(v, argv)
        self.assertNotIn(OWNER, argv)
        return json.loads((self.d / "seen.json").read_text()), typed

    def test_one_host_site(self):
        seen, typed = self.seen()
        self.assertEqual(seen["host"], "core-a")
        self.assertEqual(seen["postgres_superuser_password"], typed["PG_PASS"])
        for n, v in typed.items():
            self.assertEqual(seen[f"ZAGROS_{n}"], v)
        # This profile asks for none of these, so none is handed over.
        for n in EXTRA_VARS[1:]:
            self.assertEqual(seen[n], "(unset)")

    def test_full_site_gets_every_value_the_first_check_asks_for(self):
        required = re.findall(r'site_id_upper }}_(\w+)"', (
            ROOT / "ops/ansible/vars/site-required-env-vars.yml").read_text().split("required_env_vars_postgres_only")[0])
        self.assertIn("B_LUKS_PASS", required)
        for role in "ABC":
            with self.subTest(role=role):
                shutil.rmtree(self.ansible, ignore_errors=True)
                seen, typed = self.seen(profile="full", role=role)
                self.assertLessEqual(set(required), set(typed))
                for n, v in typed.items():
                    self.assertEqual(seen[f"ZAGROS_{n}"], v)
                self.assertEqual([seen[n] for n in EXTRA_VARS],
                                 [typed["PG_PASS"], typed["NB_ENCKEY"], typed["BKP_KEY"], OWNER])

    def test_a_name_outside_the_sites_group_is_refused_before_any_prompt(self):
        self.play()
        for name in ("elsewhere", "core-c", "core", "localhost"):
            with self.subTest(name=name):
                run, _ = self.run_script(name=name)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn(f"die: inventory_name {name} is not a host of group zagros_hosts, "
                              "which holds: core-a core-b", run.stderr)
                self.assertNotIn("secrets prompt", run.stdout)
                self.assertFalse((self.d / "argv").exists())

    def test_the_schema_asks_for_the_name(self):
        import yaml
        schema = yaml.safe_load((SCRIPT.parent / "userdata-schema.yml").read_text())
        self.assertIn("inventory_name", schema["required"])
        example = yaml.safe_load((SCRIPT.parent / "userdata.yml.example").read_text())
        self.assertRegex(example["inventory_name"], schema["properties"]["inventory_name"]["pattern"])

    def test_a_task_for_another_host_does_not_run_here(self):
        self.play()
        (self.ansible / "site-bootstrap.yml").write_text(json.dumps([{
            "hosts": "zagros_hosts", "gather_facts": False, "tasks": [
                {"ansible.builtin.copy": {"dest": str(self.d / "ran"), "mode": "0600", "content": "x"},
                 "delegate_to": "core-b", "vars": {"ansible_ssh_executable": "/bin/false"}}]}]))
        run, _ = self.run_script()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("UNREACHABLE", run.stdout)
        self.assertFalse((self.d / "ran").exists())

    def listing(self, **kw):
        run, _ = self.run_script(listing=True, **kw)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return re.findall(r"^  play #\d+ \((.*?)\): .*\n    pattern: .*\n    hosts \((\d+)\)", run.stdout, re.M)

    def test_the_limit_leaves_out_no_play_of_site_bootstrap(self):
        shutil.copytree(ROOT / "ops/ansible", self.ansible, symlinks=True)
        (self.ansible / "inventory").mkdir(exist_ok=True)
        total = sum(1 for _ in self.listing(profile="full", role="A"))
        self.assertGreaterEqual(total, 22)
        left_out = [p for p, n in self.listing(profile="full", role="A") if n == "0"]
        self.assertEqual(left_out, [])
        # The second host is left out only of the plays that run on the site's first host.
        left_out = [p for p, n in self.listing(profile="full", role="B", name="core-b") if n == "0"]
        self.assertEqual(set(left_out), {"core-a"})


if __name__ == "__main__":
    unittest.main()
