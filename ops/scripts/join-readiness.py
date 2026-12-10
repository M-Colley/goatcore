#!/usr/bin/env python3
"""join-readiness.py — join-node phase 0: the goatnet is ready to take this node.

Read-only, and done in well under a minute: before join-node changes anything,
it checks the inputs a 15-phase run reads and the state of every existing site
the new site will replicate with. Each failure is printed as one line starting
with its catalog code (``GB-49x: ...``) and the run stops before phase 1.

What it checks (docs/design/goatbuilder.md, "join-node phase 0"):

  GB-501  every secret the run's Spock and front-door plays look up is set:
          the site's own and every existing peer site's <SITE>_REPLICATOR_PASS
          (the peer's half of the wiring runs on the peer, with the peer's
          password), the variable the site's cloudflare_api_token reads, and
          each variable the node's LUKS entries read their passphrase from,
          found from the node's own group, inventory line and host_vars the
          way mgmt-host-luks.yml finds it.
  GB-502  a core pair (intra_site_pair) declares both streaming application
          names, postgres_primary_app_name and postgres_standby_app_name.
  GB-503  once a node's mesh address is declared, the router leaf in the
          site's certificate manifest carries it and no TBD_ placeholder.
  GB-504  each existing Spock site has room for the new site: free
          replication slots and free replication-origin states, one per
          replicated database, beyond what is already used.
  GB-505  each existing Spock site holds no dead replication state: no lost
          and inactive slot, no orphaned origin state, no subscription that is
          not replicating from a provider no inventory declares (a retired
          site).
  GB-506  each existing Spock site's Postgres can be read at all. A peer
          other than the founder whose host does not answer is not refused:
          it is named on a goatbuilder-owed line, and phase 13 wires the new
          site to the peers that answer and names it as owed again
          (ops/ansible/tasks/spock-peers-owed.yml).
  GB-507  this machine has at least 2 GiB free where the run writes.
  GB-508  every existing site the new site's Zenoh router dials declares
          goat_zenoh_connect_endpoints of its own: goat-zenoh renders the
          router-peer ACL subject only when that list is non-empty, so a site
          with none denies every peer router and no peer data reaches it.
  GB-602  a joining site's Zenoh router dials at least one router: a joiner
          that declares no goat_zenoh_connect_endpoints runs a router that only
          listens, and no sample crosses to or from the founder.
  GB-614  a site whose group is a member of a goatnet in the pin tables has its
          group_vars/<group>/pins.yml, which generate-pins.py writes and phase 5
          reads for the images it starts.
  GB-585  each existing Spock site has free space under its PGDATA of at least
          8 GiB or twice its max_slot_wal_keep_size, whichever is larger: the
          slots the new site takes may hold that much WAL there.
  GB-509  a joining site does not take fabric-health's identity from SPIRE:
          a second site has no SPIRE agent, and fabric-health would crash-loop
          on the agent socket.
  GB-646  a site other than the hub joins only once the hub has admitted it
          (ADR 1205 D9, ADR 1309): the hub's netbird ledger answers
          goat_hub_authorized(<the site's node>) true, or the hub already
          subscribes from the site. Read at the hub when it is a Spock peer.
  GB-518  with --mint-group (a node of any class joining a joiner site, on a
          run that reaches phase 10): the first host of that group, where
          phase 10 mints the node's setup key, answers over the run's own
          inventories and transport (ops/ansible/join-mint-host-answers.yml,
          a ping).

Nothing here writes to a host: the play it runs (ops/ansible/join-readiness.yml)
issues SELECTs only, and never reads a subscription's provider DSN (it holds
the replicator password); the mint host's play only pings.

Usage (join-node phase 0 runs it; by hand from ops/ansible):
  python3 ../scripts/join-readiness.py <site> --node <node> --converge core \
      --state-dir <dir> [--mint-group <founder group>] \
      --play "<ansible-preflight prefix> <inventories>"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

MIN_FREE_BYTES = 2 * 1024 ** 3
SHIPPED_SLOTS = 64  # ops/postgres/spock/conf/postgresql.conf
ENV_RE = re.compile(r"""lookup\(\s*["']env["']\s*,\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*\)""")
UNRESOLVED_PREFIXES = ("op://", "bw://")


@dataclass
class Finding:
    code: str
    text: str


@dataclass
class Result:
    ok: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    owed: list[str] = field(default_factory=list)

    def fail(self, code: str, text: str) -> None:
        self.findings.append(Finding(code, text))


# ---------------------------------------------------------------- reading


def site_us(site: str) -> str:
    return site.replace("-", "_")


def upper(site: str) -> str:
    return site_us(site).upper()


def group_vars(repo: Path, group: str) -> dict:
    """The group's variables, every file of group_vars/<group>/ merged (later files win)."""
    d = repo / "ops/ansible/group_vars" / group
    merged: dict = {}
    files = sorted(d.glob("*.yml")) if d.is_dir() else []
    single = repo / "ops/ansible/group_vars" / f"{group}.yml"
    if single.is_file():
        files.append(single)
    for f in files:
        try:
            data = yaml.safe_load(f.read_text()) or {}
        except yaml.YAMLError:
            continue
        if isinstance(data, dict):
            merged.update(data)
    return merged


def truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "yes", "1", "on")


def inventory_groups(text: str) -> dict[str, list[tuple[str, dict]]]:
    """`[group]` sections of an INI inventory and their host lines with their vars."""
    groups: dict[str, list[tuple[str, dict]]] = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = re.match(r"^\[([^\]]+)\]$", line)
        if m:
            cur = m.group(1)
            groups.setdefault(cur, [])
            continue
        if cur is None or ":" in cur:
            continue
        parts = shlex.split(line, comments=True)
        if not parts:
            continue
        hv = {}
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1)
                hv[k] = v
        groups[cur].append((parts[0], hv))
    return groups


