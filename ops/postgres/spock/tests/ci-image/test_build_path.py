#!/usr/bin/env python3
"""The 'build' job of .github/workflows/postgres-spock.yml takes ci-image.sh
ensure for a pull request that changes only conf/ or init/, and the source build
for any other change to the image's inputs. The 'reproducible' job, on a push
and on a pull request alike, builds nothing when the inputs are the published
image's, builds the overlay twice when only conf/ or init/ changed, and builds
from the sources twice for any other change. A run that publishes an image
built from the sources builds those sources twice and compares them in that run;
a push whose inputs are the published image's builds nothing from the sources
and retags the pinned digest.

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


def evaluate(cond, event, scope):
    """A step's `if:` as GitHub evaluates it, for the comparisons this job uses."""
    if cond is None:
        return True
    values = {"github.event_name": event, "steps.img.outputs.scope": scope}
    unknown = set(re.findall(r"\b[a-z_]+(?:\.[a-z_]+)+\b", cond)) - set(values)
    if unknown:
        raise AssertionError(f"the build job's condition {cond!r} reads {sorted(unknown)}, which this test does not model")
    expr = re.sub(r"\b[a-z_]+(?:\.[a-z_]+)+\b", lambda m: repr(values[m.group(0)]), cond)
    expr = expr.replace("&&", " and ").replace("||", " or ")
    return bool(eval(expr, {"__builtins__": {}}, {}))


def paths(event, scope):
    """Which of the two image paths the build job runs: ensure, source build."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    ran = [s for s in steps if evaluate(s.get("if"), event, scope)]
    ensure = any(ENSURE.match(str(s.get("run", "")).strip()) for s in ran)
    source = any(str(s.get("uses", "")).startswith(SOURCE_BUILD) for s in ran)
    return ensure, source


def retags(event, scope):
    """Whether the build job retags the pinned digest instead of building."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    ran = [s for s in steps if evaluate(s.get("if"), event, scope)]
    return any("imagetools create" in str(s.get("run", "")) and "ci-image.txt" in str(s.get("run", "")) for s in ran)


def reproducible_path(event, scope):
    """What the reproducible job builds twice: none, overlay or source."""
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["reproducible"]["steps"]
    build = next(s for s in steps if s.get("name") == "Build twice")
    if not evaluate(build.get("if"), event, scope):
        return "none"
    flag = str((build.get("env") or {}).get("OVERLAY_ONLY", ""))
    m = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", flag)
    overlay = evaluate(m.group(1), event, scope) if m else flag == "true"
    return "overlay" if overlay else "source"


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
    if FAILS:
        print(f"{len(FAILS)} failed")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
