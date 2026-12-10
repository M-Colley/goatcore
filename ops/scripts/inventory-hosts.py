#!/usr/bin/env python3
"""Print the hosts in one ansible inventory group, one per line.

Small on purpose. It exists so a driver's --plan output stays readable: an
inline heredoc in a phase command turns the plan — which is the thing a reviewer
reads before running anything — into a wall of Python.

Prints nothing and exits 0 when the group does not exist, because "this site has
no hosts yet" is the normal state before a standup's first phase, not an error.
With --require it exits 1 instead: standup runs it that way before each play it
limits to the founder, when the hosts must be there (GB-355).

With --first-host SITE it prints the site's first host as one ansible limit: the
host of the group whose inventory line declares router_role=A (how ADR 1282 names
a core pair, and how a goatlite's one box is declared), else, when no host
declares it, the hosts named mgmt-<SITE>-01*. Standup passes that to `-l` for the
plays that run on a founder's first host alone.
"""
import argparse
import fnmatch
import getpass
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def default_user() -> str:
    """The account this project reaches a machine as: deploy.ssh_user in
    ops/goatbuilder/goatbuilder.yaml, else the login name, which is what ssh
    itself uses."""
    try:
        lines = (REPO / "ops/goatbuilder/goatbuilder.yaml").read_text().splitlines()
    except OSError:
        lines = []
    inside = False
    for line in lines:
        if line[:1] not in ("", " ", "\t", "#"):
            inside = line.rstrip() == "deploy:"
        elif inside and line.strip().startswith("ssh_user:"):
            value = line.split(":", 1)[1].split("#", 1)[0].strip().strip("'\"")
            if value:
                return value
    return getpass.getuser()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("group", nargs="+", help="one or more inventory groups; hosts across all are printed")
    # A group is not tied to one file. `zagros_hosts` lives in mgmt-hosts.ini,
    # peering groups in peering-edges.ini, and several groups appear in more than
    # one (a mesh-override inventory is loaded AFTER the SSM one on purpose).
    # Assuming a single file is how this returns nothing and reads as "no hosts".
    ap.add_argument("--inventory", action="append", default=None,
                    help="an inventory file; repeatable. Default: every *.ini in "
                         "ops/ansible/inventory/")
    ap.add_argument("--ssh-target", action="store_true",
                    help="print `user@ansible_host` per host instead of the name "
                         "(user from ansible_user=, else --user); a host with no "
                         "ansible_host= is skipped. For tools that need a reachable "
                         "address, e.g. the Forgejo bot mint in goat-standup.sh")
    ap.add_argument("--user", default=default_user(),
                    help="ssh user when the inventory line carries no ansible_user=")
    ap.add_argument("--host", default=None,
                    help="print this one host only, when a group lists it")
    # A play limited with `-l <pattern>` runs on the hosts of its target group
    # that the pattern selects. When none is selected but another inventory
    # host matches, ansible prints "skipping: no hosts matched" and exits 0
    # having done nothing, so standup checks the limit first (GB-355).
    ap.add_argument("--match", default=None, metavar="PATTERN",
                    help="print only the hosts this ansible limit selects: shell "
                         "globs, several joined by ':'")
    ap.add_argument("--first-host", default=None, metavar="SITE",
                    help="print only the site's first host, as one ansible limit "
                         "(names joined by ':'): the host whose line declares "
                         "router_role=A, else the hosts named mgmt-SITE-01*")
    ap.add_argument("--require", default=None, metavar="CODE",
                    help="exit 1, printing '<CODE>: ...' on stderr, when no host "
                         "is printed")
    a = ap.parse_args()
    if a.first_host is not None and (a.match is not None or a.ssh_target):
        ap.error("--first-host prints a limit of host names: not with --match or --ssh-target")

    files = ([Path(x) for x in a.inventory] if a.inventory
             else sorted((REPO / "ops/ansible/inventory").glob("*.ini")))

    # Hand-rolled rather than configparser: ansible inventories carry
    # `name key=value` lines that configparser reads as a key with a value, and
    # `[group:children]` sections it has no notion of.
    out = []
    roles = {}  # host -> the router_role its inventory line declares
    group_user = None
    for f in files:
        if not f.is_file():
            continue
        want = False
        gvars = False
        for line in f.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("["):
                # `[g:children]` and `[g:vars]` list groups and variables, not
                # hosts; only the bare section is a host list. The `:vars`
                # section is read for ONE key, ansible_user, because a group
                # commonly sets its ssh user there rather than per host line.
                sec = line[1:-1].strip()
                want = sec in a.group
                gvars = sec in {f"{g}:vars" for g in a.group}
                continue
            if gvars and line.startswith("ansible_user="):
                group_user = line.split("=", 1)[1].strip().strip('"')
                continue
            if want:
                parts = line.split()
                host = parts[0]
                if not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
                    continue
                if a.host and host != a.host:
                    continue
                for p in parts[1:]:
                    if p.startswith("router_role="):
                        roles[host] = p.split("=", 1)[1].strip("'\"")
                if a.ssh_target:
                    kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
                    addr = kv.get("ansible_host", "").strip('"')
                    if not addr or addr.startswith("TBD_"):
                        continue
                    # A later inventory file (the mesh override) wins, as it does
                    # for ansible: replace an earlier target for the same host.
                    tgt = f"{kv.get('ansible_user', group_user or a.user)}@{addr}"
                    out = [o for o in out if not o.startswith(f"{host} ")]
                    out.append(f"{host} {tgt}")
                elif host not in out:
                    out.append(host)
    if a.match is not None:
        pats = [p for p in a.match.split(":") if p]
        out = [o for o in out if any(fnmatch.fnmatchcase(o.split(" ", 1)[0], p) for p in pats)]
    if a.first_host is not None:
        declared = [o for o in out if roles.get(o) == "A"]
        out = declared or [o for o in out if fnmatch.fnmatchcase(o, f"mgmt-{a.first_host}-01*")]
    if a.ssh_target:
        out = [o.split(" ", 1)[1] for o in out]
    if not out and a.require:
        where = ", ".join(str(f) for f in files)
        groups = " ".join(f"[{g}]" for g in a.group)
        if a.first_host is not None:
            print(f"{a.require}: no host of {groups} declares router_role=A, and none is named "
                  f"'mgmt-{a.first_host}-01*', in {where}, so the play would run on nothing and "
                  f"report success. Declare router_role=A on the site's first host's line, then "
                  f"re-run.", file=sys.stderr)
            return 1
        what = f"the limit '{a.match}' selects no host of {groups}" if a.match is not None else f"no host in {groups}"
        print(f"{a.require}: {what} in {where}, so the play would run on nothing and report "
              f"success. Name the host in the group as the limit expects, then re-run.", file=sys.stderr)
        return 1
    print((":" if a.first_host is not None else "\n").join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
