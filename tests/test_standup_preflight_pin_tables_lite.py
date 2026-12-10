#!/usr/bin/env python3
"""Phase 1's compose-pin check reads the merged pin table of a grown goatlite.

goat_consistency.resolve.load_tables() returns the fleet table and the lite
sidecar merged in `goatnets`, and `lite_goatnets` as the set of names the
sidecar declared. A goatlite grown to the full preset keeps its sidecar, so the
config preflight must take its pins from `goatnets` and never read the name set
as a table of pins.
"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops/consistency/python"))
from goat_consistency import resolve  # noqa: E402


def load_preflight():
    spec = importlib.util.spec_from_file_location("standup_config_preflight",
                                                  ROOT / "ops/scripts/standup-config-preflight.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PinTablesWithALiteSidecar(unittest.TestCase):
    def setUp(self):
        self.real = resolve.load_tables
        self.addCleanup(setattr, resolve, "load_tables", self.real)

    def tables(self, lite):
        goatnets = {"zagros": {"groups": ["zagros_hosts"]}}
        components = {"router": {"image": "example.org/router"}}
        resolve.load_tables = lambda *a, **k: resolve.PinTable(goatnets, components, frozenset(lite),
                                                                "fleet-pins.yaml", "lite-pins.yaml")
        return load_preflight()._pin_tables()

    def test_a_grown_goatlites_pins_come_from_the_merged_table(self):
        pins = self.tables({"zagros"})
        self.assertEqual(pins["goatnets"], {"zagros": {"groups": ["zagros_hosts"]}})
        self.assertEqual(pins["components"], {"router": {"image": "example.org/router"}})

    def test_a_fleet_only_table_is_unchanged(self):
        self.assertEqual(self.tables(set())["goatnets"], {"zagros": {"groups": ["zagros_hosts"]}})


if __name__ == "__main__":
    unittest.main()
