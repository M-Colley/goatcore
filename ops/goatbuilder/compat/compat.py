#!/usr/bin/env python3
"""goatbuilder keeps its promise to the last release (docs/design/goatbuilder-v1-gate.md, group A).

Four surfaces are what other people build on. This script holds a build of
goatbuilder to two of them, against the baseline kept beside it
(baseline.yaml names the release it was recorded from). A2's configuration
files are crates/goatbuilder/tests/config_compat.rs, and A5's error codes are
ops/ci/check-error-codes-kept.py:

  surface    A1  from a 1.0 baseline, an entry excuses a removal only after
                 its deprecation period (ADR 1228)
             A3  every command and flag of the last release is still there
                 (and still takes a value if it took one, and no optional
                 argument became required), unless deprecations.yaml names it
  documents  A4  every kept `-o json` / `-o yaml` document of the last release
                 is still produced by the same invocation as a superset: the
                 same version, no field removed, no field retyped, no list
                 that held entries now empty

usage:
  compat.py check   --bin <goatbuilder> [--repo DIR] [--only surface,documents]
  compat.py refresh --tag goatbuilder/vX.Y.Z --bin <that release's binary> --sums <its SHA256SUMS> [--repo DIR]

`check` prints one row per kept item and exits 0 when every row holds, 1 when
any does not (each failure names what to restore, or the file that would
excuse it), 2 when an input cannot be read.

`refresh` is the release step (README.md, "When a release is published"): it
records the named release as the new baseline. It reads the command tree and
the documents from the released binary and the error codes from the catalog at
the tag. It refuses a binary whose
SHA-256 is not the goatbuilder binary entry of the SHA256SUMS published with
the tag (`--sums`), or that disagrees with releases.sha256 for a release
already pinned in the upgrade tests' list (PINS); `--version` alone proves nothing.

Needs PyYAML.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:  # pragma: no cover - the CI step installs it
    print("compat: PyYAML missing (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- A3: the command surface

HEADING = re.compile(r"^## `(goatbuilder(?: [^`]+)?)`\s*$")
FLAG_CELL = re.compile(r"^\|\s*`([^`]+)`\s*\|")
FLAG_NAME = re.compile(r"^(--?[A-Za-z0-9][A-Za-z0-9-]*)(?:\s+<[^>]+>)?$")
ARG_CELL = re.compile(r"^\|\s*`(<[^>]+>|\[[^\]]+\])(\.\.\.)?`\s*\|")


def parse_reference(text: str) -> dict:
    """The command tree from `goatbuilder docs --markdown`.

    Returns {"goatbuilder deploy": {"flags": {"--env": True, "-e": True}, "args": [...]}}:
    each flag (long name and short alias alike) maps to whether it takes a value;
    each positional argument is {"name", "required"}, in order.
    """
    tree: dict = {}
    cmd = None
    section = None
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            cmd = m.group(1)
            tree[cmd] = {"flags": {}, "args": []}
            section = None
            continue
        if cmd is None:
            continue
        if line.startswith("**"):
            section = line.strip("* ").lower()
            continue
        if section == "options":
            m = FLAG_CELL.match(line)
            if not m or m.group(1) == "Flag":
                continue
            names = [n.strip() for n in m.group(1).split(",")]
            takes_value = "<" in m.group(1)
            for n in names:
                fm = FLAG_NAME.match(n)
                if fm:
                    tree[cmd]["flags"][fm.group(1)] = takes_value
        elif section == "arguments":
            m = ARG_CELL.match(line)
            if not m:
                continue
            raw = m.group(1)
            tree[cmd]["args"].append({"name": raw[1:-1], "required": raw.startswith("<")})
    return tree


OPTION_HEAD = re.compile(r"^ {2,6}(?:-[A-Za-z0-9], )?(--[A-Za-z0-9][A-Za-z0-9-]*)")
ARG_HEAD = re.compile(r"^ {2}([<\[][A-Z0-9_]+[>\]])(?:\.\.\.)? ")
VALUES = re.compile(r"\[possible values: ([^\]]+)\]")


def parse_values(help_text: str) -> dict:
    """{"--output": ["table", "json", "yaml"], "<SHELL>": [...]}: each option or
    argument of one `--help` page that lists its possible values, read across
    wrapped lines."""
    entries = []
    for line in help_text.splitlines():
        m = OPTION_HEAD.match(line) or ARG_HEAD.match(line)
        if m:
            name = m.group(1)
            if name.startswith("["):
                name = "<" + name[1:-1] + ">"
            entries.append([name, line[m.end():]])
        elif not line.strip():
            continue  # the long help form leaves blank lines inside an entry
        elif entries and line.startswith("   "):
            entries[-1][1] += " " + line.strip()
        else:
            entries.append([None, ""])  # a section heading or prose ends the entry
    out = {}
    for name, text in entries:
        m = VALUES.search(" ".join(text.split())) if name else None
        if m:
            out[name] = [v.strip() for v in m.group(1).split(",")]
    return out


def surface_values(binary: str, tree: dict) -> dict:
    """Each command's possible values, from its `--help` (English, its own HOME)."""
    home = tempfile.mkdtemp(prefix="compat-home-")
    env = _env(home)
    try:
        for cmd in tree:
            r = subprocess.run([binary, *cmd.split()[1:], "--help"], capture_output=True, text=True, env=env)
            tree[cmd]["values"] = parse_values(r.stdout) if r.returncode == 0 else {}
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return tree


