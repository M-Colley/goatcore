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
    repository whose image_workflow is a file of this one;
  - an `exempt` entry without both a reason and an owner, or on a row that
    needs none. A row with exempt may leave out source_commit; with
    --upstream-pins (an overlay's run, given goatcore's pins file), a row whose
    image_workflow is null while goatcore's row of that component names one
    must carry exempt.

An overlay runs this from the assembled goatcore tree against its own
checkout: --root <overlay checkout> --repository <owner>/<name>
--upstream-pins <goatcore>/ops/pins/fleet-pins.yaml.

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


def exempt_problem(row):
    e = row.get("exempt")
    if not isinstance(e, dict) or set(e) != {"reason", "owner"} \
            or not all(isinstance(e[k], str) and e[k].strip() for k in ("reason", "owner")):
        return "exempt names exactly a reason and an owner, both non-empty"
    return None


def problems(pins, needs, git, role_has_file, repo_has_file=lambda path: False,
             this_repository=THIS_REPOSITORY, upstream=None):
    rows = pins.get("components") or {}
    upstream_rows = (upstream or {}).get("components") or {}
    out = []

    def built_here(row):
        # GitHub owner and repository names are case-insensitive.
        return image_repository(row).lower() == this_repository.lower()

    for name, row in rows.items():
        if not isinstance(row, dict) or "exempt" not in row:
            continue
        p = exempt_problem(row)
        if p:
            out.append(f"{PINS} {name}: {p}")
            continue
        up = upstream_rows.get(name) if isinstance(upstream_rows.get(name), dict) else {}
        needs_it = (first_party(row) and row.get("fleet") is not None and not row.get("source_commit")) \
            or (not row.get("image_workflow") and up.get("image_workflow"))
        if not needs_it:
            out.append(f"{PINS} {name}: exempt on a row that needs none (it names its source_commit, pins no "
                       f"image, or is not built by goatcore): remove it")

    for name, row in rows.items():
        up = upstream_rows.get(name)
        if isinstance(row, dict) and not row.get("image_workflow") and isinstance(up, dict) \
                and up.get("image_workflow") and "exempt" not in row:
            out.append(f"{PINS} {name}: image_workflow is null here, but goatcore builds this component with "
                       f"{up['image_workflow']}: pin that build, or add exempt with a reason and an owner")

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
            if row.get("fleet") is not None and "exempt" not in row:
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
        if not src and row.get("fleet") is not None and "exempt" in row:
            out.append(f"{PINS} {n['component']}: role {n['role']} needs commit {n['commit'][:12]} in this image "
                       f"({n['needed_by']}), but the row is exempt and names no source_commit to check it against")
            continue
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
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=REPO,
                    help="checkout whose pins, roles and history are checked (default: this repository)")
    ap.add_argument("--repository", default=THIS_REPOSITORY,
                    help=f"<owner>/<name> of --root (default {THIS_REPOSITORY})")
    ap.add_argument("--upstream-pins", type=Path,
                    help="goatcore's ops/pins/fleet-pins.yaml, for an overlay's run")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    if not OWNER_NAME.match(a.repository):
        print(f"check-pin-source-commits: --repository {a.repository!r} is not <owner>/<name>")
        return 1
    if not (root / PINS).is_file():
        print(f"check-pin-source-commits: --root {root} has no {PINS}")
        return 1
    git = Git(root)
    pins = yaml.safe_load((root / PINS).read_text())
    upstream = yaml.safe_load(a.upstream_pins.read_text()) if a.upstream_pins else None
    try:
        needs = load_needs(root)
    except ValueError as e:
        print(f"check-pin-source-commits: {e}")
        return 1
    found = problems(pins, needs, git,
                     lambda role, path: (root / ROLES / role / path).is_file(),
                     lambda path: (root / path).is_file(),
                     this_repository=a.repository, upstream=upstream)
    for p in found:
        print(f"check-pin-source-commits: {p}")
    if found:
        return 1
    print(f"check-pin-source-commits: ok ({len(needs)} needs)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
