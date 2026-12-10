#!/usr/bin/env python3
"""standup-mesh-record.py — phase 8, second step: record the mesh IPs the hosts
got and re-mint the router certificate against them.

mesh-enroll-host.yml (phase 8, first step) enrols each of a site's mgmt hosts
and writes one JSON object {inventory host: mesh IP} on the operator machine.
This reads it and, for the site's hosts in inventory order:

  1. group_vars/<site>_hosts/vars.yml: mesh_ip_a = the first host's IP,
     mesh_ip_b = the second's (a pair). The same two addresses go into
     group_vars/<site>_obs_hosts/vars.yml as core_mesh_ip_a / core_mesh_ip_b,
     where that file exists: the obs hosts scrape the core machines there. The cert manifest's mesh-IP SAN
     placeholders resolve from these (mint-site-certs.sh, F-544).
  2. inventory/mgmt-hosts-mesh.ini: each host's line in [<site>_hosts] gets
     ansible_host=<mesh IP>. A host with no line there keeps its current
     transport; the step says so and adds none (which door a run uses is the
     site's choice, not this step's). With --add-missing it adds the line
     (and the group's section, and the file): join-node passes it, since it
     reaches the node at its mesh address from phase 12 on.
  2b. inventory/doors.yaml, the door registry: each host's mesh_ip under its
     goatnet's door (a joiner's under its founder's, join_founder_site). With
     --add-missing a host the door does not list gains its entry there, with
     gv_group <group>. No registry, or no door for the site or its founder,
     is left as it is.
  3. the cert manifest's router leaf: a literal SAN equal to the previous
     mesh_ip_a / mesh_ip_b is replaced with the new one.
  4. when anything above changed, or the router pair is missing: the router
     pair is deleted from the leaves directory and re-minted with
     `mint-site-certs.sh <site> --only router`.

Idempotent: a second run with the same IPs changes nothing and mints nothing.

mesh_ip_a and mesh_ip_b follow each host's place in the site's inventory, not
its place in the IP file, so recording one node that joins a site already
running (join-node phase 10) never moves another host's address. With
--group <group>, a node of another class (obs, breakglass, network-jump) at the
site, the site's mesh_ip_a/b and the router leaf are left alone: they belong to
the site's core pair. Its mesh inventory line is set, and so is mesh_ip_a (the
group's first host) or mesh_ip_b (its second) in group_vars/<group>/vars.yml
where that file already declares the key; a key the file does not declare is
not added. join-node phase 12 refuses a TBD_ value left in the node's group. With --no-mint and no cert manifest,
nothing about the certificate is done, and that is not a refusal.

usage: standup-mesh-record.py <site> --ips <file> [--group <group>] [--add-missing] [--no-mint] [--repo <dir>]
exit:  0 recorded · 1 refused (an IP file that names no site host, or a mint failure)
"""
import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
try:
    import standup_written  # what this step wrote, for the source-of-record check
except ImportError:  # a tree that carries this script without its lib: record nothing
    standup_written = None


def record_written(repo, paths):
    if standup_written is not None:
        try:
            standup_written.record(repo, paths)
        except OSError:
            pass  # the record helps a later check; it never fails the step
CGNAT = ipaddress.ip_network("100.64.0.0/10")


def site_hosts(repo, group):
    """The group's hosts in inventory order (ops/scripts/inventory-hosts.py)."""
    out = subprocess.run([sys.executable, str(repo / "ops/scripts/inventory-hosts.py"), group],
                         capture_output=True, text=True).stdout
    return [h.strip() for h in out.splitlines() if h.strip()]


def set_gv(text, key, value, note):
    """Set `key: "value"` in a group_vars file's text: replace the first
    top-level line for key, else append one. Returns (text, previous value)."""
    pat = re.compile(rf'^{re.escape(key)}:[ \t]*(.*?)[ \t]*(#.*)?$', re.M)
    m = pat.search(text)
    line = f'{key}: "{value}"   # {note}'
    if m:
        prev = m.group(1).strip().strip('"\'')
        if prev == value:
            return text, prev
        return text[:m.start()] + line + text[m.end():], prev
    sep = "" if text.endswith("\n") or not text else "\n"
    return text + sep + line + "\n", ""