def inventory_children(text: str) -> dict[str, list[str]]:
    """`[group:children]` sections of an INI inventory: each parent's child groups."""
    children: dict[str, list[str]] = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = re.match(r"^\[([^\]]+)\]$", line)
        if m:
            cur = m.group(1)[: -len(":children")] if m.group(1).endswith(":children") else None
            if cur is not None:
                children.setdefault(cur, [])
            continue
        if cur is not None:
            children[cur].append(line.split()[0])
    return children


def yaml_files_vars(files: list[Path]) -> dict:
    """The mappings of the YAML files given, merged in order (later files win)."""
    merged: dict = {}
    for f in files:
        try:
            data = yaml.safe_load(f.read_text()) or {}
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict):
            merged.update(data)
    return merged


def node_vars(repo: Path, node: str, inventory_text: str) -> dict:
    """The variables Ansible gives the node, in its precedence order (later wins): the
    group_vars of every group above the node's own, of each group its line is in, its
    inventory line, then its host_vars. An obs machine's group is not a child of the
    site's group, so the site group's variables do not reach it."""
    groups = inventory_groups(inventory_text)
    children = inventory_children(inventory_text)
    own = [g for g, hosts in groups.items() if any(h == node for h, _ in hosts)]
    parents: dict[str, set[str]] = {}
    for p, kids in children.items():
        for k in kids:
            parents.setdefault(k, set()).add(p)
    above: list[str] = []
    todo = list(own)
    while todo:
        for p in sorted(parents.get(todo.pop(0), ())):
            if p not in above and p not in own:
                above.append(p)
                todo.append(p)
    merged: dict = {}
    for g in ["all"] + list(reversed(above)) + own:
        merged.update(group_vars(repo, g))
    for g in own:
        merged.update(next(hv for h, hv in groups[g] if h == node))
    ans = repo / "ops/ansible"
    for base in (ans / "inventory/host_vars", ans / "host_vars"):
        files = [f for f in [base / f"{node}.yml"] if f.is_file()] + sorted((base / node).glob("*.yml"))
        merged.update(yaml_files_vars(files))
    return merged


LUKS_VAR_LOOKUP_RE = re.compile(r"""lookup\(\s*["']env["']\s*,\s*luks_passphrase_envvar\s*\)""")


def luks_passphrase_vars(site: str, nv: dict) -> list[str]:
    """The variables the node's LUKS passphrases are read from, found the way
    mgmt-host-luks.yml finds them. Each entry of luks_installer_partitions, and each
    entry of luks_volumes_mgmt_host that declares a passphrase, carries its own:
    the names its `lookup('env', ...)` reads. An entry that reads
    `luks_passphrase_envvar` reads the name the node declares there, or, when it
    declares none, the one built from site_id and router_role. A node with no such
    entry and luks_enabled set needs that same name; otherwise none."""
    role = str(nv.get("router_role") or "")
    site_id = str(nv.get("site_id") or site)
    tmpl = nv.get("luks_passphrase_envvar")
    if isinstance(tmpl, str) and tmpl.strip():
        envvar = re.sub(r"\{\{\s*site_id_upper\s*\}\}", upper(site_id), tmpl.strip())
        envvar = re.sub(r"\{\{\s*router_role\s*\|\s*upper\s*\}\}", role.upper(), envvar) if role else envvar
        envvar = envvar if "{{" not in envvar else None
    else:
        envvar = f"{upper(site_id)}_{role.upper()}_LUKS_PASS" if role else None
    entries = [e for e in (nv.get("luks_installer_partitions") or []) if isinstance(e, dict)] if isinstance(nv.get("luks_installer_partitions"), list) else []
    vols = nv.get("luks_volumes_mgmt_host")
    entries += [e for e in vols if isinstance(e, dict) and "passphrase" in e] if isinstance(vols, list) else []
    names: list[str] = []
    for e in entries:
        p = str(e.get("passphrase") or "")
        names += ENV_RE.findall(p)
        if envvar and LUKS_VAR_LOOKUP_RE.search(p):
            names.append(envvar)
    if entries:
        return list(dict.fromkeys(names))
    return [envvar] if envvar and truthy(nv.get("luks_enabled", False)) else []


def declared_sites(groups: dict[str, list[tuple[str, dict]]]) -> set[str]:
    """Underscore site ids of every `<site>_hosts` group that still has a host."""
    return {g[: -len("_hosts")] for g, hosts in groups.items() if g.endswith("_hosts") and hosts}


def peer_sites(target_vars: dict) -> list[str]:
    """The existing sites the new site replicates with: its founder and its declared peers."""
    out: list[str] = []
    founder = str(target_vars.get("join_founder_site") or "").strip()
    if founder:
        out.append(founder)
    peers = target_vars.get("inter_site_spock_peers") or []
    if isinstance(peers, str):
        peers = [p.strip() for p in peers.split(",") if p.strip()]
    for p in peers:
        p = str(p).strip()
        if p and p not in out:
            out.append(p)
    return out


