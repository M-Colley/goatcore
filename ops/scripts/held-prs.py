#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""held-prs: the open pull requests whose merge waits on a person, with their age.

    ops/scripts/held-prs.py [--repo OWNER/REPO]... [--json] [--now ISO8601]
    ops/scripts/held-prs.py --from FILE [--json] [--now ISO8601]

A pull request is held on a person when either:
  - its body has a line `Held on: <what>` (or the sentence
    `Merge after ADR <n> is accepted`), for example
        Held on: ADR 1278 accepted
        Held on: environment approval for release
        Held on: warrant widening for the partner feed
    (one hold per line; a list item or bold label is fine);
  - a check run on its head is WAITING, which is how GitHub shows a job
    waiting for a person to approve its environment. No line is needed.

A hold that names `ADR <n>` clears itself once docs/adr/<n>-*.md on
origin/main (fetched by daily-review.sh first) says `Status | Accepted`: the
pull request is then listed as cleared, so its author can remove the line.

Age is counted from the pull request's creation for a body hold, and from
the check run's start for an environment approval. A hold older than 24 hours
is an ASK: the review prints it first, with what to ask for.

`--from FILE` reads the GraphQL answer from a file (the tests use it);
otherwise gh is asked, once per repository. `--now` fixes the clock.
Exit 0 with or without holds; 1 when no repository answered.
"""
import argparse
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
ASK_AFTER_HOURS = 24
HELD_LINE = re.compile(r"^[\s>*_-]*held on(?:\*\*)?\s*:\s*(?:\*\*)?\s*(?P<what>\S.*?)\s*$", re.I | re.M)
# The phrasing PR bodies already use for an ADR hold: "Merge after ADR 1278 is accepted."
MERGE_AFTER_ADR = re.compile(r"\bmerges?\s+(?:only\s+)?(?:after|once|when)\s+(?P<what>ADR[\s-]*\d{4}[^.\n]*)", re.I)
ADR_REF = re.compile(r"\bADR[\s-]*(?P<n>\d{4})\b", re.I)
STATUS_ROW = re.compile(r"^\|\s*Status\s*\|\s*(?P<status>[^|]*)\|", re.M)

QUERY = """query($owner:String!,$name:String!,$cursor:String){
 repository(owner:$owner,name:$name){pullRequests(states:OPEN,first:25,after:$cursor){
  pageInfo{hasNextPage endCursor}
  nodes{number title url isDraft createdAt author{login} body
   commits(last:1){nodes{commit{statusCheckRollup{contexts(first:100){
    checkRunCountsByState{state count} pageInfo{hasNextPage endCursor}
    nodes{... on CheckRun{name status startedAt}}}}}}}}}}}"""

# A head can carry more than 100 checks; the rest of one pull request's list.
CONTEXTS_QUERY = """query($owner:String!,$name:String!,$number:Int!,$cursor:String){
 repository(owner:$owner,name:$name){pullRequest(number:$number){
  commits(last:1){nodes{commit{statusCheckRollup{contexts(first:100,after:$cursor){
   pageInfo{hasNextPage endCursor} nodes{... on CheckRun{name status startedAt}}}}}}}}}}"""


def parse_time(stamp):
    return dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def adr_status(number, root=REPO_ROOT, ref="origin/main"):
    """The ADR's Status cell as main holds it (`ref`, fetched by daily-review.sh),
    or None when main has no such ADR or the ref cannot be read."""
    def git(*a):
        r = subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    names = git("ls-tree", "--name-only", f"{ref}:docs/adr")
    for name in sorted((names or "").split()):
        if name.startswith(f"{number}-") and name.endswith(".md"):
            m = STATUS_ROW.search(git("show", f"{ref}:docs/adr/{name}") or "")
            return m.group("status").strip() if m else ""
    return None


def waiting_checks(pr):
    for run in contexts_of(pr).get("nodes") or []:
        if run and run.get("status") == "WAITING":
            yield run


def holds(pr, now, root=REPO_ROOT):
    """Every hold on one pull request, as dicts."""
    created = parse_time(pr["createdAt"])
    found = []
    body = pr.get("body") or ""
    named = [m.group("what").strip("*_ ") for m in HELD_LINE.finditer(body)]
    named_adrs = {a.group("n") for a in map(ADR_REF.search, named) if a}
    for m in MERGE_AFTER_ADR.finditer(body):
        if ADR_REF.search(m.group("what")).group("n") not in named_adrs:
            named.append(m.group("what").strip())
    for what in named:
        hold = {"kind": "body", "what": what, "since": pr["createdAt"]}
        adr = ADR_REF.search(what)
        if adr:
            hold["kind"] = "adr"
            hold["adr"] = adr.group("n")
            status = adr_status(adr.group("n"), root)
            hold["adr_status"] = status
            if status and status.lower().startswith("accepted"):
                hold["cleared"] = True
        found.append((hold, created))
    for run in waiting_checks(pr):
        since = run.get("startedAt") or pr["createdAt"]
        found.append(({"kind": "environment", "what": f"environment approval for {run['name']}",
                       "since": since}, parse_time(since)))
    out = []
    for hold, start in found:
        hours = int((now - start).total_seconds() // 3600)
        hold["age_hours"] = hours
        cleared = hold.get("cleared", False)
        hold["cleared"] = cleared
        hold["ask"] = (not cleared) and hours >= ASK_AFTER_HOURS
        out.append(hold)
    return out


def ask_text(hold):
    if hold["kind"] == "adr":
        return f"ask a maintainer to decide ADR {hold['adr']} (now {hold.get('adr_status') or 'not on main'})"
    if hold["kind"] == "environment":
        return f"ask an environment reviewer to approve or reject: {hold['what']}"
    return f"ask whoever holds it: {hold['what']}"


def collect(prs_by_repo, now, root=REPO_ROOT):
    rows = []
    for repo, prs in prs_by_repo.items():
        for pr in prs:
            for hold in holds(pr, now, root):
                rows.append({"repo": repo, "number": pr["number"], "title": pr["title"],
                             "url": pr.get("url", ""), "draft": pr.get("isDraft", False),
                             "author": (pr.get("author") or {}).get("login", ""), **hold})
    rows.sort(key=lambda r: (not r["ask"], r["cleared"], -r["age_hours"], r["repo"], r["number"]))
    return rows


def graphql(query, **fields):
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for k, v in fields.items():
        if v is not None:
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True).stdout)


def contexts_of(pr):
    nodes = (pr.get("commits") or {}).get("nodes") or [{}]
    return ((nodes[0].get("commit") or {}).get("statusCheckRollup") or {}).get("contexts") or {}


def waiting_count(contexts):
    return sum(c.get("count", 0) for c in contexts.get("checkRunCountsByState") or [] if c.get("state") == "WAITING")


def complete_contexts(pr, page_contexts):
    """Read the rest of a head's checks when the first page hides a WAITING run.

    `page_contexts(cursor)` returns the next contexts connection."""
    contexts = contexts_of(pr)
    want = waiting_count(contexts)
    while want > len(list(waiting_checks(pr))) and (contexts.get("pageInfo") or {}).get("hasNextPage"):
        more = page_contexts(contexts["pageInfo"]["endCursor"])
        contexts["nodes"] = (contexts.get("nodes") or []) + (more.get("nodes") or [])
        contexts["pageInfo"] = more.get("pageInfo") or {}
    return pr


def fetch(repo):
    owner, name = repo.split("/", 1)
    prs, cursor = [], None
    while True:
        conn = graphql(QUERY, owner=owner, name=name, cursor=cursor)["data"]["repository"]["pullRequests"]
        prs += conn["nodes"]
        if not conn["pageInfo"]["hasNextPage"]:
            break
        cursor = conn["pageInfo"]["endCursor"]
    for pr in prs:
        def page(after, number=pr["number"]):
            doc = graphql(CONTEXTS_QUERY, owner=owner, name=name, number=number, cursor=after)
            return contexts_of(doc["data"]["repository"]["pullRequest"])
        complete_contexts(pr, page)
    return prs


def default_repos():
    out = subprocess.run([str(REPO_ROOT / "ops/scripts/repo-slug.sh"), "pr-repos", str(REPO_ROOT)],
                         capture_output=True, text=True)
    return out.stdout.split() if out.returncode == 0 else []


def render(rows, many_repos):
    asks = sum(r["ask"] for r in rows)
    cleared = sum(r["cleared"] for r in rows)
    lines = [f"HELD ON A PERSON  {len(rows) - cleared} held · {asks} over {ASK_AFTER_HOURS} h · "
             f"{cleared} cleared          ops/scripts/held-prs.py"]
    if not rows:
        lines.append("  none")
    for r in rows:
        ref = f"{r['repo'].split('/')[-1]}#{r['number']}" if many_repos else f"#{r['number']}"
        state = "ASK" if r["ask"] else ("CLEARED" if r["cleared"] else "HELD")
        age = f"{r['age_hours'] // 24}d{r['age_hours'] % 24:02d}h"
        lines.append(f"  {state:<8} {ref:<10} {age:>6}  {r['what']}")
        if r["ask"]:
            lines.append(f"  {'':<8} {'':<10} {'':>6}  {ask_text(r)}")
        elif r["cleared"]:
            lines.append(f"  {'':<8} {'':<10} {'':>6}  ADR {r['adr']} is accepted: remove the Held on line")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", action="append", default=[])
    ap.add_argument("--from", dest="from_file")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now")
    args = ap.parse_args(argv)
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    if args.from_file:
        prs_by_repo = json.loads(pathlib.Path(args.from_file).read_text(encoding="utf-8"))
    else:
        prs_by_repo = {}
        for repo in args.repo or default_repos():
            try:
                prs_by_repo[repo] = fetch(repo)
            except (subprocess.CalledProcessError, KeyError, ValueError):
                print(f"held-prs: {repo} did not answer", file=sys.stderr)
        if not prs_by_repo:
            print("held-prs: no repository answered (gh auth status)", file=sys.stderr)
            return 1
    rows = collect(prs_by_repo, now)
    if args.json:
        print(json.dumps({"ask_after_hours": ASK_AFTER_HOURS, "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "holds": rows}, indent=2))
    else:
        print(render(rows, len(prs_by_repo) > 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
