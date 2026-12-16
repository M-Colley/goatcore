#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""goatbuilder-pr-tests.py: the Rust tests goatbuilder-pr.yml runs, so that
ci.yml's rust-test does not run them a second time on the same pull request.

goatbuilder-pr.yml's `host` job runs `cargo test` on goatbuilder's library,
binaries and named test targets, and on whole packages it depends on, whenever
its `changes` job matches the pull request (its PATHS) and its `scope` job
answers `full` (ops/ci/goatbuilder-pr-scope.sh). ci.yml's rust-test runs the
same tests from the `--workspace` archive. docs/design/ci-economy.md, change 3:
on a pull request where goatbuilder-pr's host job runs in full, rust-test
leaves those tests out; the merge queue and pushes to main run the whole
workspace.

The list is read from goatbuilder-pr.yml and committed as
ops/ci/goatbuilder-pr-tests.txt, because ci.yml's `changes` and `rust-test`
jobs have no YAML reader. Its lines:

  path <glob>                      one line of the changes job's PATHS, verbatim
  test <package> all               `cargo test -p <package>` with no target named
  test <package> lib | bins        `--lib`, `--bins`
  test <package> test <target>     `--test <target>`

Only the host job's steps that run in full scope (`if: env.FULL == 'true'`)
count; the documents-only step runs one target and nothing is left out for it.

Usage:
  goatbuilder-pr-tests.py --write | --check     (needs PyYAML)
  goatbuilder-pr-tests.py --runs-full           true when goatbuilder-pr's host
                                                job runs in full on this pull
                                                request (pull_request checkout)
  goatbuilder-pr-tests.py --filter              the nextest filterset of the tests
  goatbuilder-pr-tests.py --filter --packages="-p a -p b"
                                                only those packages' tests (ci.yml's
                                                tools output; --workspace keeps all)
  goatbuilder-pr-tests.py --self-test

