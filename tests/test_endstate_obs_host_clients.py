#!/usr/bin/env python3
"""At a site with an obs host of its own, Grafana names no client of the site's issuer.

Where a site declares `has_obs_host` and lists its obs machine in `[<site>_obs_hosts]`,
Grafana runs on that machine from the obs-host role. That role turns Grafana's sign-in on
only with `operator_idp_enabled`, and then against the operator IdP
(`oauth2.ops.<site>`), never the site's own Hydra
(ops/ansible/roles/obs-host/templates/docker-compose.yml.j2). The single-host path, obs.yml
on the core node, signs Grafana in at the site's Hydra and keeps its client.

The acceptance row `fenced-surface-oidc-client-exists` reads the clients the end-state
model expects (run-acceptance.py, model_clients). With Grafana's client expected at such a
site, the row failed phase 15 of the obs machine's join on a correct goatnet.
"""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ENDSTATE = _load("endstate", ROOT / "ops/goatbuilder/endstate/endstate.py")
ACCEPTANCE = _load("run_acceptance", ROOT / "ops/validation/run-acceptance.py")


def check_lines(root):
    """What `endstate.py check` prints about obs_host_oidc_clients."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ENDSTATE.check(root)
    return [line for line in out.getvalue().splitlines() if "obs_host_oidc_clients" in line]


def site(tmp, obs_host, founder=False):
    """`zagros` founds the goatnet; `zagros-b` joins it. The site under test has one core
    machine and, with obs_host, an obs machine of its own."""
    root = Path(tempfile.mkdtemp(dir=tmp))
    for group in ("zagros_hosts", "zagros_b_hosts", "zagros_obs_hosts", "zagros_b_obs_hosts"):
        (root / "ops/ansible/group_vars" / group).mkdir(parents=True)
    obs = "has_obs_host: true\n" if obs_host else ""
    (root / "ops/ansible/group_vars/zagros_hosts/vars.yml").write_text("goatnet_founder: true\n" + (obs if founder else ""))
    (root / "ops/ansible/group_vars/zagros_b_hosts/vars.yml").write_text(
        "goatnet_founder: false\njoin_founder_site: zagros\nsignal_federation_absent_reason: a lab site\n"
        + ("" if founder else obs))
    (root / "ops/ansible/inventory").mkdir(parents=True)
    (root / "ops/ansible/inventory/mgmt-hosts.ini").write_text(
        "[zagros_hosts]\nzagros-core-1 ansible_host=192.0.2.10\n[zagros_obs_hosts]\nzagros-obs-1 ansible_host=192.0.2.11\n"
        "[zagros_b_hosts]\nzagros-b-core-1 ansible_host=192.0.2.20\n[zagros_b_obs_hosts]\nzagros-b-obs-1 ansible_host=192.0.2.21\n")
    (root / "ops/pins").mkdir(parents=True)
    (root / "ops/pins/fleet-pins.yaml").write_text("goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_b_hosts]\ncomponents: {}\n")
    return root


class GrafanaOnAnObsHostNamesNoSiteClient(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def expected(self, site_name, root):
        m = ENDSTATE.model(site_name, root)
        path = Path(self.tmp.name) / f"{site_name}-endstate.json"
        path.write_text(json.dumps(m))
        return m["services"]["grafana"], ACCEPTANCE.model_clients(str(path))[0]

    def test_a_joining_site_with_an_obs_host_expects_no_grafana_client(self):
        g, expected = self.expected("zagros-b", site(self.tmp.name, obs_host=True))
        self.assertEqual(g["hosts"], ["zagros-b-obs-1"])
        self.assertEqual(g["oidc_clients"], [])
        self.assertNotIn("grafana", expected)

    def test_a_founder_with_an_obs_host_expects_no_grafana_client(self):
        g, expected = self.expected("zagros", site(self.tmp.name, obs_host=True, founder=True))
        self.assertEqual(g["hosts"], ["zagros-obs-1"])
        self.assertEqual(g["oidc_clients"], [])
        self.assertNotIn("grafana", expected)

    def test_grafana_on_the_core_node_keeps_its_client(self):
        g, expected = self.expected("zagros", site(self.tmp.name, obs_host=False, founder=True))
        self.assertEqual(g["hosts"], ["zagros-core-1"])
        self.assertEqual(g["oidc_clients"], ["grafana"])
        self.assertIn("grafana", expected)

    def test_the_catalog_declares_it_for_grafana_and_check_accepts_it(self):
        spec = ENDSTATE.catalog(ROOT)["services"]["grafana"]
        self.assertEqual(spec.get("obs_host_oidc_clients"), [])
        self.assertEqual(check_lines(ROOT), [])

    def test_check_refuses_it_on_a_service_that_is_not_of_the_obs_class(self):
        root = Path(tempfile.mkdtemp(dir=self.tmp.name))
        (root / "ops/goatbuilder/endstate").mkdir(parents=True)
        cat = (ROOT / "ops/goatbuilder/endstate/catalog.yaml").read_text()
        cat = cat.replace("  panoscope:\n    class: mgmt\n", "  panoscope:\n    class: mgmt\n    obs_host_oidc_clients: []\n", 1)
        (root / "ops/goatbuilder/endstate/catalog.yaml").write_text(cat)
        for rel in ("ops/pins/fleet-pins.yaml", "ops/validation/acceptance-tests.yaml"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text((ROOT / rel).read_text())
        errs = check_lines(root)
        self.assertTrue(any("panoscope" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
