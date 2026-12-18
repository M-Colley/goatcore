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
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "island-write-class-g3"))
from g3_checkout import CHANGED, CHANGES, measured_checkout  # noqa: E402


ALL_PASSED = {c: True for c in "12345"}


def run(hosts, group_vars=None, g3=ALL_PASSED, extra=(), change=None, measured=True):
    """hosts: {name: {var: value}}. Returns (returncode, installed hosts, output).

    The play runs from the ops/ansible of a git checkout (playbook, tasks/,
    files/), with g3 as the G3 record's "passed" map (None: no record),
    measured at the checkout's commit, and `change` one of g3_checkout.CHANGES
    made since. Every class passes by default, so a case about another rule is
    not refused by G3.
    """
    inv = {"all": {"hosts": hosts, "vars": group_vars or {}}}
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini")
        root = measured_checkout(tmp, g3, change, measured)
        (root / "tasks").mkdir()
        shutil.copy(HERE.parents[1] / "tasks/assert-admin-write-host.yml", root / "tasks")
        play = root / "playbook.yml"
        play.write_text((HERE / "playbook.yml").read_text().replace("../../tasks/", "tasks/"))
        # A JSON document is YAML, so the yaml inventory plugin reads it.
        yml = root / "inventory.yml"
        yml.write_text(json.dumps(inv))
        p = subprocess.run(["ansible-playbook", "-i", str(yml), str(play), *extra],
                           capture_output=True, text=True, env=env, cwd=root)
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

    # ---- several goatnets in one inventory (the inventory goatbuilder loads holds every goatnet)

    def three_goatnets(self, open_classes=(1, 2, 4)):
        """Goatnet zagros opens classes at its two sites; goatnet other has a hub and no
        class open, single-homed on router_role A; the last host names no hub at all."""
        z = {"goatnet_hub_site": "zagros_a", "island_write_classes": list(open_classes)}
        o = {"goatnet_hub_site": "other_a", "island_write_classes": []}
        return {"za": dict(z, goatnet_site="zagros_a"), "zb": dict(z, goatnet_site="zagros_b"),
                "oa": dict(o, router_role="A"), "ob": dict(o, router_role="B"),
                "nohub": {"router_role": "A"}}

    def test_a_goatnet_with_no_class_open_is_unaffected_by_another_goatnets_classes(self):
        rc, installed, out = run(self.three_goatnets(), extra=("-l", "oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa"])
        self.assertIn("SKIPPING ob", out)
        self.assertNotIn("do not carry the same", out)

    def test_a_host_with_no_hub_is_unaffected_by_another_goatnets_classes(self):
        rc, installed, out = run(self.three_goatnets(), extra=("-l", "nohub"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["nohub"])

    def test_the_goatnet_that_opens_classes_installs_at_each_of_its_sites(self):
        rc, installed, out = run(self.three_goatnets(), extra=("-l", "za,zb"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["za", "zb"])
        self.assertIn("INSTALLING at zb (site zagros_b, hub zagros_a)", out)

    def test_a_member_of_the_goatnet_left_out_of_the_play_must_still_carry_the_list(self):
        # A third site of zagros that the play does not reach, its list unset: the
        # goatnet's sites disagree, so the play refuses though it never touches that host.
        hosts = dict(self.three_goatnets(), zc={"goatnet_hub_site": "zagros_a", "goatnet_site": "zagros_c"})
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("do not carry the same island_write_classes", out)
        self.assertIn("zagros_a", out)
        hosts["zc"]["island_write_classes"] = [1, 2, 4]
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["za", "zb"])

    def test_two_hosts_of_different_goatnets_may_share_a_site_name(self):
        hosts = self.three_goatnets()
        hosts["oa"]["goatnet_site"] = "zagros_b"
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["za", "zb"])

    def test_a_host_that_carries_the_classes_and_names_itself_hub_is_refused(self):
        # zc carries zagros's classes but names its own site as hub: alone it would make
        # a goatnet of one, a second hub that accepts every write.
        hosts = dict(self.three_goatnets(),
                     zc={"goatnet_hub_site": "zagros_c", "goatnet_site": "zagros_c", "island_write_classes": [1, 2, 4]})
        rc, installed, out = run(hosts, extra=("-l", "zc"))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("different hubs", out)
        self.assertIn("zagros_a, zagros_c", out)

    def test_two_goatnets_that_both_open_classes_in_one_inventory_are_refused(self):
        hosts = self.three_goatnets()
        for h in ("oa", "ob"):
            hosts[h]["island_write_classes"] = [1]
        hosts["oa"]["goatnet_site"] = "other_a"
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("different hubs", out)

    def test_a_play_over_two_goatnets_with_a_class_open_refuses_their_two_hubs(self):
        rc, installed, out = run(self.three_goatnets(), extra=("-l", "za,zb,oa,ob"))
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("za", installed)
        self.assertIn("different hubs", out)

    # ---- goatnets known by goatnet_name: the guard groups by name, not by the hub named

    def named_goatnets(self, other_classes=(1,)):
        """Goatnets zagros and other, each named, each opening classes at its two sites."""
        z = {"goatnet_name": "zagros", "goatnet_hub_site": "zagros_a", "island_write_classes": [1, 2, 4]}
        o = {"goatnet_name": "other", "goatnet_hub_site": "other_a", "island_write_classes": list(other_classes)}
        return {"za": dict(z, goatnet_site="zagros_a"), "zb": dict(z, goatnet_site="zagros_b"),
                "oa": dict(o, router_role="A", goatnet_site="other_a"),
                "ob": dict(o, router_role="B", goatnet_site="other_b")}

    def test_two_named_goatnets_may_both_open_classes_in_one_inventory(self):
        hosts = self.named_goatnets()
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["za", "zb"])
        rc, installed, out = run(hosts, extra=("-l", "oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa", "ob"])
        self.assertIn("INSTALLING at ob (site other_b, hub other_a)", out)

    def test_a_play_over_two_named_goatnets_checks_each_host_against_its_own(self):
        rc, installed, out = run(self.named_goatnets(), extra=("-l", "za,zb,oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa", "ob", "za", "zb"])
        # other with no class open stays single-homed on router_role A.
        rc, installed, out = run(self.named_goatnets(other_classes=()), extra=("-l", "za,zb,oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa", "za", "zb"])
        self.assertIn("SKIPPING ob", out)

    def test_a_named_goatnet_refuses_a_host_that_names_another_hub_with_no_class(self):
        # zc is of goatnet zagros but names its own hub and carries no class: unnamed it
        # would be a goatnet of its own; named, zagros's sites disagree with it.
        hosts = dict(self.named_goatnets(), zc={"goatnet_name": "zagros", "goatnet_hub_site": "zagros_c"})
        for limit in ("za,zb", "zc"):
            rc, installed, out = run(hosts, extra=("-l", limit))
            self.assertNotEqual(rc, 0, out)
            self.assertEqual(installed, [])
            self.assertIn("goatnet_name 'zagros'", out)
            self.assertIn("do not carry the same island_write_classes", out)

    def test_a_named_goatnet_refuses_two_hubs_among_its_hosts(self):
        hosts = dict(self.named_goatnets(), zc={"goatnet_name": "zagros", "goatnet_hub_site": "zagros_c",
                                                 "goatnet_site": "zagros_c", "island_write_classes": [1, 2, 4]})
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("the hosts of goatnet 'zagros' name different hubs (zagros_a, zagros_c)", out)

    def test_a_hub_named_by_hosts_of_two_goatnets_is_refused(self):
        # zc names zagros's hub under a mistyped goatnet name.
        hosts = dict(self.named_goatnets(), zc={"goatnet_name": "zgros", "goatnet_hub_site": "zagros_a"})
        for limit in ("za,zb", "zc"):
            rc, installed, out = run(hosts, extra=("-l", limit))
            self.assertNotEqual(rc, 0, out)
            self.assertEqual(installed, [])
            self.assertIn("hub 'zagros_a' is named by hosts of more than one goatnet (goatnet_name", out)

    def test_a_half_named_goatnet_with_a_class_open_is_refused(self):
        hosts = self.named_goatnets()
        del hosts["zb"]["goatnet_name"]
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("(goatnet_name (none), zagros)", out)

    def test_a_half_named_goatnet_with_no_class_open_stays_single_homed(self):
        hosts = self.named_goatnets(other_classes=())
        del hosts["ob"]["goatnet_name"]
        rc, installed, out = run(hosts, extra=("-l", "oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa"])
        self.assertIn("SKIPPING ob", out)

    def test_an_unnamed_goatnet_is_unaffected_by_a_named_goatnets_classes(self):
        # The S4 rule for unnamed hosts compares hubs only among unnamed hosts.
        hosts = self.named_goatnets()
        for h in ("oa", "ob"):
            del hosts[h]["goatnet_name"]
            hosts[h]["island_write_classes"] = []
        rc, installed, out = run(hosts, extra=("-l", "oa,ob"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["oa"])
        rc, installed, out = run(hosts, extra=("-l", "za,zb"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["za", "zb"])

    # ---- gate G3 per class (ops/ansible/files/island-write-class-g3.json, GB-475)

    def two_sites(self):
        return {"a": dict(self.A, goatnet_site="zagros_a"), "b": dict(self.B, goatnet_site="zagros_b")}

    def test_open_list_refuses_a_class_whose_g3_has_not_passed(self):
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [1, 2]},
                                 g3=dict(ALL_PASSED, **{"2": False}))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("GB-475", out)
        self.assertIn("class 2", out)
        self.assertNotIn("class 1,", out)

    def test_open_list_refuses_when_the_g3_record_is_missing(self):
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]}, g3=None)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("GB-475", out)

    def test_open_list_with_every_listed_class_passed_installs(self):
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]},
                                 g3=dict({c: False for c in "12345"}, **{"1": True}))
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a", "b"])

    def test_a_passed_class_opens_only_on_the_files_it_was_measured_on(self):
        # A file that decides a harness run changed since the record's
        # measured_at (committed, not committed, a new untracked file, or under
        # a path the checkout's filter no longer names) refuses the class.
        for change in CHANGES:
            rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]},
                                     change=change)
            self.assertNotEqual(rc, 0, f"{change}: {out}")
            self.assertEqual(installed, [], change)
            self.assertIn("GB-475", out, change)
            self.assertIn("deciding files changed since the measured commit", out, change)
            self.assertIn(CHANGED[change], out, change)
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [1]},
                                 measured=False)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("names no measured commit", out)

    def test_empty_list_needs_no_g3_record(self):
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": []}, g3=None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(installed, ["a"])

    def test_no_variable_in_the_inventory_or_on_the_command_line_stands_in_for_the_record(self):
        # The record is read where the guard decides, into no variable a run could set.
        for extra in ((), ("-e", '{"_admin_write_g3_passed": ["1", "2", "3", "4", "5"]}')):
            rc, installed, out = run(self.two_sites(),
                                     {"goatnet_hub_site": "zagros_a", "island_write_classes": [3],
                                      "_admin_write_g3_passed": ["3"], "island_g3_record": {"passed": ALL_PASSED}},
                                     g3={c: False for c in "12345"}, extra=extra)
            self.assertNotEqual(rc, 0, out)
            self.assertIn("GB-475", out)

    # ---- review B4: no play variable skips the class checks

    def test_g3_is_checked_when_the_play_is_not_an_island_surface(self):
        # -e beats the play's own vars, so admin_write_island_surface=false
        # (or a play that is not one of the three) must not skip G3: the
        # surfaces' roles render island_write_classes whatever it says.
        none = {c: False for c in "12345"}
        for extra in (("-e", "admin_write_island_surface=false"),
                      ("-e", "admin_write_island_surface=false", "-e", "admin_write_role=B")):
            rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [2]},
                                     g3=none, extra=extra)
            self.assertNotEqual(rc, 0, f"{extra}: {out}")
            self.assertEqual(installed, [], extra)
            self.assertIn("GB-475", out, extra)

    def test_a_surface_list_set_while_island_write_classes_is_empty_is_refused(self):
        for var in ("portal_island_write_classes", "id_admin_console_island_write_classes",
                    "onboard_runner_island_write_classes"):
            for surface in (True, False):
                hosts = self.two_sites()
                hosts["b"] = dict(hosts["b"], **{var: [2]})
                rc, installed, out = run(hosts, {"goatnet_hub_site": "zagros_a", "island_write_classes": [],
                                                 "test_island_surface": surface})
                self.assertNotEqual(rc, 0, f"{var} {surface}: {out}")
                self.assertNotIn("b", installed, f"{var} {surface}")
                self.assertIn(var, out, f"{var} {surface}")

    def test_no_extra_var_stands_in_for_the_open_classes(self):
        # -e beats set_fact: the classes G3 checks are computed where it decides.
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [2]},
                                 g3={c: False for c in "12345"},
                                 extra=("-e", '{"_admin_write_island_open": [], "_admin_write_island_classes": []}'))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-475", out)

    def test_a_surface_list_is_held_by_g3_too(self):
        # A surface list equal to island_write_classes still needs the record.
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [3],
                                                    "portal_island_write_classes": [3]},
                                 g3=dict(ALL_PASSED, **{"3": False}))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-475", out)
        self.assertIn("class 3", out)

    def test_a_surface_list_outside_1_to_5_is_refused(self):
        rc, installed, out = run(self.two_sites(), {"goatnet_hub_site": "zagros_a", "island_write_classes": [],
                                                    "onboard_runner_island_write_classes": [7],
                                                    "test_island_surface": False})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(installed, [])
        self.assertIn("onboard_runner_island_write_classes", out)


if __name__ == "__main__":
    unittest.main()
