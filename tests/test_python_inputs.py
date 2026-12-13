"""ci.yml's python-tests-shards inputs, derived by ops/ci/python-inputs.py, name every file it reads.

The derivation is ops/ci/goatbuilder-pr-inputs.py's walk with the rules of
ops/ci/python-inputs.py, applied to the jobs in its JOBS (`python-tests-shards`).
These tests check its output against scans made here with `ast`,
independently of it: every module the jobs' pytest commands collect, every
tracked file a collected module names by a literal or a join of literals,
and every repository module it imports. Every printed path must exist or be
a configuration path the derivation lists whether present or not, and some
file must name it (--why). Fixture trees check each rule, and each table.
"""

import ast
import importlib.util
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/python-inputs.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CP = load("changed_paths", ROOT / "ops/ci/changed-paths.py")


def write_tree(r: Path, files: dict) -> None:
    for rel, text in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text)


def collection(files: set, jobs) -> tuple[list, list]:
    """The test modules the jobs run, read from the workflow here: the
    shards' --collect-only command (directories and files, --ignore), the
    mint step's file and the far-end step's files."""
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    runs = "\n".join(s.get("run", "") for j in jobs for s in wf["jobs"][j]["steps"])
    runs = runs.replace("\\\n", " ")
    modules, roots = set(), []
    for line in runs.splitlines():
        if "-m pytest" not in line or "xargs" in line:
            continue
        args = shlex.split(line.split("-m pytest", 1)[1].split("2>&1")[0].split(">")[0])
        ignored = {a.split("=", 1)[1] for a in args if a.startswith("--ignore=")}
        skip_next = False
        for a in args:
            if skip_next:
                skip_next = False
                continue
            if a in ("-n", "-p"):
                skip_next = True
                continue
            if a.startswith("-"):
                continue
            if a in files:
                modules.add(a)
                continue
            roots.append(a)
            for f in files:
                if not f.startswith(a + "/") or f in ignored:
                    continue
                name = posixpath.basename(f)
                rel = f[len(a) + 1:].split("/")[:-1]
                if any(s.startswith(".") or s in ("build", "dist", "node_modules", "venv") for s in rel):
                    continue
                if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
                    modules.add(f)
    return sorted(modules), roots


