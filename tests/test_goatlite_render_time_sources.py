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


class NtsSources(unittest.TestCase):
    """A box with no route out must not look up public NTS servers: every lookup is a
    DNS question for an outside name. The site says which NTS servers it reads in
    `lite.nts_sources`; with it absent the render keeps the public default."""

    def test_absent_keeps_the_public_nts_servers(self):
        self.assertEqual(len(group_vars()["chrony_nts_sources"]), 3)

    def test_an_empty_list_renders_no_nts_server(self):
        gv = group_vars(nts_sources=[], time_sources=["192.0.2.1"])
        self.assertEqual(gv["chrony_nts_sources"], [])
        self.assertEqual(gv["chrony_plain_ntp_sources"], ["192.0.2.1"])

    def test_declared_nts_servers_are_rendered(self):
        gv = group_vars(nts_sources=["nts.fixture.lan"])
        self.assertEqual(gv["chrony_nts_sources"], ["nts.fixture.lan"])

    def test_no_time_source_at_all_is_refused(self):
        with self.assertRaisesRegex(render.Refuse, "lite.time_sources"):
            render.load_config(config(nts_sources=[]), "fixture")

    def test_a_value_that_is_not_a_host_is_refused(self):
        for bad in ("nts.fixture.lan iburst", "", "https://nts.fixture.lan", 4460):
            with self.assertRaisesRegex(render.Refuse, "lite.nts_sources entry", msg=repr(bad)):
                render.load_config(config(nts_sources=[bad]), "fixture")
        with self.assertRaisesRegex(render.Refuse, "lite.nts_sources must be a list"):
            render.load_config(config(nts_sources="nts.fixture.lan"), "fixture")


if __name__ == "__main__":
    unittest.main()
