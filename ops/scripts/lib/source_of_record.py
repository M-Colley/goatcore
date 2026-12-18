#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The source of record of the tree a deploy runs from: one clone, or an
assembled tree (a goatcore checkout with an environment overlay copied over it).

An assembled tree carries a marker file, `.goat-assembled`, written by the
overlay's assemble step:

    goatcore_ref=<the goatcore commit in goatcore.ref, 40 hex>
    overlay_commit=<the overlay commit copied over it>[-dirty]
    goatstuff_ref=<the goatstuff commit in goatstuff.ref, 40 hex>   (optional)
    overlay_path=<the overlay checkout it was copied from>   (optional;
                                                               overlay_dir= also read)
    goatstuff_path=<the goatstuff checkout it was copied from> (optional)
    goatrodeo_ref=<the goatrodeo commit in goatrodeo.ref, 40 hex>   (optional)
    goatrodeo_path=<the goatrodeo checkout it was copied from> (optional)
    embargo=<id>/core.patch:<sha256>,<id>/stuff.patch:<sha256>,…  (optional)
    goatcore_main=<the commit in goatcore.ref, 40 hex>           (optional)
    goatcore_fixes=<name>:<commit>,<name>:<commit>,…              (optional)
    goatcore_compose_dir=<the git directory the merge was made in> (with goatcore_fixes)

With goatcore_fixes the goatcore checkout is a merge the assemble step made:
goatcore_ref is that merge commit, goatcore_main is the commit goatcore.ref
declares and its first parent, and its other parents are the goatcore_fixes
commits in that order. goatcore.ref then names goatcore_main, not goatcore_ref.
The merge is made again from those parents in goatcore_compose_dir and must give
the same tree, so it holds nothing that is in none of them.
A goatcore_fixes value that does not parse to commits is refused. goatcore_main
also says the assemble step applied no core.patch, so the overlay's core.patch
declarations are not required of such a tree; its stuff.patch declarations are.

Its source of record is the pair (goatcore commit, overlay commit). The tree is
current when its git HEAD is the goatcore commit goatcore.ref declares, every
overlay file in it is byte-for-byte the overlay commit's, no goatcore file under
ops/ was changed in it, and that overlay commit is not behind the overlay's main
in anything but docs/. Without the marker the tree is a clone, judged by
fresh-source.sh against its trunk remote as before.

With goatstuff_ref the assemble step layered goatstuff (at the commit the
overlay declares in goatstuff.ref) over goatcore before the overlay. The tree is
then current only if goatstuff.ref, when present, names that commit, and every
goatstuff file under ops/ the overlay does not replace is in the tree byte for
byte as that commit has it. Without goatstuff_ref nothing about goatstuff is
checked or recorded.

goatstuff is one of the public layers (PUBLIC_LAYERS), each optional and judged
the same way: goatstuff, then goatrodeo (goatrodeo_ref=, goatrodeo_path=,
goatrodeo.ref, $GOAT_GOATRODEO_DIR), layered in that order after goatcore and
before the patches and the overlay. A layer's files under ops/ the overlay does
not replace must be in the tree byte for byte as the layer's recorded commit has
them, and a layer named in the marker whose checkout is not known is refused
(GB-065) unless the run is offline. A marker without a layer's <name>_ref= line
checks and records nothing about that layer.

Pre-disclosure patches. An overlay may declare fixes that are not yet public as
patches, embargo/<id>/core.patch (applied to goatcore) and embargo/<id>/stuff.patch
(applied to goatstuff): either it carries the patch file, or it declares the
patch's sha256 in embargo/<id>/patches.sha256 ("<sha256>  core.patch" lines) and
its assemble step fetches the patch from where the overlay names it and writes
it into the tree at that path. The assemble step applies them, in id order,
each to its own repository's files and before the overlay, and records each in
the embargo= line with the sha256 of its bytes. The tree is then current only if
the marker lists exactly the patches the overlay commit declares, with those
digests, and every file the patches change is in the tree byte for byte as the
pinned commit plus the patches has it (a file a patch deletes is absent). Those
files are judged against that and nothing else; any other change to a goatcore
or goatstuff file is still refused. Without the embargo= line and with no
patches in the overlay commit, nothing about patches is checked or recorded.

