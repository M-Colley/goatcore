#!/usr/bin/env python3
"""The repository's GitHub Actions cache stays under its budget, and main holds a Rust cache.

GitHub keeps at most 10 GB of Actions cache per repository and evicts the
least recently used entries beyond it. Pull requests and the merge queue
restore what main saves, so an eviction on main sends every Rust job back to a
cold build (docs/design/ci-discipline.md, "Actions cache").

Fails (exit 1, with a ::warning:: annotation per finding) when:
  - the repository's cache usage reaches the budget (default 8 GB of the 10 GB);
  - main holds no Rust cache (a key starting `v0-rust-rust-`, ci.yml's rust job).

Prints the usage by ref (main, pull requests, the merge queue, other) either way.

Usage:
  ops/ci/check-actions-cache-budget.py [--repo OWNER/NAME] [--budget-gb 8]
  ops/ci/check-actions-cache-budget.py --usage FILE --caches FILE   # saved API responses
  ops/ci/check-actions-cache-budget.py --self-test
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

GB = 1024**3
RUST_PREFIX = "v0-rust-rust-"


def gh_json(path: str, paginate: bool = False) -> object:
    args = ["gh", "api", path] + (["--paginate", "--slurp"] if paginate else [])
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True).stdout)


def group(ref: str) -> str:
    if ref == "refs/heads/main":
        return "main"
    if ref.startswith("refs/pull/"):
        return "pull requests"
    if ref.startswith("refs/heads/gh-readonly-queue/"):
        return "merge queue"
    return "other"


def judge(usage: dict, caches: list[dict], budget_gb: float) -> tuple[list[str], list[str]]:
    """(report lines, findings); a finding fails the check."""
    used = usage["active_caches_size_in_bytes"]
    by: dict[str, int] = {}
    for c in caches:
        by[group(c["ref"])] = by.get(group(c["ref"]), 0) + c["size_in_bytes"]
    lines = [f"Actions cache: {used / GB:.2f} GB in {usage['active_caches_count']} active entries (budget {budget_gb:g} GB, limit 10 GB)"]
    # The list can still hold entries the usage figure no longer counts.
    lines.append(f"Listed entries by ref ({len(caches)}):")
    lines += [f"  {k}: {v / GB:.2f} GB" for k, v in sorted(by.items(), key=lambda kv: -kv[1])]
    findings = []
    if used >= budget_gb * GB:
        findings.append(f"cache usage {used / GB:.2f} GB has reached the {budget_gb:g} GB budget of the 10 GB limit")
    if not any(c["ref"] == "refs/heads/main" and c["key"].startswith(RUST_PREFIX) for c in caches):
        findings.append(f"main holds no Rust cache (no key starting {RUST_PREFIX}); pull requests and the merge queue build Rust cold")
    return lines, findings


def self_test() -> int:
    def cache(ref: str, key: str, gb: float) -> dict:
        return {"ref": ref, "key": key, "size_in_bytes": int(gb * GB)}

    ok = [cache("refs/heads/main", RUST_PREFIX + "abc", 1.0), cache("refs/pull/1/merge", "setup-go-x", 0.5)]
    cases = [
        ("under budget, Rust on main", {"active_caches_size_in_bytes": int(1.5 * GB), "active_caches_count": 2}, ok, 0),
        ("at the budget", {"active_caches_size_in_bytes": 8 * GB, "active_caches_count": 2}, ok, 1),
        ("no Rust cache on main", {"active_caches_size_in_bytes": GB, "active_caches_count": 1},
         [cache("refs/heads/gh-readonly-queue/main/pr-1-x", RUST_PREFIX + "abc", 1.0)], 1),
        ("both", {"active_caches_size_in_bytes": 12 * GB, "active_caches_count": 1}, [cache("refs/pull/2/merge", RUST_PREFIX + "a", 1.0)], 2),
    ]
    fail = 0
    for name, usage, caches, want in cases:
        _, findings = judge(usage, caches, 8)
        if len(findings) != want:
            print(f"self-test: FAIL {name}: want {want} findings, got {findings}", file=sys.stderr)
            fail = 1
    if group("refs/heads/gh-readonly-queue/main/pr-1-x") != "merge queue" or group("refs/pull/3/merge") != "pull requests":
        print("self-test: FAIL ref grouping", file=sys.stderr)
        fail = 1
    if not fail:
        print("self-test: ok")
    return fail


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default="USAREUR-AF/goatcore")
    ap.add_argument("--budget-gb", type=float, default=8.0)
    ap.add_argument("--usage", help="a saved response of GET /repos/{repo}/actions/cache/usage")
    ap.add_argument("--caches", help="a saved response of GET /repos/{repo}/actions/caches")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.usage and a.caches:
        with open(a.usage) as f:
            usage = json.load(f)
        with open(a.caches) as f:
            caches = json.load(f)["actions_caches"]
    else:
        usage = gh_json(f"repos/{a.repo}/actions/cache/usage")
        pages = gh_json(f"repos/{a.repo}/actions/caches?per_page=100", paginate=True)
        caches = list({c["id"]: c for p in pages for c in p["actions_caches"]}.values())
    lines, findings = judge(usage, caches, a.budget_gb)
    print("\n".join(lines))
    for f in findings:
        print(f"::warning title=Actions cache budget::{f}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
