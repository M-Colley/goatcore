"""A frozen copy of another tree, unpacked under <dir>/frozen/, is not read for
environment variables: with it counted, .envrc.example differed between a
checkout that had unpacked the copy and one that had not."""
import importlib.util
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gen", ROOT / "ops/scripts/generate-envrc-example.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


class FrozenCopy(unittest.TestCase):
    def test_files_under_a_frozen_directory_are_not_listed(self):
        d = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        for rel in ("ops/tool/main.py", "ops/record/frozen/tree/ops/tool/main.py"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text('import os\nos.environ["DEMO_ONLY_HERE"]\n')
        subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
        old = gen.REPO
        gen.REPO = str(d)
        try:
            listed = [str(x[0] if isinstance(x, tuple) else x) for x in gen.tracked_files()]
        finally:
            gen.REPO = old
        self.assertTrue(any(p.endswith("ops/tool/main.py") and "frozen" not in p for p in listed), listed)
        self.assertEqual([p for p in listed if "frozen" in p], [])


if __name__ == "__main__":
    unittest.main()
