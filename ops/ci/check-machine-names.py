#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-machine-names.py: every machine in an inventory is named by ADR 1282.

A machine's name is <role>-<slot>-<env>-<site>-<hw>. The vocabulary (roles, which
roles are paired, envs, hardware tags) is ops/bootstrap/machine-names.yaml.

WHAT IT REFUSES, per host of the inventory (a host with
ansible_connection=local is not a machine and is not checked):
  1. a name that is not five lower-case fields of [a-z0-9] joined by '-', or
     longer than 63 characters;
  2. a role that is not a key of `roles`;
  3. a paired role whose slot is not a or b, a paired host with no router_role,
     or a slot that is not its router_role (A -> a, B -> b);
  4. an unpaired role whose slot is not two digits from 01;
  5. an env that is not in `envs`, or not the host's goatnet_rung, or a host
     with no goatnet_rung;
  6. a site that is not the host's site_name_code (else its site_id), or a
     host with neither;
  7. a hardware tag that is not a key of `hw`;
  8. two hosts with one name.
A machine built before ADR 1282 keeps its host name until it is rebuilt and
declares the name it takes then as machine_canonical_name; that name is
checked in place of the host name.

Variables are read the way Ansible reads them for this purpose: the host's own
line, then its groups' [<group>:vars] and group_vars/<group>(.yml|/*.yml), a
child group over its parent, `all` lowest. The group_vars directory is the
inventory's ../group_vars unless --group-vars names one. A value that is a
Jinja expression cannot be read here and is refused as unset.

Usage:
  ops/ci/check-machine-names.py                      the example inventories in
                                                     ops/bootstrap/examples/
  ops/ci/check-machine-names.py --inventory FILE [--inventory FILE ...]
                                [--group-vars DIR] [--vocabulary FILE]
  ops/ci/check-machine-names.py --self-test

Exit: 0 clean · 1 a refused name (each listed) · 2 bad input or self-test failure
"""
import argparse
import pathlib
import re
import sys
import tempfile

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_VOCAB = REPO / "ops/bootstrap/machine-names.yaml"
EXAMPLES = REPO / "ops/bootstrap/examples"
FIELD = re.compile(r"^[a-z0-9]+$")
NUMBER = re.compile(r"^(0[1-9]|[1-9][0-9])$")


class InputError(Exception):
    pass


def load_vocabulary(path):
    try:
        v = yaml.safe_load(pathlib.Path(path).read_text())
    except (OSError, yaml.YAMLError) as e:
        raise InputError(f"{path}: cannot read the vocabulary: {e}")
    if not isinstance(v, dict) or v.get("schema") != "machine-names/v1":
        raise InputError(f"{path}: not a machine-names/v1 file")
    for key in ("envs", "roles", "hw"):
        if not v.get(key):
            raise InputError(f"{path}: `{key}` is missing or empty")
    for role, spec in v["roles"].items():
        if not FIELD.match(str(role)) or not isinstance(spec, dict) or "paired" not in spec:
            raise InputError(f"{path}: role {role!r} needs a [a-z0-9] code and `paired:`")
    for tag in v["hw"]:
        if not FIELD.match(str(tag)):
            raise InputError(f"{path}: hardware tag {tag!r} is not [a-z0-9]")
    return v


def parse_value(raw):
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def split_assignments(text):
    """key=value pairs of an inventory line; values may be quoted."""
    out = {}
    for m in re.finditer(r"""(\w+)=("[^"]*"|'[^']*'|\S+)""", text):
        out[m.group(1)] = parse_value(m.group(2))
    return out