def _deprecated(deps: list, command: str, flag: str | None = None, value: str | None = None) -> bool:
    if value is not None:
        return any(d.get("command") == command and d.get("flag") == flag and d.get("value") == value for d in deps)
    for d in deps:
        if d.get("command") == command and d.get("flag") == flag:
            return True
        # A whole command deprecated excuses its flags too.
        if d.get("command") == command and not d.get("flag") and flag is not None:
            return True
    return False


def surface_problems(base: dict, new: dict, deps: list) -> list:
    """What the last release's command tree has that this build's does not."""
    out = []
    for cmd in sorted(base):
        if cmd not in new:
            # A removed parent's subcommands are covered by the parent's row.
            parent = cmd.rsplit(" ", 1)[0]
            if " " in cmd and parent in base and parent not in new:
                continue
            if not _deprecated(deps, cmd):
                out.append(f"{cmd}: the command is gone; restore it, or name it in deprecations.yaml with its replacement")
            continue
        bflags, nflags = base[cmd]["flags"], new[cmd]["flags"]
        for flag in sorted(bflags):
            if flag not in nflags:
                if not _deprecated(deps, cmd, flag):
                    out.append(f"{cmd} {flag}: the flag is gone or renamed; restore it, or name it in deprecations.yaml with its replacement")
            elif bflags[flag] != nflags[flag]:
                was = "took a value" if bflags[flag] else "took no value"
                out.append(f"{cmd} {flag}: the flag {was} in the last release and changes meaning here")
        bvals, nvals = base[cmd].get("values") or {}, new[cmd].get("values") or {}
        for flag in sorted(bvals):
            if flag not in nvals:
                # A flag that is gone is reported above; one still here, or an
                # argument, that no longer lists its values changed meaning.
                if flag in nflags or flag.startswith("<"):
                    out.append(f"{cmd} {flag}: listed its possible values {', '.join(bvals[flag])} in the last release and lists none now")
                continue
            for v in bvals[flag]:
                if v not in nvals[flag] and not _deprecated(deps, cmd, flag, v):
                    out.append(f"{cmd} {flag}: the value `{v}` is no longer accepted; restore it, or name it in deprecations.yaml (with `value: {v}`) and its replacement")
        bargs, nargs = base[cmd]["args"], new[cmd]["args"]
        if len(nargs) < len(bargs) and not _deprecated(deps, cmd):
            out.append(f"{cmd}: had {len(bargs)} positional argument(s), now {len(nargs)}")
        for i, (b, n) in enumerate(zip(bargs, nargs)):
            if not b["required"] and n["required"]:
                out.append(f"{cmd}: positional argument {i + 1} ({b['name']}) was optional and is now required")
    return out


def deprecation_problems(deps: list) -> list:
    """Every deprecation entry names what it deprecates, its replacement and the release."""
    out = []
    for i, d in enumerate(deps):
        where = f"deprecations.yaml entry {i + 1}"
        if not str(d.get("command", "")).startswith("goatbuilder"):
            out.append(f"{where}: `command:` must name a goatbuilder command")
        if not d.get("replacement"):
            out.append(f"{where}: `replacement:` must name what to use instead (the warning prints it)")
        if "value" in d and not (d.get("flag") and str(d.get("value") or "").strip()):
            out.append(f"{where}: `value:` deprecates one value of a flag or argument; it needs the `flag:` (or `<ARG>`) it belongs to")
        if not re.match(r"^goatbuilder/v\d+\.\d+\.\d+$", str(d.get("deprecated_in", ""))):
            out.append(f"{where}: `deprecated_in:` must name the release, goatbuilder/vX.Y.Z")
    return out


# ---------------------------------------------------------------- A1: the deprecation period

PERIOD_DAYS = 90
PERIOD_MINORS = 2
_RELEASE = re.compile(r"^goatbuilder/v(\d+)\.(\d+)\.(\d+)$")


def _removed(base: dict, new: dict, d: dict) -> bool:
    """Whether the build no longer has what entry `d` deprecates, and the last release had it."""
    cmd, flag, value = d.get("command"), d.get("flag"), d.get("value")
    if cmd not in base:
        return False
    if not flag:
        return cmd not in new
    if cmd not in new:
        return True
    if value is not None:
        had = (base[cmd].get("values") or {}).get(flag) or []
        has = (new[cmd].get("values") or {}).get(flag) or []
        return value in had and value not in has
    return flag in base[cmd]["flags"] and flag not in new[cmd]["flags"]


def release_tag_dates(repo: str) -> dict:
    """{goatbuilder/vX.Y.Z: the date it was tagged (UTC)}, from the annotated release tags."""
    r = subprocess.run(
        ["git", "-C", repo, "for-each-ref", "refs/tags/goatbuilder/", "--format=%(refname:short) %(creatordate:iso-strict)"],
        capture_output=True, text=True,
    )
    out = {}
    for line in r.stdout.splitlines():
        tag, _, when = line.partition(" ")
        if _RELEASE.match(tag) and when:
            stamp = datetime.datetime.fromisoformat(when)
            out[tag] = stamp.astimezone(datetime.timezone.utc).date()
    return out


DEPRECATIONS_PATH = "ops/goatbuilder/compat/deprecations.yaml"


def _same_item(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in ("command", "flag", "value"))


def _version_key(t: str):
    m = _RELEASE.match(t)
    return tuple(int(x) for x in m.groups()) if m else None


