#!/usr/bin/env python3
"""action-pins-report.py: every action pinned by commit across the organization's repositories.

    ops/ci/action-pins-report.py --repos OWNER/REPO... [--out DIR] [--cache FILE]
    ops/ci/action-pins-report.py --org OWNER [--out DIR] [--cache FILE]

Fetches each repository's default branch over git (shallow, .github only), reads every
`uses: <action>@<sha> # <comment>` the way check-action-pins-reachable.py does, and
groups the pins by action. It flags:
  - split: one version comment (a tag) pinned to different commits in different
    repositories, or in one;
  - unreachable: a commit on no tag of the action and not in its default branch
    (check-action-pins-reachable.py's rule, with its cache).
Writes <out>/action-pins.json and <out>/action-pins.md (the job summary). Exit 0
always: this is a report; check-action-pins-reachable.py is the gate in each repository.
--org lists the organization's public, non-archived repositories with one API call
($GITHUB_TOKEN or $GH_TOKEN); every other step uses git. REPOS_URL (default
https://github.com/{repo}) names where a repository is fetched from.
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("pins_reachable", HERE / "check-action-pins-reachable.py")
reach = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reach)

USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(/[^@\s'\"]*)?@([0-9a-f]{40})\b['\"]?\s*(?:#\s*(\S+))?")


def org_repos(org: str) -> list[str]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    out, page = [], 1
    while True:
        req = urllib.request.Request(f"https://api.github.com/orgs/{org}/repos?type=public&per_page=100&page={page}",
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
        reach.Calls.api += 1
        batch = json.load(urllib.request.urlopen(req, timeout=30))
        # Forks stay in: a fork the organization builds from runs its own workflows
        # and pins. Archived repositories run nothing.
        out += [r["full_name"] for r in batch if not r.get("archived")]
        if len(batch) < 100:
            return sorted(out)
        page += 1


def checkout(repo: str, into: Path) -> bool:
    u = os.environ.get("REPOS_URL", "https://github.com/{repo}").format(repo=repo)
    r = reach.git("clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse", u, str(into))
    if r.returncode != 0:
        return False
    return reach.git("sparse-checkout", "set", ".github", cwd=into).returncode == 0


def collect(repo: str, root: Path) -> list[dict]:
    pins = []
    files = sorted(list((root / ".github/workflows").glob("*.y*ml")) + list((root / ".github/actions").glob("**/action.y*ml")))
    for f in files:
        for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
            m = USES.match(line)
            if m:
                pins.append({"repo": repo, "action": m.group(1).lower(), "sha": m.group(3),
                             "comment": m.group(4) or "", "at": f"{f.relative_to(root)}:{n}"})
    return pins


def report(pins: list[dict], cache_file: Path) -> dict:
    cache_dir = cache_file.parent / "action-pins-repos"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    actions: dict[str, dict] = {}
    for p in pins:
        a = actions.setdefault(p["action"], {"commits": {}, "by_comment": {}})
        c = a["commits"].setdefault(p["sha"], {"comments": set(), "repos": set(), "at": []})
        c["comments"].add(p["comment"]); c["repos"].add(p["repo"]); c["at"].append(f"{p['repo']}:{p['at']}")
        if p["comment"]:
            a["by_comment"].setdefault(p["comment"], set()).add(p["sha"])
    out = {"actions": {}, "split": [], "unreachable": []}
    for action, a in sorted(actions.items()):
        entry = {"commits": {}}
        for sha, c in sorted(a["commits"].items()):
            key = f"{action}@{sha}"
            if key in cache:
                ok, how = cache[key]["reachable"], cache[key]["how"]
            else:
                ok, how = reach.settle(action, sha, cache_dir)
                if ok is not None:
                    cache[key] = {"reachable": ok, "how": how}
            entry["commits"][sha] = {"comments": sorted(c["comments"]), "repos": sorted(c["repos"]),
                                     "reachable": ok, "how": how, "at": c["at"]}
            if ok is False:
                out["unreachable"].append({"action": action, "sha": sha, "how": how, "repos": sorted(c["repos"])})
        for comment, shas in sorted(a["by_comment"].items()):
            if len(shas) > 1:
                out["split"].append({"action": action, "comment": comment, "commits": {
                    s: sorted(a["commits"][s]["repos"]) for s in sorted(shas)}})
        out["actions"][action] = entry
    cache_file.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    return out


def markdown(rep: dict, repos: list[str], missing: list[str]) -> str:
    lines = [f"# Action pins across {len(repos)} repositories", ""]
    n = sum(len(a["commits"]) for a in rep["actions"].values())
    lines += [f"{len(rep['actions'])} actions, {n} distinct pinned commits; {len(rep['split'])} split version comments, "
              f"{len(rep['unreachable'])} unreachable commits; {reach.Calls.git} git calls, {reach.Calls.api} API calls.", ""]
    if missing:
        lines += ["Not read (clone failed): " + ", ".join(missing), ""]
    lines += ["## Unreachable commits (on no tag, not in the default branch)", ""]
    lines += [f"- `{u['action']}@{u['sha']}`: {', '.join(u['repos'])}" for u in rep["unreachable"]] or ["none"]
    lines += ["", "## One version comment, different commits", ""]
    for s in rep["split"]:
        lines.append(f"- `{s['action']}` `# {s['comment']}`: " + "; ".join(f"`{sha[:12]}` in {', '.join(r)}" for sha, r in s["commits"].items()))
    if not rep["split"]:
        lines.append("none")
    lines += ["", "## Every action", "", "| Action | Commit | Comments | Repositories | Reachable |", "|---|---|---|---|---|"]
    for action, a in rep["actions"].items():
        for sha, c in a["commits"].items():
            lines.append(f"| `{action}` | `{sha[:12]}` | {' '.join(c['comments'])} | {', '.join(c['repos'])} | "
                         f"{'yes' if c['reachable'] else ('no' if c['reachable'] is False else 'unsettled')} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--repos", nargs="+")
    g.add_argument("--org")
    ap.add_argument("--out", default="action-pins-report")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    repos = a.repos or org_repos(a.org)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    cache_file = Path(a.cache) if a.cache else out / "cache/action-pins.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    pins, missing = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for repo in repos:
            d = Path(tmp) / repo.replace("/", "__")
            if checkout(repo, d):
                pins += collect(repo, d)
            else:
                missing.append(repo)
    rep = report(pins, cache_file)
    rep["repositories"] = repos
    rep["not_read"] = missing
    (out / "action-pins.json").write_text(json.dumps(rep, indent=1, sort_keys=True, default=sorted) + "\n")
    md = markdown(rep, repos, missing)
    (out / "action-pins.md").write_text(md)
    print(md.split("\n## Every action")[0])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
