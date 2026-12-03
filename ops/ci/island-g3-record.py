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

    island-g3-record.py           check the committed record is current (CI)
    island-g3-record.py --write   rewrite it
    island-g3-record.py --explain what holds each class back
"""
import json
import re
import shlex
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "docs/design/island-mode-write-inventory.md"
SCENARIOS = "ops/postgres/spock/tests/partition-harness/scenarios"
RECORD = "ops/ansible/files/island-write-class-g3.json"
WORKFLOW = ".github/workflows/partition-harness.yml"
CLASSES = ["1", "2", "3", "4", "5"]
# Design §9.2: the classes a path of a §8 rule is gated under.
X_CLASSES = {"X9": ["2"], "X3": ["4"], "X6": ["2", "3"], "X11": ["3"], "X13": []}
# The inventory sections whose tables list the write paths (§3 to §7).
PATH_SECTIONS = ("3.", "4.", "5.", "6.", "7.")


class Refused(Exception):
    pass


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
# one is given (its default is the same 15 seconds).
DELAY_IMAGE = "postgres-spock:harness"
DELAY_SECONDS = "15"
# The steps a delay step's job may run before it: each action exactly as the
# workflow pins it (commit, inputs and their values, condition), and these
# commands with no condition. A version bump edits this list on purpose. The
# build reads and writes no build cache, so the image is built from the commit.
BUILD_IF = "steps.img.outputs.pulled != 'true'"
PRE_USES = {
    "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1": ({}, None),
    "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0": ({"python-version": "3.12"}, None),
    "docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069": ({}, BUILD_IF),
    "docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc": (
        {"context": "ops/postgres/spock", "load": True, "tags": DELAY_IMAGE}, BUILD_IF),
}
PRE_RUNS = {
    "python3 -m pip install pyyaml==6.0.2",
    "python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true",
    "ops/postgres/spock/ci-image.sh load postgres-spock:harness",
}
PRE_USES_KEYS = {"name", "id", "if", "uses", "with"}
PRE_RUN_KEYS = {"name", "id", "run"}


def read_delay_names():
    """The scenarios the workflow's HARNESS_MODE: delay steps pass to run.sh.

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
        doc = yaml.safe_load((ROOT / WORKFLOW).read_text())
    except (OSError, yaml.YAMLError) as e:
        raise Refused(f"{WORKFLOW} cannot be read: {e}")
    names, found = set(), False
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
            names.update(args[1:])
    if not found:
        raise Refused(f"{WORKFLOW} has no HARNESS_MODE: delay step")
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


def read_tsv(name):
    names = set()
    for line in (ROOT / SCENARIOS / name).read_text().splitlines():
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
    def __init__(self, pending, failing, delay):
        self.pending, self.failing, self.delay = pending, failing, delay

    def unmeasured(self, pid, names, what):
        for n in names:
            if not (ROOT / SCENARIOS / f"{n}.sh").is_file():
                return f"{pid}: scenario {n} is not in scenarios/"
        bad = sorted(n for n in names if n in self.pending or n in self.failing)
        if bad:
            return f"{pid}: {what} does not pass ({', '.join(bad)})"
        return None


def compute():
    secs = sections((ROOT / INVENTORY).read_text())
    paths = read_paths(secs)
    verdicts = read_verdicts(secs)
    unknown = sorted(set(verdicts) - set(paths), key=lambda p: (p[0], int(p[1:])))
    if unknown:
        raise Refused(f"{INVENTORY} §11 gives a verdict for {', '.join(unknown)}, which §3 to §7 do not list")
    for pid, row in verdicts.items():
        said = plain(row["Class"])
        if said != paths[pid]:
            raise Refused(f"{INVENTORY}: §11 gives {pid} class {said}, §3 to §7 give {paths[pid]}")
    pending, failing = read_tsv("pending.tsv"), read_tsv("expected-failing.tsv")
    unpassed = pending | failing
    ctx = Context(pending, failing, read_delay_names())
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


def render(classes):
    """The committed record: only whether each class passed, so it changes when a class does."""
    return json.dumps({
        "about": "Gate G3 per write class (goatbuilder 1.0 gate row I4), written by ops/ci/island-g3-record.py "
                 "from the write inventory and the partition harness's pending and expected-failing lists. "
                 "A class not passed here cannot be listed in island_write_classes (GB-475). "
                 "ops/ci/island-g3-record.py --explain says what holds each class back.",
        "passed": {c: not b for c, b in classes.items()},
    }, indent=2, sort_keys=True) + "\n"


def main(argv):
    try:
        classes = compute()
        text = render(classes)
    except Refused as e:
        print(f"island-g3-record: {e}", file=sys.stderr)
        return 1
    target = ROOT / RECORD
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
        print(f"island-g3-record: {RECORD} is stale; run ops/ci/island-g3-record.py --write", file=sys.stderr)
        return 1
    passed = [c for c, ok in json.loads(text)["passed"].items() if ok]
    print(f"island-g3-record: {RECORD} is current; classes passed: {', '.join(passed) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