Each patch is judged against its own repository. A path goatcore carries (at the
pinned commit plus its patches) is goatcore's in the tree, so a goatstuff patch
to that path is judged this way: where it leaves the same bytes as goatcore's
file, the tree is checked against those bytes; where the path is one each
repository carries for itself (repo_own: root documents, .github/, the crates
workspace manifest and lockfile, docs/RELEASE-CONTENTS.md, the CI manifest
allowlist and version exceptions under ops/ci/) or the goatstuff
patch deletes it, goatcore's file stays and the goatstuff change is not looked
for in the tree; any other difference is refused (GB-064, naming the path).

    source_of_record.py kind     --repo DIR   prints "assembled" or "clone"
    source_of_record.py check    --repo DIR [--offline] [--quiet]
        contract C3 for an assembled tree. Exit 0 (current or ahead), 1 (refused:
        GB-064 behind or not what the marker says, GB-065 cannot be judged),
        2 (usage). Prints the goatcore commit on stdout, the value the drivers
        pin in GOAT_FRESH_SOURCE_TRUNK. With GOAT_FRESH_SOURCE_TRUNK set it
        fetches nothing and re-checks the tree against the pinned commit.
    source_of_record.py patched-paths --repo DIR
        the goatcore paths the recorded pre-disclosure patches change, one per line,
        each only when the tree holds it as goatcore_ref plus those patches (a
        path a patch deletes, only when absent). Prints nothing for a clone, a
        marker without embargo=, or a recorded patch missing from the tree or
        differing from its digest. Exit 0; ansible-preflight reads it.
    source_of_record.py describe --repo DIR
        one JSON object for the deploy ledger row's `source_tree`:
        clone      {"commit": <HEAD>}
        assembled  {"goatcore": <commit>, "goatcore_ref": <goatcore.ref>,
                    "overlay": <commit>, "goatcore_export_of": <commit>?,
                    "goatstuff": <commit>?, "goatstuff_ref": <goatstuff.ref>?,
                    "goatrodeo": <commit>?, "goatrodeo_ref": <goatrodeo.ref>?,
                    "embargo": [<id>, …]?}

Overlay checkout: the marker's overlay_path (or overlay_dir), else
$GOAT_OVERLAY_DIR. Overlay trunk remote: $GOAT_OVERLAY_TRUNK_REMOTE, else
$GOAT_OVERLAY_REMOTE, else `origin`. goatstuff checkout: the marker's
goatstuff_path, else $GOAT_GOATSTUFF_DIR; goatrodeo checkout: goatrodeo_path,
else $GOAT_GOATRODEO_DIR. Standard library only.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

MARKER = ".goat-assembled"
# What the overlay's assemble step does not copy (it is not part of the tree).
# .github/dependabot.yml configures the overlay repository's own Dependabot;
# the tree keeps goatcore's.
NOT_COPIED = {"assemble.sh", "README.md", ".github/dependabot.yml"}
# Overlay paths that change no deploy: an overlay commit touching only these does
# not make an assembled tree stale.
NOT_DEPLOYED = [":(exclude)docs", ":(exclude)README.md", ":(exclude)assemble.sh",
                ":(exclude).github/dependabot.yml"]
# Where a goatcore file edited inside the assembled tree changes a deploy.
CORE_DEPLOYED = ["ops", "goatcore.ref"]
# Files a stand-up phase writes into the tree it runs from. A resume after that
# phase reads them back, so they are not hand edits: standup phase 4 generates and
# signs a site's name-fallback snapshot (ops/dns/generate-mesh-hosts.py, then
# name-snapshot-sign) next to its mesh-hosts file. They are named, not refused,
# and are committed to the overlay with the site.
STANDUP_OUTPUTS = [re.compile(r"ops/dns/[^/]+/name-snapshot\.json(\.sig)?")]


def standup_outputs(paths, repo=None):
    """Split paths into (written by a stand-up phase, everything else). A file is
    the stand-up's own when it is the name snapshot, or when its bytes are the
    bytes a stand-up step recorded writing (standup_written.py: phase 8's mesh
    addresses, the regenerated mesh zone). A hand edit after that changes the
    hash, so it is still refused."""
    own = [p for p in paths if any(r.fullmatch(p) for r in STANDUP_OUTPUTS)]
    if repo is not None:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            sys.dont_write_bytecode = True  # a __pycache__ beside this file would itself be a changed tree
            import standup_written
            own += [p for p in paths if p not in own and standup_written.is_recorded(repo, p)]
        except ImportError:
            # No standup_written module beside this file: only the fixed patterns apply.
            pass
    return own, [p for p in paths if p not in own]


def name_standup_outputs(own):
    if own:
        say("WARN — " + str(len(own)) + " file(s) in this tree were written by the stand-up itself "
            "(the name snapshot, or a file a stand-up step recorded writing), not by hand; commit them to the overlay with the site:\n    "
            + "\n    ".join(own))
SHA = re.compile(r"^[0-9a-f]{40}$")
# A pre-disclosure patch in the overlay: embargo/<id>/core.patch or embargo/<id>/stuff.patch.
PATCH = re.compile(r"^embargo/([A-Za-z0-9][A-Za-z0-9._-]*)/(core|stuff)\.patch$")
# The overlay's declaration of patches it does not carry itself: sha256sum lines "<sha256>  <kind>.patch".
DECLARED = re.compile(r"^embargo/([A-Za-z0-9][A-Za-z0-9._-]*)/patches\.sha256$")
# The public layers an assemble step may copy between goatcore and the overlay,
# in the order it copies them: (name, the environment variable naming its
# checkout when the marker does not). Marker keys <name>_ref and <name>_path,
# declaration file <name>.ref in the tree.
PUBLIC_LAYERS = (("goatstuff", "GOAT_GOATSTUFF_DIR"), ("goatrodeo", "GOAT_GOATRODEO_DIR"))
DECLARED_LINE = re.compile(r"^([0-9a-f]{64}) [ *](core|stuff)\.patch$")


