#!/usr/bin/env python3
"""The spire role, at a joining site, federates with its founder alone
(ADR 1164 D2; GB-482, GB-467), on every path that runs it.

join-node judges a joining site's federation when it plans and in phase 13. The
role checks the same rule itself, as its second task (tasks/joining-site-federation.yml,
after the one-source check and before server.conf is rendered or any bundle is
read or set), so deploy-component.sh spire and a plain spire-deploy.yml run at a
joining site (goatnet_founder: false) refuse it too:
  - GB-482: a spire_federates_with entry whose trust domain is not the founder's,
    the founder's trust domain as Ansible resolves it for a host of the founder's
    group (join_founder_site), or entries while that cannot be resolved; a list of
    federated edges, live or retired, that is not empty;
  - GB-467: the founder's entry carrying bundle_b64, or naming no bootstrap_from.
A site is judged when goatnet_founder is false or join_founder_site names a
founder, whichever the other says; a founder (neither) is not judged here.

Every read of spire_federation_enabled in the role uses Ansible's bool.

Run: python3 -m pytest -q tests/test_spire_joining_site_federation.py
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/spire"
TASKS = ROLE / "tasks/joining-site-federation.yml"
FOUNDER_TD = "zagros.zagros.example.org"
GOOD = {"trust_domain": FOUNDER_TD, "endpoint_spiffe_id": f"spiffe://{FOUNDER_TD}/spire/server",
        "bundle_endpoint_url": "https://100.127.0.9:8444", "bootstrap_from": "mgmt-zagros-01"}


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class JoiningSiteFederation(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.founder_vars = {"site_id": "zagros", "site_dns_zone": "zagros.example.org"}

    def run_with(self, v, founder_in_inventory=True, extra=None, host_vars=None, drop=()):
        inv = self.tmp / "hosts.ini"
        lines = ["[zagros_b_hosts]", "node-x ansible_connection=local"]
        if founder_in_inventory:
            lines = ["[zagros_hosts]", "mgmt-zagros-01 ansible_connection=local", ""] + lines
        inv.write_text("\n".join(lines) + "\n")
        gv = self.tmp / "group_vars"
        gv.mkdir(exist_ok=True)
        (gv / "zagros_hosts.yml").write_text(yaml.safe_dump(self.founder_vars))
        if host_vars is not None:
            (self.tmp / "host_vars").mkdir(exist_ok=True)
            (self.tmp / "host_vars/node-x.yml").write_text(yaml.safe_dump(host_vars))
        play = self.tmp / "play.yml"
        base = {"goatnet_founder": False, "join_founder_site": "zagros", "site_id": "zagros-b"}
        pv = {k: x for k, x in {**base, **v}.items() if k not in drop}
        play.write_text(json.dumps([{"hosts": "node-x", "gather_facts": False, "vars": pv,
                                     "tasks": [{"ansible.builtin.import_tasks": str(TASKS)}]}]))
        argv = ["ansible-playbook", "-i", str(inv), str(play)]
        if extra is not None:
            argv += ["-e", json.dumps(extra)]
        return subprocess.run(argv,
                              env=dict(os.environ, ANSIBLE_NOCOLOR="1"), capture_output=True, text=True)

    def passes(self, v, **kw):
        r = self.run_with(v, **kw)
        self.assertEqual(r.returncode, 0, f"{v}: {r.stdout}{r.stderr}")

    def refused(self, v, code, *words, **kw):
        r = self.run_with(v, **kw)
        self.assertNotEqual(r.returncode, 0, f"{v}: {r.stdout}")
        self.assertIn(f"{code}: ", r.stdout, v)
        for w in words:
            self.assertIn(w, r.stdout, v)

    def test_the_founders_entry_alone_passes(self):
        self.passes({})
        self.passes({"spire_federates_with": [GOOD]})
        self.passes({"spire_federates_with": [{**GOOD, "trust_domain": f"spiffe://{FOUNDER_TD}"}]})
        self.passes({}, founder_in_inventory=False)

    def test_the_founders_name_is_resolved_as_ansible_resolves_it(self):
        self.founder_vars = {"site_id": "zagros", "goatnet_name": "zagros", "spire_trust_domain": "{{ goatnet_name }}.zagros.lan"}
        self.passes({"spire_federates_with": [{**GOOD, "trust_domain": "zagros.zagros.lan"}]})
        self.refused({"spire_federates_with": [GOOD]}, "GB-482", FOUNDER_TD)

    def test_another_trust_domain_or_edges_are_refused(self):
        self.refused({"spire_federates_with": [GOOD, {"trust_domain": "partner.example.org", "bundle_b64": "AAAA"}]},
                     "GB-482", "partner.example.org")
        for k in ("spire_trust_sync_federated_edges", "spire_trust_sync_federated_edges_retired"):
            self.refused({k: ["edge-1"]}, "GB-482", k)

    def test_entries_without_the_founders_group_are_refused(self):
        self.refused({"spire_federates_with": [GOOD]}, "GB-482", "zagros_hosts", founder_in_inventory=False)

    def test_the_founders_entry_takes_its_bundle_from_the_founders_server(self):
        self.refused({"spire_federates_with": [{**GOOD, "bundle_b64": "AAAA"}]}, "GB-467", "bundle_b64")
        bare = {k: v for k, v in GOOD.items() if k != "bootstrap_from"}
        self.refused({"spire_federates_with": [bare]}, "GB-467", "bootstrap_from")
        for empty in ("", None, "  "):
            self.refused({"spire_federates_with": [{**GOOD, "bootstrap_from": empty}]}, "GB-467", "bootstrap_from")

    def test_a_founder_is_not_judged_here(self):
        partner = {"spire_federates_with": [{"trust_domain": "partner.example.org", "bundle_b64": "AAAA"}]}
        self.passes({**partner, "goatnet_founder": True, "join_founder_site": ""})
        self.passes({**partner, "goatnet_founder": "yes"}, drop=("join_founder_site",))

    def test_a_site_naming_its_founder_is_judged_whatever_goatnet_founder_says(self):
        partner = {"spire_federates_with": [{"trust_domain": "partner.example.org", "bundle_b64": "AAAA"}]}
        self.refused({**partner, "goatnet_founder": True}, "GB-482", "partner.example.org")
        self.refused(partner, "GB-482", "partner.example.org", extra={"goatnet_founder": True})
        self.refused(partner, "GB-482", "partner.example.org", host_vars={"goatnet_founder": True}, drop=("goatnet_founder",))
        self.refused({}, "GB-482", "partner.example.org", drop=("goatnet_founder",),
                     host_vars={"goatnet_founder": "yes", **partner})

    def test_it_runs_second_before_anything_is_rendered(self):
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        self.assertEqual([t.get("ansible.builtin.import_tasks") for t in tasks[:2]],
                         ["federation-entries.yml", "joining-site-federation.yml"])


class SwitchReadAsBool(unittest.TestCase):
    def test_every_read_of_the_switch_uses_ansibles_bool(self):
        reads = []
        for f in sorted(list((ROLE / "tasks").glob("*.yml")) + list((ROLE / "templates").glob("*.j2"))):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                # A fail_msg that prints the raw value ("is {{ ... }}") decides nothing.
                if re.search(r"spire_federation_enabled\s*\|\s*default\(false\)", line) and "is {{" not in line:
                    reads.append((f.name, n, line))
        self.assertTrue(reads)
        loose = [r for r in reads if not re.search(r"spire_federation_enabled\s*\|\s*default\(false\)\s*\|\s*bool", r[2])]
        self.assertEqual(loose, [], loose)


if __name__ == "__main__":
    unittest.main()
