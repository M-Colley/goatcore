#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""python-inputs.py: the repository files ci.yml's python-tests-shards job reads, derived from the code.

ci.yml runs `python-tests-shards` on every pull request that changes more
than documents (the `code` condition of its `changes` job): the pytest
collection split by file over three shards (ops/ci/pytest-shard.py), with
tests/test_vm_tap_farend_base.py and tests/test_vm_tap_farend.py run after it
in shard 2. The jobs are named in JOBS; a name that is no job of ci.yml stops
the derivation. docs/design/ci-economy.md, change 1, runs the class on a pull
request only when the change touches one of its inputs; that is safe only if
the list names every file the jobs read. This
script derives that list from the code, with the derivation of
ops/ci/goatbuilder-pr-inputs.py (scripts, plays, walks, git pathspecs) and
these rules of its own:

  - The two jobs' steps, every local action they use and every script and
    path a step names. A `pytest` command is a collection: each directory it
    names collects the tracked `test_*.py` and `*_test.py` under it (minus
    `--ignore` and pytest's default `norecursedirs`), printed as globs so a
    new test file is an input too, and each file it names is collected
    whatever its name. Every collected module is followed. pytest's
    configuration is listed whether or not the file exists today: the
    rootdir's `pytest.ini`, `.pytest.ini`, `pyproject.toml`, `tox.ini`,
    `setup.cfg` and `setup.py`, and `conftest.py` and `__init__.py` in each
    collected directory and each directory above it.
  - Python imports. A module is looked up in its own directory, in the
    directories it puts on `sys.path`, in `PYTHONPATH` (the step exports
    `ops/consistency/python`, and `sitecustomize.py` there is imported at
    start), and in the directory pytest puts first on `sys.path` for each
    collected module (the first directory above it without `__init__.py`;
    every worker collects every module, so all of them are on its path).
    Dotted and relative imports are followed to the module and each
    package's `__init__.py`. A directory named only to go on `sys.path` is a
    place to look up modules, not a directory read whole.
  - Commands. `git grep` and `git ls-files`, in shell or as a Python list
    (`["git", "ls-files", ...]`), read their pathspecs, or every tracked
    file with none (`--others` reads no tracked file); `bats PATH`, in shell
    or a Python list, runs the Bats files named or the `.bats` files of a
    directory, each followed as shell (`load NAME` is NAME.bash beside it).
  - Fixture trees. A Python line whose paths are all built on a temporary
    directory (a name bound to mkdtemp, TemporaryDirectory, tmp_path, ...),
    or that only makes, writes or removes a path, names no repository file.
  - Tools' configuration, whether or not the file exists today, when a
    reached file runs the tool: `.shellcheckrc`, the yamllint configuration
    and `ansible.cfg` at the root.
  - Plays. When a reached file runs `ansible-playbook` and a directory
    holding `ansible.cfg` is an input whole, every play and tasks file under
    it is followed as a play (the paths it names relative to the play, the
    role and itself).
  - Decider steps. ops/ci/local-gates-plan.py runs the steps of every
    workflow's decider jobs (RUNS_DECIDERS), so what those steps name is
    followed.
  - Derivations. A test that runs an input derivation (DERIVATIONS:
    ops/ci/rust-inputs.py, goatbuilder-pr-inputs.py, vm-types-inputs.py,
    bats-inputs.py) reads what that derivation opens: its `derive()` is run
    here and every file it opens under the repository is an input, less the
    files it opens only to test one of its own HOLDING patterns and that do
    not hold it.

ci.yml itself is an input. The merge queue and pushes to main run the jobs in
full whatever this list says (docs/design/ci-economy.md); this list is for a
pull request's run.

Tables, each keyed by a path and the file that names it, with the code that
decides the entry:
  NOT_RUN    branches no run of the two jobs takes; the path is left out
             only where that file names it.
  READ_ONLY  paths a file reads but does not run: inputs, not followed.
  NARROW     directories a file names whole but reads only some files of
             (ops/ci/goatbuilder-pr-inputs.py's, with this file's).
  HOLDING    reads of every file that keep only the files whose text
             matches a pattern (a scan for a word): those files are inputs,
             the rule ops/ci/check-doc-test-inputs.py keeps `is_doc` to.
  WHOLE      directories printed as `dir/**` whenever the walk reaches a
             file in them: wider than the files read, so a change anywhere
             in them starts the job (more runs, never a skipped one).

Paths are printed relative to the repository root, one per line, sorted, with
every path a printed `dir/**` or glob covers left out; tests/test_python_inputs.py
checks the list against the sources.

The list is committed as ops/ci/python-job-inputs.txt, which ci.yml's `changes`
job matches a pull request's files against (ops/ci/changed-paths.py).

Usage:
  python-inputs.py [--repo DIR] [--why PATH] [--write | --check]

--why PATH prints the files that name PATH. --write replaces
ops/ci/python-job-inputs.txt with the list. --check exits 1 when that file is
not the list, naming each path to add or drop.
"""
from __future__ import annotations

import argparse
import builtins
import importlib.util
import io
import os
import posixpath
import re
import shlex
import sys
from pathlib import Path

import yaml

def _load(name: str, file: str):
    path = Path(__file__).resolve().with_name(file)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GPI = _load("goatbuilder_pr_inputs", "goatbuilder-pr-inputs.py")


WORKFLOW = ".github/workflows/ci.yml"
LIST = "ops/ci/python-job-inputs.txt"
LIST_HEADER = (
    "# The files ci.yml's python-tests-shards job reads, as GitHub `paths` globs. Generated by\n"
    "# ops/ci/python-inputs.py --write; ci.yml's ops-ci-guards job runs --check on\n"
    "# every pull request. ci.yml's changes job starts python-tests-shards on a pull\n"
    "# request only when a changed file matches one (ops/ci/changed-paths.py).\n"
)
JOBS = ("python-tests-shards",)
NOT_RUN: dict[tuple[str, str], str] = {
    ("ops/ci/check-no-identity-spillage.sh", "ops/ci/local-gates-plan.py"):
        "a gate the plan lists for ops/ci/local-gates.sh to run; the planner runs only decider steps (run_decider)",
    ("ops/ci/check-no-live-secret.sh", "ops/ci/local-gates-plan.py"):
        "a gate the plan lists for ops/ci/local-gates.sh to run; the planner runs only decider steps (run_decider)",
    ("**", "ops/ci/check-image-refs-pinned.py"):
        "ops/ci/test_image_refs_assembled.py runs it with cwd a temporary repository it builds (git init), not this one",
    ("**", "ops/base-images/base-images.py"):
        "files() lists the tree for `check` and `sync` (cmd_check, cmd_sync); the reached steps run `args`",
    ("docs/**/*.md", "ops/ci/check-ceremony-runbooks.py"):
        "it walks the docs/ of --root; ops/ci/test_check_ceremony_runbooks.py runs it only on a temporary root",
    ("docs/adr/**", "ops/scripts/held-prs.py"):
        "adr_status() reads docs/adr at origin/main of the root it is given; tests/test_held_prs.py gives a "
        "temporary repository (adr_tree), and its CLI case names no ADR",
    (".claude/skills/goatbuilder/SKILL.md", "tests/test_goatbuilder_pr_inputs.py"):
        "a path in the tuple of expected inputs: the test checks goatbuilder-pr-inputs.py's output covers the "
        "name (`.claude/**`), whatever the file holds",
    ("**", "ops/ci/check-doc-test-inputs.py"):
        "main() lists the tree; tests/test_ci_rust_by_inputs.py calls is_doc_function() and classify(), never main()",
    ("**", "ops/ci/check_go_vuln_coverage.py"):
        "main() lists the tree; ops/ci/test_go_vuln_coverage.py calls validate() with its own lists, never main()",
}
# Paths a file names that it reads but does not run: inputs, not followed.
READ_ONLY: dict[tuple[str, str], str] = {
    ("tests/build.bats", "tests/test_bats_inputs.py"):
        "the test names it as an expected input and reads it for scan_for_credentials's pattern; it runs no Bats file",
    ("ops/ci/check-no-floating-image-pins.sh", "tests/test_mgmt_host_bootstrap_pinned.py"):
        "the test reads each gate's text for an allowlist (`for gate in (...)`, read_text), it runs none",
}
# Directories a file names whole but reads only some files of: by the
# directory and the file, the files it reads and why.
NARROW = {
    **GPI.NARROW,
    ("ops/**", "tests/test_mesh_allowlist_ingress.py"): (
        ("ops/ansible/**", "ops/compose/**"),
        "it walks ops/ansible and ops/compose (ROUTER_TEMPLATES, rglob); `ROOT / 'ops'` is the base of relative_to",
    ),
    ("ops/**", "tests/test_go_fips_services_keep_fips140.py"): (
        ("ops/**/Dockerfile", "ops/**/*compose*.yml", "ops/**/*compose*.yml.j2"),
        "it walks ops for Dockerfiles (rglob('Dockerfile')) and compose files (rglob('*compose*'), .yml and "
        ".yml.j2), and reads each Dockerfile's FIPS settings and each compose file's services",
    ),
    ("ops/**", "tests/test_compose_godebug_is_literal.py"): (
        ("ops/**/*compose*.y*", "ops/**/env", "ops/**/env.*", "ops/**/*.env*", "ops/ansible/**"),
        "it walks ops for compose files (rglob('*compose*'), .yml, .yaml, .yml.j2, .yml.tmpl), env file sources "
        "(.env, env.*, *.env*) and the YAML under ops/ansible, and reads each one's GODEBUG lines; the globs are as wide "
        "as its names (*compose*.y* holds .yml, .yaml, .yml.j2 and .yml.tmpl; *.env* holds .env and *.env)",
    ),
    ("ops/**/*.envrc", "tests/test_compose_godebug_is_literal.py"): (
        (),
        "`.envrc` is a suffix the test checks its env file list against; it reads no .envrc file",
    ),
    ("**", "tests/test_rust_inputs.py"): (
        (),
        "its `git ls-files` is the set of tracked names paths are checked against; the text it reads is the "
        "Rust sources of the crates, which rust-inputs.py's reads cover",
    ),
    ("**", "tests/test_python_inputs.py"): (
        (),
        "its `git ls-files` is the set of tracked names the output is checked against; the text it reads is "
        "the collected modules', which are inputs",
    ),
    ("**", "tests/test_bats_inputs.py"): (
        (),
        "its `git ls-files` is the set of tracked names the output is checked against; the text it reads is "
        "the Bats files', which are inputs",
    ),
    ("**", "tests/test_ci_rust_by_inputs.py"): (
        (),
        "its `git ls-files` only picks names (setUpClass: pick, is_doc on each .md path by classify); "
        "it writes `changed` to the picked path in a scratch repository and opens no tracked file's text",
    ),
    ("docs/design/**", "tests/test_ci_rust_by_inputs.py"): (
        (),
        "a prefix pick() matches a tracked name against (doc_not_listed); the picked path is written in a scratch repository",
    ),
    ("crates/goatbuilder/src/**", "tests/test_ci_rust_by_inputs.py"): (
        (),
        "a prefix pick() matches a tracked name against (rust_source); the picked path is written in a scratch repository",
    ),
    ("ops/ci/**", "tests/test_ci_rust_by_inputs.py"): (
        ("ops/ci/doc-test-inputs.txt", "ops/ci/ansible-play-inputs.txt", "ops/ci/federation-job-inputs.txt",
         "ops/ci/peering-job-inputs.txt", "ops/ci/firewall-job-inputs.txt", "ops/ci/go-job-inputs.txt",
         "ops/ci/rust-job-inputs.txt", "ops/ci/changed-paths.py"),
        "run_classify copies these into its scratch repository (`ROOT / 'ops/ci' / f`); `ops/ci/` is also a pick() prefix",
    ),
    ("ops/**", "tests/test_bundle_binaries.py"): (
        (),
        "the copy of ops/ is read by the scripts the test runs on it (SCRIPT --root, goatlite-render.py), which are followed",
    ),
}
# The files a read of every tracked file reads only when their text matches:
# by the read's glob and the file reading, the pattern and why.
HOLDING = {
    ("**", "ops/ci/check-admin-stores-readers.py"): (
        # Each name built from two parts: this file names none of them (its check() would list it).
        r"(?<![A-Za-z0-9_])(?:portal" r"_registry|id_console" r"_onboard|id_console" r"_orgs)(?![A-Za-z0-9_])",
        "its check() reads the files naming one of the three old admin databases (NAMES); "
        "ops/ci/test_check_admin_stores_readers.py runs it on this repository",
    ),
    ("**", "ops/ci/check-slot-wal-cap-agrees.py"): (
        r"max_slot_wal" r"_keep_size",  # in two parts: this file does not state the cap
        "it judges the lines naming the setting in its SETTING, and the line after; "
        "ops/ci/test_check_slot_wal_cap_agrees.py runs it on this repository",
    ),
    ("**", "ops/scripts/generate-envrc-example.py"): (
        r"lookup\(\s*['\"]env['\"]|os\.environ|os\.getenv\(|os\.Getenv\(|\$\{[A-Z][A-Z0-9_]{3,}:[?-]",
        "scan() keeps the variables its PATTERNS match; tests/test_phase1_operator_inputs.py runs it on this repository",
    ),
    ("**", "tests/test_seed_platform_admin.py"): (
        r"goat_lab" r"_harness",  # in two parts: the test keeps a fixed list of the files holding it
        "its `git grep -l` of the lab-harness marker (the pattern) reads the files holding that word",
    ),
    ("**", "tests/test_enrollment_builds_carry_gofips140.py"): (
        r"cmd/",
        "its `git grep -lIE 'cmd/(BINARY|$|*/)'` reads the files holding `cmd/`",
    ),
    ("**", "ops/ci/check-saltlick-pin.py"): (
        r"(?i)usareur-af/salt" r"lick[:@]",  # in two parts: this file names no saltlick image
        "problems_in() judges the lines naming a saltlick image (IMAGE_REF) and copies of the pin's "
        "commit and digest. A bare copy of the commit or digest does not match this pattern, so it is not an "
        "input here: ci.yml's ops-ci-guards runs the check on every pull request, which covers it",
    ),
}
# A file that runs the decider steps of every workflow: ops/ci/local-gates-plan.py
# runs each job whose outputs another job reads, and each step whose outputs a
# later step's `if:` reads (run_decider), so what those steps name is followed.
RUNS_DECIDERS = {"ops/ci/local-gates-plan.py": "is_decider() and the inner steps it runs with run_decider()"}

# pytest: the rootdir's configuration files, and the names it collects.
PYTEST_CONFIG = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg", "setup.py")
PYTEST_FILES = ("test_*.py", "*_test.py")
PYTEST_DIR_FILES = ("conftest.py", "__init__.py")
NORECURSE = re.compile(r"^(?:.*\.egg|\..*|_darcs|build|CVS|dist|node_modules|venv|\{arch\})$")
# pytest options that take a value as the next argument.
PYTEST_VALUE_OPTS = {"-n", "-p", "-k", "-m", "-c", "-o", "-W", "--rootdir", "--ignore", "--ignore-glob",
                     "--deselect", "--junitxml", "--basetemp", "--confcutdir", "--maxfail", "--tb",
                     "--dist", "--numprocesses", "--import-mode", "--log-level"}
# A tool a reached file runs, and the configuration it reads at the root.
TOOL_CONFIG = {
    "shellcheck": (".shellcheckrc",),
    "yamllint": (".yamllint", ".yamllint.yaml", ".yamllint.yml"),
    "ansible-playbook": ("ansible.cfg",),
}
# The input derivations a test may run: what each opens is traced (derivation_reads).
DERIVATIONS = ("ops/ci/rust-inputs.py", "ops/ci/goatbuilder-pr-inputs.py", "ops/ci/vm-types-inputs.py",
               "ops/ci/bats-inputs.py", "ops/ci/python-inputs.py")

PYTEST_RX = re.compile(r"(?:\bpython3?\s+-m\s+pytest|(?<![\w./-])pytest)\b([^\n]*)")
BATS_RX = re.compile(r"(?:^|[\s;&|(])bats\s+([^\n;&|)]*)")
BATS_LOAD_RX = re.compile(r"""(?m)^\s*(?:load|bats_load_library)\s+["']?([^"'\s;]+)["']?""")
SYS_PATH_RX = re.compile(r"\bsys\.path\b|\bPYTHONPATH\b|\bsite\.addsitedir\b")
PY_FROM_RX = re.compile(r"^[ \t]*from[ \t]+(\.*)([A-Za-z_][\w.]*)?[ \t]+import[ \t]+(\([^)]*\)|[^\n#;]+)", re.M)
PY_IMPORT_RX = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*(?:\s+as\s+\w+)?(?:\s*,\s*[A-Za-z_][\w.]*(?:\s+as\s+\w+)?)*)", re.M)
PY_GIT_LIST_RX = re.compile(r"""\[\s*["']git["']\s*,((?:\s*(?:["'][^"'\n]*["']|[\w.()]+|\*\w+)\s*,)*?)\s*["'](grep|ls-files)["']\s*((?:,\s*(?:["'][^"'\n]*["']|[\w.()\[\]]+|\*\w+)\s*)*),?\s*\]""")
PY_BATS_LIST_RX = re.compile(r"""\[\s*["']bats["']\s*,([^\]]*)\]""")
SHELL_GIT_RX = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(grep|ls-files)\b([^\n;|&)]*)")


class Reads(GPI.Inputs):
    """ops/ci/goatbuilder-pr-inputs.py's walk, with the Python, pytest, Bats,
    tool and derivation rules above."""

    def __init__(self, tree, not_run, narrow, holding):
        super().__init__(tree, not_run, narrow, holding)
        self.import_dirs: set[str] = set()   # PYTHONPATH and the dirs pytest puts on sys.path
        self.tools: dict[str, set[str]] = {}  # tool -> files running it
        self.derivations: dict[str, set[str]] = {}
        self.deciders_run: set[str] = set()

    def decider_steps(self, by: str) -> None:
        """The steps a workflow planner runs: every job whose outputs another
        job reads, and every step whose outputs a later step's `if:` reads."""
        for wf_path in sorted(f for f in self.tree.files if re.match(r"\.github/workflows/[^/]+\.ya?ml$", f)):
            try:
                jobs = (yaml.safe_load(self.tree.text(wf_path)) or {}).get("jobs") or {}
            except yaml.YAMLError:
                continue
            for name, job in jobs.items():
                if not isinstance(job, dict):
                    continue
                decider = any(f"needs.{name}.outputs" in yaml.safe_dump(j) for j in jobs.values() if isinstance(j, dict))
                job_text = yaml.safe_dump(job.get("steps") or [])
                for st in job.get("steps") or []:
                    if not isinstance(st, dict) or not isinstance(st.get("run"), str):
                        continue
                    if decider or (st.get("id") and f"steps.{st['id']}.outputs" in job_text):
                        text = GPI.strip_shell(st["run"].replace("\\\n", " "))
                        self.paths_in(text, wf_path, [""])
                        self.git_reads(text, wf_path)

    def is_script(self, rel: str) -> bool:
        return rel.endswith(".bats") or super().is_script(rel)

    # A followed file: GPI's rules, then the ones of this script.
    def drain(self) -> None:
        while self.queue:
            f = self.queue.pop()
            here = posixpath.dirname(f)
            text = self.tree.text(f)
            first = text.splitlines()[0] if text else ""
            if f.endswith(".py") or (not f.endswith((".sh", ".bash", ".bats")) and "python" in first):
                self.python(f, here)
                code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            else:
                code = GPI.strip_shell(text).replace("\\\n", " ")
                self.paths_in(code, f, ["", here])
                self.git_reads(code, f)
                self.shell_extras(code, f, here)
            self.runs_plays(code, f, here)
            self.walks(code, f)
            self.runs_tools(code, f)
            while self.plays:
                self.ansible(*self.plays.pop())
        while self.plays:
            self.ansible(*self.plays.pop())

    def add(self, path, by, follow=True, runs_glob=False, walk=False):
        if (path, by) in READ_ONLY:
            follow = False
        if by in RUNS_DECIDERS and by not in self.deciders_run:
            self.deciders_run.add(by)
            self.decider_steps(by)
        if path in DERIVATIONS and (path, by) not in self.not_run:
            # What a derivation reads is traced by running it (finish), not
            # guessed from the literals of its own source.
            self.derivations.setdefault(path, set()).add(by)
            follow = False
        super().add(path, by, follow, runs_glob, walk)

    def shell_extras(self, code: str, f: str, here: str) -> None:
        # Bats: `load NAME` sources NAME.bash (or NAME) beside the .bats file.
        if f.endswith(".bats"):
            for m in BATS_LOAD_RX.finditer(code):
                name = m.group(1)
                name = re.sub(r"^\$\{?BATS_TEST_DIRNAME\}?/", "", name)
                self.add(GPI.resolve(self.tree, name + ".bash", [here]) or GPI.resolve(self.tree, name, [here]), f)
        for m in BATS_RX.finditer(code):
            self.bats(shlex_split(m.group(1)), f, [here, ""])

    def bats(self, args: list[str], by: str, bases: list[str]) -> None:
        """`bats [-r] PATH...`: a file runs; a directory runs its .bats files
        (with -r, those under it). Bats loads setup_suite.bash beside them."""
        rec = any(a in ("-r", "--recursive") for a in args)
        for a in args:
            if a.startswith("-") or not a:
                continue
            a = re.sub(r"^\$\{?(?:REPO_ROOT|REPO|ROOT|PWD|GITHUB_WORKSPACE)\}?/", "", a)
            r = GPI.resolve(self.tree, a.rstrip("/") or ".", bases)
            if r is None and a.rstrip("/") in self.tree.top and a.rstrip("/") in self.tree.dirs:
                r = a.rstrip("/") + "/**"
            if r is None:
                continue
            if r.endswith("/**"):
                d = r[:-3]
                glob = f"{d}/**/*.bats" if rec else f"{d}/*.bats"
                self.add(glob, by, follow=True, runs_glob=True, walk=True)
                self.add(f"{d}/setup_suite.bash", by, follow=True)
            elif r.endswith(".bats"):
                self.add(r, by)
                self.add(f"{posixpath.dirname(r)}/setup_suite.bash", by, follow=True)

    def git_reads(self, code: str, by: str) -> None:
        """GPI's (`git grep ... -- spec`), and `git ls-files spec...` with no
        `--`; with no pathspec at all, every tracked file."""
        super().git_reads(code, by)
        for m in SHELL_GIT_RX.finditer(code):
            if " -- " in m.group(2) + " ":
                continue
            self.git_specs(m.group(1), shlex_split(m.group(2)), by)

    def git_specs(self, verb: str, args: list[str], by: str) -> None:
        if verb == "ls-files" and any(a in ("-o", "--others") for a in args):
            return  # untracked files: no tracked file is read
        specs, pattern_seen = [], False
        it = iter(args)
        for a in it:
            if a in ("-e", "-f", "--exclude", "-x", "-X", "--format"):
                next(it, None)
                pattern_seen = pattern_seen or a in ("-e", "-f")
                continue
            if a.startswith("-") or a.startswith("$("):
                continue
            if verb == "grep" and not pattern_seen:
                pattern_seen = True
                continue
            specs.append(a)
        if not specs:
            self.add("**", by, follow=False, walk=True)  # every tracked file
            return
        for tok in specs:
            tok = tok.strip("'\"")
            if not tok or tok[0] in ":$" or tok.startswith("{"):
                continue
            spec = re.sub(r"(?<!\*)\*(?!\*)", "**", tok) if "*" in tok else tok
            if "*" in spec:
                if "/" not in spec.rstrip("*"):
                    spec = "**/" + spec.lstrip("*") if spec.startswith("**") else spec
                rx = GPI.glob_rx(spec)
                if any(rx.match(f) for f in self.tree.files):
                    self.add(spec, by, follow=False, walk=True)
            else:
                r = GPI.resolve(self.tree, spec, [""])
                if r is None and spec.rstrip("/") in self.tree.top and spec.rstrip("/") in self.tree.dirs:
                    r = spec.rstrip("/") + "/**"
                self.add(r, by, follow=False, walk=True)

    def runs_tools(self, code: str, by: str) -> None:
        for tool in TOOL_CONFIG:
            if re.search(r"(?<![\w.-])['\"]?" + re.escape(tool) + r"['\"]?(?![\w.-])", code):
                self.tools.setdefault(tool, set()).add(by)

    def python(self, f: str, here: str) -> None:
        tree = self.tree
        text = tree.text(f)
        strings, joins = GPI.python_strings(text)
        lines = text.splitlines()
        ups = [here]
        while ups[-1]:
            ups.append(posixpath.dirname(ups[-1]))
        dirs = {here} | self.import_dirs

        def runs(row: int) -> bool:
            line = lines[row - 1] if 0 < row <= len(lines) else ""
            return not GPI.PY_READ.search(line) or bool(GPI.PY_RUN.search(line))

        def on_path(row: int) -> bool:
            line = lines[row - 1] if 0 < row <= len(lines) else ""
            return bool(SYS_PATH_RX.search(line))

        temp_rows = scratch_rows(text, lines)
        strings = [(s, row) for s, row in strings if row not in temp_rows]
        joins = [(j, row) for j, row in joins if row not in temp_rows]
        for s, row in strings:
            if on_path(row):
                for b in ups:
                    r = GPI.resolve(tree, s, [b])
                    if r and r.endswith("/**"):
                        dirs.add(r[:-3])
                continue
            self.paths_in(s, f, ["", here], runs(row))
        for j, row in joins:
            for b in ups:
                r = GPI.resolve(tree, j, [b])
                if on_path(row):
                    if r and r.endswith("/**"):
                        dirs.add(r[:-3])
                    continue
                self.add(r, f, runs(row))
                if r and r.endswith("/**"):
                    dirs.add(r[:-3])
        # A variable put on sys.path: `sys.path.insert(0, str(HERE))`, with HERE bound above.
        for m in re.finditer(r"sys\.path\.(?:insert|append)\([^)]*?\b([A-Z_][A-Z0-9_]*|[a-z_]\w*)\)*\s*\)", text):
            name = m.group(1)
            binds = list(re.finditer(r"(?m)^\s*" + re.escape(name) + r"\s*=\s*(.+)$", text[:m.start()]))
            if binds:
                expr = binds[-1].group(1)
                parts = re.findall(r"""["']([^"']+)["']""", expr)
                if "__file__" in expr:
                    # Path(__file__).parent and os.path.dirname(__file__) are the file's
                    # directory; each further .parent or dirname, and parents[N], goes up.
                    up = (sum(int(x) for x in re.findall(r"parents\[(\d)\]", expr))
                          + max(0, len(re.findall(r"\.parent\b", expr)) - 1) + max(0, expr.count("dirname") - 1))
                    base = here
                    for _ in range(up):
                        base = posixpath.dirname(base)
                    d = posixpath.normpath(posixpath.join(base, *[p for p in parts if p not in (".", "")])) if parts else base
                    d = "" if d == "." else d
                    if d == "" or d in tree.dirs:
                        dirs.add(d)
        self.imports(f, text, here, dirs)
        # A sibling loaded by name: `Path(__file__).resolve().with_name("x.py")`.
        for m in re.finditer(r"""with_name\(\s*["']([^"'/]+)["']\s*\)""", text):
            self.add(GPI.resolve(tree, m.group(1), [here]), f)
        for m in PY_GIT_LIST_RX.finditer(text):
            args = re.findall(r"""["']([^"'\n]*)["']|(\*?\w[\w.()\[\]]*)""", m.group(3))
            toks = [a or ("$var" if b else "") for a, b in args]
            self.git_specs(m.group(2), [t for t in toks if t], f)
        for m in PY_BATS_LIST_RX.finditer(text):
            toks = re.findall(r"""["']([^"'\n]*)["']""", m.group(1))
            self.bats(toks, f, [here, ""])

    def imports(self, f: str, text: str, here: str, dirs: set[str]) -> None:
        mods = []
        for m in PY_FROM_RX.finditer(text):
            dots, mod, names = m.group(1), m.group(2) or "", m.group(3).strip("() \t\n").replace("\n", " ")
            if dots:
                base = here
                for _ in range(len(dots) - 1):
                    base = posixpath.dirname(base)
                for n in [x.strip().split()[0] for x in names.split(",") if x.strip() and x.strip() != "*"]:
                    mods.append(([base], f"{mod}.{n}" if mod else n))
                if mod:
                    mods.append(([base], mod))
            else:
                mods.append((sorted(dirs), mod))
                for n in [x.strip().split()[0] for x in names.split(",") if x.strip() and x.strip() != "*"]:
                    mods.append((sorted(dirs), f"{mod}.{n}"))
        for m in PY_IMPORT_RX.finditer(text):
            for name in m.group(1).split(","):
                mods.append((sorted(dirs), name.split()[0]))
        for bases, mod in mods:
            parts = mod.split(".")
            for d in bases:
                path = d
                for part in parts:
                    path = posixpath.join(path, part) if path else part
                    init = f"{path}/__init__.py"
                    if init in self.tree.files:
                        self.add(init, f)
                        continue
                    if f"{path}.py" in self.tree.files:
                        self.add(f"{path}.py", f)
                    break

    def plays_under(self, adir: str) -> None:
        """Every play and tasks file under a directory holding ansible.cfg, as a play."""
        for p in sorted(self.tree.under(adir)):
            if p.endswith((".yml", ".yaml")) and "/files/" not in p and "/templates/" not in p:
                self.play(p, adir if "/roles/" in p else posixpath.dirname(p))


TEMP_RX = re.compile(r"mkdtemp|TemporaryDirectory|tmp_path|tmpdir|gettempdir|mktemp|RUNNER_TEMP|TMPDIR")
JOIN_BASE_RX = re.compile(r"""([A-Za-z_][\w.]*)(?:\(\))?\s*/\s*[rbfu]?["']|\b(?:os\.path\.join|join|Path|PurePath|PurePosixPath)\(\s*([A-Za-z_][\w.]*)\s*,""")
MAKES_RX = re.compile(r"\.mkdir\(|\bmakedirs\(|\.write_(?:text|bytes)\(|\.touch\(|\.unlink\(|\brmtree\(|\.symlink_to\(")


def scratch_rows(text: str, lines: list[str]) -> set[int]:
    """The lines of a Python file whose paths are built on a temporary
    directory (every base a `/` chain or join() starts from is bound to
    mkdtemp, TemporaryDirectory, tmp_path, ...), or that only make, write or
    remove a path: a fixture tree the test builds, not a repository path."""
    memo: dict[str, bool] = {}

    def temp(name: str, depth: int = 0) -> bool:
        if name in memo:
            return memo[name]
        memo[name] = False
        if name in ("tmp_path", "tmpdir", "tmp_path_factory"):
            memo[name] = True
            return True
        if depth > 3:
            return False
        binds = re.findall(r"(?m)^\s*" + re.escape(name) + r"\s*(?::[^=\n]+)?=(?!=)\s*(.+)$", text)
        withs = re.findall(r"(?m)^.*\bas\s+" + re.escape(name) + r"\b.*$", text)
        exprs = binds + withs
        if not exprs:
            return False
        ok = True
        for e in exprs:
            if TEMP_RX.search(e):
                continue
            names = [n for n in re.findall(r"\b([A-Za-z_][\w.]*)\b", e) if n != name and not n[0].isupper() and n not in ("Path", "str", "os.path.join", "pathlib.Path")]
            if not (re.match(r"\s*(?:Path|pathlib\.Path|str|os\.path\.realpath|os\.path\.abspath)\(\s*([A-Za-z_][\w.]*)\s*\)\s*(?:\.resolve\(\))?\s*$", e)
                    and names and temp(names[0], depth + 1)):
                ok = False
                break
        memo[name] = ok
        return ok

    rows = set()
    for i, line in enumerate(lines, 1):
        bases = [a or b for a, b in JOIN_BASE_RX.findall(line)]
        bases = [b for b in bases if b not in ("os.path", "os")]
        if bases and all(temp(b) for b in bases):
            rows.add(i)
        elif MAKES_RX.search(line) and not GPI.PY_READ.search(line) and not GPI.PY_RUN.search(line) and "copy" not in line:
            rows.add(i)
    return rows


def shlex_split(s: str) -> list[str]:
    try:
        return shlex.split(s, comments=False)
    except ValueError:
        return s.split()


def ancestors(d: str) -> list[str]:
    out = []
    while d:
        out.append(d)
        d = posixpath.dirname(d)
    return out + [""]


def pytest_command(inp: Reads, args: list[str], by: str, collected: list[str]) -> None:
    """A pytest command: its positional paths collect, --ignore leaves out."""
    tree = inp.tree
    ignored, roots = set(), []
    it = iter(args)
    for a in it:
        if a in ("|", ";", "&&", "||") or a.startswith(("2>", ">", "<")) or a == "&":
            break
        if a.startswith("--ignore="):
            ignored.add(posixpath.normpath(a.split("=", 1)[1]))
            continue
        if a in PYTEST_VALUE_OPTS:
            v = next(it, "")
            if a == "--ignore":
                ignored.add(posixpath.normpath(v))
            continue
        if a.startswith("-"):
            continue
        roots.append(posixpath.normpath(a.split("::")[0]))
    for r in roots:
        if r in tree.files:
            if r not in ignored:
                inp.add(r, by)
                collected.append(r)
            dirs = ancestors(posixpath.dirname(r))
        elif r in tree.dirs or r == ".":
            d = "" if r == "." else r
            for pat in PYTEST_FILES + PYTEST_DIR_FILES:
                inp.add(f"{d}/**/{pat}" if d else f"**/{pat}", by, follow=False, walk=True)
            for f in sorted(tree.under(d) if d else tree.files):
                rel = f[len(d) + 1:] if d else f
                if any(NORECURSE.match(seg) for seg in rel.split("/")[:-1]):
                    continue
                name = posixpath.basename(f)
                if name == "conftest.py" or (name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))):
                    if f in ignored or any(f.startswith(i + "/") for i in ignored):
                        continue
                    inp.add(f, by)
                    if name != "conftest.py":
                        collected.append(f)
            dirs = ancestors(posixpath.dirname(d)) if d else []
        else:
            continue
        for a in dirs:
            for c in PYTEST_DIR_FILES:
                inp.add(posixpath.join(a, c), "pytest", follow=posixpath.join(a, c) in tree.files)
    for c in PYTEST_CONFIG:
        inp.add(c, "pytest", follow=False)