def set_mesh_inventory(text, group, host, ip):
    """Point host's line in [group] at ip. Returns (text, status) where status
    is 'set', 'same' or 'absent'."""
    out, in_group, status = [], False, "absent"
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s.startswith("["):
            in_group = s == f"[{group}]"
        elif in_group and s and not s.startswith(("#", ";")) and s.split()[0] == host:
            if re.search(r'\bansible_host=\S+', line):
                new = re.sub(r'\bansible_host=\S+', f"ansible_host={ip}", line, count=1)
            else:
                new = line.rstrip("\n") + f" ansible_host={ip}" + ("\n" if line.endswith("\n") else "")
            status = "same" if new == line else "set"
            line = new
        out.append(line)
    return "".join(out), status


def add_mesh_line(text, group, host, ip):
    """Add host's line, ansible_host=ip, at the end of [group], or a new
    [group] section at the end of the file when it has none."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    new = f"{host} ansible_host={ip}\n"
    start = next((i for i, l in enumerate(lines) if l.strip() == f"[{group}]"), None)
    if start is None:
        return "".join(lines) + ("\n" if lines and lines[-1].strip() else "") + f"[{group}]\n" + new
    end = start + 1
    while end < len(lines) and not lines[end].strip().startswith("["):
        end += 1
    # After the section's last line that is not blank.
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    return "".join(lines[:at] + [new] + lines[at:])


def replace_router_sans(text, old_to_new):
    """In the manifest's router leaf only, replace a SAN list item equal to an
    old mesh IP with the new one. Returns (text, n replaced)."""
    out, in_router, n = [], False, 0
    for line in text.splitlines(keepends=True):
        m = re.match(r'^\s*- name:\s*(\S+)', line)
        if m:
            in_router = m.group(1) == "router"
        if in_router:
            for old, new in old_to_new.items():
                if old and old != new:
                    pat = re.compile(rf'^(\s*-\s*){re.escape(old)}(\s|$)')
                    if pat.match(line):
                        line = pat.sub(lambda mm: f"{mm.group(1)}{new}{mm.group(2)}", line, count=1)
                        n += 1
        out.append(line)
    return "".join(out), n


def state_dir(repo):
    """Where this machine keeps the project's local state: `deploy.state_dir` in
    ops/goatbuilder/goatbuilder.yaml (the key goatbuilder and mint-site-certs.sh
    read), else ~/.goat/state. Read without a YAML library, block or flow style."""
    try:
        text = (Path(repo) / "ops/goatbuilder/goatbuilder.yaml").read_text()
    except OSError:
        return "~/.goat/state"
    # line by line: inside the `deploy:` block (block style) or on its own line (flow style)
    inside = False
    for line in text.splitlines():
        if re.match(r'deploy:', line):
            flow = re.search(r'\bstate_dir:[ \t]*([^,}\s]+)', line)
            if flow:
                return flow.group(1).strip('"\'')
            inside = True
            continue
        if inside:
            if line.strip() and not line[0] in " \t":
                break
            key = re.match(r'[ \t]+state_dir:[ \t]*([^\s#]+)', line)
            if key:
                return key.group(1).strip('"\'')
    return "~/.goat/state"


def leaves_dir(manifest_text, site, repo=DEFAULT_REPO):
    m = re.search(r'^out_dir:\s*(\S+)', manifest_text, re.M)
    d = m.group(1) if m else f"{state_dir(repo)}/{site}-leaves"
    return Path(os.path.expanduser(d.strip('"\'')))


FLOW_ENTRY = re.compile(r"^(?P<indent>[ \t]+)- \{(?P<body>.*)\}[ \t]*(#.*)?$")


def _door_block(lines, door):
    """(first, end) line indexes of `door`'s mgmt list entries in doors.yaml's
    lines: `first` is the `mgmt:` line, `end` one past the last entry. None when
    the door or its list is not there in the one-entry-per-line shape."""
    start = next((i for i, l in enumerate(lines) if re.fullmatch(rf"  {re.escape(door)}:[ \t]*(#.*)?", l)), None)
    if start is None:
        return None
    stop = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and not lines[i].lstrip().startswith("#")
                 and len(lines[i]) - len(lines[i].lstrip()) <= 2), len(lines))
    mgmt = next((i for i in range(start + 1, stop) if re.fullmatch(r"    mgmt:[ \t]*(#.*)?", lines[i])), None)
    if mgmt is None:
        return None
    end = mgmt + 1
    while end < stop and (FLOW_ENTRY.match(lines[end]) or not lines[end].strip() or lines[end].lstrip().startswith("#")):
        end += 1
    while end > mgmt + 1 and not FLOW_ENTRY.match(lines[end - 1]):
        end -= 1
    return mgmt, end


def set_door_mesh_ip(text, door, host, ip, door_group, gv_group, add):
    """Set `host`'s mesh_ip under `door` in doors.yaml's text, editing only that
    entry's line; with `add`, a host the door does not list gains its entry
    after the door's last. Returns (text, "set" | "same" | "added" | "absent" | "unreadable")."""
    lines = text.split("\n")
    block = _door_block(lines, door)
    if block is None:
        return text, "unreadable"
    mgmt, end = block
    name = re.compile(rf"(^|,)\s*name:\s*['\"]?{re.escape(host)}['\"]?\s*(,|$)")
    for i in range(mgmt + 1, end):
        m = FLOW_ENTRY.match(lines[i])
        if not m or not name.search(m.group("body")):
            continue
        cur = re.search(r"\bmesh_ip:\s*['\"]?([^,'\"}\s]*)['\"]?", lines[i])
        if cur and cur.group(1) == ip:
            return text, "same"
        if cur:
            lines[i] = lines[i][:cur.start()] + f"mesh_ip: {ip}" + lines[i][cur.end():]
        else:
            lines[i] = re.sub(rf"(name:\s*['\"]?{re.escape(host)}['\"]?)", rf"\1, mesh_ip: {ip}", lines[i], count=1)
        return "\n".join(lines), "set"
    if not add:
        return text, "absent"
    last = next((lines[i] for i in range(end - 1, mgmt, -1) if FLOW_ENTRY.match(lines[i])), None)
    indent = FLOW_ENTRY.match(last).group("indent") if last else "      "
    lines.insert(end, f"{indent}- {{name: {host}, mesh_ip: {ip}, group: {door_group}, gv_group: {gv_group}}}")
    return "\n".join(lines), "added"


