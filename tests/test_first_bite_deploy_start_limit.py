#!/usr/bin/env python3
"""ops/ansible/first-bite-deploy.yml: a start limit an earlier failure left is cleared.

A first-bite whose settings were wrong restarts until systemd's start limit refuses it,
and the refusal outlives the settings put right, so first-bite's installer could not
restart it. The play clears it (`systemctl reset-failed`) before the installer, and
never fails on that step. The VM type trips the limit before it puts the settings right."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/first-bite-deploy.yml"
TYPE = ROOT / "ops/e2e/vm/types/first-bite.sh"


def tasks(items):
    for t in items or []:
        yield t
        for k in ("block", "rescue", "always"):
            yield from tasks(t.get(k))


class StartLimitCleared(unittest.TestCase):
    def test_the_play_clears_a_start_limit_before_the_installer_and_never_fails_on_it(self):
        names = []
        reset = None
        for play in yaml.safe_load(PLAY.read_text()):
            for t in tasks(play.get("tasks")):
                names.append(t.get("name", ""))
                argv = (t.get("ansible.builtin.command") or {}).get("argv")
                if argv == ["systemctl", "reset-failed", "first-bite.service"]:
                    reset = t
        self.assertIsNotNone(reset, "no task runs systemctl reset-failed first-bite.service")
        self.assertIs(reset["failed_when"], False)
        self.assertIs(reset["changed_when"], False)
        installer = names.index("first-bite | 4 first-bite's own installer")
        self.assertLess(names.index(reset["name"]), installer)

    def test_the_vm_type_trips_the_limit_before_the_settings_are_put_right(self):
        src = TYPE.read_text()
        start = src.index("type_cases() {")
        cases = src[start:src.index("\n}\n", start)]
        order = [cases.index(s) for s in ("step phase-13-other-interface", "step start-limit-hit",
                                          "step phase-13-put-right")]
        self.assertEqual(order, sorted(order))
        line = next(l for l in cases.splitlines() if "step start-limit-hit" in l)
        self.assertIn('"Start request repeated too quickly"', line)


if __name__ == "__main__":
    unittest.main()
