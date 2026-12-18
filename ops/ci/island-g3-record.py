#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Gate G3, per write class, as a record the deploy guards read.

A write class (docs/design/island-mode-multi-writer.md §3, §9) may be listed in
`island_write_classes` only when its gate G3 has passed (goatbuilder 1.0 gate
row I4). This script computes, for each class 1 to 5, whether it has, from
three files this repository holds:

- docs/design/island-mode-write-inventory.md: every write path of §3 to §7 with
  its class, and §11, the verdict of each path (gate row I6);
- the partition harness's scenarios/pending.tsv (scenarios not written yet) and
  scenarios/expected-failing.tsv (scenarios that fail today), and the scenario
  files beside them;
- .github/workflows/partition-harness.yml, whose HARNESS_MODE: delay step lists
  the scenarios CI runs inside the replication delay.

A class passes when every one of its paths has a measured verdict in §11 and
no scenario of the class is pending or failing. A path's verdict is measured
when its scenario is built and passes across a cut and inside the replication
delay (the same scenario, on the workflow's delay step), and either it is
safe at every site, or it is one site only and its refusal at the second site
is measured by a named scenario (gate row I4, reading (b)). Every scenario a §11 cell names must exist and be neither pending
nor failing. A pending or failing scenario whose name gives no class holds
every class.

A path of class X<n> (inventory §8) counts for the classes design §9.2 gates it
under: X9 for 2, X3 for 4, X6 for 2 and 3, X11 for 3, X13 for none. Any other
X path counts for every class, so no class passes over a path whose rule is
not placed.

The record is written to ops/ansible/files/island-write-class-g3.json, where
tasks/assert-admin-write-host.yml and `goatbuilder join-node` read it (GB-475).
It names the commit on main the counted attestations ran at (`measured_at`, or
null when none counts), and its classes are computed from the files at that
commit: a later change to a path that decides a run leaves the record true.
The deploy guards open a class only where the paths that decide a run are the
same as at `measured_at` (docs/design/island-mode-multi-writer.md §9.2).

    island-g3-record.py           check the committed record is current,
                                  counting attestations unchecked
    island-g3-record.py --verify  the check CI runs: each attestation read
                                  from the Actions API; needs GITHUB_TOKEN
                                  and GITHUB_REPOSITORY, refuses without
    island-g3-record.py --write   rewrite it (with --verify, and GITHUB_TOKEN and
                                  GITHUB_REPOSITORY set, as CI checks it)
    island-g3-record.py --explain what holds each class back
"""
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "docs/design/island-mode-write-inventory.md"
SCENARIOS = "ops/postgres/spock/tests/partition-harness/scenarios"
RECORD = "ops/ansible/files/island-write-class-g3.json"
WORKFLOW = ".github/workflows/partition-harness.yml"
# Each delay run that counts: committed beside the record, checked by --verify.
ATTESTATIONS = "ops/ansible/files/island-write-class-g3-attestations.json"
RECORD_SCRIPT = "ops/ci/island-g3-record.py"
ATTEST_KEYS = {"workflow", "job", "job_id", "run_id", "head_sha", "conclusion", "names"}
UNVERIFIED = 0
# The commits of the attestations that counted in the last compute().
COUNTED = set()
CLASSES = ["1", "2", "3", "4", "5"]
# Design §9.2: the classes a path of a §8 rule is gated under.
X_CLASSES = {"X9": ["2"], "X3": ["4"], "X6": ["2", "3"], "X11": ["3"], "X13": []}
# The inventory sections whose tables list the write paths (§3 to §7).
PATH_SECTIONS = ("3.", "4.", "5.", "6.", "7.")


class StrictLoader(yaml.SafeLoader):
    """A safe YAML loader that refuses a key repeated in one mapping (YAML
    keeps the last) and a merge key (it brings in keys the mapping does not
    show), so the workflow is read as GitHub and a reader see it."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                raise yaml.constructor.ConstructorError(None, None, "a merge key (<<)", key_node.start_mark)
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"the key {key!r} twice", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
                             lambda loader, node: loader.construct_mapping(node))


class Refused(Exception):
    pass