def shipped_deprecations(repo: str, tag: str):
    """The deprecation list release `tag` shipped (its binary compiles it in and
    warned for each entry), read with `git show <tag>:<path>`; None when the tag,
    the file or its YAML cannot be read. goatbuilder-pr's tag fetch is a partial
    fetch, so git fetches that one file's objects here on demand."""
    r = subprocess.run(["git", "-C", repo, "show", f"{tag}:{DEPRECATIONS_PATH}"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        data = yaml.safe_load(r.stdout) or {}
    except yaml.YAMLError:
        return None
    items = data.get("deprecations") if isinstance(data, dict) else None
    return [d for d in items if isinstance(d, dict)] if isinstance(items, list) else None


def period_problems(base: dict, new: dict, deps: list, base_release: str, version: str, tags: dict, today, shipped: dict, base_version: str) -> list:
    """From a 1.0 baseline, each entry that excuses a removal must have served its
    period (ADR 1228): the build is a later major whose release is not yet tagged;
    the release the entry names shipped a list that names the item, so a binary of
    it warned (`shipped`: {tag: that list, or None}); two minor releases (x.y.0,
    y > 0, of any major) followed it before the build's version; and 90 days have
    passed since it was tagged. On 0.x an entry excuses a removal at once ("When
    it starts"). `base_version` is the base branch's version: a removal lands only
    in the pull request that moves it to the build's major, because the release
    tag goes on that pull request's merge and anything merged after it ships in
    a minor release."""
    m = _RELEASE.match(base_release)
    if not m or int(m.group(1)) < 1:
        return []
    base_major = int(m.group(1))
    out = []
    for d in deps:
        if not _removed(base, new, d):
            continue
        what = " ".join(str(x) for x in (d.get("command"), d.get("flag"), d.get("value")) if x)
        since = str(d.get("deprecated_in", ""))
        build_major = _major(version)  # one reading with the A4 exit rule: not <x.y.z> is the same major
        if build_major is None or build_major <= base_major:
            built = version or "a build of an unreadable version"
            out.append(f"{what}: removed in {built}, but a deprecated item is removed only in a major release; "
                       f"keep it, with its warning, until goatbuilder {base_major + 1}.0.0")
            continue
        bm = re.match(r"^(\d+)\.\d+\.\d+", base_version or "")
        if not bm:
            out.append(f"{what}: removed in {version}, but the check cannot read the base branch's version "
                       "(crates/goatbuilder/Cargo.toml at the merge's first parent, or at origin/main), so it cannot "
                       f"tell whether this is the pull request that sets the version to {build_major}.0.0")
            continue
        if int(bm.group(1)) >= build_major:
            out.append(f"{what}: removed in {version}, but the base branch is already at {base_version}: the version "
                       f"pull request has merged, and its tag goes on that merge, so this change would ship in a later "
                       f"release of {build_major}.x; a deprecated item is removed in the pull request that sets the "
                       f"version to {build_major}.0.0")
            continue
        if f"goatbuilder/v{version}" in tags:
            out.append(f"{what}: removed in {version}, but goatbuilder/v{version} is already tagged, so this change would "
                       f"ship in a later release of {build_major}.x; a deprecated item is removed in the pull request that "
                       f"sets the version to {build_major}.0.0, before its tag")
            continue
        dm = _RELEASE.match(since)
        if not dm or since not in tags:
            out.append(f"{what}: deprecations.yaml names no tag {since} on this history, so its period cannot be read; "
                       "name the release that first warned (fetch its tag)")
            continue
        listed = shipped.get(since)
        if listed is None:
            out.append(f"{what}: the list {since} shipped cannot be read ({since}:{DEPRECATIONS_PATH}), so whether it "
                       "warned cannot be known; fetch that tag's file")
            continue
        if not any(_same_item(d, x) for x in listed):
            out.append(f"{what}: deprecations.yaml says it was deprecated in {since}, but the list {since} shipped did not "
                       "name it, so no binary of that release warned; name the first release whose shipped list names it")
            continue
        vm = re.match(r"^(\d+)\.(\d+)\.(\d+)", version)
        build_key = tuple(int(x) for x in vm.groups()) if vm else (build_major, 0, 0)
        since_key = _version_key(since)
        later = sorted(
            (t for t in tags
             if (k := _version_key(t)) and k[1] > 0 and k[2] == 0 and k > since_key and k < build_key),
            key=_version_key,
        )
        ends = tags[since] + datetime.timedelta(days=PERIOD_DAYS)
        if len(later) < PERIOD_MINORS:
            out.append(f"{what}: deprecated in {since}, followed by {len(later)} minor release(s) before {version} "
                       f"({', '.join(later) or 'none'}); it is removed only after two minor releases and 90 days "
                       f"(compared against {today.isoformat()} (UTC); the 90 days end on {ends.isoformat()})")
            continue
        if today < ends:
            out.append(f"{what}: deprecated in {since}; compared against {today.isoformat()} (UTC), "
                       f"the 90 days from {since} (tagged {tags[since].isoformat()}) end on {ends.isoformat()}; "
                       "keep it, with its warning, until then")
    return out


def period_rows(repo: str, b, new: dict, deps: list, today=None) -> list:
    """The A1 problems of this build: its version from crates/goatbuilder/Cargo.toml,
    the release tags' dates from git, each named release's shipped list from its
    tag, today's date in UTC. The tags are read from the checkout, never fetched
    here: goatbuilder-pr fetches them before the check, as a partial fetch, so
    `git show` brings in the one file it reads from a tag on demand."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    base = b.surface()
    if not any(_removed(base, new, d) for d in deps):
        return []
    tags = release_tag_dates(repo)
    named = {str(d.get("deprecated_in", "")) for d in deps if _removed(base, new, d)}
    shipped = {t: shipped_deprecations(repo, t) for t in sorted(named) if t in tags}
    return period_problems(base, new, deps, b.release, goatbuilder_version(repo), tags, today, shipped, base_branch_version(repo))


def _git_out(repo: str, *args: str):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def base_branch_version(repo: str) -> str:
    """The version the pull request's base carries in crates/goatbuilder/Cargo.toml:
    at the first parent of HEAD when HEAD is a merge (how CI checks a pull request
    out), else at the merge base with origin/main. Empty when neither can be read."""
    parents = (_git_out(repo, "rev-list", "--parents", "-n", "1", "HEAD") or "").split()
    if len(parents) >= 3:
        base = parents[1]
    else:
        base = _git_out(repo, "merge-base", "HEAD", "origin/main")
    if not base:
        return ""
    text = _git_out(repo, "show", f"{base}:crates/goatbuilder/Cargo.toml") or ""
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else ""


# ---------------------------------------------------------------- A4: the documents


def _kind(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return type(v).__name__


def shape(v):
    """The structure of a document with its values left out: types, fields, list items merged."""
    k = _kind(v)
    if k == "object":
        return {"type": "object", "fields": {key: shape(val) for key, val in v.items()}}
    if k == "array":
        items = None
        for item in v:
            items = merge(items, shape(item))
        return {"type": "array", "items": items}
    return {"type": k}


def shape_common(v):
    """Like `shape`, but a list's items hold only the fields every item carried:
    what a machine-dependent document promises (`machine_dependent:` in
    documents/manifest.yaml), whose rows differ from machine to machine."""
    k = _kind(v)
    if k == "object":
        return {"type": "object", "fields": {key: shape_common(val) for key, val in v.items()}}
    if k == "array":
        items = None
        for item in v:
            items = intersect(items, shape_common(item))
        return {"type": "array", "items": items}
    return {"type": k}


def intersect(a, b):
    """Two item shapes merged as `merge` does, but an object keeps only the
    fields both carried."""
    if a is None or b is None:
        return b if a is None else a
    if a["type"] == "object" and b["type"] == "object":
        return {"type": "object", "fields": {key: intersect(val, b["fields"][key]) for key, val in a["fields"].items() if key in b["fields"]}}
    return merge(a, b)


def merge(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a["type"] == "null":
        return b
    if b["type"] == "null":
        return a
    if a["type"] != b["type"]:
        types = set(a.get("of", [a["type"]])) | set(b.get("of", [b["type"]]))
        return {"type": "mixed", "of": sorted(types)}
    if a["type"] == "object":
        fields = dict(a["fields"])
        for key, val in b["fields"].items():
            fields[key] = merge(fields.get(key), val)
        return {"type": "object", "fields": fields}
    if a["type"] == "array":
        return {"type": "array", "items": merge(a["items"], b["items"])}
    return a


def _shape_problems(base, new, path: str) -> list:
    if base is None or base["type"] == "null" or new["type"] == "null":
        return []  # nothing was promised about a value that was empty
    if base["type"] == "mixed":
        missing = set(base["of"]) - set(new.get("of", [new["type"]]))
        return [f"{path}: was {'/'.join(base['of'])}, is now {new['type']}"] if missing else []
    if base["type"] != new["type"]:
        return [f"{path}: was {base['type']}, is now {new['type']} (retyped)"]
    out = []
    if base["type"] == "object":
        for key, val in base["fields"].items():
            p = f"{path}.{key}" if path else key
            if key not in new["fields"]:
                out.append(f"{p}: the field is gone")
            else:
                out += _shape_problems(val, new["fields"][key], p)
    elif base["type"] == "array" and base["items"] is not None:
        if new["items"] is None:
            out.append(f"{path}: held entries in the last release and is now empty, so its fields cannot be shown to remain")
        else:
            out += _shape_problems(base["items"], new["items"], path + "[]")
    return out


def conditional_problems(cond: list) -> list:
    """What is wrong with conditional.yaml's entries: each names a format, an array
    of entries, a field, the condition, and why the field is carried only then."""
    out = []
    for i, c in enumerate(cond):
        where = f"conditional.yaml entry {i + 1}"
        if not isinstance(c, dict):
            out.append(f"{where}: not a mapping")
            continue
        for key in ("format", "items", "field", "reason"):
            if not (isinstance(c.get(key), str) and c[key].strip()):
                out.append(f"{where}: `{key}:` is missing or empty")
        if isinstance(c.get("items"), str) and not c["items"].endswith("[]"):
            out.append(f"{where}: `items:` names an array of entries, written `name[]`")
        if not (isinstance(c.get("present_when"), dict) and c["present_when"]):
            out.append(f"{where}: `present_when:` names the entries that carry the field, as field: value")
    return out


def _formatted(v, fmt: str, path: str = ""):
    """(path, object) for every object in `v` whose `schema` is `fmt`, the root included."""
    if isinstance(v, dict):
        if v.get("schema") == fmt:
            yield path, v
        for key, val in v.items():
            yield from _formatted(val, fmt, f"{path}.{key}" if path else key)
    elif isinstance(v, list):
        for i, val in enumerate(v):
            yield from _formatted(val, fmt, f"{path}[{i}]")


def _conditional(base, new, cond: list):
    """Copies of both documents without each conditional field, and what the new one
    breaks of the condition: an entry the condition names that lacks the field, or a
    value whose type differs from the release's."""
    base, new = copy.deepcopy(base), copy.deepcopy(new)
    out = []
    for c in cond:
        arr, field, when = c["items"][:-2], c["field"], c["present_when"]
        kinds = set()
        for _, obj in _formatted(base, c["format"]):
            for item in obj.get(arr) or []:
                if isinstance(item, dict) and field in item:
                    kinds.add(_kind(item.pop(field)))
        for path, obj in _formatted(new, c["format"]):
            for i, item in enumerate(obj.get(arr) or []):
                if not isinstance(item, dict):
                    continue
                at = f"{path + '.' if path else ''}{arr}[{i}].{field}"
                named = all(item.get(k) == v for k, v in when.items())
                if field in item:
                    k = _kind(item.pop(field))
                    if kinds and k not in kinds and k != "null":
                        out.append(f"{at}: was {'/'.join(sorted(kinds))}, is now {k} (retyped)")
                elif named:
                    cond_text = ", ".join(f"{k} is {v}" for k, v in when.items())
                    out.append(f"{at}: the field is gone from an entry where {cond_text} (conditional.yaml: {c['format']} carries it there)")
    return base, new, out


def document_problems(base, new, conditional=(), machine_dependent=False) -> list:
    """What the last release's document carries that this build's does not.

    A field `conditional` names (conditional.yaml) is held per entry instead of by
    the merged shape: it may be absent from an entry its condition does not name.
    A `machine_dependent` document holds, in each list, only the fields every
    entry of the release's document carried ([`shape_common`])."""
    out = []
    # A document that carried no version may gain one (an added field); one that
    # carried a version keeps exactly that version.
    if isinstance(base, dict) and isinstance(new, dict) and "schema" in base and base.get("schema") != new.get("schema"):
        out.append(f"schema: the document's version was {base.get('schema')!r}, is now {new.get('schema')!r}")
    base, new, held = _conditional(base, new, list(conditional))
    return out + held + _shape_problems(shape_common(base) if machine_dependent else shape(base), shape(new), "")


RELEASE_TAG = re.compile(r"^goatbuilder/v(\d+)\.\d+\.\d+$")


def _major(version) -> int | None:
    """The major number of `1.2.3` (or `1.2.3-rc.1`), or None when it is not one."""
    m = re.match(r"^(\d+)\.\d+\.\d+", str(version or ""))
    return int(m.group(1)) if m else None


def goatbuilder_version(repo: str) -> str:
    """The build's version, from crates/goatbuilder/Cargo.toml; empty when it cannot be read."""
    try:
        with open(os.path.join(repo, "crates", "goatbuilder", "Cargo.toml")) as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


def exit_problems(d: dict, base_release: str | None = None, version: str | None = None) -> list:
    """A kept invocation's `exit` is its release's (`release_exit`), or moved with a reason.

    Exit codes are a promised surface: a pull request that changes one edits
    `exit` and says why in `exit_changed`, so the change is reviewed. From a 1.0
    baseline (`base_release` goatbuilder/v1.0.0 or later) that is not enough: a
    kept exit code changes only in a major release (ADR 1228), so `exit_changed`
    is refused unless the build (`version`, from the crate) is a later major
    than the baseline. An unreadable build version counts as the same major; an
    unreadable baseline release, with `exit_changed`, is refused. With no
    `base_release`, only the reason is checked (the rule before 1.0).
    """
    name = d.get("name", "?")
    if "release_exit" not in d:
        return [f"{name}: no `release_exit`; rerun compat.py refresh to record the release's exit code"]
    reason = d.get("exit_changed")
    if base_release is not None and "exit_changed" in d:
        m = RELEASE_TAG.match(str(base_release))
        if not m:
            return [f"{name}: the baseline release {base_release!r} is not goatbuilder/v<x.y.z>, so whether "
                    f"`exit_changed:` may move an exit code cannot be decided; rerun compat.py refresh"]
        base_major, build_major = int(m.group(1)), _major(version)
        if base_major >= 1 and (build_major is None or build_major <= base_major):
            moved = d.get("exit") != d["release_exit"]
            return [f"{name}: from goatbuilder 1.0 a kept exit code is part of the promise and changes only in a "
                    f"major release (ADR 1228); {base_release} exited {d['release_exit']} and this build is "
                    f"{version or 'of an unreadable version'}, so `exit_changed:` cannot move it: "
                    + (f"restore {d['release_exit']}" if moved else "remove the `exit_changed:` left on it")]
    if d.get("exit") != d["release_exit"] and not (isinstance(reason, str) and reason.strip()):
        return [f"{name}: `exit` is {d.get('exit')} but the release exited {d['release_exit']}; "
                f"give the reason in `exit_changed:`, or restore {d['release_exit']}"]
    return []


def exit_compared(d: dict) -> bool:
    """Whether a run's exit code is compared with the kept one: not for a
    machine-dependent document, whose exit says how this machine fared."""
    return not d.get("machine_dependent")


def machine_dependent_problems(d: dict) -> list:
    """`machine_dependent:` is the reason a document differs from machine to machine, in words."""
    if "machine_dependent" not in d:
        return []
    why = d["machine_dependent"]
    if not (isinstance(why, str) and why.strip()):
        return [f"{d.get('name', '?')}: `machine_dependent:` must say, in words, why the document differs from machine to machine"]
    return []


def release_values_digest(tag: str, docs: list) -> str:
    """The SHA-256 over what the release did for each kept invocation: its tag,
    and every (name, format, args, release_exit). refresh records it in
    baseline.yaml; an `exit` edit with its reason leaves it unchanged."""
    rows = sorted(
        [d["name"], d["format"], list(d.get("args") or []), d.get("release_exit")]
        for d in docs
    )
    text = json.dumps({"release": tag, "documents": rows}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def release_values_problems(tag: str, docs: list, meta: dict) -> list:
    """The kept release values are the ones refresh recorded from the published binary."""
    want = meta.get("documents_sha256")
    if not want:
        return ["baseline.yaml has no documents_sha256; rerun compat.py refresh with the published binary and SHA256SUMS"]
    if release_values_digest(tag, docs) != want:
        return [f"documents/manifest.yaml: a kept name, format, args or release_exit differs from what refresh recorded "
                f"from {tag} (documents_sha256 in baseline.yaml); change `exit` with `exit_changed:` instead, "
                f"or rerun compat.py refresh with the published binary"]
    return []


# ---------------------------------------------------------------- the baseline on disk


def _read_yaml(path: str):
    with open(path) as f:
        return yaml.safe_load(f)


class Baseline:
    """The files beside this script: what the last release did."""

    def __init__(self, root: str = HERE):
        self.root = root
        meta = _read_yaml(os.path.join(root, "baseline.yaml"))
        self.release = meta["release"]
        self.meta = meta

    def surface(self) -> dict:
        with open(os.path.join(self.root, "surface.json")) as f:
            return json.load(f)

    def documents(self) -> list:
        return _read_yaml(os.path.join(self.root, "documents", "manifest.yaml"))["documents"]

    def not_kept(self) -> dict:
        """The verbs with no kept document, each with the reason."""
        return _read_yaml(os.path.join(self.root, "documents", "manifest.yaml")).get("not_kept") or {}

    def document(self, d: dict):
        with open(os.path.join(self.root, "documents", d["name"] + "." + d["format"])) as f:
            return json.load(f) if d["format"] == "json" else yaml.safe_load(f)

    def deprecations(self) -> list:
        return _read_yaml(os.path.join(self.root, "deprecations.yaml")).get("deprecations") or []

    def conditional(self) -> list:
        """The fields a document format carries only on some entries, each with its reason."""
        path = os.path.join(self.root, "conditional.yaml")
        return (_read_yaml(path).get("conditional") or []) if os.path.isfile(path) else []


SCRATCH = "{scratch}"


def _env(home: str) -> dict:
    """The environment of one run: this process's, without the switches that
    change what a run prints, and with its own HOME and XDG directories, so a
    verb that keeps state there (`tutor`) neither edits the caller's nor
    depends on it."""
    env = dict(os.environ)
    for k in ("GOAT_EXPLAIN", "GOATBUILDER_UPDATE_URL", "GOATBUILDER_TIMEOUT", "CLICOLOR_FORCE", "RUST_LOG"):
        env.pop(k, None)
    env.update({"GOAT_LANG": "en", "NO_COLOR": "1", "LC_ALL": "C.UTF-8", "HOME": home})
    for k, sub in (("XDG_CONFIG_HOME", ".config"), ("XDG_CACHE_HOME", ".cache"), ("XDG_DATA_HOME", ".local/share"), ("XDG_STATE_HOME", ".local/state")):
        env[k] = os.path.join(home, sub)
    return env


def _run(cmd: list, cwd=None) -> subprocess.CompletedProcess:
    """Run a goatbuilder with a fresh HOME, removed afterwards."""
    home = tempfile.mkdtemp(prefix="compat-home-")
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=_env(home), cwd=cwd)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def unscratch(text: str, tmp: str) -> str:
    """`text` with the scratch directory written back as {scratch}, in every
    form a run can print it: as given, resolved (macOS's /private/var/...),
    and JSON-escaped."""
    forms = {tmp, os.path.realpath(tmp)}
    forms |= {json.dumps(f)[1:-1] for f in list(forms)}
    for f in sorted(forms, key=len, reverse=True):
        text = text.replace(f, SCRATCH)
    return text


def invocation_verb(args: list, verbs: list):
    """The top-level verb an invocation runs: its first argument that names one."""
    return next((a for a in args if a in verbs), None)


def run_document(binary: str, repo: str, d: dict):
    """Run one kept invocation. A verb that changes state runs on a scratch copy:
    each fixture named in `scratch:` is copied from documents/fixtures/ into a
    fresh directory, `{scratch}` in the arguments names it, and its path is
    written back as `{scratch}` in the output, so the kept document names no
    machine's directory."""
    args = list(d["args"])
    tmp = None
    if d.get("scratch"):
        tmp = tempfile.mkdtemp(prefix="compat-scratch-")
        for f in d["scratch"]:
            shutil.copytree(os.path.join(HERE, "documents", "fixtures", f), os.path.join(tmp, f))
        args = [a.replace(SCRATCH, tmp) for a in args]
    try:
        r = _run([binary, "-o", d["format"], *args], cwd=repo)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    out = unscratch(r.stdout, tmp) if tmp else r.stdout
    try:
        doc = json.loads(out) if d["format"] == "json" else yaml.safe_load(out)
    except (ValueError, yaml.YAMLError) as e:
        return r.returncode, None, f"not a {d['format']} document ({e}); stderr: {r.stderr.strip()[:300]}"
    return r.returncode, doc, None


# ---------------------------------------------------------------- check


def check_all(repo: str, root: str, binary: str, only=("surface", "documents")) -> list:
    """Rows of (ok, surface, item, detail)."""
    b = Baseline(root)
    rows = []
    pinned = load_pins(repo).get((b.release, b.meta.get("binary")))
    if pinned and pinned == b.meta.get("binary_sha256"):
        rows.append((True, "baseline", b.release, f"recorded from the published {b.meta['binary']} ({pinned[:16]}…), pinned in {PINS}"))
    elif not pinned:
        rows.append((False, "baseline", b.release, f"{PINS} pins no {b.meta.get('binary')} of {b.release}; the upgrade tests own that file: add the release's lines there from its SHA256SUMS"))
    else:
        rows.append((False, "baseline", b.release, f"baseline.yaml's binary_sha256 is not the {PINS} pin for {b.meta.get('binary')} of {b.release}; rerun compat.py refresh with the published binary and SHA256SUMS"))
    for p in release_values_problems(b.release, b.documents(), b.meta):
        rows.append((False, "baseline", "documents/manifest.yaml", p))
    deps = b.deprecations()
    for p in deprecation_problems(deps):
        rows.append((False, "surface", "deprecations.yaml", p))
    cond = b.conditional()
    for p in conditional_problems(cond):
        rows.append((False, "documents", "conditional.yaml", p))

    if "surface" in only:
        r = _run([binary, "docs", "--markdown"], cwd=repo)
        if r.returncode != 0:
            rows.append((False, "surface", "docs --markdown", f"exit {r.returncode}: {r.stderr.strip()[:300]}"))
        else:
            new = surface_values(binary, parse_reference(r.stdout))
            problems = surface_problems(b.surface(), new, deps)
            problems += period_rows(repo, b, new, deps)
            for p in problems:
                rows.append((False, "surface", p.split(":", 1)[0], p.split(":", 1)[1].strip()))
            if not problems:
                rows.append((True, "surface", f"{len(b.surface())} commands", f"every command and flag of {b.release} is here"))

    if "documents" in only:
        build_version = goatbuilder_version(repo)
        for d in b.documents():
            rc, doc, err = run_document(binary, repo, d)
            item = f"{d['name']}.{d['format']}"
            if err:
                rows.append((False, "documents", item, err))
                continue
            p = exit_problems(d, b.release, build_version) + machine_dependent_problems(d) + document_problems(b.document(d), doc, cond, bool(d.get("machine_dependent")))
            if exit_compared(d) and rc != d["exit"]:
                p.append(f"exit {d['exit']} in {b.release}, {rc} now")
            rows.append((not p, "documents", item, "; ".join(p) if p else "a superset of the release's document"))

    return rows


# ---------------------------------------------------------------- refresh (the release step)


def _git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


@contextlib.contextmanager
def release_tree(repo: str, commit: str):
    """A detached worktree of `repo` at `commit`, removed on the way out.

    `refresh` runs the released binary's kept invocations here, not in the
    checkout it is run from: a checkout ahead of the tag holds files the
    release never read, and the documents it answers with there are not the
    release's own."""
    parent = tempfile.mkdtemp(prefix="compat-release-tree-", dir=os.environ.get("TMPDIR"))
    tree = os.path.join(parent, "tree")
    _git(repo, "worktree", "add", "--detach", tree, commit)
    try:
        yield tree
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", tree], capture_output=True)
        shutil.rmtree(parent, ignore_errors=True)


# The one list of published release checksums, shared with the upgrade tests
# (gate E1 to E3), which own it: `<sha256>  vX.Y.Z/goatbuilder-<os>-<arch>`, as
# SHA256SUMS writes a line. compat reads it and never writes it; adding a
# release to it is a deliberate step in the pull request that names the release
# in the upgrade tests.
PINS = "crates/goatbuilder/tests/upgrade/releases.sha256"
RELEASE_BINARY = re.compile(r"^goatbuilder-(linux|darwin)-(amd64|arm64)$")


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load_pins(repo: str) -> dict:
    """{(tag, file): sha256} from the shared pin list, e.g. ("goatbuilder/v0.5.1", "goatbuilder-linux-amd64")."""
    pins = {}
    path = os.path.join(repo, PINS)
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if line.startswith("#") or "  " not in line:
                    continue
                sha, rel = line.rstrip("\n").split("  ", 1)
                version, _, asset = rel.partition("/")
                if version and asset:
                    pins[(f"goatbuilder/{version}", asset)] = sha
    return pins


def _sums_entries(sums: str) -> dict:
    """{file: sha256} from a release's SHA256SUMS."""
    out = {}
    with open(sums) as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2:
                out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def release_binary_problem(binary: str, sums: str, tag: str, pins=None):
    """Why `binary` is not the published binary of `tag`, or None when it is.

    The binary's SHA-256 must be the entry the release's SHA256SUMS gives a
    goatbuilder binary, it must report the tag's version, and a release already
    pinned in releases.sha256 must agree with the pin. `--version` alone proves
    nothing: a local build of main reports the same version.
    """
    digest = _sha256(binary)
    names = [n for n, h in _sums_entries(sums).items() if h == digest]
    named = [n for n in names if RELEASE_BINARY.match(n)]
    if not named:
        said = f" (it names {', '.join(names)} with that hash)" if names else ""
        return f"{binary} (sha256 {digest[:16]}…) is not a goatbuilder binary {sums} lists{said}; refresh records a published binary only"
    name = named[0]
    pinned = (pins or {}).get((tag, name))
    if pinned and pinned != digest:
        return f"{sums} gives {name} of {tag} the sha256 {digest[:16]}…, but {PINS} pins {pinned[:16]}…"
    r = _run([binary, "--version"])
    if r.stdout.split()[-1:] != [tag.split("/", 1)[1].lstrip("v")]:
        return f"{binary} reports {r.stdout.strip()!r}, not {tag}"
    return None


def refresh(repo: str, root: str, tag: str, binary: str, sums=None) -> int:
    if not sums:
        print(f"compat: refresh needs --sums, the SHA256SUMS published with {tag}", file=sys.stderr)
        return 2
    problem = release_binary_problem(binary, sums, tag, load_pins(repo))
    if problem:
        print(f"compat: {problem}", file=sys.stderr)
        return 2
    name = [n for n, h in _sums_entries(sums).items() if h == _sha256(binary) and RELEASE_BINARY.match(n)][0]
    commit = _git(repo, "rev-parse", f"{tag}^{{commit}}").strip()
    if (tag, name) not in load_pins(repo):
        print(f"compat: {PINS} pins no {name} of {tag} yet; `check` refuses the baseline until the upgrade tests' owners add the release's lines from its SHA256SUMS", file=sys.stderr)

    b = Baseline(root)
    with release_tree(repo, commit) as tree:
        _refresh_last_release(tree, root, tag, binary, b)

    meta = dict(b.meta)
    meta.update({
        "release": tag,
        "commit": commit,
        "binary": name,
        "binary_sha256": _sha256(binary),
        "sums_sha256": _sha256(sums),
        "documents_sha256": release_values_digest(tag, Baseline(root).documents()),
        "recorded": datetime.date.today().isoformat(),
    })
    _write_manifest(os.path.join(root, "baseline.yaml"), None, meta)
    print(f"compat: the baseline is now {tag} ({commit[:12]})")
    return 0


def _refresh_last_release(repo: str, root: str, tag: str, binary: str, b: "Baseline") -> None:
    """Record the surface and the documents of the release as the new baseline."""
    # A3: the released binary's command tree.
    r = _run([binary, "docs", "--markdown"])
    if r.returncode != 0:
        raise SystemExit(f"compat: {binary} docs --markdown: exit {r.returncode}")
    md = r.stdout
    with open(os.path.join(root, "surface.json"), "w") as f:
        json.dump(surface_values(binary, parse_reference(md)), f, indent=1, sort_keys=True)
        f.write("\n")

    # A4: the released binary's documents for the kept invocations.
    docs = b.documents()
    for d in docs:
        rc, doc, err = run_document(binary, repo, d)
        if err:
            raise SystemExit(f"compat: {d['name']}: {err}")
        d["exit"] = rc
        d["release_exit"] = rc
        d.pop("exit_changed", None)  # the release's own exit now; the reason was for the change before it
        with open(os.path.join(root, "documents", d["name"] + "." + d["format"]), "w") as f:
            if d["format"] == "json":
                json.dump(doc, f, indent=2, ensure_ascii=False)
                f.write("\n")
            else:
                yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    _write_manifest(os.path.join(root, "documents", "manifest.yaml"), None, {"documents": docs, "not_kept": b.not_kept()})


def _write_manifest(path: str, key, value) -> None:
    header = []
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if not line.startswith("#"):
                    break
                header.append(line)
    with open(path, "w") as f:
        f.writelines(header)
        yaml.safe_dump(value if key is None else {key: value}, f, sort_keys=False, allow_unicode=True, width=1000)


# ---------------------------------------------------------------- main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--bin", required=True)
    c.add_argument("--repo", default=os.path.abspath(os.path.join(HERE, "..", "..", "..")))
    c.add_argument("--only", default="surface,documents")
    r = sub.add_parser("refresh")
    r.add_argument("--tag", required=True)
    r.add_argument("--bin", required=True)
    r.add_argument("--repo", default=os.path.abspath(os.path.join(HERE, "..", "..", "..")))
    r.add_argument("--sums", required=True, help="the SHA256SUMS published with the tag; the binary's sha256 must be its entry")
    a = ap.parse_args(argv)
    binary = os.path.abspath(a.bin)
    if not os.access(binary, os.X_OK):
        print(f"compat: {a.bin} is not an executable goatbuilder", file=sys.stderr)
        return 2
    if a.cmd == "refresh":
        return refresh(a.repo, HERE, a.tag, binary, sums=a.sums)
    try:
        rows = check_all(a.repo, HERE, binary, tuple(a.only.split(",")))
    except (OSError, KeyError, yaml.YAMLError) as e:
        print(f"compat: cannot read the baseline: {e}", file=sys.stderr)
        return 2
    release = Baseline(HERE).release
    for ok, surf, item, detail in rows:
        print(f"{'ok  ' if ok else 'FAIL'}  {surf:<9}  {item}  {detail}")
    failed = sum(1 for r in rows if not r[0])
    print(f"compat: {len(rows) - failed} of {len(rows)} hold against {release}" + ("" if not failed else f"; {failed} broken"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
