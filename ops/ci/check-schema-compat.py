#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Hold each JSON Schema contract to its last release (ADR 1315, gate 2).

usage: check-schema-compat.py [--repo DIR] [--self-test]

For each contract in CONTRACTS, the last release is the newest
`<prefix><x.y.z>` tag reachable from HEAD (a `-rc.N` tag is not a release).
The schema and documents at that tag are read with `git show`; nothing is
copied into the tree and nothing is read from the network. Two checks run,
and a change must pass both:

  rules   the schema at the release and the schema at HEAD are compared
          after resolving every local `$ref`; a change that could refuse a
          document the release accepted fails (a property newly required,
          an enum value removed, a type changed, `additionalProperties`
          closed, a bound tightened, ...).
  replay  every committed document of the contract present at the release
          validates against the HEAD schema.

A contract absent at the release is reported as new and passes. The rules
are in docs/design/contract-compatibility-gates.md, section 3.1.

Exit 0 when every contract passes, 1 when one breaks, 2 on a usage error or
a repository it cannot read.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml
from jsonschema import Draft7Validator

# A change the rules cannot decide (a pattern, an `if` or a `not` that
# changed) is accepted only when this file records that exact change, old and
# new value included, so a record never covers a later change.
WIDENINGS = "ops/contracts/widenings.yaml"

CONTRACTS = [
    {
        "name": "IntentV1",
        "schema": "ops/consistency/schema/intent-v1.schema.json",
        "release": "goatbuilder/v",
        "documents": ["ops/consistency/testdata/generations/*.intent.json"],
    },
    {
        "name": "goatbuilder configuration",
        "schema": "ops/goatbuilder/schema/goatbuilder-v1.schema.json",
        "release": "goatbuilder/v",
        "documents": [
            "ops/goatbuilder/compat/documents/fixtures/**/goatbuilder.yaml",
            "ops/goatbuilder/fixtures/**/goatbuilder.yaml",
        ],
        # The kept configuration files of gate row A2: only those a release
        # accepted are replayed, never its refusal fixtures.
        "manifest": "crates/goatbuilder/tests/compat/configs/manifest.yaml",
    },
    {
        "name": "platform family",
        "schema": "ops/goatbuilder/schema/platform-family-v1.schema.json",
        "release": "goatbuilder/v",
        "documents": ["ops/goatbuilder/families/*.yaml"],
    },
    {
        "name": "target type",
        "schema": "ops/goatbuilder/schema/target-type-v1.schema.json",
        "release": "goatbuilder/v",
        "documents": ["ops/goatbuilder/targets/*.yaml"],
    },
]

# Keywords that never change which documents a schema accepts.
ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "default", "examples",
               "readOnly", "writeOnly", "deprecated", "definitions", "$defs", "format",
               "contentMediaType", "contentEncoding"}
# Keywords compare() judges; any other keyword that changes is a break, since
# the rules cannot say what the change accepts.
JUDGED = {"$ref", "type", "enum", "const", "pattern", "required", "properties",
          "additionalProperties", "patternProperties", "items", "additionalItems",
          "anyOf", "oneOf", "allOf", "if", "then", "else", "not", "propertyNames",
          "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength",
          "maxLength", "minItems", "maxItems", "minProperties", "maxProperties",
          "uniqueItems", "multipleOf", "dependencies", "contains"}
LOWER = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")
UPPER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")


class RepoError(Exception):
    pass


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RepoError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def last_release(repo, prefix):
    """The newest `<prefix>x.y.z` tag reachable from HEAD and not on HEAD itself
    (so a tag push compares the new release with the one before it), or None."""
    rx = re.compile(re.escape(prefix) + r"(\d+)\.(\d+)\.(\d+)$")
    tags = []
    for t in git(repo, "tag", "--merged", "HEAD", "--no-contains", "HEAD", "--list", f"{prefix}*").split():
        m = rx.match(t)
        if m:
            tags.append((tuple(int(x) for x in m.groups()), t))
    return max(tags)[1] if tags else None


