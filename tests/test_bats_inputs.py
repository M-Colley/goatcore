"""ci.yml's bats-bash32 inputs, derived by ops/ci/bats-inputs.py, name every file it reads.

The derivation is ops/ci/python-inputs.py's walk applied to `bats-bash32`.
These tests check its output against scans made here, independently of it:
every Bats file `bats tests/` runs and every tracked file a Bats file names
from the repository root (`$REPO_ROOT/...`, `$BATS_TEST_DIRNAME/../...`).
Every printed path must exist or be a configuration path listed whether
present or not, and some file must name it (--why). Fixture trees check each
rule and each table.
"""

import importlib.util
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/bats-inputs.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CP = load("changed_paths", ROOT / "ops/ci/changed-paths.py")
# A path a Bats file names from the repository root or from its own directory.
NAMED = re.compile(r"""\$\{?(?:REPO_ROOT|ROOT|REPO)\}?/([A-Za-z0-9_.@+-][A-Za-z0-9_./@+-]*)|\$\{?BATS_TEST_DIRNAME\}?/([A-Za-z0-9_./@+-]+)""")


def write_tree(r: Path, files: dict) -> None:
    for rel, text in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text)


class BatsInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load("bats_inputs_repo", SCRIPT)
        cls.why = {}
        cls.out = cls.mod.derive(ROOT, cls.why)
        cls.files = set(subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split())
        cls.bats = sorted(f for f in cls.files if re.fullmatch(r"tests/[^/]+\.bats", f))

    def starts(self, p):
        return bool(CP.matches([p], self.out))

    def test_the_known_inputs_are_derived(self):
        for p in (
            ".github/workflows/ci.yml",                       # the job's own definition
            ".github/actions/apt-failover/action.yml",        # a local action a step uses
            "ops/ci/build-bash32.sh",                         # the Bash build and its cache key
            "ops/ci/install-bats.sh", "ops/ci/check-bats-bash32.sh",
            "ops/ci/check-goatbuilder-tests-leave-home.sh",
            "tests/build.bats", "tests/zz-a-new-suite.bats",  # bats tests/: a new Bats file runs too
            "tests/setup_suite.bash",                         # absent: Bats loads it beside the files
            "ops/validation/run-acceptance.py",               # acceptance-must-refuse.bats runs it
            "ops/scripts/ansible-preflight.sh",               # one-role-route.bats runs it on its copy
            "ops/new-dir/new-script.sh",                      # check-shellcheck-sweep.bats sweeps ops/
            ".shellcheckrc",                                  # shellcheck runs
        ):
            self.assertTrue(self.starts(p), p)
        for p in (
            "tests/moon-pod-conformance/new.bats",            # bats tests/ does not recurse
            "crates/goat-cli/src/exit_codes.rs",              # no Bats file reads it
            "goat-relay/src/main.rs",
            "docs/measurements/README.md",
        ):
            self.assertFalse(self.starts(p), p)
        self.assertNotIn("**", self.out)

    def test_every_bats_file_is_an_input(self):
        self.assertGreater(len(self.bats), 50)
        self.assertEqual([f for f in self.bats if not self.starts(f)], [])

    def test_every_file_a_bats_file_names_is_an_input(self):
        missed, named = [], set()
        for f in self.bats:
            for m in NAMED.finditer((ROOT / f).read_text()):
                p = m.group(1) or posixpath.normpath(posixpath.join(posixpath.dirname(f), m.group(2)))
                p = p.rstrip(".")
                if p in self.files:
                    named.add(p)
                    if not self.starts(p):
                        missed.append(f"{f}: {p}")
        self.assertGreater(len(named), 70)
        self.assertEqual(sorted(set(missed)), [])

    def test_every_printed_path_exists_or_is_configuration_and_is_named(self):
        bi, why, out = self.mod, self.why, self.out
        pi = bi.PI
        config = set(pi.PYTEST_CONFIG) | {c for cs in pi.TOOL_CONFIG.values() for c in cs}
        for p in out:
            self.assertTrue(why.get(p), p)
            if "*" in p:
                rx = CP.glob_rx(p)
                self.assertTrue(p.endswith("/*.bats") or any(rx.match(f) for f in self.files), p)
            elif p not in self.files:
                base = posixpath.basename(p)
                self.assertTrue(p in config or base in ("setup_suite.bash", "sitecustomize.py") + pi.PYTEST_DIR_FILES, p)

    def test_the_tables_name_real_sites(self):
        bi = load("bats_inputs_tables", SCRIPT)
        for (path, by), why in bi.NOT_RUN.items():
            self.assertIn(by, self.files, by)
            text = (ROOT / by).read_text()
            self.assertTrue(path == "**" and "ls-files" in text or path.split("*")[0].rstrip("/") in text, (path, by))
            self.assertTrue(why.strip())
        for table in (bi.NARROW, bi.HOLDING):
            for (path, by), (_, why) in table.items():
                self.assertIn(by, self.files, by)
                self.assertTrue(why.strip())

    def test_the_holding_pattern_keeps_what_build_bats_scans_for(self):
        """The HOLDING pattern matches every sample scan_for_credentials's
        pattern matches, and that pattern's every alternative has a sample."""
        bi = load("bats_inputs_holding", SCRIPT)
        theirs = re.search(r"grep -n \"\$@\" -E '\(([^']+)\)'", (ROOT / "tests/build.bats").read_text()).group(1)
        ours = re.compile(bi.HOLDING[("**", "tests/build.bats")][0])
        # Built from parts, so this file holds none of the shapes the scans look for.
        begin = "-----BEGIN "
        samples = ["Ma1t" + "Furnac3", "cfut" + "_x", "AKIA" + "A" * 16, begin + "PRIVATE KEY",
                   begin + "RSA PRIVATE KEY", begin + "EC PRIVATE KEY"]
        for alt in re.split(r"\|(?![^(]*\))", theirs):
            hits = [s for s in samples if re.search(alt, s)]
            self.assertTrue(hits, alt)
            for s in hits:
                self.assertTrue(ours.search(s), s)