def record_door(repo, site, group, hosts, ips, add):
    """Record each host's mesh address in the door registry
    (inventory/doors.yaml), the third file that carries it: under the site's own
    door, else under its founder's (`join_founder_site`), where a joiner's nodes
    are listed with gv_group <site>_hosts. A registry or door that is not there
    is left as it is: declaring a door is the goatnet's (docs/design/env-doors.md)."""
    reg = repo / "ops/ansible/inventory/doors.yaml"
    if not reg.is_file():
        return
    try:
        import yaml
        doors = (yaml.safe_load(reg.read_text()) or {}).get("doors") or {}
    except Exception as e:  # noqa: BLE001 -- an unreadable registry is named, not fatal to the record
        print(f"  doors.yaml: not read ({e}); the door registry is not updated")
        return
    core = repo / "ops/ansible/group_vars" / (site.replace("-", "_") + "_hosts") / "vars.yml"
    founder = ""
    if core.is_file():
        m = re.search(r"^join_founder_site:[ \t]*['\"]?([A-Za-z0-9_.-]+)", core.read_text(), re.M)
        founder = m.group(1) if m else ""
    door = site if site in doors else founder if founder in doors else None
    if door is None:
        print(f"  doors.yaml: no door for {site}{f' or its founder {founder}' if founder else ''}; the door registry is not updated")
        return
    entries = (doors.get(door) or {}).get("mgmt") or []
    door_group = next((e.get("group") for e in entries if isinstance(e, dict) and e.get("group")), f"{door.replace('-', '_')}_door_hosts")
    text = reg.read_text()
    for host in hosts:
        text, st = set_door_mesh_ip(text, door, host, ips[host], door_group, group, add)
        if st == "unreadable":
            print(f"  doors.yaml: the door {door} has no mgmt list of one-line entries; add `- {{name: {host}, mesh_ip: {ips[host]}, group: {door_group}, gv_group: {group}}}` under it")
            return
        if st == "absent":
            print(f"  {host}: not listed under the door {door} in doors.yaml; its entry is unchanged")
        else:
            print(f"  {host}: doors.yaml [{door}] mesh_ip={ips[host]}{' — unchanged' if st == 'same' else ' (added)' if st == 'added' else ''}")
    if text != reg.read_text():
        reg.write_text(text)
        record_written(repo, [reg])


