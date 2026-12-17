#!/usr/bin/env python3
"""Turning the advisory watcher off unloads its alert rules.

The disable path of ops/ansible/roles/advisory-watch deletes the metric file
and advisory-watch.rules.yml. Prometheus keeps a deleted rules file loaded
until its next reload, and with the metric gone the rule
absent(goat_advisory_watch_last_success_seconds) turns true: the critical
AdvisoryWatchNotReporting would page within the hour for a watcher switched
off on purpose. Every task that writes or deletes the rules file notifies
'reload prometheus rules', and that handler runs whether or not the watcher
is enabled (ADR 1340 decision 4)."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/advisory-watch"
TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
HANDLERS = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
RELOAD = "reload prometheus rules"
RULES_FILE = "advisory-watch.rules.yml"


def leaves(tasks):
    for t in tasks or []:
        if "block" in t:
            yield from leaves(t["block"])
        else:
            yield t


def notifies(task):
    n = task.get("notify")
    return [n] if isinstance(n, str) else (n or [])


def touches_rules_file(task):
    body = {k: v for k, v in task.items() if k not in ("name", "notify", "when")}
    return RULES_FILE in yaml.safe_dump(body)


class AdvisoryWatchDisableReloadsRules(unittest.TestCase):
    def test_every_task_on_the_rules_file_notifies_the_reload(self):
        tasks = [t for t in leaves(TASKS) if touches_rules_file(t)]
        names = [t.get("name") for t in tasks]
        self.assertTrue(
            any(t.get("ansible.builtin.file", {}).get("state") == "absent" for t in tasks),
            f"no task deletes {RULES_FILE}: {names}",
        )
        for t in tasks:
            self.assertIn(RELOAD, notifies(t), f"{t.get('name')!r} changes {RULES_FILE} without a reload")

    def test_the_reload_runs_when_the_watcher_is_disabled(self):
        handler = next(h for h in HANDLERS if h.get("name") == RELOAD)
        self.assertNotIn("when", handler, "a when: on the reload would skip it on the disable path")


if __name__ == "__main__":
    unittest.main()