def replicated_dbs(target_vars: dict) -> list[str]:
    dbs = []
    for d in target_vars.get("spock_mesh_databases") or [{"name": "netbird"}]:
        name = d.get("name") if isinstance(d, dict) else str(d)
        if name and name not in dbs:
            dbs.append(name)
    if truthy(target_vars.get("ory_spock_enabled", False)):
        for d in ("kratos", "hydra"):
            if d not in dbs:
                dbs.append(d)
    return dbs


# ---------------------------------------------------------------- local checks


def check_env(res: Result, site: str, spock: bool, peers: list[str], target_vars: dict, luks_vars: list[str], env: dict) -> None:
    names: list[tuple[str, str]] = [(f"{upper(site)}_REPLICATOR_PASS", f"{site}'s own Spock wiring")] if spock else []
    # The replicator password is shared by every site of a goatnet: a joiner's phase 3
    # (join-site-secrets.py) gives its name the founder's value, so before phase 3 has
    # run, the founder's value stands in for it.
    founder = str(target_vars.get("join_founder_site") or "").strip()
    own = f"{upper(site)}_REPLICATOR_PASS"
    if spock and founder and not truthy(target_vars.get("goatnet_founder", True)) and not env.get(own):
        stand_in = f"{upper(founder)}_REPLICATOR_PASS"
        names = [(stand_in, f"{site}'s own Spock wiring, which phase 3 (join-site-secrets.py) gives the founder's value")]
        if env.get(stand_in) and not env[stand_in].startswith(UNRESOLVED_PREFIXES):
            res.ok.append(f"secrets: {own} is not set yet; phase 3 (join-site-secrets.py) gives it {stand_in}'s value, which is set")
    names += [(f"{upper(p)}_REPLICATOR_PASS", f"peer {p}'s half of the wiring (it runs on {p})") for p in peers]
    cf = target_vars.get("cloudflare_api_token")
    if isinstance(cf, str):
        names += [(n, "the front door's ACME DNS-01 token (cloudflare_api_token)") for n in ENV_RE.findall(cf)]
    names += [(n, "the node's LUKS passphrase (an entry of its luks_installer_partitions or luks_volumes_mgmt_host)") for n in luks_vars]
    missing, unresolved = [], []
    names = [(n, why) for i, (n, why) in enumerate(names) if n not in [m for m, _ in names[:i]]]
    for n, why in names:
        v = env.get(n, "")
        if not v:
            missing.append((n, why))
        elif v.startswith(UNRESOLVED_PREFIXES):
            unresolved.append((n, why))
    for n, why in missing:
        res.fail("GB-501", f"{n} is not set: {why} looks it up and would stop partway through phase 13. Add its reference to the checkout's .envrc.local.d/*.refs and run goatbuilder under ops/scripts/with-secrets")
    for n, why in unresolved:
        res.fail("GB-501", f"{n} holds an unresolved reference, not a value: {why} would get the reference text. Run goatbuilder under ops/scripts/with-secrets")
    if names and not missing and not unresolved:
        res.ok.append(f"secrets: {len(names)} the run looks up are set ({', '.join(n for n, _ in names)})")


def check_declarations(res: Result, repo: Path, site: str, target_vars: dict) -> None:
    if truthy(target_vars.get("intra_site_pair", False)):
        lack = [k for k in ("postgres_primary_app_name", "postgres_standby_app_name") if not str(target_vars.get(k) or "").strip()]
        if lack:
            res.fail("GB-502", f"{site} is a core pair (intra_site_pair: true) and does not declare {', '.join(lack)}: phase 6A's standby patch would fail after a full base backup. Declare both in group_vars/{site_us(site)}_hosts/vars.yml, e.g. postgres_primary_app_name: core_a and postgres_standby_app_name: core_b")
        else:
            res.ok.append("declarations: the core pair's streaming application names are declared")
    manifest = repo / "ops/enrollment/manifests" / f"{site}-certs.yaml"
    if not manifest.is_file():
        return
    try:
        doc = yaml.safe_load(manifest.read_text()) or {}
    except yaml.YAMLError:
        return
    router = next((l for l in doc.get("leaves") or [] if isinstance(l, dict) and l.get("name") == "router"), None)
    if not router:
        return
    sans = [str(s) for s in router.get("sans") or []]
    ips = {k: str(target_vars.get(k) or "").strip() for k in ("mesh_ip_a", "mesh_ip_b")}
    declared = {k: v for k, v in ips.items() if v and "{{" not in v and not v.startswith("TBD")}
    if not declared:
        res.ok.append("certificates: no mesh address declared yet; the router leaf is checked once one is")
        return
    problems = [f"{k} {v}" for k, v in declared.items() if v not in sans]
    tbd = [s for s in sans if s.startswith("TBD_")]
    if problems or tbd:
        what = []
        if problems:
            what.append(f"lacks {', '.join(problems)}")
        if tbd:
            what.append(f"still carries {', '.join(tbd)}")
        res.fail("GB-503", f"the router leaf in ops/enrollment/manifests/{site}-certs.yaml {' and '.join(what)}: the router would serve a certificate peers refuse on its mesh address. Put each declared mesh address in the leaf's sans, move the old router-cert.pem/router-key.pem aside, then: ops/scripts/mint-site-certs.sh {site} --only router")
    else:
        res.ok.append("certificates: the router leaf carries every declared mesh address")


