"""A new goatnet with no goatnet of its own starts from the example site.

group_vars/_examples/zagros_hosts is a one-core-host site on a LAN for the
synthetic goatnet zagros, written by ops/scripts/example-site.py from the
goatlite preset at this release. `standup-config-preflight.py --scaffold
<site> --scaffold-from _examples/zagros_hosts` starts a site from it.

These tests hold:
  - the committed example is what the script writes from this tree, so it is
    never older than the release it ships in;
  - the example carries what a one-core-host site needs at this release: the
    management stack's bootstrap image is not declared absent, the components
    no standup phase deploys on one core host are, and the assay probe has
    fabric read (zenoh_universal_read_cns) and ACL assertions (netbird_acl_tests);
  - a scaffold from the example re-threads the example's name to the new site
    and leaves no value naming zagros, and prints the absent block for it;
  - the config preflight refuses a site whose assay probe lacks either block,
    and one that declares absent a component the management compose file
    requires;
  - the pin resolver names every `fleet: null` component a goatnet lacks a
    deviation for, in one refusal, and points at the example's list.

Run: python3 -m pytest tests/test_example_site.py
"""
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "ops/ansible/group_vars/_examples/zagros_hosts"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


preflight = load("standup_config_preflight", ROOT / "ops/scripts/standup-config-preflight.py")
probe = load("check_assay_probe_identity", ROOT / "ops/ci/check-assay-probe-identity.py")


