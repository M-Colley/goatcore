#!/usr/bin/env python3
"""The acceptance row fenced-surface-oidc-client-exists reads the site's end-state
model for the OIDC clients the site must run.

The row takes the clients from the running containers (each *CLIENT_ID env of
the site's issuer). With the site's end-state model given, run-acceptance hands
the probe the clients the model expects of the services present and built at
the site:

- none expected, none found: N/A, naming that the model marks no fenced surface
  present;
- some expected, none found: FAIL, naming them;
- the only fenced surfaces in a gap (declared, not yet built): SKIPPED, with the
  gap's gate row;
- no model given: FAIL, as before.

MinIO writes its console's client only when the site's switch turns its operator
IdP on (minio_operator_idp_enabled, by default operator_idp_enabled), so the
model expects the `minio` client only then."""
import importlib.util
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
PROBES = ACCEPTANCE.probes
ISSUER = "https://oauth2.zagros-b.zagros.lan"


def site(tmp, joiner_vars=""):
    """A founder `zagros` and a joiner `zagros-b` in the goatnet's members, each one host."""
    root = Path(tempfile.mkdtemp(dir=tmp))
    for group in ("zagros_hosts", "zagros_b_hosts"):
        (root / "ops/ansible/group_vars" / group).mkdir(parents=True)
    (root / "ops/ansible/group_vars/zagros_hosts/vars.yml").write_text("goatnet_founder: true\n")
    (root / "ops/ansible/group_vars/zagros_b_hosts/vars.yml").write_text(
        "goatnet_founder: false\njoin_founder_site: zagros\nsignal_federation_absent_reason: a lab site\n" + joiner_vars)
    (root / "ops/ansible/inventory").mkdir(parents=True)
    (root / "ops/ansible/inventory/mgmt-hosts.ini").write_text(
        "[zagros_hosts]\nzagros-core-1 ansible_host=192.0.2.10\n[zagros_b_hosts]\nzagros-b-core-1 ansible_host=192.0.2.20\n")
    # MinIO's role default for its IdP switch, which the model reads as the play does.
    (root / "ops/ansible/roles/minio/defaults").mkdir(parents=True)
    (root / "ops/ansible/roles/minio/defaults/main.yml").write_text(
        (ROOT / "ops/ansible/roles/minio/defaults/main.yml").read_text())
    (root / "ops/pins").mkdir(parents=True)
    (root / "ops/pins/fleet-pins.yaml").write_text(
        "goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_b_hosts]\ncomponents: {}\n")
    return root


class MinioClientFollowsItsSwitch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def minio(self, joiner_vars):
        m = ENDSTATE.model("zagros-b", site(self.tmp.name, "minio_enabled: true\n" + joiner_vars))
        s = m["services"]["minio"]
        self.assertIs(s["present"], True)
        return s["oidc_clients"]

    def test_with_the_operator_idp_off_minio_names_no_client(self):
        self.assertEqual(self.minio(""), [])
        self.assertEqual(self.minio("minio_operator_idp_enabled: false\n"), [])
        self.assertEqual(self.minio("operator_idp_enabled: false\n"), [])

    def test_with_the_operator_idp_on_minio_still_names_its_client(self):
        self.assertEqual(self.minio("minio_operator_idp_enabled: true\n"), ["minio"])
        self.assertEqual(self.minio("operator_idp_enabled: true\n"), ["minio"])
        self.assertEqual(self.minio("operator_idp_enabled: true\nminio_operator_idp_enabled: false\n"), [])

    def test_a_switch_the_model_cannot_decide_keeps_the_client(self):
        self.assertEqual(self.minio("minio_operator_idp_enabled: \"{{ some_fact }}\"\n"), ["minio"])

    def minio_with(self, joiner_vars, files):
        """The joiner's minio clients with more files in the checkout: a parent group's
        group_vars, a host's host_vars, and the inventory line that makes the parent."""
        root = site(self.tmp.name, "minio_enabled: true\n" + joiner_vars)
        for rel, text in files.items():
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text((f.read_text() if f.exists() else "") + text)
        return ENDSTATE.model("zagros-b", root)["services"]["minio"]["oidc_clients"]

    def test_a_switch_set_where_the_model_does_not_read_keeps_the_client(self):
        parent = {"ops/ansible/inventory/mgmt-hosts.ini": "[core_sites:children]\nzagros_b_hosts\n",
                  "ops/ansible/group_vars/core_sites.yml": "operator_idp_enabled: true\n"}
        self.assertEqual(self.minio_with("", parent), ["minio"], "a parent group sets the switch")
        host = {"ops/ansible/host_vars/zagros-b-core-1.yml": "minio_operator_idp_enabled: true\n"}
        self.assertEqual(self.minio_with("minio_operator_idp_enabled: false\n", host), ["minio"], "host_vars outrank the group")
        self.assertEqual(self.minio_with("", {"ops/ansible/group_vars/all/idp.yml": "operator_idp_enabled: true\n"}), ["minio"],
                         "group_vars/all/ sets the switch")

    def test_an_inventory_file_the_model_cannot_read_keeps_the_client(self):
        # A file the model cannot read may name a parent group that sets the switch, so the
        # model does not decide (the client stays) and does not stop: join-node refuses
        # the unreadable file itself, naming it (GB-513).
        root = site(self.tmp.name, "minio_enabled: true\n")
        f = root / "ops/ansible/inventory/doors-groupvars.ini"
        f.write_text("[core_sites:children]\nzagros_b_hosts\n")
        f.chmod(0)
        try:
            try:
                f.read_text()
                self.skipTest("this user reads a file of mode 000")
            except PermissionError:
                pass
            self.assertEqual(ENDSTATE.model("zagros-b", root)["services"]["minio"]["oidc_clients"], ["minio"])
        finally:
            f.chmod(0o644)

    def test_the_sites_own_group_outranks_a_parent(self):
        parent = {"ops/ansible/inventory/mgmt-hosts.ini": "[core_sites:children]\nzagros_b_hosts\n",
                  "ops/ansible/group_vars/core_sites.yml": "minio_operator_idp_enabled: true\n"}
        self.assertEqual(self.minio_with("minio_operator_idp_enabled: false\n", parent), [])
        unrelated = {"ops/ansible/group_vars/zagros_hosts/idp.yml": "operator_idp_enabled: true\n"}
        self.assertEqual(self.minio_with("", unrelated), [], "another site's group is not the joiner's parent")


