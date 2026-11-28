"""A host declared with relay_health_enabled false from its first deploy has no
/opt/relay-health yet. The disabled path installs the cloud feeders into that
directory, so it makes the directory before the first of them."""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = ROOT / "ops/ansible/roles/relay-health/tasks/main.yml"


class DisabledPath(unittest.TestCase):
    def test_the_directory_is_made_before_any_feeder_is_installed(self):
        tasks = yaml.safe_load(MAIN.read_text())
        sunset = [t for t in tasks if "sunset" in t.get("name", "") and "block" in t][0]
        self.assertIn("not (relay_health_enabled", sunset["when"])
        names = [t["name"] for t in sunset["block"]]
        made = [i for i, t in enumerate(sunset["block"])
                if (t.get("ansible.builtin.file") or {}).get("path") == "{{ relay_health_dir }}"
                and t["ansible.builtin.file"].get("state") == "directory"]
        self.assertEqual(len(made), 1, names)
        feeders = [i for i, t in enumerate(sunset["block"]) if "ansible.builtin.include_tasks" in t]
        self.assertTrue(feeders, names)
        self.assertLess(made[0], min(feeders), "the directory comes before the first feeder")


if __name__ == "__main__":
    unittest.main()
