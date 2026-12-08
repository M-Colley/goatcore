"""Phase-1 checks that read live state: ports, host clocks, the core router, its
receive stores, the slot list, and the CA. Imported by preflight.py; every function
here takes its inputs as arguments and its command runner as a parameter, so
each check is tested with fakes (test_preflight_live.py) and no test touches a
host.

Every check returns one Result with one outcome word:

  PASS            checked, and it holds
  FAIL            checked, and it does not hold; the code names the fix
  BLOCKED         not checked, because an input it needs is missing (GB-130)
  SKIP            not checked, on purpose or because the thing could not be
                  read; never counted as a pass
  NOT APPLICABLE  this deployment has nothing for the check to look at

Nothing here changes a host. The port probe is a read-only play
(ops/ansible/peering-preflight.yml), which also reads each host's time
service; the router and store reads are
`docker ps`, `docker inspect` and `docker exec ... cat` against the daemon
phase 3 reads (FED_ROUTER_DOCKER_HOST, else the local one).
"""
from __future__ import annotations

import glob
import importlib.util
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

PASS, FAIL, BLOCKED, SKIP, NA = "PASS", "FAIL", "BLOCKED", "SKIP", "NOT APPLICABLE"
SCHEMA = "goat-federation-preflight/v1"


@dataclass
class Result:
    check: str
    label: str
    outcome: str
    detail: str = ""
    code: str = ""
    fix: str = ""
    facts: dict = field(default_factory=dict)

    def as_dict(self):
        d = asdict(self)
        if not d["facts"]:
            del d["facts"]
        return d


# The checks this module owns, in the order preflight.py runs them. The ids are
# what `--only` takes and what goatbuilder lists in a dry run
# (crates/goatbuilder/src/federate/preflight.rs CHECKS holds the same list; a
# test there compares the two).
CHECKS = [
    ("inputs", "every required input is present", "GB-130"),
    ("edge-ports", "the tunnel and edge router ports are free on the edge", "GB-131"),
    ("core-ports", "the republisher metrics port is free on the core", "GB-132"),
    ("clock", "edge and core clocks are synchronized, within the budget", "GB-268"),
    ("spire-bundle", "our SPIRE server publishes its bundle endpoint for phase 13", "GB-638"),
    ("slot-anchors", "the committed slot list equals the registry", "GB-134"),
    ("core-router", "the core router container is found", "GB-138"),
    ("ingress-stores", "the core's receive stores match what the edge grants", "GB-136"),
    ("signing-ca", "our CA certificate and its signing key resolve", "GB-140"),
]

# The side of each check, for a peering run from two drivers
# (docs/design/federation-two-drivers.md): `edge` reads the edge host, `core`
# reads the core host, its registry or the CA key, `both` runs on each side
# (each asks for the inputs of its own side's checks). `preflight.py --side`
# runs one side's checks; without it, every check runs.
SIDES = {
    "inputs": "both",
    "edge-ports": "edge",
    "core-ports": "core",
    "clock": "both",
    "slot-anchors": "core",
    "core-router": "core",
    "ingress-stores": "core",
    "signing-ca": "core",
    "spire-bundle": "core",
}


