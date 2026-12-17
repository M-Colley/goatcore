#!/usr/bin/env python3
"""Each management-host service joins only its own networks and publishes only the listed ports.

Hop 2 of docs/design/validated-encryption-every-hop.md and ADR 1323 decision 5:
the front door reaches each web service over a network only the two of them
join, a service that calls another has a network for that pair alone, and no
service publishes a port. ops/ci/frontdoor-networks.yaml lists every network,
its subnet and its members, and every port a service may publish with the
reason. This check holds the compose files to that list:

  - a service joins only networks that name it as a member, or `mgmt` while
    the list still names it there;
  - every member of a network joins it in some compose file, so the list
    cannot name a member that is not there (a network whose state is
    `declared` is listed ahead of its members and its compose declaration);
  - each network is declared with its own name, on its listed subnet, and
    `internal: true` unless it is a service's egress bridge;
  - a service publishes exactly the ports the list gives it;
  - the subnets are /28s inside the list's range and do not overlap;
  - a compose file outside ops/compose/mgmt-host that joins `mgmt` is on the
    list's files_not_yet_moved, which only shrinks.

Run: python3 ops/ci/check-frontdoor-networks.py  (exit 1 names each failure)
"""
from __future__ import annotations

import ipaddress
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "ops/ci/frontdoor-networks.yaml"
MGMT_HOST = ROOT / "ops/compose/mgmt-host"
KINDS = ("fd-", "pair-", "db-", "egress-")
VAR = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


def role_defaults(path: Path) -> dict:
    parts = path.relative_to(ROOT).parts
    if len(parts) > 3 and parts[:3] == ("ops", "ansible", "roles"):
        d = ROOT / "ops/ansible/roles" / parts[3] / "defaults/main.yml"
        if d.exists():
            try:
                return yaml.safe_load(d.read_text()) or {}
            except yaml.YAMLError:
                return {}
    return {}


def load_compose(path: Path) -> dict:
    """Parse a compose file or template, keeping every Jinja branch.

    Block tags are dropped, so both arms of an if are kept (a service named in
    either arm is checked). A line that is only an expression is dropped too: it
    renders whole YAML lines (a filter writing service keys), not a value. A `{{ var }}` the role's defaults give a plain string
    is replaced by it; any other expression becomes a placeholder.
    """
    text = path.read_text()
    if path.suffix == ".j2" or "{{" in text or "{%" in text:
        defaults = role_defaults(path)
        text = re.sub(r"\{#.*?#\}", "", text, flags=re.S)
        text = "\n".join(l for l in text.splitlines()
                          if not re.match(r"^\s*(\{%.*%\}|\{\{.*\}\})\s*$", l))
        text = re.sub(r"\{%.*?%\}", "", text)

        def sub(m: re.Match) -> str:
            v = defaults.get(m.group(1))
            return v if isinstance(v, str) and v and "{{" not in v else "JINJA"

        text = VAR.sub(sub, text)
        text = re.sub(r"\{\{.*?\}\}", "JINJA", text)
    return yaml.safe_load(text) or {}


def joined(svc: dict) -> list[str]:
    nets = svc.get("networks") or []
    return list(nets) if isinstance(nets, (list, dict)) else []


def net_name(doc: dict, key: str) -> str:
    decl = (doc.get("networks") or {}).get(key) or {}
    return str(decl.get("name") or key)


def candidate_files(record: dict) -> list[Path]:
    files = sorted(p for p in MGMT_HOST.iterdir()
                   if p.is_file() and re.search(r"\.ya?ml(\.j2)?$", p.name))
    others = sorted((ROOT / "ops/ansible").glob("roles/*/templates/*docker-compose*.j2"))
    others += sorted((ROOT / "ops/ansible/templates").glob("**/*docker-compose*.j2"))
    others += sorted(p for p in (ROOT / "ops/compose").glob("*/docker-compose*.yml")
                     if p.parent != MGMT_HOST)
    return files + [p for p in others if "/tests/" not in str(p)]