def parse_inventory(path):
    hosts = {}       # host -> {"vars": {}, "groups": set()}
    group_vars = {}  # group -> {}
    parents = {}     # group -> set(parent groups)
    section, kind = None, None
    for lineno, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        s = line.strip()
        if not s or s[0] in "#;":
            continue
        m = re.match(r"^\[([^\]:]+)(?::(vars|children))?\]$", s)
        if m:
            section, kind = m.group(1), m.group(2) or "hosts"
            group_vars.setdefault(section, {})
            continue
        if section is None:
            raise InputError(f"{path}:{lineno}: a line before any [group]")
        if kind == "vars":
            k, _, val = s.partition("=")
            group_vars[section][k.strip()] = parse_value(val)
        elif kind == "children":
            parents.setdefault(s.split()[0], set()).add(section)
        else:
            name, _, rest = s.partition(" ")
            h = hosts.setdefault(name, {"vars": {}, "groups": set(), "line": lineno})
            h["groups"].add(section)
            h["vars"].update(split_assignments(rest))
    return hosts, group_vars, parents


def read_group_vars_dir(directory, group):
    found = {}
    if directory is None:
        return found
    d = pathlib.Path(directory)
    files = []
    if (d / f"{group}.yml").is_file():
        files.append(d / f"{group}.yml")
    if (d / group).is_dir():
        files.extend(sorted((d / group).glob("*.yml")))
    for f in files:
        try:
            data = yaml.safe_load(f.read_text()) or {}
        except yaml.YAMLError as e:
            raise InputError(f"{f}: cannot parse: {e}")
        if isinstance(data, dict):
            found.update(data)
    return found


def group_depths(groups, parents):
    """Each group the host is in, directly or through children, with its depth
    (a direct group is deepest)."""
    depth = {}
    frontier = [(g, 0) for g in groups]
    while frontier:
        g, d = frontier.pop()
        if g in depth and depth[g] >= d:
            continue
        depth[g] = max(depth.get(g, d), d)
        for p in parents.get(g, ()):
            frontier.append((p, d + 1))
    return depth


def host_vars(host, inv_group_vars, parents, gv_dir):
    merged = {}
    layers = [("all", 10**6)] + sorted(group_depths(host["groups"], parents).items(), key=lambda t: -t[1])
    for g, _ in layers:
        merged.update(inv_group_vars.get(g, {}))
        merged.update(read_group_vars_dir(gv_dir, g))
    merged.update(host["vars"])
    return merged


