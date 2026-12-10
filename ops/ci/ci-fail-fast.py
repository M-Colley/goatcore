#!/usr/bin/env python3
"""ci-fail-fast.py: cancel this CI run as soon as a job ci-result needs has failed.

    ops/ci/ci-fail-fast.py            watch the run in $GITHUB_RUN_ID of $GITHUB_REPOSITORY
    ops/ci/ci-fail-fast.py --self-test

ci-result (.github/workflows/ci.yml) runs after every job it needs, so in a merge
group a job that fails in its first minutes is reported only when the slowest
need ends (measured 2026-12-10: python-tests failed at 2 to 5 min, ci-result
reported it 30 min later). The queue then drops the pull request and rebuilds
every group behind it, so the half hour is lost for every one of them.

This script reads ci-result's `needs` from ci.yml, polls the run's jobs every
CI_FAIL_FAST_INTERVAL seconds (default 60) with $GH_TOKEN, and:
  - when a job ci-result needs has concluded `failure` or `timed_out`, cancels
    the run (POST .../actions/runs/<id>/cancel) and exits 1, naming the job.
    The jobs still running are cancelled, and ci-result, which runs `if: always()`,
    reports the failure;
  - when ci-result has started (every need has ended) with no such failure,
    exits 0.
It watches only ci-result's needs, so it fails nothing ci-result would pass.

A job matches a need by its display name: the need's id (or its `name:`), with
" (<matrix values>)" for a matrix job and " / <job>" for a reusable workflow.
"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_YML = ROOT / ".github/workflows/ci.yml"
FAILED = {"failure", "timed_out"}


def jobs_of(ci_yml_text: str) -> dict[str, dict]:
    """Each job under `jobs:`: its `name:` (or None), whether it has `strategy:`, its one-line `needs: [..]`.

    A text reader, not a YAML parser: the job that holds `actions: write` installs
    nothing. It reads ci.yml's layout (jobs at two spaces, their keys at four,
    ci-result's needs on one line); the self-test compares it with PyYAML where
    PyYAML is installed (python-and-ansible).
    """
    jobs: dict[str, dict] = {}
    cur = None
    in_jobs = False
    for line in ci_yml_text.splitlines():
        if re.match(r"^jobs:\s*$", line):
            in_jobs = True
            continue
        if not in_jobs:
            continue
        if re.match(r"^\S", line):  # a top-level key after jobs
            break
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            cur = jobs.setdefault(m.group(1), {"name": None, "strategy": False, "needs": []})
            continue
        if cur is None:
            continue
        m = re.match(r"^    (name|strategy|needs):\s*(.*?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if key == "name":
            cur["name"] = val.strip("'\"")
        elif key == "strategy":
            cur["strategy"] = True
        elif key == "needs":
            cur["needs"] = [n.strip() for n in val.strip("[]").split(",") if n.strip()] if val.startswith("[") else [val]
    return jobs


def matchers(ci_yml_text: str) -> list[tuple[str, str]]:
    """(kind, text) per need of ci-result: ("exact", name), ("prefix", name-before-matrix)."""
    jobs = jobs_of(ci_yml_text)
    out = []
    for need in jobs["ci-result"]["needs"]:
        j = jobs[need]
        name = j["name"] or need
        if "${{" in name:
            out.append(("prefix", name.split("${{", 1)[0]))
        else:
            out.append(("exact", name))
            out.append(("prefix", name + " / "))  # a reusable workflow's jobs
            if j["strategy"]:
                out.append(("prefix", name + " ("))
    return out


def is_watched(name: str, ms: list[tuple[str, str]]) -> bool:
    return any(name == t if k == "exact" else name.startswith(t) for k, t in ms)


def decide(jobs: list[dict], ms: list[tuple[str, str]]) -> tuple[str, str]:
    """("fail", job name) | ("done", "") | ("wait", "")."""
    for j in jobs:
        if is_watched(j["name"], ms) and j.get("conclusion") in FAILED:
            return "fail", j["name"]
    if any(j["name"] == "ci-result" and j.get("status") in ("in_progress", "completed") for j in jobs):
        return "done", ""
    return "wait", ""


def api(method: str, path: str) -> dict:
    req = urllib.request.Request(f"https://api.github.com{path}", method=method, headers={
        "Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
    return json.loads(body) if body else {}


def run_jobs(repo: str, run_id: str) -> list[dict]:
    out, page = [], 1
    while True:
        batch = api("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&page={page}")["jobs"]
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def watch() -> int:
    repo, run_id = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"]
    interval = int(os.environ.get("CI_FAIL_FAST_INTERVAL", "60"))
    ms = matchers(CI_YML.read_text())
    print("watching ci-result's needs:", ", ".join(t for k, t in ms if k == "exact" or "(" in t))
    while True:
        try:
            verdict, job = decide(run_jobs(repo, run_id), ms)
        except OSError as e:  # one failed read is not a verdict; the next poll decides
            print(f"reading the run's jobs failed ({e}); trying again")
            verdict, job = "wait", ""
        if verdict == "fail":
            print(f"::error title=ci-fail-fast::{job} failed; cancelling the run so ci-result reports it now")
            api("POST", f"/repos/{repo}/actions/runs/{run_id}/cancel")
            return 1
        if verdict == "done":
            print("ci-result has started with no failed need; nothing to do")
            return 0
        time.sleep(interval)


def self_test() -> int:
    yml = """
