#!/usr/bin/env python3
"""check-ci-result-needs.py: every job in ci.yml is a need of ci-result, or is named here.

    ops/ci/check-ci-result-needs.py              check .github/workflows/ci.yml
    ops/ci/check-ci-result-needs.py --self-test

ci-result is the one check main's ruleset requires for ci.yml, so a job that is
not among its `needs` can fail while the merge queue merges the entry: a matrix
job left out (python-tests-shards was) fails one leg and ci-result still passes.
A job that is not a need is named in OUTSIDE with the reason it decides nothing.
"""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CI_YML = ROOT / ".github/workflows/ci.yml"

OUTSIDE = {
    "ci-result": "the result job itself",
    "fail-fast": "cancels a merge-group run at the first failed need; ci-result reports it",
    "rust": "runs only on a push to main, compiling without testing, to save the cache "
            "rust-build restores (docs/design/ci-discipline.md, \"The rust job in shards\")",
    "python-tests": "runs beside python-tests-shards, which ci-result needs "
                    "(docs/design/ci-discipline.md, \"python-tests in shards\")",
}


def problems(ci: dict) -> list[str]:
    jobs = ci["jobs"]
    needs = jobs["ci-result"].get("needs", [])
    needs = [needs] if isinstance(needs, str) else needs
    out = [f"job {j} is not a need of ci-result: add it to ci-result's needs, or name it in "
           f"OUTSIDE with the reason it decides nothing" for j in jobs if j not in needs and j not in OUTSIDE]
    out += [f"OUTSIDE names {j}, which is a need of ci-result" for j in OUTSIDE if j in needs]
    out += [f"OUTSIDE names {j}, which ci.yml does not have" for j in OUTSIDE if j not in jobs]
    if jobs["ci-result"].get("if") != "always()":
        out.append("ci-result must run `if: always()`, or a failed need skips it and the check reads as skipped")
    return out


def self_test() -> int:
    base = {"jobs": {"changes": {}, "rust": {}, "fail-fast": {}, "python-tests": {},
                     "python-tests-shards": {"strategy": {"matrix": {"shard": [1, 2, 3]}}},
                     "ci-result": {"if": "always()", "needs": ["changes", "python-tests-shards"]}}}
    cases = [
        ("every job a need or named", base, 0),
        ("a matrix job left out of the needs", {"jobs": {**base["jobs"], "ci-result": {
            "if": "always()", "needs": ["changes"]}}}, 1),
        ("a named job that is also a need", {"jobs": {**base["jobs"], "ci-result": {
            "if": "always()", "needs": ["changes", "python-tests-shards", "rust"]}}}, 1),
        ("ci-result without if: always()", {"jobs": {**base["jobs"], "ci-result": {
            "needs": ["changes", "python-tests-shards"]}}}, 1),
    ]
    bad = 0
    for what, ci, want in cases:
        got = len(problems(ci))
        if bool(got) != bool(want):
            print(f"[self-test FAIL] {what}: {got} problem(s)")
            bad += 1
    print(f"[self-test {'ok' if not bad else 'FAIL'}] {len(cases)} cases")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    ci = yaml.safe_load(CI_YML.read_text())
    errs = problems(ci)
    for e in errs:
        print(f"check-ci-result-needs: {e}", file=sys.stderr)
    if errs:
        return 1
    print(f"ok: ci-result needs {len(ci['jobs']['ci-result']['needs'])} jobs; {len(OUTSIDE)} named outside it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
