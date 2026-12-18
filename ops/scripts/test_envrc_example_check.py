#!/usr/bin/env python3
"""generate-envrc-example.py --check fails on a variable change, not a reader change.

The committed .envrc.example names, above each variable, the files that read
it. Another pull request adding or moving such a file must not make this
file stale everywhere: --check compares the variables and their documentation,
and passes when only the reader-file lines differ.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

GENERATOR = Path(__file__).with_name("generate-envrc-example.py").resolve()
ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def reads(var):
    """A line of Python that reads `var`, assembled so that this file's own
    text never matches the generator's pattern."""
    return "import os\nos.environ.get(" + '"' + var + '"' + ")\n"


class CheckComparesVariables(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q")
        (self.root / "ops/scripts").mkdir(parents=True)
        shutil.copy(GENERATOR, self.root / "ops/scripts/generate-envrc-example.py")
        self.write("ops/scripts/alpha.py", reads("ALPHA_VAR") + reads("SHARED_VAR"))
        self.write("ops/scripts/beta.py", reads("BETA_TOKEN"))
        self.generate()
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "base")

    def git(self, *args):
        r = subprocess.run(["git", "-C", str(self.root), *args], env=ENV,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def write(self, rel, text):
        (self.root / rel).write_text(text)
        self.git("add", "-A")

    def run_generator(self, *args):
        return subprocess.run([sys.executable,
                               str(self.root / "ops/scripts/generate-envrc-example.py"), *args],
                              cwd=self.root, env=ENV, capture_output=True, text=True)

    def generate(self):
        r = self.run_generator()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def check(self):
        return self.run_generator("--check")

    def test_unchanged_tree_passes(self):
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_new_variable_fails(self):
        self.write("ops/scripts/gamma.py", reads("GAMMA_VAR"))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("GAMMA_VAR", r.stderr)

    def test_removed_variable_fails(self):
        self.git("rm", "-q", "ops/scripts/beta.py")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BETA_TOKEN", r.stderr)

    def test_new_reader_of_a_known_variable_passes(self):
        self.write("ops/scripts/another_reader.py", reads("SHARED_VAR"))
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_moved_reader_passes(self):
        self.git("mv", "ops/scripts/alpha.py", "ops/scripts/alpha_moved.py")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # A regeneration still writes the reader file.
        self.generate()
        self.assertIn("ops/scripts/alpha_moved.py",
                      (self.root / ".envrc.example").read_text())

    def test_hand_edited_secret_mark_fails(self):
        path = self.root / ".envrc.example"
        path.write_text(path.read_text().replace('export BETA_TOKEN=""  # SECRET',
                                                 'export BETA_TOKEN=""'))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_hand_written_note_in_place_of_the_reader_line_fails(self):
        path = self.root / ".envrc.example"
        text = path.read_text()
        self.assertIn("# ops/scripts/beta.py\nexport BETA_TOKEN", text)
        path.write_text(text.replace("# ops/scripts/beta.py\nexport BETA_TOKEN",
                                     "# TODO\nexport BETA_TOKEN"))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_missing_final_newline_fails(self):
        path = self.root / ".envrc.example"
        path.write_text(path.read_text().rstrip("\n"))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_extra_final_newline_fails(self):
        path = self.root / ".envrc.example"
        path.write_text(path.read_text() + "\n")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_reader_change_in_the_last_block_passes(self):
        text = (self.root / ".envrc.example").read_text()
        last = text.rstrip("\n").split("\n\n")[-1]
        self.assertIn("export SHARED_VAR", last)
        self.write("ops/scripts/zz_last_reader.py", reads("SHARED_VAR"))
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