--check exits 1 when the committed file is not what goatbuilder-pr.yml says
(ci.yml's ops-ci-guards runs it on every pull request), so a target added to
goatbuilder-pr.yml, or a PATHS line changed, fails its own pull request.
--runs-full prints `false` on any error: rust-test then runs every test.
"""
from __future__ import annotations

import argparse
import importlib.util
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ".github/workflows/goatbuilder-pr.yml"
LIST = "ops/ci/goatbuilder-pr-tests.txt"
LIST_HEADER = (
    "# The tests goatbuilder-pr.yml's host job runs in full scope, and the paths its\n"
    "# changes job matches. Written by ops/ci/goatbuilder-pr-tests.py --write;\n"
    "# ci.yml's ops-ci-guards job runs --check on every pull request.\n"
)


def cargo_tests(run: str) -> list[tuple[str, str, str]]:
    """(package, kind, target) for each `cargo test` command in a step's run text."""
    out = []
    for line in run.replace("\\\n", " ").splitlines():
        if "cargo test" not in line:
            continue
        words = shlex.split(line.split("cargo test", 1)[1].split("|")[0].split("2>&1")[0])
        if "--" in words:
            words = words[: words.index("--")]
        packages, targets, i = [], [], 0
        while i < len(words):
            w = words[i]
            if w in ("-p", "--package"):
                packages.append(words[i + 1]); i += 2; continue
            if w == "--test":
                targets.append(("test", words[i + 1])); i += 2; continue
            if w in ("--lib", "--bins"):
                targets.append((w[2:], "")); i += 1; continue
            if w in ("--locked", "--release", "--no-fail-fast", "-q", "--quiet"):
                i += 1; continue
            raise ValueError(f"cargo test argument this script does not know: {w!r} in {line.strip()!r}")
        if not packages:
            raise ValueError(f"cargo test without -p: {line.strip()!r}")
        for p in packages:
            out += [(p, k, t) for k, t in targets] if targets else [(p, "all", "")]
    return out


def derive(wf: dict) -> list[str]:
    paths = wf["jobs"]["changes"]["steps"]
    env = next(s["env"] for s in paths if s.get("id") == "decide")
    lines = [f"path {l.strip()}" for l in env["PATHS"].splitlines() if l.strip()]
    tests = []
    for s in wf["jobs"]["host"]["steps"]:
        if s.get("if") == "env.FULL == 'true'" and "cargo test" in s.get("run", ""):
            for t in cargo_tests(s["run"]):
                if t not in tests:
                    tests.append(t)
    lines += [f"test {p} {k}" + (f" {t}" if t else "") for p, k, t in tests]
    return lines


def read_list(root: Path) -> tuple[list[str], list[tuple[str, ...]]]:
    paths, tests = [], []
    for l in (root / LIST).read_text().splitlines():
        if l.startswith("path "):
            paths.append(l[5:])
        elif l.startswith("test "):
            tests.append(tuple(l[5:].split()))
    return paths, tests


def only(tests, packages: str | None):
    """The list's tests of the packages rust-build archived: `packages` is ci.yml's
    `tools` output (`--workspace`, `none` or `-p <a> -p <b>`); None keeps all."""
    if packages is None or packages.strip() in ("", "--workspace"):
        return list(tests)
    keep = set(packages.split()) - {"-p", "none"}
    return [t for t in tests if t[0] in keep]


def filterset(tests) -> str:
    """The nextest filterset matching every test of the list."""
    whole = [p for p, k, *_ in tests if k == "all"]
    parts = [f"package(={p})" for p in whole]
    by_pkg: dict[str, list[str]] = {}
    for p, k, *t in tests:
        if p in whole or k == "all":
            continue
        by_pkg.setdefault(p, []).append(
            {"lib": "kind(lib)", "bins": "kind(bin)"}.get(k) or f"(kind(test) & binary(={t[0]}))")
    parts += [f"(package(={p}) & ({' | '.join(sel)}))" for p, sel in by_pkg.items()]
    return " | ".join(parts)


def runs_full(root: Path) -> bool:
    """goatbuilder-pr's changes job says run=true and its scope job says full."""
    spec = importlib.util.spec_from_file_location("changed_paths", root / "ops/ci/changed-paths.py")
    cp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp)
    paths, _ = read_list(root)
    files = cp.changed_files("pull_request", "")
    if files is None or not cp.matches(files, cp.globs("\n".join(paths))):
        return False
    d = subprocess.run(["git", "diff", "--name-status", "HEAD^1", "HEAD"], cwd=root,
                       capture_output=True, text=True, check=True).stdout
    scope = subprocess.run(["bash", str(root / "ops/ci/goatbuilder-pr-scope.sh")], input=d,
                           cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    return scope == "full"


def self_test() -> int:
    run = (
        "cargo test --locked -p goatbuilder --lib --bins --test cli_golden --test tutor\n"
        "cargo test --locked -p goat-fun -p goat-federation\n"
        "set -o pipefail\n"
        "cargo test --locked -p goatbuilder --test flows -- --nocapture 2>&1 | tee /tmp/flows.log\n"
        'PATH="$X:$PATH" GOAT_X=1 cargo test --locked -p goatbuilder --test goat_get\n'
        "(cd crates && cargo build --locked -p goat-cli)\n"
    )
    got = cargo_tests(run)
    want = [("goatbuilder", "lib", ""), ("goatbuilder", "bins", ""),
            ("goatbuilder", "test", "cli_golden"), ("goatbuilder", "test", "tutor"),
            ("goat-fun", "all", ""), ("goat-federation", "all", ""),
            ("goatbuilder", "test", "flows"), ("goatbuilder", "test", "goat_get")]
    assert got == want, got
    f = filterset([tuple(x for x in t if x) for t in want])
    assert f == ("package(=goat-fun) | package(=goat-federation) | (package(=goatbuilder) & "
                 "(kind(lib) | kind(bin) | (kind(test) & binary(=cli_golden)) | "
                 "(kind(test) & binary(=tutor)) | (kind(test) & binary(=flows)) | "
                 "(kind(test) & binary(=goat_get))))"), f
    tests = [tuple(x for x in t if x) for t in want]
    assert only(tests, "--workspace") == tests
    assert only(tests, "-p goat-fun -p goat-cli") == [("goat-fun", "all")], only(tests, "-p goat-fun -p goat-cli")
    assert only(tests, "-p goat-cli") == [] and filterset([]) == ""
    for bad in ("cargo test --locked -p goatbuilder --features x", "cargo test --locked --test a"):
        try:
            cargo_tests(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    print("[self-test ok] 4 cases")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    m = ap.add_mutually_exclusive_group(required=True)
    for f in ("--write", "--check", "--runs-full", "--filter", "--self-test"):
        m.add_argument(f, action="store_true")
    ap.add_argument("--packages", help="with --filter: only these packages (ci.yml's tools output)")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.runs_full:
        try:
            print("true" if runs_full(ROOT) else "false")
        except Exception as e:  # any doubt: rust-test runs every test
            print(f"goatbuilder-pr-tests: {e}: answering false", file=sys.stderr)
            print("false")
        return 0
    if a.filter:
        print(filterset(only(read_list(ROOT)[1], a.packages)))
        return 0
    import yaml
    lines = derive(yaml.safe_load((ROOT / WORKFLOW).read_text()))
    text = LIST_HEADER + "".join(f"{l}\n" for l in lines)
    if a.write:
        (ROOT / LIST).write_text(text)
        return 0
    have = (ROOT / LIST).read_text() if (ROOT / LIST).exists() else ""
    if have == text:
        print(f"goatbuilder-pr-tests: {LIST} is current ({len(lines)} lines)")
        return 0
    old = [l for l in have.splitlines() if not l.startswith("#")]
    for l in lines:
        if l not in old:
            print(f"  add  {l}", file=sys.stderr)
    for l in old:
        if l not in lines:
            print(f"  drop {l}", file=sys.stderr)
    print(f"goatbuilder-pr-tests: {LIST} is stale; run python3 ops/ci/goatbuilder-pr-tests.py --write",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
