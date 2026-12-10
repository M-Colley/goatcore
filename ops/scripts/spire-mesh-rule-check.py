#!/usr/bin/env python3
"""spire-mesh-rule-check.py: does the live NetBird policy limit a site's mesh
attestation path as ADR 1164 requires? (GB-491)

A site may publish its SPIRE server's attestation port on the server's mesh
address (spire_server_bind_on_mesh) for a network-jump machine that shares no
LAN with it. join-node runs this check against the LIVE policy, before the
machine attests, and passes only when:

  (a) an enabled accept rule has, as sources, this site's network-jump peers
      alone, and as destination this site's SPIRE server peer alone; no rule
      that reaches the server on the port names the program-wide NETWORK-JUMP
      or INFRA group; and no other peer reaches the server on the port;
  (b) that rule is tcp, the port alone (no other port, no range), and one-way;
      and no rule reaches toward a network-jump peer (GB-431 stands).

With --absent, for a site whose switch is off, it passes only when no enabled
accept rule lets this site's network-jump peers reach the server on the port:
turning the switch off removes the rule as well as the bind (c).

    spire-mesh-rule-check.py SITE --url https://<mgmt> --token-env VAR
        [--ca-site FOUNDER] --jump-group <group> --server-host <host>
        [--inventory-dir inventory] --inventory <file> [--inventory ...] [--port 8081] [--absent]

This site's network-jump peers are every host of --jump-group in the
inventories the play is given (--inventory, repeated), and the server the host
--server-host, each by the mesh address phase 12 recorded in
<inventory-dir>/mgmt-hosts-mesh.ini; a host of the group with none recorded,
a named inventory that is not plain INI, or a [group:children] section in one
leaves the check undecided. (--jump-ip and --server-ip give the addresses
directly instead.) Peers are matched by their mesh address. Read-only: three
GETs (/api/peers, /api/groups, /api/policies), verified against the system
store and the root of --ca-site (the management's own site; SITE by default).
The token is read from the environment variable named by --token-env; it is
never an argument and never printed.

Exit 0 = the rule is as required (or, with --absent, gone), 1 = it is not (GB-491), 2 = could not decide
(no token, an API error, an address no peer holds or none recorded, a group the API does not list).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROGRAM_WIDE = {"NETWORK-JUMP", "INFRA"}


class Undecided(Exception):
    """What the policy or the inventory leaves the check unable to decide."""


def _ini_hosts(path: Path):
    """(section, host, ansible_host) for each host line of an INI inventory."""
    section = ""
    for raw in path.read_text().splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            section = line.strip("[]").strip()
            continue
        if ":" in section:
            continue
        parts = line.split()
        kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        yield section, parts[0], kv.get("ansible_host", "").strip("'\"")


def addresses(inv_dir: Path, inventories, group: str, server_host: str):
    """The mesh addresses of every host of `group`, as the play's own
    `inventories` hold it, and of `server_host`, as
    `inv_dir`/mgmt-hosts-mesh.ini records them."""
    inventories = [Path(i) for i in inventories]
    if not inventories:
        raise Undecided(f"no inventory is named, so the hosts of {group} cannot be read")
    # Ansible also takes members through [group:children] and from YAML, JSON
    # or TOML inventories; this check reads only hosts listed directly, so a
    # group it cannot read whole is left undecided rather than judged short.
    other = [i.name for i in inventories if i.suffix != ".ini"]
    if other:
        raise Undecided(f"the play is given an inventory that is not plain INI ({', '.join(other)}), so the hosts of "
                        f"{group} cannot all be read; list them in INI files only")
    missing_files = [str(i) for i in inventories if not i.is_file()]
    if missing_files:
        raise Undecided(f"the play's inventory {', '.join(missing_files)} is not there, so the hosts of {group} cannot all be read")
    for f in inventories:
        for raw in f.read_text().splitlines():
            if raw.strip().replace(" ", "") == f"[{group}:children]":
                raise Undecided(f"{f.name} gives {group} child groups, whose hosts this check does not resolve; "
                                f"list every network-jump machine of the site directly under [{group}]")
    names = []
    for f in inventories:
        for section, host, _ in _ini_hosts(f):
            if section == group and host not in names:
                names.append(host)
    mesh_file = inv_dir / "mgmt-hosts-mesh.ini"
    recorded = {}
    if mesh_file.is_file():
        for _, host, addr in _ini_hosts(mesh_file):
            if addr and not addr.startswith("TBD_"):
                recorded[host] = addr
    if not names:
        raise Undecided(f"no host of {group} is in the inventory")
    missing = [h for h in [*names, server_host] if h not in recorded]
    if missing:
        raise Undecided(f"{mesh_file} records no mesh address for {', '.join(missing)}; every network-jump "
                        "machine of the site and its SPIRE server are judged, so each must be enrolled and recorded")
    return [recorded[h] for h in names], recorded[server_host]


def _tls_context(site: str):
    """The system store, plus the goatnet's own root when the checkout holds it
    (as netbird-policy-posture.py). Verification is never turned off."""
    import ssl
    ctx = ssl.create_default_context()
    ca = REPO / "ops/enrollment/ca" / site / "root-cert.pem"
    if ca.is_file():
        ctx.load_verify_locations(cafile=str(ca))
    return ctx


def get(url: str, token: str, site: str = ""):
    req = urllib.request.Request(url, headers={"Authorization": f"Token {token}",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30, context=_tls_context(site)) as r:
        return json.load(r)


def _id(x):
    return x.get("id") if isinstance(x, dict) else x


def _covers(r: dict, port: int) -> bool:
    """Whether the rule admits tcp to `port`."""
    proto = (r.get("protocol") or "all").lower()
    if proto not in ("tcp", "all"):
        return False
    ports = [str(p) for p in (r.get("ports") or [])]
    ranges = r.get("port_ranges") or []
    if not ports and not ranges:
        return True
    if str(port) in ports:
        return True
    return any(int(g.get("start", 0)) <= port <= int(g.get("end", 0)) for g in ranges)


def _resolver(peers, groups):
    """A function from a rule's group references (and resource) to mesh addresses."""
    ip_of = {p["id"]: p.get("ip", "") for p in peers}
    group = {g["id"]: g for g in groups}

    def ips(refs, resource=None):
        out = set()
        for ref in refs or []:
            g = group.get(_id(ref))
            if g is None:
                raise Undecided(f"a rule names the group {_id(ref)}, which /api/groups does not list")
            out |= {ip_of.get(_id(p), "") for p in g.get("peers") or []}
        if resource and resource.get("type") == "peer":
            out.add(ip_of.get(resource.get("id"), ""))
        return out - {""}
    return ips


