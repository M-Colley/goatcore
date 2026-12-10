#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""measure.py: run goatcore's Python tests under coverage.py and write the
JSON report crap.py reads.

Three kinds of test run here, as CI runs them:
  - pytest files (every test_*.py pytest collects), with one coverage context per test;
  - script-style test files (test_*.py pytest collects nothing from; CI runs them
    with `python3 FILE`), one context per file;
  - guard scripts with a built-in self-test (ops/ci/*.py that take --self-test).
Subprocesses the tests start are measured too (coverage's `patch = subprocess`).

usage:
  measure.py all     --out COV.json [-n N]
  measure.py changed --base REF --out COV.json [-n N]

`changed` runs only the tests that bear on the .py files changed against REF:
a changed test file itself; for a changed source file, its scope's tests
(quality.toml), every test file that names the file, and the file's own
--self-test. Files under [measure] skip in quality.toml are not run (each has
its reason there).
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = tomllib.loads((HERE / "quality.toml").read_text())
RCFILE = HERE / "coveragerc"
TEST_FILE = re.compile(r"(^|/)test_[^/]*\.py$")


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def skipped() -> set[str]:
    return set(CONFIG.get("measure", {}).get("skip", {}))


def test_files(root: Path) -> list[str]:
    return [p for p in git("ls-files", "*.py", cwd=root).splitlines()
            if TEST_FILE.search(p) and not p.startswith("crates/") and p not in skipped()]


def self_test_scripts(root: Path) -> list[str]:
    out = []
    for p in git("ls-files", "ops/ci/*.py", cwd=root).splitlines():
        if TEST_FILE.search(p) or p in skipped():
            continue
        if re.search(r"""["']--self-test["']""", (root / p).read_text(encoding="utf-8", errors="replace")):
            out.append(p)
    return out


def pytest_collected(root: Path, files: list[str], env: dict) -> set[str]:
    if not files:
        return set()
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                        "--continue-on-collection-errors", *files], cwd=root, env=env, capture_output=True, text=True)
    return {line.split("::", 1)[0] for line in r.stdout.splitlines() if "::" in line}


def env_for(root: Path, data_dir: Path) -> dict:
    env = dict(os.environ)
    env["COVERAGE_RCFILE"] = str(RCFILE)
    env["COVERAGE_FILE"] = str(data_dir / ".coverage")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(root / p) for p in CONFIG["measure"].get("pythonpath", [])]
                                               + [env.get("PYTHONPATH", "")]))
    return env


def root_of(test: str) -> str:
    """The pytest root a test file runs under: tests/, ops/<component>/, or its top directory.
    pytest runs once per root, as CI does: test files of the same name in two roots collide."""
    parts = test.split("/")
    return "tests" if parts[0] == "tests" else "/".join(parts[:2]) if parts[0] == "ops" else parts[0]


def run(root: Path, tests: list[str], selftests: list[str], out: Path, workers: int) -> int:
    data_dir = Path(tempfile.mkdtemp(prefix="measure-"))
    env = env_for(root, data_dir)
    by_root: dict[str, list[str]] = {}
    for t in tests:
        by_root.setdefault(root_of(t), []).append(t)
    scripts: list[str] = []
    failed = []
    for name, files in sorted(by_root.items()):
        collected = pytest_collected(root, files, env)
        scripts += [t for t in files if t not in collected]
        if not collected:
            continue
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors",
               "--cov", f"--cov-config={RCFILE}", "--cov-context=test", "--cov-report=", "--cov-append",
               *(["-n", str(workers)] if workers > 1 else []), *sorted(collected)]
        print(f"measure: {name}: {len(collected)} pytest files", flush=True)
        r = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True)
        print("   ", (r.stdout.strip().splitlines() or [""])[-1], flush=True)
        if r.returncode not in (0, 1):
            failed.append(f"pytest {name} (exit {r.returncode})")
    for kind, files, extra in (("script", scripts, []), ("selftest", selftests, ["--self-test"])):
        print(f"measure: {len(files)} {kind} runs", flush=True)
        for f in files:
            try:
                r = subprocess.run([sys.executable, "-m", "coverage", "run", f"--context={kind}:{f}", f, *extra],
                                   cwd=root, env=env, capture_output=True, text=True, timeout=900,
                                   stdin=subprocess.DEVNULL)
                if r.returncode != 0:
                    failed.append(f"{kind} {f} (exit {r.returncode})")
            except subprocess.TimeoutExpired:
                failed.append(f"{kind} {f} (over 900 s)")
    # the per-process data files join the pytest data; "no data to combine" is not an error here
    subprocess.run([sys.executable, "-m", "coverage", "combine", "--append", "-q", str(data_dir)],
                   cwd=root, env=env)
    r = subprocess.run([sys.executable, "-m", "coverage", "json", "-q", "-o", str(out.resolve())],
                       cwd=root, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        if "No data to report" not in r.stdout + r.stderr:
            print(r.stdout + r.stderr, file=sys.stderr)
            return 2
        out.write_text('{"files": {}}\n')  # no test ran: every function counts as cov = 0
    for f in failed:
        print("measure: failed (its coverage still counts):", f)
    print(f"measure: wrote {out}")
    return 0


def changed_tests(root: Path, base: str) -> tuple[list[str], list[str]]:
    changed = [p for p in git("diff", "--name-only", f"{base}...HEAD", "--", "*.py", cwd=root).splitlines()
               if (root / p).exists()]
    all_tests = test_files(root)
    selftests = set(self_test_scripts(root))
    scopes = CONFIG.get("scope", {})
    tests: set[str] = set()
    sel: set[str] = set()
    for p in changed:
        if TEST_FILE.search(p):
            if p in all_tests:
                tests.add(p)
            continue
        for s in scopes.values():
            if p in s["files"]:
                tests.update(t for t in s.get("tests", []) if t in all_tests)
        names = {Path(p).name, Path(p).stem.replace("-", "_")}
        hits = subprocess.run(["git", "grep", "-l", "-w", "-F", *sum((["-e", n] for n in names), []), "--", *all_tests],
                              cwd=root, capture_output=True, text=True).stdout
        tests.update(h for h in hits.splitlines() if h)
        if p in selftests:
            sel.add(p)
    return sorted(tests), sorted(sel)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["all", "changed"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--base")
    ap.add_argument("--root", default=".")
    ap.add_argument("-n", type=int, default=min(16, os.cpu_count() or 1))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "all":
        return run(root, test_files(root), self_test_scripts(root), Path(args.out), args.n)
    if not args.base:
        ap.error("changed needs --base")
    tests, sel = changed_tests(root, args.base)
    print("measure: tests for the change:", " ".join(shlex.quote(t) for t in tests + sel) or "none")
    return run(root, tests, sel, Path(args.out), args.n)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
