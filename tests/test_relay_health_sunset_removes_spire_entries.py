"""The relay-health sunset path removes the SPIRE entries the enabled path made.

The enabled path registers an entry for the ingest's spiffe-helper and one for
the gate's, and removes each when its switch is off. Both of those tasks come
after the sunset's end_host, so the sunset removes every entry the role
registers itself, where the host's SPIRE server answers, before it ends the host.

Run: python3 tests/test_relay_health_sunset_removes_spire_entries.py
"""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = ROOT / "ops/ansible/roles/relay-health/tasks/main.yml"
ENTRY = "{{ role_path }}/../spire/tasks/entry.yml"


def entry_includes(tasks):
    return [t for t in tasks if t.get("ansible.builtin.include_tasks") == ENTRY]


class SunsetRemovesSpireEntries(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load(MAIN.read_text())
        self.sunset = [t for t in self.tasks if "sunset" in t.get("name", "") and "block" in t][0]["block"]

    def test_every_entry_the_role_registers_is_removed_by_the_sunset(self):
        registered = {t["vars"]["spire_entry_spiffe_id"] for t in entry_includes(self.tasks)}
        self.assertEqual(registered, {"relay-metrics-ingest", "oauth2-proxy-relay-health"})
        removed = {t["vars"]["spire_entry_spiffe_id"] for t in entry_includes(self.sunset)
                   if t["vars"].get("spire_entry_state") == "absent"}
        self.assertEqual(removed, registered)

    def test_the_removals_follow_the_server_check_and_precede_end_host(self):
        names = [t["name"] for t in self.sunset]
        end = [i for i, t in enumerate(self.sunset) if t.get("ansible.builtin.meta") == "end_host"]
        self.assertEqual(len(end), 1, names)
        check = [i for i, t in enumerate(self.sunset)
                 if "healthcheck" in ((t.get("ansible.builtin.command") or {}).get("argv") or [])]
        self.assertEqual(len(check), 1, names)
        reg = self.sunset[check[0]]["register"]
        self.assertIs(self.sunset[check[0]].get("failed_when"), False, "no SPIRE server is not a failure")
        for i, t in enumerate(self.sunset):
            if t in entry_includes(self.sunset):
                self.assertLess(check[0], i)
                self.assertLess(i, end[0])
                self.assertEqual(t["when"], "%s.rc == 0" % reg)


if __name__ == "__main__":
    unittest.main()
