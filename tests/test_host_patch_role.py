#!/usr/bin/env python3
"""The host-patch role changes a host only after its gates, in the right order.

ops/ansible/roles/host-patch patches a host without moving goat's pinned
packages (docs/design/host-patch.md). The order of its tasks is what keeps it
safe, so this test reads the task files and checks it:

- main.yml (check mode) changes no package: no apt install, upgrade, hold or
  file write on the host, and it reaches apply.yml only through host_patch_apply.
- apply.yml asserts the go and the reviewed check, and the reviewed check's
  match, before its first change to the host; the holds come before the
  upgrade; the evidence is written before the assert that no pin moved.
- every apt-get call carries host_patch_apt_options (bounded, F-368).
- the full-upgrade simulation keeps removals (Remv, Purg) as well as installs and
  upgrades, and is the same program in check and apply, so a removal is in
  what the go is given on and in the reviewed-check comparison.
- apply runs the health gate after the upgrade whether or not the host reboots.
- reboot.yml asserts the console rule before it reboots, and runs the health
  gate after.
- the play runs serial 1 with any_errors_fatal.

Run: python3 -m pytest tests/test_host_patch_role.py -v
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/host-patch"
PLAY = ROOT / "ops/ansible/host-patch.yml"

# Modules that change the host when they run there (not delegated to localhost).
CHANGES_HOST = {"dpkg_selections", "apt", "copy", "template", "reboot", "file", "lineinfile"}


def tasks(name):
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def module_of(task):
    for key in task:
        if key.startswith("ansible.builtin."):
            return key.removeprefix("ansible.builtin.")
    return None


def on_host(task):
    return task.get("delegate_to") != "localhost"


def command_text(task):
    for key in ("ansible.builtin.shell", "ansible.builtin.command"):
        body = task.get(key)
        if body is None:
            continue
        if isinstance(body, str):
            return body
        return str(body.get("cmd", "")) + str(body.get("argv", ""))
    return ""


def index(seq, pred, what):
    for i, t in enumerate(seq):
        if pred(t):
            return i
    raise AssertionError(f"no task: {what}")


class CheckModeChangesNoPackage(unittest.TestCase):
    def test_main_changes_nothing_on_the_host(self):
        for t in tasks("main.yml"):
            mod = module_of(t)
            if mod in CHANGES_HOST and on_host(t):
                self.fail(f"check mode changes the host: {t['name']}")
            text = command_text(t)
            self.assertNotRegex(text, r"apt-get\b(?![^\n]*-s\b)[^\n]*\b(full-upgrade|upgrade|install)\b",
                                f"{t['name']} upgrades or installs outside a simulation")
            self.assertNotIn("apt-mark", text, t["name"])

    def test_apply_is_reached_only_through_the_flag(self):
        inc = [t for t in tasks("main.yml") if "ansible.builtin.include_tasks" in t]
        self.assertEqual([t["ansible.builtin.include_tasks"] for t in inc], ["apply.yml"])
        self.assertEqual(inc[0].get("when"), "host_patch_apply | bool")


class ApplyOrder(unittest.TestCase):
    def setUp(self):
        self.t = tasks("apply.yml")

    def first_change(self):
        return index(self.t, lambda t: module_of(t) in CHANGES_HOST and on_host(t)
                     or "apt-get" in command_text(t) and "full-upgrade" in command_text(t)
                     and " -s " not in command_text(t), "first change")

    def test_go_and_reviewed_check_are_asserted_first(self):
        go = index(self.t, lambda t: module_of(t) == "assert"
                   and "host_patch_go | length > 0" in str(t["ansible.builtin.assert"]["that"]), "go assert")
        match = index(self.t, lambda t: module_of(t) == "assert"
                      and "host_patch_reviewed.would_upgrade" in str(t["ansible.builtin.assert"]["that"]),
                      "reviewed match assert")
        self.assertLess(go, self.first_change())
        self.assertLess(match, self.first_change())

    def test_holds_before_upgrade(self):
        hold = index(self.t, lambda t: module_of(t) == "dpkg_selections", "hold")
        upgrade = index(self.t, lambda t: "full-upgrade" in command_text(t)
                        and "'-y'" in command_text(t), "upgrade")
        self.assertLess(hold, upgrade)
        self.assertEqual(self.t[hold]["ansible.builtin.dpkg_selections"]["selection"], "hold")

    def test_evidence_before_the_pin_assert(self):
        evidence = index(self.t, lambda t: module_of(t) == "copy" and not on_host(t), "evidence")
        pin = index(self.t, lambda t: module_of(t) == "assert"
                    and "host_patch_held_after" in str(t["ansible.builtin.assert"]["that"]), "pin assert")
        self.assertLess(evidence, pin)


    def test_health_gate_after_the_upgrade_with_or_without_reboot(self):
        pin = index(self.t, lambda t: module_of(t) == "assert"
                    and "host_patch_held_after" in str(t["ansible.builtin.assert"]["that"]), "pin assert")
        reboot = index(self.t, lambda t: t.get("ansible.builtin.include_tasks") == "reboot.yml", "reboot")
        health = index(self.t, lambda t: t.get("ansible.builtin.include_tasks") == "health.yml"
                       and t.get("vars", {}).get("host_patch_health_stage") == "after", "health after")
        self.assertEqual(self.t[reboot]["when"], "host_patch_reboot_needed | bool")
        self.assertEqual(self.t[health]["when"], "not (host_patch_reboot_needed | bool)")
        self.assertLess(pin, health)


class AptIsBounded(unittest.TestCase):
    def test_every_apt_get_carries_the_options(self):
        for f in sorted((ROLE / "tasks").glob("*.yml")):
            for t in yaml.safe_load(f.read_text()):
                text = command_text(t)
                if re.search(r"apt-get", text):
                    self.assertIn("host_patch_apt_options", text, f"{f.name}: {t['name']}")


# Lines in the shape apt-get -s full-upgrade prints them.
APT_SIM = """\
Reading package lists...
Inst libssl3t64 [3.0.13-0ubuntu3.4] (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-updates [amd64])
Inst linux-image-6.8.0-60-generic (6.8.0-60.63 Ubuntu:24.04/noble-updates [amd64])
Remv libfoo1 [1.2-1]
Purg libbar2 [2.0-3]
Conf libssl3t64 (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-updates [amd64])
"""


def simulation_awk(name):
    task = next(t for t in tasks(name)
                if "-s full-upgrade" in command_text(t))
    m = re.search(r"awk -v OFS='\\t' '(.*?)'", command_text(task), re.S)
    if m is None:
        raise AssertionError(f"{name}: no simulation awk")
    return m.group(1)


@unittest.skipIf(shutil.which("awk") is None, "awk not installed")
class SimulationKeepsRemovals(unittest.TestCase):
    def test_check_and_apply_parse_the_same_way(self):
        self.assertEqual(simulation_awk("main.yml"), simulation_awk("apply.yml"))

    def test_installs_upgrades_and_removals_are_kept(self):
        out = subprocess.run(["awk", "-v", "OFS=\\t", simulation_awk("main.yml")],
                             input=APT_SIM, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.splitlines(), [
            "libssl3t64\tInst\t3.0.13-0ubuntu3.4\t3.0.13-0ubuntu3.5",
            "linux-image-6.8.0-60-generic\tInst\t-\t6.8.0-60.63",
            "libfoo1\tRemv\t1.2-1\t-",
            "libbar2\tPurg\t2.0-3\t-",
        ])


class RebootOrder(unittest.TestCase):
    def test_console_rule_before_reboot_and_health_after(self):
        t = tasks("reboot.yml")
        rule = index(t, lambda x: module_of(x) == "assert"
                     and "host_patch_console_attended" in str(x["ansible.builtin.assert"]["that"]), "console rule")
        reboot = index(t, lambda x: module_of(x) == "reboot", "reboot")
        health = index(t, lambda x: x.get("ansible.builtin.include_tasks") == "health.yml", "health gate")
        self.assertLess(rule, reboot)
        self.assertLess(reboot, health)


class PlayIsOneHostAtATime(unittest.TestCase):
    def test_serial_one_and_fatal(self):
        play = yaml.safe_load(PLAY.read_text())[0]
        self.assertEqual(play["serial"], 1)
        self.assertTrue(play["any_errors_fatal"])


class NoUsgAnywhere(unittest.TestCase):
    def test_role_and_play_never_call_usg(self):
        for f in [PLAY, *sorted(ROLE.rglob("*.yml"))]:
            self.assertNotRegex(f.read_text(), r"\busg\b", f.name)


if __name__ == "__main__":
    unittest.main()
