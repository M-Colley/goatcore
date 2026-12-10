#!/usr/bin/env python3
"""goat-zenoh's play ends only once the restarted router answers.

The config tasks only notify 'Restart zenoh router' (docker compose up -d
--force-recreate), a handler that runs at the end of the play, after the
role's own 'Wait for zenoh REST endpoint' task has already passed against the
old router. The play then ended with a freshly recreated router still spawning
its storages (45-60 s at a joining site) and the next phase's probe of
/@/local/router timed out.

A handler 'Wait for zenoh router after restart', defined right after the
restart and listening to the same notification, polls as the task wait does.
The role never flushes handlers: a flush would also run rollback-ledger's
promote handler before the role's later tasks (ADR 1060)."""
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-zenoh"
TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
HANDLERS = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
RESTART = "Restart zenoh router"
AFTER = "Wait for zenoh router after restart"
TASK_WAIT = "Wait for zenoh REST endpoint"


def is_flush(task):
    return task.get("ansible.builtin.meta", task.get("meta")) == "flush_handlers"


class GoatZenohWaitsAfterItsRestart(unittest.TestCase):
    def setUp(self):
        self.names = [h.get("name") for h in HANDLERS]

    def test_the_restart_is_followed_by_the_wait_handler(self):
        self.assertIn(RESTART, self.names)
        self.assertIn(AFTER, self.names, "no handler waits for the restarted router")
        self.assertEqual(self.names.index(AFTER), self.names.index(RESTART) + 1)
        after = HANDLERS[self.names.index(AFTER)]
        listen = after.get("listen")
        self.assertIn(RESTART, [listen] if isinstance(listen, str) else (listen or []))

    def test_the_wait_handler_polls_as_the_task_wait_does(self):
        after = HANDLERS[self.names.index(AFTER)]
        task = next(t for t in TASKS if isinstance(t, dict) and t.get("name") == TASK_WAIT)
        for key in ("url", "status_code", "timeout"):
            self.assertEqual(after["ansible.builtin.uri"][key], task["ansible.builtin.uri"][key], key)
        self.assertEqual(after["retries"], task["retries"])
        self.assertEqual(after["delay"], task["delay"])

    def test_the_role_never_flushes_handlers(self):
        flushes = [t.get("name") for t in TASKS if isinstance(t, dict) and is_flush(t)]
        self.assertEqual(flushes, [], "a flush would promote the rollback-ledger row early")


class PlayEndOrderWithALedgerDependency(unittest.TestCase):
    """The ordering the role relies on, shown with real ansible-playbook: a
    ledger-style dependency handler notified early still runs only after the
    role's last task, and the wait runs right after the restart."""

    def test_order(self):
        files = {
            "roles/ledger/tasks/main.yml": """\
                - ansible.builtin.command: "true"
                  changed_when: true
                  notify: ledger promote
                """,
            "roles/ledger/handlers/main.yml": """\
                - name: ledger | promote
                  ansible.builtin.debug: {msg: PROMOTE}
                  listen: ledger promote
                """,
            "roles/app/meta/main.yml": "dependencies: [ledger]\n",
            "roles/app/tasks/main.yml": """\
                - ansible.builtin.command: "true"
                  changed_when: true
                  notify: Restart app
                - ansible.builtin.debug: {msg: LAST-TASK}
                """,
            "roles/app/handlers/main.yml": """\
                - name: Restart app
                  ansible.builtin.debug: {msg: RESTART}
                - name: Wait for app after restart
                  ansible.builtin.debug: {msg: WAIT}
                  listen: Restart app
                """,
            "play.yml": """\
                - hosts: localhost
                  gather_facts: false
                  connection: local
                  roles: [app]
                """,
        }
        with tempfile.TemporaryDirectory() as d:
            for rel, body in files.items():
                p = Path(d) / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(textwrap.dedent(body))
            out = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", "play.yml"],
                cwd=d, capture_output=True, text=True, check=True,
            ).stdout
        pos = {m: out.index(f'"msg": "{m}"') for m in ("LAST-TASK", "PROMOTE", "RESTART", "WAIT")}
        self.assertLess(pos["LAST-TASK"], pos["PROMOTE"], out)
        self.assertLess(pos["RESTART"], pos["WAIT"], out)


if __name__ == "__main__":
    unittest.main()
