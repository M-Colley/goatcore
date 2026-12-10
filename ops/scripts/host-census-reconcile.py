#!/usr/bin/env python3
"""
Is every infrastructure machine on the mesh, and every Spock node, declared in
the inventory on main?

A machine can be live on a goatnet without being declared anywhere a tool can
see: a joining site that is already on the mesh and replicating while its
inventory change is not yet merged, a lab box someone enrolled by hand, a host
that exists only as a ProxyJump string inside another host's connection
arguments. This compares the live side with the declared side and names every
live machine the inventory does not hold.

TWO MODES

  render   run where the plays run, in the checkout that holds the inventory.
           Reads every ops/ansible/inventory/*.ini through ansible-inventory
           (group_vars and host_vars applied, as a play sees them) and writes
           declared.json: each host's name and addresses, each site's Spock node
           name, and the commit it was read from. It writes nothing unless the
           checkout's HEAD is on main (an ancestor of --main-ref, after a fetch)
           and the inventory, group_vars and host_vars are unmodified, because a
           set read from an unmerged branch would declare exactly the machine
           this check exists to find.

  check    (the default) run on the goatnet's mgmt host. Compares the live mesh
           peers in the goatnet's infra group (ADR 1158: <GOATNET>-INFRA), and,
           with --spock-db, the node names in spock.node of each database,
           against declared.json (or against inventory .ini files with
           --inventory, for a hand run).

WHAT CHECK REPORTS

  undeclared mesh peer   a peer in the infra group none of whose names or
                         addresses is a declared host. The finding.
  undeclared Spock node  a node_name in spock.node that no declared site's
                         Spock node name matches. The finding.
  declared, off-mesh     a declared host on the mesh under no name. Listed,
                         not counted as a finding: it may be gone, not yet
                         enrolled, or named differently in the two places.
  not judged             peers outside the infra group (people's devices and
                         gear). Counted, so a reader sees what was not looked
                         at. machine-provenance-guard's gear leg and the access
                         reconciliation cover them.

WHY THE INFRA GROUP AND NOT EVERY PEER. Most mesh peers are people and vendor
workloads; they have no business in an Ansible inventory and comparing against
them would bury the signal. A mesh that has no peer in the infra group at all is
treated as unread, never as clean: the mgmt host this runs on is itself in it.

WHERE CHECK RUNS. On a mgmt host, on a timer (roles/machine-provenance-guard),
never GitHub Actions: it needs an admin-scoped NetBird PAT. See
docs/design/live-state-guard-scheduling.md.

EXIT CODES. Each means exactly one thing.

  check   0  every source was read and no live machine is undeclared.
          1  every source was read and at least one live machine is undeclared.
          2  a live source (the mesh, or a Spock database) could not be read, or
             the configuration to read it is missing (GB-677). Nothing was
             compared. Never read this as clean.
          3  the declared side could not be read. Same: nothing was compared.
  render  0  declared.json was written.
          4  it was not written; the reason is printed. Keep the last file.
          3  the inventory could not be read.

Read-only against every source. Check issues GET requests and SELECTs; render
runs git fetch and ansible-inventory and writes only its --out file.

USAGE

  host-census-reconcile.py render --repo <checkout> --out declared.json

  NB_API_TOKEN=... host-census-reconcile.py --goatnet zagros \\
      --api-url https://<the goatnet's NetBird management host> \\
      --declared /etc/goat/machine-provenance-guard/declared.json \\
      [--spock-host 100.127.0.10 --spock-user replicator --spock-db netbird] \\
      [--report census.json] [--prom census.prom] [--json]

  The Spock login's password is read from $PGPASSWORD.
"""

import argparse
import configparser
import datetime
import ipaddress
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

EXIT_OK, EXIT_DRIFT, EXIT_SOURCE_UNREADABLE, EXIT_DECLARED_UNREADABLE = 0, 1, 2, 3
EXIT_NOT_RENDERED = 4

DECLARED_SCHEMA = "goat.census-declared/v1"
REPORT_SCHEMA = "goat.census-report/v1"
SPOCK_QUERY = "SELECT node_name FROM spock.node ORDER BY node_name"