class Files:
    """The files the classes are computed from: the checkout's when `rev` is
    None, else those commit `rev` holds (read with git, no checkout)."""

    def __init__(self, rev=None):
        self.rev = rev

    def read(self, path):
        if self.rev is None:
            return (ROOT / path).read_text()
        r = git("show", f"{self.rev}:{path}")
        if r.returncode != 0:
            raise FileNotFoundError(f"{path} at {self.rev}: {r.stderr.strip()}")
        return r.stdout

    def is_file(self, path):
        if self.rev is None:
            return (ROOT / path).is_file()
        r = git("cat-file", "-t", f"{self.rev}:{path}")
        return r.returncode == 0 and r.stdout.strip() == "blob"

    def base(self):
        """The commit attestations are compared with."""
        return self.rev or "HEAD"


def cells(line):
    """A markdown table row's cells; an escaped pipe (backslash, pipe) stays in its cell."""
    inner = line.strip()[1:]
    inner = inner[:-1] if inner.endswith("|") and not inner.endswith("\\|") else inner
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", inner)]


def plain(text):
    return text.replace("*", "").strip()


def sections(text):
    out = {}
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        title, _, body = part.partition("\n")
        out[title.strip()] = body
    return out


def tables(body):
    """Each markdown table in body that has a '#' column: (header, rows)."""
    found, lines = [], body.split("\n")
    for i, line in enumerate(lines):
        if not line.startswith("| # |"):
            continue
        header = cells(line)
        rows = []
        for row in lines[i + 2:]:
            if not row.startswith("|"):
                break
            rows.append(cells(row))
        found.append((header, rows))
    return found


def class_of(value):
    v = plain(value)
    if v in CLASSES or v == "L" or re.fullmatch(r"X\d+", v):
        return v
    return None


def read_paths(secs):
    """{path id: class} over §3 to §7, and the §1 total they must add up to."""
    paths = {}
    for title, body in secs.items():
        if not title.startswith(PATH_SECTIONS):
            continue
        for header, rows in tables(body):
            if "Class" not in header:
                raise Refused(f"{INVENTORY} §{title.split()[0]} has a path table with no Class column")
            col = header.index("Class")
            for r in rows:
                pid = r[0]
                if pid == "\u2014" and col < len(r) and r[col] == "\u2014":
                    continue  # a script that only reads (§7): no write path
                if not re.fullmatch(r"[A-Z]\d+", pid):
                    raise Refused(f"{INVENTORY} §{title.split()[0]}: a row's # is {pid!r}, not a path id")
                cls = class_of(r[col]) if col < len(r) else None
                if cls is None:
                    raise Refused(f"{INVENTORY}: path {pid} has class {r[col] if col < len(r) else ''!r}, not 1-5, L or X<n>")
                if pid in paths:
                    raise Refused(f"{INVENTORY}: path {pid} is listed twice")
                paths[pid] = cls
    total = None
    for line in secs.get("1. How to read the tables", "").split("\n"):
        c = cells(line) if line.startswith("|") else []
        if c and plain(c[0]) == "All":
            total = int(plain(c[-1]))
    if total is None:
        raise Refused(f"{INVENTORY} §1 has no 'All' row in its count table")
    if total != len(paths):
        raise Refused(f"{INVENTORY}: §3 to §7 list {len(paths)} paths, §1 counts {total}")
    return paths


def read_verdicts(secs):
    body = next((b for t, b in secs.items() if t.startswith("11.")), None)
    if body is None:
        raise Refused(f"{INVENTORY} has no §11 (verdicts)")
    found = tables(body)
    want = ["#", "Class", "Verdict (designed)", "Across a cut", "Inside the delay", "Refused at the second site"]
    if len(found) != 1 or found[0][0] != want:
        raise Refused(f"{INVENTORY} §11's table is not the one this script reads (columns {want})")
    verdicts = {}
    for r in found[0][1]:
        if r[0] in verdicts:
            raise Refused(f"{INVENTORY} §11: path {r[0]} has two rows")
        verdicts[r[0]] = dict(zip(want, r))
    return verdicts