def git(repo, *args, env=None, raw=False):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, env=env)
    return p.returncode, (p.stdout if raw else p.stdout.strip()), p.stderr.strip()


def marker(repo):
    path = os.path.join(repo, MARKER)
    if not os.path.isfile(path):
        return None
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def say(msg):
    print("fresh-source: " + msg, file=sys.stderr)


def refuse(code, what, fixes):
    say(f"{code} REFUSE — {what}; refusing before any host is touched (contract C3).")
    for f in fixes:
        print(f"  {f}", file=sys.stderr)
    sys.exit(1)


def overlay_dir(m):
    d = m.get("overlay_path") or m.get("overlay_dir") or os.environ.get("GOAT_OVERLAY_DIR") or ""
    return os.path.abspath(d) if d else ""


def layer_dir(m, name, env):
    d = m.get(name + "_path") or os.environ.get(env) or ""
    return os.path.abspath(d) if d else ""


def layers(m):
    """[(name, env, commit)] for each public layer the marker records, in assembly order."""
    return [(n, e, m[n + "_ref"]) for n, e in PUBLIC_LAYERS if n + "_ref" in m]


def marker_fixes(m):
    """The fix commits goatcore_fixes= records, in order, or None when a present value is not
    <name>:<40-hex commit>[,...]: a value that names no commit is never read as "no fixes"."""
    if "goatcore_fixes" not in m:
        return []
    items = [x.rpartition(":") for x in m["goatcore_fixes"].split(",")]
    return [c for _, _, c in items] if all(n and SHA.match(c) for n, _, c in items) else None


def merged_tree(gd, commits):
    """(tree, "") of merging COMMITS in order in the git directory GD, where the assemble step made the merge,
    or (None, why). What it makes goes to a temporary object store; GD is only read."""
    if not os.path.isdir(gd):
        return None, "goatcore_compose_dir= names no directory on this machine"
    with tempfile.TemporaryDirectory() as tmp:
        rc, objects, err = git(gd, "rev-parse", "--path-format=absolute", "--git-path", "objects")
        if rc != 0:
            return None, err
        env = dict(os.environ, GIT_OBJECT_DIRECTORY=tmp, GIT_ALTERNATE_OBJECT_DIRECTORIES=objects,
                   **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER")
                      for k, v in (("NAME", "x"), ("EMAIL", "x@localhost"), ("DATE", "@0 +0000"))})

        def run(*args):
            return subprocess.run(["git", "-C", gd, *args], capture_output=True, text=True, env=env)
        cur, tree = commits[0], None
        for c in commits[1:]:
            r = run("merge-tree", "--write-tree", "--name-only", "--no-messages", cur, c)
            lines = r.stdout.split()
            if r.returncode != 0 or not lines:
                return None, (f"{c[:12]} does not merge cleanly" if r.returncode == 1 else r.stderr.strip()[:200])
            tree = lines[0]
            r = run("commit-tree", tree, "-p", cur, "-p", c, "-m", "step")
            if r.returncode != 0:
                return None, r.stderr.strip()[:200]
            cur = r.stdout.strip()
        return tree, ""


def merge_errors(repo, m, decl, ref):
    """Why a tree whose marker carries goatcore_fixes= is not the merge it records, or "" when it is (or
    when the marker carries none): goatcore_ref's parents must be goatcore_main, which goatcore.ref
    declares, then each goatcore_fixes commit in order. The parents are read from the commit object, so
    a depth-1 checkout is judged the same as a full one."""
    fixes = marker_fixes(m)
    main = m.get("goatcore_main", "")
    if fixes == []:
        if "goatcore_main" in m and main != ref:
            return f"{MARKER} records goatcore_main= {main[:12]} and no goatcore_fixes=, but the tree is goatcore {ref[:12]}"
        return ""
    if fixes is None or not SHA.match(main):
        return f"{MARKER} carries goatcore_fixes= but goatcore_main= and each fix commit must be 40-hex commits"
    if decl is not None and decl != main:
        return f"goatcore.ref in this tree names {decl[:12]} but the tree was merged on goatcore {main[:12]}"
    rc, out, _ = git(repo, "cat-file", "commit", ref)
    parents = [ln.split()[1] for ln in out.split("\n\n", 1)[0].splitlines() if ln.startswith("parent ")] if rc == 0 else []
    if parents != [main] + fixes:
        return (f"goatcore {ref[:12]} has parents {' '.join(p[:12] for p in parents) or '(none readable)'}, "
                f"but the marker records {' '.join(p[:12] for p in [main] + fixes)}")
    tree, err = merged_tree(m.get("goatcore_compose_dir", ""), [main] + fixes)
    if tree is None:
        return f"goatcore {ref[:12]} cannot be merged again from its parents ({err})"
    if not re.search(rf"^tree {tree}$", out.split("\n\n", 1)[0], re.M):
        return f"goatcore {ref[:12]} holds content that is in none of the commits it records as its parents"
    return ""


