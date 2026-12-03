"""tasks/assert-admin-write-host.yml: the single-home guard (ADR 1084 D3) and its
island-mode branch (docs/design/island-mode-multi-writer.md section 9.2).

Each case writes an inventory of two or three hosts with their variables, runs
playbook.yml on localhost (connection local, no privilege) and checks which hosts
got past the guard and whether the play failed.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


def run(hosts, group_vars=None):
    """hosts: {name: {var: value}}. Returns (returncode, installed hosts, output)."""
    inv = {"all": {"hosts": hosts, "vars": group_vars or {}}}
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini")
        # A JSON document is YAML, so the yaml inventory plugin reads it.
        yml = Path(tmp) / "inventory.yml"
        yml.write_text(json.dumps(inv))
        p = subprocess.run(["ansible-playbook", "-i", str(yml), str(HERE / "playbook.yml")],
                           capture_output=True, text=True, env=env, cwd=HERE)
    out = p.stdout + p.stderr
    return p.returncode, sorted(set(re.findall(r'"msg": "(\S+) INSTALLED"', out))), out


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class AdminWriteGuard(unittest.TestCase):
    A = {"router_role": "A"}
    B = {"router_role": "B"}

    # ---- the list empty: the single-home guard, as before

    def test_empty_list_installs_only_at_the_admin_writer(self):
        rc, installed, out = run({"a": self.A, "b": self.B})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a"])
        self.assertIn("SKIPPING b", out)

    def test_empty_list_ignores_site_names(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"), "b": dict(self.B, goatnet_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": []})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a"])

    def test_empty_list_fails_several_hosts_with_no_router_role(self):
        rc, installed, out = run({"a": {}, "b": {}})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("none of them declares", out)

    def test_empty_list_admin_write_role_moves_the_single_home(self):
        rc, installed, out = run({"a": self.A, "b": self.B}, {"admin_write_role": "B"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["b"])

    # ---- a class in the list

    def test_open_list_installs_at_every_site_with_a_name(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"), "b": dict(self.B, goatnet_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1, 2]})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a", "b"])
        self.assertIn("INSTALLING at b (site zagros_b, hub zagros_a)", out)

    def test_open_list_still_skips_a_site_without_a_name(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"), "b": self.B,
                                  "c": dict(router_role="C", goatnet_site="zagros_c")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [2]})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a", "c"])
        self.assertIn("SKIPPING b", out)

    def test_open_list_installs_at_named_sites_with_no_router_role(self):
        rc, installed, out = run({"a": {"goatnet_site": "zagros_a"}, "b": {"goatnet_site": "zagros_b"}},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a", "b"])

    def test_open_list_refuses_an_admin_writer_without_a_site_name(self):
        rc, installed, out = run({"a": self.A, "b": dict(self.B, goatnet_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]})
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("a", installed)
        self.assertIn("the admin writer, declares no goatnet_site", out)

    def test_open_list_refuses_a_goatnet_with_no_hub(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a")}, {"island_write_classes": [1]})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("goatnet_hub_site is not set", out)

    def test_open_list_keeps_any_other_play_single_homed(self):
        # A play that is not one of the three surfaces that gate writes by
        # class (an intake collector, a rollback, a health publisher) stays at
        # the admin writer whatever the list holds.
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"), "b": dict(self.B, goatnet_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1, 2], "test_island_surface": False})
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a"])
        self.assertIn("SKIPPING b", out)

    def test_open_list_refuses_hosts_that_name_different_hubs(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"),
                                  "b": dict(self.B, goatnet_site="zagros_b", goatnet_hub_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("different hubs", out)
        self.assertIn("zagros_a, zagros_b", out)

    def test_open_list_refuses_two_hosts_with_one_site_name(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"), "b": dict(self.B, goatnet_site="zagros_a")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("declares goatnet_site zagros_a", out)

    def test_open_list_refuses_a_surface_override_of_the_hub(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"),
                                  "b": dict(self.B, goatnet_site="zagros_b", portal_hub_site="zagros_b")},
                                 {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]})
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("b", installed)
        self.assertIn("portal_hub_site", out)

    # ---- the list itself

    def test_refuses_a_class_outside_1_to_5(self):
        for bad in ([6], [0], ["two"], "1,2", {"1": True}):
            rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a")},
                                     {"goatnet_hub_site": "zagros_a", "island_write_classes": bad})
            self.assertNotEqual(rc, 0, f"{bad!r}: {out}")
            self.assertEqual(installed, [], repr(bad))
            self.assertIn("It must be a list holding only the write classes", out, repr(bad))

    def test_refuses_hosts_that_carry_different_lists(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a", island_write_classes=[1, 2]),
                                  "b": dict(self.B, goatnet_site="zagros_b", island_write_classes=[1])},
                                 {"goatnet_hub_site": "zagros_a"})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("do not carry the same island_write_classes", out)

    def test_refuses_a_list_set_on_one_host_only(self):
        rc, installed, out = run({"a": dict(self.A, goatnet_site="zagros_a"),
                                  "b": dict(self.B, goatnet_site="zagros_b", island_write_classes=[2])},
                                 {"goatnet_hub_site": "zagros_a"})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("do not carry the same island_write_classes", out)


if __name__ == "__main__":
    unittest.main()
