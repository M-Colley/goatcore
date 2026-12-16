#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""rust-affected-crates.py: which tools-workspace packages rust-build archives for a change.

docs/design/ci-economy.md, change 2. ci.yml's `changes` job pipes a pull
request's or a queue entry's changed files to this script when the Rust jobs
run, and rust-build archives (and rust-test runs) the tests of the packages it
prints, not the whole crates/ workspace.

Each changed file that is a Rust job input (ops/ci/rust-job-inputs.txt) is
looked up in ops/ci/rust-crate-closure.txt, which ops/ci/rust-inputs.py derives
from the code: the longest directory that holds the file gives the packages to
test, `-` none, `*` the whole workspace. A Rust input under none of those
directories (a lock file, a toolchain file, ci.yml, a document or script the
tests read) means the whole workspace.

Prints one line:
  --workspace         archive every package
  none                no tools package is affected (the relay workspace only)
  -p <a> -p <b> ...   the packages, sorted

Changed files on stdin, one per line. Any failure to read the lists prints
--workspace: a selection that cannot be made runs everything.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUTS = "ops/ci/rust-job-inputs.txt"
CLOSURE = "ops/ci/rust-crate-closure.txt"


def _changed_paths():
    spec = importlib.util.spec_from_file_location("changed_paths", Path(__file__).with_name("changed-paths.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_closure(text: str) -> list[tuple[str, list[str]]]:
    out = []
    for ln in text.splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        d, *pkgs = ln.split()
        out.append((d, pkgs))
    return sorted(out, key=lambda e: len(e[0]), reverse=True)


def select(files: list[str], patterns, closure: list[tuple[str, list[str]]], cp) -> str:
    pkgs: set[str] = set()
    for f in files:
        if not cp.matches([f], patterns):
            continue
        hit = next((p for d, p in closure if f == d or f.startswith(d + "/")), None)
        if hit is None or "*" in hit:
            return "--workspace"
        pkgs |= {p for p in hit if p != "-"}
    if not pkgs:
        return "none"
    return " ".join(f"-p {p}" for p in sorted(pkgs))


def self_test() -> int:
    cp = _changed_paths()
    pats = cp.globs("crates/**\ngoat-relay/**\nCargo.lock\ndocs/tutorials/**\n")
    closure = read_closure("crates/a a b\ncrates/b b\ncrates/w *\ngoat-relay -\n")
    cases = [
        ("a crate's file", ["crates/b/src/lib.rs"], "-p b"),
        ("a dependency's file", ["crates/a/src/lib.rs"], "-p a -p b"),
        ("the relay workspace only", ["goat-relay/src/main.rs"], "none"),
        ("a lock file", ["crates/b/src/lib.rs", "Cargo.lock"], "--workspace"),
        ("an input under no package", ["docs/tutorials/00.md"], "--workspace"),
        ("a directory marked whole", ["crates/w/x.rs"], "--workspace"),
        ("a file no Rust job reads", ["ops/x.py"], "none"),
    ]
    bad = 0
    for what, files, want in cases:
        got = select(files, pats, closure, cp)
        if got != want:
            print(f"[self-test FAIL] {what}: {got!r}, want {want!r}")
            bad += 1
    print(f"[self-test {'ok' if not bad else 'FAIL'}] {len(cases)} cases")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    try:
        cp = _changed_paths()
        patterns = cp.globs((ROOT / INPUTS).read_text())
        closure = read_closure((ROOT / CLOSURE).read_text())
    except (OSError, ValueError, SyntaxError) as e:
        print(f"rust-affected-crates: cannot read the lists ({e}): the whole workspace", file=sys.stderr)
        print("--workspace")
        return 0
    files = [ln.strip() for ln in sys.stdin if ln.strip()]
    print(select(files, patterns, closure, cp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