def run(argv, env=None, input_bytes=None, timeout=60):
    """The default runner: argv, no shell, captured. Returns (rc, stdout, stderr)."""
    try:
        p = subprocess.run(argv, capture_output=True, env=env, input=input_bytes, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, b"", str(exc).encode()
    return p.returncode, p.stdout, p.stderr


def text(b):
    return b.decode("utf-8", "replace") if isinstance(b, (bytes, bytearray)) else (b or "")


# ---------------------------------------------------------------------------
# Values the plays will use, read where the plays read them
# ---------------------------------------------------------------------------

TEMPLATED = object()  # declared, but resolved only inside a play


def _yaml_value(path, key):
    """`key: value` from one YAML file: the value, None when the file does not
    set it, or TEMPLATED when it does with a `{{ }}` expression."""
    try:
        import yaml
        data = yaml.safe_load(Path(path).read_text()) or {}
    except Exception:  # noqa: BLE001 -- an unreadable file declares nothing
        return None
    if not isinstance(data, dict) or key not in data:
        return None
    v = data[key]
    if isinstance(v, str) and "{{" in v:
        return TEMPLATED
    return v


def _plain_yaml_value(path, key):
    """`key: value` from one YAML file, or None. A templated value is None
    here: it resolves only inside a play, and guessing it would be a claim."""
    v = _yaml_value(path, key)
    return None if v is TEMPLATED else v


def _group_var_raw(repo, group, key):
    gv = Path(repo) / "ops/ansible/group_vars"
    found = None
    for cand in [gv / f"{group}.yml", gv / f"{group}.yaml"] + sorted(
            Path(p) for p in glob.glob(str(gv / group / "*.y*ml"))):
        if cand.is_file():
            v = _yaml_value(cand, key)
            if v is not None:
                found = v
    return found


def group_var(repo, group, key):
    """A group's own declared value: group_vars/<group>.yml, then every file in
    group_vars/<group>/, in name order (the last file that sets it wins, as
    Ansible merges them). None when unset or templated."""
    v = _group_var_raw(repo, group, key)
    return None if v is TEMPLATED else v


def role_default(repo, role, key):
    return _plain_yaml_value(Path(repo) / "ops/ansible/roles" / role / "defaults/main.yml", key)


# (input name, role, variable, group kind). An environment variable wins (the
# script avenue, and goatbuilder's allocated values, which it exports when the
# operator has not); then the group's own value, its parent group's
# (peering_edges / peering_cores), then group_vars/all, in Ansible's order; then
# the role's default, which is a port number or an interface name and belongs to
# no deployment. A value declared with a template at any of those levels is not
# resolved here, and the check is BLOCKED rather than run on a guess. host_vars
# are not read.
PORT_INPUTS = [
    ("FED_WG_INTERFACE", "goat-peering-wg", "peering_wg_interface", "edge"),
    ("FED_WG_LISTEN_PORT", "goat-peering-wg", "peering_wg_listen_port", "edge"),
    ("FED_EDGE_LISTEN_PORT", "goat-zenoh-edge", "goat_zenoh_edge_listen_port", "edge"),
    ("FED_REPUBLISHER_METRICS_PORT", "goat-fed-republisher", "goat_fed_republisher_metrics_port", "core"),
]


def resolve_port_inputs(repo, edge_group, core_group, environ=None):
    """{input: (value or None, where it came from)}."""
    environ = os.environ if environ is None else environ
    out = {}
    for name, role, var, kind in PORT_INPUTS:
        group = edge_group if kind == "edge" else core_group
        if environ.get(name, ""):
            out[name] = (str(environ[name]), f"${name}")
            continue
        declared = None
        for g in (group, "peering_edges" if kind == "edge" else "peering_cores", "all"):
            v = _group_var_raw(repo, g, var)
            if v is not None:
                declared = (g, v)
                break
        if declared and declared[1] is TEMPLATED:
            out[name] = (None, f"group_vars/{declared[0]}: {var} is templated; it resolves only in a play, so "
                         f"export {name} with the value it resolves to")
            continue
        if declared:
            out[name] = (str(declared[1]), f"group_vars/{declared[0]}: {var}")
            continue
        v = role_default(repo, role, var)
        if v is not None:
            out[name] = (str(v), f"roles/{role} default {var}")
            continue
        out[name] = (None, f"{var} in group_vars/{group}/, or ${name}")
    return out


def check_inputs(missing):
    """GB-130: every required input, named with where to declare it.
    `missing` is [(name, where)]."""
    if not missing:
        return Result("inputs", "required inputs", PASS, "every required input is present")
    return Result(
        "inputs", "required inputs", FAIL,
        f"{len(missing)} missing: " + ", ".join(n for n, _ in missing),
        "GB-130",
        "\n".join(f"{n}: {w}" for n, w in missing),
    )


# ---------------------------------------------------------------------------
# Ports, from the read-only probe play's output
# ---------------------------------------------------------------------------

def probe_command(repo, inventory, limit, out_dir, aws_profile):
    """The argv of the read-only probe, run from ops/ansible. Same inventory and
    AWS wrapper the peering plays use; plain ansible-playbook rather than the
    fresh-source wrapper, because a read changes nothing a stale tree could
    get wrong."""
    return [str(Path(repo) / "ops/scripts/with-aws"), aws_profile, "--",
            "ansible-playbook", "-i", str(inventory), "--limit", limit,
            "-e", f"fed_preflight_out={out_dir}", "peering-preflight.yml"]


def load_probe(out_dir):
    """{inventory host: facts} from the probe play's per-host files."""
    facts = {}
    for p in sorted(Path(out_dir).glob("*.json")):
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("host"):
            facts[d["host"]] = d
    return facts


_USERS = re.compile(r'\("([^"]+)",pid=(\d+)')


def parse_ss(out):
    """`ss -H -l -n -t -u -p` lines -> [{proto, addr, port, procs: [(name, pid)]}]."""
    rows = []
    for line in text(out).splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        # With -t -u together the first column is the netid (tcp/udp).
        if parts[0] in ("tcp", "udp"):
            proto, local = parts[0], parts[4]
        else:
            continue
        addr, _, port = local.rpartition(":")
        if not port.isdigit():
            continue
        procs = [(n, int(p)) for n, p in _USERS.findall(line)]
        rows.append({"proto": proto, "addr": addr, "port": int(port), "procs": procs})
    return rows


def parse_wg(out):
    """`wg show all listen-port` -> {interface: port}."""
    ifaces = {}
    for line in text(out).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            ifaces[parts[0]] = int(parts[1])
    return ifaces


def parse_pids(out):
    """`docker inspect --format '{{.State.Pid}} {{.Name}}'` lines -> {pid: name}."""
    pids = {}
    for line in text(out).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[0] != "0":
            pids[int(parts[0])] = parts[1].lstrip("/")
    return pids


def parse_containers(out):
    """`docker ps --format '{{.Names}}\t{{.Ports}}'` lines -> {name: ports}."""
    cont = {}
    for line in text(out).splitlines():
        name, _, ports = line.partition("\t")
        if name:
            cont[name.strip()] = ports.strip()
    return cont


WILDCARDS = {"", "*", "0.0.0.0", "::", "::0"}


def norm_addr(a):
    """`[::]`, `192.0.2.1%eth0` and the like, as a bare address."""
    a = str(a or "").strip()
    if a.startswith("[") and "]" in a:
        a = a[1:a.index("]")]
    return a.split("%", 1)[0]


def is_wildcard(a):
    return norm_addr(a) in WILDCARDS


def holders(facts, proto, port, own_container="", own_wg_interface=""):
    """Who holds `proto/port` on one host: [(description, ours, address)]. The
    address is the one the holder listens on ("" when it is not known, which
    counts as every address)."""
    found = []
    pids = parse_pids(facts.get("pids", ""))
    containers = parse_containers(facts.get("containers", ""))
    wg = parse_wg(facts.get("wg", "")) if proto == "udp" else {}
    # Containers that publish this port. With Docker's userland proxy off a
    # published port has no listening socket at all, so `ss` cannot see it.
    publishers = [n for n, p in containers.items() if re.search(rf":{port}->\d+/{proto}\b", p)]
    for row in parse_ss(facts.get("ss", "")):
        if row["proto"] != proto or row["port"] != port:
            continue
        if row["procs"]:
            for name, pid in row["procs"]:
                cname = pids.get(pid, "")
                if not cname and name == "docker-proxy" and publishers:
                    continue  # attributed to the publishing container below
                ours = bool(own_container) and cname == own_container
                where = f"container {cname}" if cname else f"process {name} (pid {pid})"
                found.append((f"{proto}/{port} on {row['addr']} by {where}", ours, norm_addr(row["addr"])))
        else:
            # A socket with no process is the kernel's: on a UDP port, a
            # WireGuard interface. `wg show` says which one.
            owners = [i for i, p in wg.items() if p == port]
            if owners:
                for i in owners:
                    found.append((f"{proto}/{port} by WireGuard interface {i}", i == own_wg_interface, ""))
            else:
                found.append((f"{proto}/{port} on {row['addr']} by a kernel socket", False, norm_addr(row["addr"])))
    for cname in publishers:
        m = re.search(rf"(?:^|[ ,])([^ ,]*?):{port}->\d+/{proto}\b", containers[cname])
        found.append((f"{proto}/{port} published by container {cname}",
                      bool(own_container) and cname == own_container, norm_addr(m.group(1)) if m else ""))
    # wg can hold a port ss did not list (another namespace); still a holder.
    for i, p in wg.items():
        if p == port and not any(f"interface {i}" in d for d, _, _ in found):
            found.append((f"udp/{port} by WireGuard interface {i}", i == own_wg_interface, ""))
    # De-duplicate (v4 and v6 sockets of one holder): a wildcard copy wins.
    seen, uniq = {}, []
    for d, o, a in found:
        key = (re.sub(r" on \S+", "", d), o)
        if key not in seen:
            seen[key] = len(uniq)
            uniq.append((d, o, a))
        elif is_wildcard(a):
            uniq[seen[key]] = (d, o, a)
    return uniq


def collides(holder_addr, bind):
    """Whether a holder on `holder_addr` collides with this run's listener.
    bind None: the port alone decides (any holder collides). bind "pending": the
    listener binds the link address phase 9 renders, so only a wildcard holder
    collides. Otherwise the same address, or a wildcard on either side."""
    if bind is None or is_wildcard(holder_addr):
        return True
    if bind == "pending":
        return False
    return is_wildcard(bind) or norm_addr(bind) == norm_addr(holder_addr)


def _port_check(check, label, code, hosts, facts, wanted, fix):
    """wanted: [(proto, port, own_container, own_wg_interface, what, bind)];
    bind as in `collides`."""
    missing = [h for h in hosts if h not in facts]
    if not hosts:
        return Result(check, label, BLOCKED, "the inventory group lists no host", "GB-130",
                      "name the host in the inventory group (the edge inventory check above says which)")
    if missing:
        return Result(check, label, FAIL, "no probe answer from " + ", ".join(missing), "GB-133",
                      "Check the host is reachable with the inventory the plays use; the probe output above\n"
                      "says why ansible could not read it.")
    collisions, own, apart = [], [], []
    for h in hosts:
        if not facts[h].get("ss_ok", True):
            return Result(check, label, FAIL, f"{h}: `ss` could not list listening sockets", "GB-133",
                          "Install iproute2 on the host, or read its listening sockets by hand.")
        for proto, port, cont, iface, what, bind in wanted:
            for desc, ours, addr in holders(facts[h], proto, port, cont, iface):
                if ours:
                    own.append(f"{h}: {what} {desc}")
                elif collides(addr, bind):
                    collisions.append(f"{h}: {what} {desc}")
                else:
                    apart.append(f"{h}: {what} {desc}")
    facts_out = {"own": own} if own else {}
    if collisions:
        return Result(check, label, FAIL, "; ".join(collisions), code, fix, facts_out)
    detail = ", ".join(f"{what} {proto}/{port} free" for proto, port, _, _, what, _ in wanted)
    if own:
        detail += "; held by this peering's own service (a re-run): " + "; ".join(own)
    if apart:
        detail += ("; on another address, which does not collide (this peering's edge router binds its own"
                   " link address): " + "; ".join(apart))
    return Result(check, label, PASS, detail, facts=facts_out)


def edge_bind_address(repo, work, edge_group, environ=None):
    """The address this peering's edge router will listen on, and where that
    came from: FED_EDGE_BIND_ADDRESS; else apply's rendered
    goat_zenoh_edge_bind_address (the link address from the agreement); else a
    value the deployment declares for the edge group; else "pending" -- apply
    renders the link address at phase 9 (an agreement without a transport stops
    at phase 11), so before then the address is not known, and it is not the
    role's 0.0.0.0 default."""
    environ = os.environ if environ is None else environ
    if environ.get("FED_EDGE_BIND_ADDRESS", ""):
        return environ["FED_EDGE_BIND_ADDRESS"], "$FED_EDGE_BIND_ADDRESS"
    applied = Path(work) / "applied/ops/ansible/group_vars" / edge_group
    for f in sorted(applied.glob("*.yml")) if applied.is_dir() else []:
        v = _plain_yaml_value(f, "goat_zenoh_edge_bind_address")
        if v:
            return str(v), str(f)
    for g in (edge_group, "peering_edges", "all"):
        v = _group_var_raw(repo, g, "goat_zenoh_edge_bind_address")
        if v is TEMPLATED:
            return "pending", f"group_vars/{g}: goat_zenoh_edge_bind_address is templated (rendered in the play)"
        if v not in (None, ""):
            return str(v), f"group_vars/{g}: goat_zenoh_edge_bind_address"
    return "pending", "the link address apply renders at phase 9"


def check_edge_ports(facts, edge_hosts, wg_port, wg_interface, edge_port, edge_container, edge_group,
                     edge_bind=None):
    """edge_bind: where this peering's edge router will listen (`collides`);
    None compares the port alone."""
    wanted = [("udp", wg_port, "", wg_interface, "tunnel listen port", None),
              ("tcp", edge_port, edge_container, "", "edge router listen port", edge_bind)]
    fix = (f"Choose ports nothing else on the edge holds (NetBird holds UDP 51820 on a mesh host):\n"
           f"pin them in the peering declaration (goatbuilder.yaml peerings: values: wg_listen_port /\n"
           f"edge_listen_port), or set peering_wg_listen_port / goat_zenoh_edge_listen_port in\n"
           f"group_vars/{edge_group}/, then run phase 1 again.")
    return _port_check("edge-ports", "edge ports free", "GB-131", edge_hosts, facts, wanted, fix)


def check_core_ports(facts, core_hosts, metrics_port, republisher_container, core_group):
    wanted = [("tcp", metrics_port, republisher_container, "", "republisher metrics port", None)]
    fix = (f"Choose a metrics port nothing else on the core holds: pin republisher_metrics_port in the\n"
           f"peering declaration (goatbuilder.yaml peerings: values:), or set\n"
           f"goat_fed_republisher_metrics_port in group_vars/{core_group}/. One port per peering on a\n"
           f"shared core host.")
    return _port_check("core-ports", "core metrics port free", "GB-132", core_hosts, facts, wanted, fix)


# ---------------------------------------------------------------------------
# Our SPIRE server's bundle endpoint, from the same probe (GB-638)
#
# Phase 13 forwards the partner's bundle refreshes, arriving on our link
# address, to <peering_spire_server_addr>:<peering_spire_server_bundle_port>,
# where roles/spire publishes the server's bundle endpoint when the site that
# runs it sets spire_federation_enabled and
# spire_federation_publish_bundle_endpoint. A goatlite's SPIRE server is
# deployed with neither, so nothing answers there: phase 13 still completes,
# and phase 14's spire/refresh fails on both sides. Read before any phase
# changes a machine.
# ---------------------------------------------------------------------------

SPIRE_SITE_LINES = (
    ("spire_federation_enabled", "true"),
    ("spire_federation_publish_bundle_endpoint", "true"),
    ("spire_federation_bundle_host_bind", '"{{ mesh_ip_a }}"'),
)


def _first_group_var(repo, groups, var):
    """(group, value) of the first of `groups` whose group_vars set `var`, the
    value TEMPLATED when it is an expression; (None, None) when none does."""
    for g in groups:
        if not g:
            continue
        v = _group_var_raw(repo, g, var)
        if v is not None:
            return g, v
    return None, None


def spire_bundle_inputs(repo, edge_group):
    """What phase 13 reads for its inbound forward, where the plays read it: the
    edge group, then peering_edges, then all, then the roles' defaults.
    {enabled, server_host, server_addr, port, port_from, container}; a value
    that is unset or templated is None (server_addr and port) or "" (the host)."""
    groups = (edge_group, "peering_edges", "all")
    _, enabled = _first_group_var(repo, groups, "peering_spire_enabled")
    if enabled is None:
        enabled = role_default(repo, "goat-peering-spire", "peering_spire_enabled")
    _, server_host = _first_group_var(repo, groups, "peering_spire_server_host")
    _, server_addr = _first_group_var(repo, groups, "peering_spire_server_addr")
    port, port_from = None, ""
    for var in ("peering_spire_server_bundle_port", "spire_federation_bundle_host_port"):
        g, v = _first_group_var(repo, groups, var)
        if v is TEMPLATED:
            continue
        if v is not None:
            port, port_from = v, f"group_vars/{g}: {var}"
            break
    if port is None:
        v = role_default(repo, "spire", "spire_federation_bundle_host_port")
        if v is not None:
            port, port_from = v, "roles/spire default spire_federation_bundle_host_port"
    _, container = _first_group_var(repo, groups, "peering_spire_container")
    if container is None or container is TEMPLATED:
        container = role_default(repo, "goat-peering-spire", "peering_spire_container") or "spire-server"
    plain = lambda v: None if v is TEMPLATED or v in (None, "") else str(v).strip()  # noqa: E731
    return {
        "enabled": enabled is True or str(enabled).strip().lower() in ("true", "yes", "1"),
        "server_host": plain(server_host) or "",
        "server_addr": plain(server_addr),
        "port": plain(port),
        "port_from": port_from,
        "container": str(container),
    }


def spire_site_settings(repo, hosts_group):
    """What the site's own group_vars say of the bundle endpoint, as
    [(file, var, value)], for the refusal: where the switch is and how it is set."""
    if not hosts_group:
        return []
    gv = Path(repo) / "ops/ansible/group_vars"
    out = []
    for var, _ in SPIRE_SITE_LINES:
        for cand in [gv / f"{hosts_group}.yml", gv / f"{hosts_group}.yaml"] + sorted(
                Path(p) for p in glob.glob(str(gv / hosts_group / "*.y*ml"))):
            if cand.is_file() and _yaml_value(cand, var) is not None:
                try:
                    import yaml
                    raw = (yaml.safe_load(cand.read_text()) or {}).get(var)
                except Exception:  # noqa: BLE001
                    raw = None
                out.append((str(cand.relative_to(repo)), var, raw))
    return out


def spire_bundle_fix(env_name, hosts_group, port):
    """The fix: the lines that publish the bundle endpoint, the file, and the
    standup step that deploys them."""
    site = env_name or "<env>"
    where = (f"group_vars/{hosts_group}/spire.yml" if hosts_group
             else "group_vars/<site>_hosts/spire.yml")
    lines = "".join(f"  {var}: {val}\n" for var, val in SPIRE_SITE_LINES)
    lines += f'  spire_federation_bundle_host_port: "{port or "8444"}"\n'
    return (f"In ops/ansible/{where} (the site that runs our SPIRE server) set:\n{lines}"
            f"Recognition is not authorization: this publishes our PUBLIC bundle on the host's own\n"
            f"mesh address, and what the partner may do stays the edge's access control. Commit, then\n"
            f"deploy SPIRE with standup's phase 9, before phase 10 of this peering:\n"
            f"  goatbuilder standup {site} --site {site} --from 9 --to 9\n"
            f"and run phase 1 again.")


def check_spire_bundle(facts, inputs, core_hosts, env_name="", hosts_group="", site_settings=()):
    """GB-638: the SPIRE server host publishes its bundle endpoint where phase
    13's inbound forward will dial it. `inputs` is spire_bundle_inputs()."""
    label = "SPIRE bundle endpoint published"
    if not inputs["enabled"]:
        return Result("spire-bundle", label, NA,
                      "peering_spire_enabled is not true for the edge group: phase 13 federates no SPIRE trust domain")
    host = inputs["server_host"]
    port = inputs["port"]
    if not host:
        return Result("spire-bundle", label, BLOCKED,
                      "peering_spire_server_host is not set for the edge group", "GB-130",
                      "goatbuilder federate allocate writes it from the peering's hosts: core; run it again.")
    if not port or not str(port).isdigit():
        return Result("spire-bundle", label, BLOCKED,
                      "the bundle port phase 13 forwards to (peering_spire_server_bundle_port) does not resolve "
                      "outside a play", "GB-130",
                      "Set peering_spire_server_bundle_port to a port number in the edge group's group_vars.")
    if host not in facts:
        why = "" if host in core_hosts else f" (it is not in the core group {', '.join(core_hosts) or '(empty)'})"
        return Result("spire-bundle", label, FAIL, f"no probe answer from {host}{why}", "GB-133",
                      "Check the host is reachable with the inventory the plays use; the probe output above\n"
                      "says why ansible could not read it.")
    if not facts[host].get("ss_ok", True):
        return Result("spire-bundle", label, FAIL, f"{host}: `ss` could not list listening sockets", "GB-133",
                      "Install iproute2 on the host, or read its listening sockets by hand.")
    addr = inputs["server_addr"]
    target = f"{addr or host}:{port}"
    found = holders(facts[host], "tcp", int(port), inputs["container"])
    ours = [(d, a) for d, o, a in found if o]
    at_target = [d for d, a in ours if addr is None or collides(a, addr)]
    if at_target:
        return Result("spire-bundle", label, PASS, f"{host}: {'; '.join(at_target)}",
                      facts={"target": target})
    if ours:
        held = f"{inputs['container']} publishes it elsewhere: " + "; ".join(d for d, _ in ours)
    elif found:
        held = "held by something else: " + "; ".join(d for d, _, _ in found)
    else:
        held = "nothing listens there"
    said = "; ".join(f"{f} sets {v}: {json.dumps(val) if not isinstance(val, str) else val}"
                     for f, v, val in site_settings)
    detail = (f"{host}: phase 13 forwards the partner's bundle refreshes to {target}, and {held}. "
              f"Container {inputs['container']} serves no bundle endpoint there, so phase 14's spire/refresh "
              f"fails on both sides" + (f" ({said})" if said else ""))
    return Result("spire-bundle", label, FAIL, detail, "GB-638",
                  spire_bundle_fix(env_name, hosts_group, port), {"target": target})


# ---------------------------------------------------------------------------
# Host clocks, from the same probe (ADR 1232, docs/design/peer-fault-handling.md)
#
# A Zenoh router refuses a timestamp more than 500 ms ahead of its own clock.
# Two federated fabrics are synchronized separately, and before the tunnel
# exists neither side can read the other's clock, so each host is judged
# against UTC as its own time service reports it. Half the router limit is the
# budget: the other side may be off by as much in the other direction.
# ---------------------------------------------------------------------------

CLOCK_ROUTER_LIMIT_MS = 500
CLOCK_BUDGET_MS = 250
CLOCK_COMMANDS = ("chronyc -c tracking", "timedatectl show -p NTPSynchronized -p TimeUSec")
# chrony's reference id for its own local clock (`local stratum N`), and for no
# reference at all.
_CHRONY_LOCAL_REFIDS = {"7F7F0101"}
_CHRONY_NO_REFID = "00000000"
_CHRONY_SYNCED_LEAP = {"Normal", "Insert second", "Delete second"}


def clock_budget(environ=None):
    """(budget in ms, None) from FED_CLOCK_BUDGET_MS, else the default; or
    (None, why) when the value set is not a whole number from 1 to the router
    limit."""
    environ = os.environ if environ is None else environ
    raw = str(environ.get("FED_CLOCK_BUDGET_MS", "")).strip()
    if not raw:
        return CLOCK_BUDGET_MS, None
    if raw.isdigit() and 0 < int(raw) <= CLOCK_ROUTER_LIMIT_MS:
        return int(raw), None
    return None, (f"{raw} is not a whole number of milliseconds from 1 to {CLOCK_ROUTER_LIMIT_MS} "
                  f"(the router limit); unset it for the default {CLOCK_BUDGET_MS}")


def parse_chrony_tracking(out):
    """`chronyc -c tracking` -> {reference_id, reference, stratum, offset_s,
    root_dispersion_s, leap}, or None when it is not that report. The CSV
    fields, in order: reference id, reference name, stratum, reference time,
    system time offset, last offset, RMS offset, frequency, residual frequency,
    skew, root delay, root dispersion, update interval, leap status."""
    for line in text(out).splitlines():
        if not line.strip():
            continue
        f = line.strip().split(",")
        if len(f) < 14:
            return None
        try:
            return {"reference_id": f[0].upper(), "reference": f[1], "stratum": int(f[2]),
                    "offset_s": float(f[4]), "root_dispersion_s": float(f[11]), "leap": f[13].strip()}
        except ValueError:
            return None
    return None


def parse_timedatectl(out):
    """`timedatectl show -p NTPSynchronized -p TimeUSec` -> {synchronized,
    time_usec}, or None when it does not say whether the clock is synchronized."""
    kv = {}
    for line in text(out).splitlines():
        k, sep, v = line.partition("=")
        if sep:
            kv[k.strip()] = v.strip()
    if kv.get("NTPSynchronized") not in ("yes", "no"):
        return None
    return {"synchronized": kv["NTPSynchronized"] == "yes", "time_usec": kv.get("TimeUSec", "")}


def read_clock(facts):
    """One host's clock as its time service reports it: chrony's tracking
    report when chronyd answered, else systemd's synchronization flag. None
    when neither could be read. Each reading says whether it is grounded: the
    host is synchronized to a reference outside itself."""
    if facts.get("chrony_ok"):
        c = parse_chrony_tracking(facts.get("chrony", ""))
        if c:
            local = c["reference_id"] in _CHRONY_LOCAL_REFIDS
            none = c["reference_id"] == _CHRONY_NO_REFID or not c["reference_id"]
            synced = c["leap"] in _CHRONY_SYNCED_LEAP and not local and not none
            if local:
                why = "chrony follows only this host's own local clock"
            elif none or not synced:
                why = f"chrony leap status {c['leap'] or 'empty'}, no reference"
            else:
                why = ""
            return {"method": "chrony", "synchronized": synced, "grounded": synced, "why": why,
                    "offset_ms": round(abs(c["offset_s"]) * 1000, 3), "chrony_system_time_s": c["offset_s"],
                    "reference": c["reference"] or c["reference_id"], "stratum": c["stratum"],
                    "root_dispersion_ms": round(c["root_dispersion_s"] * 1000, 3)}
    if facts.get("timedatectl_ok"):
        t = parse_timedatectl(facts.get("timedatectl", ""))
        if t:
            return {"method": "timedatectl", "synchronized": t["synchronized"], "grounded": t["synchronized"],
                    "why": "" if t["synchronized"] else "timedatectl NTPSynchronized=no",
                    "offset_ms": None, "time_usec": t["time_usec"]}
    return None


def check_clock(facts, groups, budget_ms):
    """groups: [(side, group, hosts)] for the sides this run checks. PASS only
    when every host's clock was read, is synchronized to an outside reference,
    and, where the time service reports an offset, is within the budget. A host
    whose clock was not read is never a pass: SKIP when nothing failed."""
    label = "clock synchronized"
    limit = CLOCK_ROUTER_LIMIT_MS
    if not any(hosts for _, _, hosts in groups):
        return Result("clock", label, BLOCKED, "the inventory groups list no host ("
                      + ", ".join(f"[{g}]" for _, g, _ in groups) + ")", "GB-130",
                      "name the hosts in the inventory groups (the inventory checks above say which)")
    passed, failed, unread, out = [], [], [], {}
    for side, group, hosts in groups:
        if not hosts:
            unread.append(f"[{group}] lists no host, so the {side}'s clock was not read")
        for h in hosts:
            if h not in facts:
                unread.append(f"{h}: no probe answer")
                continue
            r = read_clock(facts[h])
            if r is None:
                unread.append(f"{h}: no time service answered (tried {' and '.join(CLOCK_COMMANDS)})")
                out[h] = {"side": side, "read": False}
                continue
            out[h] = dict(r, side=side, read=True)
            if not r["synchronized"]:
                failed.append(f"{h}: not synchronized ({r['why']}); budget {budget_ms} ms, router limit {limit} ms")
            elif r["offset_ms"] is not None and r["offset_ms"] > budget_ms:
                failed.append(f"{h}: offset {r['offset_ms']:.1f} ms from UTC, over the {budget_ms} ms budget "
                              f"(router limit {limit} ms)")
            elif r["offset_ms"] is None:
                passed.append(f"{h} synchronized ({r['method']}; it reports no offset)")
            else:
                passed.append(f"{h} offset {r['offset_ms']:.1f} ms ({r['method']}, stratum {r['stratum']})")
    facts_out = {"budget_ms": budget_ms, "router_limit_ms": limit, "hosts": out}
    if failed:
        detail = "; ".join(failed) + ("; not read: " + "; ".join(unread) if unread else "")
        hosts = ", ".join(sorted({f.split(":", 1)[0] for f in failed}))
        return Result("clock", label, FAIL, detail, "GB-268",
                      f"Repair time synchronization on {hosts}: its time service must follow an outside\n"
                      f"reference and hold the clock within {budget_ms} ms of it. Check with `chronyc tracking`\n"
                      f"or `timedatectl show`, then run phase 1 again.", facts_out)
    if unread:
        return Result("clock", label, SKIP, "clock NOT verified: " + "; ".join(unread)
                      + ("; read and within budget: " + ", ".join(passed) if passed else ""), "GB-268",
                      "Make the host's time service readable (chronyd answering `chronyc -c tracking`, or\n"
                      "systemd answering `timedatectl show`) and the host reachable by the probe, then run\n"
                      "phase 1 again.", facts_out)
    return Result("clock", label, PASS, ", ".join(passed) + f"; budget {budget_ms} ms of the {limit} ms router limit",
                  facts=facts_out)


# ---------------------------------------------------------------------------
# The core router: the selection contract of goat federate init
# (crates/goat-federation/src/derive.rs select_router,
# docs/design/federation-router-discovery.md). fixtures/router-discovery.json
# holds cases both implementations are tested against.
# ---------------------------------------------------------------------------

CORE_ROLE = "zenoh-core"
ROUTER_LIST_FORMAT = '{{.ID}}\t{{.Names}}\t{{.Label "org.goat.component"}}'
ROUTER_INSPECT_FORMAT = {"docker": "{{.Id}}\t{{.State.Running}}\t{{.Config.Image}}",
                         "podman": "{{.ID}}\t{{.State.Running}}\t{{.Config.Image}}"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def container_name(v):
    return bool(v) and bool(_NAME.fullmatch(v))


def select_router(selected, tools, call):
    """call(tool, args) -> (ok, stdout_or_error). Returns ("ok", id, tool) or
    ("none"|"many"|"invalid", message, None)."""
    if selected and not container_name(selected):
        return ("invalid", "FED_ROUTER_CONTAINER must be a container name or ID, not an option or expression", None)
    found, attempts = [], []
    for tool in tools:
        if selected:
            candidates = [selected]
        else:
            ok, out = call(tool, ["ps", "--no-trunc", "--format", ROUTER_LIST_FORMAT])
            if not ok:
                attempts.append(f"{tool}: {out}")
                continue
            candidates = []
            for line in out.splitlines():
                if not line:
                    continue
                parts = line.split("\t")
                if len(parts) != 3 or not container_name(parts[0]) or not container_name(parts[1]):
                    return ("invalid", f"{tool}: could not parse the running container listing", None)
                if parts[2] == CORE_ROLE or parts[1] == "goat-zenoh" or parts[1].endswith("-zenoh-router"):
                    candidates.append(parts[0])
        for name in candidates:
            ok, out = call(tool, ["inspect", "--type", "container", "--format", ROUTER_INSPECT_FORMAT[tool], name])
            parts = out.strip().split("\t") if ok else []
            if not ok or len(parts) != 3 or not container_name(parts[0]) or parts[1] != "true" or not parts[2]:
                attempts.append(f"{tool}: " + (out if not ok else f"container {name}: no complete running-container observation"))
                continue
            if not any(f[0] == parts[0] for f in found):
                found.append((parts[0], tool))
    if len(found) == 1:
        return ("ok", found[0][0], found[0][1])
    if not found:
        return ("none", "no running core router found; discovery accepts org.goat.component=zenoh-core, "
                "standard *-zenoh-router names and legacy goat-zenoh. Attempts: " + " | ".join(attempts), None)
    return ("many", "multiple running core routers found (" + ", ".join(f"{t}:{i}" for i, t in found) + ")", None)


def effective_docker_host(router_docker_host, environ=None):
    """The daemon phase 3 reads: FED_ROUTER_DOCKER_HOST (the drivers put it in
    DOCKER_HOST for init), else an ambient DOCKER_HOST, else none (local)."""
    environ = os.environ if environ is None else environ
    return router_docker_host or environ.get("DOCKER_HOST", "")


def docker_caller(docker_host, runner=None):
    runner = runner or run
    env = dict(os.environ)
    if docker_host:
        env["DOCKER_HOST"] = docker_host

    def call(tool, args):
        rc, out, err = runner([tool] + list(args), env=env)
        if rc != 0:
            return False, (text(err).strip() or f"{tool} exited {rc}")
        return True, text(out)
    return call


def router_tools(docker_host):
    # An explicit daemon is Docker only: an unreachable remote core is never
    # replaced by a local Podman observation (derive.rs router_tools).
    return ["docker"] if docker_host else ["docker", "podman"]


def check_core_router(docker_host, selected, call):
    verdict, what, tool = select_router(selected, router_tools(docker_host), call)
    where = f"DOCKER_HOST={docker_host}" if docker_host else "the local container runtime"
    if verdict == "ok":
        return Result("core-router", "core router found", PASS, f"{tool} container {what[:12]} on {where}",
                      facts={"id": what, "tool": tool})
    if verdict == "many":
        return Result("core-router", "core router found", FAIL, what, "GB-139",
                      "Set FED_ROUTER_CONTAINER to the core router's name or ID.")
    sources = os.environ.get("FED_ROUTER_DOCKER_HOST_SOURCES", "")
    looked = ("\nFED_ROUTER_DOCKER_HOST was not derived: goatbuilder looked in " + sources + ".\n"
              "Declare the core host there.") if sources and not docker_host else ""
    return Result("core-router", "core router found", FAIL, f"{what} (looked on {where})", "GB-138",
                  "Phase 3 reads the core router the same way. Point FED_ROUTER_DOCKER_HOST at the core host\n"
                  "(ssh://<user>@<core>; goatbuilder derives it from the peering's hosts.core or the inventory\n"
                  "group <peering>_core), or set FED_ROUTER_CONTAINER to its name or ID." + looked)


# ---------------------------------------------------------------------------
# Receive stores (docs/design/federation-ingress-storage-preflight.md)
# ---------------------------------------------------------------------------

def _ingress_filter(repo):
    path = Path(repo) / "ops/ansible/filter_plugins/zenoh_ingress.py"
    spec = importlib.util.spec_from_file_location("goat_preflight_zenoh_ingress", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.zenoh_ingress_storage_check


def required_ingress_scopes(repo, edge_group, counterparty, work):
    """What the edge admits from them, and where that came from: the rendered
    edge vars when apply has run (deployed first, then this run's), else the
    spec's one rule, `from/<their sovereign_id>/**` (compose publish_under)."""
    name = f"federation-{counterparty}.yml"
    for p in [Path(repo) / "ops/ansible/group_vars" / edge_group / name,
              Path(work) / "applied/ops/ansible/group_vars" / edge_group / name]:
        v = _plain_yaml_value(p, "goat_zenoh_edge_ingress_key_exprs")
        if isinstance(v, list) and v:
            return [str(x) for x in v], str(p)
    return [f"from/{counterparty}/**"], "the spec's wire name for the counterparty (from/<them>/**)"


def admitted(config_text, counterparty):
    """Whether the core's configuration already admits the counterparty: the ACL
    subject the goat-zenoh role renders for a declared peering
    (`sovereign-<them>`, templates/config.json5.j2) or the one apply's fragment
    splices in (`fed-<them>`)."""
    who = re.escape(counterparty)
    return re.search(rf"""["']?id["']?\s*:\s*["'](?:sovereign|fed)-{who}["']""", config_text) is not None


def check_ingress_stores(repo, receives, required, source, router, call, config_path, counterparty=None):
    """router: (tool, id) or None. With `counterparty`, a peering the core does
    not admit yet is NOT APPLICABLE: its receive store appears when it is
    admitted at phase 10."""
    label = "core receive stores"
    if not receives:
        return Result("ingress-stores", label, NA, "the declaration accepts nothing ([data] accept_* absent)")
    if router is None:
        return Result("ingress-stores", label, BLOCKED, "no core router to read (see the core router check)", "GB-138")
    tool, rid = router
    ok, out = call(tool, ["exec", rid, "cat", config_path])
    if not ok:
        # Never echo the read: a core config can hold credentials.
        return Result("ingress-stores", label, SKIP,
                      f"the core configuration at {config_path} could not be read; receive scopes NOT verified",
                      "GB-137",
                      "Set FED_CORE_CONFIG_PATH to where the core router reads its configuration, or\n"
                      "inspect the core's storages through its own approved workflow.")
    if counterparty and not admitted(out, counterparty):
        return Result("ingress-stores", label, NA,
                      f"not yet expected: the core does not admit {counterparty} yet, and its receive store is "
                      f"created when the peering is admitted at phase 10 (checked again before phases 11-13)")
    report = _ingress_filter(repo)(out, required)
    if report["error"]:
        return Result("ingress-stores", label, FAIL, report["error"], "GB-136",
                      "Fix the core's storage_manager configuration so it can be inspected.")
    if report["missing"]:
        wide = [s for s in report["observed"] if s.endswith("/**") and any(
            r.startswith(s[:-2]) and r != s for r in report["missing"])]
        detail = "no store for " + ", ".join(report["missing"]) + f" (required by {source})"
        if wide:
            detail += "; the wider " + ", ".join(wide) + " does not count: the edge refuses a subscriber wider than its grant"
        return Result("ingress-stores", label, FAIL, detail, "GB-136",
                      "Add a receive store on the core whose key_expr equals each admitted scope (the goat-zenoh\n"
                      "role renders one per partner); keep a historical from/** store beside it if you need its data.",
                      {"observed": report["observed"], "missing": report["missing"]})
    return Result("ingress-stores", label, PASS, "a store matches each admitted scope: " + ", ".join(required))


# ---------------------------------------------------------------------------
# Slot anchors (ops/scripts/sync-slot-anchors.py --check)
# ---------------------------------------------------------------------------

def slot_anchor_file(repo, env):
    return Path(repo) / "ops/ansible/group_vars" / f"{env.replace('-', '_')}_hosts" / "zenoh-lazy-storage.yml"


def slot_check_command(repo, env, registry):
    """registry: {store, db, pg_ssh, pg_container, pg_db, pg_schema, pg_user} (empty = not given)."""
    argv = ["python3", str(Path(repo) / "ops/scripts/sync-slot-anchors.py"), "--env", env, "--check"]
    store = registry.get("store") or "sqlite"
    if store == "postgres":
        argv += ["--registry-store", "postgres"]
        for flag, key in (("--pg-ssh", "pg_ssh"), ("--pg-container", "pg_container"),
                          ("--pg-db", "pg_db"), ("--pg-schema", "pg_schema"), ("--pg-user", "pg_user")):
            if registry.get(key):
                argv += [flag, registry[key]]
    else:
        argv += ["--db", registry.get("db", "")]
    return argv


def check_slot_anchors(repo, env, registry, runner=None):
    """The committed slot list against the registry. Callable on its own: the
    phase-10 restart step calls it again just before the restart
    (`preflight.py <peering> --work <dir> --only slot-anchors`)."""
    runner = runner or run
    label = "slot list equals registry"
    if not env:
        return Result("slot-anchors", label, BLOCKED, "no environment to read the slot list of", "GB-130",
                      "the peering's environment (goatbuilder.yaml peerings: environment), or $FED_SLOT_ENV")
    f = slot_anchor_file(repo, env)
    if not f.is_file():
        return Result("slot-anchors", label, NA, f"no {f.relative_to(repo)}: this deployment declares no lazy slot storage")
    store = registry.get("store") or "sqlite"
    if store == "sqlite" and not registry.get("db"):
        return Result("slot-anchors", label, BLOCKED, "the slot registry is not named", "GB-130",
                      "FED_SLOT_DB (the portal registry.db), or FED_SLOT_REGISTRY_STORE=postgres with\n"
                      "FED_SLOT_PG_SSH (group_vars: portal_store, portal_db_* are read for the rest)")
    rc, out, err = runner(slot_check_command(repo, env, registry), timeout=180)
    said = (text(out) + text(err)).strip()
    if rc == 0:
        return Result("slot-anchors", label, PASS, said.splitlines()[0] if said else "in sync")
    if rc == 1:
        return Result("slot-anchors", label, FAIL, " / ".join(said.splitlines()[:8]), "GB-134",
                      f"Regenerate the list and commit it before the core router restarts:\n"
                      f"  {' '.join(a for a in slot_check_command(repo, env, registry) if a != '--check')}\n"
                      f"(the same command without --check writes it). Slots minted between this check and the\n"
                      f"restart drift it again; the restart step runs this check once more.")
    return Result("slot-anchors", label, FAIL, " / ".join(said.splitlines()[-3:]) or f"exit {rc}", "GB-135",
                  "The registry could not be read, which is not a verdict on drift: check the registry path or\n"
                  "the management host named by FED_SLOT_PG_SSH.")


# ---------------------------------------------------------------------------
# Our CA and its signing key (what phase 8 mints with)
# ---------------------------------------------------------------------------

def _pubkey_of_cert(cert, runner):
    rc, out, _ = runner(["openssl", "x509", "-in", str(cert), "-noout", "-pubkey"])
    return text(out).strip() if rc == 0 else None


def _pubkey_of_key(key_bytes, runner):
    rc, out, _ = runner(["openssl", "pkey", "-pubout"], input_bytes=key_bytes)
    return text(out).strip() if rc == 0 else None


def _ca_key_source():
    """Phase 8's rule for which CA key it signs with (ca_key_source.py), loaded
    from this file's own directory when a check needs it. Not at import:
    join-node's clock check loads this file by path from a checkout that may
    carry it alone."""
    path = Path(__file__).resolve().parent / "ca_key_source.py"
    spec = importlib.util.spec_from_file_location("goat_preflight_ca_key_source", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AGE_HEADERS = (b"age-encryption.org/", b"-----BEGIN AGE ENCRYPTED FILE-----")


def age_encrypted(path):
    """Whether the key file at `path` is encrypted with age: its name ends
    `.age`, or it starts with an age header (binary or armored). Reads the
    header only; nothing is decrypted."""
    if str(path).endswith(".age"):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError:
        return False
    return head.startswith(AGE_HEADERS)


def check_signing_ca(ca_cert, ca_key, ca_key_age, age_identity, runner=None, from_age=""):
    """`from_age` is FED_CA_KEY_FROM_AGE: the key is the one phase 8 would sign
    with, by phase 8's own rule (ca_key_source.py), and only that one is
    opened."""
    runner = runner or run
    label = "signing CA (phase 8)"
    if not ca_cert:
        return Result("signing-ca", label, BLOCKED, "no CA certificate named", "GB-130",
                      "FED_CA_CERT, or goat_federation_ca_cert in the edge group's vars (goatbuilder derives\n"
                      "it from ops/ansible/enrollment/ca/<site>/root-cert.pem, the portal's own CA)")
    if not Path(ca_cert).is_file():
        return Result("signing-ca", label, FAIL, f"{ca_cert} does not exist", "GB-140",
                      "Name our own CA certificate (never the counterparty's).")
    rc, out, _ = runner(["openssl", "x509", "-in", str(ca_cert), "-noout", "-ext", "basicConstraints"])
    if rc != 0:
        return Result("signing-ca", label, FAIL, f"{ca_cert} is not a PEM certificate openssl can read", "GB-140",
                      "Name our own CA certificate (PEM).")
    if "CA:TRUE" not in text(out).replace(" ", ""):
        return Result("signing-ca", label, FAIL, f"{ca_cert} is not a CA certificate (basicConstraints CA:FALSE or absent)",
                      "GB-140", "Name the CA that issues our leaves, not a leaf.")
    cert_pub = _pubkey_of_cert(ca_cert, runner)
    ca_key_source = _ca_key_source()
    kind, _ = ca_key_source.phase8_ca_key(ca_key, ca_key_age, from_age)
    if kind == "age-not-opted-in":
        return Result("signing-ca", label, BLOCKED,
                      f"phase 8 does not open {ca_key_age} without the opt-in, and no other CA key is named", "GB-130",
                      f"Opt in to the age-encrypted key: {ca_key_source.OPT_IN}; or name a key file\n"
                      "with FED_CA_KEY / goat_federation_ca_key.")
    if kind == "file":
        if not Path(ca_key).is_file():
            return Result("signing-ca", label, FAIL, f"{ca_key} does not exist", "GB-141",
                          "FED_CA_KEY names our CA's private key (PEM).")
        if age_encrypted(ca_key):
            return Result("signing-ca", label, FAIL,
                          f"{ca_key} is encrypted with age, and FED_CA_KEY is read as a plain PEM key", "GB-141",
                          "Name it as the age-encrypted key: secrets.federation.ca_key in goatbuilder.yaml,\n"
                          "goat_federation_ca_key_age in the edge group's vars, or FED_CA_KEY_AGE (not FED_CA_KEY /\n"
                          f"goat_federation_ca_key); and opt in: {ca_key_source.OPT_IN}.")
        key_pub = _pubkey_of_key(Path(ca_key).read_bytes(), runner)
        how = ca_key
    elif kind == "age":
        if not Path(ca_key_age).is_file():
            return Result("signing-ca", label, FAIL, f"{ca_key_age} does not exist", "GB-141",
                          "The deployment keeps its CA key at <deploy.state_dir>/<site>-ca/ca.key.age; restore it\n"
                          "there, or name it with goat_federation_ca_key_age / FED_CA_KEY_AGE.")
        if not age_identity or not Path(age_identity).is_file():
            return Result("signing-ca", label, FAIL, f"no age identity at {age_identity or '(unset)'} to open {ca_key_age}",
                          "GB-141", "FED_AGE_IDENTITY, or goat_federation_age_identity (the portal role reads\n"
                          "~/.config/age/keys.txt).")
        rc, key_bytes, err = runner(["age", "-d", "-i", str(age_identity), str(ca_key_age)])
        if rc != 0:
            return Result("signing-ca", label, FAIL, f"{ca_key_age} did not decrypt with {age_identity}: "
                          f"{text(err).strip()[:200]}", "GB-141",
                          "Use the age identity the key was encrypted to.")
        # In memory only: the plaintext key is piped to openssl and dropped.
        key_pub = _pubkey_of_key(key_bytes, runner)
        del key_bytes
        how = f"{ca_key_age} (age)"
    else:
        return Result("signing-ca", label, BLOCKED, "no CA signing key named", "GB-130",
                      "FED_CA_KEY (PEM) or FED_CA_KEY_AGE (the deployment's ca.key.age, derived from\n"
                      "deploy.state_dir and the peering's site)")
    if not key_pub:
        return Result("signing-ca", label, FAIL, f"{how} is not a private key openssl can read", "GB-141",
                      "Name our CA's private key.")
    if cert_pub is None or key_pub != cert_pub:
        return Result("signing-ca", label, FAIL, f"{how} does not match {ca_cert}", "GB-141",
                      "The key and the certificate must be one CA.")
    return Result("signing-ca", label, PASS, f"{ca_cert}, key {how}")