def endpoint_host(ep: str) -> str:
    """The host of a Zenoh endpoint such as tls/192.0.2.1:7447 or tls/[::1]:7447."""
    rest = ep.split("/", 1)[-1].split("#", 1)[0].strip()
    if rest.startswith("["):
        return rest[1:].split("]", 1)[0]
    return rest.rsplit(":", 1)[0]


def check_zenoh_both_ways(res: Result, repo: Path, site: str, target_vars: dict, groups: dict) -> None:
    eps = target_vars.get("goat_zenoh_connect_endpoints") or []
    if isinstance(eps, str):
        eps = [eps]
    if not eps:
        if not truthy(target_vars.get("goatnet_founder", False)):
            founder = str(target_vars.get("join_founder_site") or "").strip()
            fg = f"{site_us(founder)}_hosts" if founder else "<founder>_hosts"
            fhost = next((h for h, _ in groups.get(fg, [])), "<founder host>")
            jhost = next((h for h, _ in groups.get(f"{site_us(site)}_hosts", [])), "<joiner node>")
            res.fail("GB-602", f"{site} is a joining site and declares no goat_zenoh_connect_endpoints, so its router only listens and no sample crosses between it and {founder or 'its founder'}. Each router dials the other's mesh address: in group_vars/{site_us(site)}_hosts/zenoh.yml declare goat_zenoh_connect_endpoints: [\"tls/{{{{ hostvars['{fhost}'].mesh_ip_a }}}}:7447\"], and in group_vars/{fg}/zenoh.yml [\"tls/{{{{ hostvars['{jhost}'].mesh_ip_a }}}}:7447\"]; once join-node has recorded {site}'s mesh address (phase 8), redeploy the founder's router: zenoh-deploy.yml -e target={fg} -l {fhost}")
        return
    dialled: dict[str, list[str]] = {}
    for g, hosts in groups.items():
        if not g.endswith("_hosts") or not hosts or g == f"{site_us(site)}_hosts":
            continue
        gv = group_vars(repo, g)
        sid = str(gv.get("site_id") or g[: -len("_hosts")].replace("_", "-"))
        names = {str(gv.get(k) or "").strip() for k in ("mesh_ip_a", "mesh_ip_b")} | {hv.get("ansible_host", "") for _, hv in hosts}
        names.discard("")
        for ep in eps:
            h = endpoint_host(str(ep))
            # The other router named by reference: tls/{{ hostvars['<host>'].mesh_ip_a }}:7447
            ref = re.search(r"hostvars\[\s*['\"]([^'\"]+)['\"]\s*\]", str(ep))
            if h in names or h.startswith(f"zenoh.{sid}.") or (ref and ref.group(1) in {hn for hn, _ in hosts}):
                dialled.setdefault(g, []).append(str(ep))
    bad = []
    for g in sorted(dialled):
        theirs = group_vars(repo, g).get("goat_zenoh_connect_endpoints") or []
        if not theirs:
            bad.append(g)
    for g in bad:
        res.fail("GB-508", f"{site}'s router dials {', '.join(dialled[g])} ({g}), and {g} declares no goat_zenoh_connect_endpoints: goat-zenoh renders the router-peer ACL subject only when that list is non-empty, so its router denies {site}'s ('did not match any configured ACL subject') and no data crosses. Declare {site}'s router endpoint in group_vars/{g}/zenoh.yml and redeploy that router: zenoh-deploy.yml -e target={g} -l <its host>")
    if dialled and not bad:
        res.ok.append(f"zenoh: every site {site}'s router dials declares router endpoints of its own ({', '.join(sorted(dialled))})")


def setting_file(repo: Path, group: str, key: str) -> str:
    """The file of group_vars/<group>/ whose value of key wins (the last one read
    that sets it, in group_vars()'s order), relative to the repository."""
    d = repo / "ops/ansible/group_vars" / group
    files = sorted(d.glob("*.yml")) if d.is_dir() else []
    single = repo / "ops/ansible/group_vars" / f"{group}.yml"
    if single.is_file():
        files.append(single)
    found = f"ops/ansible/group_vars/{group}/fabric-health.yml"
    for f in files:
        try:
            data = yaml.safe_load(f.read_text()) or {}
        except yaml.YAMLError:
            continue
        if isinstance(data, dict) and key in data:
            found = str(f.relative_to(repo))
    return found


def check_identity_source(res: Result, repo: Path, site: str, target_vars: dict) -> None:
    src = str(target_vars.get("fabric_health_identity_source") or "").strip().strip('"')
    joiner = not truthy(target_vars.get("goatnet_founder", False))
    if joiner and src == "spire":
        where = setting_file(repo, f"{site_us(site)}_hosts", "fabric_health_identity_source")
        res.fail("GB-509", f"{where} sets fabric_health_identity_source: spire for {site}, and a joining site has no SPIRE agent (a site's own SPIRE is designed, not built): fabric-health would crash-loop on /run/spire/sockets/agent.sock. Set it to \"static\" in {where}, the file whose value wins (a later file of the directory overrides an earlier one; phase 13 stages the leaf from the site's certificate manifest)")


PIN_TABLES = ("ops/pins/fleet-pins.yaml", "ops/pins/lite-pins.yaml")


