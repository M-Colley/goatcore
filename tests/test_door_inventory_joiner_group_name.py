"""generate-door-inventory.py: the refusal for a joining site with no door names its group as
the inventory spells it.

A site's group is <site>_hosts with every '-' as '_' (zagros-b -> zagros_b_hosts), and
_resolve_door looks the site up under that name. The refusal told a person to list the site's
nodes with gv_group: zagros-b_hosts, a group no lookup matches.
"""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gdi", ROOT / "ops/scripts/generate-door-inventory.py")
gdi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gdi)


class JoinerGroupName(unittest.TestCase):
    def test_the_refusal_names_the_group_the_lookup_reads(self):
        with self.assertRaises(SystemExit) as cm:
            gdi.establish("zagros-b", {}, {"doors_ini": "", "groupvars_ini": ""})
        msg = str(cm.exception)
        self.assertIn("gv_group: zagros_b_hosts", msg)
        self.assertNotIn("zagros-b_hosts", msg)

    def test_the_named_group_is_the_one_the_lookup_finds(self):
        door = {"type": "direct", "host": "192.0.2.9", "user": "ops",
                "mgmt": [{"name": "core-b", "group": "zagros_door_hosts", "gv_group": "zagros_b_hosts"}]}
        self.assertIs(gdi._resolve_door("zagros-b", {"zagros": door}), door)


if __name__ == "__main__":
    unittest.main()