def show(repo, ref, path):
    """A file's text at ref, or None when it is not there."""
    r = subprocess.run(["git", "-C", repo, "show", f"{ref}:{path}"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def glob_match(path, pattern):
    """`*` and `?` within one directory; `**/` any number of directories, none included."""
    rx = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx += "(?:[^/]+/)*"
            i += 3
            continue
        ch = pattern[i]
        rx += "[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch)
        i += 1
    return re.fullmatch(rx, path) is not None


def parse(text, path):
    return json.loads(text) if path.endswith(".json") else yaml.safe_load(text)


def documents_at(repo, ref, contract):
    """(path, document) for each committed document of the contract at ref."""
    names = git(repo, "ls-tree", "-r", "--name-only", ref).split("\n")
    out = []
    for n in names:
        if any(glob_match(n, p) for p in contract["documents"]):
            out.append((n, parse(show(repo, ref, n), n)))
    manifest = contract.get("manifest")
    text = show(repo, ref, manifest) if manifest else None
    if text:
        base = os.path.dirname(manifest)
        for c in yaml.safe_load(text).get("configs") or []:
            if c.get("expect") == "valid":
                p = f"{base}/{c['file']}"
                out.append((p, parse(show(repo, ref, p), p)))
    return out


# --- the rules ---------------------------------------------------------------

def deref(node, root):
    """Follow local `$ref`s from node, stopping at a cycle. Returns (node, the refs followed)."""
    chain = []
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if ref != "#" and not ref.startswith("#/"):
            raise RepoError(f"$ref {ref!r} is not a local reference")
        if ref in chain:
            break
        chain.append(ref)
        target = root
        for part in ref[2:].split("/") if ref != "#" else []:
            target = target[part.replace("~1", "/").replace("~0", "~")]
        extra = {k: v for k, v in node.items() if k != "$ref"}
        node = {**target, **extra} if extra and isinstance(target, dict) else target
    return node, tuple(chain)


def types(s):
    t = s.get("type")
    if t is None:
        return None
    return set(t) if isinstance(t, list) else {t}


def compare(old, new, oroot, nroot, path="#", out=None, stack=frozenset()):
    """Append to out each way new could refuse a document old accepted.

    stack holds the pairs of nodes on the current recursion path, each side
    keyed by the `$ref`s it followed or, when it followed none, by its
    canonical JSON. When either side followed a `$ref` and the pair is already
    on the path, the comparison below it is the one in progress, so it stops:
    a recursive schema meets either itself or the same release node (often
    the `{}` that stands for an absent `additionalProperties` or `items`)."""
    out = [] if out is None else out
    old, ochain = deref(old, oroot)
    new, nchain = deref(new, nroot)
    if ochain or nchain:
        key = (ochain or json.dumps(old, sort_keys=True), nchain or json.dumps(new, sort_keys=True))
        if key in stack:
            return out
        stack = stack | {key}
    if new is True or new == {}:
        return out
    if old is False:
        return out
    if new is False:
        out.append({"path": path, "msg": "now refuses every value", "keyword": None, "unproven": False,
                    "old": None, "new": False})
        return out
    if old is True:
        old = {}

    def brk(msg, keyword=None, unproven=False):
        """unproven: the rules cannot decide whether the change only widens;
        a record in WIDENINGS for this exact change accepts it."""
        out.append({"path": path, "msg": msg, "keyword": keyword, "unproven": unproven,
                    "old": old.get(keyword) if keyword else None,
                    "new": new.get(keyword) if keyword else None})

    ot, nt = types(old), types(new)
    # ADR 0506: a type never changes in place, a widening included, since a
    # reader decodes the old type.
    if nt is not None and ot != nt:
        brk(f"type {sorted(ot) if ot else 'any'} -> {sorted(nt)}")
        return out  # what lies under a retyped node is a different shape
    if "enum" in new:
        oe = {json.dumps(v, sort_keys=True) for v in old.get("enum", [])}
        ne = {json.dumps(v, sort_keys=True) for v in new["enum"]}
        if "enum" not in old:
            brk("enum added")
        elif oe - ne:
            brk(f"enum drops {sorted(oe - ne)}")
    if "const" in new and old.get("const", object()) != new["const"]:
        brk(f"const {old.get('const')!r} -> {new['const']!r}")
    if "pattern" in new and old.get("pattern") != new["pattern"]:
        brk(f"pattern {old.get('pattern')!r} -> {new['pattern']!r}", "pattern", unproven="pattern" in old)
    for k in LOWER:
        if k in new and (k not in old or new[k] > old[k]):
            brk(f"{k} {old.get(k)} -> {new[k]}")
    for k in UPPER:
        if k in new and (k not in old or new[k] < old[k]):
            brk(f"{k} {old.get(k)} -> {new[k]}")
    if new.get("uniqueItems") and not old.get("uniqueItems"):
        brk("uniqueItems now true")
    for k in ("multipleOf", "dependencies", "contains", "if", "not"):
        if k in new and old.get(k) != new[k]:
            brk(f"{k} changed", k, unproven=k in old)
    newreq = set(new.get("required", [])) - set(old.get("required", []))
    if newreq:
        brk(f"newly required {sorted(newreq)}")

    op, np_ = old.get("properties", {}), new.get("properties", {})
    oap, nap = old.get("additionalProperties", True), new.get("additionalProperties", True)
    for k in sorted(set(op) & set(np_)):
        compare(op[k], np_[k], oroot, nroot, f"{path}/properties/{k}", out, stack)
    for k in sorted(set(np_) - set(op)):
        # At the release, a property new to HEAD was governed by every
        # patternProperties schema whose key matches its name, or, when none
        # matches, by additionalProperties (nothing to compare when false).
        governing = [v for pat, v in old.get("patternProperties", {}).items() if re.search(pat, k)]
        if not governing and oap is not False:
            governing = [oap if isinstance(oap, dict) else {}]
        for g in governing:
            compare(g, np_[k], oroot, nroot, f"{path}/properties/{k}", out, stack)
    if nap is False:
        if oap is not False:
            brk("additionalProperties closed")
        gone = sorted(set(op) - set(np_))
        if gone:
            brk(f"properties removed while additionalProperties is false: {gone}")
    elif isinstance(nap, dict):
        if oap is not False:
            compare(oap if isinstance(oap, dict) else {}, nap, oroot, nroot, f"{path}/additionalProperties", out, stack)
        for k in sorted(set(op) - set(np_)):
            compare(op[k], nap, oroot, nroot, f"{path}/properties/{k}", out, stack)
    if old.get("patternProperties", {}) != new.get("patternProperties", {}):
        opp, npp = old.get("patternProperties", {}), new.get("patternProperties", {})
        for k in sorted(set(opp) & set(npp)):
            compare(opp[k], npp[k], oroot, nroot, f"{path}/patternProperties/{k}", out, stack)
        if set(opp) != set(npp):
            brk(f"patternProperties keys {sorted(opp)} -> {sorted(npp)}", "patternProperties", unproven=True)

    if "items" in new:
        oi, ni = old.get("items", {}), new["items"]
        if isinstance(oi, list) or isinstance(ni, list):
            if oi != ni:
                brk("items changed (tuple form)", "items", unproven=True)
        else:
            compare(oi, ni, oroot, nroot, f"{path}/items", out, stack)
    if "additionalItems" in new and old.get("additionalItems") != new["additionalItems"]:
        brk("additionalItems changed", "additionalItems", unproven=True)
    if "propertyNames" in new:
        compare(old.get("propertyNames", {}), new["propertyNames"], oroot, nroot, f"{path}/propertyNames", out, stack)
    for k in ("then", "else"):
        if k in new:
            compare(old.get(k, {}), new[k], oroot, nroot, f"{path}/{k}", out, stack)

    for k in ("anyOf", "oneOf", "allOf"):
        ob, nb = old.get(k), new.get(k)
        if ob is None and nb is None:
            continue
        if ob is None:
            # Added: the release's schema must fit one branch (anyOf, oneOf)
            # or every branch (allOf); the keywords beside it were compared above.
            fits = [compare(old, b, oroot, nroot, f"{path}/{k}/{i}", None, stack) for i, b in enumerate(nb)]
            if k == "allOf":
                for f in fits:
                    out.extend(f)
            elif not any(f == [] for f in fits):
                brk(f"{k} added and no branch accepts everything the release accepted")
            elif k == "oneOf":
                # A document the release accepted matches the branch that fits;
                # it must match no other, or oneOf refuses it. Proven when every
                # other branch declares only types the release's schema did not.
                fit = next(i for i, f in enumerate(fits) if f == [])
                ot = types(old)
                def numeric(t):
                    return t | {"integer"} if "number" in t else t
                for i, b in enumerate(nb):
                    if i == fit:
                        continue
                    bt = types(deref(b, nroot)[0])
                    if ot is None or bt is None or numeric(ot) & numeric(bt):
                        brk(f"oneOf added; branch {i} may also match a document the release accepted", "oneOf", unproven=True)
            continue
        if nb is None:
            # Removed: HEAD's schema must accept what each old branch accepted.
            if k != "allOf":
                for i, b in enumerate(ob):
                    compare(b, {kk: vv for kk, vv in new.items()}, oroot, nroot, f"{path}/{k}/{i}", out, stack)
            continue
        if len(nb) < len(ob) and k != "allOf":
            brk(f"{k} branch removed ({len(ob)} -> {len(nb)})")
        if len(nb) > len(ob) and k != "anyOf":
            brk(f"{k} branch added ({len(ob)} -> {len(nb)})")
        for i, (a, b) in enumerate(zip(ob, nb)):
            compare(a, b, oroot, nroot, f"{path}/{k}/{i}", out, stack)

    for k in sorted((set(old) | set(new)) - JUDGED - ANNOTATIONS):
        if old.get(k) != new.get(k):
            brk(f"keyword {k!r} changed; this check does not judge it", k, unproven=True)
    return out


# --- the check ---------------------------------------------------------------

def widenings(repo):
    """The recorded widenings, as (contract, path, keyword, old, new) keys."""
    p = os.path.join(repo, WIDENINGS)
    if not os.path.isfile(p):
        return set()
    keys = set()
    with open(p) as f:
        recorded = yaml.safe_load(f) or {}
    for w in recorded.get("widenings") or []:
        missing = {"contract", "path", "keyword", "old", "new", "reason"} - set(w)
        if missing:
            raise RepoError(f"{WIDENINGS}: an entry lacks {sorted(missing)}: {w}")
        keys.add((w["contract"], w["path"], w["keyword"], json.dumps(w["old"], sort_keys=True),
                  json.dumps(w["new"], sort_keys=True)))
    return keys


def check_contract(repo, c):
    """(verdict, lines): verdict is ok, new or break."""
    tag = last_release(repo, c["release"])
    if tag is None:
        return "new", [f"no {c['release']}x.y.z tag reachable from HEAD"]
    old_text = show(repo, tag, c["schema"])
    if old_text is None:
        return "new", [f"absent at {tag}"]
    head = os.path.join(repo, c["schema"])
    if not os.path.isfile(head):
        return "break", [f"{c['schema']} is gone at HEAD; it was in {tag}"]
    with open(head) as f:
        new = json.load(f)
    old = json.loads(old_text)
    recorded = widenings(repo)
    lines, notes = [], []
    for f in compare(old, new, old, new):
        if not f["unproven"]:
            lines.append(f"rule: {f['path']}: {f['msg']}")
        elif (c["name"], f["path"], f["keyword"], json.dumps(f["old"], sort_keys=True),
              json.dumps(f["new"], sort_keys=True)) in recorded:
            notes.append(f"widened, recorded in {WIDENINGS}: {f['path']}: {f['msg']}")
        else:
            lines.append(f"unproven: {f['path']}: {f['msg']}; if this only widens, record it in {WIDENINGS}")
    v = Draft7Validator(new)
    docs = documents_at(repo, tag, c)
    for path, doc in docs:
        e = next(iter(sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))), None)
        if e:
            where = "/".join(str(p) for p in e.absolute_path) or "(document root)"
            lines.append(f"replay: {path} (at {tag}) fails at {where}: {e.message[:200]}")
    if lines:
        return "break", [f"against {tag}"] + lines + notes
    return "ok", [f"against {tag}: rules pass, {len(docs)} document(s) replayed"] + notes


