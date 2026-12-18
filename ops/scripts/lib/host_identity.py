#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Which hosts answer, and whether each is the inventory host it should be.

    host_identity.py mesh --ansible-dir D --groups "g1 g2" [--node H]
        Asks every host of the groups (or the one node) for a connection at the
        address the mesh inventory gives it. Prints one line:
        "all<TAB>addr:port ..." | "some<TAB>silent hosts" | "none<TAB>hosts" |
        "norows<TAB>" (the mesh inventory has no address for these groups).
        With no nc on PATH no host can be asked: "none<TAB>hosts", and the
        driver goes on to the door or direct ssh.

    host_identity.py confirm --group G [--node H] [--write-role R --group-vars D]
                             [--wrap W --profile P] -- <-i inventory ...>
        Run from ops/ansible. Reads /etc/hostname on each host over the inventory
        given, the transport about to be used, and compares it with the
        inventory name (mgmt-host-baseline.yml sets one from the other).
        --write-role is the component's placement (a router_role letter, or
        host:<group variable>): the hosts it does not name do not carry the
        component. Prints "<verdict><TAB>host<TAB>words" for each host:
          ok      confirmed, and it carries the component
          other   confirmed, and it does not carry it
          wrong   it answered with another name, or its name could not be read
          down    no answer, and it carries the component
          away    no answer, and it does not carry it; or not built yet, and it
                  does not carry it
          unbuilt not asked: it carries it, and it is not built yet: its address
                  is the placeholder TBD_..., and nothing else counts as that.
                  A host not built yet is never asked for its name.
        Exit 0: none is wrong or down; 1: one is wrong; 2: the check could not
        run; 3: the group has no host in these inventories; 4: one is down and
        none is wrong.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

MARK = "GBNAME"
READ = 'echo "%s $(head -n 1 /etc/hostname)"' % MARK


def placeholder(addr):
    """Whether an address is the inventory's mark for a host that is not built yet."""
    return re.fullmatch(r"TBD_[A-Za-z0-9_]+", addr) is not None


def members(children, hosts, group):
    """The hosts of a group and of its child groups, in order."""
    out, seen, todo = [], set(), [group]
    while todo:
        g = todo.pop(0)
        if g in seen:
            continue
        seen.add(g)
        out += hosts.get(g, [])
        todo += children.get(g, [])
    return list(dict.fromkeys(out))  # a host listed twice counts once


def read_ini(path):
    """(group -> hosts, group -> child groups, host -> its variables)."""
    hosts, children, hostvars = {}, {}, {}
    section, kind = "", ""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return hosts, children, hostvars
    for line in lines:
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        m = re.match(r"\[([^\]:]+)(?::(\w+))?\]", line)
        if m:
            section, kind = m.group(1), m.group(2) or "hosts"
            continue
        word = line.split()[0]
        if kind == "children":
            children.setdefault(section, []).append(word)
        elif kind == "hosts" and section:
            hosts.setdefault(section, []).append(word)
            hostvars.setdefault(word, {}).update(re.findall(r"(ansible_host|ansible_port|router_role)=[\"']?([^\s\"']+)", line))
    return hosts, children, hostvars