HARNESS_RUN = "ops/postgres/spock/tests/partition-harness/run.sh"
# What a delay step, and the job it is in, may hold: anything else (a shell,
# a working directory, an environment that runs code at shell start, a job
# dependency, matrix or container) could let the step pass without run.sh
# running each scenario inside the delay.
DELAY_STEP_KEYS = {"name", "id", "env", "run"}
DELAY_STEP_ENV = {"IMAGE", "HARNESS_MODE", "HARNESS_DELAY_SECONDS"}
DELAY_JOB_KEYS = {"name", "runs-on", "timeout-minutes", "permissions", "steps"}
WORKFLOW_KEYS = {"name", "on", True, "concurrency", "permissions", "jobs"}
# The delay step's environment: run.sh runs this image, with this delay when
# one is given (its default is the same 25 seconds).
DELAY_IMAGE = "postgres-spock:harness"
DELAY_SECONDS = "25"
# The steps a delay step's job may run before it: each action exactly as the
# workflow pins it (commit, inputs and their values, condition), and these
# commands with no condition. A version bump edits this list on purpose. The
# image step is ci-image.sh ensure: the published image, a build from the
# commit with no build cache, or the published image with the commit's conf/
# and init/ when that build does not finish (ops/postgres/spock/ci-image.sh).
PRE_USES = {
    "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1": ({}, None),
    "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0": ({"python-version": "3.12"}, None),
}
PRE_RUNS = {
    "python3 -I -m pip install pyyaml==6.0.2",
    "python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true",
    f"ops/postgres/spock/ci-image.sh ensure {DELAY_IMAGE}",
}
PRE_USES_KEYS = {"name", "id", "if", "uses", "with"}
PRE_RUN_KEYS = {"name", "id", "run"}


def read_delay_names(files):
    """The scenarios the workflow's HARNESS_MODE: delay steps pass to run.sh."""
    try:
        text = files.read(WORKFLOW)
    except OSError as e:
        raise Refused(f"{WORKFLOW} cannot be read: {e}")
    return set().union(*read_delay_steps(text).values())


def read_delay_steps(text):
    """{job id: the scenarios its HARNESS_MODE: delay steps pass to run.sh} in
    the workflow `text`.

    A delay step may hold only a name, an id, the harness's own environment
    (IMAGE, HARNESS_MODE, HARNESS_DELAY_SECONDS) and a run: that is exactly
    run.sh followed by scenario names (no other command, comment, assignment
    or redirection). Its job may hold only a name, runs-on, timeout-minutes,
    permissions and its steps, and the workflow no defaults or env. A step
    before it in its job may only prepare the harness: one of PRE_USES exactly
    (commit, inputs and their values, condition), or exactly one of PRE_RUNS,
    with no condition, env, shell or directory of its own. The step runs
    IMAGE DELAY_IMAGE, with HARNESS_DELAY_SECONDS DELAY_SECONDS or its default.
    Anything else is refused, so a name counted here is one the step passes to
    run.sh under the runner's default shell, as the commit holds it."""
    try:
        doc = yaml.load(text, Loader=StrictLoader)
    except yaml.YAMLError as e:
        raise Refused(f"{WORKFLOW} cannot be read: {e}")
    names, found = {}, False
    if not isinstance(doc, dict):
        raise Refused(f"{WORKFLOW} is not a workflow")
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict):
        raise Refused(f"{WORKFLOW} has no jobs mapping")
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            raise Refused(f"{WORKFLOW}: job {job_id} is not a mapping")
        steps = job.get("steps") or []
        if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
            raise Refused(f"{WORKFLOW}: job {job_id} has a step that is not a mapping")
        for i, step in enumerate(steps):
            env = step.get("env") or {}
            if not isinstance(env, dict) or str(env.get("HARNESS_MODE", "")) != "delay":
                continue
            found = True
            where = f"{WORKFLOW}: the HARNESS_MODE: delay step {step.get('name', '')!r} of job {job_id}"
            for n, pre in enumerate(steps[:i], 1):
                why = pre_step_refusal(pre)
                if why:
                    raise Refused(f"{where} follows step {n}, which {why}: a step before it only prepares "
                                  f"the harness, exactly as {Path(__file__).name} lists it (PRE_USES, PRE_RUNS)")
            extra = sorted(str(k) for k in set(step) - DELAY_STEP_KEYS) + sorted(set(env) - DELAY_STEP_ENV)
            extra += [f"job {k}" for k in sorted(str(k) for k in set(job) - DELAY_JOB_KEYS)]
            extra += [f"workflow {k}" for k in sorted(str(k) for k in set(doc) - WORKFLOW_KEYS)]
            if extra:
                raise Refused(f"{where} (or its job or workflow) holds {', '.join(extra)}: a delay step holds only "
                              f"{', '.join(sorted(DELAY_STEP_KEYS))}, env {', '.join(sorted(DELAY_STEP_ENV))}, "
                              f"in a job of only {', '.join(sorted(DELAY_JOB_KEYS))}")
            if str(env.get("IMAGE")) != DELAY_IMAGE or str(env.get("HARNESS_DELAY_SECONDS", DELAY_SECONDS)) != DELAY_SECONDS:
                raise Refused(f"{where} must run IMAGE {DELAY_IMAGE} with HARNESS_DELAY_SECONDS {DELAY_SECONDS} "
                              f"or its default")
            run = step.get("run")
            try:
                args = shlex.split(run, comments=False) if isinstance(run, str) else []
            except ValueError as e:
                raise Refused(f"{where} has a run: that is not one command: {e}")
            if not args or args[0] != HARNESS_RUN or "\n" in run.strip() \
                    or not all(re.fullmatch(r"[a-z0-9-]+", a) for a in args[1:]):
                raise Refused(f"{where} must run exactly {HARNESS_RUN} followed by scenario names")
            names.setdefault(job_id, set()).update(args[1:])
    if not found:
        raise Refused(f"{WORKFLOW} has no HARNESS_MODE: delay step")
    return names


