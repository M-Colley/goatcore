# SPDX-License-Identifier: Apache-2.0
"""The simple-bn role's conditionals are boolean.

ansible-core 2.19 and later refuse a conditional whose result is a string, which is what
`regex_search` returns. A test (`is match`, `is search`) is boolean. The role's FIPS tasks
(tasks/fips.yml) run only on a host with the OpenSSL FIPS provider, so a string-valued
conditional there fails only on such a host; this test catches it in the unit job.
"""
import glob
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TASKS = os.path.join(HERE, "..", "..", "ansible", "roles", "simple-bn", "tasks")


class RoleConditionals(unittest.TestCase):
    def test_no_regex_search_in_the_role_tasks(self):
        files = sorted(glob.glob(os.path.join(TASKS, "*.yml")))
        self.assertTrue(files, TASKS)
        found = []
        for path in files:
            with open(path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    if "regex_search" in line and not line.lstrip().startswith("#"):
                        found.append("%s:%d: %s" % (os.path.basename(path), n, line.strip()))
        self.assertEqual(found, [], "use `is match(...)` or `is search(...)`, which are boolean")


if __name__ == "__main__":
    unittest.main()