class TheProbeFollowsTheModel(unittest.TestCase):
    """oidc-flow with clients_from_containers, the host's containers and Hydra stood in."""

    def setUp(self):
        self.saved = PROBES._curl, PROBES._fence_clients
        disc = json.dumps({"issuer": ISSUER, "jwks_uri": ISSUER + "/.well-known/jwks.json",
                           "authorization_endpoint": ISSUER + "/oauth2/auth", "token_endpoint": ISSUER + "/oauth2/token"})

        def curl(url, timeout=8, method="GET", headers=(), data=None, host=None, follow=False):
            if url.endswith("/.well-known/openid-configuration"):
                return 200, disc, ""
            if url.endswith("/.well-known/jwks.json"):
                return 200, json.dumps({"keys": [{"kid": "k"}]}), ""
            if "/admin/clients" in url:
                return 200, "[]", ""
            return 302, "", ISSUER + "/oauth2/fallbacks/error?error=invalid_client"
        PROBES._curl = curl
        PROBES._fence_clients = lambda host, issuer: ({}, "")

    def tearDown(self):
        PROBES._curl, PROBES._fence_clients = self.saved

    def verdict(self, **model):
        params = {"clients_from_containers": True, "host": "192.0.2.20", "issuer": ISSUER, **model}
        return PROBES.oidc_flow(params)

    def test_none_expected_and_none_found_is_na(self):
        v = self.verdict(expected_clients=[], gap_clients={})
        self.assertEqual(v.status, PROBES.NA, v.evidence)
        self.assertIn("no fenced surface", v.evidence)

    def test_some_expected_and_none_found_fails_naming_them(self):
        v = self.verdict(expected_clients=["minio"], gap_clients={})
        self.assertEqual(v.status, PROBES.FAIL, v.evidence)
        self.assertIn("minio", v.evidence)

    def test_a_fenced_surface_only_in_a_gap_is_skipped_with_its_gate_row(self):
        gap = "declared, not yet built at this site: an admin surface waits (gate row I1, I4)"
        v = self.verdict(expected_clients=[], gap_clients={"netbird-dashboard-zagros-b": gap})
        self.assertEqual(v.status, PROBES.SKIPPED, v.evidence)
        self.assertIn("gate row I1, I4", v.evidence)

    def test_without_a_model_none_found_still_fails(self):
        v = self.verdict()
        self.assertEqual(v.status, PROBES.FAIL, v.evidence)


class RunAcceptanceHandsTheModelsClients(unittest.TestCase):
    def test_present_and_built_clients_and_gapped_ones_are_read_from_the_model(self):
        m = {"services": {
            "minio": {"present": True, "gap": None, "oidc_clients": ["minio"]},
            "netbird-dashboard": {"present": True, "gap": {"row": "I1, I4", "why": "waits"}, "oidc_clients": ["netbird-dashboard-zagros-b"]},
            "herd": {"present": False, "gap": None, "oidc_clients": ["herd"]},
            "isitup": {"present": None, "gap": None, "oidc_clients": ["isitup"]},
        }}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "endstate.json"
            p.write_text(json.dumps(m))
            built, gapped = ACCEPTANCE.model_clients(str(p))
        self.assertEqual(built, ["minio"])
        self.assertEqual(list(gapped), ["netbird-dashboard-zagros-b"])
        self.assertIn("gate row I1, I4", gapped["netbird-dashboard-zagros-b"])

    def test_no_model_hands_nothing(self):
        self.assertIsNone(ACCEPTANCE.model_clients(None))


if __name__ == "__main__":
    unittest.main()
