#!/usr/bin/env python3
"""The relay's renewal is proven at deploy under HTTP-01 as well as DNS-01.

Stand-up phase 7 issues a relay's Let's Encrypt certificate by DNS-01 where the
relay inventory declares it, else by HTTP-01 (goat_relay_le_http01). HTTP-01
renews by certbot answering on port 80 itself, so a renewal fails, and the
certificate expires, if anything holds port 80 when the certbot timer fires.
`certbot renew --dry-run` runs that renewal against the staging directory and
fails the deploy when it fails. It ran only under DNS-01.

Checked:
  - goat-relay-deploy.yml's inline dry run runs under either challenge (unless
    the stand-up runs it later), for the relay's own lineage;
  - relay-renewal-proof.yml, which a stand-up runs beside phases 8 to 12, runs
    its dry run under DNS-01 (relay_cert_dns01) and under HTTP-01
    (goat_relay_le_http01), for the relay's own lineage, and waits for a
    certbot already running under either;
  - neither runs a dry run where no Let's Encrypt challenge applies;
  - a failed dry run fails the task.
(Stand-up phase 7 passing goat_relay_le_http01 to the proof play is tested in
crates/goatbuilder/src/standup.rs.)

Run: python3 -m pytest tests/test_relay_renewal_proof_covers_http01.py -v
"""
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"


def env():
    e = jinja2.Environment()
    e.filters["bool"] = lambda v: v in (True, "true", "True", "yes", 1)
    return e


def holds(conditions, **facts):
    """Every condition of an Ansible `when` list, rendered with these facts."""
    e = env()
    conds = conditions if isinstance(conditions, list) else [conditions]
    return all(e.from_string("{{ " + c + " }}").render(**facts) == "True" for c in conds)


class TheInlineDryRun(unittest.TestCase):
    def setUp(self):
        plays = yaml.safe_load((ANSIBLE / "goat-relay-deploy.yml").read_text())
        pre = next(p for p in plays if p.get("hosts") == "goat_relay_hosts")["pre_tasks"]
        self.task = next(t for t in pre if t.get("name", "").startswith("LE — prove unattended renewal"))

    def test_runs_under_either_challenge_for_the_relays_lineage(self):
        w = self.task["when"]
        for mode, later, want in [("dns01", False, True), ("http01", False, True), ("", False, False), ("http01", True, False)]:
            self.assertIs(holds(w, goat_relay_le_mode=mode, relay_renewal_proof_later=later), want, (mode, later))
        argv = self.task["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[:4], ["certbot", "renew", "--dry-run", "--non-interactive"])
        self.assertEqual(argv[4:], ["--cert-name", "{{ relay_dns_name }}"])
        self.assertEqual(self.task["failed_when"], "le_dryrun.rc != 0")


class TheProofPlay(unittest.TestCase):
    def setUp(self):
        plays = yaml.safe_load((ANSIBLE / "relay-renewal-proof.yml").read_text())
        self.tasks = {t["name"]: t for t in plays[0]["tasks"]}
        self.dry = self.tasks["Prove unattended renewal actually works (certbot --dry-run)"]

    def test_runs_under_dns01_and_under_http01(self):
        for dns01, http01, want in [(True, False, True), (False, True, True), (True, True, True), (False, False, False)]:
            for name in ("Prove unattended renewal actually works (certbot --dry-run)",
                         "Wait for a certbot already running on the relay to finish"):
                self.assertIs(holds(self.tasks[name]["when"], relay_cert_dns01=dns01, goat_relay_le_http01=http01,
                                    nb_relay_auth_secret="s" * 32), want, (name, dns01, http01))

    def test_for_the_relays_lineage_and_fails_when_it_fails(self):
        argv = self.dry["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[:4], ["certbot", "renew", "--dry-run", "--non-interactive"])
        self.assertEqual(argv[4], "--cert-name")
        self.assertEqual(env().from_string(argv[5]).render(relay_dns_name="relay-a.zagros.example.org"), "relay-a.zagros.example.org")
        self.assertEqual(env().from_string(argv[5]).render(relay_dns_name_fallback="relay.zagros.example.org"), "relay.zagros.example.org")
        self.assertEqual(self.dry["failed_when"], "relay_le_dryrun.rc != 0")


if __name__ == "__main__":
    unittest.main()