def check_pins_rendered(res: Result, repo: Path, site: str) -> None:
    """GB-614: the site's group is a member of a goatnet in a pin table, and
    generate-pins.py has not written its group_vars/<group>/pins.yml, so phase 5
    would start the site's images with no pins."""
    group = f"{site_us(site)}_hosts"
    tables = []
    for rel in PIN_TABLES:
        f = repo / rel
        if not f.is_file():
            continue
        try:
            goatnets = (yaml.safe_load(f.read_text()) or {}).get("goatnets") or {}
        except yaml.YAMLError:
            continue  # a table that does not parse is generate-pins.py's to report
        if any(group in ((g or {}).get("members") or []) for g in goatnets.values() if isinstance(g, dict)):
            tables.append(rel)
    pins = repo / "ops/ansible/group_vars" / group / "pins.yml"
    if tables and not pins.is_file():
        res.fail("GB-614", f"{group} is a member of a goatnet in {', '.join(tables)}, and ops/ansible/group_vars/{group}/pins.yml does not exist: "
                           f"phase 5 would start {site}'s images with no pins. Render it with python3 ops/pins/generate-pins.py "
                           f"(re-sign the goatnet's intent with the command it prints if it says the intent is stale), then re-run join-node")


def check_lock(res: Result, site: str, lock) -> None:
    """The goatnet's mutation lock (ADR 1294): free, or this holder's. lock(group) -> (exit code, text)."""
    code, text = lock(f"{site_us(site)}_hosts")
    if code == 0:
        res.ok.append(f"goatnet lock: {text.strip().splitlines()[-1] if text.strip() else 'free'}")
    elif code == 3:
        res.fail("GB-510", text.strip().removeprefix("GB-510: "))
    else:
        res.fail("GB-517", text.strip().removeprefix("GB-517: ") or f"goatnet-lock.py exited {code}")


