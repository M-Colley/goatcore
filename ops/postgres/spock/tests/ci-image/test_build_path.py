#!/usr/bin/env python3
"""The 'build' job of .github/workflows/postgres-spock.yml takes ci-image.sh
ensure for a pull request that changes only conf/ or init/, and the source build
for any other change to the image's inputs. The 'reproducible' job, on a push
and on a pull request alike, builds nothing when the inputs are the published
image's, builds the overlay twice when only conf/ or init/ changed, and builds
from the sources twice for any other change. A run that publishes an image
built from the sources builds those sources twice and compares them in that run;
a push whose inputs are the published image's builds nothing from the sources
and retags the pinned digest. A push that changes only conf/ or init/ whose
source build does not finish builds the layered image (the published image with
those files copied over it) twice, and the build job publishes that image and
no source build. Where the Actions variable GOAT_PUBLISH is not 'true', a push
and a dispatch from main build as a pull request does and publish nothing.

ci-image.sh scope runs on a throwaway git repository for each kind of change (a
stand-in docker answers the one label read pin makes); the job's step conditions
are then evaluated with the scope it printed. No network, no daemon.

Usage: python3 ops/postgres/spock/tests/ci-image/test_build_path.py
"""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[5]
WORKFLOW = ROOT / ".github/workflows/postgres-spock.yml"
SCRIPT = ROOT / "ops/postgres/spock/ci-image.sh"
ENSURE = re.compile(r"^ops/postgres/spock/ci-image\.sh ensure \S+$")
SOURCE_BUILD = "docker/build-push-action@"


REFS = {"push": "refs/heads/main", "pull_request": "refs/pull/1/merge", "workflow_dispatch": "refs/heads/main"}


NAME = re.compile(r"\b[a-z_]+(?:\.[A-Za-z_]+)+\b")
PUBLISH = "true"  # the Actions variable GOAT_PUBLISH; main() also runs the job without it


def evaluate(cond, event, scope, path="source", src="success", layered="skipped", ref=None):
    """A step's `if:` as GitHub evaluates it, for the comparisons this job uses.
    path is what the reproducible job compared; src and layered the outcomes
    of its source and layered builds; ref the run's github.ref (a push runs on
    main, a pull request on its merge ref, a dispatch on the ref it names)."""
    if cond is None:
        return True
    values = {"github.event_name": event, "github.ref": ref or REFS[event], "steps.img.outputs.scope": scope,
              "needs.reproducible.outputs.path": path, "steps.src.outcome": src,
              "steps.layered.outcome": layered, "vars.GOAT_PUBLISH": PUBLISH}
    unknown = set(NAME.findall(cond)) - set(values)
    if unknown:
        raise AssertionError(f"the build job's condition {cond!r} reads {sorted(unknown)}, which this test does not model")
    expr = NAME.sub(lambda m: repr(values[m.group(0)]), cond)
    expr = re.sub(r"startsWith\(([^,()]+),\s*([^()]+)\)", r"(\1).startswith(\2)", expr)
    expr = expr.replace("&&", " and ").replace("||", " or ").replace("!(", " not (")
    return bool(eval(expr, {"__builtins__": {}}, {}))


def build_ran(event, scope, path, ref=None):
    """The build job's steps that run, given what reproducible compared."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    ran, layered = [], "skipped"
    for s in steps:
        if evaluate(s.get("if"), event, scope, path=path, layered=layered, ref=ref):
            ran.append(s)
            if s.get("id") == "layered":
                layered = "success"
    return ran


def paths(event, scope, path="source", ref=None):
    """Which of the two image paths the build job runs: ensure, source build."""
    ran = build_ran(event, scope, path, ref)
    ensure = any(ENSURE.match(str(s.get("run", "")).strip()) for s in ran)
    source = any(str(s.get("uses", "")).startswith(SOURCE_BUILD) and not (s.get("with") or {}).get("file") for s in ran)
    return ensure, source


def publishes_layered(event, scope, path, ref=None):
    """Whether the build job pushes the layered image, and with which marks."""
    ran = build_ran(event, scope, path, ref)
    push = [s for s in ran if str(s.get("uses", "")).startswith(SOURCE_BUILD) and (s.get("with") or {}).get("file")]
    if not push:
        return None
    marks = next(str(s.get("run", "")) for s in ran if s.get("id") == "layered")
    return push[0]["with"], marks


def retags(event, scope, ref=None):
    """Whether the build job retags the pinned digest instead of building."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    ran = [s for s in steps if evaluate(s.get("if"), event, scope, ref=ref)]
    return any("imagetools create" in str(s.get("run", "")) and "ci-image.txt" in str(s.get("run", "")) for s in ran)