def check(record: dict, files: list[Path]) -> list[str]:
    errs: list[str] = []
    nets: dict = record.get("networks") or {}
    published: dict = record.get("published") or {}
    mgmt = record.get("mgmt") or {}
    mgmt_ok = set(mgmt.get("members") or []) | set(mgmt.get("not_yet_moved") or [])
    not_moved_files = set(record.get("files_not_yet_moved") or [])
    overlays = set(record.get("overlays_elsewhere") or [])
    rng = ipaddress.ip_network(record["range"])

    seen_subnets: list[tuple[str, ipaddress.IPv4Network]] = []
    for name, n in nets.items():
        if not name.startswith(KINDS):
            errs.append(f"{name}: a network's name starts with one of {', '.join(KINDS)}")
        sub = ipaddress.ip_network(n["subnet"])
        if sub.prefixlen != 28 or not sub.subnet_of(rng):
            errs.append(f"{name}: subnet {sub} is not a /28 inside {rng}")
        for other, osub in seen_subnets:
            if sub.overlaps(osub):
                errs.append(f"{name}: subnet {sub} overlaps {other}'s {osub}")
        seen_subnets.append((name, sub))
        members = n.get("members") or []
        if name.startswith("fd-") and "traefik" not in members:
            errs.append(f"{name}: a front-door network names traefik as a member")
        if name.startswith("egress-") and (len(members) != 1 or not n.get("egress")):
            errs.append(f"{name}: an egress bridge has one member and egress: true")
        if not name.startswith("egress-") and n.get("egress"):
            errs.append(f"{name}: only an egress- network may reach off the machine")
        if name.startswith("pair-"):
            ends = name[len("pair-"):].split("--")
            if len(ends) != 2 or sorted(ends) != ends or set(ends) != set(members):
                errs.append(f"{name}: a pair network is named pair-<a>--<b>, its two members in order")

    joins: dict[str, set[str]] = {n: set() for n in nets}
    declared: dict[str, list[str]] = {n: [] for n in nets}
    ports_of: dict[str, tuple[str, list[str]]] = {}
    placed: dict[str, list] = {}
    for path in files:
        rel = str(path.relative_to(ROOT))
        try:
            doc = load_compose(path)
        except yaml.YAMLError as e:
            raw = path.read_text()
            joins_mgmt = re.search(r'^\s+-\s+"?mgmt"?\s*$|name:\s*"?mgmt"?\s*$', raw, re.M)
            if path.parent == MGMT_HOST or joins_mgmt or any(n in raw for n in nets):
                errs.append(f"{rel}: does not parse once its Jinja is set aside: {str(e).splitlines()[0]}")
            continue
        if not isinstance(doc, dict):
            continue
        services = doc.get("services") or {}
        in_scope = path.parent == MGMT_HOST
        uses_mgmt = any(net_name(doc, k) == "mgmt" for s in services.values() if isinstance(s, dict)
                        for k in joined(s))
        uses_record = any(net_name(doc, k) in nets for s in services.values() if isinstance(s, dict)
                          for k in joined(s))
        if not in_scope and uses_mgmt and rel not in not_moved_files:
            errs.append(f"{rel}: joins mgmt; give each service its own networks in ops/ci/frontdoor-networks.yaml")
        if not in_scope and not uses_mgmt and rel in not_moved_files:
            errs.append(f"{rel}: no longer joins mgmt; take it off files_not_yet_moved")
        in_scope = in_scope or rel in overlays
        moved = in_scope or (uses_record and rel not in not_moved_files)
        for key, decl in (doc.get("networks") or {}).items():
            decl = decl or {}
            name = str(decl.get("name") or key)
            if name not in nets or decl.get("external"):
                continue
            declared[name].append(rel)
            want = nets[name]
            if name != key and decl.get("name") != name:
                errs.append(f"{rel}: network {key} is declared with name: {name}")
            if bool(decl.get("internal")) == bool(want.get("egress")):
                errs.append(f"{rel}: network {name} must {'not ' if want.get('egress') else ''}be internal: true")
            cfg = ((decl.get("ipam") or {}).get("config") or [{}])
            subnets = [c.get("subnet") for c in cfg if isinstance(c, dict)]
            if subnets != [want["subnet"]]:
                errs.append(f"{rel}: network {name} has subnet {subnets}, the list gives {want['subnet']}")
        for sname, svc in services.items():
            if not isinstance(svc, dict):
                continue
            for key in joined(svc):
                name = net_name(doc, key)
                if name in nets:
                    joins[name].add(sname)
                    if sname not in (nets[name].get("members") or []):
                        errs.append(f"{rel}: {sname} joins {name}, which does not name it")
                elif moved and name == "mgmt" and sname not in mgmt_ok:
                    errs.append(f"{rel}: {sname} joins mgmt; it joins only its own networks")
                elif moved and name != "mgmt" and name.startswith(KINDS):
                    errs.append(f"{rel}: {sname} joins {name}, which ops/ci/frontdoor-networks.yaml does not list")
            if svc.get("network_mode") and joined(svc):
                errs.append(f"{rel}: {sname} sets network_mode and networks")
            if moved:
                # A service that names neither joins the project's default network,
                # which every such service shares. Overlays merge, so it may be named
                # in any file of the project.
                placed.setdefault(sname, [rel, False])
                if svc.get("networks") or svc.get("network_mode"):
                    placed[sname][1] = True
                # Overlays of one project merge, so ports are summed per service.
                ports_of.setdefault(sname, (rel, []))[1].extend(str(p) for p in (svc.get("ports") or []))

    for sname, (rel, ok) in sorted(placed.items()):
        if not ok:
            errs.append(f"{rel}: {sname} names no networks, so it joins the project's default network; "
                        "give it its own, or network_mode: none")
    for sname, (rel, ports) in sorted(ports_of.items()):
        want = [str(p["port"]) for p in (published.get(sname) or [])]
        if ports != want:
            errs.append(f"{rel}: {sname} publishes {ports or 'nothing'}; the list gives {want or 'nothing'}")
    for name, n in nets.items():
        missing = set(n.get("members") or []) - joins[name]
        if missing and n.get("state") != "declared":
            errs.append(f"{name}: names {', '.join(sorted(missing))}, which no compose file joins to it")
        if not declared[name] and n.get("state") != "declared":
            errs.append(f"{name}: no compose file declares it (name, subnet, internal)")
    return errs


def main() -> int:
    record = yaml.safe_load(RECORD.read_text())
    errs = check(record, candidate_files(record))
    for e in errs:
        print(f"FAIL {e}")
    if not errs:
        print(f"ok: every compose service matches ops/ci/frontdoor-networks.yaml ({len(record['networks'])} networks)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