def basedir(tree, f: str) -> str:
    """The directory pytest's prepend import mode puts on sys.path for f."""
    d = posixpath.dirname(f)
    while d and f"{d}/__init__.py" in tree.files:
        d = posixpath.dirname(d)
    return d


def steps(inp: Reads, wf: dict, jobs, run_line) -> None:
    """Every step of the jobs: its local action, its paths, and run_line(text, bases) for each run."""
    tree = inp.tree
    missing = [j for j in jobs if j not in (wf.get("jobs") or {})]
    if missing:
        raise SystemExit(f"{WORKFLOW} has no job {', '.join(missing)}: a job was renamed or removed; "
                         "name the jobs the class runs in JOBS")
    for name, job in (wf.get("jobs") or {}).items():
        if name not in jobs:
            continue
        for step in job.get("steps", []) or []:
            wd = step.get("working-directory", "") or ""
            bases = ["", wd] if wd and "${{" not in wd else [""]
            uses = step.get("uses", "")
            if isinstance(uses, str) and uses.startswith("./"):
                action = posixpath.normpath(uses[2:])
                inp.add(GPI.resolve(tree, action, [""]), WORKFLOW, follow=False)
                for af in ("action.yml", "action.yaml"):
                    if f"{action}/{af}" in tree.files:
                        a = yaml.safe_load(tree.text(f"{action}/{af}")) or {}
                        for s in (a.get("runs", {}) or {}).get("steps", []) or []:
                            if isinstance(s.get("run"), str):
                                inp.paths_in(GPI.strip_shell(s["run"]), f"{action}/{af}", ["", action])
            texts = []
            for k, v in step.items():
                if k in ("name", "uses", "if"):
                    continue
                if isinstance(v, dict):
                    texts += [str(x) for x in v.values()]
                else:
                    texts.append(str(v))
            body = GPI.strip_shell("\n".join(texts).replace("\\\n", " "))
            run_line(body, bases)