def run(repo, contracts):
    worst = 0
    for c in contracts:
        verdict, lines = check_contract(repo, c)
        print(f"{verdict.upper():5} {c['name']} ({c['schema']}): {lines[0]}")
        for l in lines[1:]:
            print(f"      {l}")
        if verdict == "break":
            worst = 1
    if worst:
        print("A change that must break a contract lands as a new major version beside the old one; "
              "see docs/design/contract-compatibility-gates.md, section 4.")
    return worst


# --- self-test ---------------------------------------------------------------

BASE = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": {"$ref": "#/definitions/name"},
        "kind": {"type": "string", "enum": ["image", "binary"]},
        "count": {"type": "integer", "minimum": 0},
        "tags": {"type": "array", "items": {"type": "string"}},
        "extra": {"type": "object", "additionalProperties": {"type": "string"}},
        "pick": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
        "any": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "definitions": {"name": {"type": "string", "pattern": "^[a-z]+$", "maxLength": 20}},
}


def mutate(f):
    s = json.loads(json.dumps(BASE))
    f(s)
    return s


SELF_TEST_CASES = [
    # (label, mutation, expect a break)
    ("description only", lambda s: s["properties"]["kind"].update(description="x"), False),
    ("new optional property", lambda s: s["properties"].update(more={"type": "string"}), False),
    ("enum value added", lambda s: s["properties"]["kind"]["enum"].append("file"), False),
    ("maximum length loosened through $ref", lambda s: s["definitions"]["name"].update(maxLength=40), False),
    ("anyOf branch added", lambda s: s["properties"]["any"]["anyOf"].append({"type": "integer"}), False),
    ("property newly required", lambda s: s["required"].append("kind"), True),
    ("enum value removed", lambda s: s["properties"]["kind"]["enum"].remove("binary"), True),
    ("type narrowed", lambda s: s["properties"]["count"].update(type="string"), True),
    ("integer widened to number", lambda s: s["properties"]["count"].update(type="number"), True),
    ("pattern changed through $ref", lambda s: s["definitions"]["name"].update(pattern="^[a-z]{2,}$"), True),
    ("maximum length tightened through $ref", lambda s: s["definitions"]["name"].update(maxLength=10), True),
    ("minimum raised", lambda s: s["properties"]["count"].update(minimum=1), True),
    ("property removed while closed", lambda s: s["properties"].pop("tags"), True),
    ("nested object closed", lambda s: s["properties"]["extra"].update(additionalProperties=False), True),
    ("items narrowed", lambda s: s["properties"]["tags"]["items"].update(type="integer"), True),
    ("oneOf branch added", lambda s: s["properties"]["pick"]["oneOf"].append({"type": "null"}), True),
    ("anyOf branch removed", lambda s: s["properties"]["any"]["anyOf"].pop(), True),
    ("oneOf added around the old form", lambda s: s["properties"].update(tags={"oneOf": [s["properties"]["tags"], {"type": "string"}]}), False),
    ("oneOf added around the old form, other branch overlapping", lambda s: s["properties"].update(tags={"oneOf": [s["properties"]["tags"], {"type": "array"}]}), True),
    ("oneOf added without the old form", lambda s: s["properties"].update(tags={"oneOf": [{"type": "string"}, {"type": "integer"}]}), True),
    ("unjudged keyword added", lambda s: s["properties"]["tags"].update(unevaluatedItems=False), True),
    ("not added", lambda s: s["properties"]["kind"].update({"not": {"const": "image"}}), True),
]


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


