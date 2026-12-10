#!/usr/bin/env python3
"""Each image goatcore builds on main is pinned in ops/pins/fleet-pins.yaml soon after.

For every row of ops/pins/fleet-pins.yaml whose image this repository builds (a
row with an image_workflow and no other image_repository) and that pins an
image, this finds the newest attested build of that image on main and compares
it with the pin:

  1. the image workflow's successful runs on main, newest first (one API call
     per workflow, shared by the rows it builds);
  2. for each run, the image's `sha-<short>` tag in the registry, which the
     build pushes for the commit it built, and that index's digest;
  3. a build counts once this repository holds an attestation for that digest
     (one API call); the first such run is the newest attested build.

The pin is current only when its digest is the newest build's digest. The
pin's source_commit is its own claim about that image, so it never makes a pin
current; it only describes the difference and dates it:

  - commits: commits from source_commit to the newest build's commit touch the
    workflow's `on.push.paths` (all commits when it has none); they are what
    the pin is missing;
  - rebuild: none of them do;
  - claims-newest: source_commit is the newest build's commit, but the digest
    is another image (flagged at once);
  - claims-ahead, claims-off-main: source_commit is past the newest build, or
    off main's line to it;
  - no-source-commit: the row names none.

A pin whose digest is not the newest build's is flagged when that build has
stayed unpinned for 24 hours, or for 2 hours when one of the missing commits
marks a security property: a subject whose scope is `sec` or `security`
(`fix(sec): ...`, `fix(sec-tls): ...`), or a subject or body naming ADR 1302 or
ADR 1305. Unpinned since: the oldest listed main run whose commit holds the
first missing commit, or the newest build's run when there is none.

Other states, in the job summary only: an image with no attested build among
the listed runs, and a row that pins no image.

Report-only. It writes a Markdown table (--summary, the job summary), and with
--issue it keeps one issue in this repository: opened or reopened and rewritten
while anything is flagged, closed when nothing is. It never fails because a pin
drifted; it fails on bad input or an API error.

CI checks the repository out with its full history (fetch-depth: 0).

    check-built-vs-pinned.py [--repository O/R] [--summary FILE] [--issue]
    check-built-vs-pinned.py --fixture FILE --now 2026-12-10T12:00:00Z
"""
import argparse
import base64
import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
PINS = "ops/pins/fleet-pins.yaml"

# The pins file's rules live in check-pin-source-commits.py; this reads rows with them.
_spec = importlib.util.spec_from_file_location("check_pin_source_commits",
                                               Path(__file__).with_name("check-pin-source-commits.py"))
pins_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pins_rules)

FLEET = re.compile(r"^ghcr\.io/[^/]+/([a-z0-9][a-z0-9._/-]*?)(?::[^@]+)?@(sha256:[0-9a-f]{64})$")
SECURITY_SUBJECT = re.compile(r"^[a-z]+\((sec|security)(-[a-z0-9-]+)?\)!?:")
SECURITY_ADR = re.compile(r"\bADR[ -]?(1302|1305)\b|\b(1302|1305)-[a-z0-9-]+\.md\b")
HOURS_PLAIN = 24
HOURS_SECURITY = 2
RUNS_PER_WORKFLOW = 20
TITLE = "Built but not pinned: newer image builds on main that ops/pins/fleet-pins.yaml does not name"
MARKER = "<!-- check-built-vs-pinned -->"
COMMITS_SHOWN = 20


def utc(s):
    return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def stamp(t):
    return t.strftime("%Y-%m-%d %H:%MZ")


class Git:
    def __init__(self, root):
        self.root = Path(root)

    def _run(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True)

    def has(self, c):
        return self._run("cat-file", "-e", f"{c}^{{commit}}").returncode == 0

    def is_ancestor(self, a, b):
        return self._run("merge-base", "--is-ancestor", a, b).returncode == 0

    def commits(self, base, head, pathspecs):
        """(sha, committer time, subject, body) for base..head, oldest first."""
        r = self._run("log", "--reverse", "--format=%H%x1f%cI%x1f%s%x1f%b%x1e", f"{base}..{head}", "--", *pathspecs)
        if r.returncode != 0:
            raise RuntimeError(f"git log {base[:12]}..{head[:12]}: {r.stderr.strip()[:200]}")
        out = []
        for rec in r.stdout.split("\x1e"):
            rec = rec.strip("\n")
            if rec:
                sha, when, subject, body = rec.split("\x1f", 3)
                out.append({"sha": sha, "time": utc(when), "subject": subject, "body": body})
        return out