def derive_into(repo: Path, why: dict | None = None) -> tuple[list[str], Reads]:
    tree = GPI.Tree(repo)
    inp = Reads(tree, NOT_RUN, NARROW, HOLDING)
    wf = yaml.safe_load(tree.text(WORKFLOW)) or {}
    inp.add(WORKFLOW, WORKFLOW, follow=False)
    collected: list[str] = []

    def run_line(body: str, bases: list[str]) -> None:
        rest = []
        for line in body.splitlines():
            m = re.search(r"\bexport\s+PYTHONPATH=[\"']?([^\"'\s]+)", line)
            if m:
                for p in m.group(1).split(":"):
                    p = re.sub(r"^\$\{?(?:PWD|GITHUB_WORKSPACE)\}?/?", "", p)
                    if p in tree.dirs:
                        inp.import_dirs.add(p)
                        inp.add(f"{p}/sitecustomize.py", "python", follow=True)
                continue
            pm = PYTEST_RX.search(line)
            if pm:
                pytest_command(inp, shlex_split(pm.group(1)), WORKFLOW, collected)
                line = line[:pm.start()]
            rest.append(line)
        text = "\n".join(rest)
        inp.paths_in(text, WORKFLOW, bases)
        inp.git_reads(text, WORKFLOW)

    steps(inp, wf, JOBS, run_line)
    inp.import_dirs |= {basedir(tree, f) for f in collected}
    inp.drain()
    finish(inp, repo, skip="ops/ci/python-inputs.py")
    if why is not None:
        why.update(inp.named)
        for d in WHOLE:  # a WHOLE directory is named by whatever names a file in it
            bys = {b for p, v in inp.named.items() if p.startswith(d + "/") for b in v}
            if bys:
                why[f"{d}/**"] = bys
    return collapse(sorted(inp.named)), inp


