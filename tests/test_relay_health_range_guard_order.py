#!/usr/bin/env python3
"""The relay-health role checks the per-service network range before it changes the host.

ops/ansible/roles/relay-health/tasks/main.yml includes
ops/ansible/tasks/frontdoor-range-guard.yml, which refuses a host that already
routes the range ops/ci/frontdoor-networks.yaml gives the front door's
networks. Ansible runs no queued handler after a failed task unless
force_handlers is set, and the role relies on handlers to restart the
containers whose bind-mounted files it renders. So the guard runs before the
first task that changes the host or notifies a handler: a refused host keeps
no half-applied change, and the next run still renders, notifies and restarts.
Before it only input checks may run, and the sunset block, which ends the play
for a host with relay_health_enabled false. The guard also comes before the
flush_handlers task, and is skipped on a standalone host, whose compose project
(ops/compose/relay-health-standalone/) creates none of those networks.

Run: python3 -m pytest tests/test_relay_health_range_guard_order.py -v
"""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/relay-health/tasks/main.yml"
GUARD = "frontdoor-range-guard.yml"
READ_ONLY = {"assert", "fail", "debug"}


def module_of(task):
    for key in task:
        if key.startswith("ansible.builtin."):
            return key.removeprefix("ansible.builtin.")
        if key in READ_ONLY | {"include_tasks", "import_tasks", "meta", "block"}:
            return key
    return None


def is_guard(task):
    for key in ("ansible.builtin.include_tasks", "include_tasks"):
        if GUARD in str(task.get(key, "")):
            return True
    return False


def is_sunset(task):
    when = task.get("when")
    whens = when if isinstance(when, list) else [when]
    ends = any(
        str(t.get("ansible.builtin.meta", t.get("meta", ""))) == "end_host"
        for t in task.get("block", [])
    )
    return ends and any("relay_health_enabled" in str(w) for w in whens)


class RangeGuardOrder(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load(TASKS.read_text())
        idx = [i for i, t in enumerate(self.tasks) if is_guard(t)]
        self.assertEqual(len(idx), 1, f"{GUARD} is included once at top level of {TASKS}")
        self.at = idx[0]

    def test_only_input_checks_and_the_sunset_precede_the_guard(self):
        for task in self.tasks[: self.at]:
            if is_sunset(task):
                continue
            name = task.get("name", "<unnamed>")
            self.assertIn(module_of(task), READ_ONLY, f"{name!r} runs before the range guard")
            self.assertNotIn("notify", task, f"{name!r} notifies a handler before the range guard")

    def test_the_guard_precedes_flush_handlers(self):
        flush = [
            i
            for i, t in enumerate(self.tasks)
            if str(t.get("ansible.builtin.meta", t.get("meta", ""))) == "flush_handlers"
        ]
        self.assertTrue(flush, "the role flushes handlers")
        self.assertLess(self.at, flush[0])

    def test_the_guard_is_skipped_on_a_standalone_host(self):
        when = self.tasks[self.at].get("when")
        whens = when if isinstance(when, list) else [when]
        self.assertIn("not (relay_health_standalone | bool)", [str(w) for w in whens])


if __name__ == "__main__":
    unittest.main()