def pathspecs(workflow_text):
    """git pathspecs for a workflow's on.push.paths; [] when it has none."""
    doc = yaml.safe_load(workflow_text) or {}
    on = doc.get("on", doc.get(True)) or {}
    push = on.get("push") if isinstance(on, dict) else None
    paths = (push or {}).get("paths") if isinstance(push, dict) else None
    specs = []
    for p in paths or []:
        p = str(p)
        specs.append(f":(exclude,glob){p[1:]}" if p.startswith("!") else f":(glob){p}")
    return specs if any(not s.startswith(":(exclude") for s in specs) else []


def security_marked(c):
    return bool(SECURITY_SUBJECT.match(c["subject"]) or SECURITY_ADR.search(c["subject"] + "\n" + c["body"]))


class GitHub:
    """Runs and attestations from the GitHub API (gh), digests from the registry."""

    def __init__(self, repository):
        self.repository = repository
        self.owner = repository.split("/")[0].lower()
        self.calls = 0
        self.registry_calls = 0
        self._tokens = {}

    def _api(self, path):
        self.calls += 1
        r = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github+json", path],
                           capture_output=True, text=True)
        if r.returncode != 0:
            if "HTTP 404" in r.stderr:
                return None
            raise RuntimeError(f"gh api {path}: {r.stderr.strip()[:300]}")
        return json.loads(r.stdout)

    def runs(self, workflow):
        name = Path(workflow).name
        d = self._api(f"repos/{self.repository}/actions/workflows/{name}/runs"
                      f"?branch=main&status=success&per_page={RUNS_PER_WORKFLOW}") or {}
        return [{"head_sha": r["head_sha"], "time": r["updated_at"], "url": r["html_url"]}
                for r in d.get("workflow_runs", [])]

    def attested(self, digest):
        d = self._api(f"repos/{self.repository}/attestations/{digest}?per_page=1")
        return bool(d and d.get("attestations"))

    def _registry(self, url, headers):
        self.registry_calls += 1
        req = urllib.request.Request(url, headers=headers, method="HEAD" if "manifests" in url else "GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.headers, (resp.read() if req.get_method() == "GET" else b"")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, b""
            raise RuntimeError(f"registry {url}: HTTP {e.code}")

    def digest(self, image, tag):
        repo = f"{self.owner}/{image}"
        if repo not in self._tokens:
            headers = {}
            token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
            if token:
                headers["Authorization"] = "Basic " + base64.b64encode(f"x:{token}".encode()).decode()
            _, body = self._registry(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{repo}:pull", headers)
            self._tokens[repo] = json.loads(body or b"{}").get("token", "")
        accept = ", ".join(["application/vnd.oci.image.index.v1+json",
                            "application/vnd.docker.distribution.manifest.list.v2+json",
                            "application/vnd.oci.image.manifest.v1+json",
                            "application/vnd.docker.distribution.manifest.v2+json"])
        headers, _ = self._registry(f"https://ghcr.io/v2/{repo}/manifests/{tag}",
                                    {"Authorization": f"Bearer {self._tokens[repo]}", "Accept": accept})
        return headers.get("Docker-Content-Digest") if headers else None


class Fixture:
    """The same three reads from a JSON file: {"runs": {workflow: [...]},
    "tags": {"image:tag": digest}, "attested": [digest, ...]}."""

    def __init__(self, data):
        self.data = data
        self.calls = 0
        self.registry_calls = 0

    def runs(self, workflow):
        self.calls += 1
        return list(self.data.get("runs", {}).get(workflow, []))

    def digest(self, image, tag):
        self.registry_calls += 1
        return self.data.get("tags", {}).get(f"{image}:{tag}")

    def attested(self, digest):
        self.calls += 1
        return digest in self.data.get("attested", [])


def evaluate(pins, source, git, read_workflow, now, repository=pins_rules.THIS_REPOSITORY):
    """One result per row whose image this repository builds."""
    runs_cache, out = {}, []
    for name, row in (pins.get("components") or {}).items():
        if not pins_rules.first_party(row) or pins_rules.image_repository(row).lower() != repository.lower():
            continue
        wf = str(row["image_workflow"])
        res = {"component": name, "workflow": wf, "image": None, "pinned_digest": None,
               "pinned_commit": row.get("source_commit"), "newest": None, "commits": [],
               "security": False, "since": None, "state": None, "detail": None}
        out.append(res)
        m = FLEET.match(str(row.get("fleet") or ""))
        if row.get("fleet") is None:
            res["state"] = "no-pin"
            continue
        if not m:
            raise ValueError(f"{PINS} {name}: fleet {row['fleet']!r} is not ghcr.io/<org>/<image>[:tag]@sha256:<64 hex>")
        res["image"], res["pinned_digest"] = m.group(1), m.group(2)
        if wf not in runs_cache:
            runs_cache[wf] = source.runs(wf)
        runs = runs_cache[wf]
        for run in runs:
            d = source.digest(res["image"], "sha-" + run["head_sha"][:7])
            if d and source.attested(d):
                res["newest"] = {"commit": run["head_sha"], "digest": d, "time": utc(run["time"]), "url": run["url"]}
                break
        new, src = res["newest"], res["pinned_commit"]
        if not new:
            res["state"] = "no-attested-build"
            continue
        # Only the digest proves which image a pin runs; source_commit is the pin's own
        # claim about it, so it describes a difference and never settles one.
        if new["digest"] == res["pinned_digest"]:
            res["state"] = "current"
            continue
        if src and new["commit"] == src:
            res["detail"] = "claims-newest"
        elif src and git.has(src) and git.has(new["commit"]):
            if git.is_ancestor(new["commit"], src):
                res["detail"] = "claims-ahead"
            elif not git.is_ancestor(src, new["commit"]):
                res["detail"] = "claims-off-main"
            else:
                res["commits"] = git.commits(src, new["commit"], pathspecs(read_workflow(wf)))
                res["detail"] = "commits" if res["commits"] else "rebuild"
        else:
            res["detail"] = "no-source-commit"

        def since(commit):
            held = [utc(r["time"]) for r in runs if r["head_sha"] == commit or git.is_ancestor(commit, r["head_sha"])]
            return min(held) if held else new["time"]

        first = res["commits"][0]["sha"] if res["commits"] else None
        sec = next((c for c in res["commits"] if security_marked(c)), None)
        res["security"] = sec is not None
        res["since"] = since(first) if first else new["time"]
        flagged = res["detail"] == "claims-newest" or now - res["since"] >= dt.timedelta(hours=HOURS_PLAIN)
        if sec is not None:
            flagged = flagged or now - since(sec["sha"]) >= dt.timedelta(hours=HOURS_SECURITY)
        res["state"] = "unpinned" if flagged else "unpinned-recent"
    return out


STATE_TEXT = {
    "current": "pinned to the newest attested build (same digest)",
    "unpinned": "FLAGGED: the pinned digest is not the newest attested build's",
    "unpinned-recent": "the pinned digest is not the newest attested build's, inside its window",
    "no-attested-build": "no attested build on main among the listed runs",
    "no-pin": "pins no image",
}

DETAIL_TEXT = {
    "commits": "commits since the pin's source_commit touch the workflow's paths",
    "rebuild": "no commit since the pin's source_commit touches the workflow's paths (a rebuild)",
    "claims-newest": "source_commit names the newest build's commit, but the digest is another image",
    "claims-ahead": "source_commit is ahead of the newest build, but the digest is not that build's",
    "claims-off-main": "source_commit is not on main's line to the newest build",
    "no-source-commit": "the row names no source_commit",
}


def state_text(r):
    text = STATE_TEXT[r["state"]]
    return f"{text}: {DETAIL_TEXT[r['detail']]}" if r.get("detail") else text


def short_digest(d):
    return d[:19] if d else "-"


def short(c):
    return c[:9] if c else "-"


def summary(results, source):
    lines = ["## Built vs pinned", "",
             "| Component | Image | Pinned | Newest attested build | Unpinned since | State |",
             "|---|---|---|---|---|---|"]
    for r in results:
        new = r["newest"]
        newest = f"[{short(new['commit'])}]({new['url']}) `{short_digest(new['digest'])}`" if new else "-"
        pinned = f"{short(r['pinned_commit'])} `{short_digest(r['pinned_digest'])}`" if r["pinned_digest"] else "-"
        since = stamp(r["since"]) + (" (security)" if r["security"] else "") if r["since"] else "-"
        lines.append(f"| {r['component']} | {r['image'] or '-'} | {pinned} | {newest} | {since} | {state_text(r)} |")
    lines += ["", f"GitHub API calls: {source.calls}. Registry reads: {source.registry_calls}."]
    return "\n".join(lines) + "\n"


def issue_body(flagged, now):
    out = [MARKER, "",
           f"Checked {stamp(now)} by `ops/ci/check-built-vs-pinned.py`. Each image below has an attested build "
           f"on main that `ops/pins/fleet-pins.yaml` does not pin: {HOURS_PLAIN} hours after the build, or "
           f"{HOURS_SECURITY} hours when a commit it carries marks a security property. Move the pin "
           f"(`fleet` and `source_commit`) to the newest build, or say on this issue why it stays.", ""]
    for r in flagged:
        new = r["newest"]
        out += [f"### {r['component']} ({r['image']})", "",
                f"- Pinned: `{r['pinned_digest']}`, built from {r['pinned_commit'] or 'an unrecorded commit'}",
                f"- Newest: `{new['digest']}`, built from {new['commit']} ({new['url']})",
                f"- Unpinned since {stamp(r['since'])}" + (", carries a security-marked commit" if r["security"] else ""),
                f"- {DETAIL_TEXT[r['detail']]}" + (" (flagged at once: the pin's commit and digest disagree)"
                                                   if r["detail"] == "claims-newest" else ""),
                ""]
        if r["commits"]:
            out.append(f"Commits between that touch `{r['workflow']}`'s paths:")
            out.append("")
            for c in r["commits"][:COMMITS_SHOWN]:
                mark = " (security)" if security_marked(c) else ""
                out.append(f"- {c['sha'][:9]} {c['subject']}{mark}")
            if len(r["commits"]) > COMMITS_SHOWN:
                out.append(f"- and {len(r['commits']) - COMMITS_SHOWN} more")
            out.append("")
    return "\n".join(out)


def gh(args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def keep_issue(repository, flagged, now):
    """Open, reopen, rewrite or close the one issue. Returns the API calls made."""
    found = json.loads(gh(["issue", "list", "-R", repository, "--state", "all", "--limit", "20",
                           "--search", f'"{TITLE}" in:title', "--json", "number,title,state"]))
    mine = sorted((i for i in found if i["title"] == TITLE), key=lambda i: (i["state"] != "OPEN", -i["number"]))
    num, state = (mine[0]["number"], mine[0]["state"]) if mine else (None, None)
    calls = 1
    if not flagged:
        if state == "OPEN":
            gh(["issue", "close", str(num), "-R", repository, "--comment",
                f"Every image goatcore builds is pinned to its newest attested build ({stamp(now)})."])
            calls += 1
        return calls
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(issue_body(flagged, now))
    body = f.name
    if num is None:
        gh(["issue", "create", "-R", repository, "--title", TITLE, "--body-file", body])
        return calls + 1
    if state != "OPEN":
        gh(["issue", "reopen", str(num), "-R", repository])
        calls += 1
    gh(["issue", "edit", str(num), "-R", repository, "--body-file", body])
    return calls + 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=REPO)
    ap.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", pins_rules.THIS_REPOSITORY))
    ap.add_argument("--fixture", type=Path, help="read runs, tags and attestations from this JSON file")
    ap.add_argument("--now", help="ISO time to judge ages at (default: now)")
    ap.add_argument("--summary", type=Path, help="append the Markdown table here (the job summary)")
    ap.add_argument("--issue", action="store_true", help="open, update or close the one tracking issue")
    a = ap.parse_args(argv)
    if a.issue and a.fixture:
        ap.error("--issue reads and writes this repository's issues; it does not run with --fixture")
    root = a.root.resolve()
    now = utc(a.now) if a.now else dt.datetime.now(dt.timezone.utc)
    pins = yaml.safe_load((root / PINS).read_text())
    source = Fixture(json.loads(a.fixture.read_text())) if a.fixture else GitHub(a.repository)
    try:
        results = evaluate(pins, source, Git(root), lambda wf: (root / wf).read_text(), now, a.repository)
        flagged = [r for r in results if r["state"] == "unpinned"]
        if a.issue:
            source.calls += keep_issue(a.repository, flagged, now)
    except (RuntimeError, ValueError) as e:
        print(f"check-built-vs-pinned: {e}")
        return 1
    text = summary(results, source)
    print(text)
    if a.summary:
        with open(a.summary, "a") as f:
            f.write(text)
    print(f"check-built-vs-pinned: {len(flagged)} flagged of {len(results)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