def literals(tree: ast.AST) -> set:
    """String constants, and the paths joins of constants build: `a / "b" / "c"`
    and `os.path.join(a, "b", "c")`."""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.add(n.value)
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div):
            parts, x = [], n
            while isinstance(x, ast.BinOp) and isinstance(x.op, ast.Div):
                if isinstance(x.right, ast.Constant) and isinstance(x.right.value, str):
                    parts.insert(0, x.right.value)
                else:
                    parts = []
                x = x.left
            if parts:
                out.add("/".join(parts))
        elif isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "join":
            parts = [a.value for a in n.args[1:] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if parts and len(parts) == len(n.args) - 1:
                out.add("/".join(parts))
    return out


class PythonInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load("python_inputs_repo", SCRIPT)
        cls.why = {}
        cls.out = cls.mod.derive(ROOT, cls.why)
        cls.files = set(subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split())
        cls.modules, cls.roots = collection(cls.files, cls.mod.JOBS)

    def starts(self, p):
        return bool(CP.matches([p], self.out))

    def starts_without_this_file(self, p):
        """p starts the class through a path some file other than this test names:
        this file is collected too, and a path it names is an input by that alone."""
        me = "tests/test_python_inputs.py"
        return any(self.why.get(q, set()) - {me} for q in self.out if CP.matches([p], [q]))

    def test_the_known_inputs_are_derived(self):
        for p in (
            ".github/workflows/ci.yml",                       # the jobs' own definition
            ".github/actions/apt-failover/action.yml",        # a local action a step uses
            "ops/ci/pytest-shard.py",                         # the shards' split
            "ops/ci/ansible-collections.sh", "ops/ci/install-yq.sh",   # deps
            "tests/test_mint_ca_postquantum.py",              # its own step
            "tests/test_vm_tap_farend.py",                    # the far-end step (shard 2)
            "tests/test_a_new_test.py", "ops/ci/sub/test_new.py",      # a new test file is collected
            "ops/goatbuilder/new_test.py",
            "pytest.ini", "pyproject.toml", "conftest.py", "tests/conftest.py",  # absent: pytest reads them
            "ops/consistency/python/sitecustomize.py",        # absent: imported from PYTHONPATH
            "ops/consistency/python/goat_consistency/__init__.py",
            "ops/ci/changed-paths.py",                        # loaded by path in tests
            "ops/ci/goatbuilder-pr-inputs.py",                # loaded by name beside rust-inputs.py
            "ops/ansible/roles/goat-get/tasks/main.yml",      # plays the tests run
            ".shellcheckrc", ".yamllint.yml",                 # tools the tests run
        ):
            self.assertTrue(self.starts_without_this_file(p), p)
        # By the rule, not by this file naming the path:
        self.assertIn("ops/ci/rust-inputs.py", self.why.get("goat-relay/src/routing.rs", ()))  # a derivation's reads
        self.assertIn(".github/workflows/ory-consent-image.yml", self.why.get("ops/ory-consent/**", ()))  # decider steps
        self.assertTrue(any(b.startswith("ops/ansible/roles/")                                 # plays under ops/ansible
                            for b in self.why.get("ops/permissions/release-sets.yaml", ())))
        for p in (
            "docs/measurements/new-run/data.tsv",             # no test reads it
            "ops/chaos/trashgoat/scenarios/new.json",
        ):
            self.assertFalse(self.starts(p), p)
        # rust-inputs.py opens every docs/**/*.md to test its HOLDING pattern;
        # only those holding it, or named by some reached file, are inputs.
        # (Built from its parts: a directory this file named would be an input whole.)
        design = sorted(f for f in self.files if f.split("/")[:2] == ["docs", "design"] and f.endswith(".md"))
        self.assertLess(sum(map(self.starts, design)), len(design) // 2)
        self.assertNotIn("**", self.out)
        self.assertNotIn("ops/**", self.out)
        self.assertNotIn("docs/**", self.out)

    def test_every_collected_module_is_an_input(self):
        self.assertGreater(len(self.modules), 450)
        self.assertEqual([m for m in self.modules if not self.starts(m)], [])
        for r in self.roots:  # a new test file anywhere under a collected directory
            self.assertTrue(self.starts(f"{r}/zz/test_zz.py"), r)

    def test_every_file_a_collected_module_names_is_an_input(self):
        not_run = load("python_inputs_not_run", SCRIPT).NOT_RUN
        missed, named = [], set()
        for f in self.modules:
            tree = ast.parse((ROOT / f).read_text())
            for s in literals(tree):
                for cand in (s, posixpath.normpath(posixpath.join(posixpath.dirname(f), s))):
                    if cand in self.files and "/" in cand and (cand, f) not in not_run:
                        named.add(cand)
                        if not self.starts(cand):
                            missed.append(f"{f}: {cand}")
        self.assertGreater(len(named), 500)
        self.assertEqual(sorted(set(missed)), [])

    def test_every_module_a_collected_module_imports_is_an_input(self):
        dirs = {"ops/consistency/python"} | {posixpath.dirname(m) for m in self.modules}
        missed, found = [], 0
        for f in self.modules:
            for n in ast.walk(ast.parse((ROOT / f).read_text())):
                names = []
                if isinstance(n, ast.Import):
                    names = [a.name for a in n.names]
                elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                    names = [n.module]
                for name in names:
                    top = name.split(".")[0]
                    for d in dirs:
                        for cand in (f"{d}/{top}.py", f"{d}/{top}/__init__.py"):
                            if cand in self.files:
                                found += 1
                                if not self.starts(cand):
                                    missed.append(f"{f}: {cand}")
        self.assertGreater(found, 20)
        self.assertEqual(sorted(set(missed)), [])

    def test_every_printed_path_exists_or_is_configuration_and_is_named(self):
        pi, why, out = self.mod, self.why, self.out
        config = set(pi.PYTEST_CONFIG) | {c for cs in pi.TOOL_CONFIG.values() for c in cs}
        for p in out:
            self.assertTrue(why.get(p), p)
            if "*" in p:
                rx = CP.glob_rx(p)
                collects = posixpath.basename(p) in pi.PYTEST_FILES + pi.PYTEST_DIR_FILES
                self.assertTrue(collects or any(rx.match(f) for f in self.files), p)
            elif p not in self.files:
                base = posixpath.basename(p.rstrip("*").rstrip("/"))
                self.assertTrue(p in config or base in pi.PYTEST_DIR_FILES or base == "sitecustomize.py"
                                or base == "setup_suite.bash", p)

    def test_the_tables_name_real_sites(self):
        pi = load("python_inputs_tables", SCRIPT)
        for table in (pi.NOT_RUN, pi.READ_ONLY):
            for (path, by), why in table.items():
                self.assertIn(by, self.files, by)
                text = (ROOT / by).read_text()
                self.assertTrue(path == "**" and ("ls-files" in text or "grep" in text)
                                or path.split("*")[0].rstrip("/").split("/")[-1] in text, (path, by))
                self.assertTrue(why.strip(), (path, by))
        for (path, by), (pattern, why) in pi.HOLDING.items():
            self.assertIn(by, self.files, by)
            re.compile(pattern)
            self.assertTrue(why.strip())
        for (path, by), (paths, why) in pi.NARROW.items():
            self.assertIn(by, self.files, by)
            self.assertTrue(why.strip())

    def test_holding_patterns_keep_what_the_scanners_keep(self):
        """Each HOLDING pattern matches every sample the scanner's own patterns
        match, and each of the scanner's patterns matches a sample, so a new
        pattern there fails here until a sample and this table cover it."""
        pi = load("python_inputs_holding", SCRIPT)
        samples = ['lookup("env", "GOAT_SAMPLE")', "os.environ['GOAT_SAMPLE']", 'os.environ.get("GOAT_SAMPLE")',
                   'os.getenv("GOAT_SAMPLE")', 'os.Getenv("GOAT_SAMPLE")', "${GOAT_SAMPLE:-x}", "${GOAT_SAMPLE:?x}",
                   # Built from parts: this file names none of the three (check-admin-stores-readers.py would list it).
                   "portal" + "_registry", "id_console" + "_onboard", "id_console" + "_orgs"]
        scanners = {
            "ops/ci/check-admin-stores-readers.py": lambda m: [m.NAMES],
            "ops/scripts/generate-envrc-example.py": lambda m: [rx for rx, _, _ in m.PATTERNS],
        }
        for by, pats in scanners.items():
            mod = load("scanner_" + re.sub(r"\W", "_", by), ROOT / by)
            ours = re.compile(pi.HOLDING[("**", by)][0])
            for rx in pats(mod):
                hits = [s for s in samples if rx.search(s)]
                self.assertTrue(hits, (by, rx.pattern))
                for s in hits:
                    self.assertTrue(ours.search(s), (by, s))


def fixture_tree(r: Path) -> None:
    write_tree(r, {
        ".github/workflows/ci.yml":
            "jobs:\n  python-tests-shards:\n    steps:\n"
            "      - uses: ./.github/actions/setup\n"
            "      - run: |\n"
            "          export PYTHONPATH=\"$PWD/lib/python\"\n"
            "          python3 -m pytest -q -n auto --ignore=tests/test_skip.py tests extra/check_one.py 2>&1 | tail -5\n"
            "          python3 ops/shard.py\n"
            "  other:\n    steps:\n      - run: bash ops/other.sh\n",
        ".github/actions/setup/action.yml": "runs:\n  steps:\n    - run: bash ops/setup.sh\n",
        "ops/setup.sh": "", "ops/shard.py": "", "ops/other.sh": "",
        "tests/helper.py": "",
        "tests/sibling.py": "",
        "tests/test_a.py":
            "import subprocess, sys, tempfile\nfrom pathlib import Path\n"
            "import helper\n"
            "from pkg.mod import thing\n"
            "ROOT = Path(__file__).resolve().parents[1]\n"
            "sys.path.insert(0, str(ROOT / \"lib/tools\"))\n"
            "import tool\n"
            "TOP = Path(__file__).resolve().parents[1]\n"
            "sys.path.insert(0, str(TOP))\n"
            "import toplevelmod\n"
            "SIB = Path(__file__).resolve().with_name(\"sibling.py\")\n"
            "def test_x():\n"
            "    subprocess.run([\"git\", \"ls-files\", \"data\"])\n"
            "    subprocess.run([\"git\", \"grep\", \"-l\", \"magic\"])\n"
            "    subprocess.run([\"bats\", str(ROOT / \"suites\")])\n"
            "    subprocess.run([\"shellcheck\", str(ROOT / \"ops/lint-me.sh\")])\n"
            "    with tempfile.TemporaryDirectory() as d:\n"
            "        root = Path(d)\n"
            "        (root / \"guide\").mkdir()\n"
            "        (root / \"cfg/settings.yaml\").write_text(\"x\")\n"
            "        subprocess.run([\"bash\", str(root / \"conf/run.sh\")])\n",
        "lib/python/pkg/__init__.py": "", "lib/python/pkg/mod.py": "",
        "lib/tools/tool.py": "", "lib/tools/unused.py": "", "toplevelmod.py": "",
        "data/a.txt": "", "data/b.txt": "magic\n", "notes/plain.txt": "nothing\n",
        "suites/x.bats": "run bash \"$REPO_ROOT/ops/from-bats.sh\"\n", "ops/from-bats.sh": "",
        "ops/lint-me.sh": "bash ops/lint-dep.sh\n", "ops/lint-dep.sh": "",
        "guide/x.md": "", "cfg/settings.yaml": "", "conf/run.sh": "",
        "tests/test_skip.py": "import subprocess\nsubprocess.run(['bash', 'ops/ignored-only.sh'])\n",
        "ops/ignored-only.sh": "",
        "tests/sub/__init__.py": "", "tests/sub/rel.py": "",
        "tests/sub/test_b.py": "from . import rel\n",
        "tests/build/test_c.py": "import subprocess\nsubprocess.run(['bash', 'ops/norecurse.sh'])\n",
        "ops/norecurse.sh": "",
        "extra/check_one.py": "import subprocess\nsubprocess.run(['bash', 'ops/one.sh'])\n", "ops/one.sh": "",
    })


class Rules(unittest.TestCase):
    def derive(self, r, **tables):
        pi = load("python_inputs_fixture", SCRIPT)
        for name, value in tables.items():
            getattr(pi, name).clear()
            getattr(pi, name).update(value)
        return sorted(pi.derive(r))

    def test_each_rule(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            out = self.derive(r, NOT_RUN={}, READ_ONLY={}, NARROW={}, HOLDING={})
            self.assertIn("**", out)                  # git grep with no pathspec: every file
            out = [p for p in out if p != "**"]

            def starts(p):
                return bool(CP.matches([p], out))
            for p in (".github/workflows/ci.yml", ".github/actions/setup/action.yml",
                      "ops/setup.sh",                 # the local action's step
                      "ops/shard.py",                 # a script a step runs
                      "tests/test_a.py", "tests/test_new.py", "tests/sub/test_b.py",  # collected
                      "extra/check_one.py", "ops/one.sh",   # a file named on the command line, whatever its name
                      "tests/helper.py",              # imported beside the test
                      "lib/python/pkg/__init__.py", "lib/python/pkg/mod.py",  # imported from PYTHONPATH
                      "lib/python/sitecustomize.py",  # absent: Python imports it from PYTHONPATH
                      "lib/tools/tool.py",            # imported from a directory put on sys.path
                      "toplevelmod.py",               # ... named by a variable bound to parents[1]
                      "tests/sibling.py",             # loaded by with_name
                      "tests/sub/rel.py",             # a relative import
                      "data/a.txt",                   # git ls-files data
                      "suites/x.bats", "ops/from-bats.sh",  # bats DIR, and what the Bats file runs
                      ".shellcheckrc",                # shellcheck runs
                      "ops/lint-dep.sh",              # a named script is followed
                      "pytest.ini", "conftest.py", "tests/conftest.py", "tests/__init__.py"):
                self.assertTrue(starts(p), p)
            for p in ("ops/other.sh",                 # another job's step
                      "ops/ignored-only.sh",          # named only by an --ignore'd module
                      "ops/norecurse.sh",             # named only by a module under build/
                      "lib/tools/unused.py",          # a sys.path directory is not read whole
                      "guide/x.md", "cfg/settings.yaml", "conf/run.sh"):  # a fixture tree under a temporary directory
                self.assertFalse(starts(p), p)

    def test_a_job_missing_from_the_workflow_stops_the_derivation(self):
        """A renamed or removed job fails the derivation; its steps are not dropped silently."""
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            wf = r / ".github/workflows/ci.yml"
            wf.write_text(wf.read_text().replace("python-tests-shards:", "python-tests-renamed:"))
            with self.assertRaises(SystemExit) as e:
                self.derive(r)
            self.assertIn("python-tests-shards", str(e.exception))
            p = subprocess.run([sys.executable, str(SCRIPT), "--repo", d], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("python-tests-shards", p.stderr)

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            fixture_tree(Path(d))
            run = [sys.executable, str(SCRIPT), "--repo", d]
            out = subprocess.run(run, capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(out, sorted(out))
            self.assertIn("ops/shard.py", out)
            why = subprocess.run(run + ["--why", "ops/shard.py"], capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(why, [".github/workflows/ci.yml"])
            self.assertEqual(subprocess.run(run + ["--why", "ops/other.sh"], capture_output=True).returncode, 1)

    def test_each_table(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            out = self.derive(r, NOT_RUN={("ops/shard.py", ".github/workflows/ci.yml"): "fixture"},
                              READ_ONLY={("ops/lint-me.sh", "tests/test_a.py"): "fixture"},
                              NARROW={("data/**", "tests/test_a.py"): (("data/a.txt",), "fixture")},
                              HOLDING={("**", "tests/test_a.py"): ("magic", "fixture")})

            def starts(p):
                return bool(CP.matches([p], out))
            self.assertFalse(starts("ops/shard.py"))          # NOT_RUN: left out where its file names it
            self.assertTrue(starts("ops/lint-me.sh"))         # READ_ONLY: an input, not followed
            self.assertFalse(starts("ops/lint-dep.sh"))
            self.assertTrue(starts("data/a.txt"))             # NARROW: the files read
            self.assertFalse(starts("notes/plain.txt"))       # HOLDING: only the files holding the pattern
            self.assertTrue(starts("data/b.txt"))
            self.assertNotIn("**", out)


if __name__ == "__main__":
    unittest.main()