def fixture_tree(r: Path, recursive: bool = False) -> None:
    write_tree(r, {
        ".github/workflows/ci.yml":
            "jobs:\n  bats-bash32:\n    steps:\n"
            "      - uses: ./.github/actions/setup\n"
            "      - uses: actions/cache/restore@0000000000000000000000000000000000000000 # v1\n"
            "        with:\n          key: bash-${{ hashFiles('ops/ci/build.sh') }}\n"
            "      - run: |\n"
            "          bash ops/ci/check.sh\n"
            f"          bats {'-r ' if recursive else ''}tests/\n"
            "  other:\n    steps:\n      - run: bash ops/other.sh\n",
        ".github/actions/setup/action.yml": "runs:\n  steps:\n    - run: bash ops/setup.sh\n",
        "ops/setup.sh": "", "ops/ci/build.sh": "", "ops/other.sh": "",
        "ops/ci/check.sh": "bats \"$scratch/x.bats\"\nbats ops/ci/fixture\nbats ops/ci/single/one.bats\n",
        "ops/ci/single/one.bats": "",
        "ops/ci/fixture/expect.bats": "run bash \"$REPO_ROOT/ops/expect-runs.sh\"\n", "ops/expect-runs.sh": "",
        "tests/a.bats":
            "REPO_ROOT=\"$(cd \"$BATS_TEST_DIRNAME/..\" && pwd)\"\n"
            "load helper\n"
            "source \"$BATS_TEST_DIRNAME/lib/common.sh\"\n"
            "@test \"x\" {\n  run bash \"$REPO_ROOT/ops/run-me.sh\"\n"
            "  run python3 \"$REPO_ROOT/ops/tool.py\"\n}\n",
        "tests/helper.bash": "", "tests/lib/common.sh": "",
        "ops/run-me.sh": "cat ops/data/thing.yaml\n", "ops/data/thing.yaml": "",
        "ops/tool.py": "import toolmod\n", "ops/toolmod.py": "",
        "tests/sub/b.bats": "run bash \"$REPO_ROOT/ops/sub-only.sh\"\n", "ops/sub-only.sh": "",
        "tests/scan.bats": "@test \"y\" {\n  git -C \"$REPO_ROOT\" ls-files | while read -r f; do grep -q TOKEN \"$f\"; done\n}\n",
        "notes/plain.txt": "nothing\n", "notes/token.txt": "TOKEN\n",
    })


