#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""rust-inputs.py: the repository files ci.yml's Rust jobs read, derived from the code.

ci.yml runs its Rust jobs (`rust`, `rust-build`, `rust-test`) on every pull
request that changes more than documents. docs/design/ci-economy.md, change 1,
runs them on a pull request only when the change touches one of their inputs;
that is safe only if the list names every file the jobs read, the files the
Rust sources name included. This script derives that list from the code, with
the derivation of ops/ci/goatbuilder-pr-inputs.py applied to those three jobs:

  - every step of the three jobs, every script they run (ops/tutorials/check.sh,
    ops/ci/check-i18n-embed-fl-floor.sh, ...) and every path those name;
  - both Cargo workspaces the steps build and test with `--workspace` (the one
    at the repository root and `crates/`): each member, its path dependencies
    and dev-dependencies, and the `[patch]` copies each Cargo.lock builds, each
    crate directory whole; each Cargo.toml up to its workspace root, both
    Cargo.lock files, the `.cargo` configuration and `rust-toolchain` files;
  - in every crate of that closure, every `include_str!`, `include_bytes!` and
    `include!` target and `#[folder]`, and every repository path a string
    literal names in `src/`, `build.rs` and the test targets (`--workspace`
    runs all of them), with the scripts, plays, walks and git pathspecs the
    test targets reach, as ops/ci/goatbuilder-pr-inputs.py describes.

ci.yml itself is an input. The merge queue and pushes to main run the jobs in
full whatever this list says (docs/design/ci-economy.md); this list is for a
pull request's run.

NOT_RUN names the branches no run of the three jobs takes, each by the path
and the file that names it there, with the code that decides it; the path is
left out only where that file names it. NARROW is shared with
ops/ci/goatbuilder-pr-inputs.py: the directories a file names whole but reads
only some files of, by the directory and the file. HOLDING names the walks
that read only the files whose text matches a pattern, by the walk's glob and
the file walking: doc_configs.rs validates the yaml blocks holding
`schema: goatbuilder/v1`, so the documents holding that line are inputs, the
same rule ops/ci/check-doc-test-inputs.py keeps ci.yml's `is_doc` to.

Paths are printed relative to the repository root, one per line, sorted, with
every path a printed `dir/**` covers left out; tests/test_rust_inputs.py
checks the list against the sources.

Usage:
  rust-inputs.py [--repo DIR] [--why PATH]

--why PATH prints the files that name PATH.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

WORKFLOW = ".github/workflows/ci.yml"
JOBS = ("rust", "rust-build", "rust-test")
NOT_RUN: dict[tuple[str, str], str] = {}
# The files a walk reads only when their text matches: by the walk's glob and
# the file walking, the pattern and why.
HOLDING = {
    ("docs/**/*.md", "crates/goatbuilder/tests/doc_configs.rs"): (
        r"(?m)^[ \t]*schema: goatbuilder/v1[ \t]*$",
        "it validates only the yaml blocks that hold the line `schema: goatbuilder/v1` (SCHEMA_LINE)",
    ),
}


def _derivation():
    path = Path(__file__).resolve().with_name("goatbuilder-pr-inputs.py")
    spec = importlib.util.spec_from_file_location("goatbuilder_pr_inputs", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GPI = _derivation()
NARROW = GPI.NARROW


def derive(repo: Path, why: dict | None = None) -> list[str]:
    return GPI.derive_jobs(repo, WORKFLOW, lambda name: name in JOBS, why, NOT_RUN, NARROW, HOLDING)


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