def run_lock(repo: Path):
    """The lock check as ops/scripts/goatnet-lock.py runs it, for main()."""
    script = repo / "ops/scripts/goatnet-lock.py"

    def lock(group: str):
        if not script.is_file():
            return 4, f"this tree has no {script.relative_to(repo)}; the goatnet lock cannot be read"
        try:
            p = subprocess.run([sys.executable, str(script), "--repo", str(repo), "check-groups", group],
                               capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 4, f"goatnet-lock.py did not run: {e}"
        return p.returncode, (p.stdout + p.stderr)
    return lock


def check_disk(res: Result, state_dir: Path, usage=shutil.disk_usage) -> None:
    probe = state_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = usage(probe).free
    if free < MIN_FREE_BYTES:
        res.fail("GB-507", f"{free / 1024 ** 3:.1f} GiB free on the volume of {state_dir}, under 2 GiB: Ansible writes its temporary modules and the run its logs there and stops with 'No space left on device' partway through a phase. Free space (assembled trees, clones, build output), then re-run")
    else:
        res.ok.append(f"disk: {free / 1024 ** 3:.0f} GiB free where the run writes")


# ---------------------------------------------------------------- peer state


@dataclass
class PeerState:
    max_slots: int | None = None
    slots: int = 0
    lost: list[str] = field(default_factory=list)
    origins: int = 0
    orphans: list[str] = field(default_factory=list)
    subs: list[tuple[str, str, str, str]] = field(default_factory=list)  # db, name, status, provider
    suberr: list[str] = field(default_factory=list)  # databases whose subscriptions could not be read
    nospock: list[str] = field(default_factory=list)  # databases with no Spock node yet: no subscriptions
    walcap: int | None = None  # max_slot_wal_keep_size in bytes (-1: unlimited)
    pgfree: int | None = None  # bytes free on the volume holding PGDATA
    admit: str | None = None  # goat_hub_authorized(<joining node>): t, f, none (not installed), err


def parse_peer(stdout: str) -> PeerState:
    """The tagged `kind|...` lines the readiness play prints for one site."""
    st = PeerState()
    for line in stdout.splitlines():
        f = line.strip().split("|")
        if not f or not f[0]:
            continue
        k = f[0]
        try:
            if k == "max" and len(f) > 1:
                st.max_slots = int(f[1])
            elif k == "slots" and len(f) > 1:
                st.slots = int(f[1])
            elif k == "lost" and len(f) > 1:
                st.lost.append(f[1])
            elif k == "origins" and len(f) > 1:
                st.origins = int(f[1])
            elif k == "orphan" and len(f) > 1:
                st.orphans.append(f[1])
            elif k == "walcap" and len(f) > 1:
                st.walcap = int(f[1])
            elif k == "pgfree" and len(f) > 1 and f[1]:
                st.pgfree = int(float(f[1]))
            elif k == "suberr" and len(f) > 1:
                st.suberr.append(f[1])
            elif k == "nospock" and len(f) > 1:
                st.nospock.append(f[1])
            elif k == "admit" and len(f) > 1:
                st.admit = f[1]
            elif k == "admiterr":
                st.admit = "err"
            elif k == "sub" and len(f) > 4:
                st.subs.append((f[1], f[2], f[3], f[4]))
        except ValueError:
            continue
    return st


def provider_site(node: str, declared: set[str]) -> str | None:
    """The declared site a Spock node name belongs to, or None (not declared)."""
    base = re.sub(r"_(kratos|hydra)$", "", node)
    if base in declared:
        return base
    pair = re.sub(r"_[ab]$", "", base)
    return pair if pair in declared else None


def sql_literal(text: str) -> str:
    """Text for inside a single-quoted SQL literal: each quote doubled."""
    return str(text).replace("'", "''")


def safe_tail(text: str) -> str:
    """The last lines of a read's error output, with any line that could carry a credential dropped."""
    keep = [l.strip() for l in str(text).splitlines() if l.strip() and not re.search(r"password|passwd|dsn|postgres(ql)?://|host=\S+ .*user=", l, re.I)]
    return " / ".join(keep[-2:])[:300]


def check_peer(res: Result, peer: str, st: PeerState | None, unreachable: str | None, target: str, dbs: list[str], declared: set[str], host: str, first_join: bool = False) -> None:
    """`first_join`: the peer is the new site's founder and lists no other Spock peer, so a
    database with no Spock node there is one phase 13's founder-side mirror makes."""
    if st is None or st.max_slots is None:
        why = unreachable or "the play returned no Postgres state"
        res.fail("GB-506", f"peer {peer} ({host}): its Postgres could not be read ({why}). Phase 13 wires this site to it; open the goatnet's door (ops/scripts/door-open.sh <env>) or fix its reach, then re-run")
        return
    bare = [d for d in st.nospock if d in dbs]
    if bare and not first_join:
        res.fail("GB-506", f"peer {peer} ({host}): {', '.join(bare)} there has no Spock node, and {peer} is not a founder making its first join: phase 13 makes a node only at the founder, on its first join, so wiring {target} to it would stop. Find why {peer} has no Spock node, then re-run")
        return
    if bare:
        res.ok.append(f"peer {peer}: {', '.join(bare)} has no Spock node yet, and {peer} is the founder and lists no other Spock peer: phase 13's founder-side mirror makes it")
    unread = [d for d in st.suberr if d in dbs]
    if unread:
        res.fail("GB-506", f"peer {peer} ({host}): its Spock subscriptions in {', '.join(unread)} could not be read, so whether it holds dead replication state is unknown. Phase 13 wires {target} to it in that database; read spock.sub_show_status() there by hand, then re-run")
        return
    tgt = site_us(target)
    already = sum(1 for _, _, _, prov in st.subs if provider_site(prov, declared) == tgt)
    need = max(0, len(dbs) - already)
    free_slots = st.max_slots - st.slots
    free_origins = st.max_slots - st.origins
    room_ok = free_slots >= need and free_origins >= need
    orphan_note = ""
    if st.orphans:
        orphan_note = f"; {len(st.orphans)} orphaned origin state(s) (local id {', '.join(st.orphans)}: a dropped subscription left them, they survive a restart and count against the limit)"
    if not room_ok:
        raise_hint = (f" Its limit is {st.max_slots}; the shipped image sets {SHIPPED_SLOTS}: move the goatnet's postgres_spock_image pin"
                      " (ops/pins/fleet-pins.yaml, through the release ladder) to the shipped image and deploy it with"
                      " ops/ansible/postgres-spock-deploy.yml, which moves a streaming standby before its primary."
                      " Do not ALTER SYSTEM a primary: it would sit above its standby, which pauses replay, and the override would outlast the image.")
        res.fail("GB-504", f"peer {peer} ({host}) has {free_slots} free replication slot(s) and {free_origins} free origin state(s) of {st.max_slots}; {target} needs {need} of each ({', '.join(dbs)}){orphan_note}. Its subscriptions would sit 'down' with 'all replication slots are in use'.{raise_hint}")
    dead = []
    if st.lost:
        dead.append(f"{len(st.lost)} lost inactive slot(s) ({', '.join(st.lost)}): SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE wal_status = 'lost' AND NOT active;")
    retired = [(db, name, status, prov) for db, name, status, prov in st.subs if provider_site(prov, declared) is None and status != "replicating"]
    if retired:
        lines = "; ".join(f"[{db}] SELECT spock.sub_drop('{sql_literal(name)}');" for db, name, _, _ in retired)
        provs = sorted({prov for _, _, _, prov in retired})
        dead.append(f"{len(retired)} subscription(s) not replicating from provider(s) no inventory declares ({', '.join(provs)}: a retired site), retrying and holding workers: {lines}")
    if dead:
        res.fail("GB-505", f"peer {peer} ({host}) holds dead replication state: " + " | ".join(dead))
    disk_ok = True
    floor = 8 * 1024 ** 3
    if st.pgfree is None or st.walcap is None:
        disk_ok = False
        res.fail("GB-585", f"peer {peer} ({host}): the free space under its PGDATA or its max_slot_wal_keep_size could not be read, so whether its disk holds the WAL the new site's slots may keep is unknown.")
    else:
        need_disk = floor if st.walcap < 0 else max(floor, 2 * st.walcap)
        if st.walcap < 0:
            disk_ok = False
            res.fail("GB-585", f"peer {peer} ({host}) has no max_slot_wal_keep_size (-1): a slot the new site takes may hold WAL without limit. Move its postgres_spock_image pin to the shipped image, which sets a cap.")
        elif st.pgfree < need_disk:
            disk_ok = False
            res.fail("GB-585", f"peer {peer} ({host}) has {st.pgfree / 1024 ** 3:.1f} GiB free under its PGDATA; with max_slot_wal_keep_size {st.walcap / 1024 ** 3:.0f} GiB it needs {need_disk / 1024 ** 3:.0f} GiB. Free space on that volume or move the data to a larger one before this site joins.")
    if room_ok and not dead and disk_ok:
        res.ok.append(f"peer {peer}: {free_slots} free slots, {free_origins} free origin states of {st.max_slots} (needs {need}); no dead replication state{orphan_note}")


# ---------------------------------------------------------------- the play


def site_node(site: str, gvars: dict) -> str:
    """The site's netbird Spock node name, as spock-mesh-peering names it."""
    return str(gvars.get("spock_node_name") or "").strip() or site_us(site) + ("_a" if truthy(gvars.get("intra_site_pair", False)) else "")


def check_hub_admit(res: Result, site: str, gvars: dict, peers: list[str], groups: dict, facts: dict, declared: set[str]) -> None:
    """GB-646: the hub has admitted the joining site, already subscribes from it, or has no peer yet (ADR 1309, ADR 1311)."""
    hub = str(gvars.get("goatnet_hub_site") or "").strip()
    me = site_node(site, gvars)
    if not hub or me == hub:
        return
    hub_site = provider_site(hub, declared)
    peer = next((p for p in peers if site_us(p) == hub_site), None)
    if peer is None:
        return
    hosts = [h for h, hv in groups.get(f"{site_us(peer)}_hosts", []) if hv.get("router_role", "A").upper() == "A"]
    f = facts.get(hosts[0]) if hosts and isinstance(facts, dict) else None
    if not f or f.get("unreachable"):
        return  # the peer check above names a hub it could not read
    st = parse_peer(f.get("stdout", ""))
    if any(db == "netbird" and provider_site(prov, declared) == site_us(site) for db, _, _, prov in st.subs):
        res.ok.append(f"hub {hub}: already subscribes from {me} in netbird")
        return
    if not any(db == "netbird" for db, _, _, _ in st.subs):
        res.ok.append(f"hub {hub}: no peer in netbird yet, so {me} is its first join and is not checked there (ADR 1311)")
        return
    cmd = f"goatbuilder admit-site <env> --site {site} --reason '<why>' --expires <time with its offset> --ack <your name>"
    if st.admit == "t":
        res.ok.append(f"hub {hub}: has admitted {me}")
    elif st.admit == "f":
        res.fail("GB-646", f"the hub {hub} has not admitted {me}: its netbird ledger holds no applied, unexpired admit_site for it, or, once it was severed, no later restore_site (ADR 1205 D9, ADR 1309). Every site that already belongs would refuse {site}'s subscriptions in phase 13. At the hub: {cmd}; wait for the hub's spock-hub-directives timer to apply it, then re-run")
    elif st.admit == "none":
        res.fail("GB-646", f"the hub {hub} has no goat_hub_authorized in its netbird database, so it cannot admit {me} (ADR 1309). Deploy the spock-hub-directives role at the hub, then admit the site: {cmd}")
    else:
        res.fail("GB-646", f"whether the hub {hub} has admitted {me} could not be read from its netbird database ({safe_tail(f.get('stderr', '')) or 'no answer'}). Read SELECT goat_hub_authorized('{me}') there by hand, then re-run")


def run_play(play: str, groups: list[str], out: Path, dbs: list[str], cwd: Path, admit_node: str = "") -> dict:
    """Run the read-only readiness play over the peers' A hosts; its JSON facts, by host."""
    extra = json.dumps({"readiness_groups": ",".join(groups), "readiness_out": str(out), "readiness_dbs": ["netbird", "kratos", "hydra"],
                        "readiness_admit_node": admit_node if re.fullmatch(r"[a-z0-9_]+", admit_node) else ""})
    cmd = f"{play} join-readiness.yml -e {shlex.quote(extra)}"
    if out.exists():
        out.unlink()
    p = subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=300)
    if out.is_file():
        return json.loads(out.read_text())
    tail = (p.stdout + p.stderr).strip().splitlines()[-6:]
    return {"_error": " / ".join(tail) or f"exit {p.returncode}"}