def literal(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s or "{{" in s or "{%" in s:
        return None
    return s


def check_name(name, hv, vocab):
    """The reasons `name` is refused for a host with variables `hv`."""
    problems = []
    if len(name) > 63:
        problems.append(f"is {len(name)} characters; a host name is at most 63")
    fields = name.split("-")
    if len(fields) != 5 or not all(FIELD.match(f) for f in fields):
        return problems + ["is not <role>-<a|b|nn>-<env>-<site>-<hw>: five lower-case [a-z0-9] fields joined by '-'"]
    role, slot, env, site, hw = fields
    spec = vocab["roles"].get(role)
    if spec is None:
        problems.append(f"role {role!r} is not in ops/bootstrap/machine-names.yaml (add it there, or use one of: {', '.join(sorted(vocab['roles']))})")
    elif spec["paired"]:
        rr = literal(hv.get("router_role"))
        if slot not in ("a", "b"):
            problems.append(f"role {role} is paired: its slot is a or b, not {slot!r}")
        elif rr is None:
            problems.append(f"role {role} is paired: declare router_role=A or router_role=B for this host")
        elif rr.lower() != slot:
            problems.append(f"slot {slot!r} does not match router_role={rr}")
    elif not NUMBER.match(slot):
        problems.append(f"role {role} is not paired: its slot is two digits from 01, not {slot!r}")
    if env not in vocab["envs"]:
        problems.append(f"env {env!r} is not one of {', '.join(vocab['envs'])}")
    rung = literal(hv.get("goatnet_rung"))
    if rung is None:
        problems.append("declare goatnet_rung (dev, preprod, prod or lab) for the goatnet in the site's variables")
    elif env != rung:
        problems.append(f"env {env!r} is not goatnet_rung={rung}")
    code = literal(hv.get("site_name_code")) or literal(hv.get("site_id"))
    if code is None:
        problems.append("declare site_name_code (or site_id) in the site's variables")
    elif site != code:
        source = "site_name_code" if literal(hv.get("site_name_code")) else "site_id"
        problems.append(f"site {site!r} is not {source}={code}")
    if hw not in vocab["hw"]:
        problems.append(f"hardware tag {hw!r} is not in ops/bootstrap/machine-names.yaml (one of: {', '.join(sorted(vocab['hw']))})")
    return problems


def check_inventory(path, vocab, gv_dir=None):
    path = pathlib.Path(path)
    if gv_dir is None:
        candidate = path.parent.parent / "group_vars"
        gv_dir = candidate if candidate.is_dir() else None
    hosts, inv_group_vars, parents = parse_inventory(path)
    refusals, seen = [], {}
    for host, h in hosts.items():
        hv = host_vars(h, inv_group_vars, parents, gv_dir)
        if literal(hv.get("ansible_connection")) == "local":
            continue
        name = literal(hv.get("machine_canonical_name")) or host
        label = host if name == host else f"{host} (machine_canonical_name {name})"
        if name in seen and seen[name] != host:
            refusals.append(f"{path}:{h['line']}: {label}: the name is also {seen[name]}'s")
        seen.setdefault(name, host)
        for p in check_name(name, hv, vocab):
            refusals.append(f"{path}:{h['line']}: {label}: {p}")
    return refusals, len(hosts)


def run(inventories, vocab_path, gv_dir):
    vocab = load_vocabulary(vocab_path)
    if not inventories:
        inventories = sorted(EXAMPLES.glob("*.ini"))
        if not inventories:
            raise InputError(f"no example inventory in {EXAMPLES}")
    all_refusals, total = [], 0
    for inv in inventories:
        if not pathlib.Path(inv).is_file():
            raise InputError(f"{inv}: no such inventory")
        r, n = check_inventory(inv, vocab, gv_dir)
        all_refusals += r
        total += n
    for line in all_refusals:
        print(f"REFUSED {line}")
    if all_refusals:
        print(f"check-machine-names: {len(all_refusals)} refusal(s); the form is ADR 1282 (docs/adr/1282-machine-names-and-labels.md)")
        return 1
    print(f"check-machine-names: {total} host(s) in {len(inventories)} inventory file(s) named by ADR 1282")
    return 0


SELF_TEST_GOOD = """\
[zagros_hosts]
core-a-lab-north-karbon router_role=A
core-b-lab-north-pi router_role=B
[zagros_relay_hosts]
relay-01-lab-north-vm
old-name machine_canonical_name=relay-02-lab-north-vm
localhost ansible_connection=local
[zagros_site:children]
zagros_hosts
zagros_relay_hosts
[zagros_site:vars]
site_id=zagros
site_name_code=north
goatnet_rung=lab
"""

# (inventory host line, group vars, a fragment the refusal must contain)
SELF_TEST_BAD = [
    ("zagros-core-a", "", "five lower-case"),
    ("Core-a-lab-north-karbon router_role=A", "", "five lower-case"),
    ("core-a-lab-north-karbon-x router_role=A", "", "five lower-case"),
    ("db-01-lab-north-karbon", "", "role 'db'"),
    ("core-01-lab-north-karbon router_role=A", "", "its slot is a or b"),
    ("core-a-lab-north-karbon", "", "declare router_role"),
    ("core-b-lab-north-karbon router_role=A", "", "does not match router_role=A"),
    ("relay-a-lab-north-vm", "", "two digits"),
    ("relay-00-lab-north-vm", "", "two digits"),
    ("relay-1-lab-north-vm", "", "two digits"),
    ("relay-01-qa-north-vm", "", "env 'qa' is not one of"),
    ("relay-01-prod-north-vm", "", "is not goatnet_rung=lab"),
    ("relay-01-lab-south-vm", "", "is not site_name_code=north"),
    ("relay-01-lab-north-vm", "goatnet_rung=", "declare goatnet_rung"),
    ("relay-01-lab-north-vm", "goatnet_rung={{ rung }}", "declare goatnet_rung"),
    ("relay-01-lab-zagros-vm", "site_name_code=", "declare site_name_code"),
    ("relay-01-lab-north-toaster", "", "hardware tag 'toaster'"),
    ("relay-01-lab-north-vm\nother machine_canonical_name=relay-01-lab-north-vm", "", "the name is also"),
    ("old machine_canonical_name=relay-a-lab-north-vm", "", "two digits"),
    ("relay-01-lab-north-" + "x" * 50, "", "at most 63"),
]


def self_test():
    vocab = load_vocabulary(DEFAULT_VOCAB)
    failures = []
    with tempfile.TemporaryDirectory() as td:
        good = pathlib.Path(td) / "good.ini"
        good.write_text(SELF_TEST_GOOD)
        r, n = check_inventory(good, vocab)
        if r:
            failures.append(f"good inventory refused: {r}")
        for host_line, extra, fragment in SELF_TEST_BAD:
            inv = pathlib.Path(td) / "bad.ini"
            gvars = "site_id=zagros\nsite_name_code=north\ngoatnet_rung=lab\n"
            if extra:
                key = extra.split("=")[0]
                gvars = "\n".join(l for l in gvars.splitlines() if not l.startswith(key + "=")) + "\n" + extra + "\n"
                if key == "site_name_code":
                    gvars = gvars.replace("site_id=zagros\n", "")
            inv.write_text(f"[zagros_relay_hosts]\n{host_line}\n[zagros_relay_hosts:vars]\n{gvars}")
            r, _ = check_inventory(inv, vocab)
            if not any(fragment in x for x in r):
                failures.append(f"{host_line!r} with {extra!r}: expected a refusal containing {fragment!r}, got {r}")
        # group_vars directory: a child group's file overrides the parent's
        root = pathlib.Path(td) / "ov"
        (root / "inventory").mkdir(parents=True)
        (root / "group_vars" / "zagros_site").mkdir(parents=True)
        (root / "group_vars" / "zagros_site" / "vars.yml").write_text("site_id: zagros\ngoatnet_rung: prod\n")
        (root / "group_vars" / "zagros_obs_hosts.yml").write_text("goatnet_rung: dev\n")
        (root / "inventory" / "hosts.ini").write_text(
            "[zagros_obs_hosts]\nobs-a-dev-zagros-karbon router_role=A\n"
            "[zagros_hosts]\ncore-a-prod-zagros-karbon router_role=A\n"
            "[zagros_site:children]\nzagros_obs_hosts\nzagros_hosts\n")
        r, n = check_inventory(root / "inventory" / "hosts.ini", vocab)
        if r or n != 2:
            failures.append(f"group_vars directory layering: {r}")
    # the shipped example passes
    for inv in sorted(EXAMPLES.glob("*.ini")):
        r, _ = check_inventory(inv, vocab)
        if r:
            failures.append(f"{inv}: {r}")
    for f in failures:
        print(f"SELF-TEST FAIL: {f}")
    if failures:
        return 2
    print(f"check-machine-names --self-test: {len(SELF_TEST_BAD)} refusals and 3 passing inventories as expected")
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inventory", action="append", default=[], help="an INI inventory (repeatable)")
    ap.add_argument("--group-vars", help="the group_vars directory (default: the inventory's ../group_vars)")
    ap.add_argument("--vocabulary", default=str(DEFAULT_VOCAB), help="machine-names.yaml")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.self_test:
            return self_test()
        return run(a.inventory, a.vocabulary, a.group_vars)
    except InputError as e:
        print(f"check-machine-names: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