class Rules(unittest.TestCase):
    def derive(self, r, **tables):
        bi = load("bats_inputs_fixture", SCRIPT)
        for name, value in tables.items():
            getattr(bi, name).clear()
            getattr(bi, name).update(value)
        return sorted(bi.derive(r))

    def test_each_rule(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            out = self.derive(r, NOT_RUN={}, NARROW={}, HOLDING={})
            self.assertIn("**", out)                  # git ls-files with no pathspec: every file
            out = [p for p in out if p != "**"]

            def starts(p):
                return bool(CP.matches([p], out))
            for p in (".github/workflows/ci.yml", ".github/actions/setup/action.yml", "ops/setup.sh",
                      "ops/ci/build.sh",              # the cache key's hashFiles
                      "ops/ci/check.sh",              # a script a step runs
                      "ops/ci/fixture/expect.bats", "ops/expect-runs.sh",  # bats DIR in a script, followed
                      "ops/ci/single/setup_suite.bash",   # absent: Bats loads it beside a file it runs
                      "tests/a.bats", "tests/new.bats",   # bats tests/: every Bats file there, new ones too
                      "tests/setup_suite.bash",       # absent: Bats loads it
                      "tests/helper.bash",            # load helper
                      "tests/lib/common.sh",          # source "$BATS_TEST_DIRNAME/..."
                      "ops/run-me.sh", "ops/data/thing.yaml",  # run, and what the script reads
                      "ops/tool.py", "ops/toolmod.py"):        # a Python file run, and its import
                self.assertTrue(starts(p), p)
            for p in ("ops/other.sh",                 # another job's step
                      "tests/sub/b.bats", "ops/sub-only.sh"):  # bats DIR does not recurse
                self.assertFalse(starts(p), p)

    def test_recursive(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r, recursive=True)
            out = [p for p in self.derive(r, NOT_RUN={}, NARROW={}, HOLDING={}) if p != "**"]
            self.assertTrue(CP.matches(["tests/sub/b.bats"], out))
            self.assertTrue(CP.matches(["ops/sub-only.sh"], out))

    def test_a_job_missing_from_the_workflow_stops_the_derivation(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            wf = r / ".github/workflows/ci.yml"
            wf.write_text(wf.read_text().replace("bats-bash32:", "bats-renamed:"))
            with self.assertRaises(SystemExit) as e:
                self.derive(r)
            self.assertIn("bats-bash32", str(e.exception))

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            fixture_tree(Path(d))
            run = [sys.executable, str(SCRIPT), "--repo", d]
            out = subprocess.run(run, capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(out, sorted(out))
            self.assertIn("ops/run-me.sh", out)
            why = subprocess.run(run + ["--why", "ops/run-me.sh"], capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(why, ["tests/a.bats"])
            self.assertEqual(subprocess.run(run + ["--why", "ops/other.sh"], capture_output=True).returncode, 1)

    def test_each_table(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            fixture_tree(r)
            out = self.derive(r, NOT_RUN={("ops/run-me.sh", "tests/a.bats"): "fixture"},
                              HOLDING={("**", "tests/scan.bats"): ("TOKEN", "fixture")})

            def starts(p):
                return bool(CP.matches([p], out))
            self.assertFalse(starts("ops/run-me.sh"))       # NOT_RUN: left out where its file names it
            self.assertFalse(starts("ops/data/thing.yaml"))  # ... and so not followed
            self.assertTrue(starts("notes/token.txt"))      # HOLDING: the files holding the pattern
            self.assertFalse(starts("notes/plain.txt"))
            self.assertNotIn("**", out)
            out = self.derive(r, NOT_RUN={}, HOLDING={},
                              NARROW={("**", "tests/scan.bats"): (("notes/plain.txt",), "fixture")})
            self.assertTrue(CP.matches(["notes/plain.txt"], out))   # NARROW: the files read
            self.assertFalse(CP.matches(["notes/token.txt"], out))
            self.assertNotIn("**", out)


if __name__ == "__main__":
    unittest.main()
