#!/usr/bin/env python3
"""generate-envrc-example.py reads an assembled tree's untracked layer files.

An assembled tree holds its layers uncommitted over goatcore's HEAD. A
variable that only a layer's file reads belongs in that tree's .envrc.example;
in a plain checkout untracked files stay out, as before.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

GENERATOR = Path(__file__).with_name("generate-envrc-example.py").resolve()


def reads(var):
    """A line of Python that reads `var`, assembled so that this file's own
    text never matches the generator's pattern: the generator scans every
    file, this one included, and must not document a fixture's name."""
    return "import os\nos.environ.get(" + '"' + var + '"' + ")\n"


class AssembledTree(unittest.TestCase):
    def generate(self, assembled):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
        (root / "ops/scripts").mkdir(parents=True)
        shutil.copy(GENERATOR, root / "ops/scripts/generate-envrc-example.py")
        (root / "ops/scripts/core_tool.py").write_text(reads("CORE_ONLY_VAR"))
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "-m", "base"], check=True, env=env)
        # A layer's file: copied over the checkout, never committed there.
        (root / "ops/scripts/layer_tool.py").write_text(reads("LAYER_ONLY_VAR"))
        if assembled:
            (root / ".goat-assembled").write_text("goatcore_ref=0\noverlay_commit=0\n")
        r = subprocess.run([sys.executable, str(root / "ops/scripts/generate-envrc-example.py")],
                           cwd=root, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return (root / ".envrc.example").read_text()

    def test_assembled_tree_documents_a_layer_variable(self):
        text = self.generate(assembled=True)
        self.assertIn("CORE_ONLY_VAR", text)
        self.assertIn("LAYER_ONLY_VAR", text)

    def test_plain_checkout_leaves_untracked_files_out(self):
        text = self.generate(assembled=False)
        self.assertIn("CORE_ONLY_VAR", text)
        self.assertNotIn("LAYER_ONLY_VAR", text)


class TwoBranchesMerge(unittest.TestCase):
    """Two branches that each add a variable merge without a conflict in
    .envrc.example, and the merged file passes --check. A count in the file
    would change on both branches and conflict on that line."""

    def git(self, root, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", str(root), "-c", "user.name=t",
                               "-c", "user.email=t@t", *args],
                              env=env, capture_output=True, text=True)

    def generate_and_commit(self, root, message):
        # The generator scans tracked files only: stage the new reader first.
        self.assertEqual(self.git(root, "add", "-A").returncode, 0)
        r = subprocess.run([sys.executable, str(root / "ops/scripts/generate-envrc-example.py")],
                           cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(root, "add", "-A").returncode, 0)
        self.assertEqual(self.git(root, "commit", "-q", "-m", message).returncode, 0)

    def test_additions_on_two_branches_merge_cleanly(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(self.git(root, "init", "-q", "-b", "main").returncode, 0)
        (root / "ops/scripts").mkdir(parents=True)
        shutil.copy(GENERATOR, root / "ops/scripts/generate-envrc-example.py")
        for i in range(12):
            (root / f"ops/scripts/base_{i:02d}.py").write_text(reads(f"BASE_{i:02d}_VAR"))
        self.generate_and_commit(root, "base")

        self.assertEqual(self.git(root, "checkout", "-q", "-b", "one").returncode, 0)
        (root / "ops/scripts/aaa_tool.py").write_text(reads("AAA_FIRST_VAR"))
        self.generate_and_commit(root, "one")

        self.assertEqual(self.git(root, "checkout", "-q", "main").returncode, 0)
        # A different number of additions than branch one, so a count in the
        # file would differ on the two branches.
        (root / "ops/scripts/zzz_tool.py").write_text(reads("ZZZ_LAST_VAR"))
        (root / "ops/scripts/zzz_more.py").write_text(reads("ZZZ_MORE_VAR"))
        self.generate_and_commit(root, "two")

        r = self.git(root, "merge", "-q", "--no-edit", "one")
        self.assertEqual(r.returncode, 0, "merge conflicted:\n" + r.stdout + r.stderr)
        r = subprocess.run([sys.executable, str(root / "ops/scripts/generate-envrc-example.py"),
                            "--check"], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