def record_own_group(repo, group, every, hosts, ips):
    """A node of another class: mesh_ip_a / mesh_ip_b in its own group's
    vars.yml, by the host's place in the group, only where the file declares
    the key (an obs group is scaffolded with mesh_ip_a: TBD_<SITE>_OBS_MESH_IP_A).
    Returns whether the file changed."""
    gv = repo / "ops/ansible/group_vars" / group / "vars.yml"
    if not gv.is_file():
        return False
    was = gv.read_text()
    text = was
    for host in hosts:
        place = every.index(host)
        if place > 1:
            continue
        key = ("mesh_ip_a", "mesh_ip_b")[place]
        if not re.search(rf'^{key}:', text, re.M):
            continue
        text, prev = set_gv(text, key, ips[host], f"{host} wt0, recorded by join-node phase 10")
        print(f"  {key} = {ips[host]} ({host}) in {gv.relative_to(repo)}{'' if prev != ips[host] else ' — unchanged'}")
    if text == was:
        return False
    gv.write_text(text)
    record_written(repo, [gv])
    return True


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("site")
    ap.add_argument("--ips", required=True)
    ap.add_argument("--no-mint", action="store_true")
    ap.add_argument("--group", help="the node's group, when it is not the site's core group")
    ap.add_argument("--add-missing", action="store_true", help="add a host's mesh inventory line when it has none")
    ap.add_argument("--repo", default=str(DEFAULT_REPO))
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    core = a.site.replace("-", "_") + "_hosts"
    group = a.group or core

    ips = json.loads(Path(a.ips).read_text())
    for h, ip in ips.items():
        if ipaddress.ip_address(ip) not in CGNAT:
            print(f"standup-mesh-record: {h} reported {ip}, which is not a mesh address (100.64.0.0/10); refusing", file=sys.stderr)
            return 1
    every = site_hosts(repo, group)
    hosts = [h for h in every if h in ips]
    if not hosts:
        print(f"standup-mesh-record: {a.ips} names no host of [{group}]; refusing", file=sys.stderr)
        return 1
    changed = False

    old = {}
    if group == core:
        gv = repo / "ops/ansible/group_vars" / group / "vars.yml"
        text = gv.read_text() if gv.exists() else ""
        for host in hosts:
            place = every.index(host)
            if place > 1:
                print(f"  note: {host} is host {place + 1} of [{group}]; mesh_ip_a / mesh_ip_b name the first two")
                continue
            key = ("mesh_ip_a", "mesh_ip_b")[place]
            text, prev = set_gv(text, key, ips[host], f"{host} wt0, recorded by standup phase 8")
            old[prev] = ips[host]
            print(f"  {key} = {ips[host]} ({host}){'' if prev != ips[host] else ' — unchanged'}")
            changed |= prev != ips[host]
        gv.parent.mkdir(parents=True, exist_ok=True)
        gv.write_text(text)
        record_written(repo, [gv])
        # The site's observability hosts scrape and probe the core machines at
        # these addresses. Their group reads its own variables, so the same
        # addresses are recorded there as core_mesh_ip_a / core_mesh_ip_b, where
        # the group has a vars file. Nothing is made for a site with no obs group.
        obs_gv = repo / "ops/ansible/group_vars" / (group[: -len("_hosts")] + "_obs_hosts") / "vars.yml" if group.endswith("_hosts") else None
        if obs_gv is not None and obs_gv.is_file():
            otext = obs_gv.read_text()
            for host in hosts:
                place = every.index(host)
                if place > 1:
                    continue
                okey = ("core_mesh_ip_a", "core_mesh_ip_b")[place]
                otext, _prev = set_gv(otext, okey, ips[host], f"{host} wt0, recorded by standup phase 8")
            if otext != obs_gv.read_text():
                obs_gv.write_text(otext)
                record_written(repo, [obs_gv])
                print(f"  core_mesh_ip_a/b recorded in {obs_gv.relative_to(repo)}")
    else:
        changed |= record_own_group(repo, group, every, hosts, ips)

    inv = repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini"
    if inv.exists() or a.add_missing:
        itext = inv.read_text() if inv.exists() else ""
        for host in hosts:
            itext, st = set_mesh_inventory(itext, group, host, ips[host])
            if st == "absent" and a.add_missing:
                itext = add_mesh_line(itext, group, host, ips[host])
                print(f"  {host}: mgmt-hosts-mesh.ini [{group}] gains its line, ansible_host={ips[host]}")
                changed = True
            elif st == "absent":
                print(f"  {host}: no line in [{group}] of inventory/mgmt-hosts-mesh.ini; its transport is unchanged")
            else:
                print(f"  {host}: mgmt-hosts-mesh.ini ansible_host={ips[host]}{' — unchanged' if st == 'same' else ''}")
            changed |= st == "set"
        inv.parent.mkdir(parents=True, exist_ok=True)
        inv.write_text(itext)
        record_written(repo, [inv])

    record_door(repo, a.site, group, hosts, ips, a.add_missing)

    if group != core:
        print(f"  [{group}] is not the site's core group: its router leaf is not this node's")
        return 0
    manifest = repo / "ops/enrollment/manifests" / f"{a.site}-certs.yaml"
    if not manifest.exists():
        if a.no_mint:
            print(f"  --no-mint: no cert manifest {manifest.relative_to(repo)}; the certificate is left alone")
            return 0
        print(f"standup-mesh-record: no cert manifest {manifest.relative_to(repo)}; nothing to re-mint", file=sys.stderr)
        return 1
    mtext, n = replace_router_sans(manifest.read_text(), old)
    if n:
        manifest.write_text(mtext)
        record_written(repo, [manifest])
        print(f"  router leaf: {n} SAN(s) moved to the new mesh IP")
        changed = True
    out = leaves_dir(mtext, a.site, repo)
    pair = [out / "router-cert.pem", out / "router-key.pem"]
    if a.no_mint:
        print("  --no-mint: router certificate left as it is")
        return 0
    if not changed and all(p.exists() for p in pair):
        print("  router certificate already matches the recorded mesh IPs — nothing to mint")
        return 0
    for p in pair:
        if p.exists():
            p.unlink()
    rc = subprocess.run([str(repo / "ops/scripts/mint-site-certs.sh"), a.site, "--only", "router"]).returncode
    if rc:
        print(f"standup-mesh-record: mint-site-certs.sh {a.site} --only router failed (exit {rc})", file=sys.stderr)
        return 1
    print(f"  router certificate re-minted in {out}; phase 9 deploys it")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
