#!/usr/bin/env python3
"""A goatlite's vars.yml pins the NetBird client its machines install.

netbird-client-pin installs nothing while netbird_version is empty (its
default), and tutorial 2's joiner takes its site facts from a copy of the
founder's vars.yml: with no pin there, join-node's phase 9 found no NetBird
client (GB-332). The render's pin is the VM harness's (ops/e2e/vm/founder.sh
NB_VERSION) and has its release digests declared, so a host with no NetBird apt
source can install it.
"""
import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
render = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = render
spec.loader.exec_module(render)


def rendered(internet=None):
    d = Path(tempfile.mkdtemp())
    pub = d / "key.pub"
    pub.write_text("placeholder: load_config only checks that the file exists\n")
    lite = {"name": "fixture", "host": "192.0.2.50", "ssh_user": "ubuntu",
            "admin": "admin@example.org", "ssh_pubkey": str(pub)}
    doc = {"schema": "goatbuilder/v1", "preset": "lite", "lite": lite}
    if internet:
        doc["lite"]["internet"] = internet
    cfg = d / "goatlite.yaml"
    cfg.write_text(yaml.safe_dump(doc))
    return yaml.safe_load(render.vars_yml(render.facts(render.load_config(cfg, "fixture"))))


def harness_version():
    text = (ROOT / "ops/e2e/vm/founder.sh").read_text()
    return re.search(r'^NB_VERSION="([^"]+)"', text, re.M).group(1)


class NetbirdClientPin(unittest.TestCase):
    def test_a_lan_goatlite_pins_the_client(self):
        self.assertEqual(rendered().get("netbird_version"), render.NETBIRD_CLIENT_VERSION)

    def test_an_internet_goatlite_pins_the_client(self):
        gv = rendered({"zone": "fixture.example.org"})
        self.assertEqual(gv.get("netbird_version"), render.NETBIRD_CLIENT_VERSION)

    def test_the_pin_is_the_vm_harness_pin(self):
        self.assertEqual(render.NETBIRD_CLIENT_VERSION, harness_version())

    def test_the_pin_has_its_release_digests(self):
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/netbird-client-pin/defaults/main.yml").read_text())
        digests = defaults["netbird_client_pin_deb_sha256"].get(render.NETBIRD_CLIENT_VERSION) or {}
        self.assertEqual(sorted(digests), ["amd64", "arm64"])

    def test_the_example_site_pins_the_client(self):
        gv = yaml.safe_load((ROOT / "ops/ansible/group_vars/_examples/zagros_hosts/vars.yml").read_text())
        self.assertEqual(gv.get("netbird_version"), render.NETBIRD_CLIENT_VERSION)


if __name__ == "__main__":
    unittest.main()
