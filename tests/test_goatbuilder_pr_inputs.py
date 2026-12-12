"""goatbuilder-pr's `changes` filter names every file its runs read.

ops/ci/goatbuilder-pr-inputs.py derives those files from the runs' code; every
path it prints must start .github/workflows/goatbuilder-pr.yml under GitHub's
paths rule (globs in order, `!` excludes, the last match wins), as
ops/ci/changed-paths.py applies it to the `changes` job's PATHS list.
"""

import importlib.util
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/goatbuilder-pr-inputs.py"
WORKFLOW = ROOT / ".github/workflows/goatbuilder-pr.yml"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CP = load("changed_paths", ROOT / "ops/ci/changed-paths.py")


def derived():
    return subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True).stdout.split()


def write_tree(r: Path, files: dict) -> None:
    for rel, text in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text)


class GoatbuilderPrInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = derived()

    def test_every_input_starts_the_workflow(self):
        self.assertGreater(len(self.out), 50)
        wf = yaml.safe_load(WORKFLOW.read_text())
        steps = wf["jobs"]["changes"]["steps"]
        paths = CP.globs(next(s for s in steps if s.get("id") == "decide")["env"]["PATHS"])
        missing = [p for p in self.out if not CP.matches([p], paths)]
        self.assertEqual(missing, [], "run ops/ci/goatbuilder-pr-inputs.py --write")

    def test_the_known_inputs_are_derived(self):
        def starts(p):
            return bool(CP.matches([p], self.out))
        for p in (
            "crates/goatbuilder/src/main.rs",                 # cargo -p goatbuilder
            "crates/goat-cli/src/main.rs",                    # cargo build -p goat-cli
            "crates/goat-errors/build.rs",                    # a path dependency
            "ops/consistency/rust/goat-consistency/Cargo.toml",  # goatbuilder's dev-dependency
            "vendor/zenoh-link-tls/Cargo.toml",               # crates/Cargo.toml [patch]
            "crates/.cargo/config.toml",                      # cargo config, read from crates/
            "crates/clippy.toml",                             # clippy config above the crates
            "ops/bootstrap/hardware-classes.yaml",            # include_str! in goatbuilder's labels.rs
            "ops/goatbuilder/targets/core.yaml",              # rust-embed #[folder] in targets.rs
            ".github/actions/apt-failover/action.yml",        # a local action a step uses
            "ops/ci/check-error-catalog.py",                  # loaded by translate-ftl.py
            "tests/test_goat_standup_joiner_signal_federation.py",  # imported by a test a step runs
            "tests/test_goatlite_render_zone.py",             # unittest discover -p 'test_goatlite_render_*.py'
            "docs/tutorials/00-goatlite.md",                  # doc_configs.rs walks docs/ for .md
            "docs/adr/diagrams/0202-three-vps-relay-topology.mmd",  # check-phase-numbering.sh: git grep -- 'docs/**'
            "CLAUDE.md",                                      # ... 'CLAUDE.md'
            ".claude/skills/goatbuilder/SKILL.md",            # ... '.claude/**'
            "ops/relay-auth-probe/src/main.rs",               # acceptance_date_is_the_wall_clock.rs walks crates and ops for .rs
            "ops/provenance/Cargo.toml",                      # the workspace root above goat-provenance
            "ops/grant-crypto/sdk/Cargo.toml",                # the workspace root above grant-crypto
            "ops/postgres/spock/cut-off/spock-cut-off.sh",    # run by the class-5 play external-service-finish.py plays
            "crates/goatbuilder/tests/upgrade/releases.sha256",  # a hashFiles() cache key
            ".github/workflows/goatbuilder-release.yml",      # update.rs's test reads it
            "ops/lifecycle/validate-hold-records.py",         # test_lifecycle_sweep.py: HERE.parent / "lifecycle" / ...
            "ops/lifecycle/schema/hold-record.v1.schema.json",
            "ops/lifecycle/fixtures/hold-records-bad-lines.jsonl",
            "ops/e2e/vm/founder.sh",                          # test_goatlite_render_netbird.py, run by discover
            "ops/bootstrap/build-image-karbon.sh",            # a family's builder:, which targets.rs checks exists
            "crates/rust-toolchain.toml", "crates/.cargo/config.toml",  # absent today; would change the build
        ):
            self.assertTrue(starts(p), p)
        for p in (
            "ops/relay-auth-probe/Cargo.toml",                # the walk keeps only .rs
            "ops/postgres/spock/tests/partition-harness/run.sh",  # named only by a script src/ names
            "signal-server/go.mod",                           # nothing the jobs build or run
            ".github/workflows/codeql.yml",                   # update.rs reads two named workflows only
        ):
            self.assertFalse(starts(p), p)
        self.assertNotIn("ops/**", self.out)

    def test_follows_steps_crates_and_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/goatbuilder-pr.yml":
                    "defaults:\n  run:\n    working-directory: crates\n"
                    "jobs:\n  host:\n    steps:\n"
                    "      - run: cargo test -p app --test flow\n"
                    "      - working-directory: .\n        run: python3 ops/ci/gate.py\n"
                    "  macos:\n    steps:\n      - run: bash ops/ci/mac-only.sh\n",
                "crates/Cargo.toml": "[workspace]\nmembers = [\"app\", \"unused\"]\n",
                "crates/Cargo.lock": "",
                "crates/app/Cargo.toml": "[package]\nname = \"app\"\n[dependencies]\nlib = { path = \"../../ops/lib\" }\n",
                "crates/app/src/main.rs":
                    "const S: &str = include_str!(\"../../../ops/data/s.yaml\");\n"
                    "// ops/data/commented.yaml\n"
                    "fn f() { run(\"ops/scripts/deploy.sh\"); }\n",
                "crates/app/tests/flow.rs": "fn t() { sh(\"ops/scripts/test-helper.sh\"); }\n",
                "crates/app/tests/other.rs": "fn t() { sh(\"ops/scripts/other.sh\"); }\n",
                "crates/unused/Cargo.toml": "[package]\nname = \"unused\"\n",
                "ops/lib/Cargo.toml": "[package]\nname = \"lib\"\n",
                "ops/data/s.yaml": "",
                "ops/data/commented.yaml": "",
                "ops/scripts/deploy.sh": "#!/bin/sh\nbash ops/scripts/deploy-step.sh\n",
                "ops/scripts/deploy-step.sh": "",
                "ops/scripts/test-helper.sh": "#!/bin/sh\nbash \"$HERE/helper-step.sh\"\necho ops/scripts/said.sh\n",
                "ops/scripts/helper-step.sh": "",
                "ops/scripts/said.sh": "",
                "ops/scripts/other.sh": "",
                "ops/ci/gate.py": "import sibling\nfrom pathlib import Path\nROOT = Path(__file__).parents[2]\nprint('see ops/ci/msg.txt')\nROOT / 'ops' / 'table'\n",
                "ops/ci/sibling.py": "",
                "ops/ci/msg.txt": "",
                "ops/ci/mac-only.sh": "",
                "ops/table/a.yaml": "",
            })
            out = set(load("gpi", SCRIPT).derive(r))
            self.assertIn("crates/app/**", out)
            self.assertIn("ops/lib/**", out)                   # a path dependency, whole
            self.assertNotIn("crates/unused/**", out)          # a member no step builds
            self.assertIn("ops/data/s.yaml", out)              # include_str!
            self.assertNotIn("ops/data/commented.yaml", out)   # named in a comment
            self.assertIn("ops/scripts/deploy.sh", out)        # src/ names it: an input ...
            self.assertNotIn("ops/scripts/deploy-step.sh", out)  # ... not followed
            self.assertIn("ops/scripts/test-helper.sh", out)   # the test target run names it ...
            self.assertIn("ops/scripts/helper-step.sh", out)   # ... and it is followed
            self.assertNotIn("ops/scripts/said.sh", out)       # named only in a message
            self.assertNotIn("ops/scripts/other.sh", out)      # a test target no step runs
            self.assertIn("ops/ci/gate.py", out)
            self.assertIn("ops/ci/sibling.py", out)            # a sibling import
            self.assertNotIn("ops/ci/msg.txt", out)            # named only in print()
            self.assertIn("ops/table/**", out)                 # ROOT / 'ops' / 'table'
            self.assertNotIn("ops/ci/mac-only.sh", out)        # the macos job is not followed

    def test_follows_parent_joins_and_run_globs(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/goatbuilder-pr.yml": "jobs:\n  a:\n    steps:\n      - run: |\n"
                "          python3 -m unittest discover -s tests -p 'test_r_*.py'\n"
                "          python3 ops/scripts/lister.py\n",
                "crates/Cargo.toml": "[workspace]\nmembers = []\n",
                "tests/test_r_one.py": "from pathlib import Path\nROOT = Path(__file__).parents[1]\n"
                "TEXT = (ROOT / 'ops/e2e/f.sh').read_text()\n",
                "ops/e2e/f.sh": "#!/bin/sh\nbash ops/e2e/g.sh\n",
                "ops/e2e/g.sh": "",
                "ops/scripts/lister.py": "from pathlib import Path\nHERE = Path(__file__).resolve().parent\n"
                "V = HERE.parent / 'lifecycle' / 'validate.py'\nFILES = sorted(Path('.').glob('ops/lists/l_*.sh'))\n",
                "ops/lifecycle/validate.py": "",
                "ops/lists/l_a.sh": "#!/bin/sh\nbash ops/lists/inner.sh\n",
                "ops/lists/inner.sh": "",
            })
            out = set(load("gpi_glob", SCRIPT).derive(r))
            self.assertIn("tests/test_r_*.py", out)
            self.assertIn("ops/e2e/f.sh", out)             # the discovered test reads it ...
            self.assertNotIn("ops/e2e/g.sh", out)          # ... and does not run it
            self.assertIn("ops/lifecycle/validate.py", out)  # HERE.parent / 'lifecycle' / ...
            self.assertIn("ops/lists/l_*.sh", out)         # a glob of files read ...
            self.assertNotIn("ops/lists/inner.sh", out)    # ... is not followed into them

    def test_case_arms_drop_fast_and_still_match(self):
        gpi = load("gpi_case", SCRIPT)
        for arm in ("  docs/*) ;;", "  ops/ci/a.sh|ops/ci/b.sh) continue ;;", "(x | y)", "*)"):
            self.assertTrue(gpi.CASE_ARM.match(arm), arm)
        for line in ("bash ops/scripts/x.sh", "f() { echo; }"):
            self.assertFalse(gpi.CASE_ARM.match(line), line)
        start = time.monotonic()
        gpi.strip_shell("!|" * 26)  # a pattern that backtracks takes seconds here
        self.assertLess(time.monotonic() - start, 1.0)

    def test_follows_pathspecs_walks_workspace_roots_and_plays(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/goatbuilder-pr.yml":
                    "defaults:\n  run:\n    working-directory: crates\n"
                    "jobs:\n  a:\n    steps:\n      - run: cargo test -p app\n"
                    "      - working-directory: .\n        run: |\n"
                    "          bash ops/ci/grep.sh\n          python3 ops/scripts/finish.py\n",
                "crates/Cargo.toml": "[workspace]\nmembers = [\"app\"]\n",
                "crates/Cargo.lock": "",
                "crates/app/Cargo.toml": "[package]\nname = \"app\"\n[dependencies]\ncore = { path = \"../../ops/prov/core\" }\n",
                "crates/app/src/lib.rs": "",
                "crates/app/tests/walk.rs":
                    "fn walk(d: &Path) { for e in fs::read_dir(d) { if n.ends_with(\".rs\") {} } }\n"
                    "fn t() { for root in [\"crates\", \"ops\"] { walk(&repo().join(root)); } }\n",
                "crates/app/tests/home.rs":
                    "fn t() { fs::read_dir(x); home.join(\"docs\"); n.ends_with(\".tmp\"); }\n",
                "ops/prov/Cargo.toml": "[workspace]\nmembers = [\"core\"]\n",
                "ops/prov/core/Cargo.toml": "[package]\nname = \"core\"\n",
                "ops/tool/src/main.rs": "",
                "ops/tool/README.md": "",
                "docs/a.png": "",
                "TOP.md": "",
                ".hidden/x.txt": "",
                "ops/ci/grep.sh": "#!/bin/sh\ngit -C \"$REPO\" grep -n x -- 'docs/**' 'TOP.md' \\\n  '.hidden/**' ':!docs/adr/*'\n"
                    "echo \"git grep x -- 'other/**'\"\n",
                "other/y.txt": "",
                "ops/scripts/finish.py": "import subprocess\n"
                    "subprocess.run(['ansible-playbook', 'check.yml'], cwd='ops/ansible')\n"
                    "LINES = ['ansible-playbook skipped.yml -i inv']\n",
                "ops/ansible/ansible.cfg": "",
                "ops/ansible/skipped.yml": "- hosts: all\n  tasks:\n    - ansible.builtin.script: ../tools/never.sh\n",
                "ops/ansible/check.yml": "- hosts: all\n  roles:\n    - web\n  tasks:\n"
                    "    - ansible.builtin.include_tasks: tasks/t.yml\n",
                "ops/ansible/tasks/t.yml": "- name: run ops/tools/named.sh\n"
                    "  ansible.builtin.script:\n    cmd: \"{{ playbook_dir }}/../tools/cut.sh x\"\n"
                    "- ansible.builtin.fail:\n    msg: see ops/tools/msg.sh\n",
                "ops/ansible/roles/web/tasks/main.yml": "- ansible.builtin.command: \"{{ role_path }}/../../../tools/role.sh\"\n",
                "ops/tools/cut.sh": "", "ops/tools/named.sh": "", "ops/tools/msg.sh": "",
                "ops/tools/role.sh": "", "ops/tools/never.sh": "",
            })
            out = sorted(load("gpi_rules", SCRIPT).derive(r))

            def starts(p):
                return bool(CP.matches([p], out))
            for p in ("docs/a.png", "TOP.md", ".hidden/x.txt"):  # git grep -- 'docs/**' 'TOP.md' '.hidden/**'
                self.assertTrue(starts(p), p)
            self.assertFalse(starts("other/y.txt"))             # a pathspec in a message
            self.assertTrue(starts("ops/tool/src/main.rs"))     # walked from repo().join(root), .rs kept
            self.assertFalse(starts("ops/tool/README.md"))      # ... other extensions are not read
            self.assertNotIn("docs/**/*.tmp", out)              # home.join("docs") is not the root
            self.assertTrue(starts("ops/prov/Cargo.toml"))      # the workspace root above a path dependency
            self.assertTrue(starts("ops/tools/cut.sh"))         # check.yml -> tasks/t.yml -> {{ playbook_dir }}/../tools/cut.sh
            self.assertTrue(starts("ops/tools/role.sh"))        # check.yml's role web -> {{ role_path }}/...
            self.assertFalse(starts("ops/tools/named.sh"))      # a task name
            self.assertFalse(starts("ops/tools/msg.sh"))        # a message
            self.assertFalse(starts("ops/tools/never.sh"))      # skipped.yml is text, not a play run

    def test_not_run_leaves_a_path_out_only_where_its_file_names_it(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/goatbuilder-pr.yml": "jobs:\n  a:\n    steps:\n      - run: |\n"
                "          bash ops/scripts/both.sh\n          bash ops/scripts/b.sh\n          bash ops/scripts/only.sh\n",
                "crates/Cargo.toml": "[workspace]\nmembers = []\n",
                "ops/scripts/b.sh": "#!/bin/sh\nbash ops/scripts/both.sh\n",
                "ops/scripts/both.sh": "#!/bin/sh\n",
                "ops/scripts/only.sh": "#!/bin/sh\n",
            })
            gpi = load("gpi_site", SCRIPT)
            gpi.NOT_RUN = {
                ("ops/scripts/both.sh", ".github/workflows/goatbuilder-pr.yml"): "a branch the workflow does not take",
                ("ops/scripts/only.sh", ".github/workflows/goatbuilder-pr.yml"): "a branch the workflow does not take",
            }
            out = set(gpi.derive(r))
            self.assertIn("ops/scripts/both.sh", out)     # b.sh names it too, and b.sh runs
            self.assertNotIn("ops/scripts/only.sh", out)  # named only where it does not run

    def test_each_table_entry_is_named_where_it_says(self):
        gpi = load("gpi_tables", SCRIPT)
        for (path, site), _ in list(gpi.NOT_RUN.items()) + list(gpi.NARROW.items()):
            stem = path.removesuffix("/**").split("/")[-1]
            self.assertIn(stem, (ROOT / site).read_text(), f"{site} no longer names {path}: drop the entry")
        crate_src = "".join(p.read_text() for p in (ROOT / "crates/goatbuilder/src").rglob("*.rs"))
        for (path, site), (reads, _) in gpi.NARROW.items():
            for r in reads:
                if "*" not in r:
                    self.assertTrue((ROOT / r).is_file(), r)
                    self.assertIn(f'"{Path(r).name}"', crate_src, f"no literal names {r}: {site} reads another file")


if __name__ == "__main__":
    unittest.main()