def read_ref(repo, name):
    """The commit a <name> declaration file in the tree names, or None when there is none."""
    path = os.path.join(repo, name)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read().strip()


def repo_own(path):
    """True for a file each public repository carries for itself; the assemble step keeps goatcore's."""
    if path.startswith(".github/") or path in ("crates/Cargo.toml", "crates/Cargo.lock", "docs/RELEASE-CONTENTS.md",
                                               "ops/ci/manifest-allowlist.txt", "ops/ci/manifest-version-exceptions.txt"):
        return True
    return "/" not in path


def blobs(od, commit, prefixes=None, links=False):
    """{path: blob} for the regular files of commit (under prefixes, when given; symlinks too with links)."""
    rc, out, err = git(od, "ls-tree", "-r", "-z", "--full-tree", commit, *(prefixes or []))
    if rc != 0:
        return None, err
    want = {}
    for rec in out.split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, kind, blob = meta.split()
        if kind != "blob" or (mode == "120000" and not links):
            continue  # symlinks and submodules: not compared
        want[path] = blob
    return want, ""


def differing(repo, want):
    """Paths of want missing from the tree or whose bytes there are not the wanted blob."""
    paths = sorted(want)
    missing = [p for p in paths if not os.path.isfile(os.path.join(repo, p))]
    present = [p for p in paths if p not in set(missing)]
    got = []
    if present:
        p = subprocess.run(["git", "hash-object", "--no-filters", "--stdin-paths"], cwd=repo,
                           input="\n".join(present) + "\n", capture_output=True, text=True)
        if p.returncode != 0:
            return None, p.stderr.strip()
        got = p.stdout.split()
    return missing + [path for path, h in zip(present, got) if want[path] != h], ""


def export_of(repo):
    rc, msg, _ = git(repo, "log", "-1", "--format=%B", "HEAD")
    hit = re.search(r"export from the source tree at ([0-9a-f]{7,40})", msg or "")
    return hit.group(1) if hit else ""


def tree_matches_overlay(repo, od, commit):
    """Overlay files whose assembled bytes differ from the overlay commit's, or are missing."""
    want, err = blobs(od, commit)
    if want is None:
        return None, err
    for p in NOT_COPIED:
        want.pop(p, None)  # the assemble step's own files are not part of the tree
    return differing(repo, want)


def tree_matches_layer(repo, sd, commit, overlay_paths, patched_paths=()):
    """A public layer's files under ops/ the overlay does not replace whose assembled bytes differ from the commit's, or are missing."""
    want, err = blobs(sd, commit, ["ops"])
    if want is None:
        return None, err
    for p in overlay_paths:
        want.pop(p, None)  # copied after goatstuff: the overlay's bytes win, checked against the overlay
    for p in patched_paths:
        want.pop(p, None)  # changed by a pre-disclosure patch: judged against the patched result
    for p in [p for p in want if repo_own(p)]:
        want.pop(p)  # one of each repository's own files: the tree keeps goatcore's, judged as goatcore's
    return differing(repo, want)


def stray_core_edits(repo, overlay_paths):
    """goatcore files under CORE_DEPLOYED changed or added in this tree that the overlay did not supply."""
    rc, out, err = git(repo, "status", "--porcelain", "-z", "--untracked-files=all", "--", *CORE_DEPLOYED, raw=True)
    if rc != 0:
        return None, err
    stray, recs, i = [], out.split("\0"), 0
    while i < len(recs):
        rec = recs[i]; i += 1
        if len(rec) < 4:
            continue
        xy, path = rec[:2], rec[3:]
        if "R" in xy or "C" in xy:
            i += 1  # the rename's source path follows
        if path not in overlay_paths:
            stray.append(path)
    return stray, ""


def embargo_entries(m):
    """[(embargo/<id>/<core|stuff>.patch, sha256)] from the marker's embargo= line, in its order."""
    out = []
    for item in (m.get("embargo") or "").split(","):
        item = item.strip()
        if not item:
            continue
        path, _, digest = item.rpartition(":")
        out.append(("embargo/" + path, digest))
    return out


def embargo_ids(entries):
    return sorted({p.split("/")[1] for p, _ in entries if p.count("/") >= 2})