def actions_api(what, token):
    """One authenticated Actions API read in this repository."""
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise OSError("GITHUB_REPOSITORY is not set")
    req = urllib.request.Request(f"{api}/repos/{repo}/actions/{what}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_job(job_id, token):
    """The Actions API's record of job `job_id`: the first call."""
    return actions_api(f"jobs/{int(job_id)}", token)


def fetch_run(run_id, token):
    """The Actions API's record of run `run_id`: the second call."""
    return actions_api(f"runs/{int(run_id)}", token)


def workflow_at(sha):
    """The harness workflow as commit `sha` holds it, fetched once if this
    checkout lacks it; empty when it cannot be read."""
    show = ["git", "-C", str(ROOT), "show", f"{sha}:{WORKFLOW}"]
    r = subprocess.run(show, capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.run(["git", "-C", str(ROOT), "fetch", "--quiet", "origin", sha],
                       capture_output=True, text=True)
        r = subprocess.run(show, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def attestation_names(a, verify, token, paths=(), base="HEAD"):
    """The names attestation `a` lets count: none unless it is well formed and,
    with verify, two Actions API reads (the job, then its run) agree that the
    job is the delay job of a push or dispatch of the harness workflow's path
    in this repository on main, at the attested commit and the job's own
    attempt, that attempt and the job concluded success with its delay steps
    successful; the commit is on main,
    the paths that decide a run are the same there as at `base` (the
    record's measured commit, else HEAD), and the delay
    step of that job at that commit runs each name."""
    if not isinstance(a, dict) or set(a) != ATTEST_KEYS or a["workflow"] != WORKFLOW \
            or a["conclusion"] != "success" or not re.fullmatch(r"[0-9a-f]{40}", str(a["head_sha"])) \
            or type(a["job_id"]) is not int or type(a["run_id"]) is not int \
            or not isinstance(a["names"], list) \
            or not all(isinstance(n, str) and re.fullmatch(r"[a-z0-9-]+", n) for n in a["names"]):
        return set()
    names = set(a["names"])
    if not verify:
        return names
    if not token:
        return set()
    try:
        job = fetch_job(a["job_id"], token)
        run = fetch_run(a["run_id"], token)
        text, others = workflow_at(a["head_sha"]), other_workflows_at(a["head_sha"])
        if not text or not on_main(a["head_sha"]) or not tree_equal(a["head_sha"], paths, base) \
                or links_at(a["head_sha"], paths):
            return set()
        steps = read_delay_steps(text)
        doc = yaml.load(text, Loader=StrictLoader)
        own = delay_job_identity(doc, a["job"], WORKFLOW)
        for path, other in others.items():
            if path == WORKFLOW:
                continue
            other_doc = yaml.load(other, Loader=StrictLoader)
            if not isinstance(other_doc, dict) or other_doc.get("name", path) == own["workflow"] \
                    or own["job"] in job_names(other_doc):
                return set()
    except Exception:  # an API, network, git or reading error verifies nothing
        return set()
    if not own or not isinstance(job, dict) or type(job.get("id")) is not int or job["id"] != a["job_id"] \
            or type(job.get("run_id")) is not int or job["run_id"] != a["run_id"] \
            or job.get("head_sha") != a["head_sha"] or job.get("head_branch") != "main" \
            or job.get("name") != own["job"] or job.get("workflow_name") != own["workflow"] \
            or job.get("status") != "completed" or job.get("conclusion") != "success":
        return set()
    repo = os.environ.get("GITHUB_REPOSITORY")
    head_repo = run.get("head_repository") if isinstance(run, dict) else None
    if not isinstance(run, dict) or type(run.get("id")) is not int or run["id"] != a["run_id"] \
            or run.get("event") not in ("push", "workflow_dispatch") or run.get("path") != WORKFLOW \
            or not repo or not isinstance(head_repo, dict) or head_repo.get("full_name") != repo \
            or run.get("head_branch") != "main" or run.get("head_sha") != a["head_sha"] \
            or type(run.get("run_attempt")) is not int or type(job.get("run_attempt")) is not int \
            or run["run_attempt"] != job["run_attempt"] or run.get("name") != job.get("workflow_name") \
            or run.get("conclusion") != "success":
        return set()
    ran = job.get("steps")
    if not isinstance(ran, list) or not all(isinstance(s, dict) for s in ran):
        return set()
    for step in own["delay_steps"]:
        mine = [s for s in ran if s.get("name") == step]
        if not mine or any(s.get("conclusion") != "success" for s in mine):
            return set()
    return names if names <= steps.get(a["job"], set()) else set()


def job_names(doc):
    """Every job's name as the Actions API gives it: its name:, else its id."""
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict):
        return []
    return [j.get("name", k) if isinstance(j, dict) else k for k, j in jobs.items()]


def delay_job_identity(doc, job_id, path):
    """The names the Actions API gives job `job_id` of the workflow `doc` at
    `path`, and its delay steps; empty when another job carries its name or a
    delay step has no name of its own."""
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    job = jobs.get(job_id) if isinstance(jobs, dict) else None
    if not isinstance(job, dict):
        return {}
    name = job.get("name", job_id)
    if job_names(doc).count(name) != 1:
        return {}
    delay = [s.get("name") for s in job.get("steps") or []
             if isinstance(s, dict) and isinstance(s.get("env"), dict) and str(s["env"].get("HARNESS_MODE", "")) == "delay"]
    if not delay or not all(isinstance(n, str) and n for n in delay):
        return {}
    return {"job": name, "workflow": doc.get("name", path), "delay_steps": delay}


def decisive_paths(text):
    """The paths whose content decides a harness run: the workflow's own
    pull_request paths filter and this script. An attested run is a manual
    run on main (or an earlier push run); either way this filter names what
    decided it."""
    try:
        doc = yaml.load(text, Loader=StrictLoader)
    except yaml.YAMLError as e:
        raise Refused(f"{WORKFLOW} cannot be read: {e}")
    on = doc.get(True, doc.get("on")) if isinstance(doc, dict) else None
    pr = on.get("pull_request") if isinstance(on, dict) else None
    paths = pr.get("paths") if isinstance(pr, dict) else None
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        raise Refused(f"{WORKFLOW} has no pull_request paths filter: it names what decides a delay run")
    return paths + [RECORD_SCRIPT]


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT)] + list(args), capture_output=True, text=True)


