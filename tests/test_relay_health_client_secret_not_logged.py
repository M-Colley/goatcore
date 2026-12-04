"""The relay-health role logs no task that holds its OIDC client's secret.

Every task in ops/ansible/roles/relay-health/tasks/main.yml that sets a fact or
calls a URL with the client's secret, directly or through the client config
fact built from it, carries no_log: true, so the value is not printed at any
verbosity. Run: python3 -m pytest tests/test_relay_health_client_secret_not_logged.py
"""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "ops/ansible/roles/relay-health/tasks/main.yml"
HOLDS = ("relay_health_oauth2_proxy_client_secret", "relay_health_client_config")
MODULES = ("ansible.builtin.set_fact", "set_fact", "ansible.builtin.uri", "uri")


def tasks(items):
    for task in items or []:
        yield task
        for key in ("block", "rescue", "always"):
            yield from tasks(task.get(key))


class ClientSecretNotLogged(unittest.TestCase):
    def test_every_task_holding_the_secret_has_no_log(self):
        holding = []
        for task in tasks(yaml.safe_load(TASKS.read_text())):
            module = next((m for m in MODULES if m in task), None)
            if module is None:
                continue
            body = yaml.safe_dump(task[module])
            if any(name in body for name in HOLDS):
                holding.append(task)
        self.assertTrue(holding, "no task holds the client's secret: the test reads the wrong file")
        logged = [t.get("name") for t in holding if t.get("no_log") is not True]
        self.assertEqual(logged, [], "these tasks hold the OIDC client's secret without no_log: true")


if __name__ == "__main__":
    unittest.main()
