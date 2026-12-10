#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""sync-main: bring the mirror's main to goatcore's change-journal directory through a pull request.

Run by .github/workflows/mirror-from-goatcore.yml in the standalone repository,
with GH_TOKEN set to the goat-change-journal-mirror GitHub App's short-lived
installation token. The organisation's rules admit a change to main only through
a pull request whose required workflows passed; the App's pull requests trigger
them. Each run does at most one of:

  * nothing, when main's tree already equals the split's tree;
  * merge the open sync pull request, when it carries the split's tree and
    GitHub reports it mergeable with every requirement met (state CLEAN);
  * leave the open sync pull request alone, when it carries the split's tree and
    its checks have not finished;
  * otherwise (no pull request, or one carrying an older tree): put a fresh
    commit of the split's tree on the branch sync/goatcore, starting at main,
    and open (or keep) the pull request to main.

Commits are made through GitHub's createCommitOnBranch, so GitHub signs them,
and the merge is a squash merge GitHub makes, so main only ever receives
commits GitHub signed. The commit message names the goatcore commit and lists
the goatcore commits to the directory since main's last sync.

Usage (inside the goatcore clone that holds the split as branch `split`):

  sync-main.py --repo OWNER/NAME --split split --goatcore-head <sha>
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys

BRANCH = "sync/goatcore"
TITLE = "Sync from goatcore ops/postgres/change-journal"
MARK = "goatcore-commit:"


def run(*args: str, input: str | None = None) -> str:
    p = subprocess.run(list(args), input=input, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"sync-main: {' '.join(args[:3])} exited {p.returncode}: {p.stderr.strip()[:400]}")
    return p.stdout


def api_args(path: str, method: str = "GET", fields: dict | None = None) -> list[str]:
    """The gh api command line. A string field goes as -f (sent as a string);
    a bool or int goes as -F, which gh sends as a JSON boolean or number, so
    {"force": True} reaches GitHub as force: true (a string "true" is refused, HTTP 422)."""
    args = ["gh", "api", "-X", method, path]
    for k, v in (fields or {}).items():
        if isinstance(v, bool):
            args += ["-F", f"{k}={'true' if v else 'false'}"]
        elif isinstance(v, int):
            args += ["-F", f"{k}={v}"]
        else:
            args += ["-f", f"{k}={v}"]
    return args


def gh_api(path: str, method: str = "GET", fields: dict | None = None) -> object:
    out = run(*api_args(path, method, fields))
    return json.loads(out) if out.strip() else None


def graphql(query: str, variables: dict) -> dict:
    out = run("gh", "api", "graphql", "--input", "-", input=json.dumps({"query": query, "variables": variables}))
    data = json.loads(out)
    if data.get("errors"):
        raise SystemExit(f"sync-main: graphql: {json.dumps(data['errors'])[:400]}")
    return data["data"]


def git(*args: str) -> str:
    return run("git", *args)


def tree_files(ref: str) -> dict[str, str]:
    """path -> blob sha, for every file under ref (submodules and symlinks are refused)."""
    out = {}
    for line in git("ls-tree", "-r", "-z", ref).split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, kind, sha = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise SystemExit(f"sync-main: {path} is a {kind} with mode {mode}; createCommitOnBranch carries regular files only")
        out[path] = sha
    return out


def same_files(have: dict[str, str], want: dict[str, str]) -> bool:
    """The same paths with the same contents. File modes are not compared: the
    commit API this workflow writes through cannot set the executable bit, so a
    tree it wrote never hashes like goatcore's split (install.sh, tests/run.sh and
    mirror/bootstrap.sh are 100755 there). Comparing tree hashes made every run
    rebuild the sync branch, which closed its open pull request unmerged."""
    return have == want


def file_changes(main_ref: str, split_ref: str) -> dict:
    have, want = tree_files(main_ref), tree_files(split_ref)
    additions = [{"path": p, "contents": base64.b64encode(subprocess.run(["git", "cat-file", "blob", sha], capture_output=True, check=True).stdout).decode()}
                 for p, sha in sorted(want.items()) if have.get(p) != sha]
    deletions = [{"path": p} for p in sorted(set(have) - set(want))]
    return {"additions": additions, "deletions": deletions}


def last_synced(main_ref: str) -> str | None:
    """The goatcore commit main's last sync named, from its commit messages."""
    for body in git("log", "-50", "--format=%B%x00", main_ref).split("\0"):
        m = re.search(rf"^{MARK}\s*([0-9a-f]{{40}})", body, re.M)
        if m:
            return m.group(1)
    return None


