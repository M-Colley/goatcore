""".envrc.example can be sourced: every line that is not a comment is an
`export NAME=""` assignment, and sourcing the file in an empty directory leaves
the directory as it was.

A per-goatnet family is written as a template, `<ENV>_PG_PASS`. As a shell
line, `export <ENV>_PG_PASS=""` reads a file named ENV and creates one named
`_PG_PASS=`, so the generator writes the template as a comment."""
import importlib.util
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gen", ROOT / "ops/scripts/generate-envrc-example.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

ASSIGNMENT = re.compile(r'export [A-Za-z_][A-Za-z0-9_]*=""(  # SECRET)?')


def render_for(files):
    """Render .envrc.example for a scratch repository holding `files`."""
    with tempfile.TemporaryDirectory() as tmp:
        d = pathlib.Path(tmp)
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
        old = gen.REPO
        gen.REPO = str(d)
        try:
            return gen.render(gen.scan())
        finally:
            gen.REPO = old


class ValidShell(unittest.TestCase):
    def setUp(self):
        # Two goatnets (alpha, beta) read the same suffix, so PG_PASS is a
        # family; DEMO_SETTING is read once, so it is a singleton.
        self.body = render_for({
            "ops/ansible/group_vars/alpha_hosts/vars.yml":
                "pg: \"{{ lookup('env', 'ALPHA_PG_PASS') }}\"\n",
            "ops/ansible/group_vars/beta_hosts/vars.yml":
                "pg: \"{{ lookup('env', 'BETA_PG_PASS') }}\"\n"
                "x: \"{{ lookup('env', 'DEMO_SETTING') }}\"\n",
        })

    def test_the_family_is_listed_as_a_template(self):
        self.assertIn("<ENV>_PG_PASS", self.body)
        self.assertIn('export DEMO_SETTING=""', self.body)

    def test_every_line_that_is_not_a_comment_is_an_assignment(self):
        bad = [line for line in self.body.splitlines()
               if line.strip() and not line.startswith("#")
               and not ASSIGNMENT.fullmatch(line)]
        self.assertEqual(bad, [])

    def test_sourcing_the_file_creates_and_reads_no_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = pathlib.Path(tmp.name)
        example = d / "envrc.example"
        example.write_text(self.body)
        r = subprocess.run(["bash", "-c", 'set -e; . ./envrc.example; echo "[$DEMO_SETTING]"'],
                           cwd=d, capture_output=True, text=True,
                           env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "[]\n")
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["envrc.example"])


if __name__ == "__main__":
    unittest.main()