def patched(base, commit, patches):
    """{path: blob, or None when deleted} after applying patches, in order, to commit in base.

    The patches are applied to a scratch index with a scratch object store (base's
    objects borrowed read-only), so nothing in base changes.
    """
    with tempfile.TemporaryDirectory() as tmp:
        rc, objects, err = git(base, "rev-parse", "--path-format=absolute", "--git-path", "objects")
        if rc != 0:
            return None, err
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"),
                   GIT_OBJECT_DIRECTORY=os.path.join(tmp, "objects"),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)
        os.makedirs(env["GIT_OBJECT_DIRECTORY"])
        rc, _, err = git(base, "read-tree", commit, env=env)
        if rc != 0:
            return None, err
        for p in patches:
            rc, _, err = git(base, "apply", "--cached", "--whitespace=nowarn", p, env=env)
            if rc != 0:
                return None, f"{p} does not apply to {commit[:12]}: {err}"
        rc, out, err = git(base, "diff-index", "--cached", "--no-renames", "-z", "--name-status", commit, env=env, raw=True)
        if rc != 0:
            return None, err
        recs = [r for r in out.split("\0") if r]
        changed = {}
        for status, path in zip(recs[0::2], recs[1::2]):
            changed[path] = None if status.startswith("D") else ""
        kept = [p for p, v in changed.items() if v is not None]
        if kept:
            rc, out, err = git(base, "ls-files", "-s", "-z", "--", *kept, env=env, raw=True)
            if rc != 0:
                return None, err
            for rec in out.split("\0"):
                if rec:
                    meta, path = rec.split("\t", 1)
                    changed[path] = meta.split()[1]
        return changed, ""


def declared_patches(od, commit, supplied):
    """{embargo/<id>/<kind>.patch: sha256} the overlay commit declares, or (None, error).

    A patch is declared by a line of embargo/<id>/patches.sha256 (the patch is
    fetched by the assemble step from where the overlay names it), or by the
    overlay carrying the patch file itself.
    """
    out = {}
    for p in sorted(supplied):
        hit = DECLARED.match(p)
        if hit:
            rc, text, err = git(od, "show", f"{commit}:{p}", raw=True)
            if rc != 0:
                return None, err
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                d = DECLARED_LINE.match(line)
                if not d:
                    return None, f"{p}: not a '<sha256>  <core|stuff>.patch' line: {line[:60]}"
                out[f"embargo/{hit.group(1)}/{d.group(2)}.patch"] = d.group(1)
    for p in sorted(supplied):
        if PATCH.match(p):
            blob = subprocess.run(["git", "-C", od, "cat-file", "blob", f"{commit}:{p}"], capture_output=True)
            if blob.returncode != 0:
                return None, blob.stderr.decode(errors="replace").strip()
            digest = hashlib.sha256(blob.stdout).hexdigest()
            if out.get(p, digest) != digest:
                return None, f"{p} is carried with sha256 {digest[:12]} but patches.sha256 declares {out[p][:12]}"
            out[p] = digest
    return out, ""


