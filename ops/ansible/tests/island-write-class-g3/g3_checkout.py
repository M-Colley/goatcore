# SPDX-License-Identifier: Apache-2.0
"""A git checkout for the gate G3 readers' tests: ops/ansible laid out under a
repository top with a partition harness workflow, the G3 record measured at
its commit, and one of the changes a reader must refuse.

    ansible = measured_checkout(top, passed, change=None)

`passed` is the record's passed map (None: no record). `change` is None, or
one of CHANGES: a deciding file changed and committed, changed and not
committed, a new untracked deciding file, the same hidden by .git/info/exclude,
a committed change behind a replace ref (git replace) that makes the measured
commit read as the changed one, or a checkout whose workflow drops a
path from its filter while a file under that path changes (the readers
compare the paths of both filters). Returns the checkout's ops/ansible.
"""
import json
import shutil
import subprocess
from pathlib import Path

ANSIBLE = Path(__file__).resolve().parents[2]
SCRIPT = "files/island-write-class-g3-unchanged.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
       "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main"]
WORKFLOW = ".github/workflows/partition-harness.yml"
FILTER = ["ops/postgres/spock/**", "ops/goat-id-console/**", WORKFLOW]
CHANGES = ("committed", "uncommitted", "untracked", "untracked, excluded here",
           "behind a replace ref", "dropped from the filter")
# The file each change touches, which the refusal names.
CHANGED = {"committed": "ops/postgres/spock/a.sql", "uncommitted": "ops/postgres/spock/a.sql",
           "untracked": "ops/postgres/spock/new.sql",
           "untracked, excluded here": "ops/postgres/spock/new.sql",
           "behind a replace ref": "ops/postgres/spock/a.sql", "dropped from the filter": "ops/goat-id-console/main.go"}


def workflow(paths):
    return ("name: partition-harness\non:\n  pull_request:\n    paths:\n"
            + "".join(f"      - '{p}'\n" for p in paths) + "  workflow_dispatch:\n")


def git(top, *args):
    return subprocess.run(GIT + ["-C", str(top)] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()


def measured_checkout(top, passed, change=None, measured=True):
    top = Path(top)
    ansible = top / "ops/ansible"
    (ansible / "files").mkdir(parents=True, exist_ok=True)
    shutil.copy(ANSIBLE / SCRIPT, ansible / SCRIPT)
    for rel, text in ((WORKFLOW, workflow(FILTER)), ("ops/postgres/spock/a.sql", "select 1;\n"),
                      ("ops/goat-id-console/main.go", "package main\n"), ("README.md", "x\n")):
        (top / rel).parent.mkdir(parents=True, exist_ok=True)
        (top / rel).write_text(text)
    git(top, "init", "-q")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "measured")
    m = git(top, "rev-parse", "HEAD")
    if passed is not None:
        record = {"passed": passed}
        if measured:
            record["measured_at"] = m
        (ansible / "files/island-write-class-g3.json").write_text(json.dumps(record))
    # The record and what the test lays out after this are not deciding files.
    git(top, "add", "-A")
    git(top, "commit", "-q", "--allow-empty", "-m", "the record")
    if change == "committed":
        (top / CHANGED[change]).write_text("select 2;\n")
        git(top, "commit", "-q", "-am", change)
    elif change == "uncommitted":
        (top / CHANGED[change]).write_text("select 2;\n")
    elif change == "untracked":
        (top / CHANGED[change]).write_text("select 3;\n")
    elif change == "untracked, excluded here":
        (top / CHANGED[change]).write_text("select 3;\n")
        (top / ".git/info").mkdir(exist_ok=True)
        (top / ".git/info/exclude").write_text(CHANGED[change] + "\n")
    elif change == "behind a replace ref":
        (top / CHANGED[change]).write_text("select 2;\n")
        git(top, "commit", "-q", "-am", change)
        git(top, "replace", m, "HEAD")
    elif change == "dropped from the filter":
        (top / WORKFLOW).write_text(workflow([p for p in FILTER if p != "ops/goat-id-console/**"]))
        (top / CHANGED[change]).write_text("package main // changed\n")
        git(top, "commit", "-q", "-am", change)
    elif change is not None:
        raise ValueError(change)
    return ansible
