#!/usr/bin/env python3
"""queue-built-green.py: did the merge queue build this commit green?

ci.yml's and contract-gates.yml's `changes` jobs ask this on a push to main,
each of its own workflow and result job (WORKFLOW, default ci.yml; JOB,
default ci-result). The queue merges an entry
when the `ci-result` job of its merge_group run succeeds, and the run itself
can still be in progress then: a job ci-result does not need can finish
later. So the answer is the conclusion of that run's `ci-result` job, not the
run's status.

Usage:
  REPO=owner/name SHA=<commit> GH_TOKEN=... [WORKFLOW=ci.yml JOB=ci-result] ops/ci/queue-built-green.py
      exit 0: a merge_group run's result job succeeded (prints which run)
      exit 1: none did (prints what it found)
      exit 2: the Actions API could not be read
  ops/ci/queue-built-green.py --self-test
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Callable


def gh_lines(path: str, jq: str) -> list[str]:
    out = subprocess.run(["gh", "api", "--paginate", path, "--jq", jq],
                         capture_output=True, text=True, check=True).stdout
    return [ln for ln in out.splitlines() if ln.strip()]


def queue_runs(repo: str, sha: str, workflow: str = "ci.yml") -> list[str]:
    return gh_lines(f"repos/{repo}/actions/workflows/{workflow}/runs"
                    f"?head_sha={sha}&event=merge_group&per_page=100",
                    ".workflow_runs[].id | tostring")


def result_state(repo: str, run: str, job: str = "ci-result") -> str:
    """'<status> <conclusion>' of the run's latest-attempt result job, or 'absent'."""
    got = gh_lines(f"repos/{repo}/actions/runs/{run}/jobs?filter=latest&per_page=100",
                   f'.jobs[] | select(.name == "{job}") | "\\(.status) \\(.conclusion)"')
    return got[0] if got else "absent"


def verdict(sha: str, runs: Callable[[str], list[str]],
            state: Callable[[str], str]) -> tuple[bool, str]:
    ids = runs(sha)
    if not ids:
        return False, "no merge_group run"
    seen = []
    for run in ids:
        s = state(run)
        if s == "completed success":
            return True, f"merge_group run {run}: its result job succeeded"
        seen.append(f"run {run} result job {s}")
    return False, "; ".join(seen)


def self_test() -> int:
    cases = [
        ("no merge_group run", [], {}, False),
        # The race: the run is still in progress, its ci-result job succeeded.
        ("ci-result succeeded, run in progress", ["1"], {"1": "completed success"}, True),
        ("ci-result failed", ["1"], {"1": "completed failure"}, False),
        ("ci-result skipped", ["1"], {"1": "completed skipped"}, False),
        ("ci-result still running", ["1"], {"1": "in_progress null"}, False),
        ("no ci-result job", ["1"], {"1": "absent"}, False),
        ("an ejected run, then a green one", ["2", "1"],
         {"2": "completed cancelled", "1": "completed success"}, True),
    ]
    bad = 0
    for name, ids, states, want in cases:
        got, why = verdict("abc", lambda _s, ids=ids: ids, states.__getitem__)
        if got != want:
            bad += 1
            print(f"[self-test FAIL] {name}: got {got} ({why}), want {want}")
    if bad:
        return 1
    print(f"[self-test ok] {len(cases)} cases")
    return 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    repo, sha = os.environ.get("REPO", ""), os.environ.get("SHA", "")
    workflow = os.environ.get("WORKFLOW") or "ci.yml"
    job = os.environ.get("JOB") or "ci-result"
    if not repo or not sha:
        print("queue-built-green: REPO and SHA must be set", file=sys.stderr)
        return 2
    try:
        green, why = verdict(sha, lambda s: queue_runs(repo, s, workflow),
                             lambda r: result_state(repo, r, job))
    except subprocess.CalledProcessError as e:
        print(f"Actions API unread: {e.stderr.strip()[:200]}")
        return 2
    print(why)
    return 0 if green else 1


if __name__ == "__main__":
    sys.exit(main())