# Directories the tests read many files of, printed whole (see WHOLE above).
WHOLE = ("ops/snitch",)


def collapse(paths: list[str]) -> list[str]:
    """WHOLE directories printed as `dir/**`, then GPI's collapse, then every
    path a printed glob other than `**` matches left out."""
    paths = sorted({next((f"{d}/**" for d in WHOLE if p.startswith(d + "/")), p) for p in paths})
    paths = GPI.collapse(paths)
    globs = [GPI.glob_rx(p) for p in paths if "*" in p and p != "**"]
    return [p for p in paths if "*" in p or not any(rx.match(p) for rx in globs)]


def finish(inp: Reads, repo: Path, skip: str | None = None) -> None:
    """The rules that act on what the walk reached, until nothing more is
    reached: tools' configuration, plays under a directory printed whole, and
    what the derivations reached open."""
    tree = inp.tree
    size = -1
    while size != len(inp.named):
        size = len(inp.named)
        if "ansible-playbook" in inp.tools:
            for adir in inp.ansible_dirs:
                if any(posixpath.join(adir, "ansible.cfg").startswith(p[:-2]) for p in inp.named if p.endswith("/**")):
                    inp.plays_under(adir)
            while inp.plays:
                inp.ansible(*inp.plays.pop())
            inp.drain()
        for tool, cfgs in TOOL_CONFIG.items():
            for c in cfgs:
                for by in sorted(inp.tools.get(tool, ()))[:1]:
                    inp.add(c, by, follow=False)
        for d, bys in sorted(inp.derivations.items()):
            if d == skip or d not in tree.files:
                continue
            for p in derivation_reads(d, repo):
                if p in tree.files:
                    inp.add(p, d, follow=False)
        inp.drain()


