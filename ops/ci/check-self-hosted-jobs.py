#!/usr/bin/env python3
"""Every job that may run on the ephemeral self-hosted runner pool keeps the pool's rules.

A job opts in with the one canonical `runs-on` expression below. It sends the job to the
pool (labels `self-hosted` + the value of the repository variable GOAT_CI_POOL) for push,
merge group, manual and scheduled runs, and to the GitHub-hosted runner for every pull
request, from a fork or from this repository. Deleting the variable sends
every job back to GitHub-hosted runners (the kill switch). docs/design/ci-discipline.md,
"Ephemeral self-hosted runners".

A light job (a path filter, a result job, a guard under two minutes) opts in with the
second form, SMALL_CANONICAL: in USAREUR-AF/goatcore-private it runs on the runners named
by the repository variable GOAT_RUNNER_SMALL, a JSON label list, for every event including
pull requests, and on `ubuntu-24.04` when the variable is unset. In any other repository
(public goatcore, a fork) the expression itself gives `ubuntu-24.04`, whatever variable is
set there or on the organization. Pull requests may use it because on goatcore-private only
people with write access open pull requests and fork pull requests are refused.

Rules, for every job whose runs-on mentions `self-hosted`, GOAT_CI_POOL or GOAT_RUNNER_:

  S1  runs-on is exactly one of the two canonical expressions (whitespace aside). Any
      other form could route a pull request, a fork's among them, to the pool.
  S2  the workflow is triggered only by push, pull_request, merge_group, workflow_dispatch
      or schedule. pull_request_target, workflow_run, workflow_call, issue_comment and the
      rest can run a fork's code with this repository's privileges.
  S3  the job, and the workflow around it, reference no secret but secrets.GITHUB_TOKEN.
  S4  neither the workflow nor the job grants a write permission (`write-all` or `: write`).

Usage:
  ops/ci/check-self-hosted-jobs.py [ROOT]     # exit 1 on any violation
  ops/ci/check-self-hosted-jobs.py --self-test
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print("needs PyYAML: pip install pyyaml", file=sys.stderr)
    sys.exit(2)

CANONICAL = (
    "${{ vars.GOAT_CI_POOL != '' && github.event_name != 'pull_request' && "
    "fromJSON(format('[\"self-hosted\",\"{0}\"]', vars.GOAT_CI_POOL)) || 'ubuntu-24.04' }}"
)
SMALL_CANONICAL = (
    "${{ github.repository == 'USAREUR-AF/goatcore-private' && "
    "fromJSON(vars.GOAT_RUNNER_SMALL || '\"ubuntu-24.04\"') || 'ubuntu-24.04' }}"
)
# The form before: it read the variable in any repository, so the variable set on public
# goatcore, a fork or the organization would send a fork's pull request to self-hosted runners.
SMALL_UNGUARDED_FORM = "${{ fromJSON(vars.GOAT_RUNNER_SMALL || '\"ubuntu-24.04\"') }}"
# The form before: it also sent pull requests from this repository's branches to the pool.
SAME_REPO_PR_FORM = (
    "${{ vars.GOAT_CI_POOL != '' && (github.event_name != 'pull_request' || "
    "github.event.pull_request.head.repo.full_name == github.repository) && "
    "fromJSON(format('[\"self-hosted\",\"{0}\"]', vars.GOAT_CI_POOL)) || 'ubuntu-24.04' }}"
)
ALLOWED_TRIGGERS = {"push", "pull_request", "merge_group", "workflow_dispatch", "schedule"}
# A file name such as ops/ci/check-no-live-secrets.py is not a secret: the context
# `secrets` is never preceded by a word character, '.', '/' or '-'.
SECRET_RE = re.compile(r"(?<![\w./-])secrets\.([A-Za-z_][A-Za-z0-9_]*)")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def triggers(doc: dict) -> set[str]:
    on = doc.get("on", doc.get(True))  # PyYAML reads a bare `on:` key as True
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    if isinstance(on, dict):
        return set(on)
    return set()


def writes(perms) -> bool:
    if perms == "write-all":
        return True
    if isinstance(perms, dict):
        return any(v == "write" for v in perms.values())
    return False


def check(root: Path) -> list[str]:
    bad: list[str] = []
    for wf in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        text = wf.read_text()
        doc = yaml.safe_load(text) or {}
        jobs = doc.get("jobs") or {}
        pooled = []
        for name, job in jobs.items():
            ro = job.get("runs-on") if isinstance(job, dict) else None
            flat = norm(" ".join(ro) if isinstance(ro, list) else str(ro or ""))
            if "self-hosted" in flat or "GOAT_CI_POOL" in flat or "GOAT_RUNNER_" in flat:
                pooled.append((name, job, flat))
        if not pooled:
            continue
        rel = wf.relative_to(root)
        extra = triggers(doc) - ALLOWED_TRIGGERS
        if extra:
            bad.append(f"{rel}: S2 a pool job's workflow is triggered by {sorted(extra)}")
        if writes(doc.get("permissions")):
            bad.append(f"{rel}: S4 workflow permissions grant write")
        top = {k: v for k, v in doc.items() if k != "jobs"}
        for s in set(SECRET_RE.findall(yaml.safe_dump(top))) - {"GITHUB_TOKEN"}:
            bad.append(f"{rel}: S3 workflow-level reference to secrets.{s}")
        for name, job, flat in pooled:
            if flat not in (norm(CANONICAL), norm(SMALL_CANONICAL)):
                bad.append(f"{rel}: job {name}: S1 runs-on is not the canonical pool expression")
            if writes(job.get("permissions")):
                bad.append(f"{rel}: job {name}: S4 job permissions grant write")
            for s in sorted(set(SECRET_RE.findall(yaml.safe_dump(job))) - {"GITHUB_TOKEN"}):
                bad.append(f"{rel}: job {name}: S3 references secrets.{s}")
    return bad


def self_test() -> int:
    ok = f"""
