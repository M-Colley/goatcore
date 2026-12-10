#!/usr/bin/env python3
"""The README's roles figure and its line of links come from one script.

docs/assets/goatbuilder-roles.py draws goatbuilder-roles-{light,dark}.svg and
writes, under the figure in README.md, one link per role to the file in this
repository that defines it. A role added to the figure gets its link, and every
link names a file that exists.

Run: python3 -m pytest tests/test_goatbuilder_roles_figure.py
"""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docs/assets/goatbuilder-roles.py"
spec = importlib.util.spec_from_file_location("goatbuilder_roles", SCRIPT)
roles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roles)


class RolesFigure(unittest.TestCase):
    def test_the_figures_and_the_readme_links_are_what_the_script_writes(self):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + "\nrun: python3 -I docs/assets/goatbuilder-roles.py")

    def test_every_role_links_to_a_file_that_exists(self):
        self.assertEqual(set(roles.CODE), {row[0] for row in roles.T})
        for key, target in roles.CODE.items():
            path, _, anchor = target.partition("#")
            self.assertTrue((ROOT / path).is_file(), f"{key}: {path}")
            if anchor:
                headings = [l.lstrip("#").strip() for l in (ROOT / path).read_text().splitlines() if l.startswith("#")]
                slugs = {"".join(c for c in h.lower() if c.isalnum() or c in " -").replace(" ", "-") for h in headings}
                self.assertIn(anchor, slugs, f"{key}: no heading for #{anchor} in {path}")

    def test_the_links_sit_under_the_figure_one_per_role(self):
        text = (ROOT / "README.md").read_text()
        fig = text.index("goatbuilder-roles-light.svg")
        block = text[text.index(roles.README_BEGIN):text.index(roles.README_END)]
        self.assertLess(fig, text.index(roles.README_BEGIN))
        self.assertEqual(block.count("<a href="), len(roles.T))
        for row in roles.T:
            self.assertIn(f'>{roles.role_name(row[1])}</a>', block)


if __name__ == "__main__":
    unittest.main()