_DERIVED: dict[tuple[str, str], set[str]] = {}


def derivation_reads(d: str, repo: Path) -> set[str]:
    """The files a derivation opens when it runs on repo: its `derive(repo)`
    run here, every open() and Path.read_text() under repo recorded."""
    key = (d, str(repo))
    if key in _DERIVED:
        return _DERIVED[key]
    _DERIVED[key] = set()
    # A derivation that reaches itself, here or in a derivation it runs, adds
    # nothing more. The ones running are kept on the io module, which every
    # copy of this code loaded in this process shares (derivations run in-process).
    running = getattr(io, "python_inputs_tracing", None)
    if running is None:
        running = io.python_inputs_tracing = set()
    if d in running:
        return set()
    root = Path(repo).resolve()
    script = root / d
    if not script.is_file():
        return set()
    reads: set[str] = set()
    # Files opened inside a HOLDING test (Inputs.add on a HOLDING key), kept
    # apart: such a file counts only when its text holds the pattern. The
    # pattern being tested is kept on the io module, so a derivation run inside
    # this one (with its own copy of this code) marks its reads for this one too.
    holding: dict[str, list[str]] = {}
    real_open, real_io_open = builtins.open, io.open

    def traced(file, *a, **kw):
        try:
            p = Path(file).resolve() if isinstance(file, (str, os.PathLike)) else None
            if p is not None and p.is_relative_to(root) and p.is_file():
                rel = p.relative_to(root).as_posix()
                pattern = getattr(io, "python_inputs_holding", None)
                if pattern is None:
                    reads.add(rel)
                else:
                    holding.setdefault(rel, []).append(pattern)
        except (OSError, ValueError, TypeError):
            pass
        return real_open(file, *a, **kw)

    builtins.open = io.open = traced
    running.add(d)
    try:
        spec = importlib.util.spec_from_file_location("derivation_" + re.sub(r"\W", "_", d), script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        inputs = getattr(getattr(mod, "GPI", mod), "Inputs", None)
        if inputs is not None:
            real_add = inputs.add

            def add(self, path, by, *a, **kw):
                hold = (self.holding or {}).get((path, by))
                if not hold or getattr(io, "python_inputs_holding", None) is not None:
                    return real_add(self, path, by, *a, **kw)
                io.python_inputs_holding = hold[0]
                try:
                    return real_add(self, path, by, *a, **kw)
                finally:
                    io.python_inputs_holding = None
            inputs.add = add
        mod.derive(root)
    except Exception as e:  # a derivation that fails reads at least its own source
        print(f"python-inputs: {d}: {e}", file=sys.stderr)
    finally:
        builtins.open, io.open = real_open, real_io_open
        running.discard(d)
    for f, patterns in holding.items():
        if f not in reads:
            text = (root / f).read_text(encoding="utf-8", errors="replace")
            if any(re.search(pat, text) for pat in patterns):
                reads.add(f)
    # The modules it loads beside itself (spec_from_file_location reads them without open()).
    for m in re.finditer(r"""with_name\(\s*["']([^"'/]+)["']\s*\)""", script.read_text()):
        reads.add(posixpath.join(posixpath.dirname(d), m.group(1)))
    reads.add(d)
    _DERIVED[key] = reads
    return reads


def derive(repo: Path, why: dict | None = None) -> list[str]:
    return derive_into(repo, why)[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--why", help="print the files that name this path")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help=f"replace {LIST} with the list")
    mode.add_argument("--check", action="store_true", help=f"exit 1 when {LIST} is not the list")
    a = ap.parse_args()
    why: dict = {}
    out = derive(Path(a.repo), why)
    if a.why:
        for by in sorted(why.get(a.why, ())):
            print(by)
        return 0 if a.why in why else 1
    if a.write:
        (Path(a.repo) / LIST).write_text(LIST_HEADER + "".join(f"{p}\n" for p in out))
        return 0
    if a.check:
        f = Path(a.repo) / LIST
        have = [ln.strip() for ln in f.read_text().splitlines()
                if ln.strip() and not ln.startswith("#")] if f.is_file() else []
        if have == out:
            print(f"python-inputs: {LIST} is current ({len(out)} paths)")
            return 0
        for p in sorted(set(out) - set(have)):
            print(f"python-inputs: add {p} (named by: {', '.join(sorted(why.get(p, ()))) or 'a job step'})")
        for p in sorted(set(have) - set(out)):
            print(f"python-inputs: drop {p}")
        print(f"python-inputs: {LIST} is stale; run python3 ops/ci/python-inputs.py --write", file=sys.stderr)
        return 1
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