def _accept_rules(policies):
    """(where, rule) for each enabled accept rule of an enabled policy."""
    for pol in policies:
        # A rule or policy without the key counts as on: the cautious reading.
        if not pol.get("enabled", True):
            continue
        for r in pol.get("rules") or []:
            if r.get("enabled", True) and r.get("action") == "accept":
                yield f"rule '{r.get('name', '')}' of policy '{pol.get('name', '')}'", r


def judge_absent(peers, groups, policies, jump_ips, server_ip, port=8081) -> list[str]:
    """With the switch off: each rule still letting a network-jump peer reach
    the server on the port; empty when the rule is gone."""
    ips, jump = _resolver(peers, groups), set(jump_ips)
    problems = []
    for where, r in _accept_rules(policies):
        src = ips(r.get("sources"), r.get("sourceResource"))
        dst = ips(r.get("destinations"), r.get("destinationResource"))
        reaches = (src & jump and server_ip in dst) or (r.get("bidirectional") and dst & jump and server_ip in src)
        if reaches and _covers(r, port):
            problems.append(f"{where} still lets this site's network-jump peers reach the SPIRE server "
                            f"{server_ip} on tcp {port}, while spire_server_bind_on_mesh is off")
    return problems


def judge(peers, groups, policies, jump_ips, server_ip, port=8081) -> list[str]:
    """The problems with the live policy; empty when the path is as required."""
    group = {g["id"]: g for g in groups}
    ips = _resolver(peers, groups)

    def names(refs):
        return {group[_id(ref)]["name"] for ref in refs or [] if _id(ref) in group}

    jump = set(jump_ips)
    problems, good = [], []
    for where, r in _accept_rules(policies):
        src = ips(r.get("sources"), r.get("sourceResource"))
        dst = ips(r.get("destinations"), r.get("destinationResource"))
        both = src | dst if r.get("bidirectional") else dst
        # (b) nothing reaches toward a network-jump peer.
        toward = sorted(both & jump)
        if toward:
            problems.append(f"{where} reaches toward the network-jump peer(s) {', '.join(toward)}; "
                            "nothing may reach NETWORK-JUMP (GB-431)")
        reach_server = server_ip in (src | dst if r.get("bidirectional") else dst)
        # (b) the jump peers reach the server on tcp on the port alone, however
        # the reach is split across rules.
        jump_to_server = (src & jump and server_ip in dst) or (r.get("bidirectional") and dst & jump and server_ip in src)
        if jump_to_server and not _covers(r, port):
            problems.append(f"{where} gives this site's network-jump peers more reach to the SPIRE server "
                            f"{server_ip} than tcp {port}; the attestation rule is the only one between them")
        if not (reach_server and _covers(r, port)):
            continue
        # (a) whatever reaches the server's port is scoped to this site.
        wide = sorted((names(r.get("sources")) | names(r.get("destinations"))) & PROGRAM_WIDE)
        if wide:
            problems.append(f"{where} names the program-wide group(s) {', '.join(wide)}; the rule is "
                            "scoped to this site's network-jump and SPIRE server peers")
        others = sorted((src | (dst if r.get("bidirectional") else set())) - jump - {server_ip})
        if others:
            problems.append(f"{where} lets {', '.join(others)}, not this site's network-jump peers, "
                            f"reach the SPIRE server {server_ip} on tcp {port}")
        if src and src <= jump and dst == {server_ip} and not wide:
            if r.get("bidirectional"):
                problems.append(f"{where} is bidirectional; the attestation rule is one-way")
            elif (r.get("protocol") or "").lower() != "tcp" or [str(p) for p in r.get("ports") or []] != [str(port)] \
                    or r.get("port_ranges"):
                problems.append(f"{where} must admit tcp {port} alone (no other port, no range, no other protocol)")
            else:
                good.append(where)
        elif src and src <= jump and not wide and dst != {server_ip}:
            extra = sorted(dst - {server_ip})
            problems.append(f"{where} reaches {', '.join(extra)} beside the SPIRE server {server_ip}; "
                            "its destination is the server peer alone")
    if not good and not problems:
        problems.append(f"no enabled rule admits this site's network-jump peers ({', '.join(sorted(jump))}) "
                        f"to the SPIRE server {server_ip} on tcp {port}, one-way")
    elif not good:
        problems.append(f"no enabled rule admits this site's network-jump peers ({', '.join(sorted(jump))}) "
                        f"to the SPIRE server {server_ip} on tcp {port} alone, one-way")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("site")
    ap.add_argument("--url", required=True, help="the management API base, https://<mgmt>")
    ap.add_argument("--token-env", required=True, help="the environment variable holding the API token")
    ap.add_argument("--ca-site", default="", help="the site whose root verifies the management (default: SITE)")
    ap.add_argument("--jump-group", help="the site's network-jump group: every host of it is a jump peer")
    ap.add_argument("--server-host", help="the SPIRE server's inventory host")
    ap.add_argument("--inventory-dir", default="inventory", help="where mgmt-hosts-mesh.ini is")
    ap.add_argument("--inventory", action="append", default=[],
                    help="an inventory the play is given (repeat): the group's hosts are read from these alone")
    ap.add_argument("--server-bind-ip", default="", help="the mesh address the server binds (mesh_ip_a); must be the recorded one")
    ap.add_argument("--jump-ip", action="append", default=[], help="a network-jump machine's mesh address")
    ap.add_argument("--server-ip", default="", help="the SPIRE server's mesh address")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--absent", action="store_true",
                    help="the switch is off: pass only when no rule lets the network-jump peers reach the port")
    a = ap.parse_args()
    head = f"GB-491: {a.site}'s mesh attestation path"
    if a.jump_group or a.server_host:
        if not (a.jump_group and a.server_host) or a.jump_ip or a.server_ip:
            ap.error("give --jump-group with --server-host, or --jump-ip with --server-ip")
        try:
            a.jump_ip, a.server_ip = addresses(Path(a.inventory_dir), a.inventory, a.jump_group, a.server_host)
        except Undecided as e:
            print(f"{head}: undecided, {e}", file=sys.stderr)
            return 2
    elif not (a.jump_ip and a.server_ip):
        ap.error("give --jump-group with --server-host, or --jump-ip with --server-ip")
    if a.server_bind_ip and a.server_bind_ip != a.server_ip:
        print(f"{head}: undecided, the server binds {a.server_bind_ip} (mesh_ip_a) and its recorded mesh address is "
              f"{a.server_ip}; rules are judged toward the address it listens on, so the two must agree", file=sys.stderr)
        return 2
    ca_site = a.ca_site or a.site
    token = os.environ.get(a.token_env, "")
    if not token:
        print(f"{head}: undecided, ${a.token_env} is empty; nothing was read", file=sys.stderr)
        return 2
    base = a.url.rstrip("/")
    try:
        peers = get(f"{base}/api/peers", token, ca_site)
        groups = get(f"{base}/api/groups", token, ca_site)
        policies = get(f"{base}/api/policies", token, ca_site)
    except Exception as e:  # noqa: BLE001 - any read failure is undecided, not clean
        print(f"{head}: undecided, reading {base} failed: {type(e).__name__}", file=sys.stderr)
        return 2
    held = {p.get("ip") for p in peers}
    missing = [ip for ip in [*a.jump_ip, a.server_ip] if ip not in held]
    if missing:
        print(f"{head}: undecided, no NetBird peer holds {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        problems = (judge_absent if a.absent else judge)(peers, groups, policies, a.jump_ip, a.server_ip, a.port)
    except Undecided as e:
        print(f"{head}: undecided, {e}", file=sys.stderr)
        return 2
    if a.absent:
        if problems:
            print(f"{head} is still open with spire_server_bind_on_mesh off:", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            print("Remove the rule from ops/warrant/rule-intents/ and apply it, or turn the switch back on.",
                  file=sys.stderr)
            return 1
        print(f"{a.site}: no rule lets the network-jump peers reach {a.server_ip} on tcp {a.port}")
        return 0
    if problems:
        print(f"{head} is not limited as ADR 1164 requires:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("Declare the one-way rule from this site's network-jump group to its SPIRE server peer, tcp "
              f"{a.port} alone, in ops/warrant/rule-intents/, apply it, and remove any rule named above; "
              "or turn spire_server_bind_on_mesh off and declare a LAN address.", file=sys.stderr)
        return 1
    print(f"{a.site}: the mesh attestation path is one rule, this site's network-jump peers to "
          f"{a.server_ip} on tcp {a.port}, one-way; nothing else reaches it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
