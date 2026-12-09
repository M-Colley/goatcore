#!/usr/bin/env python3
"""Each pinned first-party image carries every commit a role says it needs.

A role that depends on a change in an image declares it beside its tasks, in
ops/ansible/roles/<role>/meta/image-needs.yml:

  - component: portal          # the ops/pins/fleet-pins.yaml row
    commit: <40-hex>           # the first commit that has the change
    needed_by: tasks/router-wait.yml
    what: one line saying what the role reads from the image

Each first-party row of fleet-pins.yaml (a row with an image_workflow) names
the commit its pinned image was built from, `source_commit`, a commit of the
row's `image_repository` (default USAREUR-AF/goatcore, this repository; a row
of an image another repository builds names that repository, ADR 1318
decision 7). This check refuses:

  - a need whose commit is not an ancestor of (or equal to) the row's
    source_commit: the pin predates what the role reads;
  - a first-party row that pins an image (`fleet` not null), or that a need
    names, without a source_commit (ADR 1318 decision 7);
  - a row built here whose image_workflow is not a file of its
    source_commit: the image was not built by the workflow the pin names;
  - a row whose image tag is sha-<short> when source_commit does not start
    with <short>: the tag names the commit the image was built from;
  - a source_commit or need commit that is not 40 hex characters, or that
    this repository does not have when it must (a need commit, and the
    source_commit of a row built here), a need on a component with no
    first-party row or on one built in another repository, and a needed_by
    file the role does not have;
  - an image_repository that is not <owner>/<name>, and a row naming another
    repository whose image_workflow is a file of this one.

CI checks the repository out with its full history (fetch-depth: 0), since
ancestry needs both commits.

    check-pin-source-commits.py
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
PINS = "ops/pins/fleet-pins.yaml"
ROLES = "ops/ansible/roles"
NEEDS = "meta/image-needs.yml"
NEED_KEYS = {"component", "commit", "needed_by", "what"}
HEX40 = re.compile(r"^[0-9a-f]{40}$")
SHA_TAG = re.compile(r":sha-([0-9a-f]{7,40})(?:@|$)")
OWNER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$")
THIS_REPOSITORY = "USAREUR-AF/goatcore"


class Git:
    def __init__(self, repo):
        self.repo = Path(repo)

    def _run(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True)

    def has(self, commit):
        return self._run("cat-file", "-e", f"{commit}^{{commit}}").returncode == 0

    def is_ancestor(self, a, b):
        return self._run("merge-base", "--is-ancestor", a, b).returncode == 0

    def show(self, ref, path):
        r = self._run("show", f"{ref}:{path}")
        return r.stdout if r.returncode == 0 else None


def load_needs(repo):
    needs = []
    for path in sorted((Path(repo) / ROLES).glob(f"*/{NEEDS}")):
        role = path.parent.parent.name
        where = path.relative_to(repo)
        entries = yaml.safe_load(path.read_text()) or []
        if not isinstance(entries, list):
            raise ValueError(f"{where}: a list of needs, each {sorted(NEED_KEYS)}")
        for i, e in enumerate(entries):
            if not isinstance(e, dict) or set(e) != NEED_KEYS:
                raise ValueError(f"{where}: entry {i + 1} has keys {sorted(e) if isinstance(e, dict) else e!r}; "
                                 f"want exactly {sorted(NEED_KEYS)}")
            needs.append(dict(e, role=role, commit=str(e["commit"])))
    return needs


def first_party(row):
    return isinstance(row, dict) and bool(row.get("image_workflow"))


def image_repository(row):
    return str(row.get("image_repository") or THIS_REPOSITORY)


def built_here(row):
    # GitHub owner and repository names are case-insensitive.
    return image_repository(row).lower() == THIS_REPOSITORY.lower()


def problems(pins, needs, git, role_has_file, repo_has_file=lambda path: False):
    rows = pins.get("components") or {}
    out = []

    def commit_problem(c, where, here=True):
        if not HEX40.match(c):
            return f"{where}: {c!r} is not a full commit (40 lower-case hex characters)"
        if here and not git.has(c):
            return f"{where}: commit {c[:12]} is not in this repository's history (CI checks out with fetch-depth: 0)"
        return None

    for name, row in rows.items():
        if not first_party(row):
            continue
        repository = image_repository(row)
        if not OWNER_NAME.match(repository):
            out.append(f"{PINS} {name}.image_repository: {repository!r} is not <owner>/<name>")
        elif not built_here(row) and repo_has_file(str(row["image_workflow"])):
            out.append(f"{PINS} {name}: image_workflow {row['image_workflow']} is a file of this repository, "
                       f"but image_repository names {repository}: a pin of an image built here leaves "
                       f"image_repository out")
        if not row.get("source_commit"):
            if row.get("fleet") is not None:
                out.append(f"{PINS} {name}: pins an image built by {row['image_workflow']}, so it names the commit "
                           f"that image was built from: add source_commit (the full commit of the build run)")
            continue
        src = str(row["source_commit"])
        tag = SHA_TAG.search(str(row.get("fleet") or ""))
        if tag and HEX40.match(src) and not src.startswith(tag.group(1)):
            out.append(f"{PINS} {name}: the pinned image's tag sha-{tag.group(1)} names commit {tag.group(1)}, "
                       f"but source_commit is {src[:12]}: name the commit the image was built from")
        p = commit_problem(src, f"{PINS} {name}.source_commit", here=built_here(row))
        if p:
            out.append(p)
        elif built_here(row) and git.show(src, str(row["image_workflow"])) is None:
            out.append(f"{PINS} {name}: image_workflow {row['image_workflow']} is not a file of source_commit "
                       f"{src[:12]}, so that commit's run of it did not build the pinned image")

    for n in needs:
        where = f"{ROLES}/{n['role']}/{NEEDS}"
        if not role_has_file(n["role"], n["needed_by"]):
            out.append(f"{where}: needed_by {n['needed_by']} is not a file of role {n['role']}")
        p = commit_problem(n["commit"], f"{where} ({n['needed_by']})")
        if p:
            out.append(p)
            continue
        row = rows.get(n["component"])
        if not first_party(row):
            out.append(f"{where}: component {n['component']!r} has no first-party row in {PINS}")
            continue
        if not built_here(row):
            out.append(f"{where}: component {n['component']!r} is built in {image_repository(row)}, whose "
                       f"history this repository does not have, so a need on it cannot be checked")
            continue
        src = str(row.get("source_commit") or "")
        if not src and row.get("fleet") is not None:
            continue  # refused above: a pinned image names its source_commit
        if not src:
            out.append(f"{PINS} {n['component']}: role {n['role']} needs commit {n['commit'][:12]} in this image "
                       f"({n['needed_by']}), so the row names its source_commit")
            continue
        if HEX40.match(src) and git.has(src) and not git.is_ancestor(n["commit"], src):
            out.append(f"{PINS} {n['component']} is pinned to an image built from {src[:12]}, which does not have "
                       f"{n['commit'][:12]}; role {n['role']} needs it ({n['needed_by']}: {n['what']}). "
                       f"Pin an image built from {n['commit'][:12]} or later")
    return out


def main(argv):
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    git = Git(REPO)
    pins = yaml.safe_load((REPO / PINS).read_text())
    try:
        needs = load_needs(REPO)
    except ValueError as e:
        print(f"check-pin-source-commits: {e}")
        return 1
    found = problems(pins, needs, git,
                     lambda role, path: (REPO / ROLES / role / path).is_file(),
                     lambda path: (REPO / path).is_file())
    for p in found:
        print(f"check-pin-source-commits: {p}")
    if found:
        return 1
    print(f"check-pin-source-commits: ok ({len(needs)} needs)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
