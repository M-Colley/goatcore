"""Each job input list in ops/ci names itself, so a change to a list runs its job.

ci.yml's changes job starts a path-selected job on a pull request only when a
changed file matches the job's list. A list that does not match its own path
lets a change to it, such as a new line for a file the job reads, merge
without the job having run on it. Each list is read with the rule ci.yml
applies to it: a bash case pattern per line (`*` matches `/` too), a GitHub
`paths` glob per line, or, for the Go list, a path or a directory prefix.
"""

import fnmatch
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CASE_PATTERNS = {"federation", "peering", "firewall"}
GITHUB_GLOBS = {"python", "bats", "rust"}
PATH_PREFIXES = {"go"}


def lines(path):
    return [l.strip() for l in path.read_text().splitlines() if l.strip() and not l.startswith("#")]


def glob_rx(pattern):
    rx = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.compile(rx + r"\Z")


def names(kind, pattern, path):
    if kind in CASE_PATTERNS:
        return fnmatch.fnmatchcase(path, pattern)
    if kind in GITHUB_GLOBS:
        return bool(glob_rx(pattern).match(path))
    return path == pattern or path.startswith(pattern.rstrip("/") + "/")


class JobInputListsNameThemselves(unittest.TestCase):
    def test_each_list_matches_its_own_path(self):
        lists = sorted((ROOT / "ops/ci").glob("*-job-inputs.txt"))
        self.assertTrue(lists)
        for path in lists:
            kind = path.name[: -len("-job-inputs.txt")]
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(rel):
                self.assertIn(kind, CASE_PATTERNS | GITHUB_GLOBS | PATH_PREFIXES,
                              f"{rel}: a new list; name how ci.yml reads it in this test")
                self.assertTrue(any(names(kind, p, rel) for p in lines(path)),
                                f"{rel} names no line that matches itself: add `{rel}`")

    def test_the_rules_read_as_ci_yml_reads_them(self):
        self.assertTrue(names("peering", "ops/ci/peering*", "ops/ci/peering-job-inputs.txt"))
        self.assertTrue(names("python", "ops/ci/**", "ops/ci/python-job-inputs.txt"))
        self.assertFalse(names("rust", "ops/*", "ops/ci/rust-job-inputs.txt"))
        self.assertTrue(names("go", "ops/ci", "ops/ci/go-job-inputs.txt"))
        self.assertFalse(names("go", "ops/c", "ops/ci/go-job-inputs.txt"))


if __name__ == "__main__":
    unittest.main()