def on_main(sha):
    """Whether commit `sha` is on main (an ancestor of origin/main)."""
    return git("merge-base", "--is-ancestor", sha, "refs/remotes/origin/main").returncode == 0


def glob_re(pattern):
    """A workflow paths-filter pattern as a regex: **/ any directories or none,
    ** any path, * one name."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", pattern):
        out += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(part, re.escape(part))
    return re.compile(out)


def links_at(rev, paths):
    """Every symlink or gitlink (git mode 120000, 160000) at commit `rev` where
    the filter `paths` reads: a path the filter matches, or a directory a
    pattern names or lies under (a directory a filter like dir/** names whole
    is one of these). git compares a symlink by its target's name and a
    gitlink by a commit outside this tree, so what either stands for could
    change while the tree stays equal."""
    r = git("ls-tree", "-r", "-z", "--full-tree", rev)
    if r.returncode != 0:
        raise OSError(r.stderr)
    pats = [glob_re(p) for p in paths]
    above = set()
    for p in paths:
        parts = re.split(r"\*", p)[0].split("/")
        above |= {"/".join(parts[:i]) for i in range(1, len(parts))}
    found = []
    for entry in r.stdout.split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        if meta.split()[0] in ("120000", "160000") and (
                path in above or any(q.fullmatch(path) for q in pats)):
            found.append(path)
    return found


def tree_equal(sha, paths, base="HEAD"):
    """Whether every path in `paths` (workflow filter globs) is the same at
    `sha` as at `base`."""
    return git("diff", "--quiet", sha, base, "--", *[f":(glob){p}" for p in paths]).returncode == 0


def other_workflows_at(sha):
    """{path: text} of every workflow file at commit `sha`."""
    r = git("ls-tree", "--name-only", sha, "--", ".github/workflows/")
    if r.returncode != 0:
        raise OSError(r.stderr)
    out = {}
    for path in r.stdout.split():
        if path.endswith((".yml", ".yaml")):
            s = git("show", f"{sha}:{path}")
            if s.returncode != 0:
                raise OSError(s.stderr)
            out[path] = s.stdout
    return out


def attested_names(verify, token, files=None):
    """Every name a committed attestation lets count (see attestation_names),
    each compared with the files `files` reads; the commits of those that
    count go to COUNTED."""
    global UNVERIFIED
    files = files or Files()
    try:
        doc = json.loads((ROOT / ATTESTATIONS).read_text())
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        raise Refused(f"{ATTESTATIONS} cannot be read: {e}")
    entries = doc.get("attestations") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise Refused(f"{ATTESTATIONS} has no attestations list")
    paths = decisive_paths(files.read(WORKFLOW)) if verify and entries else []
    if paths:
        try:
            linked = links_at(files.base(), paths)
        except OSError as e:
            raise Refused(f"the tree at {files.base()} cannot be listed: {e}")
        if linked:
            raise Refused(f"{', '.join(linked)} is a symlink or gitlink where {WORKFLOW}'s filter reads: a delay run "
                          f"is attested only for files that are their own content")
    names = set()
    for a in entries:
        counted = attestation_names(a, verify, token, paths, files.base())
        if counted:
            COUNTED.add(a["head_sha"])
        names |= counted
    if not verify:
        UNVERIFIED = len(entries)
    return names


def pre_step_refusal(step):
    """Why `step`, before a delay step in its job, could change what it runs;
    None when it is one of PRE_USES or PRE_RUNS exactly."""
    if not isinstance(step, dict):
        return "is not a step"
    if "uses" in step:
        extra = sorted(str(k) for k in set(step) - PRE_USES_KEYS)
        if extra:
            return f"holds {', '.join(extra)}"
        want = PRE_USES.get(str(step["uses"]))
        if want is None:
            return f"uses {step['uses']!r}"
        inputs, cond = want
        if (step.get("with") or {}) != inputs:
            return f"gives {step['uses']} inputs other than {inputs}"
        if step.get("if") != cond:
            return f"has the condition {step.get('if')!r}, not {cond!r}"
        return None
    extra = sorted(str(k) for k in set(step) - PRE_RUN_KEYS)
    if extra:
        return f"holds {', '.join(extra)}"
    run = step.get("run")
    if not isinstance(run, str) or run.strip() not in PRE_RUNS:
        return f"runs {run!r}"
    return None


def read_tsv(files, name):
    names = set()
    for line in files.read(f"{SCENARIOS}/{name}").splitlines():
        if line.strip() and not line.startswith("#"):
            names.add(line.split("\t", 1)[0].strip())
    return names


def scenario_classes(name):
    m = re.match(r"[a-z]+-c([1-5])-", name)
    if m:
        return [m.group(1)]
    m = re.match(r"[a-z]+-x(\d+)-", name)
    if m:
        return X_CLASSES.get("X" + m.group(1), CLASSES)
    return CLASSES  # a name that gives no class holds every class


def gated(cls):
    if cls in CLASSES:
        return [cls]
    if cls == "L":
        return []
    return X_CLASSES.get(cls, CLASSES)


def backticked(text):
    return re.findall(r"`([a-z0-9-]+)`", text)


def path_blocker(pid, row, ctx):
    """None when the path's verdict is measured, else why not."""
    if row is None:
        return f"{pid}: no verdict in inventory §11"
    cut, delay, refused = row["Across a cut"], row["Inside the delay"], row["Refused at the second site"]
    m = re.fullmatch(r"`([a-z0-9-]+)`: built(?: \([^()]*\))?", plain(cut))
    if not m:
        return f"{pid}: its scenario across a cut is not built"
    scen = m.group(1)
    why = ctx.unmeasured(pid, [scen], "its scenario across a cut")
    if why:
        return why
    if plain(delay) != f"`{scen}` with `HARNESS_MODE=delay`: built, run in the partition harness job":
        return f"{pid}: not measured inside the replication delay"
    if scen not in ctx.delay:
        return f"{pid}: {scen} is not on the delay step of {WORKFLOW}"
    if scen not in ctx.attested:
        return f"{pid}: no verified delay run attests {scen} ({ATTESTATIONS})"
    verdict = plain(row["Verdict (designed)"])
    if re.fullmatch(r"every site(, [^?]+)?", verdict):
        return None
    if re.fullmatch(r"one site only: [^?]+", verdict):
        return one_site_only(pid, refused, ctx)
    return f"{pid}: verdict {verdict!r} is neither every site nor one site only"


def one_site_only(pid, refused, ctx):
    """Gate row I4, reading (b): a one-site-only path counts once its refusal
    at the second site is measured, by named scenarios that exist and pass
    (gate row I6's own definition of a verdict)."""
    m = re.fullmatch(r"built: (`[a-z0-9-]+`(?:, `[a-z0-9-]+`)*)(?: \([^()]*\))?", plain(refused))
    if not m:
        return f"{pid}: its refusal at the second site is not built: `<scenario>`"
    return ctx.unmeasured(pid, backticked(m.group(1)), "its refusal at the second site")


class Context:
    def __init__(self, pending, failing, delay, attested, files=None):
        self.pending, self.failing, self.delay, self.attested = pending, failing, delay, attested
        self.files = files or Files()

    def unmeasured(self, pid, names, what):
        for n in names:
            if not self.files.is_file(f"{SCENARIOS}/{n}.sh"):
                return f"{pid}: scenario {n} is not in scenarios/"
        bad = sorted(n for n in names if n in self.pending or n in self.failing)
        if bad:
            return f"{pid}: {what} does not pass ({', '.join(bad)})"
        return None


def compute(verify=False, token=None, at=None):
    """{class: what holds it back} from the files at commit `at`, or the
    checkout's when `at` is None; attestations are compared with `at` (else
    HEAD), and the commits of those that count left in COUNTED."""
    global UNVERIFIED
    UNVERIFIED = 0
    COUNTED.clear()
    files = Files(at)
    try:
        secs = sections(files.read(INVENTORY))
    except OSError as e:
        raise Refused(f"{INVENTORY} cannot be read: {e}")
    paths = read_paths(secs)
    verdicts = read_verdicts(secs)
    unknown = sorted(set(verdicts) - set(paths), key=lambda p: (p[0], int(p[1:])))
    if unknown:
        raise Refused(f"{INVENTORY} §11 gives a verdict for {', '.join(unknown)}, which §3 to §7 do not list")
    for pid, row in verdicts.items():
        said = plain(row["Class"])
        if said != paths[pid]:
            raise Refused(f"{INVENTORY}: §11 gives {pid} class {said}, §3 to §7 give {paths[pid]}")
    try:
        pending, failing = read_tsv(files, "pending.tsv"), read_tsv(files, "expected-failing.tsv")
    except OSError as e:
        raise Refused(f"the partition harness's lists cannot be read: {e}")
    unpassed = pending | failing
    ctx = Context(pending, failing, read_delay_names(files), attested_names(verify, token, files), files)
    classes = {}
    for c in CLASSES:
        blocking = []
        for pid in sorted(paths, key=lambda p: (p[0], int(p[1:]))):
            if c in gated(paths[pid]):
                why = path_blocker(pid, verdicts.get(pid), ctx)
                if why:
                    blocking.append(why)
        for name in sorted(unpassed):
            if c in scenario_classes(name):
                blocking.append(f"scenario {name}: {'pending' if name in pending else 'expected-failing'}")
        classes[c] = blocking
    return classes


def render(classes, measured_at=None):
    """The committed record: whether each class passed, and the commit on main
    the counted attestations ran at, so it changes when either does."""
    return json.dumps({
        "about": "Gate G3 per write class (goatbuilder 1.0 gate row I4), written by ops/ci/island-g3-record.py "
                 "from the write inventory and the partition harness's pending and expected-failing lists "
                 "at measured_at, the commit on main the counted delay runs ran at (null: none counts). "
                 "A class not passed here, or deployed from a checkout whose deciding files differ from "
                 "those at measured_at, cannot be listed in island_write_classes (GB-475). "
                 "ops/ci/island-g3-record.py --explain says what holds each class back.",
        "measured_at": measured_at,
        "passed": {c: not b for c, b in classes.items()},
    }, indent=2, sort_keys=True) + "\n"


def committed_measured_at():
    """The committed record's measured_at: None when the record is absent or
    names none; Refused when it names anything but a commit on main that this
    checkout holds."""
    try:
        doc = json.loads((ROOT / RECORD).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Refused(f"{RECORD} cannot be read: {e}")
    m = doc.get("measured_at") if isinstance(doc, dict) else None
    if m is None:
        return None
    return measured_commit(m, f"{RECORD}'s measured_at")


def measured_commit(m, what):
    """`m`, once it is a full commit id this checkout holds on main; else Refused."""
    if not isinstance(m, str) or not re.fullmatch(r"[0-9a-f]{40}", m):
        raise Refused(f"{what} is {m!r}, not a 40-character commit id")
    if git("cat-file", "-e", f"{m}^{{commit}}").returncode != 0:
        raise Refused(f"{what}, {m}, is not a commit in this checkout's history")
    if not on_main(m):
        raise Refused(f"{what}, {m}, is not on main (an ancestor of refs/remotes/origin/main)")
    return m


def write_base():
    """The one commit the well-formed attestations name, else None. Refused
    when they name several: one record states one run's commit."""
    try:
        doc = json.loads((ROOT / ATTESTATIONS).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Refused(f"{ATTESTATIONS} cannot be read: {e}")
    entries = doc.get("attestations") if isinstance(doc, dict) else None
    shas = sorted({a["head_sha"] for a in entries or [] if attestation_names(a, False, None)})
    if len(shas) > 1:
        raise Refused(f"{ATTESTATIONS} attests runs at {', '.join(shas)}: a record states what one run measured, "
                      "at one commit; keep the attestations of one run")
    return shas[0] if shas else None


def measured(verify, token, at):
    """(classes, measured_at) computed at `at`: measured_at is the one commit
    the counted attestations ran at, or None. Unverified, no attestation is
    known to count, so measured_at stays `at`."""
    classes = compute(verify, token, at)
    if not verify:
        return classes, at
    if len(COUNTED) > 1:
        raise Refused(f"attestations at {', '.join(sorted(COUNTED))} count: a record states what one run "
                      f"measured, at one commit; keep the attestations of one run in {ATTESTATIONS}")
    return classes, next(iter(COUNTED), None)


def main(argv):
    verify = "--verify" in argv
    if verify and not (os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY")):
        # Without a token and a repository no attestation can be checked, and --verify would
        # answer for a record with every attestation absent, which is not
        # CI's answer. Run with GITHUB_TOKEN and GITHUB_REPOSITORY, as CI
        # does, or without --verify for the unverified count.
        print("island-g3-record: --verify needs GITHUB_TOKEN and GITHUB_REPOSITORY: without them no "
              "attestation is checked and the answer is not CI's; set both, or run without --verify "
              "for the unverified count", file=sys.stderr)
        return 2
    token = os.environ.get("GITHUB_TOKEN")
    try:
        if "--write" in argv:
            # Verified, the record is computed at the attested commit;
            # unverified, at the commit the record already names.
            at = write_base()
            at = measured_commit(at, "the attested commit") if verify and at else committed_measured_at()
            classes, at_ = measured(verify, token, at)
            if at_ is None and at is not None:
                # Nothing counts at the attested commit: the record names
                # none, and is computed as its check computes it, here.
                classes, at_ = measured(verify, token, None)
        else:
            # The check: the classes at the record's own commit, so a change
            # since to a path that decides a run leaves it true.
            classes, at_ = measured(verify, token, committed_measured_at())
        text = render(classes, at_)
    except Refused as e:
        print(f"island-g3-record: {e}", file=sys.stderr)
        return 1
    target = ROOT / RECORD
    if UNVERIFIED:
        print(f"island-g3-record: unverified: {UNVERIFIED} attestation(s) not checked against the Actions API; "
              f"CI checks each with --verify")
    if "--explain" in argv:
        for c, blocking in classes.items():
            print(f"class {c}: " + ("passed" if not blocking else f"not passed, {len(blocking)} items"))
            for b in blocking:
                print(f"  {b}")
        return 0
    if "--write" in argv:
        target.write_text(text)
        print(f"island-g3-record: wrote {RECORD}")
        return 0
    if not target.exists() or target.read_text() != text:
        print(f"island-g3-record: {RECORD} is stale; run GITHUB_TOKEN=$(gh auth token) GITHUB_REPOSITORY=<owner>/<repo> "
              "ops/ci/island-g3-record.py --verify --write (CI checks with --verify)", file=sys.stderr)
        return 1
    passed = [c for c, ok in json.loads(text)["passed"].items() if ok]
    print(f"island-g3-record: {RECORD} is current; classes passed: {', '.join(passed) or 'none'}"
          + (f", measured at {at_}" if at_ else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
