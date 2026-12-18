#!/usr/bin/env python3
"""dco: every commit a pull request adds carries its author's Developer Certificate of Origin sign-off.

Runs from main under pull_request_target and merge_group (.github/workflows/dco.yml).
It never checks out, builds or runs the pull request's code: it reads each
commit's author and message from the GitHub API and nothing else.

The commits a pull request adds are those its head has and its base branch, as
it is now, does not: compare/<tip of the base branch>...<head>. The base commit
GitHub recorded for the pull request, and so its commit list, can be older and
take in commits the base branch has gained since.

A commit passes when the trailer block of its message (the last paragraph,
read the way `git interpret-trailers --parse` reads it) holds a
`Signed-off-by:` line whose name or address is the commit author's. A
`Signed-off-by:` in the body of the message is not a trailer. A merge commit
is read like any other.

It looks forward only: a commit whose committer time is earlier than the time
in effective-from.txt beside this file is not read, so a pull request that was
already open is judged on what is pushed to it afterwards. commit-identity
does the same (ADR 1276).

The one exemption: a commit Dependabot made, in a pull request Dependabot
opened. Both the pull request's author and the commit's GitHub author must be
the login in AUTOMATION_LOGINS, the same list contributor-trust uses. A
Dependabot identity in a commit of anyone else's pull request is read like any
other commit.

The job exits 0 when every commit read passes, 1 when any fails, and 2 when it
could not decide (an API failure, a missing input). It never passes on an
error.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API = "https://api.github.com"
AUTOMATION_LOGINS = {"dependabot[bot]"}
# A pull request that adds more commits than this is refused, not read in part.
MAX_COMMITS = 250
TRAILER_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9-]*)\s*:\s*(.*)$")
SIGNOFF = re.compile(r"^(.*?)\s*<([^<>]*)>\s*$")


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- pure logic


def trailer_block(message: str) -> list[tuple[str, str]]:
    """(key, value) for each trailer in the message's last paragraph.

    Git's rule: the last paragraph is a trailer block when every line in it is
    a trailer (or a continuation line), or when it holds a Signed-off-by line
    and at least a quarter of its lines are trailers.
    """
    paragraphs = [p for p in re.split(r"\n\s*\n", message.strip()) if p.strip()]
    if len(paragraphs) < 2:  # the subject line alone is never a trailer block
        return []
    lines = paragraphs[-1].splitlines()
    out: list[tuple[str, str]] = []
    other = 0
    for line in lines:
        if line[:1].isspace() and out:
            out[-1] = (out[-1][0], out[-1][1] + " " + line.strip())
            continue
        m = TRAILER_LINE.match(line.strip())
        if m:
            out.append((m.group(1), m.group(2).strip()))
        else:
            other += 1
    if not out:
        return []
    if other == 0:
        return out
    has_signoff = any(k.casefold() == "signed-off-by" for k, _ in out)
    return out if has_signoff and len(out) * 4 >= len(out) + other else []


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and a.strip()) and bool(b and b.strip()) and a.strip().casefold() == b.strip().casefold()


def signed_off(name: str, email: str, message: str) -> bool:
    """True when a Signed-off-by trailer names the author by name or by address."""
    for key, value in trailer_block(message):
        if key.casefold() != "signed-off-by":
            continue
        m = SIGNOFF.match(value)
        if m and (_same(m.group(1), name) or _same(m.group(2), email)):
            return True
    return False


@dataclass
class Commit:
    sha: str
    author_name: str
    author_email: str
    author_login: str | None
    message: str
    committed_at: str = ""   # ISO time the commit object was made


def load_effective_from(text: str) -> str:
    """The first non-comment line of effective-from.txt: an ISO time in UTC, or empty."""
    for ln in text.splitlines():
        if ln.strip() and not ln.lstrip().startswith("#"):
            return ln.strip()
    return ""


def in_force(c: Commit, effective_from: str) -> bool:
    if not effective_from or not c.committed_at:
        return True
    return c.committed_at >= effective_from  # both `YYYY-MM-DDTHH:MM:SSZ`, so text order is time order


def exempt(c: Commit, pr_author: str) -> bool:
    return pr_author in AUTOMATION_LOGINS and c.author_login == pr_author


def failing(commits: list[Commit], pr_author: str, effective_from: str = "") -> list[Commit]:
    """The commits that need a sign-off and lack one."""
    return [c for c in commits
            if in_force(c, effective_from) and not exempt(c, pr_author)
            and not signed_off(c.author_name, c.author_email, c.message)]


# ---------------------------------------------------------------- GitHub API


def api(path: str, token: str):
    url = path if path.startswith("http") else API + path
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "Accept": "application/vnd.github+json",
                                               "X-GitHub-Api-Version": "2022-11-28",
                                               "User-Agent": "dco"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ApiError(f"GET {url.split('?')[0]}: HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ApiError(f"GET {url.split('?')[0]}: {e}") from e


def commit_of(c: dict) -> Commit:
    g = c.get("commit") or {}
    ga, gc = g.get("author") or {}, g.get("committer") or {}
    return Commit(sha=c["sha"], author_name=ga.get("name") or "", author_email=ga.get("email") or "",
                  author_login=(c.get("author") or {}).get("login"),
                  message=g.get("message") or "", committed_at=gc.get("date") or "")


def read_commits(repo: str, base_ref: str, head: str, token: str) -> list[Commit]:
    """The commits <head> has and the tip of the branch <base_ref> does not."""
    tip = api(f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(base_ref)}", token)["object"]["sha"]
    out: list[Commit] = []
    page = 1
    while True:
        cmp = api(f"/repos/{repo}/compare/{tip}...{head}?per_page=100&page={page}", token)
        total = int(cmp["total_commits"])
        if not cmp["merge_base_commit"]["sha"]:
            raise ApiError(f"{head[:12]} has no merge base with {base_ref}")
        if total > MAX_COMMITS:
            raise ApiError(f"{total} commits, the check reads at most {MAX_COMMITS}: split the pull request")
        chunk = cmp["commits"]
        out.extend(commit_of(c) for c in chunk)
        if not chunk or len(out) >= total:
            break
        page += 1
    if len(out) != total:
        # A short read must never become a pass.
        raise ApiError(f"read {len(out)} commits, the comparison has {total}")
    return out


def main() -> int:
    env = os.environ
    summary = Path(env.get("GITHUB_STEP_SUMMARY", os.devnull))
    if env.get("EVENT_NAME") == "merge_group":
        # A push to a queued pull request takes it out of the queue, so its
        # commits were decided on the pull request.
        print("dco: decided on the pull request")
        return 0
    try:
        token = env["GITHUB_TOKEN"]
        repo = env["GITHUB_REPOSITORY"]
        pr_number = int(env["PR_NUMBER"])
        pr = api(f"/repos/{repo}/pulls/{pr_number}", token)
        pr_author = pr["user"]["login"]
        since_file = Path(__file__).with_name("effective-from.txt")
        effective = load_effective_from(since_file.read_text()) if since_file.exists() else ""
        commits = read_commits(repo, pr["base"]["ref"], pr["head"]["sha"], token)
    except (ApiError, KeyError, TypeError, ValueError) as e:
        print(f"::error title=dco::could not decide ({type(e).__name__}: {e}); re-run the job")
        return 2

    bad = failing(commits, pr_author, effective)
    with summary.open("a") as fh:
        if bad:
            fh.write(f"### dco: {len(bad)} commit(s) without the author's sign-off\n\n")
            for c in bad:
                fh.write(f"- `{c.sha[:10]}`\n")
            fh.write("\nAdd it with `git rebase --signoff origin/main` and `git push --force-with-lease`. "
                     "CONTRIBUTING.md, Commits.\n")
        else:
            fh.write(f"### dco: pass\n\n{len(commits)} commit(s), each signed off by its author or exempt.\n")
    for c in bad:
        print(f"::error title=dco::commit {c.sha} has no Signed-off-by trailer with its author's name or address")
    if bad:
        print("dco: add the sign-off with `git rebase --signoff origin/main`, then `git push --force-with-lease`")
        return 1
    print(f"dco: pass, {len(commits)} commit(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