def answers(addr, port):
    return subprocess.run(["nc", "-z", "-w", "3", addr, port], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0


def mesh(a):
    inv = os.path.join(a.ansible_dir, "inventory")
    base = read_ini(os.path.join(inv, "mgmt-hosts.ini"))
    over = read_ini(os.path.join(inv, "mgmt-hosts-mesh.ini"))
    # Both files are loaded on the mesh, the mesh one last, so its address wins.
    hosts = {g: base[0].get(g, []) + over[0].get(g, []) for g in {**base[0], **over[0]}}
    children = {g: base[1].get(g, []) + over[1].get(g, []) for g in {**base[1], **over[1]}}
    want = []
    for g in a.groups.split():
        in_group = members(children, hosts, g)
        want += in_group if a.node else placed(in_group, {h: {**base[2].get(h, {}), **over[2].get(h, {})} for h in in_group},
                                               a.write_role, g, a.group_vars)
    want = list(dict.fromkeys(want))
    if a.node:
        want = [h for h in want if h == a.node]
    # A host with no address, or not built yet, cannot be asked here; `confirm`
    # reports it.
    probe, on_mesh = [], False
    for h in want:
        v = {**base[2].get(h, {}), **over[2].get(h, {})}
        addr = v.get("ansible_host", "")
        if not addr or placeholder(addr):
            continue
        on_mesh = on_mesh or "ansible_host" in over[2].get(h, {})
        probe.append((h, addr, v.get("ansible_port", "22")))
    if not on_mesh:
        print("norows\t")
        return 0
    if shutil.which("nc") is None:
        print("host_identity: nc is not on PATH, so no host was asked on the mesh", file=sys.stderr)
        print("none\t" + " ".join(p[0] for p in probe))
        return 0
    with ThreadPoolExecutor(max_workers=min(32, len(probe))) as pool:
        up = list(pool.map(lambda p: answers(p[1], p[2]), probe))
    silent = [p[0] for p, ok in zip(probe, up) if not ok]
    if not silent:
        print("all\t" + " ".join("%s:%s" % (p[1], p[2]) for p in probe))
    else:
        print("%s\t%s" % ("some" if any(up) else "none", " ".join(silent)))
    return 0


# What ansible says with UNREACHABLE when the host did answer: a refused login, or a
# full or read-only disk.
ANSWERED = re.compile(r"Permission denied|Too many authentication failures|Authentication failure"
                      r"|Failed to create temporary directory|No space left on device")


def names(text):
    """host -> the name it gave, from ansible's one-line output; None for a host that
    answered and whose name could not be read. A host that did not answer is not in it.

    ansible adds " (stderr) ..." to the line when the remote shell warns. It also says
    UNREACHABLE of a host that answered and then refused the login or could not make
    ansible's temporary directory (ANSWERED). Its words can run over several lines."""
    out, silent = {}, None
    for line in text.splitlines():
        m = re.match(r"(\S+) \| (?:CHANGED|SUCCESS)\b.*?\b%s ?(\S*?)(?: \(stderr\).*)?\s*$" % MARK, line)
        if m:
            out[m.group(1)], silent = m.group(2) or None, None
            continue
        m = re.match(r"(\S+) \| ([A-Z]+)", line)
        if m:
            silent = m.group(1) if m.group(2) == "UNREACHABLE" else None
            if not silent:
                out.setdefault(m.group(1), None)
        if silent and ANSWERED.search(line):
            out.setdefault(silent, None)
    return out


def carriers(hosts, hostvars, role, group, group_vars):
    """The hosts that carry a component placed by `role`, as deploy-component.sh's
    verification splits them. A placement that cannot be read leaves every host in."""
    if not role:
        return hosts
    if not role.startswith("host:"):
        return [h for h in hosts if str((hostvars.get(h) or {}).get("router_role", "A")).upper() == role.upper()]
    import yaml
    value = None
    for f in sorted(glob.glob(os.path.join(group_vars, group, "*.yml"))) + [os.path.join(group_vars, "all.yml")]:
        if os.path.basename(os.path.dirname(f)) != group and value is not None:
            break
        try:
            with open(f, encoding="utf-8") as fh:
                d = yaml.safe_load(fh)
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(d, dict) and role[5:] in d:
            value = d[role[5:]]
    value = value.strip() if isinstance(value, str) else ""
    return [value] if value in hosts else hosts


def placed(hosts, hostvars, role, group, group_vars):
    """carriers(), from the inventory files alone: a host whose router_role they do not
    give is kept, and so is every host when none would be left."""
    unknown = [] if role.startswith("host:") else [h for h in hosts if "router_role" not in hostvars[h]]
    carry = set(carriers(hosts, hostvars, role, group, group_vars)) | set(unknown)
    return [h for h in hosts if h in carry] or hosts


def judge(expected, got, carry, unbuilt):
    out = []
    for h in expected:
        if h in unbuilt:
            out.append(("unbuilt" if h in carry else "away", h, "not built yet: its address is %s" % unbuilt[h]))
        elif h in got:
            if got[h] == h:
                out.append(("ok" if h in carry else "other", h, "confirmed: /etc/hostname names it"))
            elif got[h] is None:
                out.append(("wrong", h, "NOT confirmed: it answered, but its name could not be read"))
            else:
                out.append(("wrong", h, "NOT confirmed: the host that answered is named %s" % got[h]))
        elif h in carry:
            out.append(("down", h, "NOT confirmed: no answer when its name was read"))
        else:
            out.append(("away", h, "no answer; it does not carry this component"))
    return out


def confirm(a):
    wrap = [a.wrap, a.profile, "--"] if a.wrap else []
    env = dict(os.environ, OBJC_DISABLE_INITIALIZE_FORK_SAFETY="YES")

    def run(words):
        return subprocess.run(wrap + words, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, check=False)

    try:
        listed = run(["ansible-inventory", *a.inventory, "--list"])
        if listed.returncode != 0:
            print("host_identity: ansible-inventory failed (exit %d)" % listed.returncode, file=sys.stderr)
            return 2
        inv = json.loads(listed.stdout)
        groups = {g: e for g, e in inv.items() if g != "_meta" and isinstance(e, dict)}
        expected = members({g: e.get("children") or [] for g, e in groups.items()},
                           {g: e.get("hosts") or [] for g, e in groups.items()}, a.group)
        if not expected:
            return 3
        in_group = expected
        if a.node:
            if a.node not in expected:
                print("wrong\t%s\tNOT confirmed: not a host of %s in the loaded inventories" % (a.node, a.group))
                return 1
            expected = [a.node]
        hostvars = (inv.get("_meta") or {}).get("hostvars") or {}
        address = {h: str((hostvars.get(h) or {}).get("ansible_host", "")) for h in expected}
        unbuilt = {h: v for h, v in address.items() if placeholder(v)}
        built = [h for h in expected if h not in unbuilt]
        said = ""
        if built:
            read = run(["ansible", *a.inventory, ",".join(built), "-m", "shell", "-a", READ, "-o"])
            said = read.stdout
            # ansible exits non-zero for a host that failed or did not answer, and
            # names that host. Non-zero with no host named: the read itself did not run.
            if read.returncode != 0 and not re.search(r"^\S+ \| [A-Z]+", said, re.M):
                sys.stderr.write(said)
                print("host_identity: ansible failed (exit %d) and named no host" % read.returncode, file=sys.stderr)
                return 2
    except (OSError, ValueError, AttributeError) as e:
        print("host_identity: %s" % e, file=sys.stderr)
        return 2
    sys.stderr.write(said)  # what ansible said, for the caller's log
    verdicts = judge(expected, names(said),
                     carriers(in_group, hostvars, a.write_role, a.group, a.group_vars), unbuilt)
    for v in verdicts:
        print("\t".join(v))
    said = {v[0] for v in verdicts}
    return 1 if "wrong" in said else 4 if "down" in said else 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb", required=True)
    m = sub.add_parser("mesh")
    m.add_argument("--ansible-dir", required=True)
    m.add_argument("--groups", required=True)
    m.add_argument("--node", default="")
    m.add_argument("--write-role", default="")
    m.add_argument("--group-vars", default="")
    c = sub.add_parser("confirm")
    c.add_argument("--group", required=True)
    c.add_argument("--node", default="")
    c.add_argument("--write-role", default="")
    c.add_argument("--group-vars", default="")
    c.add_argument("--wrap", default="")
    c.add_argument("--profile", default="")
    # What follows -- is the inventory's own words (-i file ...).
    at = argv.index("--") if "--" in argv else len(argv)
    a = ap.parse_args(argv[:at])
    if a.verb == "confirm":
        a.inventory = argv[at + 1:]
        if not a.inventory:
            ap.error("confirm needs the inventory after --")
        return confirm(a)
    return mesh(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