def check_mint_host(res: Result, group: str, mint) -> None:
    """GB-518: the first host of `group`, where phase 10 mints the node's setup key, answers.
    `mint(group)` returns (answered, why)."""
    answered, why = mint(group)
    if answered:
        res.ok.append(f"the first host of {group} answers: phase 10 mints the node's setup key there")
        return
    res.fail("GB-518", f"the first host of {group} was not reached from this machine ({why}). Phase 10 mints the node's setup key there, where the NetBird database the node enrols into is, so the run would stop at phase 10. Restore this machine's path to it, or reach it through the goatnet's door (--via door) where it has one, then re-run")


def run_mint_ping(play: str, group: str, cwd: Path, timeout: int = 120) -> tuple[bool, str]:
    """Ping the first host of `group` with the run's own prefix and inventories."""
    cmd = f"{play} join-mint-host-answers.yml -e {shlex.quote(json.dumps({'mint_group': group}))}"
    try:
        p = subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"no answer in {timeout} s"
    if p.returncode == 0 and re.search(r"^ok: \[", p.stdout, re.M):
        return True, ""
    if p.returncode == 0:
        return False, f"the inventories hold no host in {group}"
    m = re.search(r"UNREACHABLE! => .*?\"msg\": \"((?:[^\"\\]|\\.)*)\"", p.stdout + p.stderr)
    return False, f"unreachable: {safe_tail(m.group(1))}" if m else (safe_tail(p.stdout + p.stderr) or f"exit {p.returncode}")


