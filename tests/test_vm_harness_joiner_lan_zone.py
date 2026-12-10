#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a joining site gets its own LAN zone file.

The harness copies the founder's group_vars to the joining site, which turns the
site's LAN DNS (lan-coredns) on. join-node builds it at the joining site from
ops/dns/<site>/<zone>.hosts, and refuses the run before any phase when that file
is missing, lacks the name the play's smoke test asks, mgmt-<site>-01.<zone>
(GB-520), or lacks the site's own identity name, oauth2.<site>.<zone>, at the
node's address (GB-584). The harness writes it as an operator does (tutorial 2):
the founder's names, then every name the site serves, as the goatlite render
lists them (ZONE_SERVICES), at the node's own address. The joining site keeps its
issuer on its own name: the harness sets no auth_issuer of the founder's."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
HELPER = ROOT / "ops/e2e/vm/joiner-lan-zone.py"
FOUNDER_ZONE = ("192.0.2.1    mgmt-zagros-01 mgmt-zagros-01.zagros.lan\n192.0.2.1    netbird.zagros.lan\n"
                "192.0.2.1    oauth2.zagros.zagros.lan\n")
NODE = "10.88.0.3"


def render_services():
    spec = importlib.util.spec_from_file_location("render", ROOT / "ops/scripts/goatlite-render.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.ZONE_SERVICES


def names_at(text):
    """{name: address} for every hosts line."""
    out = {}
    for line in text.splitlines():
        f = line.split("#")[0].split()
        for n in f[1:]:
            out[n] = f[0]
    return out


class JoinerLanZone(unittest.TestCase):
    def run_helper(self, founder_zone):
        with tempfile.TemporaryDirectory() as d:
            founder = Path(d) / "founder.hosts"
            out = Path(d) / "ops/dns/beta/zagros.lan.hosts"
            if founder_zone is not None:
                founder.write_text(founder_zone)
            p = subprocess.run(["python3", "-I", str(HELPER), str(founder), "beta", "zagros.lan", NODE, str(out)],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            if founder_zone is not None:
                self.assertEqual(founder.read_text(), founder_zone, "the founder's file is unchanged")
            return out.read_text()

    def test_the_joiner_serves_its_own_identity_name_at_its_own_address(self):
        got = names_at(self.run_helper(FOUNDER_ZONE))
        self.assertEqual(got.get("oauth2.beta.zagros.lan"), NODE)
        self.assertEqual(got.get("mgmt-beta-01.zagros.lan"), NODE)

    def test_every_name_the_render_lists_is_the_joiners_own(self):
        got = names_at(self.run_helper(FOUNDER_ZONE))
        for svc in render_services():
            self.assertEqual(got.get(f"{svc}.beta.zagros.lan"), NODE, svc)

    def test_the_founders_names_are_kept_where_they_are(self):
        got = names_at(self.run_helper(FOUNDER_ZONE))
        for name in ("mgmt-zagros-01.zagros.lan", "netbird.zagros.lan", "oauth2.zagros.zagros.lan"):
            self.assertEqual(got.get(name), "192.0.2.1", name)

    def test_without_a_founder_zone_it_carries_the_joiners_names_alone(self):
        got = names_at(self.run_helper(None))
        self.assertEqual(got.get("oauth2.beta.zagros.lan"), NODE)
        self.assertNotIn("netbird.zagros.lan", got)

    def test_a_second_run_writes_each_name_once_at_the_node(self):
        text = self.run_helper(FOUNDER_ZONE + "10.88.0.9    mgmt-beta-01.zagros.lan\n10.88.0.9    oauth2.beta.zagros.lan\n")
        self.assertEqual(text.count(" oauth2.beta.zagros.lan"), 1, text)
        self.assertEqual(text.count(" mgmt-beta-01.zagros.lan"), 1, text)
        self.assertEqual(names_at(text)["oauth2.beta.zagros.lan"], NODE)

    def test_the_harness_runs_the_helper_for_the_joiners_zone(self):
        line = next(l for l in SCRIPT.read_text().splitlines() if "ops/dns/$JSITE/$zone.hosts" in l and "on_laptop" in l)
        self.assertIn("ops/e2e/vm/joiner-lan-zone.py", line)

    def test_the_joiner_keeps_its_own_issuer(self):
        text = SCRIPT.read_text()
        start = text.index("join_founder_site: $NET")
        block = text[text.rindex("<<EOF", 0, start):text.index("\nEOF\n", start)]
        for key in ("auth_issuer:", "auth_oidc_config_endpoint:"):
            self.assertNotIn("\n" + key, block, f"the joiner's group_vars set {key} of their own")


if __name__ == "__main__":
    unittest.main()
