"""The example site under group_vars/_examples is not read for environment
variables: no play reads it (`_examples` is no inventory group), so the
variables its group_vars name are no deployment's and do not belong in
.envrc.example, which documents what the repository reads."""
import importlib.util
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gen", ROOT / "ops/scripts/generate-envrc-example.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


class ExampleSite(unittest.TestCase):
    def test_files_under_an_examples_directory_are_not_listed(self):
        d = pathlib.Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        for rel in ("ops/ansible/group_vars/alpha_hosts/vars.yml",
                    "ops/ansible/group_vars/_examples/zagros_hosts/vars.yml"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text("salt: \"{{ lookup('env', 'DEMO_SALT') }}\"\n")
        subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
        old = gen.REPO
        gen.REPO = str(d)
        try:
            listed = [str(x[0] if isinstance(x, tuple) else x) for x in gen.tracked_files()]
        finally:
            gen.REPO = old
        self.assertIn("ops/ansible/group_vars/alpha_hosts/vars.yml", listed)
        self.assertEqual([p for p in listed if "_examples" in p], [])


if __name__ == "__main__":
    unittest.main()