jobs:
  changes:
    runs-on: x
  rust:
    runs-on: x
  python-tests:
    runs-on: x
  python-tests-shards:
    name: "python-tests (shard ${{ matrix.shard }} of 3)"
    strategy:
      matrix: {shard: [1]}
  fed:
    name: fed (${{ matrix.n }})
    strategy:
      matrix: {n: [1]}
  portal:
    uses: ./.github/workflows/portal.yml
  ci-result:
    if: always()
    needs: [changes, rust, python-tests, fed, portal]
"""
    ms = matchers(yml)
    j = lambda name, status="completed", conclusion="success": {"name": name, "status": status, "conclusion": conclusion}
    cases = [
        ("a failed need cancels", [j("rust", conclusion="failure"), j("ci-result", "queued", None)], ("fail", "rust")),
        ("a timed-out matrix need cancels", [j("fed (1)", conclusion="timed_out")], ("fail", "fed (1)")),
        ("a failed reusable-workflow job cancels", [j("portal / test", conclusion="failure")], ("fail", "portal / test")),
        ("a failed shard ci-result does not need is left alone",
         [j("python-tests (shard 1 of 3)", conclusion="failure"), j("ci-result", "queued", None)], ("wait", "")),
        ("needs still running: wait", [j("rust", "in_progress", None), j("ci-result", "queued", None)], ("wait", "")),
        ("ci-result started: done", [j("rust"), j("ci-result", "in_progress", None)], ("done", "")),
        ("a skipped need is no failure", [j("rust", conclusion="skipped"), j("ci-result", "completed")], ("done", "")),
    ]
    bad = 0
    for name, jobs, want in cases:
        got = decide(jobs, ms)
        if got != want:
            print(f"[self-test FAIL] {name}: {got} != {want}")
            bad += 1
    real = matchers(CI_YML.read_text())
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml is not None:  # the text reader agrees with a YAML parser on the real ci.yml
        doc = yaml.safe_load(CI_YML.read_text())["jobs"]
        mine = jobs_of(CI_YML.read_text())
        for need in doc["ci-result"]["needs"]:
            if (mine[need]["name"], mine[need]["strategy"]) != (doc[need].get("name"), "strategy" in doc[need]):
                print(f"[self-test FAIL] the text reader reads job {need} differently from PyYAML")
                bad += 1
        if mine["ci-result"]["needs"] != doc["ci-result"]["needs"]:
            print("[self-test FAIL] the text reader reads ci-result's needs differently from PyYAML")
            bad += 1
    if not any(t == "rust-build" for _, t in real):
        print("[self-test FAIL] ci.yml's ci-result does not need rust-build; the matcher read the wrong job")
        bad += 1
    if bad:
        return 1
    print(f"[self-test ok] {len(cases)} cases; the matcher reads ci.yml's ci-result needs")
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if sys.argv[1:] == ["--self-test"] else watch())
