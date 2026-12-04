#!/usr/bin/env python3
"""standup-images.py — every pinned image one member host-group deploys, one per line.

The list a standup pre-pulls on the box after phase 2 (ops/ansible/standup-image-pull.yml,
docs/design/goatlite.md §11 measure 2). It is read from the same merged pin table the
deploy reads (ops/pins/fleet-pins.yaml plus the lite sidecar ops/pins/lite-pins.yaml,
through goat_consistency.resolve), so it holds exactly the image pins rendered into
group_vars/<member>/pins.yml: components declared `absent` for the member are left out,
non-image artifacts are left out, duplicates are printed once.

  standup-images.py --member <group> [--ghcr-org <org>] [--table <fleet-pins.yaml>]
  standup-images.py --preset lite [--image-registry <host:port/ns>] [--ghcr-org <org>]

`--preset lite` lists what ANY goatlite would run before one is rendered: the fleet
table with the deviations ops/scripts/goatlite-render.py writes for a goatlite (the
same function, lite_deviations), then the digest-pinned images the roles of the
goatlite's plays run that no pin governs (a role default, group_vars/all.yml, a
template's `default('...')`). The plays are the record
crates/goatbuilder/tests/fixtures/goatlite-plays.golden.json, which a goatbuilder test
holds equal to the standup plan. The prepared VM image (ops/vm-image/), the site
bundle and the local-registry recipe read this list.

`{{ ghcr_org }}` in a pin is replaced by --ghcr-org (default: $GHCR_ORG, else the default
ops/ansible/group_vars/all.yml sets for ghcr_org). A pin carrying any other template is
refused by name, and so is a `{{ ghcr_org }}` pin when no organisation is known.
A member the table does not govern prints nothing and says so on stderr: such a goatnet
pulls its images inside its plays, as before.

Exit: 0 listed (possibly empty); 2 a pin this script cannot resolve, or a bad table.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sys

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "ops", "consistency", "python"))

try:
    import yaml  # noqa: E402
    from goat_consistency import resolve  # noqa: E402
except ImportError as exc:  # pragma: no cover - dependency, not logic
    sys.exit("standup-images: %s (PyYAML + jsonschema required: pip install pyyaml jsonschema)" % exc)


def default_ghcr_org(repo=REPO):
    """$GHCR_ORG, else the ghcr_org default group_vars/all.yml sets: the namespace
    every play of this checkout renders a pin with. Empty when neither names one."""
    org = os.environ.get("GHCR_ORG") or ""
    if org:
        return org
    try:
        with open(os.path.join(repo, "ops", "ansible", "group_vars", "all.yml"), encoding="utf-8") as fh:
            m = re.search(r"""^ghcr_org:.*["' ]([A-Za-z0-9][A-Za-z0-9._-]*)["']?[ }"]*$""", fh.read(), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


def _resolved(cname, value, ghcr_org, out, bad):
    ref = str(value).replace("{{ ghcr_org }}", ghcr_org) if ghcr_org else str(value)
    if "{{" in ref or "{%" in ref:
        bad.append("%s: %s" % (cname, value))
    elif ref not in out:
        out.append(ref)


def images(member, ghcr_org, table=None):
    t = resolve.load_tables(table)
    member_of = resolve.validate(t.goatnets, t.components)
    goatnet = member_of.get(member)
    if goatnet is None:
        return None
    out, bad = [], []
    for cname, spec in t.components.items():
        if (spec.get("artifact_type") or "image") != "image":
            continue
        value, _dev = resolve.resolve(spec, member, goatnet)
        if value is None:
            continue  # declared absent for this member, or no fleet value
        _resolved(cname, value, ghcr_org, out, bad)
    if bad:
        raise ValueError("a pin carries a template this script does not resolve: " + "; ".join(bad))
    return out


def renderer():
    spec = importlib.util.spec_from_file_location("goatlite_render", os.path.join(REPO, "ops/scripts/goatlite-render.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lite_images(ghcr_org, image_registry=""):
    """Every image a goatlite runs: the fleet value, or the deviation the renderer writes."""
    r = renderer()
    devs = r.lite_deviations(image_registry)
    # The components alone: the preset lists what a goatlite would run before one
    # is declared, so a checkout that declares no goatnet (goatcore) still lists them.
    with open(r.FLEET_PINS, encoding="utf-8") as fh:
        components = (yaml.safe_load(fh) or {}).get("components") or {}
    if not isinstance(components, dict) or not components:
        raise ValueError("%s: `components:` must be a non-empty mapping" % r.FLEET_PINS)
    out, bad = [], []
    for cname, spec in components.items():
        if (spec.get("artifact_type") or "image") != "image":
            continue
        if (spec or {}).get("opt_in") is True:
            continue  # an opt-in component: a goatlite lists none, so it runs none
        dev = devs.get(cname)
        if dev is not None and dev[0] == "absent":
            continue
        value = dev[1] if dev is not None else spec.get("fleet")
        if value is None:
            continue
        _resolved(cname, value, ghcr_org, out, bad)
    if bad:
        raise ValueError("a pin carries a template this script does not resolve: " + "; ".join(bad))
    if not (os.path.isfile(LITE_PLAYS) and os.path.isdir(os.path.join(ANSIBLE, "roles"))):
        return out  # a checkout of the pin tables alone: no plays to read roles from
    governed = {spec.get("var") for cname, spec in components.items()
                if spec and spec.get("var") and cname_listed(cname, spec, devs)}
    for ref in role_images(governed, ghcr_org):
        if image_registry and r.GOAT_IMAGE.match(ref):
            # The renderer moves only pinned goat images to image_registry: this one
            # a role names still comes from its own registry, so the list against
            # image_registry does not claim it.
            print("standup-images: %s is not moved to %s (a role names it, no pin governs it)"
                  % (ref, image_registry), file=sys.stderr)
            continue
        if ref not in out:
            out.append(ref)
    return out


def cname_listed(cname, spec, devs):
    """True when the pin table gives this component a value for a goatlite: the
    table then governs its variable, and the roles' own value is never rendered."""
    if spec.get("opt_in") is True:
        return False
    dev = devs.get(cname)
    if dev is not None:
        return dev[0] != "absent"
    return spec.get("fleet") is not None


ANSIBLE = os.path.join(REPO, "ops", "ansible")
LITE_PLAYS = os.path.join(REPO, "crates", "goatbuilder", "tests", "fixtures", "goatlite-plays.golden.json")
_ROLE_REF = re.compile(r"""(?:^\s*-?\s*role:|(?:include|import)_role:\s*\n\s+name:)\s*['"]?([\w.-]+)""", re.M)
_PLAYBOOK_REF = re.compile(r"""import_playbook:\s*['"]?([\w./-]+\.yml)""")
_TASKS_REF = re.compile(r"""(?:include|import)_tasks:\s*['"]?([\w./-]+\.yml)""")
_IMAGE_EXPR = re.compile(r"""image:\s*['"]?\{\{\s*(\w+)\s*(?:\|\s*default\(\s*['"]([^'"]+)['"])?""")
_SINGLE_VAR = re.compile(r"""^\{\{\s*(\w+)\s*\}\}$""")
_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def lite_roles(ansible=ANSIBLE, plays_file=LITE_PLAYS):
    """Every role the recorded goatlite plays can run (both profiles): roles named in
    a play's `roles:`, an include/import_role, a role's meta dependencies and the
    plays and task files those import. A role behind a `when:` is counted: the list
    is what a goatlite may run, so it pre-pulls a little more rather than less."""
    with open(plays_file, encoding="utf-8") as fh:
        plays = json.load(fh)
    roles, seen = set(), set()

    def add_role(name):
        rd = os.path.join(ansible, "roles", name or "")
        if not name or name in roles or not os.path.isdir(rd):
            return
        roles.add(name)
        for f in sorted(glob.glob(os.path.join(rd, "tasks", "**", "*.yml"), recursive=True)):
            scan(_read(f))
        meta = os.path.join(rd, "meta", "main.yml")
        if os.path.isfile(meta):
            for dep in (yaml.safe_load(_read(meta)) or {}).get("dependencies") or []:
                add_role(dep if isinstance(dep, str) else (dep.get("role") or dep.get("name")))

    def scan(text):
        for m in _ROLE_REF.finditer(text):
            add_role(m.group(1))

    def add_play(name):
        path = os.path.join(ansible, name)
        if name in seen or not os.path.isfile(path):
            return
        seen.add(name)
        text = _read(path)
        for m in _PLAYBOOK_REF.finditer(text):
            add_play(m.group(1))
        for play in yaml.safe_load(text) or []:
            for r in (play or {}).get("roles") or []:
                add_role(r if isinstance(r, str) else (r.get("role") or r.get("name")))
        scan(text)
        for m in _TASKS_REF.finditer(text):
            t = os.path.join(ansible, m.group(1))
            if os.path.isfile(t):
                scan(_read(t))

    for name in sorted({p for names in plays.values() for p in names}):
        add_play(name)
    return sorted(roles)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def role_images(governed, ghcr_org, ansible=ANSIBLE, plays_file=LITE_PLAYS):
    """The digest-pinned images the goatlite plays' roles run whose variable no pin
    governs: a role default, a group_vars/all.yml value, or a template's
    `default('...')`, each `{{ var }}` followed to its value. An image left without a
    digest, or naming a value only a site supplies, is not pre-pulled."""
    allvars = yaml.safe_load(_read(os.path.join(ansible, "group_vars", "all.yml"))) or {}
    roles = lite_roles(ansible, plays_file)
    defaults = {}
    for r in roles:
        d = os.path.join(ansible, "roles", r, "defaults", "main.yml")
        if os.path.isfile(d):
            for k, v in (yaml.safe_load(_read(d)) or {}).items():
                defaults.setdefault(k, v)

    def value(var, depth=0):
        if var in governed or depth > 5:
            return None
        v = defaults.get(var, allvars.get(var))
        if not isinstance(v, str):
            return None
        m = _SINGLE_VAR.match(v.strip())
        return value(m.group(1), depth + 1) if m else v

    found = []

    def take(v):
        if not isinstance(v, str):
            return
        ref = v.replace("{{ ghcr_org }}", ghcr_org) if ghcr_org else v
        if "{{" in ref or "{%" in ref or not _DIGEST.search(ref):
            return
        if ref not in found:
            found.append(ref)

    for k in sorted(defaults):
        if k.endswith("_image"):
            take(value(k))
    for r in roles:
        rd = os.path.join(ansible, "roles", r)
        for f in sorted(glob.glob(os.path.join(rd, "**", "*"), recursive=True)):
            if not os.path.isfile(f) or os.sep + "tests" + os.sep in f:
                continue
            try:
                text = _read(f)
            except (UnicodeDecodeError, OSError):
                continue
            for m in _IMAGE_EXPR.finditer(text):
                var, literal = m.group(1), m.group(2)
                if var in governed:
                    continue
                v = value(var)
                take(v if v is not None else literal)
    return found


def main():
    ap = argparse.ArgumentParser(description="Every pinned image a member host-group deploys, one per line.")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--member", help="the host-group, e.g. pasture_hosts")
    who.add_argument("--preset", choices=["lite"], help="every image any goatlite runs, before one is rendered")
    ap.add_argument("--ghcr-org", default=default_ghcr_org(),
                    help="the ghcr.io organisation a pin's {{ ghcr_org }} stands for "
                         "(default: $GHCR_ORG, else ghcr_org in ops/ansible/group_vars/all.yml)")
    ap.add_argument("--image-registry", default="", help="with --preset lite: the lite.image_registry to list against")
    ap.add_argument("--table", default=None, help="the fleet table to read (default: ops/pins/fleet-pins.yaml)")
    a = ap.parse_args()
    try:
        if a.preset:
            refs = lite_images(a.ghcr_org, a.image_registry.strip().rstrip("/"))
        else:
            refs = images(a.member, a.ghcr_org, a.table)
    except (ValueError, resolve.SchemaError) as e:
        print("standup-images: %s" % e, file=sys.stderr)
        return 2
    if refs is None:
        print("standup-images: %s is governed by no pin table; nothing to pre-pull" % a.member, file=sys.stderr)
        return 0
    for r in refs:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
