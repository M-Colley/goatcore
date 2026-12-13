#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""bats-inputs.py: the repository files ci.yml's bats-bash32 job reads, derived from the code.

ci.yml runs `bats-bash32` on every pull request that changes more than
documents (`bats` follows the `code` condition of its `changes` job).
docs/design/ci-economy.md, change 1, runs it on a pull request only when the
change touches one of its inputs; that is safe only if the list names every
file the job reads. This script derives that list from the code, with the
walk of ops/ci/python-inputs.py (itself ops/ci/goatbuilder-pr-inputs.py's
scripts, plays, walks and git pathspecs, with Python imports, commands in
Python lists and tools' configuration):

  - every step of the job, the local action it uses and every script and
    path a step names (ops/ci/build-bash32.sh, the key of the Bash cache,
    ops/ci/install-bats.sh, ops/ci/check-bats-bash32.sh,
    ops/ci/check-goatbuilder-tests-leave-home.sh);
  - `bats DIR` runs the `.bats` files directly in DIR (with `-r`, under it),
    printed as a glob so a new Bats file is an input too, and Bats loads
    `setup_suite.bash` beside them (listed whether or not it exists); every
    Bats file is followed as shell: what it sources, runs and names, its
    `load NAME` (NAME.bash beside it), the scripts and Python files those
    reach, recursively.

ci.yml itself is an input. The merge queue and pushes to main run the job in
full whatever this list says (docs/design/ci-economy.md); this list is for a
pull request's run.

NOT_RUN names the branches no run of the job takes, each by the path and the
file that names it there, with the code that decides it; the path is left out
only where that file names it. NARROW (directories named whole, read in
part) and HOLDING (reads of every file that keep only the files whose text
matches) are this file's with ops/ci/python-inputs.py's, by the same keys;
READ_ONLY is ops/ci/python-inputs.py's.

Paths are printed relative to the repository root, one per line, sorted, with
every path a printed `dir/**` or glob covers left out; tests/test_bats_inputs.py
checks the list against the sources.

Usage:
  bats-inputs.py [--repo DIR] [--why PATH]

--why PATH prints the files that name PATH.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import yaml


def _load(name: str, file: str):
    path = Path(__file__).resolve().with_name(file)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PI = _load("python_inputs", "python-inputs.py")
GPI = PI.GPI

WORKFLOW = ".github/workflows/ci.yml"
JOBS = ("bats-bash32",)
NOT_RUN: dict[tuple[str, str], str] = {
    ("**", "ops/ci/check-no-identity-spillage.sh"):
        "its tree mode lists the repository it runs in; tests/check-no-identity-spillage.bats runs it only in "
        "a temporary repository (init_sandbox_repo, cd \"$repo\")",
    ("ops/**", "ops/ci/check-bash-portability.sh"):
        "its sweep of ops/ runs with no argument; tests/check-bash-portability.bats runs it on a named file "
        "or in a temporary repository it builds",
}
NARROW: dict[tuple[str, str], tuple] = {
    ("**", "tests/one-role-route.bats"): (
        (),
        "e2e_clone copies every tracked file into a fresh repository; what reads the copy is "
        "ops/scripts/ansible-preflight.sh run there, which is followed",
    ),
}
HOLDING = {
    ("**", "tests/build.bats"): (
        # Ma1tFurnac[3]: written so this file does not hold the word build.bats scans for.
        r"Ma1tFurnac[3]|cfut_[A-Za-z0-9]|AKIA[A-Z0-9]{16}|-----BEGIN (?:RSA |EC )?PRIVATE KEY",
        "scan_for_credentials greps every tracked file for these credential shapes",
    ),
}


def derive_into(repo: Path, why: dict | None = None):
    tree = GPI.Tree(repo)
    inp = PI.Reads(tree, {**PI.NOT_RUN, **NOT_RUN}, {**PI.NARROW, **NARROW}, {**PI.HOLDING, **HOLDING})
    wf = yaml.safe_load(tree.text(WORKFLOW)) or {}
    inp.add(WORKFLOW, WORKFLOW, follow=False)

    def run_line(body: str, bases: list[str]) -> None:
        rest = []
        for line in body.splitlines():
            m = PI.BATS_RX.search(line)
            if m:
                inp.bats(PI.shlex_split(m.group(1)), WORKFLOW, bases)
                line = line[:m.start()]
            rest.append(line)
        text = "\n".join(rest)
        inp.paths_in(text, WORKFLOW, bases)
        inp.git_reads(text, WORKFLOW)

    PI.steps(inp, wf, JOBS, run_line)
    inp.drain()
    PI.finish(inp, repo, skip="ops/ci/bats-inputs.py")
    if why is not None:
        why.update(inp.named)
    return PI.collapse(sorted(inp.named)), inp


def derive(repo: Path, why: dict | None = None) -> list[str]:
    return derive_into(repo, why)[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--why", help="print the files that name this path")
    a = ap.parse_args()
    why: dict = {}
    out = derive(Path(a.repo), why)
    if a.why:
        for by in sorted(why.get(a.why, ())):
            print(by)
        return 0 if a.why in why else 1
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
