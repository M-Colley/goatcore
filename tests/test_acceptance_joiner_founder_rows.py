#!/usr/bin/env python3
"""A joining site's acceptance does not grade its founder's enrollment surfaces.

The enrollment entrypoint (`public_mgmt_fqdn:8443`) and the enrollment apex a
joiner's `public_mgmt_fqdn` names are the founder's: the founder's own gate
checks them, and a joiner's machines cannot. At a joiner the entrypoint row
`enrollment-entrypoint-cert-identity` reads N/A, and the Safe Browsing row
`public-auth-fqdns-not-flagged` checks only the public names the joiner serves
itself (N/A when it serves none). A founder keeps both rows, and an empty
Safe Browsing list there still reads UNKNOWN, never N/A. (GBI-50)

Run: python3 -m pytest tests/test_acceptance_joiner_founder_rows.py -v
"""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gv = _load("generate_values", "ops/validation/generate-values.py")
ra = _load("run_acceptance", "ops/validation/run-acceptance.py")
ROWS = {t["id"]: t for t in yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]}
ENTRYPOINT = "enrollment-entrypoint-cert-identity"
SAFE_BROWSING = "public-auth-fqdns-not-flagged"


def values(text):
    d = Path(tempfile.mkdtemp())
    g = d / "group_vars" / "beta_hosts"
    g.mkdir(parents=True)
    (g / "vars.yml").write_text(text)
    inv = d / "inventory/mgmt-hosts.ini"
    inv.parent.mkdir(parents=True)
    inv.write_text("[beta_hosts]\nmgmt-beta-01 ansible_host=192.0.2.20\n")
    return gv.generate("beta", gv_dir=g, inv_path=inv)


def applies(row, v):
    return ra.truthy_applies(ROWS[row].get("applies_when"), v)


BASE = "site_id: beta\nsite_dns_zone: beta.example.net\npublic_mgmt_fqdn: netbird.example.net\nmesh_ip_a: 100.127.0.20\n"
JOINER = BASE + "goatnet_founder: false\njoin_founder_site: zagros\n"
PUBLIC_SERVICE = ("isitup_services:\n  - id: portal\n    fqdn: portal.beta.example.net\n    access: public\n"
                  "  - id: grafana\n    fqdn: grafana.beta.example.net\n    access: mesh\n")


class AtAJoiner(unittest.TestCase):
    def test_the_entrypoint_row_is_the_founders(self):
        self.assertFalse(applies(ENTRYPOINT, values(JOINER)))

    def test_a_joiner_serving_no_public_name_has_no_safe_browsing_row(self):
        v = values(JOINER)
        self.assertNotIn("public_auth_fqdns", v)
        self.assertFalse(applies(SAFE_BROWSING, v))

    def test_a_joiner_checks_the_public_names_it_serves_and_not_the_founders_apex(self):
        v = values(JOINER + PUBLIC_SERVICE)
        self.assertEqual(v["public_auth_fqdns"], ["portal.beta.example.net"])
        self.assertTrue(applies(SAFE_BROWSING, v))


class AtAFounder(unittest.TestCase):
    def test_both_rows_apply(self):
        for text in (BASE, BASE + "goatnet_founder: true\n"):
            v = values(text)
            self.assertTrue(applies(ENTRYPOINT, v))
            self.assertTrue(applies(SAFE_BROWSING, v))
            self.assertEqual(v["public_auth_fqdns"], ["netbird.example.net"])

    def test_a_founder_with_public_services_lists_the_apex_first(self):
        v = values(BASE + PUBLIC_SERVICE)
        self.assertEqual(v["public_auth_fqdns"], ["netbird.example.net", "portal.beta.example.net"])

    def test_an_empty_list_at_a_founder_stays_applicable(self):
        # The row then reads UNKNOWN (no list to check), never a silent N/A.
        v = values("site_id: beta\nmesh_ip_a: 100.127.0.20\n")
        self.assertNotIn("public_auth_fqdns", v)
        self.assertTrue(applies(SAFE_BROWSING, v))


class AFounderFixture(unittest.TestCase):
    """A values file written without generate-values (the founder fixture
    docs/tutorials/01-new-goatnet.md plans) carries no joiner flag: both rows
    stay applicable, and the runner's plan lists them under prove."""
    FIXTURE = ROOT / "ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder/assay-values.yaml"

    def test_a_missing_flag_keeps_both_rows(self):
        v = yaml.safe_load(self.FIXTURE.read_text())
        self.assertNotIn("joiner_without_public_auth_fqdns", v)
        self.assertTrue(applies(ENTRYPOINT, v))
        self.assertTrue(applies(SAFE_BROWSING, v))

    def test_the_plan_proves_both_rows(self):
        out = subprocess.run([sys.executable, str(ROOT / "ops/validation/run-acceptance.py"), "--env", "zagros",
                              "--values", str(self.FIXTURE), "--plan"], capture_output=True, text=True, cwd=ROOT).stdout
        proved = {l.split()[1] for l in out.splitlines() if l.strip().startswith("prove ")}
        self.assertIn(ENTRYPOINT, proved)
        self.assertIn(SAFE_BROWSING, proved)


class AtAGoatlite(unittest.TestCase):
    def test_neither_row_applies(self):
        v = dict(values(BASE), goatlite=True)
        self.assertFalse(applies(ENTRYPOINT, v))
        self.assertFalse(applies(SAFE_BROWSING, v))


if __name__ == "__main__":
    unittest.main()
