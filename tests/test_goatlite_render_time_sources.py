#!/usr/bin/env python3
"""A goatlite can declare the LAN time servers its box reads.

A goatlite renders public NTS servers, and phase 5 waits until chrony selects a
time source. A site with no route out reaches none of them, so it declares a
time server on its own LAN in goatlite.yaml (`lite.time_sources`), and the render
writes it to chrony_plain_ntp_sources. Nothing is declared unless the file says
so: no address is built into the renderer.
"""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
render = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = render
spec.loader.exec_module(render)


def config(**extra):
    pub = tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False)
    pub.write("placeholder: load_config only checks that the file exists\n")
    pub.close()
    cfg = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    lite = {"name": "fixture", "host": "192.0.2.50", "ssh_user": "ubuntu",
            "admin": "admin@example.org", "ssh_pubkey": pub.name}
    lite.update(extra)
    yaml.safe_dump({"schema": "goatbuilder/v1", "preset": "lite", "lite": lite}, cfg)
    cfg.close()
    return Path(cfg.name)


def group_vars(**extra):
    return yaml.safe_load(render.vars_yml(render.facts(render.load_config(config(**extra), "fixture"))))


class TimeSources(unittest.TestCase):
    def test_declared_lan_time_servers_are_rendered(self):
        gv = group_vars(time_sources=["192.0.2.1", "ntp.fixture.lan"])
        self.assertEqual(gv["chrony_plain_ntp_sources"], ["192.0.2.1", "ntp.fixture.lan"])

    def test_none_declared_renders_none(self):
        self.assertEqual(group_vars()["chrony_plain_ntp_sources"], [])

    def test_a_value_that_is_not_a_host_is_refused(self):
        for bad in ("192.0.2.1 iburst", "", "http://192.0.2.1", 123):
            with self.assertRaises(render.Refuse, msg=repr(bad)):
                render.load_config(config(time_sources=[bad]), "fixture")
        with self.assertRaises(render.Refuse):
            render.load_config(config(time_sources="192.0.2.1"), "fixture")


if __name__ == "__main__":
    unittest.main()
