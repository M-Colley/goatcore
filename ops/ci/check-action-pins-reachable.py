#!/usr/bin/env python3
"""check-action-pins-reachable.py: every action pinned by commit is reachable upstream.

    ops/ci/check-action-pins-reachable.py [ROOT] [--cache FILE] [--json]

Reads every `uses: <owner>/<repo>[/<path>]@<40-hex>` in ROOT's .github/workflows and
.github/actions, and refuses (exit 1) any commit that is neither reachable from a tag of
that action's repository nor from its default branch. A commit only on another branch
(a branch upstream can rebuild) or only in a fork is refused: when that branch is
rebuilt, the pin points at a commit with no history (zizmor's impostor-commit). Nothing
is exempt.

How a commit is settled, cheapest first (git protocol, then the API only if git fails):
  1. `git ls-remote <repo>`: the commit is a tag's commit or the default branch's head.
  2. a blobless fetch of the default branch and the tags into a cache directory, then
     `git for-each-ref --contains <sha>`: the commit is in their history. A commit the
     fetch does not bring is in neither, so it is refused.
  3. only when git itself fails (no network to the repository): GitHub's compare API,
     default branch...sha, with $GITHUB_TOKEN. This step sees the default branch only,
     so a commit reachable only from a tag is unsettled there (exit 2), never passed.
Each result is kept in the cache file (default ~/.cache/goat-action-pins/action-pins.json,
outside every checkout, so a local run leaves nothing for git to pick up),
keyed <owner>/<repo>@<sha>, so a re-run makes no call for a known commit. The run prints
how many git and API calls it made.

ACTION_PINS_URL (default https://github.com/{repo}) names where an action's repository
is fetched from; the tests point it at local repositories.
Exit 0: every pin reachable. 1: one or more refused. 2: usage or an unsettled commit.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(/[^@\s'\"]*)?@([0-9a-f]{40})\b")


class Calls:
    git = 0
    api = 0


def pins(root: Path) -> dict[tuple[str, str], list[str]]:
    """(repo, sha) -> the file:line places that pin it."""
    out: dict[tuple[str, str], list[str]] = {}
    files = sorted(list((root / ".github/workflows").glob("*.y*ml"))
                   + list((root / ".github/actions").glob("**/action.y*ml")))
    for f in files:
        for n, line in enumerate(f.read_text().splitlines(), 1):
            m = USES.match(line)
            if m:
                out.setdefault((m.group(1).lower(), m.group(3)), []).append(f"{f.relative_to(root)}:{n}")
    return out


def git(*args, cwd=None) -> subprocess.CompletedProcess:
    Calls.git += 1
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def url(repo: str) -> str:
    return os.environ.get("ACTION_PINS_URL", "https://github.com/{repo}").format(repo=repo)


def ls_remote(repo: str) -> tuple[str, dict[str, str]] | None:
    """(default branch head, {tag commit: tag}) from git ls-remote, or None if git failed."""
    r = git("ls-remote", "--symref", url(repo), "HEAD", "refs/tags/*")
    if r.returncode != 0:
        return None
    head, tags = "", {}
    for line in r.stdout.splitlines():
        if line.startswith("ref:"):
            continue
        sha, ref = line.split("\t", 1)
        if ref == "HEAD":
            head = sha
        elif ref.startswith("refs/tags/"):
            name = ref[len("refs/tags/"):]
            if name.endswith("^{}"):
                tags[sha] = name[:-3]          # the commit an annotated tag points at
            else:
                tags.setdefault(sha, name)
    return head, tags


def fetched_contains(repo: str, sha: str, cache_dir: Path) -> bool | None:
    """Whether sha is in the history of the default branch or a tag; None if git failed."""
    d = cache_dir / (repo.replace("/", "__") + ".git")
    if not d.exists():
        if git("init", "-q", "--bare", str(d)).returncode != 0:
            return None
    r = git("fetch", "-q", "--filter=blob:none", "--force", url(repo),
            "+HEAD:refs/default", "+refs/tags/*:refs/tags/*", cwd=d)
    if r.returncode != 0:
        return None
    if git("cat-file", "-e", f"{sha}^{{commit}}", cwd=d).returncode != 0:
        return False                           # neither history brought it
    r = git("for-each-ref", "--contains", sha, "--format=%(refname)", "refs/default", "refs/tags", cwd=d)
    return r.returncode == 0 and bool(r.stdout.strip())


def api_contains(repo: str, sha: str) -> bool | None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        return None
    try:
        Calls.api += 1
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}",
                                     headers={"Authorization": f"Bearer {token}"})
        default = json.load(urllib.request.urlopen(req, timeout=30))["default_branch"]
        Calls.api += 1
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/compare/{default}...{sha}",
                                     headers={"Authorization": f"Bearer {token}"})
        status = json.load(urllib.request.urlopen(req, timeout=30)).get("status")
        return True if status in ("identical", "behind") else None
    except Exception:
        return None


def settle(repo: str, sha: str, cache_dir: Path) -> tuple[bool | None, str]:
    lr = ls_remote(repo)
    if lr is not None:
        head, tags = lr
        if sha == head:
            return True, "the default branch's head"
        if sha in tags:
            return True, f"tag {tags[sha]}"
    got = fetched_contains(repo, sha, cache_dir)
    if got is not None:
        return got, ("in the default branch's or a tag's history" if got
                     else "on no tag and not in the default branch's history")
    if api_contains(repo, sha):
        return True, "in the default branch's history (compare API)"
    return None, ("git could not reach the repository, and the API did not find the commit "
                  "in its default branch's history")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--cache")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    cache_file = Path(a.cache) if a.cache else Path.home() / ".cache/goat-action-pins/action-pins.json"
    cache_dir = cache_file.parent / "action-pins-repos"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    found = pins(root)
    refused, unsettled, results = [], [], {}
    for (repo, sha), where in sorted(found.items()):
        key = f"{repo}@{sha}"
        if key in cache:
            ok, how = cache[key]["reachable"], cache[key]["how"] + " (cached)"
        else:
            ok, how = settle(repo, sha, cache_dir)
            if ok is not None:
                cache[key] = {"reachable": ok, "how": how}
        results[key] = {"reachable": ok, "how": how, "pinned_at": where}
        if ok is False:
            refused.append((key, how, where))
        elif ok is None:
            unsettled.append((key, how, where))
    cache_file.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    if a.json:
        print(json.dumps(results, indent=1, sort_keys=True))
    for key, how, where in refused:
        print(f"refused: {key} is {how}; pinned at {', '.join(where)}", file=sys.stderr)
    for key, how, where in unsettled:
        print(f"unsettled: {key}: {how}; pinned at {', '.join(where)}", file=sys.stderr)
    print(f"check-action-pins-reachable: {len(found)} pinned commits, {len(refused)} refused, "
          f"{len(unsettled)} unsettled; {Calls.git} git calls, {Calls.api} API calls")
    return 1 if refused else (2 if unsettled else 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
