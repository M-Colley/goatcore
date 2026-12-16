"""codeql.yml analyzes a language when its inputs change; the input lists name what each language reads.

ops/ci/codeql-language-inputs.py holds the lists. These tests check them
against the tree: every tracked file of a kind each extractor stores (Python
and Python-shebang scripts, JavaScript/TypeScript, YAML, workflows, Rust,
Go) is an input of its language, test directories stay out of the languages
read as source as the CodeQL configuration leaves them out, and the files that
change every language's selection exist and are the ones the workflow runs.
"""

import importlib.util
import os
import posixpath
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/codeql-language-inputs.py"
WORKFLOW = ROOT / ".github/workflows/codeql.yml"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


M = load("codeql_language_inputs", SCRIPT)


def tracked(*patterns):
    out = subprocess.run(["git", "ls-files", "--", *patterns], cwd=ROOT,
                         check=True, capture_output=True, text=True).stdout
    return out.splitlines()


def first_line(rel):
    try:
        with open(ROOT / rel, "rb") as f:
            return f.readline().rstrip(b"\n")
    except OSError:
        return b""


class CodeqlLanguageInputs(unittest.TestCase):
    def test_self_test(self):
        r = subprocess.run(["python3", str(SCRIPT), "--self-test"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def assert_inputs(self, language, paths):
        missed = [p for p in paths if not M.TEST_DIR.search(p) and not M.is_input(language, p, first_line)]
        self.assertEqual(missed, [], f"{language} does not list these files it reads")

    def test_python_files_and_shebang_scripts(self):
        self.assert_inputs("python", tracked("*.py"))
        scripts = [p for p in tracked("ops/*") if "." not in p.rsplit("/", 1)[-1]
                   and M.PY_SHEBANG.match(first_line(p))]
        self.assertTrue(scripts, "the tree holds Python scripts named without .py")
        self.assert_inputs("python", scripts)

    def test_javascript_and_yaml(self):
        self.assert_inputs("javascript-typescript", tracked("*.js", "*.mjs", "*.ts", "*.tsx", "*.html"))
        yaml = tracked("*.yml", "*.yaml")
        self.assert_inputs("javascript-typescript", yaml)
        self.assert_inputs("python", yaml)

    def test_actions_rust_go(self):
        self.assert_inputs("actions", tracked(".github/workflows/*", ".github/actions/*"))
        self.assert_inputs("rust", tracked("*.rs", "*Cargo.toml", "*Cargo.lock"))
        self.assert_inputs("go", tracked("*.go", "*go.mod", "*go.sum", "*.html"))

    def test_test_directories_stay_out_of_source_languages(self):
        for lang in ("python", "javascript-typescript"):
            self.assertFalse(M.is_input(lang, "tests/test_x.py"))
            self.assertFalse(M.is_input(lang, "ops/a/__tests__/b.js"))
            self.assertFalse(M.is_input(lang, "ops/a/testdata/c.yml"))

    def test_shared_files_exist_and_the_workflow_runs_the_script(self):
        for s in M.SHARED:
            self.assertTrue((ROOT / s).exists(), s)
        text = WORKFLOW.read_text()
        self.assertIn("ops/ci/codeql-language-inputs.py select --event", text)
        self.assertIn("ops/ci/codeql-language-inputs.py --self-test", text)


    def test_a_moved_file_selects_the_language_it_left(self):
        """A Python file moved under tests/ (not a Python input) still selects
        Python: the diff lists its old path too."""
        with tempfile.TemporaryDirectory() as t:
            def g(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                               cwd=t, check=True, capture_output=True)
            os.makedirs(f"{t}/ops")
            with open(f"{t}/ops/x.py", "w") as f:
                f.write("".join(f"v{i} = {i}\n" for i in range(40)))
            g("init", "-q")
            g("add", "-A")
            g("commit", "-q", "--no-gpg-sign", "-m", "base")
            os.makedirs(f"{t}/ops/tests")
            g("mv", "ops/x.py", "ops/tests/x.py")
            g("commit", "-q", "--no-gpg-sign", "-m", "move")
            env = {k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"}
            r = subprocess.run(["python3", str(SCRIPT), "select", "--event", "pull_request"],
                               cwd=t, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('languages=["python"]', r.stdout)


    def test_every_embedded_file_is_a_go_input(self):
        """Each file a //go:embed line of the tree names selects Go."""
        r = subprocess.run(["git", "grep", "-z", "-e", "^[[:space:]]*//go:embed", "--", "*.go"],
                           cwd=ROOT, capture_output=True, text=True, check=True)
        lines = [tuple(rec.split("\0", 1)) for rec in r.stdout.split("\n") if "\0" in rec]
        self.assertTrue(lines, "the tree has //go:embed lines")
        emb = M.embedded_by(M.embed_patterns(lines))
        named = [p for p in tracked("*.sql", "*.json", "*.sh", "*.html")
                 if any(p.startswith(posixpath.dirname(g) + "/") for g, _ in lines) and emb(p)]
        self.assertTrue(named, "the embeds name tracked files")
        for p in named:
            self.assertIn("go", M.select([p], first_line, emb)[0], p)

    def test_a_name_git_would_quote_is_read_as_it_is(self):
        with tempfile.TemporaryDirectory() as t:
            def g(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                               cwd=t, check=True, capture_output=True)
            g("init", "-q")
            with open(f"{t}/README", "w") as f:
                f.write("x\n")
            g("add", "-A")
            g("commit", "-q", "--no-gpg-sign", "-m", "base")
            os.makedirs(f"{t}/ops")
            with open(f"{t}/ops/caf\u00e9.py", "w") as f:
                f.write("x = 1\n")
            g("add", "-A")
            g("commit", "-q", "--no-gpg-sign", "-m", "change")
            env = {k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"}
            r = subprocess.run(["python3", str(SCRIPT), "select", "--event", "pull_request"],
                               cwd=t, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('languages=["python"]', r.stdout)


if __name__ == "__main__":
    unittest.main()
