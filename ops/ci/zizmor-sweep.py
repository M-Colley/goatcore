#!/usr/bin/env python3
"""Run zizmor with its online audits on the default branch of every public
repository of an organization, and keep one issue per failing repository.

Pin safety P2 (docs/design/ci-discipline.md). A pin can go bad with no change in
the repository that holds it: upstream rebuilds a branch and leaves the pinned
commit on none (impostor-commit), or moves a tag (ref-version-mismatch). Only
zizmor's online audits see that, so this runs every night over every public
repository, and new repositories are covered with no change anywhere.

Per repository: a blobless, sparse, depth-1 clone of the default branch holding
`.github/`, the zizmor config and every `action.yml` / `action.yaml`, then
`zizmor --format json --min-severity medium .` from its root, so the
repository's own zizmor config applies as in its pull requests. zizmor's
on-disk cache is shared between the runs.

With --issues, the issues live in --issue-repo, one per repository, titled
"zizmor's online audits fail on main: <repo>". A failing repository opens its
issue, or comments on it while it is open; a repository whose issue is open and
whose run is clean gets a comment and the issue is closed. The title never
changes, so a failing night never makes a second issue.

Only the online audits (ONLINE_AUDITS) open an issue: they find a pin that went
bad with no change in the repository. Other findings are counted in the summary;
catching them is each repository's pull-request lint's job.

Exit 0 when every repository is clean, 1 when any has findings or could not be
audited, 2 on bad usage.

usage: zizmor-sweep.py --org ORG --workdir DIR [--repos a,b] [--zizmor BIN]
                       [--summary FILE] [--json FILE]
                       [--issues --issue-repo OWNER/REPO --run-url URL]
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

TITLE_PREFIX = "zizmor's online audits fail on main: "
# The audits that need GitHub, the ones a pull request's offline lint cannot run:
# they find a pin that went bad with no change in the repository. Only these open
# an issue; every other finding is the repository's own pull-request lint's to
# catch, and is counted in the summary.
ONLINE_AUDITS = {"impostor-commit", "ref-version-mismatch", "ref-confusion",
                 "known-vulnerable-actions", "stale-action-refs", "archived-uses"}
SPARSE = ["/.github/", "/zizmor.yml", "/.zizmor.yml", "action.yml", "action.yaml"]
# Where a repository is cloned from; tests point it at local repositories.
URL = os.environ.get("ZIZMOR_SWEEP_URL", "https://github.com/{repo}.git")


def title(repo: str) -> str:
    return TITLE_PREFIX + repo


def run(cmd, cwd=None, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def list_repos(org: str) -> list[str]:
    """Public, unarchived repositories of the org: one GraphQL call."""
    q = ('query($org:String!){organization(login:$org){repositories(first:100,'
         'privacy:PUBLIC,isArchived:false){nodes{nameWithOwner}}}}')
    p = run(["gh", "api", "graphql", "-f", f"query={q}", "-F", f"org={org}",
             "--jq", ".data.organization.repositories.nodes[].nameWithOwner"])
    if p.returncode != 0:
        raise SystemExit(f"listing {org}'s repositories failed: {p.stderr.strip()}")
    return sorted(r for r in p.stdout.split() if r)


def fetch(repo: str, workdir: Path) -> tuple[Path | None, str]:
    """Sparse clone of the default branch; (dir, '') or (None, error)."""
    dest = workdir / repo.replace("/", "__")
    steps = [
        ["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout",
         URL.format(repo=repo), str(dest)],
        ["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone", *SPARSE],
        ["git", "-C", str(dest), "checkout", "-q"],
    ]
    for cmd in steps:
        p = run(cmd)
        if p.returncode != 0:
            return None, f"{' '.join(cmd[:3])}: {p.stderr.strip()[-300:]}"
    return dest, ""


def has_inputs(root: Path) -> bool:
    """Whether the checkout holds a workflow or an action for zizmor to read."""
    wf = root / ".github" / "workflows"
    if wf.is_dir() and any(wf.glob("*.y*ml")):
        return True
    return any(p.name in ("action.yml", "action.yaml") for p in root.rglob("action.y*ml"))


def audit(zizmor: str, root: Path) -> dict:
    """{'status': 'ok'|'findings'|'error', 'findings': [online-audit lines],
    'other': count of the other findings, 'error': str}.

    'findings' means at least one online-audit finding. A repository with no
    workflow and no action has nothing to audit: ok.
    """
    if not has_inputs(root):
        return {"status": "ok", "findings": [], "other": 0, "error": ""}
    p = run([zizmor, "--format", "json", "--min-severity", "medium", "."], cwd=root)
    try:
        found = json.loads(p.stdout) if p.stdout.strip() else []
    except json.JSONDecodeError:
        return {"status": "error", "findings": [],
                "error": f"zizmor exit {p.returncode}: {(p.stderr or p.stdout).strip()[-500:]}"}
    found = [f for f in found if not f.get("ignored")]
    online = [line(f) for f in found if f.get("ident") in ONLINE_AUDITS]
    other = len(found) - len(online)
    if online:
        return {"status": "findings", "findings": online, "other": other, "error": ""}
    if p.returncode != 0 and not found:
        return {"status": "error", "findings": [], "other": 0,
                "error": f"zizmor exit {p.returncode}: {p.stderr.strip()[-500:]}"}
    return {"status": "ok", "findings": [], "other": other, "error": ""}


def line(f: dict) -> str:
    """One finding as `rule (severity): path:row: annotation`."""
    sev = f.get("determinations", {}).get("severity", "")
    loc = (f.get("locations") or [{}])[0]
    path = loc.get("symbolic", {}).get("key", {}).get("Local", {}).get("verbatim_path", "?")
    row = loc.get("concrete", {}).get("location", {}).get("start_point", {}).get("row")
    note = loc.get("symbolic", {}).get("annotation", "") or f.get("desc", "")
    where = f"{path}:{row + 1}" if isinstance(row, int) else path
    return f"{f.get('ident', '?')} ({sev}): {where}: {note}"


def plan(results: dict, open_issues: dict) -> list[tuple]:
    """Issue actions from the results and the open issues ({title: number}).

    ('comment', number, repo) or ('create', repo) for a failing repository;
    ('close', number, repo) for a clean one whose issue is open. Pure.
    """
    actions = []
    for repo, r in sorted(results.items()):
        n = open_issues.get(title(repo))
        if r["status"] != "ok":
            actions.append(("comment", n, repo) if n else ("create", repo))
        elif n:
            actions.append(("close", n, repo))
    return actions


def body(repo: str, r: dict, run_url: str) -> str:
    if r["status"] == "ok":
        return f"zizmor's online audits pass on `{repo}` main again, run {run_url}. Closing."
    head = f"zizmor's online audits fail on `{repo}` main, run {run_url}:"
    text = r["error"] if r["status"] == "error" else "\n".join(r["findings"][:60])
    return f"{head}\n\n```\n{text}\n```\n"


def open_issues(issue_repo: str) -> dict:
    p = run(["gh", "issue", "list", "--repo", issue_repo, "--state", "open", "--limit", "200",
             "--search", f'"{TITLE_PREFIX.strip()}" in:title', "--json", "number,title"])
    if p.returncode != 0:
        raise SystemExit(f"listing issues in {issue_repo} failed: {p.stderr.strip()}")
    return {i["title"]: i["number"] for i in json.loads(p.stdout or "[]")
            if i["title"].startswith(TITLE_PREFIX)}


def apply(actions, results, issue_repo: str, run_url: str, tmp: Path) -> None:
    for a in actions:
        repo = a[-1]
        f = tmp / "issue-body.md"
        f.write_text(body(repo, results[repo], run_url))
        if a[0] == "create":
            cmd = ["gh", "issue", "create", "--repo", issue_repo, "--title", title(repo), "--body-file", str(f)]
        elif a[0] == "comment":
            cmd = ["gh", "issue", "comment", str(a[1]), "--repo", issue_repo, "--body-file", str(f)]
        else:
            cmd = ["gh", "issue", "close", str(a[1]), "--repo", issue_repo, "--comment", f.read_text()]
        p = run(cmd)
        print(f"{a[0]} {repo}: {'ok' if p.returncode == 0 else p.stderr.strip()}")


def summary(results: dict) -> str:
    bad = {r: v for r, v in results.items() if v["status"] != "ok"}
    other = {r: v["other"] for r, v in results.items() if v.get("other")}
    out = [f"### zizmor online audits on main: {len(results) - len(bad)} of {len(results)} repositories clean", ""]
    if bad:
        out += ["| Repository | Online-audit result |", "|---|---|"]
        for repo, v in sorted(bad.items()):
            what = v["error"][:120] if v["status"] == "error" else f"{len(v['findings'])} finding(s): {v['findings'][0][:120]}"
            out.append(f"| {repo} | {what.replace('|', '/')} |")
        out.append("")
    if other:
        out += ["Other findings of medium severity or above, for each repository's own pull-request lint "
                "(no issue): " + ", ".join(f"{r} {n}" for r, n in sorted(other.items())), ""]
    return "\n".join(out) + "\n"


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--org", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--repos", help="comma-separated owner/repo; default: every public repository of --org")
    ap.add_argument("--zizmor", default="zizmor")
    ap.add_argument("--summary")
    ap.add_argument("--json")
    ap.add_argument("--issues", action="store_true")
    ap.add_argument("--issue-repo")
    ap.add_argument("--run-url", default="")
    a = ap.parse_args(argv)
    if a.issues and not a.issue_repo:
        ap.error("--issues needs --issue-repo")

    work = Path(a.workdir)
    work.mkdir(parents=True, exist_ok=True)
    repos = [r.strip() for r in a.repos.split(",") if r.strip()] if a.repos else list_repos(a.org)
    results = {}
    for repo in repos:
        root, err = fetch(repo, work)
        results[repo] = (audit(a.zizmor, root) if root
                         else {"status": "error", "findings": [], "other": 0, "error": err})
        print(f"{repo}: {results[repo]['status']}", flush=True)

    text = summary(results)
    sys.stdout.write(text)
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write(text)
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1, sort_keys=True))
    if a.issues:
        apply(plan(results, open_issues(a.issue_repo)), results, a.issue_repo, a.run_url, work)
    return 1 if any(v["status"] != "ok" for v in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
