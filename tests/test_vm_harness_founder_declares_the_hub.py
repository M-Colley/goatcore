#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a goatnet with a joining site names its hub.

With no goatnet_hub_site in the group_vars, the ory-narrow-repset role leaves
goat_hub_site empty, and the hub-authority guard in the Kratos store refuses every
PLATFORM-ADMIN grant at every site, the founder's own included
(ops/postgres/spock/hub-authority/kratos.sql, ADR 1205 D10): a lab two-site goatnet
could make no platform admin. Under --joiner-site the harness names the founder
site as the hub in both sites' group_vars, as every site names the same hub
(ops/ansible/group_vars/_examples/goatnet-hub.example.yml), before the joining
site's join-node steps: phase 13 runs spock-mesh-wire on the founder and the joiner,
and its ory-narrow-repset writes goat_hub_site from it. The step is run here as the
harness writes it."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TUTORIAL = ROOT / "docs/tutorials/02-first-federated-node.md"


def lines():
    return SCRIPT.read_text().splitlines()


def hub_step():
    i, line = next((i, l) for i, l in enumerate(lines()) if "zz-vm-hub.yml" in l and "on_laptop" in l)
    cmd = re.search(r'on_laptop "cd ~/goatcore/ops/ansible/group_vars && (.*)"$', line).group(1)
    for k, v in (("$JG", "beta_hosts"), ("${NET}", "zagros"), ("$NET", "zagros")):
        cmd = cmd.replace(k, v)
    return i, cmd.replace("\\$", "$")


class FounderDeclaresTheHub(unittest.TestCase):
    def test_both_sites_name_the_founder_as_the_hub(self):
        _, cmd = hub_step()
        with tempfile.TemporaryDirectory() as d:
            for g in ("zagros_hosts", "beta_hosts"):
                (Path(d) / g).mkdir()
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            for g in ("zagros_hosts", "beta_hosts"):
                self.assertEqual((Path(d) / g / "zz-vm-hub.yml").read_text().strip().splitlines()[-1],
                                 "goatnet_hub_site: zagros", g)
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual((Path(d) / "zagros_hosts/zz-vm-hub.yml").read_text().count("goatnet_hub_site:"), 1,
                             "a second run names the hub once")

    def test_it_is_declared_before_the_joining_site_runs_join_node(self):
        i, _ = hub_step()
        join = next(n for n, l in enumerate(lines()) if 'step "join-$n"' in l)
        self.assertLess(i, join, "the hub is named before join-node phase 13 writes goat_hub_site")
        spock = next(n for n, l in enumerate(lines()) if "participates_in_spock: true\\ninter_site_spock_topology" in l)
        self.assertGreater(i, spock, "it sits in the --joiner-site growth, after the replication declarations")

    def test_the_tutorial_tells_an_operator_to_name_the_hub(self):
        self.assertIn("goatnet_hub_site", TUTORIAL.read_text())


if __name__ == "__main__":
    unittest.main()
