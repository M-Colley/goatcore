# SPDX-License-Identifier: Apache-2.0
"""Unit tests for sync-main.py, and for the workflow file that runs it. Run: python3 -m unittest discover -s ops/postgres/change-journal/mirror -p 'test_*.py'"""
import importlib.util
import pathlib
import unittest

import yaml

spec = importlib.util.spec_from_file_location("sync_main", pathlib.Path(__file__).with_name("sync-main.py"))
sync_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_main)


class ApiArgs(unittest.TestCase):
    def test_bool_is_typed(self):
        a = sync_main.api_args("repos/o/r/git/refs/heads/b", "PATCH", {"sha": "abc", "force": True})
        self.assertIn("-F", a)
        self.assertEqual(a[a.index("-F") + 1], "force=true")
        self.assertEqual(a[a.index("-f") + 1], "sha=abc")

    def test_string_true_stays_a_string(self):
        a = sync_main.api_args("p", "POST", {"ref": "true"})
        self.assertEqual(a[-2:], ["-f", "ref=true"])

    def test_no_fields(self):
        self.assertEqual(sync_main.api_args("p"), ["gh", "api", "-X", "GET", "p"])


class SameFiles(unittest.TestCase):
    def test_equal_maps(self):
        self.assertTrue(sync_main.same_files({"a": "1", "b": "2"}, {"b": "2", "a": "1"}))

    def test_changed_content(self):
        self.assertFalse(sync_main.same_files({"a": "1"}, {"a": "9"}))

    def test_added_or_removed_path(self):
        self.assertFalse(sync_main.same_files({"a": "1"}, {"a": "1", "b": "2"}))
        self.assertFalse(sync_main.same_files({"a": "1", "b": "2"}, {"a": "1"}))


class Workflow(unittest.TestCase):
    """The mirror runs this file from its own main. GitHub starts no run, scheduled
    or manual, from a workflow file that is not valid YAML, and the sync that would
    bring the corrected file is in that workflow, so a broken file stops it for good."""

    def test_workflow_is_valid_yaml_with_its_schedule(self):
        path = pathlib.Path(__file__).parents[1] / ".github/workflows/mirror-from-goatcore.yml"
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            self.fail(f"{path.name} is not valid YAML: {e}")
        # YAML 1.1 reads the bare key `on` as the boolean True.
        self.assertTrue(doc[True]["schedule"])
        self.assertTrue(doc["jobs"]["mirror"]["steps"])


if __name__ == "__main__":
    unittest.main()