# The expression every site uses for its own Spock node name. It is read from
# spock-mesh-peering's own task, not copied, so the two cannot disagree.
PEER_SITES = "ops/ansible/roles/spock-mesh-peering/tasks/peer-sites.yml"
NODE_NAME_FACT = "spock_mesh_local_node_name"


class ConfigMissing(Exception):
    """A value the run needs was not supplied (GB-677)."""


# A NetBird peer's DNS label and an inventory hostname are the same string in a
# goatnet, but the peer carries a domain suffix. Compare on the first label so
# `mgmt-zagros-01.netbird.selfhosted` matches `mgmt-zagros-01` without a fuzzy
# match that could pair the wrong hosts.
def label(name: str) -> str:
    return (name or "").strip().split(".")[0].lower()


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# The declared side
# ---------------------------------------------------------------------------

def read_inventory_ini(paths, group_prefix=""):
    """Every host declared across the given inventory files, for a hand run.

    configparser rather than ansible-inventory: a hand run should not need an
    Ansible install to answer a question about text files.
    """
    hosts = {}
    cp = configparser.ConfigParser(allow_no_value=True, delimiters=("=",),
                                   strict=False, interpolation=None)
    read = cp.read(paths)
    if not read:
        raise FileNotFoundError(f"no inventory file could be read from {paths}")
    for section in cp.sections():
        # `[grp:vars]` and `[grp:children]` describe a group, they do not
        # declare hosts.
        if ":" in section:
            continue
        if group_prefix and not section.startswith(group_prefix):
            continue
        for entry in cp[section]:
            parts = entry.split()
            if not parts or parts[0].startswith("#"):
                continue
            host = hosts.setdefault(parts[0], {"name": parts[0], "addresses": [], "groups": []})
            host["groups"].append(section)
            # configparser splits the line at its first '='; join it back and
            # read the host's variables as key=value words.
            value = cp[section][entry]
            line = entry if value is None else f"{entry}={value}"
            for word in line.split()[1:]:
                k, _, v = word.partition("=")
                if k == "ansible_host" and v and v not in host["addresses"]:
                    host["addresses"].append(v)
    return {"schema": DECLARED_SCHEMA, "rendered_from": {"commit": "", "ref": "", "rendered_at": ""},
            "hosts": sorted(hosts.values(), key=lambda h: h["name"]), "spock_nodes": []}