class ExampleIsCurrent(unittest.TestCase):

    def test_the_committed_example_is_what_the_script_writes(self):
        r = subprocess.run([sys.executable, str(ROOT / "ops/scripts/example-site.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_example_is_the_same_on_any_day(self):
        """The example's CA id is the example's own: a run on another day, or in a
        checkout holding a minted zagros CA, writes the committed files."""
        site = load("example_site", ROOT / "ops/scripts/example-site.py")
        render = site.load_render()

        class Later(render.dt.date):
            @classmethod
            def today(cls):
                return cls(2031, 1, 2)

        real = render.dt
        render.dt = type("dt", (), {"date": Later})
        try:
            files = site.files(render)
        finally:
            render.dt = real
        for name, text in files.items():
            self.assertEqual(text, (site.OUT / name).read_text(encoding="utf-8"), name)

    def test_the_example_is_a_one_core_host_site_with_the_assay_blocks(self):
        gv = yaml.safe_load((EXAMPLE / "vars.yml").read_text())
        self.assertEqual(gv.get("site_id"), "zagros")
        self.assertIs(gv.get("assay_probe_enabled"), True)
        self.assertIn(probe.CN, gv.get("zenoh_universal_read_cns") or [])
        self.assertIsNone(probe.universal_read_error((EXAMPLE / "vars.yml").read_text()))
        acl = yaml.safe_load((EXAMPLE / "netbird-acl.example.yaml").read_text())
        self.assertTrue(acl["netbird_acl_tests"]["zagros"], "the example carries ACL assertions")

    def test_the_example_declares_absent_what_one_core_host_does_not_run(self):
        absent = yaml.safe_load((EXAMPLE / "absent-components.yaml").read_text())
        names = set(absent["components"])
        self.assertNotIn("mgmt-host-bootstrap", names, "the management compose file requires it")
        for c in ("goat-fed-republisher", "peer-health", "goat-get", "goat-docs"):
            self.assertIn(c, names)
        fleet = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
        for cname, spec in fleet.items():
            if spec.get("fleet") is None and not spec.get("opt_in"):
                self.assertIn(cname, names, f"{cname} has fleet: null")
        for cname, dev in absent["components"].items():
            self.assertIs(dev["zagros"]["absent"], True)
            self.assertTrue(dev["zagros"]["reason"].strip())


class ScaffoldFromTheExample(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gv = Path(self._tmp.name)
        shutil.copytree(EXAMPLE, self.gv / "_examples/zagros_hosts")
        (self.gv / ".groupvars-parity.yaml").write_text("reference: ''\nexclusions:\n")
        self._saved = (preflight.REPO, preflight.GV)
        preflight.REPO, preflight.GV = self.gv, self.gv

    def tearDown(self):
        preflight.REPO, preflight.GV = self._saved
        self._tmp.cleanup()

    def scaffold(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = preflight.scaffold("meadow_hosts", "meadow", "_examples/zagros_hosts")
        return rc, out.getvalue()

    def test_the_example_name_is_rethreaded_and_never_copied(self):
        _, out = self.scaffold()
        written = sorted((self.gv / "meadow_hosts").glob("*.yml"))
        self.assertEqual([p.name for p in written],
                         sorted(p.name for p in EXAMPLE.glob("*.yml")))
        for p in written:
            # The scaffold's own header names its source; the body is the site's.
            body = p.read_text().split("describe the preset its values come from.\n", 1)[1]
            self.assertNotRegex(body.lower(), r"zagros", f"{p.name} still names the example goatnet")
        gv = yaml.safe_load((self.gv / "meadow_hosts/vars.yml").read_text())
        self.assertEqual(gv["site_id"], "meadow")
        self.assertEqual(gv["zenoh_stack"], "meadow-zenoh")

    def test_the_example_host_address_is_a_decision(self):
        self.scaffold()
        text = (self.gv / "meadow_hosts/vars.yml").read_text()
        values = "\n".join(line.split("# was:")[0] for line in text.splitlines())
        self.assertNotIn("192.0.2.10", values)
        self.assertIn("goatlite_host: TBD_GOATLITE_HOST", text)

    def test_a_secret_keeps_its_env_binding_under_the_new_prefix(self):
        # The example binds each secret to an environment variable; it holds no
        # value. The binding is a pure function of the site, so it is re-threaded.
        self.scaffold()
        gv = self.gv / "meadow_hosts"
        vars_ = yaml.safe_load((gv / "vars.yml").read_text())
        self.assertEqual(vars_["kratos_cookie_secret"], "{{ lookup('env', 'MEADOW_KRATOS_COOKIE') }}")
        self.assertEqual(vars_["netbird_dashboard_oidc_client_secret"],
                         "{{ lookup('env', 'MEADOW_DASHBOARD_OIDC_CLIENT_SECRET') | default('', true) }}")
        self.assertEqual(vars_["luks_passphrase_envvar"], "{{ site_id_upper }}_{{ router_role | upper }}_LUKS_PASS")
        self.assertEqual(yaml.safe_load((gv / "spire.yml").read_text())["spire_db_password"],
                         "{{ lookup('env', 'MEADOW_SPIRE_DB_PASS') }}")
        self.assertEqual(yaml.safe_load((gv / "minio.yml").read_text())["minio_root_password_envvar"],
                         "MEADOW_MINIO_ROOT_PASSWORD")
        for p in gv.glob("*.yml"):
            for line in p.read_text().splitlines():
                if not line.startswith("#"):
                    self.assertNotRegex(line, r"(secret|password|_key|_token|passphrase)[a-z_]*: TBD_", f"{p.name}: {line}")

    def test_a_secret_bound_to_another_prefix_or_holding_a_value_is_a_decision(self):
        ref = self.gv / "_examples/zagros_hosts/vars.yml"
        ref.write_text(ref.read_text()
                       .replace("lookup('env', 'ZAGROS_RELAY_SECRET')", "lookup('env', 'OTHER_RELAY_SECRET')")
                       .replace("\"{{ lookup('env', 'ZAGROS_UI_CSRF_SECRET') }}\"", "an-inline-value"))
        self.scaffold()
        text = (self.gv / "meadow_hosts/vars.yml").read_text()
        self.assertIn("relay_secret: TBD_RELAY_SECRET", text)
        self.assertIn("ui_csrf_secret: TBD_UI_CSRF_SECRET", text)

    def test_a_real_goatnets_bindings_are_never_kept(self):
        # A real goatnet's group is not re-threaded, so its bindings name its own
        # variables. A new site whose name is a leading part of the reference's
        # (alpha from alpha-two) must not keep ALPHA_TWO_RELAY_SECRET: that is
        # the other goatnet's secret in the operator's environment.
        ref = self.gv / "alpha_two_hosts"
        ref.mkdir()
        (ref / "vars.yml").write_text(
            "site_id: alpha-two\n"
            "relay_secret: \"{{ lookup('env', 'ALPHA_TWO_RELAY_SECRET') }}\"\n"
            "minio_root_password_envvar: \"ALPHA_TWO_MINIO_ROOT_PASSWORD\"\n"
            "luks_passphrase_envvar: \"{{ site_id_upper }}_{{ router_role | upper }}_LUKS_PASS\"\n")
        with contextlib.redirect_stdout(io.StringIO()):
            preflight.scaffold("alpha_hosts", "alpha", "alpha_two_hosts")
        text = (self.gv / "alpha_hosts/vars.yml").read_text()
        self.assertIn("relay_secret: TBD_RELAY_SECRET", text)
        self.assertIn("minio_root_password_envvar: TBD_MINIO_ROOT_PASSWORD_ENVVAR", text)
        self.assertNotIn("ALPHA_TWO_", text.split("Env-var prefix")[1])

    def test_the_scaffold_prints_the_absent_block_for_the_new_goatnet(self):
        _, out = self.scaffold()
        self.assertIn("ops/pins/fleet-pins.yaml", out)
        self.assertIn("      meadow:\n        absent: true", out)
        self.assertIn("  peer-health:", out)
        self.assertNotIn("zagros", out.split("absent block")[-1].lower())


class SiteFilesGoWhereTheyAreRead(unittest.TestCase):

    def test_the_inventory_example_carries_the_mgmt_hosts_child_line(self):
        ini = (EXAMPLE / "site-files/mgmt-hosts.ini.example").read_text()
        with tempfile.TemporaryDirectory() as d:
            inv = Path(d) / "mgmt-hosts.ini"
            inv.write_text(ini)
            self.assertEqual(preflight._mgmt_hosts_children(inv), {"zagros_hosts"})

    def test_the_taxonomy_example_carries_its_parent_key(self):
        t = yaml.safe_load((EXAMPLE / "netbird-acl-taxonomy.example.yaml").read_text())
        self.assertEqual(list(t), ["netbird_acl_taxonomy"])
        self.assertEqual(t["netbird_acl_taxonomy"]["zagros"]["site_prefix"], "ZAGROS")


class PreflightRefuses(unittest.TestCase):

    def setUp(self):
        preflight.FAILS.clear()

    def tearDown(self):
        preflight.FAILS.clear()

    def test_an_assay_probe_without_fabric_read_fails(self):
        raw = "site_id: meadow\nassay_probe_enabled: true\nzenoh_identity_model: per-uuid-slot-pool\n"
        preflight.check_assay_probe_blocks({"site_id": "meadow", "assay_probe_enabled": True,
                                            "zenoh_identity_model": "per-uuid-slot-pool"},
                                           raw, acl_tests={"meadow": [{"name": "x"}]})
        self.assertTrue(any("zenoh_universal_read_cns" in f for f in preflight.FAILS), preflight.FAILS)

    def test_an_assay_probe_without_acl_assertions_fails(self):
        raw = (EXAMPLE / "vars.yml").read_text().replace("zagros", "meadow")
        preflight.check_assay_probe_blocks(yaml.safe_load(raw), raw, acl_tests={"other": [{"name": "x"}]})
        self.assertTrue(any("netbird_acl_tests" in f and "meadow" in f for f in preflight.FAILS), preflight.FAILS)

    def test_the_example_passes_both(self):
        raw = (EXAMPLE / "vars.yml").read_text()
        acl = yaml.safe_load((EXAMPLE / "netbird-acl.example.yaml").read_text())["netbird_acl_tests"]
        preflight.check_assay_probe_blocks(yaml.safe_load(raw), raw, acl_tests=acl)
        self.assertEqual(preflight.FAILS, [])

    def test_a_site_with_no_taxonomy_stanza_fails(self):
        # Phase 1's ACL gate (netbird-policy-posture.py --declared) refuses it; the
        # preflight says so before the run, naming the key the stanza goes under.
        preflight.check_acl_taxonomy_stanza({"site_id": "meadow"},
                                            taxonomy={"netbird_acl_taxonomy": {"zagros": {}}, "meadow": {}})
        self.assertEqual(len(preflight.FAILS), 1, preflight.FAILS)
        self.assertIn("meadow", preflight.FAILS[0])
        self.assertIn("under netbird_acl_taxonomy:", preflight.FAILS[0])

    def test_a_site_with_its_stanza_passes(self):
        preflight.check_acl_taxonomy_stanza({"site_id": "meadow"},
                                            taxonomy={"netbird_acl_taxonomy": {"meadow": {}}})
        self.assertEqual(preflight.FAILS, [])

    def test_a_joining_site_is_checked_against_its_founders_stanza(self):
        # A joiner's ACL is its founder's: phase 1 checks join_founder_site.
        v = {"site_id": "beta", "goatnet_founder": False, "join_founder_site": "meadow"}
        preflight.check_acl_taxonomy_stanza(v, taxonomy={"netbird_acl_taxonomy": {"meadow": {}}})
        self.assertEqual(preflight.FAILS, [])
        preflight.check_acl_taxonomy_stanza(v, taxonomy={"netbird_acl_taxonomy": {"beta": {}}})
        self.assertEqual(len(preflight.FAILS), 1, preflight.FAILS)

    def test_a_joining_site_is_checked_against_its_founders_assertions(self):
        # GBI-46: netbird_acl_tests is declared per goatnet. A joiner's assay row
        # checks its founder's scope (acl_scope), so the preflight does too: the
        # joiner needs no entry of its own.
        raw = (EXAMPLE / "vars.yml").read_text().replace("zagros", "beta")
        v = dict(yaml.safe_load(raw), site_id="beta", goatnet_founder=False, join_founder_site="meadow")
        preflight.check_assay_probe_blocks(v, raw, acl_tests={"meadow": [{"name": "x"}]})
        self.assertEqual(preflight.FAILS, [])

    def test_a_joining_site_whose_founder_has_no_assertions_fails_naming_the_founder(self):
        raw = (EXAMPLE / "vars.yml").read_text().replace("zagros", "beta")
        v = dict(yaml.safe_load(raw), site_id="beta", goatnet_founder=False, join_founder_site="meadow")
        preflight.check_assay_probe_blocks(v, raw, acl_tests={"beta": [{"name": "x"}]})
        self.assertEqual(len(preflight.FAILS), 1, preflight.FAILS)
        self.assertIn("for meadow", preflight.FAILS[0])
        self.assertIn("join_founder_site", preflight.FAILS[0])
        self.assertNotIn("_examples/zagros_hosts", preflight.FAILS[0])

    def test_a_founder_aliased_to_the_goatnets_anchor_passes(self):
        # The file declares the assertions once per goatnet and aliases each site.
        acl = yaml.safe_load("a: &a\n  - {name: x}\nmeadow: *a\n")
        raw = (EXAMPLE / "vars.yml").read_text().replace("zagros", "meadow")
        preflight.check_assay_probe_blocks(yaml.safe_load(raw), raw, acl_tests=acl)
        self.assertEqual(preflight.FAILS, [])

    def test_no_assay_probe_no_check(self):
        preflight.check_assay_probe_blocks({"site_id": "meadow"}, "site_id: meadow\n", acl_tests={})
        self.assertEqual(preflight.FAILS, [])

    def test_a_compose_required_component_declared_absent_fails(self):
        pins = {"goatnets": {"meadow": {"members": ["meadow_hosts"]}},
                "components": {"mgmt-host-bootstrap": {"var": "mgmt_host_bootstrap_image",
                                                       "deviations": {"meadow": {"absent": True, "reason": "r"}}},
                               "peer-health": {"var": "peer_health_image",
                                               "deviations": {"meadow": {"absent": True, "reason": "r"}}}}}
        compose = (ROOT / "ops/compose/mgmt-host/docker-compose.yml").read_text()
        preflight.check_compose_required_present("meadow_hosts", pins, compose)
        self.assertEqual(len(preflight.FAILS), 1, preflight.FAILS)
        self.assertIn("mgmt-host-bootstrap", preflight.FAILS[0])
        self.assertIn("MGMT_HOST_BOOTSTRAP_IMAGE", preflight.FAILS[0])


class PreflightInAPartialTree(unittest.TestCase):
    """A tree without the pin resolver or the assay rule (a test's stand-in
    checkout copies part of the repository) gets a warning, not a traceback."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._saved = (preflight.REPO, list(sys.path), sys.modules.pop("goat_consistency", None),
                       sys.modules.pop("goat_consistency.resolve", None))
        preflight.REPO = Path(self._tmp.name)
        sys.path[:] = [p for p in sys.path if not p.endswith("ops/consistency/python")]
        preflight.FAILS.clear()
        preflight.WARNS.clear()

    def tearDown(self):
        preflight.REPO, path, pkg, mod = self._saved
        sys.path[:] = path
        for name, m in (("goat_consistency", pkg), ("goat_consistency.resolve", mod)):
            if m is not None:
                sys.modules[name] = m
        preflight.FAILS.clear()
        preflight.WARNS.clear()
        self._tmp.cleanup()

    def test_no_resolver_skips_the_compose_check_with_a_warning(self):
        self.assertIsNone(preflight._pin_tables())
        self.assertTrue(any("compose-pins check skipped" in w for w in preflight.WARNS), preflight.WARNS)

    def test_no_assay_rule_skips_the_fabric_read_check_with_a_warning(self):
        preflight.check_assay_probe_blocks({"site_id": "meadow", "assay_probe_enabled": True},
                                           "assay_probe_enabled: true\n", acl_tests={"meadow": [{"name": "x"}]})
        self.assertEqual(preflight.FAILS, [])
        self.assertTrue(any("fabric-read check skipped" in w for w in preflight.WARNS), preflight.WARNS)


class ResolverNamesEveryMissingDeviation(unittest.TestCase):

    def test_one_refusal_lists_every_null_component(self):
        sys.path.insert(0, str(ROOT / "ops/consistency/python"))
        from goat_consistency import resolve
        goatnets = {"meadow": {"members": ["meadow_hosts"]}}
        comps = {"a-one": {"var": "a_one_image", "fleet": None, "owns_state": False, "rollback": "pin-revert",
                           "ledger_component": None},
                 "b-two": {"var": "b_two_image", "fleet": None, "owns_state": False, "rollback": "pin-revert",
                           "ledger_component": None}}
        missing = resolve.unresolved_null_pins(goatnets, comps)
        self.assertEqual(missing, [("a-one", "meadow_hosts", "meadow"), ("b-two", "meadow_hosts", "meadow")])
        text = resolve.null_pins_refusal(missing)
        for needle in ("a-one", "b-two", "meadow",
                       "      meadow:\n        absent: true",
                       "_examples/zagros_hosts/absent-components.yaml"):
            self.assertIn(needle, text)


class JoinerManifest(unittest.TestCase):
    """The joiner's example cert manifest (tutorial 2) is its own site's, signed by the
    founder's CA: mint-site-certs.sh refuses a joiner's manifest that names another (GB-588)."""

    def test_the_joiner_keeps_the_founders_ca_block_and_names_itself(self):
        founder = yaml.safe_load((EXAMPLE / "site-files/certs.yaml.example").read_text())
        joiner = yaml.safe_load((EXAMPLE / "site-files/joiner-certs.yaml.example").read_text())
        self.assertEqual(joiner["ca"], founder["ca"])
        self.assertEqual(joiner["site_id"], "zagros-b")
        uris = [u for leaf in joiner["leaves"] for u in leaf.get("uri_sans", [])]
        self.assertTrue(uris)
        self.assertTrue(all(u.startswith("urn:goat:zagros-b:") for u in uris), uris)
        self.assertEqual([leaf["name"] for leaf in joiner["leaves"]], [leaf["name"] for leaf in founder["leaves"]])


if __name__ == "__main__":
    unittest.main()