# (label, release schema, HEAD schema, a document the release accepts and HEAD
# refuses or None): cases a mutation of BASE does not reach.
PAIR_CASES = [
    ("a new property under an old patternProperties key",
     {"type": "object", "patternProperties": {"^x-": {}}},
     {"type": "object", "patternProperties": {"^x-": {}}, "properties": {"x-foo": {"type": "integer"}}},
     {"x-foo": "bar"}),
    ("two inline properties moved onto one shared $ref",
     {"type": "object", "properties": {"a": {"type": "string", "maxLength": 3},
                                       "b": {"type": "string", "maxLength": 100}}},
     {"type": "object", "properties": {"a": {"$ref": "#/definitions/X"}, "b": {"$ref": "#/definitions/X"}},
      "definitions": {"X": {"type": "string", "maxLength": 10}}},
     {"b": "x" * 50}),
    ("a recursive property new to HEAD, the release side an open object",
     {"type": "object", "properties": {}},
     {"type": "object", "properties": {"c": {"$ref": "#/definitions/N"}},
      "definitions": {"N": {"properties": {"c": {"$ref": "#/definitions/N"}}}}},
     None),
    ("recursive items new to HEAD, the release side an untyped array",
     {"type": "array"},
     {"type": "array", "items": {"$ref": "#/definitions/L"},
      "definitions": {"L": {"items": {"$ref": "#/definitions/L"}}}},
     None),
    ("a recursive schema compared with itself",
     {"type": "object", "properties": {"child": {"$ref": "#"}, "name": {"type": "string"}}},
     {"type": "object", "properties": {"child": {"$ref": "#"}, "name": {"type": "string"}}},
     None),
]