def check_embargo(repo, m, supplied, od, ocsha, ref, sref, sd):
    """The paths the recorded pre-disclosure patches change, after showing the tree holds exactly them.

    Refuses when the marker's patches or digests are not the ones the overlay
    commit declares, a patch in the tree differs, a patch does not apply, a
    goatstuff patch leaves other bytes than goatcore's at a path both carry
    (repo_own paths aside), or a patched file is not as the patches make it.
    """
    reassemble = "fix: re-assemble from the overlay checkout (its assemble.sh into a new directory) and deploy from that tree."
    entries = embargo_entries(m)
    declared, err = declared_patches(od, ocsha, supplied)
    if declared is None:
        refuse("GB-064", f"the overlay commit's pre-disclosure patch declaration cannot be read ({err})", [reassemble])
    if "goatcore_main" in m:
        # This assemble step carries goatcore fixes as branches merged onto goatcore.ref and applies no
        # core.patch; the overlay keeps the declaration as the record of what an earlier tree applied.
        declared = {p: d for p, d in declared.items() if not p.endswith("/core.patch")}
    if not entries and not declared:
        return set()
    if dict(entries) != declared:
        listed = [f"{p} {d[:12]}" for p, d in sorted(entries)]
        want = [f"{p} {d[:12]}" for p, d in sorted(declared.items())]
        refuse("GB-064", "the pre-disclosure patches the marker records are not the ones the overlay commit declares",
               ["marker: " + (", ".join(listed) or "(none)"), "overlay: " + (", ".join(want) or "(none)"), reassemble])
    for p, digest in entries:
        if not os.path.isfile(os.path.join(repo, p)):
            refuse("GB-064", f"{p} is recorded in the marker but is not in this tree", [reassemble])
        f = os.path.join(repo, p)
        with open(f, "rb") as fh:
            got = hashlib.sha256(fh.read()).hexdigest()
        if got != digest:
            refuse("GB-064", f"{p} in this tree has sha256 {got[:12]}, the marker records {digest[:12]}", [reassemble])
    order = sorted(p for p, _ in entries)
    core = [os.path.join(repo, p) for p in order if p.endswith("/core.patch")]
    stuff = [os.path.join(repo, p) for p in order if p.endswith("/stuff.patch")]
    want = {}
    if core:
        got, err = patched(repo, ref, core)
        if got is None:
            refuse("GB-065", f"could not apply the pre-disclosure patches to goatcore {ref[:12]} ({err})", [reassemble])
        want.update(got)
    if stuff:
        if sref is None or not sd or not os.path.isdir(sd):
            refuse("GB-065", "the overlay carries goatstuff patches but this tree names no goatstuff checkout to apply them to", [reassemble])
        got, err = patched(sd, sref, stuff)
        if got is None:
            refuse("GB-065", f"could not apply the pre-disclosure patches to goatstuff {sref[:12]} ({err})", [reassemble])
        base, err = blobs(repo, ref, links=True)
        if base is None:
            refuse("GB-065", f"could not read goatcore {ref[:12]} ({err})", [reassemble])
        differ = []
        for p, b in sorted(got.items()):
            # goatcore's file at this path, with its patches: the tree's copy when there is one
            core_has = want[p] if p in want else base.get(p)
            if core_has is None or b == core_has:
                want[p] = b
            elif b is None or repo_own(p):
                continue  # goatcore's file stays; the goatstuff change is not in the tree
            else:
                differ.append(p)
        if differ:
            shown = ", ".join(differ[:5]) + (f" … and {len(differ) - 5} more" if len(differ) > 5 else "")
            refuse("GB-064", "a goatstuff patch and goatcore leave different content at a path both repositories carry: " + shown,
                   ["A path both repositories carry holds the same bytes in each; make the goatcore patch and the goatstuff patch agree on it.", reassemble])
    gone = sorted(p for p, b in want.items() if b is None and os.path.lexists(os.path.join(repo, p)))
    diff, err = differing(repo, {p: b for p, b in want.items() if b is not None})
    if diff is None:
        refuse("GB-065", f"could not read the patched files ({err})", [reassemble])
    bad = diff + gone
    if bad:
        shown = "\n    ".join(bad[:10]) + (f"\n    … and {len(bad) - 10} more" if len(bad) > 10 else "")
        refuse("GB-064", f"{len(bad)} file(s) the pre-disclosure patches change are not in this tree as the pinned commits plus the patches make them",
               ["changed or missing:\n    " + shown, reassemble])
    return set(want)


