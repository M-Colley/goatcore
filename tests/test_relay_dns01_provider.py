#!/usr/bin/env python3
"""Relay DNS-01 provider switch: cloudflare (default) or azure.

goat-relay-deploy.yml and relay-server.yml answer the relay certificate's
DNS-01 challenge through Cloudflare unless relay_dns01_provider=azure. Unset,
every Cloudflare task runs as before and nothing Azure runs; set to azure, no
Cloudflare task runs and tasks/relay-dns01-azure.yml does. The Azure task
file's pre-flight runs on localhost: it names what is missing, never a value.

Run: python3 -m unittest tests/test_relay_dns01_provider.py -v
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYS = {
    "ops/ansible/goat-relay-deploy.yml": "goat_relay_le_dns01 | default(false) | bool",
    "ops/ansible/relay-server.yml": "relay_cert_dns01 | default(false) | bool",
}
TASKS = ROOT / "ops/ansible/tasks/relay-dns01-azure.yml"
CF = "relay_dns01_provider | default('cloudflare') == 'cloudflare'"
AZ = "relay_dns01_provider | default('cloudflare') == 'azure'"
AZURE = {
    "relay_dns_name": "relay-1.zagros.example.org",
    "relay_dns01_azure_tenant_id": "tenant-fixture",
    "relay_dns01_azure_client_id": "client-fixture",
    "relay_dns01_azure_client_secret": "secret-fixture-value",
    "relay_dns01_azure_subscription_id": "subscription-fixture",
    "relay_dns01_azure_resource_group": "rg-fixture",
    "relay_dns01_azure_zone_name": "zagros.example.org",
}


def walk(tasks):
    for t in tasks or []:
        yield t
        for key in ("block", "rescue", "always"):
            yield from walk(t.get(key))


def all_tasks(path):
    for play in yaml.safe_load((ROOT / path).read_text()):
        for key in ("pre_tasks", "tasks", "post_tasks"):
            yield from walk(play.get(key))


def conditions(task):
    when = task.get("when", [])
    return when if isinstance(when, list) else [when]


def is_cloudflare(task):
    if any(k in task for k in ("block", "rescue", "always")):
        return False
    text = yaml.safe_dump({k: v for k, v in task.items() if k not in ("name", "when")})
    return "cloudflare_api_token" in text or "--dns-cloudflare" in text


class Plays(unittest.TestCase):
    def test_every_cloudflare_dns01_task_is_guarded_by_the_default_provider(self):
        for path, dns01 in PLAYS.items():
            cf = [t for t in all_tasks(path) if is_cloudflare(t)]
            self.assertEqual(len(cf), 3, f"{path}: token assert, cloudflare.ini, certbot")
            for t in cf:
                self.assertIn(dns01, conditions(t), f"{path}: {t['name']}")
                self.assertIn(CF, conditions(t), f"{path}: {t['name']}")

    def test_the_cloudflare_plugin_is_installed_only_for_cloudflare(self):
        for path in PLAYS:
            apt = [t for t in all_tasks(path) if "python3-certbot-dns-cloudflare" in str(t.get("ansible.builtin.apt"))]
            self.assertEqual(len(apt), 1, path)
            name = apt[0]["ansible.builtin.apt"]["name"].replace("(", "").replace(")", "")
            self.assertIn(CF.replace("(", "").replace(")", ""), name, path)

    def test_azure_runs_only_when_selected(self):
        for path, dns01 in PLAYS.items():
            inc = [t for t in all_tasks(path) if t.get("ansible.builtin.include_tasks") == "tasks/relay-dns01-azure.yml"]
            self.assertEqual(len(inc), 1, path)
            self.assertEqual(conditions(inc[0]), [dns01, AZ], path)

    def test_an_unknown_provider_is_refused(self):
        for path, dns01 in PLAYS.items():
            asserts = [t for t in all_tasks(path)
                       if "in ['cloudflare', 'azure']" in str(t.get("ansible.builtin.assert", {}).get("that"))]
            self.assertEqual(len(asserts), 1, path)
            self.assertEqual(conditions(asserts[0]), [dns01], path)

    def test_the_secret_bearing_task_logs_nothing(self):
        cfg = [t for t in yaml.safe_load(TASKS.read_text())
               if "client_secret" in str(t.get("ansible.builtin.copy", {}).get("content"))]
        self.assertEqual(len(cfg), 1)
        self.assertIs(cfg[0].get("no_log"), True)
        self.assertEqual(cfg[0]["ansible.builtin.copy"]["mode"], "0600")


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class PreFlight(unittest.TestCase):
    def run_preflight(self, **hostvars):
        task = yaml.safe_load(TASKS.read_text())[0]
        self.assertIn("ansible.builtin.assert", task)
        with tempfile.TemporaryDirectory() as tmp:
            pb = Path(tmp) / "pb.yml"
            pb.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "tasks": [task]}]))
            ev = Path(tmp) / "ev.json"
            ev.write_text(json.dumps(hostvars))
            env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                       ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
            return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(pb), "-e", f"@{ev}"],
                                  cwd=tmp, env=env, capture_output=True, text=True, timeout=120)

    def test_every_value_set_passes(self):
        r = self.run_preflight(**AZURE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_missing_secret_is_named_and_no_value_is_printed(self):
        r = self.run_preflight(**{**AZURE, "relay_dns01_azure_client_secret": ""})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("relay_dns01_azure_client_secret", r.stdout)
        self.assertNotIn("tenant-fixture", r.stdout)

    def test_a_name_outside_the_zone_is_refused(self):
        r = self.run_preflight(**{**AZURE, "relay_dns_name": "relay-1.zagros.example.net"})
        self.assertNotEqual(r.returncode, 0)

    def test_an_unknown_cloud_is_refused_and_usgovernment_passes(self):
        self.assertNotEqual(self.run_preflight(**AZURE, relay_dns01_azure_environment="mars").returncode, 0)
        r = self.run_preflight(**AZURE, relay_dns01_azure_environment="usgovernment")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class Switch(unittest.TestCase):
    """A relay whose certificate Cloudflare issued moves onto the Azure hook once."""

    def run_issue(self, renewal_conf):
        with tempfile.TemporaryDirectory() as tmp:
            le = Path(tmp) / "letsencrypt"
            tasks = yaml.safe_load(TASKS.read_text().replace("/etc/letsencrypt", str(le)))
            names = ("Azure DNS-01 — check for an existing cert", "Azure DNS-01 — does the renewal conf name this hook?",
                     "Azure DNS-01 — obtain cert via certbot (manual mode, Azure DNS hook)")
            picked = [t for t in tasks if t["name"] in names]
            self.assertEqual(len(picked), 3)
            picked[2]["vars"]["_certbot_argv"][0] = "echo"
            picked[2]["register"] = "issued"
            picked.append({"name": "report", "ansible.builtin.debug": {
                "msg": "ISSUED={{ issued.skipped | default(false) | ternary('no', issued.stdout | default('')) }}"}})
            if renewal_conf is not None:
                (le / "live" / AZURE["relay_dns_name"]).mkdir(parents=True)
                (le / "live" / AZURE["relay_dns_name"] / "fullchain.pem").write_text("cert\n")
                (le / "renewal").mkdir()
                (le / "renewal" / (AZURE["relay_dns_name"] + ".conf")).write_text(renewal_conf)
            pb = Path(tmp) / "pb.yml"
            pb.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "tasks": picked}]))
            ev = Path(tmp) / "ev.json"
            ev.write_text(json.dumps({**AZURE, "relay_certbot_email": "ops@example.org"}))
            env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                       ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(pb), "-e", f"@{ev}"],
                               cwd=tmp, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout.split("ISSUED=", 1)[1].split('"', 1)[0]

    def test_no_certificate_issues_without_forcing(self):
        out = self.run_issue(None)
        self.assertIn("certonly --cert-name relay-1.zagros.example.org --manual", out)
        self.assertNotIn("--force-renewal", out)

    def test_a_cloudflare_certificate_is_issued_again_onto_the_hook(self):
        out = self.run_issue("[renewalparams]\nauthenticator = dns-cloudflare\n"
                             "dns_cloudflare_credentials = /etc/letsencrypt/cloudflare.ini\n")
        self.assertIn("--force-renewal", out)

    def test_a_certificate_already_on_the_hook_is_left_alone(self):
        out = self.run_issue("[renewalparams]\nauthenticator = manual\n"
                             "manual_auth_hook = /usr/local/sbin/goat-certbot-azure-dns01 auth\n")
        self.assertEqual(out, "no")


if __name__ == "__main__":
    unittest.main()