on: {{push: {{branches: [main]}}, pull_request: {{}}}}
permissions: {{contents: read}}
jobs:
  a:
    runs-on: {CANONICAL}
    timeout-minutes: 5
    steps: [{{run: "echo ${{{{ secrets.GITHUB_TOKEN }}}}"}}]
  b:
    runs-on: ubuntu-24.04
    steps: [{{run: "echo ${{{{ secrets.OTHER }}}}"}}]
"""
    cases = {
        "ok": (ok, 0),
        "same-repository pull requests on the pool": (ok.replace(CANONICAL, SAME_REPO_PR_FORM), 1),
        "small runner form": (ok.replace(CANONICAL, SMALL_CANONICAL), 0),
        "small runner form without the repository condition": (ok.replace(CANONICAL, SMALL_UNGUARDED_FORM), 1),
        "small runner form, other variable": (ok.replace(CANONICAL, SMALL_CANONICAL.replace("SMALL", "LARGE")), 1),
        "small runner form with a secret": (ok.replace(CANONICAL, SMALL_CANONICAL).replace("secrets.GITHUB_TOKEN", "secrets.DEPLOY_KEY", 1), 1),
        "a file name ending in secrets.py": (ok.replace('"echo ${{ secrets.GITHUB_TOKEN }}"', '"python3 ops/ci/check-no-live-secrets.py"', 1), 0),
        "plain self-hosted label": ("on: push\njobs:\n  a:\n    runs-on: [self-hosted, goat-ci]\n    steps: []\n", 1),
        "pull_request_target": (ok.replace("pull_request: {}", "pull_request_target: {}"), 1),
        "secret in pool job": (ok.replace("secrets.GITHUB_TOKEN", "secrets.DEPLOY_KEY", 1), 1),
        "write permission": (ok.replace("contents: read", "contents: write"), 1),
    }
    failed = 0
    for label, (body, want) in cases.items():
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".github" / "workflows"
            p.mkdir(parents=True)
            (p / "w.yml").write_text(body)
            got = len(check(Path(d)))
            if (got > 0) != bool(want):
                print(f"self-test FAILED: {label}: {got} violation(s), wanted {'some' if want else 'none'}")
                failed += 1
    print("self-test ok" if not failed else f"self-test: {failed} case(s) failed")
    return 1 if failed else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    bad = check(root)
    for b in bad:
        print(b)
    if bad:
        print(f"{len(bad)} violation(s); rules in ops/ci/check-self-hosted-jobs.py and docs/design/ci-discipline.md")
        return 1
    print("self-hosted pool jobs: all keep S1-S4")
    return 0


if __name__ == "__main__":
    sys.exit(main())