def message(goatcore_head: str, since: str | None) -> dict:
    rng = f"{since}..{goatcore_head}" if since else goatcore_head
    log = git("log", "--format=- %h %s", "-200", rng, "--", "ops/postgres/change-journal")
    body = f"{MARK} {goatcore_head}\n\nGoatcore commits to ops/postgres/change-journal{' since ' + since[:12] if since else ''}:\n{log or '- (none)'}"
    return {"headline": f"{TITLE} at {goatcore_head[:12]}", "body": body}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--split", required=True, help="the local ref holding goatcore's split of the directory")
    ap.add_argument("--goatcore-head", required=True)
    a = ap.parse_args()
    owner, name = a.repo.split("/", 1)

    token = os.environ.get("GH_TOKEN", "")
    if not token:
        raise SystemExit("sync-main: GH_TOKEN (the App's installation token) is not set")
    # The token travels in a header, never in a URL.
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    remote = f"https://github.com/{a.repo}.git"
    hdr = ["-c", f"http.extraheader=AUTHORIZATION: basic {auth}"]
    git(*hdr, "fetch", "--quiet", "--no-tags", remote, "+refs/heads/main:refs/mirror/main")
    main_head = git("rev-parse", "refs/mirror/main").strip()
    split_files = tree_files(a.split)
    if same_files(tree_files("refs/mirror/main"), split_files):
        print("main already carries the split's tree; nothing to do")
        return 0

    prs = gh_api(f"repos/{a.repo}/pulls?state=open&head={owner}:{BRANCH}")
    pr = prs[0] if prs else None
    if pr:
        git(*hdr, "fetch", "--quiet", "--no-tags", remote, f"+refs/heads/{BRANCH}:refs/mirror/sync")
        sync_head = git("rev-parse", "refs/mirror/sync").strip()
        if same_files(tree_files("refs/mirror/sync"), split_files):
            st = graphql("query($o:String!,$n:String!,$num:Int!){repository(owner:$o,name:$n){pullRequest(number:$num){mergeStateStatus}}}",
                         {"o": owner, "n": name, "num": pr["number"]})["repository"]["pullRequest"]["mergeStateStatus"]
            if st == "CLEAN":
                # Only the commit this workflow made, and checked, is merged.
                run("gh", "pr", "merge", str(pr["number"]), "--repo", a.repo, "--squash", "--delete-branch", "--match-head-commit", sync_head)
                print(f"merged #{pr['number']} into main")
            else:
                print(f"#{pr['number']} carries the split's tree; merge state {st}, left for a later run")
            return 0

    # A fresh commit of the split's tree on sync/goatcore, starting at main.
    if pr or gh_api_exists(a.repo, BRANCH):
        gh_api(f"repos/{a.repo}/git/refs/heads/{BRANCH}", "PATCH", {"sha": main_head, "force": True})
    else:
        gh_api(f"repos/{a.repo}/git/refs", "POST", {"ref": f"refs/heads/{BRANCH}", "sha": main_head})
    changes = file_changes("refs/mirror/main", a.split)
    oid = graphql("mutation($input: CreateCommitOnBranchInput!){createCommitOnBranch(input:$input){commit{oid}}}", {"input": {
        "branch": {"repositoryNameWithOwner": a.repo, "branchName": BRANCH},
        "expectedHeadOid": main_head,
        "message": message(a.goatcore_head, last_synced("refs/mirror/main")),
        "fileChanges": changes,
    }})["createCommitOnBranch"]["commit"]["oid"]
    print(f"{BRANCH} -> {oid[:12]} ({len(changes['additions'])} file(s) written, {len(changes['deletions'])} removed)")
    if not pr:
        url = run("gh", "pr", "create", "--repo", a.repo, "--base", "main", "--head", BRANCH, "--title", TITLE,
                  "--body", f"Brings main to goatcore's ops/postgres/change-journal at {a.goatcore_head}. Opened by the mirror workflow; it merges this when the required checks pass.").strip()
        print(f"opened {url}")
    return 0


def gh_api_exists(repo: str, branch: str) -> bool:
    p = subprocess.run(["gh", "api", f"repos/{repo}/git/ref/heads/{branch}"], capture_output=True, text=True)
    return p.returncode == 0


if __name__ == "__main__":
    sys.exit(main())