def expr(flag, event, scope, ref=None):
    m = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", str(flag))
    return evaluate(m.group(1), event, scope, ref=ref) if m else str(flag) == "true"


def source_build_pushes(event, scope, ref=None):
    """Whether the source build that runs pushes its image."""
    ran = build_ran(event, scope, "source", ref)
    build = [s for s in ran if str(s.get("uses", "")).startswith(SOURCE_BUILD) and not (s.get("with") or {}).get("file")]
    return bool(build) and expr(build[0]["with"].get("push", False), event, scope, ref)


def reproducible_path(event, scope, src="success", ref=None):
    """What the reproducible job builds twice: none, overlay, source, or
    source then layered when the source build has outcome src."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["reproducible"]["steps"]
    build = next(s for s in steps if s.get("id") == "src")
    if not evaluate(build.get("if"), event, scope, ref=ref):
        return "none"
    overlay = expr((build.get("env") or {}).get("OVERLAY_ONLY", ""), event, scope, ref)
    got = "overlay" if overlay else "source"
    if src == "failure":
        if not expr(build.get("continue-on-error", False), event, scope, ref):
            return got + ", job fails"
        layered = next(s for s in steps if s.get("id") == "layered")
        if evaluate(layered.get("if"), event, scope, src=src, ref=ref):
            return got + " then layered"
    return got


def scope_after(change):
    """What ci-image.sh scope prints after `change` on a pinned image."""
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        spock = t / "repo/ops/postgres/spock"
        for d in ("conf", "init", "build", "tests"):
            (spock / d).mkdir(parents=True)
        shutil.copy(SCRIPT, spock / "ci-image.sh")
        (spock / "Dockerfile").write_text("FROM scratch\n")
        (spock / "conf/postgresql.conf").write_text("a\n")
        (spock / "init/01.sql").write_text("b\n")
        (spock / "build/packages").write_text("c\n")
        (spock / "ci-image.txt").write_text("")
        (t / "bin").mkdir()
        docker = t / "bin/docker"
        docker.write_text('#!/bin/sh\ncase "$1" in image) echo "$LABEL" ;; esac\n')
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)

        def git(*a):
            return subprocess.run(["git", "-C", str(t / "repo"), "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                                  check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "one")
        env = dict(os.environ, PATH=f"{t / 'bin'}:{os.environ['PATH']}", LABEL=git("rev-parse", "HEAD"))
        env.pop("GITHUB_OUTPUT", None)
        run = lambda *a: subprocess.run([str(spock / "ci-image.sh"), *a], check=True, capture_output=True, text=True, env=env).stdout
        run("pin", "ghcr.io/example/postgres-spock@sha256:" + "a" * 64)
        git("add", "-A")
        git("commit", "-qm", "pinned")
        change(spock)
        git("add", "-A")
        git("commit", "-qm", "change")
        out = run("scope").strip()
        assert out.startswith("scope="), out
        return out.split("=", 1)[1]


FAILS = []


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


def main():
    global PUBLISH
    conf = scope_after(lambda s: (s / "conf/postgresql.conf").write_text("a2\n"))
    init = scope_after(lambda s: (s / "init/02.sql").write_text("new\n"))
    dockerfile = scope_after(lambda s: (s / "Dockerfile").write_text("FROM scratch AS changed\n"))
    packages = scope_after(lambda s: (s / "build/packages").write_text("c2\n"))
    nothing = scope_after(lambda s: (s / "tests/note").write_text("x\n"))
    check(f"a conf/ change is scope overlay ({conf})", conf == "overlay")
    check(f"an init/ change is scope overlay ({init})", init == "overlay")
    check(f"a Dockerfile change is scope full ({dockerfile})", dockerfile == "full")
    check(f"a build/ change is scope full ({packages})", packages == "full")
    check(f"a change outside the inputs is scope published ({nothing})", nothing == "published")

    check("pull request, conf/ only: ensure, and no source build", paths("pull_request", conf) == (True, False))
    check("pull request, init/ only: ensure, and no source build", paths("pull_request", init) == (True, False))
    check("pull request, Dockerfile: the source build, and no ensure", paths("pull_request", dockerfile) == (False, True))
    check("pull request, build/: the source build, and no ensure", paths("pull_request", packages) == (False, True))
    check("pull request, inputs unchanged: neither", paths("pull_request", nothing) == (False, False))
    check("push, scope published: no source build, no ensure", paths("push", "published") == (False, False))
    check("push, scope published: the pinned digest is retagged", retags("push", "published"))
    for scope in ("overlay", "full"):
        check(f"push, scope {scope}: the source build, and no ensure", paths("push", scope) == (False, True))
        check(f"push, scope {scope}: nothing retagged", not retags("push", scope))
    for scope in ("published", "overlay", "full"):
        check(f"pull request, scope {scope}: nothing retagged", not retags("pull_request", scope))
    for event, scope, want in (
        ("push", "published", "none"), ("push", "overlay", "source"), ("push", "full", "source"),
        ("pull_request", "published", "none"), ("pull_request", "overlay", "overlay"), ("pull_request", "full", "source"),
    ):
        got = reproducible_path(event, scope)
        check(f"reproducible, {event}, scope {scope}: {want} ({got})", got == want)
    # A run that publishes a source build compares two source builds in that run.
    for scope in ("published", "overlay", "full"):
        if paths("push", scope)[1]:
            got = reproducible_path("push", scope)
            check(f"push, scope {scope}: publishes a source build, so reproducible builds the sources twice ({got})", got == "source")
    # The source build did not finish (an outside package source down).
    for event, scope, want in (
        ("push", "overlay", "source then layered"), ("push", "full", "source, job fails"),
        ("pull_request", "overlay", "overlay, job fails"), ("pull_request", "full", "source, job fails"),
    ):
        got = reproducible_path(event, scope, src="failure")
        check(f"reproducible, {event}, scope {scope}, source build fails: {want} ({got})", got == want)
    # The build job publishes what reproducible compared.
    check("push, scope overlay, reproducible compared layered: no source build",
          paths("push", "overlay", path="layered") == (False, False))
    lay = publishes_layered("push", "overlay", "layered")
    check("push, scope overlay, reproducible compared layered: the layered image is pushed", lay is not None)
    if lay:
        w, marks = lay
        check("the layered image is pushed for both architectures, under main's tags and a layered-sha- tag",
              "linux/arm64" in str(w.get("platforms")) and "steps.meta.outputs.tags" in str(w.get("tags"))
              and "steps.layered.outputs.tag" in str(w.get("tags")) and "layered-sha-" in marks)
        check("the layered image's labels say layered and name the base digest",
              "org.goat.postgres-spock.build=layered" in marks and "org.opencontainers.image.base.digest=" in marks
              and "steps.layered.outputs.labels" in str(w.get("labels")))
    for scope in ("published", "full"):
        check(f"push, scope {scope}: no layered image", publishes_layered("push", scope, "layered") is None)
    for scope in ("published", "overlay", "full"):
        check(f"pull request, scope {scope}: no layered image", publishes_layered("pull_request", scope, "layered") is None)
    check("push, scope overlay, reproducible compared the sources: no layered image",
          publishes_layered("push", "overlay", "source") is None)
    # A dispatch from a branch builds as a pull request does and publishes nothing; a
    # dispatch from main publishes as a push does (ADR 1334 decision 2).
    branch = "refs/heads/some-branch"
    for scope in ("published", "overlay", "full"):
        d = ("workflow_dispatch", scope)
        check(f"branch dispatch, scope {scope}: the paths of a pull request",
              paths(*d, ref=branch) == paths("pull_request", scope))
        check(f"branch dispatch, scope {scope}: reproducible as for a pull request",
              reproducible_path(*d, ref=branch) == reproducible_path("pull_request", scope))
        check(f"branch dispatch, scope {scope}: nothing retagged", not retags(*d, ref=branch))
        check(f"branch dispatch, scope {scope}: no source build pushed", not source_build_pushes(*d, ref=branch))
        check(f"branch dispatch, scope {scope}: no layered image",
              publishes_layered(*d, "layered", ref=branch) is None)
        check(f"dispatch from main, scope {scope}: the paths of a push",
              paths(*d, ref="refs/heads/main") == paths("push", scope))
    check("push, scope full: the source build pushes", source_build_pushes("push", "full"))
    check("pull request, scope full: the source build pushes nothing", not source_build_pushes("pull_request", "full"))
    # Without GOAT_PUBLISH (a copy of the repository that does not publish) a push
    # or a dispatch from main builds as a pull request does and publishes nothing.
    PUBLISH = ""
    for event in ("push", "workflow_dispatch"):
        for scope in ("published", "overlay", "full"):
            name = f"GOAT_PUBLISH unset, {event} on main, scope {scope}"
            check(f"{name}: the paths of a pull request", paths(event, scope) == paths("pull_request", scope))
            check(f"{name}: reproducible as for a pull request",
                  reproducible_path(event, scope) == reproducible_path("pull_request", scope))
            check(f"{name}: nothing retagged", not retags(event, scope))
            check(f"{name}: no source build pushed", not source_build_pushes(event, scope))
            check(f"{name}: no layered image", publishes_layered(event, scope, "layered") is None)
    PUBLISH = "true"
    if FAILS:
        print(f"{len(FAILS)} failed")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