def patched_paths(repo):
    """Goatcore paths the recorded core patches change and that the tree holds exactly as they make them."""
    m = marker(repo)
    if m is None:
        return []
    ref = m.get("goatcore_ref", "")
    entries = embargo_entries(m)
    if not re.fullmatch(r"[0-9a-f]{40}", ref) or not entries:
        return []
    for p, digest in entries:
        f = os.path.join(repo, p)
        if not os.path.isfile(f):
            return []
        with open(f, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != digest:
                return []
    core = [os.path.join(repo, p) for p in sorted(p for p, _ in entries) if p.endswith("/core.patch")]
    if not core:
        return []
    want, _ = patched(repo, ref, core)
    if want is None:
        return []
    kept = {p: b for p, b in want.items() if b is not None}
    diff, _ = differing(repo, kept)
    if diff is None:
        return []
    bad = set(diff) | {p for p, b in want.items() if b is None and os.path.lexists(os.path.join(repo, p))}
    return sorted(p for p in want if p not in bad)


def overlay_tree(od, commit):
    rc, out, _ = git(od, "ls-tree", "-r", "-z", "--name-only", "--full-tree", commit)
    return set(p for p in out.split("\0") if p) if rc == 0 else set()


def check(repo, offline, quiet):
    m = marker(repo)
    if m is None:
        say(f"{repo} has no {MARKER}: not an assembled tree"); sys.exit(2)
    ref, oc = m.get("goatcore_ref", ""), m.get("overlay_commit", "")
    reassemble = "fix: re-assemble from the overlay checkout (its assemble.sh into a new directory) and deploy from that tree."
    if not SHA.match(ref) or not oc:
        refuse("GB-064", f"{MARKER} must carry goatcore_ref=<40-hex commit> and overlay_commit=<commit>", [reassemble])
    # goatcore.ref in the tree is the overlay's declaration; the marker says what was cloned.
    decl = read_ref(repo, "goatcore.ref")
    merged = merge_errors(repo, m, decl, ref)
    if merged:
        refuse("GB-064", merged, [reassemble])
    if decl is not None and decl != ref and not marker_fixes(m):
        refuse("GB-064", f"goatcore.ref in this tree names {decl[:12]} but the tree was assembled on goatcore {ref[:12]}", [reassemble])
    public = layers(m)
    for name, _, lref in public:
        if not SHA.match(lref):
            refuse("GB-064", f"{MARKER} carries {name}_ref= but not a 40-hex commit", [reassemble])
        ldecl = read_ref(repo, name + ".ref")
        if ldecl is not None and ldecl != lref:
            refuse("GB-064", f"{name}.ref in this tree names {ldecl[:12]} but the tree was assembled with {name} {lref[:12]}", [reassemble])
    sref = m.get("goatstuff_ref")
    rc, head, _ = git(repo, "rev-parse", "HEAD")
    if rc != 0 or head != ref:
        refuse("GB-064", f"this tree's goatcore checkout is at {head[:12] or '(no commit)'}, not the goatcore.ref commit {ref[:12]}", [reassemble])
    pinned = os.environ.get("GOAT_FRESH_SOURCE_TRUNK", "")
    if pinned and pinned != ref:
        say(f"GOAT_FRESH_SOURCE_TRUNK={pinned} is not this tree's goatcore commit {ref}"); sys.exit(2)
    if oc.endswith("-dirty"):
        refuse("GB-064", f"the overlay was assembled from uncommitted changes ({oc[:12]}-dirty), so no commit records what this tree deploys",
               ["fix: commit the overlay change, then re-assemble."])
    od = overlay_dir(m)
    if not od or not os.path.isdir(od):
        if offline:
            say(f"OFFLINE — no overlay checkout to judge overlay {oc[:12]} against; proceeding as an offline run.")
            print(ref); return
        refuse("GB-065", "the overlay checkout this tree was assembled from is not known, so the tree cannot be shown current with the overlay",
               ["fix: set GOAT_OVERLAY_DIR=<overlay checkout> (or write overlay_dir= into .goat-assembled), and re-run.",
                "On an islanded site, re-run with --offline."])
    rc, ocsha, _ = git(od, "rev-parse", "--verify", "--quiet", oc + "^{commit}")
    if rc != 0:
        refuse("GB-064", f"overlay commit {oc[:12]} is not in the overlay checkout {od}", [reassemble])
    diff, err = tree_matches_overlay(repo, od, ocsha)
    if diff is None:
        refuse("GB-065", f"could not read overlay commit {oc[:12]} ({err})", [reassemble])
    own, diff = standup_outputs(diff, repo)
    name_standup_outputs(own)
    if diff:
        shown = "\n    ".join(diff[:10]) + (f"\n    … and {len(diff) - 10} more" if len(diff) > 10 else "")
        refuse("GB-607", f"{len(diff)} file(s) this tree deploys from differ from overlay commit {oc[:12]} (edited after assembly)",
               ["changed or missing:\n    " + shown,
                "Edit the overlay, commit, re-assemble; a deploy renders only what a commit records.", reassemble])
    supplied = overlay_tree(od, ocsha)
    dirs = {}
    for name, env, lref in public:
        ld = layer_dir(m, name, env)
        if not ld or not os.path.isdir(ld):
            if offline:
                say(f"OFFLINE — no {name} checkout to judge {name} {lref[:12]} against; proceeding as an offline run.")
                print(ref); return
            refuse("GB-065", f"the {name} checkout this tree was assembled from is not known, so the tree cannot be shown to hold {name} {lref[:12]}",
                   [f"fix: set {env}=<{name} checkout> (or write {name}_path= into .goat-assembled), and re-run.",
                    "On an islanded site, re-run with --offline."])
        rc, _, _ = git(ld, "rev-parse", "--verify", "--quiet", lref + "^{commit}")
        if rc != 0:
            refuse("GB-064", f"{name} commit {lref[:12]} is not in the {name} checkout {ld}", [reassemble])
        dirs[name] = ld
    embargoed = check_embargo(repo, m, supplied, od, ocsha, ref, sref, dirs.get("goatstuff", ""))
    layered = set()
    for name, _, lref in public:
        ldiff, err = tree_matches_layer(repo, dirs[name], lref, supplied, embargoed)
        if ldiff is None:
            refuse("GB-065", f"could not read {name} commit {lref[:12]} ({err})", [reassemble])
        if ldiff:
            shown = "\n    ".join(ldiff[:10]) + (f"\n    … and {len(ldiff) - 10} more" if len(ldiff) > 10 else "")
            refuse("GB-064", f"{len(ldiff)} {name} file(s) this tree deploys from differ from {name} {lref[:12]} (edited after assembly, or assembled from another commit)",
                   ["changed or missing:\n    " + shown,
                    f"A change to {name} lands in {name} and reaches the tree by moving {name}.ref.", reassemble])
        lw, _ = blobs(dirs[name], lref, ["ops"])
        layered |= {p for p in (lw or {}) if not repo_own(p)}  # a repo_own path holds goatcore's bytes: judged as goatcore's
    supplied = supplied | layered
    stray, err = stray_core_edits(repo, supplied | embargoed)
    if stray is None:
        refuse("GB-065", f"could not read this tree's git status ({err})", [reassemble])
    own, stray = standup_outputs(stray, repo)
    name_standup_outputs(own)
    if stray:
        shown = "\n    ".join(stray[:10]) + (f"\n    … and {len(stray) - 10} more" if len(stray) > 10 else "")
        refuse("GB-064", f"{len(stray)} goatcore file(s) this tree deploys from were changed in the tree and come from neither goatcore {ref[:12]}" + ("".join(f" nor {n}" for n, _, _ in public)) + " nor the overlay",
               ["changed:\n    " + shown,
                "A change to goatcore lands in goatcore and reaches the tree by moving goatcore.ref; an environment's change lands in the overlay.", reassemble])
    if pinned:
        print(ref); return  # judged once by the driver; no fetch, same commits for every play
    remote = os.environ.get("GOAT_OVERLAY_TRUNK_REMOTE") or os.environ.get("GOAT_OVERLAY_REMOTE") or "origin"
    trunk = f"{remote}/main"
    if offline:
        rc, tsha, _ = git(od, "rev-parse", "--verify", "--quiet", trunk + "^{commit}")
        if rc != 0:
            say(f"OFFLINE — no cached {trunk} in the overlay checkout; proceeding as an offline run.")
            print(ref); return
        say(f"OFFLINE — not fetching the overlay; judging overlay {oc[:12]} against the cached {trunk} at {tsha[:12]}. The run is recorded as offline.")
    else:
        env = dict(os.environ)
        env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=10")
        rc, _, _ = git(od, "fetch", "--quiet", remote, "main", env=env)
        if rc != 0:
            refuse("GB-065", f"could not fetch {remote} main in the overlay checkout {od}, so overlay {oc[:12]} cannot be shown current",
                   [f"fix: restore the connection to the overlay's {remote} and re-run.",
                    f"On an islanded site, re-run with --offline: the run is then judged against the cached {trunk} and recorded as offline."])
        rc, tsha, _ = git(od, "rev-parse", "--verify", "--quiet", trunk + "^{commit}")
        if rc != 0:
            refuse("GB-065", f"fetched {remote}, but the overlay has no main branch to judge against", [])
    rc, behind, _ = git(od, "log", "--format=%h %s", f"{ocsha}..{tsha}", "--", ".", *NOT_DEPLOYED)
    if behind:
        lines = behind.splitlines()
        shown = "\n    ".join(lines[:10]) + (f"\n    … and {len(lines) - 10} more" if len(lines) > 10 else "")
        refuse("GB-064", f"this tree's overlay {oc[:12]} is behind the overlay's {trunk} in what a deploy reads (everything but docs/)",
               [f"overlay {oc[:12]}; {trunk} {tsha[:12]}",
                f"{len(lines)} commit(s) on {trunk} not in this tree change those paths (newest first):\n    " + shown,
                "A role, play or group_vars file rendered from this tree would remove on the host what those commits added, and the play would report success.",
                f"fix: git -C {od} pull --ff-only {remote} main, then re-assemble and deploy from the new tree."])
    if not quiet:
        rc, ahead, _ = git(od, "log", "--format=%h %s", f"{tsha}..{ocsha}")
        if ahead:
            lines = ahead.splitlines()
            say(f"WARN — this tree's overlay carries {len(lines)} commit(s) not on {trunk}; they are deployed with this run:")
            for line in lines[:5]:
                print(f"    {line}", file=sys.stderr)
        exp = export_of(repo)
        ids = embargo_ids(embargo_entries(m))
        say(f"assembled tree: goatcore {ref[:12]}" + (f" (export of {exp})" if exp else "")
            + "".join(f" + {n} {lref[:12]}" for n, _, lref in public) + f" + overlay {oc[:12]}"
            + (f" + pre-disclosure patches {', '.join(ids)}" if ids else ""))
    print(ref)


def describe(repo):
    m = marker(repo)
    if m is None:
        rc, head, _ = git(repo, "rev-parse", "HEAD")
        return {"commit": head} if rc == 0 else {}
    d = {"goatcore": m.get("goatcore_ref", ""), "overlay": m.get("overlay_commit", "")}
    decl = read_ref(repo, "goatcore.ref")
    if decl is not None:
        d["goatcore_ref"] = decl
    for name, _, lref in layers(m):
        d[name] = lref
        ldecl = read_ref(repo, name + ".ref")
        if ldecl is not None:
            d[name + "_ref"] = ldecl
    exp = export_of(repo)
    if exp:
        d["goatcore_export_of"] = exp
    ids = embargo_ids(embargo_entries(m))
    if ids:
        d["embargo"] = ids
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["kind", "check", "describe", "patched-paths"])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    if a.cmd == "kind":
        print("assembled" if marker(repo) is not None else "clone")
    elif a.cmd == "patched-paths":
        for p in patched_paths(repo):
            print(p)
    elif a.cmd == "check":
        check(repo, a.offline or os.environ.get("GOAT_DEPLOY_OFFLINE") == "1", a.quiet)
    else:
        print(json.dumps(describe(repo), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