def load_declared(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc.get("schema") != DECLARED_SCHEMA:
        raise ValueError(f"{path} is not a {DECLARED_SCHEMA} document")
    if not isinstance(doc.get("hosts"), list) or not isinstance(doc.get("spock_nodes"), list):
        raise ValueError(f"{path} has no hosts or spock_nodes list")
    return doc


# ---------------------------------------------------------------------------
# The live side
# ---------------------------------------------------------------------------

def read_mesh(api_url, token):
    req = urllib.request.Request(
        api_url.rstrip("/") + "/api/peers",
        headers={"Authorization": f"Token {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        peers = json.load(r)
    if not isinstance(peers, list):
        raise ValueError("/api/peers did not answer with a list")
    return peers


def read_spock_nodes(host, port, user, db):
    """node_name of every row of spock.node in one database, via psql."""
    # psql-search-path: not postgres — the replicator login (-U user) reads spock.node; PGOPTIONS is set anyway
    env = dict(os.environ, PGCONNECT_TIMEOUT=os.environ.get("PGCONNECT_TIMEOUT", "10"),
               PGOPTIONS="-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table"
                         " -c standard_conforming_strings=on -c role=none")
    out = subprocess.run(
        ["psql", "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1",
         "-h", host, "-p", str(port), "-U", user, "-d", db, "-c", SPOCK_QUERY],
        capture_output=True, text=True, env=env, timeout=60, check=False,
    )
    if out.returncode != 0:
        raise RuntimeError(f"psql exited {out.returncode}: {out.stderr.strip()}")
    return [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]


# ---------------------------------------------------------------------------
# The comparison
# ---------------------------------------------------------------------------

def peer_candidates(p):
    """Every name and address a peer can be declared under.

    A peer carries several names and they are not interchangeable: `dns_label`
    can carry a disambiguating suffix (`mgmt-zagros-01-210-9` for a peer named
    `mgmt-zagros-01`), so matching on one name alone reports a declared host as
    undeclared. Any one of them matching is enough.
    """
    cands = {label(p.get(k) or "") for k in ("name", "hostname", "dns_label")}
    ip = (p.get("ip") or "").strip()
    if ip:
        cands.add(ip)
    cands.discard("")
    return cands


def match_host(doc, p):
    """(declared host, reason) for one live peer.

    A peer's names (name, hostname, dns_label) are what the peer or an operator
    says it is; its mesh address is what the management server assigned. Where
    the inventory gives a declared host an address, only that address makes a
    peer that host: a peer that wears the host's name at another address is an
    impostor, not the host. A host with no address in the inventory is matched
    by name. reason is empty when the peer is declared.
    """
    ip = (p.get("ip") or "").strip()
    names = {label(p.get(k) or "") for k in ("name", "hostname", "dns_label")} - {""}
    claimed = None
    for h in doc["hosts"]:
        hname = h.get("name") or ""
        if not hname:
            continue
        addrs = h.get("addresses") or []
        ips = {a for a in addrs if is_ip(a)}
        if ip and ip in ips:
            return hname, ""
        labels = {label(hname)} | {label(a) for a in addrs if not is_ip(a)}
        if names & labels:
            if not ips:
                return hname, ""
            claimed = claimed or hname
    if claimed:
        return None, f"wears the name of declared host {claimed} at a mesh address the inventory does not give it"
    return None, "no inventory record"


def compare(doc, peers, infra_group, spock):
    """The verdict as a dict. spock is {db: [node_name]} or None when not read."""
    judged, undeclared, not_judged, seen = 0, [], 0, set()
    by_host = {}
    for p in peers:
        groups = [g.get("name", "") for g in (p.get("groups") or [])]
        cands = peer_candidates(p)
        seen.update(cands)
        if infra_group not in groups:
            not_judged += 1
            continue
        judged += 1
        entry = {
            "name": p.get("name") or p.get("dns_label") or p.get("hostname") or p.get("id", ""),
            "ip": p.get("ip", ""),
            "id": p.get("id", ""),
        }
        host, reason = match_host(doc, p)
        if host is None:
            undeclared.append(dict(entry, reason=reason))
        else:
            by_host.setdefault(host, []).append(entry)
    # One declared host is one machine: two live peers that both match it
    # cannot both be it, and nothing here can tell which one is.
    for host, ps in sorted(by_host.items()):
        if len(ps) > 1:
            others = ", ".join(sorted(e["name"] for e in ps))
            for e in ps:
                undeclared.append(dict(e, reason=f"one of {len(ps)} live peers matching declared host {host} ({others})"))
    absent = sorted(
        h["name"] for h in doc["hosts"]
        if h.get("name") and label(h["name"]) not in seen
        and not any((a if is_ip(a) else label(a)) in seen for a in h.get("addresses") or [])
    )
    nodes = None
    if spock is not None:
        declared_nodes = {n["node"] for n in doc["spock_nodes"]}
        by_node = {}
        for db, names in sorted(spock.items()):
            for n in names:
                if n not in declared_nodes:
                    by_node.setdefault(n, []).append(db)
        nodes = [{"node": n, "databases": dbs} for n, dbs in sorted(by_node.items())]
    return {
        "infra_group": infra_group,
        "peers_judged": judged,
        "peers_not_judged": not_judged,
        "undeclared_mesh_peers": sorted(undeclared, key=lambda u: u["name"]),
        "declared_off_mesh": absent,
        "spock_read": spock is not None,
        "spock_databases": sorted(spock) if spock is not None else [],
        "undeclared_spock_nodes": nodes or [],
    }


def prom_escape(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def prom_lines(v, rendered_at):
    """The census series, added to the guard's textfile by its wrapper."""
    out = [
        "# HELP machine_provenance_guard_undeclared Live machines with no inventory record on main, by kind.",
        "# TYPE machine_provenance_guard_undeclared gauge",
        f'machine_provenance_guard_undeclared{{kind="mesh_peer"}} {len(v["undeclared_mesh_peers"])}',
    ]
    if v["spock_read"]:
        out.append(f'machine_provenance_guard_undeclared{{kind="spock_node"}} {len(v["undeclared_spock_nodes"])}')
    out += [
        "# HELP machine_provenance_guard_undeclared_machine One series per live machine not matched to an inventory record on main.",
        "# TYPE machine_provenance_guard_undeclared_machine gauge",
    ]
    for u in v["undeclared_mesh_peers"]:
        out.append(f'machine_provenance_guard_undeclared_machine{{kind="mesh_peer",name="{prom_escape(u["name"])}",'
                   f'id="{prom_escape(u["id"])}"}} 1')
    for n in v["undeclared_spock_nodes"]:
        out.append(f'machine_provenance_guard_undeclared_machine{{kind="spock_node",name="{prom_escape(n["node"])}",'
                   f'databases="{prom_escape(",".join(n["databases"]))}"}} 1')
    out += [
        "# HELP machine_provenance_guard_census_not_judged_peers Mesh peers outside the infra group, which the census does not judge.",
        "# TYPE machine_provenance_guard_census_not_judged_peers gauge",
        f'machine_provenance_guard_census_not_judged_peers {v["peers_not_judged"]}',
        "# HELP machine_provenance_guard_census_declared_off_mesh Declared hosts on the mesh under no name.",
        "# TYPE machine_provenance_guard_census_declared_off_mesh gauge",
        f'machine_provenance_guard_census_declared_off_mesh {len(v["declared_off_mesh"])}',
    ]
    if rendered_at:
        try:
            ts = int(datetime.datetime.fromisoformat(rendered_at.replace("Z", "+00:00")).timestamp())
            out += [
                "# HELP machine_provenance_guard_census_declared_rendered_timestamp_seconds When the declared set was read from main.",
                "# TYPE machine_provenance_guard_census_declared_rendered_timestamp_seconds gauge",
                f"machine_provenance_guard_census_declared_rendered_timestamp_seconds {ts}",
            ]
        except ValueError:
            # A rendered_at that is not an ISO time leaves the series out: the
            # declared-set age alert then reads no value, never a wrong one.
            pass
    return "\n".join(out) + "\n"


def write_atomic(path, text, uid=None):
    """Write path whole or not at all, readable by its owner only (mkstemp's 0600).

    The census report names peers and addresses; its one other reader, the admin
    console, gets it as its owner (CENSUS_REPORT_UID), never through group or
    world bits.
    """
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".census-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if uid is not None:
            os.chown(tmp, uid, -1)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def report_reader_uid():
    """CENSUS_REPORT_UID as an int; None when unset or not a number, so the
    report then stays the writer's (check() refuses a value that is not a number, GB-677)."""
    v = os.environ.get("CENSUS_REPORT_UID", "").strip()
    return int(v) if v.isdigit() else None


def unread_report(goatnet, rendered_from, reason):
    return {"schema": REPORT_SCHEMA, "goatnet": goatnet,
            "checked_at": now_iso(), "read": False, "unread_reason": reason,
            "declared_from": rendered_from}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check(argv):
    ap = argparse.ArgumentParser(prog="host-census-reconcile.py",
                                 description=__doc__.strip().splitlines()[0])
    ap.add_argument("--goatnet", required=True, help="the goatnet's name, e.g. zagros")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--declared", help="declared.json written by the render mode")
    src.add_argument("--inventory", action="append",
                     help="inventory .ini path, repeatable (a hand run)")
    ap.add_argument("--group-prefix", default="",
                    help="with --inventory: inventory group prefix for this goatnet "
                         "(default: goatnet with dashes as underscores, e.g. zagros_)")
    ap.add_argument("--infra-group", default="",
                    help="NetBird group holding managed infrastructure (default: <GOATNET>-INFRA, ADR 1158)")
    ap.add_argument("--api-url", default=os.environ.get("NB_API_URL", ""),
                    help="the goatnet's NetBird management URL (or $NB_API_URL)")
    ap.add_argument("--token-env", default="NB_API_TOKEN",
                    help="the variable holding the NetBird PAT (default NB_API_TOKEN)")
    ap.add_argument("--spock-host", default="", help="the Postgres host whose spock.node is read")
    ap.add_argument("--spock-port", default="5432")
    ap.add_argument("--spock-user", default="", help="the login spock.node is read as; password in $PGPASSWORD")
    ap.add_argument("--spock-db", action="append", default=[],
                    help="a database holding a Spock node; repeatable. None: the Spock leg is not run")
    ap.add_argument("--report", default="", help="write the JSON report here (atomic)")
    ap.add_argument("--prom", default="", help="write the census metric lines here (atomic)")
    ap.add_argument("--json", action="store_true", help="print the JSON report instead of text")
    a = ap.parse_args(argv)

    infra_group = a.infra_group or (a.goatnet.upper() + "-INFRA")
    rendered_from = {}

    def finish(report, rc):
        if a.report:
            write_atomic(a.report, json.dumps(report, indent=2) + "\n", uid=report_reader_uid())
        if a.json:
            print(json.dumps(report, indent=2))
        return rc

    def unread(rc, reason):
        print(f"FAIL: {reason}", file=sys.stderr)
        print("Nothing was compared. This is not a clean result.", file=sys.stderr)
        return finish(unread_report(a.goatnet, rendered_from, reason), rc)

    # Declared side first: without it there is nothing to compare against.
    try:
        if a.declared:
            doc = load_declared(a.declared)
        else:
            doc = read_inventory_ini(a.inventory, a.group_prefix or (a.goatnet.replace("-", "_") + "_"))
    except (OSError, ValueError) as e:
        return unread(EXIT_DECLARED_UNREADABLE, f"the declared side could not be read: {e}")
    rendered_from = doc.get("rendered_from") or {}

    try:
        token = os.environ.get(a.token_env, "")
        missing = [w for w, v in (("--api-url (or NB_API_URL)", a.api_url),
                                  (f"${a.token_env}", token)) if not v]
        if a.spock_db:
            missing += [w for w, v in (("--spock-host", a.spock_host), ("--spock-user", a.spock_user)) if not v]
        ruid = os.environ.get("CENSUS_REPORT_UID", "").strip()
        if ruid and not ruid.isdigit():
            missing.append(f"numeric CENSUS_REPORT_UID (got {ruid!r})")
        if missing:
            raise ConfigMissing(", ".join(missing))
    except ConfigMissing as e:
        return unread(EXIT_SOURCE_UNREADABLE,
                      f"GB-677: the census has no {e}, so the live side was not read. "
                      "Supply it (roles/machine-provenance-guard renders each one into the guard's env file)")

    try:
        peers = read_mesh(a.api_url, token)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as e:
        return unread(EXIT_SOURCE_UNREADABLE, f"the mesh could not be read at {a.api_url}: {e}")
    if not any(infra_group in [g.get("name", "") for g in (p.get("groups") or [])] for p in peers):
        return unread(EXIT_SOURCE_UNREADABLE,
                      f"no peer on the mesh is in {infra_group}, so no machine could be judged; "
                      "the mgmt host itself is in it on a goatnet that names it so. Check --infra-group")

    spock = None
    if a.spock_db:
        spock = {}
        for db in a.spock_db:
            try:
                spock[db] = read_spock_nodes(a.spock_host, a.spock_port, a.spock_user, db)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
                return unread(EXIT_SOURCE_UNREADABLE, f"spock.node could not be read in {db}: {e}")

    v = compare(doc, peers, infra_group, spock)
    report = {"schema": REPORT_SCHEMA, "goatnet": a.goatnet, "checked_at": now_iso(),
              "read": True, "declared_from": rendered_from, **v}
    if a.prom:
        write_atomic(a.prom, prom_lines(v, rendered_from.get("rendered_at", "")))
    undeclared = v["undeclared_mesh_peers"] or v["undeclared_spock_nodes"]
    if a.json:
        return finish(report, EXIT_DRIFT if undeclared else EXIT_OK)

    # Visible when it is working, not only when it fails: the counts print on
    # every run so a silent job and a healthy one do not look the same.
    commit = rendered_from.get("commit", "")
    print(f"census {a.goatnet}: {v['peers_judged']} peer(s) in {infra_group} judged, "
          f"{v['peers_not_judged']} outside it not judged, {len(doc['hosts'])} host(s) declared"
          + (f" (inventory at {commit[:12]}, read {rendered_from.get('rendered_at', '')})" if commit else ""))
    if spock is not None:
        print(f"census {a.goatnet}: spock.node read in {', '.join(sorted(spock))}; "
              f"{len(doc['spock_nodes'])} Spock node(s) declared")
    if v["undeclared_mesh_peers"]:
        print(f"\nUNDECLARED: on the mesh in {infra_group}, not matched to an inventory record ({len(v['undeclared_mesh_peers'])}):")
        for u in v["undeclared_mesh_peers"]:
            print(f"  {u['name']}   (ip {u['ip'] or '?'}, peer id {u['id'] or '?'}): {u['reason']}")
    if v["undeclared_spock_nodes"]:
        print(f"\nUNDECLARED: Spock nodes no declared site names ({len(v['undeclared_spock_nodes'])}):")
        for n in v["undeclared_spock_nodes"]:
            print(f"  {n['node']}   (in {', '.join(n['databases'])})")
    if undeclared:
        print("  Merge the inventory change that declares each one (and re-run "
              "machine-provenance-guard.yml from main), or remove the machine.")
    if v["declared_off_mesh"]:
        print(f"\nnote: declared, on the mesh under no name ({len(v['declared_off_mesh'])}): "
              + ", ".join(v["declared_off_mesh"]))
    if not undeclared:
        print("OK: every judged peer and every Spock node is declared.")
    return finish(report, EXIT_DRIFT if undeclared else EXIT_OK)


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=False)


def on_main(repo, main_ref):
    """(True, commit) when HEAD is on main_ref after a fetch, else (False, reason)."""
    remote, _, branch = main_ref.partition("/")
    if not branch:
        return False, f"--main-ref {main_ref} is not <remote>/<branch>"
    f = git(repo, "fetch", "--quiet", remote, branch)
    if f.returncode != 0:
        return False, f"git fetch {remote} {branch} failed ({f.stderr.strip()}), so main could not be read"
    # A fetch of one branch updates refs/remotes/<remote>/<branch> on any git
    # this play runs with (1.8.4 and later).
    head = git(repo, "rev-parse", "HEAD")
    if head.returncode != 0:
        return False, f"{repo} is not a git checkout"
    commit = head.stdout.strip()
    anc = git(repo, "merge-base", "--is-ancestor", "HEAD", main_ref)
    if anc.returncode == 1:
        return False, f"HEAD {commit[:12]} is not on {main_ref}; an unmerged inventory would declare what is not on main"
    if anc.returncode != 0:
        return False, f"git merge-base against {main_ref} failed: {anc.stderr.strip()}"
    dirty = git(repo, "status", "--porcelain", "--",
                "ops/ansible/inventory", "ops/ansible/group_vars", "ops/ansible/host_vars")
    if dirty.returncode != 0 or dirty.stdout.strip():
        return False, "the inventory, group_vars or host_vars have uncommitted changes"
    return True, commit


def node_name_expression(repo):
    """The Jinja expression spock-mesh-peering sets its own node name from."""
    import yaml
    with open(os.path.join(repo, PEER_SITES), encoding="utf-8") as fh:
        tasks = yaml.safe_load(fh)
    for t in tasks:
        facts = (t or {}).get("ansible.builtin.set_fact") or {}
        if NODE_NAME_FACT in facts:
            return str(facts[NODE_NAME_FACT]).strip()
    raise ValueError(f"{PEER_SITES} sets no {NODE_NAME_FACT}")


def ansible_bool(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on", "y", "t")


def spock_nodes(inv, expression):
    """One entry per Spock site: its primary host's node name, as that site
    derives its own (spock-mesh-peering tasks/peer-sites.yml)."""
    import jinja2
    # Renders a node-name expression from the role's tasks into a node name
    # ([a-z0-9_]): escaping is on and changes nothing such a name can hold.
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    env.filters["bool"] = ansible_bool
    tmpl = env.from_string(expression)
    nodes = {}
    for host, hv in sorted((inv.get("_meta") or {}).get("hostvars", {}).items()):
        if not ansible_bool(hv.get("participates_in_spock", False)):
            continue
        if "site_id" not in hv or str(hv.get("router_role", "A")) != "A":
            continue
        for k in ("site_id", "spock_node_name", "intra_site_pair"):
            if "{{" in str(hv.get(k, "")):
                raise ValueError(f"{host}'s {k} is a template ({hv[k]}), which ansible-inventory does not render")
        name = str(tmpl.render(**{k: hv[k] for k in ("site_id", "spock_node_name", "intra_site_pair") if k in hv})).strip()
        nodes.setdefault(name, {"node": name, "site": str(hv["site_id"]), "host": host})
    return sorted(nodes.values(), key=lambda n: n["node"])


def declared_hosts(inv):
    hostvars = (inv.get("_meta") or {}).get("hostvars", {})
    names = set(hostvars)
    for g, body in inv.items():
        if g != "_meta" and isinstance(body, dict):
            names.update(body.get("hosts") or [])
    names.discard("localhost")
    out = []
    for n in sorted(names):
        addr = str((hostvars.get(n) or {}).get("ansible_host", "") or "")
        out.append({"name": n, "addresses": [addr] if addr and "{{" not in addr else []})
    return out


def read_inventory_json(repo):
    ansible_dir = os.path.join(repo, "ops/ansible")
    inv_dir = os.path.join(ansible_dir, "inventory")
    files = sorted(f for f in os.listdir(inv_dir) if f.endswith(".ini"))
    if not files:
        raise FileNotFoundError(f"no .ini inventory in {inv_dir}")
    args = ["ansible-inventory"]
    for f in files:
        args += ["-i", os.path.join("inventory", f)]
    args += ["--playbook-dir", ".", "--list"]
    out = subprocess.run(args, cwd=ansible_dir, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise RuntimeError(f"ansible-inventory exited {out.returncode}: {out.stderr.strip()}")
    return json.loads(out.stdout)


def render(argv):
    ap = argparse.ArgumentParser(prog="host-census-reconcile.py render")
    ap.add_argument("--repo", required=True, help="the checkout holding ops/ansible/inventory")
    ap.add_argument("--out", required=True, help="where declared.json is written")
    ap.add_argument("--main-ref", default="origin/main", help="<remote>/<branch> that is main")
    ap.add_argument("--inventory-json", default="",
                    help="read this ansible-inventory --list output instead of running it (tests)")
    a = ap.parse_args(argv)

    import jinja2
    import yaml

    ok, what = on_main(a.repo, a.main_ref)
    if not ok:
        print(f"not rendered: {what}. The last declared.json stays in place.")
        return EXIT_NOT_RENDERED
    try:
        if a.inventory_json:
            with open(a.inventory_json, encoding="utf-8") as fh:
                inv = json.load(fh)
        else:
            inv = read_inventory_json(a.repo)
        nodes = spock_nodes(inv, node_name_expression(a.repo))
    except (OSError, ValueError, RuntimeError, KeyError, jinja2.TemplateError, yaml.YAMLError) as e:
        print(f"FAIL: the inventory could not be read: {e}", file=sys.stderr)
        return EXIT_DECLARED_UNREADABLE
    doc = {
        "schema": DECLARED_SCHEMA,
        "rendered_from": {"commit": what, "ref": a.main_ref, "rendered_at": now_iso()},
        "hosts": declared_hosts(inv),
        "spock_nodes": nodes,
    }
    write_atomic(a.out, json.dumps(doc, indent=2) + "\n")
    print(f"rendered: {len(doc['hosts'])} host(s), {len(nodes)} Spock node(s) from {what[:12]} on {a.main_ref}")
    return EXIT_OK


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["render"]:
        return render(argv[1:])
    return check(argv)


if __name__ == "__main__":
    sys.exit(main())