# ---------------------------------------------------------------- main


def evaluate(repo: Path, site: str, node: str, converge: str, env: dict, state_dir: Path, facts: dict | None, inventory_text: str, usage=shutil.disk_usage, lock=None, mint_group: str | None = None, mint=None) -> Result:
    res = Result()
    gvars = group_vars(repo, f"{site_us(site)}_hosts")
    groups = inventory_groups(inventory_text)
    declared = declared_sites(groups)
    core = converge == "core"
    spock = core and truthy(gvars.get("participates_in_spock", False))
    peers = peer_sites(gvars) if spock else []
    luks_vars = luks_passphrase_vars(site, node_vars(repo, node, inventory_text))
    check_env(res, site, spock, peers, gvars if core else {}, luks_vars, env)
    if core:
        check_declarations(res, repo, site, gvars)
        check_zenoh_both_ways(res, repo, site, gvars, groups)
        check_identity_source(res, repo, site, gvars)
    check_pins_rendered(res, repo, site)
    check_disk(res, state_dir, usage)
    if lock is not None:
        check_lock(res, site, lock)
    if mint_group and mint is not None:
        check_mint_host(res, mint_group, mint)
    if spock:
        dbs = replicated_dbs(gvars)
        founder = str(gvars.get("join_founder_site") or "").strip()
        founder_peers = group_vars(repo, f"{site_us(founder)}_hosts").get("inter_site_spock_peers") or [] if founder else []
        alone = founder and not [p for p in founder_peers if str(p).strip() != site]
        for peer in peers:
            g = f"{site_us(peer)}_hosts"
            hosts = [h for h, hv in groups.get(g, []) if hv.get("router_role", "A").upper() == "A"]
            if not hosts:
                res.fail("GB-506", f"peer {peer}: no host in the inventory group {g} (router_role A). Phase 13 wires {site} to it; declare it, or take it out of inter_site_spock_peers if it is retired")
                continue
            host = hosts[0]
            if facts is None:
                continue
            f = facts.get(host) if isinstance(facts, dict) else None
            if f is None:
                check_peer(res, peer, None, facts.get("_error", "no facts returned for it") if isinstance(facts, dict) else None, site, dbs, declared, host)
            elif f.get("unreachable") and peer != founder:
                res.owed.append(f"join-readiness: peer {peer} ({host}) did not answer, so it is not read. Phase 13 wires {site} to the peers that answer and names {peer} as owed, with the runs that wire it once it is back")
            elif f.get("unreachable"):
                check_peer(res, peer, None, f"unreachable: {f.get('msg', '')}".strip(), site, dbs, declared, host)
            else:
                st = parse_peer(f.get("stdout", ""))
                why = None if st.max_slots is not None else (safe_tail(f.get("stderr", "")) or "its Postgres returned no replication state")
                check_peer(res, peer, st if st.max_slots is not None else None, why, site, dbs, declared, host, first_join=bool(alone and peer == founder))
        if facts is not None:
            check_hub_admit(res, site, gvars, peers, groups, facts, declared)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="join-node phase 0: the goatnet is ready to take this node (read-only)")
    ap.add_argument("site")
    ap.add_argument("--node", required=True)
    ap.add_argument("--converge", default="core")
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--mint-group", help="the group whose first host phase 10 mints the node's setup key on; it must answer (GB-518)")
    ap.add_argument("--play", help="the ansible-preflight prefix and inventories the run's plays use; omitted, the peers are not read and the mint host is not pinged")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    state_dir = Path(os.path.expanduser(a.state_dir))
    inv_text = (repo / "ops/ansible/inventory/mgmt-hosts.ini").read_text() if (repo / "ops/ansible/inventory/mgmt-hosts.ini").is_file() else ""
    facts = None
    gvars = group_vars(repo, f"{site_us(a.site)}_hosts")
    if a.play and a.converge == "core" and truthy(gvars.get("participates_in_spock", False)):
        groups = inventory_groups(inv_text)
        peer_groups = [f"{site_us(p)}_hosts" for p in peer_sites(gvars) if groups.get(f"{site_us(p)}_hosts")]
        if peer_groups:
            state_dir.mkdir(parents=True, exist_ok=True)
            facts = run_play(a.play, peer_groups, state_dir / f"join-readiness-{a.site}.json", replicated_dbs(gvars), repo / "ops/ansible",
                             site_node(a.site, gvars))
    mint = (lambda g: run_mint_ping(a.play, g, repo / "ops/ansible")) if a.play else None
    res = evaluate(repo, a.site, a.node, a.converge, dict(os.environ), state_dir, facts, inv_text, lock=run_lock(repo), mint_group=a.mint_group, mint=mint)
    for line in res.ok:
        print(f"ok    {line}")
    for line in res.owed:
        print(f"goatbuilder-owed: {line}")
    for f in res.findings:
        print(f"{f.code}: {f.text}")
    if res.findings:
        print(f"join-readiness: {len(res.findings)} problem(s); nothing has been changed on any host. Fix each, then re-run join-node (phase 0 runs again first).")
        return 1
    print(f"join-readiness: the goatnet is ready to take {a.node} ({len(res.ok)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
