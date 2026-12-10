#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for check-admin-stores-readers.py, on small fixture trees (no git)."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import tempfile
import textwrap
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("readers", HERE / "check-admin-stores-readers.py")
readers = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(readers)


def tree(files: dict[str, str]) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="asr-"))
    for path, text in files.items():
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))
    return root


def registry(*entries: str) -> str:
    return "files:\n" + "".join(entries)


def entry(path: str, cls: str, why: str = "a reason", key: str = "path") -> str:
    return f"  - {key}: {path}\n    class: {cls}\n    why: {why}\n"


REG = readers.REGISTRY


class Check(unittest.TestCase):
    def problems(self, files: dict[str, str], flag_true: bool = False) -> list[str]:
        return readers.check(tree(files), flag_true=flag_true)

    def test_listed_pending_reader_passes_while_the_flag_is_false_everywhere(self):
        self.assertEqual(self.problems({
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        }), [])

    def test_an_unlisted_file_naming_an_old_database_is_refused(self):
        p = self.problems({
            "roles/a/defaults/main.yml": "a_db_name: id_console_orgs\n",
            REG: registry(),
        })
        self.assertEqual(len(p), 1)
        self.assertIn("roles/a/defaults/main.yml", p[0])
        self.assertIn("not listed", p[0])

    def test_the_refusal_gives_the_exact_entry_to_add(self):
        p = self.problems({
            "crates/x/tests/fixture.rs": "let db = \"portal_registry\";\n",
            "roles/a/defaults/main.yml": "a_db_name: id_console_orgs\n",
            REG: registry(),
        })
        self.assertEqual(len(p), 2)
        test_entry = [x for x in p if "crates/x/tests/fixture.rs" in x][0]
        self.assertIn("  - path: crates/x/tests/fixture.rs\n    class: old-layout\n    why: <", test_entry)
        role_entry = [x for x in p if "roles/a/defaults/main.yml" in x][0]
        self.assertIn("  - path: roles/a/defaults/main.yml\n    class: pending\n    why: <", role_entry)
        for x in p:
            self.assertIn("ops/ci/check-admin-stores-readers.py", x)

    def test_a_longer_word_containing_a_name_is_not_a_mention(self):
        self.assertEqual(self.problems({
            "a.md": "portal_registry_owner and xid_console_onboard\n",
            REG: registry(),
        }), [])

    def test_an_entry_whose_file_no_longer_names_them_is_refused(self):
        p = self.problems({
            "roles/a/defaults/main.yml": "a_db_name: goat_admin\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        })
        self.assertEqual(len(p), 1)
        self.assertIn("no longer names", p[0])

    def test_an_entry_for_a_missing_file_is_refused(self):
        p = self.problems({REG: registry(entry("gone.yml", "pending"))})
        self.assertEqual(len(p), 1)
        self.assertIn("gone.yml", p[0])

    def test_a_glob_entry_covers_a_directory(self):
        self.assertEqual(self.problems({
            "h/x.py": "db = 'portal_registry'\n",
            "h/sub/y.sh": "psql -d id_console_onboard\n",
            REG: registry(entry("h/**", "pending", key="glob")),
        }), [])

    def test_follows_flag_needs_the_flag_named_in_the_file(self):
        p = self.problems({
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            REG: registry(entry("roles/a/defaults/main.yml", "follows-flag")),
        })
        self.assertEqual(len(p), 1)
        self.assertIn("admin_stores_shared_database", p[0])
        self.assertEqual(self.problems({
            "roles/a/defaults/main.yml":
                "a_db_name: \"{{ 'goat_admin' if admin_stores_shared_database | bool else 'portal_registry' }}\"\n",
            REG: registry(entry("roles/a/defaults/main.yml", "follows-flag")),
        }), [])

    def test_an_unknown_class_or_a_missing_reason_is_refused(self):
        p = self.problems({
            "a.yml": "portal_registry\n",
            REG: "files:\n  - path: a.yml\n    class: later\n    why: x\n",
        })
        self.assertTrue(any("class" in x for x in p), p)
        p = self.problems({
            "a.yml": "portal_registry\n",
            REG: "files:\n  - path: a.yml\n    class: old-layout\n",
        })
        self.assertTrue(any("why" in x for x in p), p)

    def test_the_placeholder_reason_is_refused(self):
        p = self.problems({
            "a.yml": "portal_registry\n",
            REG: registry(entry("a.yml", "pending", why="<what the file does with the old database>")),
        })
        self.assertEqual(len(p), 1)
        self.assertIn("why", p[0])

    def test_a_file_matched_by_two_entries_is_refused(self):
        p = self.problems({
            "h/x.py": "portal_registry\n",
            REG: registry(entry("h/x.py", "pending"), entry("h/**", "pending", key="glob")),
        })
        self.assertTrue(any("two entries" in x for x in p), p)

    def test_the_flag_true_outside_tests_with_a_pending_reader_is_refused(self):
        files = {
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            "roles/b/defaults/main.yml": "admin_stores_shared_database: true\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        }
        p = self.problems(files)
        self.assertEqual(len(p), 1)
        self.assertIn("roles/b/defaults/main.yml", p[0])
        self.assertIn("roles/a/defaults/main.yml", p[0])

    def test_the_flag_true_under_tests_does_not_count(self):
        self.assertEqual(self.problems({
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            "roles/b/tests/playbook.yml": "admin_stores_shared_database: true\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        }), [])

    def test_the_flag_false_or_templated_does_not_count(self):
        self.assertEqual(self.problems({
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            "roles/b/defaults/main.yml": "admin_stores_shared_database: false\n",
            "roles/c/defaults/main.yml": "x: \"{{ admin_stores_shared_database | bool }}\"\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        }), [])

    def test_flag_true_from_the_command_line_refuses_pending(self):
        p = self.problems({
            "roles/a/defaults/main.yml": "a_db_name: portal_registry\n",
            REG: registry(entry("roles/a/defaults/main.yml", "pending")),
        }, flag_true=True)
        self.assertEqual(len(p), 1)
        self.assertIn("pending", p[0])

    def test_the_flag_true_with_no_pending_reader_passes(self):
        self.assertEqual(self.problems({
            "roles/a/defaults/main.yml":
                "a: \"{{ 'goat_admin' if admin_stores_shared_database | bool else 'portal_registry' }}\"\n",
            "roles/b/defaults/main.yml": "admin_stores_shared_database: true\n",
            REG: registry(entry("roles/a/defaults/main.yml", "follows-flag")),
        }), [])

    def test_the_migration_tool_and_the_check_itself_are_not_read(self):
        self.assertEqual(self.problems({
            "ops/postgres/admin-stores-merge/merge.sh": "portal_registry\n",
            "docs/adr/1296-admin-stores-share-one-database-one-schema-each.md": "portal_registry\n",
            REG: registry(),
        }), [])


class ThisRepository(unittest.TestCase):
    def test_this_repository_passes(self):
        root = HERE.parents[1]
        self.assertEqual(readers.check(root), [])


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    unittest.main()
