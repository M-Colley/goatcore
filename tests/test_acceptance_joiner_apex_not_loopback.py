#!/usr/bin/env python3
"""A joining site's DNS host resolves the goatnet's enrollment apex off loopback.

mesh-coredns pins the apex to 127.0.0.1 on a management host that serves
NetBird management itself. A joining site's client enrolled with the founder's
management; pinned, it reattaches to the joiner's own management and Signal on
its next reconnect and loses every route to the founder unless signal
federation joins the two. The acceptance row
`mesh-dns-joiner-apex-not-loopback` checks that host, and generate-values gives
it the flag it applies on (`joiner_keeps_founder_apex`) and the name it
resolves (`mesh_dns_apex_fqdn`).

Run: python3 -m pytest tests/test_acceptance_joiner_apex_not_loopback.py -v
"""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_values", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gv
spec.loader.exec_module(gv)

ROW = "mesh-dns-joiner-apex-not-loopback"


def values(text):
    d = Path(tempfile.mkdtemp())
    g = d / "group_vars" / "beta_hosts"
    g.mkdir(parents=True)
    (g / "vars.yml").write_text(text)
    inv = d / "inventory/mgmt-hosts.ini"
    inv.parent.mkdir(parents=True)
    inv.write_text("[beta_hosts]\nmgmt-beta-01 ansible_host=192.0.2.20\n")
    return gv.generate("beta", gv_dir=g, inv_path=inv)


BASE = "site_id: beta\nsite_dns_zone: netbird.example.net\nmesh_ip_a: 100.127.0.20\n"


class TheFlag(unittest.TestCase):
    def test_a_joiner_without_signal_federation_keeps_the_founder_apex(self):
        v = values(BASE + "goatnet_founder: false\njoin_founder_site: zagros\n")
        self.assertIs(v["joiner_keeps_founder_apex"], True)
        self.assertEqual(v["mesh_dns_apex_fqdn"], "netbird.example.net")

    def test_join_founder_site_alone_names_a_joiner(self):
        self.assertIs(values(BASE + "join_founder_site: zagros\n")["joiner_keeps_founder_apex"], True)

    def test_a_federated_joiner_may_pin(self):
        v = values(BASE + "goatnet_founder: false\nsignal_federation_proxy_enabled: true\n")
        self.assertIs(v["joiner_keeps_founder_apex"], False)

    def test_a_founder_is_not_judged(self):
        self.assertIs(values(BASE)["joiner_keeps_founder_apex"], False)
        self.assertIs(values(BASE + "goatnet_founder: true\n")["joiner_keeps_founder_apex"], False)

    def test_the_role_override_names_the_apex(self):
        v = values(BASE + "goatnet_founder: false\nmesh_coredns_mgmt_apex_fqdn: enrol.example.net\n")
        self.assertEqual(v["mesh_dns_apex_fqdn"], "enrol.example.net")

    def test_a_lan_joiner_is_read_at_the_name_the_role_pins(self):
        # The role pins mesh_coredns_mgmt_apex_fqdn, else site_dns_zone, never the host the
        # site enrols at: the row reads that same name, so a pin that comes back is caught.
        lan = "site_id: beta\nsite_dns_zone: zagros.lan\nmesh_ip_a: 100.127.0.20\ngoatnet_founder: false\n"
        v = values(lan + "mesh_enrollment_url: \"https://netbird.zagros.lan:443\"\n")
        self.assertEqual(v["mesh_dns_apex_fqdn"], "zagros.lan")

    def test_the_role_override_still_wins_over_the_enrollment_url(self):
        v = values(BASE + "goatnet_founder: false\nmesh_enrollment_url: https://netbird.example.net:443\n"
                   "mesh_coredns_mgmt_apex_fqdn: enrol.example.net\n")
        self.assertEqual(v["mesh_dns_apex_fqdn"], "enrol.example.net")


class TheRow(unittest.TestCase):
    def row(self):
        rows = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]
        found = [r for r in rows if r["id"] == ROW]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_it_applies_on_the_flag(self):
        self.assertEqual(self.row()["applies_when"], "joiner_keeps_founder_apex")

    def run_cmd(self, hosts_line):
        """Run the row's command, as the remote shell gets it, against a fake getent."""
        r = self.row()
        cmd = r["params"]["cmd"].replace("{{ mesh_dns_apex_fqdn }}", "netbird.example.net")
        self.assertTrue(cmd.startswith("sudo -n "))
        d = Path(tempfile.mkdtemp())
        (d / "getent").write_text(f"#!/bin/sh\n[ -n '{hosts_line}' ] && echo '{hosts_line}'\nexit 0\n")
        (d / "getent").chmod(0o755)
        (d / "sudo").write_text('#!/bin/sh\n[ "$1" = -n ] && shift\nexec "$@"\n')
        (d / "sudo").chmod(0o755)
        out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True,
                             env={"PATH": f"{d}:/usr/bin:/bin"})
        return out.stdout.strip(), str(r["params"]["expect"])

    def test_loopback_fails(self):
        out, want = self.run_cmd("127.0.0.1       STREAM netbird.example.net")
        self.assertNotIn(want, out)
        self.assertIn("127.0.0.1", out)
        out, want = self.run_cmd("127.0.1.1       STREAM netbird.example.net")
        self.assertNotIn(want, out)

    def test_unresolved_passes(self):
        # A LAN goatnet publishes no record for its bare zone: only the founder resolves it,
        # through the pin. A joiner with no pin has no answer for it, which is the state #2461
        # asks for; only loopback means the pin came back.
        out, want = self.run_cmd("")
        self.assertIn(want, out)
        self.assertIn("unresolved", out)

    def test_an_address_off_loopback_passes(self):
        out, want = self.run_cmd("198.51.100.7    STREAM netbird.example.net")
        self.assertIn(want, out)
        self.assertIn("198.51.100.7", out)


if __name__ == "__main__":
    unittest.main()