def self_test():
    failures = []
    for label, f, want in SELF_TEST_CASES:
        got = compare(BASE, mutate(f), BASE, mutate(f))
        if bool(got) != want:
            failures.append(f"{label}: expected {'a break' if want else 'no break'}, got {got or 'none'}")
    for label, old, new, witness in PAIR_CASES:
        if witness is not None and not (Draft7Validator(old).is_valid(witness) and not Draft7Validator(new).is_valid(witness)):
            failures.append(f"{label}: the witness does not show a break")
        got = compare(old, new, old, new)
        if bool(got) != (witness is not None):
            failures.append(f"{label}: expected {'a break' if witness is not None else 'no break'}, got {got or 'none'}")
    # The repository path: a tagged release, then a breaking and a widening change.
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_AUTHOR_NAME": "self-test", "GIT_AUTHOR_EMAIL": "self-test@example.org",
               "GIT_COMMITTER_NAME": "self-test", "GIT_COMMITTER_EMAIL": "self-test@example.org"}

        def g(*a):
            subprocess.run(["git", "-C", d, *a], check=True, capture_output=True, env=env)

        g("init", "-q")
        g("config", "commit.gpgsign", "false")
        g("config", "tag.gpgsign", "false")
        os.makedirs(f"{d}/s/docs")
        c = {"name": "self-test", "schema": "s/x.schema.json", "release": "rel/v", "documents": ["s/docs/*.json"]}
        write(f"{d}/s/x.schema.json", json.dumps(BASE))
        write(f"{d}/s/docs/one.json", json.dumps({"name": "abc", "kind": "binary"}))
        g("add", "-A")
        g("commit", "-qm", "release")
        g("tag", "rel/v1.0.0")
        g("tag", "rel/v1.1.0-rc.1")
        write(f"{d}/s/docs/two.json", json.dumps({"name": "def"}))
        g("add", "-A")
        g("commit", "-qm", "after the release")
        if check_contract(d, c)[0] != "ok":
            failures.append(f"unchanged schema: {check_contract(d, c)}")
        # The document at the release names kind 'binary'; drop it from the
        # enum and both the rule and the replay must report it.
        write(f"{d}/s/x.schema.json", json.dumps(mutate(lambda s: s["properties"]["kind"]["enum"].remove("binary"))))
        g("commit", "-qam", "break")
        verdict, lines = check_contract(d, c)
        if verdict != "break" or not any(l.startswith("rule:") for l in lines) or not any(l.startswith("replay:") for l in lines):
            failures.append(f"enum removal at HEAD: {verdict} {lines}")
        if not lines[0].endswith("rel/v1.0.0"):
            failures.append(f"a -rc tag was taken as the release: {lines[0]}")
        # A widened pattern fails until the exact change is recorded.
        g("checkout", "-q", "rel/v1.0.0", "--", "s")
        widened = mutate(lambda s: s["definitions"]["name"].update(pattern="^[a-z0-9]+$"))
        write(f"{d}/s/x.schema.json", json.dumps(widened))
        if check_contract(d, c)[0] != "break":
            failures.append("an unrecorded pattern change passed")
        os.makedirs(f"{d}/ops/contracts")
        rec = {"contract": "self-test", "path": "#/properties/name", "keyword": "pattern",
               "old": "^[a-z]+$", "new": "^[a-z0-9]+$", "reason": "digits allowed"}
        write(f"{d}/{WIDENINGS}", yaml.safe_dump({"widenings": [rec]}))
        if check_contract(d, c)[0] != "ok":
            failures.append(f"a recorded pattern widening: {check_contract(d, c)}")
        write(f"{d}/{WIDENINGS}", yaml.safe_dump({"widenings": [dict(rec, new="^[a-z0-9_]+$")]}))
        if check_contract(d, c)[0] != "break":
            failures.append("a record for a different new value accepted the change")
        # On a tag push HEAD carries the new release's tag; the baseline is
        # the release before it.
        g("tag", "rel/v1.2.0")
        if not check_contract(d, c)[1][0].endswith("rel/v1.0.0"):
            failures.append(f"a release tag on HEAD was taken as the baseline: {check_contract(d, c)[1][0]}")
        c2 = dict(c, schema="s/absent.schema.json")
        if check_contract(d, c2)[0] != "new":
            failures.append("a schema absent at the release is not reported as new")
    for f in failures:
        print(f"self-test FAIL: {f}")
    if not failures:
        print(f"self-test passed ({len(SELF_TEST_CASES) + len(PAIR_CASES)} rule cases, 8 repository cases)")
    return 1 if failures else 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    try:
        return run(a.repo, CONTRACTS)
    except RepoError as e:
        print(f"check-schema-compat: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
