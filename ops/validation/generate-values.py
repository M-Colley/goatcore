#!/usr/bin/env python3
"""generate-values.py — derive a goatnet's acceptance-gate value set from its own config.

The phase-13 acceptance gate (`run-acceptance.py`) resolves every probe against a
flat `--values` map (site_dns_zone, mesh_ip_a, orin_a, the applies_when flags, …).
Nothing produced that map, so a fresh goatnet reached the finish gate and every row
came back `<UNRESOLVED>` — a gate that cannot render a verdict. This closes that gap:
it reads the goatnet's group_vars + inventory and writes
`ops/validation/values-<env>.yaml`, so the gate is resolvable by construction.

It derives, never invents: every value comes from the committed config
(`group_vars/<group>/vars.yml`, the presence of `pubsub-state.yml`, and the
inventory group's hosts). Values it cannot find are simply omitted — the gate then
reports those rows UNKNOWN with a named reason, which is honest, not a false pass.

Usage:  ops/validation/generate-values.py <env>            # writes ops/validation/values-<env>.yaml
        ops/validation/generate-values.py <env> --stdout   # print, write nothing
        ops/validation/generate-values.py --self-test
"""
import ipaddress
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
GV = REPO / "ops/ansible/group_vars"
INV = REPO / "ops/ansible/inventory/mgmt-hosts.ini"
# The mesh override inventory (loaded AFTER mgmt-hosts.ini by every play that
# reaches a goatnet over its mesh). mgmt-hosts.ini carries LAN or SSM addresses
# a laptop cannot reach, and the acceptance rows the daily review prescribes
# must be able to SSH the host without a hand --var. Addresses here win when present.
MESH_INV = REPO / "ops/ansible/inventory/mgmt-hosts-mesh.ini"
PINS = REPO / "ops/pins/fleet-pins.yaml"

# group_vars leaf keys the gate's value set needs, and their default when absent.
SCALAR_KEYS = {
    "site_dns_zone": None,
    "public_mgmt_fqdn": None,      # falls back to site_dns_zone below
    "mesh_ip_a": None,
    "mesh_ip_b": None,
    "name_snapshot_enabled": "false",
    "onboard_runner_enabled": "false",
    "has_obs_host": "false",
    # ADR 1183 rescue classes — gate the break-glass rows. A site that declares
    # it has none reads N/A, which is the honest verdict; a site that declares
    # one and never converged it reads FAIL, which is the point.
    "has_breakglass_node": "false",
    "has_network_jump_node": "false",
    # A simple boundary (ADR 1253) has no site key: a machine in its group is one.
    "has_simple_boundary": "false",
    # Nor does a goat-processors machine (ADR 1275 2d): its group's machine is one.
    "has_goat_processors": "false",
    # Nor does a scapegoat machine: its group's machine is one.
    "has_scapegoat": "false",
    "intra_site_pair": "false",
    "rosenpass_enabled": "false",  # gates the PQ-negotiated acceptance row
    # Gate the ML-KEM rows (ADR 1303); pq_mlkem_strict implies enabled.
    "pq_mlkem_enabled": "false",
    "pq_mlkem_strict": "false",
    # Federation axis (ADR 1084). participates_in_spock = this node runs
    # inter-site Spock at all; goatnet_founder = true (the default when unset,
    # per node-addition.md §3) means this node IS the goatnet's origin, false
    # means it JOINS an existing one. Both are needed to derive `spock_joiner`
    # below, the predicate the inter-site federation rows gate on.
    "participates_in_spock": "false",
    "goatnet_founder": "true",
    # The assay's probe identity (goatnet-acceptance-suite.md §"The probe
    # identity"): when true, the goat CLI rows run as the non-person context
    # `assay-probe` on the site's first management machine.
    "assay_probe_enabled": "false",
    # A joiner that does not run signal federation writes down why; the
    # checkpoint 3 row (fed-signal-federation-proven) reads SKIP with that reason
    # (declared_off_by), and fails when the site declares neither on nor off.
    "signal_federation_absent_reason": None,
    "federation_peers_for_a": None,
}
# onboard_runner_enabled gates the onboard-runner rows; it was missing here, so
# `onboard-runner-reaches-mgmt-api` read N/A on every evidence run and the row
# added for the outage could never have fired.
BOOL_KEYS = ("name_snapshot_enabled", "has_obs_host", "intra_site_pair", "rosenpass_enabled",
             "pq_mlkem_enabled", "pq_mlkem_strict",
             "onboard_runner_enabled", "participates_in_spock", "goatnet_founder",
             "has_breakglass_node", "has_network_jump_node", "luks_tang_unlock",
             "assay_probe_enabled")


def _extract(text, key):
    """Value of `key: <value>` from an ansible vars file, robust to jinja/comments.
    Returns the stripped string, or None if absent/empty."""
    # The last one wins, as Ansible reads a repeated key and a later file of the
    # group's directory (see _group_text).
    found = re.findall(rf'^{re.escape(key)}:[ \t]*(.*?)[ \t]*(?:#.*)?$', text, re.M)
    if not found:
        return None
    v = found[-1].strip().strip('"').strip("'").strip()
    return v or None


def _group_text(gv_dir):
    """Every vars file of a group's directory, in the order Ansible loads them
    (lexical, a later file's value winning), as one text. A value a site sets in
    a sibling file (zz-*.yml, spire.yml, ...) is one the plays honour, so the
    checks read it too."""
    files = sorted(f for f in Path(gv_dir).iterdir() if f.is_file() and f.suffix in (".yml", ".yaml"))
    return "\n".join(f.read_text() for f in files)


def _platform_admin_key_bodies(roster):
    """The key bodies of a newline-delimited `<type> <body> [comment]` roster,
    in order, each once. A line that is not a public key line is skipped."""
    out = []
    for line in roster.splitlines():
        f = line.split()
        if len(f) >= 2 and re.fullmatch(r"[A-Za-z0-9+/=]{60,}", f[1]) and f[1] not in out:
            out.append(f[1])
    return out


def _bool(v):
    return str(v).strip().lower() in ("true", "yes", "1", "on")


def _yaml_list(text, key):
    """The entries of a simple list `key` in an ansible vars file, written either
    as a flow list on the key's line (`key: [a, b]`) or as a block of `- item`
    lines below it. A block is walked tolerating comments/blank lines between
    entries and stops at the next key at any indent. The last definition wins,
    as in _extract. Returns [] if the key is absent. Used for
    `inter_site_spock_peers`, the joiner's federation peer list."""
    lines = text.splitlines()
    at = [(n, m.group(1)) for n, ln in enumerate(lines)
          for m in [re.match(rf'^{re.escape(key)}:[ \t]*(\[[^\]#]*\])?[ \t]*(?:#.*)?$', ln)] if m]
    if not at:
        return []
    i, flow = at[-1]
    if flow:
        items = (v.strip().strip('"').strip("'").strip() for v in flow[1:-1].split(","))
        return [v for v in items if v]
    out = []
    for line in lines[i + 1:]:
        st = line.strip()
        if not st or st.startswith("#"):
            continue
        if not st.startswith("-"):
            break
        v = st.lstrip("-").strip().strip('"').strip("'")
        if v:
            out.append(v)
    return out


def _router_cn(env, manifests_dir=None):
    """The router server-cert CN from the goatnet's own cert manifest.

    Per-goatnet by design and the source of truth for what the router presents
    on :7447 (site-a → site-a-zenoh-router). Returns
    None when the manifest or the router entry is absent, so the row reports
    UNKNOWN with a named reason rather than a false pass."""
    d = Path(manifests_dir) if manifests_dir else (REPO / "ops/enrollment/manifests")
    f = d / f"{env}-certs.yaml"
    if not f.is_file():
        return None
    block = re.search(r"^\s*-\s*name:\s*router\s*$(.*?)(?=^\s*-\s*name:|\Z)",
                      f.read_text(), re.M | re.S)
    if not block:
        return None
    cn = re.search(r"^\s*cn:\s*(\S+)", block.group(1), re.M)
    return cn.group(1).strip() if cn else None


def _spock_node_name(site_id, intra_pair, declared=None):
    """The Spock node name for a site — spock-mesh-peering/tasks/peer-sites.yml:
    its spock_node_name when declared, else <site_id underscored>, plus '_a'
    when the site is an intra-site A/B pair."""
    if declared and "{{" not in declared:
        return declared
    return site_id.replace("-", "_") + ("_a" if intra_pair else "")


def _goatnet_of(group, pins_path=None):
    """The goatnet key in ops/pins/fleet-pins.yaml, merged with the lite sidecar
    beside it (ops/pins/lite-pins.yaml, ADR 1213), whose members list `group`,
    or None. goatbuilder names an environment by that key, and a goatnet's
    second site is a member of it, not a goatnet of its own. A goatlite's
    goatnet is in the sidecar only; its key there wins, as in the end-state
    model's pin table (ops/goatbuilder/endstate/endstate.py, pins_table)."""
    f = Path(pins_path) if pins_path else PINS
    for table in (f.parent / "lite-pins.yaml", f):
        found = _goatnet_in(table, group)
        if found:
            return found
    return None


def _goatnet_in(f, group):
    """The goatnet key in one pin table's `goatnets:` whose members list `group`."""
    if not f.is_file():
        return None
    goatnet, in_goatnets, in_members = None, False, False
    for line in f.read_text().splitlines():
        if re.match(r"^goatnets:", line):
            in_goatnets = True
            continue
        if in_goatnets and re.match(r"^\S", line):
            break
        if not in_goatnets:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            goatnet, in_members = m.group(1), False
            continue
        if re.match(r"^    members:", line):
            in_members = True
            inline = re.search(r"\[(.*)\]", line)
            if inline and group in [x.strip() for x in inline.group(1).split(",")]:
                return goatnet
            continue
        if in_members:
            m = re.match(r"^      - ([A-Za-z0-9_-]+)\s*(#.*)?$", line)
            if m:
                if m.group(1) == group:
                    return goatnet
            elif line.strip() and not line.strip().startswith("#"):
                in_members = False
    return None


def generate(env, gv_dir=None, inv_path=None, pins_path=None):
    group = env.replace("-", "_") + "_hosts"
    gv_dir = Path(gv_dir) if gv_dir else GV / group
    inv_path = Path(inv_path) if inv_path else INV
    vars_file = gv_dir / "vars.yml"
    if not vars_file.is_file():
        raise SystemExit(f"generate-values: no group_vars for '{env}' at {vars_file}")
    text = _group_text(gv_dir)

    values = {"site_id": env}
    # The goat CLI legs of the assay. The context that holds a fabric identity
    # for this goatnet is named after it by convention; the probe runs it on
    # this machine unless `--var goat_via=user@host` names one that holds it.
    # goatbuilder reads the deploy ledgers by environment: the goatnet that
    # lists this site's group in the pin table, else the group's stem.
    values["goat_context"] = env
    values["goat_via"] = "localhost"
    # The candidate-intake rows mint, vouch and withdraw as a dedicated
    # non-person sponsor identity capped at browse, never as an operator
    # (ADR 1207). Its context carries this name wherever the rows run goat.
    values["goat_sponsor_context"] = "acceptance"
    values["goatbuilder_env"] = _goatnet_of(group, pins_path) or group[: -len("_hosts")]
    # The site's own member group: the deploy-ledger row compares this site
    # (`goatbuilder diff --group`), so another site's state does not fail its stand-up.
    values["goatbuilder_group"] = group
    for key, default in SCALAR_KEYS.items():
        v = _extract(text, key)
        if v is None:
            v = default
        if v is None:
            continue
        # public_mgmt_fqdn is sometimes "{{ site_dns_zone }}" — resolve that one ref.
        # federation_peers_for_a is read for presence only (declared_on_by): a
        # templated value is still set.
        if "{{" in v and key != "federation_peers_for_a":
            v = v.replace("{{ site_dns_zone }}", values.get("site_dns_zone", "")).strip()
            if "{{" in v:      # still templated → cannot resolve here, omit (row → UNKNOWN)
                continue
        if key in BOOL_KEYS:
            values[key] = _bool(v)
        else:
            values[key] = v
    values.setdefault("public_mgmt_fqdn", values.get("site_dns_zone"))

    # The ACL scope. ACL declarations are per goatnet (ops/warrant renders one
    # netbird_acl_taxonomy entry per goatnet), and a joiner site enrols into the
    # goatnet of the founder it joins, so its scope is join_founder_site, not
    # its own site id (the same rule `goatbuilder standup` applies to its ACL
    # gates). A founder's scope is its own site id.
    founder = (_extract(text, "join_founder_site") or "").strip()
    if not _bool(values.get("goatnet_founder", "true")) and founder and "{{" not in founder:
        values["acl_scope"] = founder
    else:
        values["acl_scope"] = env

    # The cluster encoding the Postgres rows expect. A goatnet has one encoding
    # (Spock replicates only between clusters of the same one), and it is the
    # founder's: a joiner initialises with whatever its founder runs
    # (site-bootstrap.yml phase 1C). So a joiner takes the founder's declared
    # `postgres_initdb_encoding`, then its own; a founder takes its own; a site
    # declaring none runs the compose default, UTF8. A founder whose cluster
    # predates the declaration and is not UTF8 declares what it runs.
    enc = None
    if not _bool(values.get("goatnet_founder", "true")) and founder and "{{" not in founder:
        fvars = gv_dir.parent / (founder.replace("-", "_") + "_hosts") / "vars.yml"
        if fvars.is_file():
            enc = _extract(fvars.read_text(), "postgres_initdb_encoding")
    enc = enc or _extract(text, "postgres_initdb_encoding")
    values["postgres_encoding"] = enc if enc and "{{" not in enc else "UTF8"

    # pubsub-state replication applies only if the goatnet declares it.
    values["pubsub_state_repl_enabled"] = (gv_dir / "pubsub-state.yml").is_file()

    # The router server-cert CN the fabric/router row asserts on :7447. It is
    # per-goatnet BY DESIGN (for example site-a-zenoh-router) and read
    # straight from the cert manifest — the source of truth for what the router
    # presents — NOT a fleet-wide literal. The row used to hardcode
    # `goat-zenoh-router`, which no goatnet's router server cert uses: that CN is
    # the ADR-1020 cross-router FEDERATION peer subject (config.json5.j2), not the
    # listen cert, so the literal graded every goatnet FAIL including the founder.
    # The router's REST port on the management host (roles/goat-zenoh publishes
    # it on 127.0.0.1). The rows that probe the router once ran `curl` inside a
    # container named `goat-zenoh`, which no goatnet runs and whose image has no
    # curl, behind a retired `zenoh_enabled` gate: they read N/A everywhere.
    port = _extract(text, "goat_zenoh_rest_port")
    values["zenoh_rest_port"] = port if port and port.isdigit() else "8000"
    rcn = _router_cn(env)
    if rcn:
        values["zenoh_router_cn"] = rcn

    # orin_a/b/c = an SSH target (user@addr) per host in the inventory group,
    # ordered by router_role (A,B,C). A single-host goatnet yields only A.
    hosts = _inventory_hosts(inv_path, group)
    if inv_path == INV and MESH_INV.is_file():
        hosts.update(_inventory_hosts(MESH_INV, group))
    # The obs host is its own inventory group (<site>_obs_hosts, ADR 0826) and
    # is never a member of <site>_hosts, so read it too: it is where orin_c
    # comes from, and every observability + state-of-record row targets it.
    # Without this the obs rows resolved to <UNRESOLVED> and the
    # whole class grades UNKNOWN.
    if group.endswith("_hosts"):
        hosts.update(_inventory_hosts(inv_path, group[: -len("_hosts")] + "_obs_hosts",
                                      default_role="C"))
    for role, target in hosts.items():
        values[f"orin_{role.lower()}"] = target

    # Prefer the MESH IP as the acceptance SSH target. The probes ssh to
    # {orin_a} directly from wherever the gate runs; a jump-fronted venue's LAN
    # ansible_host (behind a bastion) is unreachable from a mesh
    # vantage, and a pair whose mesh-inventory lines omit router_role collides
    # both hosts onto role A (orin_a resolved to core-b with the wrong user).
    # The site's mesh_ip_a/b ARE reachable from any mesh peer and are keyed to
    # router_role A/B by convention, so use them, taking the role from the base
    # inventory and the login user from the mesh inventory, keyed by host name.
    # No-op for a site whose inventory addr already IS its mesh IP.
    role_users = _role_users(inv_path, MESH_INV if inv_path == INV else None, group)
    for role, ip_key in (("A", "mesh_ip_a"), ("B", "mesh_ip_b")):
        ip = values.get(ip_key)
        if ip and role in role_users:
            values[f"orin_{role.lower()}"] = f"{role_users[role]}@{ip}"

    # The deploy transport, for a gate run from a machine that is not on the
    # mesh (a founder's first run, before the person's own machine is enrolled):
    # each core machine's address in the base inventory, and the ssh words its
    # line carries (a jump host). run-acceptance.py uses them only when the mesh
    # address does not answer from where it runs, and never through a door.
    base = _inventory_hosts(inv_path, group)
    for role in ("A", "B"):
        t = base.get(role)
        if t and t != values.get(f"orin_{role.lower()}") and not re.match(r"^[^@]+@m?i-[0-9a-f]+$", t):
            values[f"orin_{role.lower()}_deploy"] = t
    ssh_args = _inventory_ssh_args(inv_path, group)
    if ssh_args and any(k.endswith("_deploy") for k in values):
        values["deploy_ssh_args"] = ssh_args

    # The F-093 separate-mount rule, as the site declares it: a host whose NVMe
    # IS the rootfs declares `require_docker_data_separate_mount: false` (the
    # baseline's own Phase 0.5 gate reads the same key), and the data-root row
    # reads N/A there instead of failing a deviation the site recorded.
    sep = _extract(text, "require_docker_data_separate_mount")
    values["docker_data_separate_mount"] = "false" if sep and sep.lower() in ("false", "no") else "true"

    # all_orins: every management machine of the site (core and obs), for the
    # rows that hold on each of them (`hosts_from: all_orins`). The row that
    # used it named it as a literal host and could never resolve.
    values["all_orins"] = [values[k] for k in ("orin_a", "orin_b", "orin_c") if values.get(k)]
    # The goat CLI rows that read the fabric run as probe_context on probe_via.
    # A goatnet that declares the assay probe identity runs them as that
    # non-person context on its first management machine, where
    # ops/scripts/create-assay-probe-identity.sh installed it; otherwise they
    # fall back to goat_context/goat_via (run-acceptance.py), the operator's own.
    if values.get("assay_probe_enabled") is True and values.get("orin_a"):
        values["probe_context"] = "assay-probe"
        values["probe_via"] = values["orin_a"]

    # breakglass_host — the rescue node's own SSH target (ADR 1183, standup phase 14).
    # Its inventory is a per-site file, not the mgmt one, and its rows target
    # the node itself: "is the clock-recovery path armed" cannot be asked from
    # anywhere else. Unresolved leaves the row UNKNOWN rather than green.
    if group.endswith("_hosts"):
        bg_group = group[: -len("_hosts")] + "_breakglass_hosts"
        bg_inv = INV.parent / f"{values.get('site_id', '')}-breakglass-nodes.ini"
        bg = _inventory_hosts(bg_inv, bg_group)
        bg_from = bg_inv
        if not bg:
            bg = _inventory_hosts(inv_path, bg_group)
            bg_from = inv_path
        bg_node = None
        if bg:
            values["breakglass_host"] = sorted(bg.values())[0]
            bg_node = _inventory_name_of(bg_from, bg_group, values["breakglass_host"])
        elif _bool(_extract(text, "has_breakglass_node")):
            # Declared, with no machine in its group yet: standup's phase 14 plans
            # this as SKIPPED, and the rows that ask the node read SKIPPED with the
            # same reason (declared_off_by), never FAIL on the absence.
            values["breakglass_node_unbuilt"] = (
                f"has_breakglass_node: true but no host in inventory group [{bg_group}] yet; "
                "declared and not yet built is a real state, add the host when the box arrives")
        # The out-of-band interface the node declares (roles/breakglass-node,
        # ADR 1114 section 5), read as Ansible layers it for that node: its
        # group's group_vars file, then that group's directory, then the node's
        # host_vars file, then its directory, the later one winning. An
        # interface is naturally declared per node. A node that declares none
        # reads N/A on its rows.
        ansible_dir = INV.parent.parent
        layers = [ansible_dir / "group_vars" / f"{bg_group}.yml"]
        layers += sorted((ansible_dir / "group_vars" / bg_group).glob("*.yml"))
        if bg_node:
            layers += [ansible_dir / "host_vars" / f"{bg_node}.yml"]
            layers += sorted((ansible_dir / "host_vars" / bg_node).glob("*.yml"))
        oob = ""
        # The role arms its boot-time clock step only with its HTTP time source
        # on and the step itself not turned off (defaults false and true).
        http_time, clock_step = "false", "true"
        for f in layers:
            if f.is_file():
                # Its own name: `text` is the site's, and every value below is read from it.
                layer = f.read_text()
                oob = _extract(layer, "breakglass_oob_interface") or oob
                http_time = _extract(layer, "breakglass_http_time_enabled") or http_time
                clock_step = _extract(layer, "breakglass_clock_step_enabled") or clock_step
        values["breakglass_clock_step_armed"] = bool(bg) and _bool(http_time) and _bool(clock_step)
        # The declared platform-admin roster (PLATFORM_ADMIN_SSH_PUBKEYS, the list
        # group_vars/all.yml reads into admin_authorized_keys), as key bodies:
        # the row breakglass-accepts-platform-admin-keys asks the node for each.
        # Read from the environment and never written to a file here beyond the
        # values this run prints. No roster leaves it empty and the row UNKNOWN.
        if bg:
            values["platform_admin_key_bodies"] = " ".join(_platform_admin_key_bodies(
                os.environ.get("PLATFORM_ADMIN_SSH_PUBKEYS", "")))
        oob = oob.strip("\"'")
        # Asked of the node itself, so only where a machine is in its group: an
        # interface declared before the box arrives leaves these rows N/A.
        values["breakglass_has_oob"] = bool(bg) and bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", oob))
        if values["breakglass_has_oob"]:
            values["breakglass_oob_interface"] = oob
        # network_jump_host: the network-gear jump box's own SSH target (ADR 1131).
        nj_group = group[: -len("_hosts")] + "_network_jump_hosts"
        nj = _inventory_hosts(INV.parent / f"{values.get('site_id', '')}-network-jump.ini", nj_group) \
            or _inventory_hosts(inv_path, nj_group)
        if nj:
            values["network_jump_host"] = sorted(nj.values())[0]
        # simple_boundary_host: the simple boundary's own SSH target (ADR 1253, gate
        # J10). The type has no site key, so the group's machine is the declaration.
        sb = _inventory_hosts(inv_path, group[: -len("_hosts")] + "_simple_boundary_hosts")
        if sb:
            values["simple_boundary_host"] = sorted(sb.values())[0]
            values["has_simple_boundary"] = "true"
        # scapegoat_host: the scapegoat machine's own SSH target. The type has no
        # site key, so the group's machine is the declaration.
        sg = _inventory_hosts(inv_path, group[: -len("_hosts")] + "_scapegoat_hosts")
        if sg:
            values["scapegoat_host"] = sorted(sg.values())[0]
            values["has_scapegoat"] = "true"
        # goat_processors_mesh_ip: the goat-processors machine's mesh address (ADR
        # 1275 2d, gate J11), from the mesh inventory phase 10 writes, for the row
        # that asks whether INFRA reaches it on tcp 22. Only an IPv4 address is
        # taken (it goes into the row's command); none leaves the row UNKNOWN.
        gp_group = group[: -len("_hosts")] + "_goat_processors_hosts"
        gp_mesh = _inventory_hosts(Path(inv_path).with_name(MESH_INV.name), gp_group)
        if gp_mesh or _inventory_hosts(inv_path, gp_group):
            values["has_goat_processors"] = "true"
        for target in sorted(gp_mesh.values()):
            addr = target.rsplit("@", 1)[-1]
            try:
                values["goat_processors_mesh_ip"] = str(ipaddress.IPv4Address(addr))
                break
            except ValueError:
                continue

    # luks_tang_unlock — does any host at this site unlock its data volume via
    # Tang? Tang bindings are declared per host (host_vars
    # luks_tang_servers), so read the host_vars of every host resolved above.
    # Gates the unattended-boot rows: a site with no Tang-unlocked volume reads
    # N/A rather than FAIL.
    hv_dir = INV.parent.parent / "host_vars"
    tang_hosts = [n for n in _inventory_host_names(inv_path, group)
                  + _inventory_host_names(inv_path, group[: -len("_hosts")] + "_obs_hosts")
                  if (hv_dir / f"{n}.yml").is_file()
                  and re.search(r'^luks_tang_servers:\s*\n\s+-', (hv_dir / f"{n}.yml").read_text(), re.M)]
    values["luks_tang_unlock"] = "true" if tang_hosts else "false"

    # list-valued vars the batch rows expand over.
    svcs = _isitup_services(text, values.get("site_id"), values.get("site_dns_zone"))
    if svcs:
        values["isitup_services"] = svcs
    containers = _isitup_containers(text)
    if containers:
        values["isitup_containers"] = containers
    fallback = _mesh_apex_fallback_ips(text)
    if fallback:
        values["mesh_apex_fallback_ips"] = fallback
    relays = _relay_public_ips(values.get("public_mgmt_fqdn"))
    if relays:
        values["relay_public_ips"] = relays

    # public login/consent surfaces the Safe Browsing gate row checks: the
    # enrollment apex plus every declared service reachable off-mesh
    # (access: public). A fresh one of these is what Google flags. A joiner's
    # public_mgmt_fqdn is its founder's enrollment apex, which the founder's own
    # gate checks; a joiner lists only the public names it serves, and a joiner
    # that serves none leaves the row N/A.
    joiner = not _bool(values.get("goatnet_founder", "true"))
    pub = _public_auth_fqdns(text, values.get("site_id"), values.get("site_dns_zone"),
                             None if joiner else values.get("public_mgmt_fqdn"))
    if pub:
        values["public_auth_fqdns"] = pub
    # Only a joiner with no public name of its own leaves the row N/A. A values
    # file without this key (a founder fixture) keeps the row, and an empty list
    # at a founder reads UNKNOWN, never N/A.
    values["joiner_without_public_auth_fqdns"] = joiner and not pub

    # HOW A CURL ON THE HOST TRUSTS THIS GOATNET'S OWN EDGE. A site on its own
    # CA (file-delivered certs) carries its root at the portal role's bundle
    # path; without it the portal-health row read "self-signed certificate in
    # certificate chain" on a goatnet whose portal was answering.
    if (_extract(text, "dashboard_cert_delivery_mode") or "").strip().lower() == "file":
        values["curl_ca_opt"] = f"--cacert /etc/{values.get('site_id')}-ca/root-cert.pem"
    else:
        values["curl_ca_opt"] = ""

    # WHERE THIS GOATNET'S PROMETHEUS IS, whichever stack renders it.
    #
    # The observability rows used to key on `has_obs_host` and hardcode
    # `{{ orin_c }}` + localhost:9090. `has_obs_host` answers "does this SITE
    # have a separate obs node" — a topology fact — and was being read as "does
    # this site have monitoring". They are different questions, and the same
    # confusion is already written down in roles/deadman-watch/tasks/main.yml,
    # where testing `has_obs_host` for "is this host the obs host" got the guard
    # inverted in both directions.
    #
    # A goatnet can run Prometheus as an obs host or as a co-resident stack, and
    # both must be checked: an observability row that applies to one shape lets
    # a relay-certificate scrape job sit unconverged with the gate green.
    #
    # Deriving the location instead of the topology makes every one of them
    # checkable with no per-site opt-in:
    #   dedicated obs node  -> orin_c, obs-host stack, :9090, /opt/obs-host/…
    #   co-resident         -> orin_a, goat-obs stack, :9192, /opt/<site>-obs/…
    # A goatnet that runs no Prometheus at all yields no host, and the rows stay
    # correctly inapplicable rather than being switched off by a hand-set flag.
    ded = _bool(values.get("has_obs_host"))
    prom_host = values.get("orin_c") if ded else values.get("orin_a")
    if prom_host:
        values["obs_prometheus_host"] = prom_host
        values["obs_prometheus_url"] = "http://localhost:9090" if ded else "http://localhost:9192"
        values["obs_alertmanager_config"] = (
            "/opt/obs-host/alertmanager.yml" if ded
            else f"/opt/{values.get('site_id')}-obs/alertmanager/alertmanager.yml")

    # WHERE THE DEAD-MAN RECEIVER IS. The Watchdog heartbeat has to leave the
    # site, not only the obs host: a watcher on another machine of the same
    # site goes dark with the site and tells nobody. The row that checks the
    # route (`deadman-switch-has-external-receiver`) reads the Alertmanager
    # config and cannot see where the receiver runs; this says it, from the
    # declaration: the group that enables the watcher at the address the obs
    # hosts post to, and whether that group declares itself off the site.
    if prom_host:
        obs_gv = (gv_dir.parent / (group[: -len("_hosts")] + "_obs_hosts")) if ded and group.endswith("_hosts") else gv_dir
        values["deadman_receiver_placement"] = _deadman_placement(obs_gv, gv_dir.parent, Path(inv_path).parent)

    # Declared probe targets, so the gate can ask whether they are actually
    # SCRAPED. A goatnet can declare these in its obs group_vars, not the site's,
    # so read both: reading only the site file leaves that declaration invisible
    # to every check.
    tls = _obs_relay_tls_targets(text, gv_dir, group)
    if tls:
        values["obs_relay_tls_targets"] = tls

    # ----------------------------------------------------------------------
    # FEDERATION (JOINER) axis — ADR 1084. The inter-site Spock acceptance
    # rows must fire ONLY on a node that JOINS an existing goatnet, never on
    # the founder (where seed-from-peer never ran) and never on a single-site
    # goatnet. run-acceptance's applies_when takes a single truthy var name,
    # so the predicate is derived here:
    #
    #   spock_joiner = participates_in_spock AND NOT goatnet_founder
    #
    # The founder ALSO carries participates_in_spock: true, so gating on that
    # alone would wrongly fire the join-proof rows on the founder. A single-
    # site goatnet has participates_in_spock: false and emits none of the
    # derived values below, so those rows stay correctly N/A.
    # ----------------------------------------------------------------------
    joiner = _bool(values.get("participates_in_spock")) and not _bool(
        values.get("goatnet_founder", "true"))
    values["spock_joiner"] = joiner
    # A joining site's DNS host keeps the founder's enrollment apex: mesh-coredns
    # pins it to loopback only where the site's own management may take the
    # client (a founder, or a joiner whose signal federation proxy is on). The
    # role and spire's joining-site-federation.yml judge a joiner the same way.
    site_joiner = not _bool(values.get("goatnet_founder", "true")) or bool(
        _extract(text, "join_founder_site"))
    values["joiner_keeps_founder_apex"] = site_joiner and not _bool(
        _extract(text, "signal_federation_proxy_enabled"))
    # The name the row resolves is the one the role pins: its override, else the zone.
    apex = _extract(text, "mesh_coredns_mgmt_apex_fqdn") or values.get("site_dns_zone")
    if apex:
        values["mesh_dns_apex_fqdn"] = apex
    if joiner:
        sid = values["site_id"]
        intra = _bool(values.get("intra_site_pair"))
        values["spock_local_node"] = _spock_node_name(sid, intra, _extract(text, "spock_node_name"))
        peers = _yaml_list(text, "inter_site_spock_peers")
        if peers:
            values["spock_peers"] = peers
            peer = peers[0]
            # Peers are single-host per site (node-addition.md §4), so the
            # peer's node name follows the same rule with no A/B suffix.
            values["spock_peer_node"] = _spock_node_name(peer, False)
            # The founder's goat context: the cross-site fabric rows publish
            # on one side and listen on the other.
            values["goat_context_peer"] = peer
            # The subscription that pulls FROM the peer INTO this node — its
            # status is what the joiner queries locally (sub_<provider>_to_<local>).
            values["spock_inbound_sub"] = (
                f"sub_{values['spock_peer_node']}_to_{values['spock_local_node']}")
            # The peer's Postgres :5432 DSN host = the peer group's
            # spock_mesh_publisher_host (:= mesh_ip_a). F-396 defect #2 was this
            # silently falling back to the PUBLIC enrolment apex, which resolves
            # to the relays and does NOT listen on 5432 — sub_create timed out.
            # A reachability row needs the real peer host to catch that.
            peer_vars = Path(gv_dir).parent / (peer.replace("-", "_") + "_hosts") / "vars.yml"
            if peer_vars.is_file():
                ptext = peer_vars.read_text()
                phost = _extract(ptext, "spock_mesh_publisher_host")
                if not phost or "{{" in phost:      # publisher_host is usually "{{ mesh_ip_a }}"
                    phost = _extract(ptext, "mesh_ip_a")
                if phost and "{{" not in phost:
                    values["spock_peer_dsn_host"] = phost
        # ory_narrow federates the kratos + hydra DBs (ADR 1084 D2); the ory
        # rows gate on this list being present (a netbird-only joiner omits it).
        if _bool(_extract(text, "ory_spock_enabled")):
            values["spock_ory_dbs"] = ["kratos", "hydra"]
        # The netbird migration marker the guarded seed-from-peer play REMOVES
        # on success (<site>-seed-from-peer.yml). Its ABSENCE on a joiner is
        # the seed-completed signal; PASS 1 of bootstrap touches it on the
        # empty DB, so a present marker means the seed never ran.
        values["spock_seed_marker"] = "/opt/mgmt-host/management-a/marker/migrations.allow"

    # The founder's half (tutorial 2, checkpoint 3): the subscriptions the
    # founder holds FROM each peer, which live on the founder, so the joiner's
    # rows cannot see them. The peers are the ones the roles wire
    # (spock-mesh-peering tasks/main.yml, ory-narrow-repset tasks/main.yml):
    # a site in [mgmt_hosts:children] whose group_vars participate in Spock and
    # that has a primary host (router_role A, or none) in the inventory,
    # filtered by the founder's inter_site_spock_topology (none, the default:
    # the roles wire nothing; explicit: inter_site_spock_peers; full_mesh:
    # every such site; any other value is read as explicit, the roles' else
    # branch). A peer is named by the site_id its group_vars declare, else its
    # group stem, and the explicit list is compared raw, as the roles compare
    # it. Only the peer's vars.yml is read. Each subscription is named as the
    # role names it, so a missing one is a missing row, not a pass. A founder with no such peer
    # (tutorial 1) emits nothing and the rows are N/A. Subscriptions live on the
    # founder's node A; an A/B pair's B is a streaming standby.
    if _bool(values.get("participates_in_spock")) and not joiner:
        topo = _extract(text, "inter_site_spock_topology") or "none"
        explicit = set(_yaml_list(text, "inter_site_spock_peers"))
        local = _spock_node_name(env, _bool(_extract(text, "intra_site_pair")), _extract(text, "spock_node_name"))
        subs, kratos, hydra = [], [], []
        if topo != "none":
            for g in _inventory_children(inv_path, "mgmt_hosts"):
                if g == group or not g.endswith("_hosts"):
                    continue
                stem = g[: -len("_hosts")]
                ptext = _read_or_empty(gv_dir.parent / g / "vars.yml")
                if not _bool(_extract(ptext, "participates_in_spock")):
                    continue
                if "A" not in _inventory_hosts(inv_path, g):
                    continue
                peer = _extract(ptext, "site_id") or stem
                if "{{" in peer:
                    peer = stem
                if topo != "full_mesh" and peer not in explicit:
                    continue
                node = _spock_node_name(peer, _bool(_extract(ptext, "intra_site_pair")), _extract(ptext, "spock_node_name"))
                subs.append(f"sub_{node}_to_{local}")
                if _bool(_extract(text, "ory_spock_enabled")) and _bool(_extract(ptext, "ory_spock_enabled")):
                    kratos.append(f"ory_sub_{node}_kratos_to_{local}_kratos")
                    hydra.append(f"ory_sub_{node}_hydra_to_{local}_hydra")
        if subs:
            values["spock_founder_subs"] = sorted(subs)
        if kratos:
            values["spock_founder_kratos_subs"] = sorted(kratos)
            values["spock_founder_hydra_subs"] = sorted(hydra)

    # The identity row reads the NetBird management config the mgmt-host play
    # writes ({{ compose_dir }}/management-a/management.json).
    compose_dir = _extract(text, "compose_dir") or "/opt/mgmt-host"
    if "{{" not in compose_dir:
        values["netbird_mgmt_config"] = f"{compose_dir}/management-a/management.json"
    # The enrolment rows write (a throwaway peer and its key, both removed), so
    # they run only when asked: --var enroll_probe=1 --var enroll_peer_host=<docker
    # host>. The client image is the goatnet's own NetBird client version; the
    # admin token follows the <SITE>_NB_API_TOKEN convention.
    values["enroll_probe"] = "false"
    values["enroll_peer_host"] = ""
    values["nb_api_token_env"] = env.upper().replace("-", "_") + "_NB_API_TOKEN"
    nbv = _extract(text, "netbird_version")
    if nbv and "{{" not in nbv:
        values["enroll_client_image"] = f"netbirdio/netbird:{nbv}"
    else:
        # No pinned client version: the rows are opt-in, and an unresolved image
        # would read UNKNOWN before their opt-in is even asked. Empty lets them
        # report SKIPPED (opt-in) unopted, and "needs image" when opted in.
        values["enroll_client_image"] = ""

    # The enrollment entrypoint's TLS issuer (tls-identity row
    # enrollment-entrypoint-cert-identity). Every goatnet in this tree today
    # sets dashboard_cert_delivery_mode: acme, so Traefik presents a Let's
    # Encrypt leaf; derive from that flag rather than hardcoding the literal,
    # so an internal-CA site (dashboard_cert_delivery_mode: file/other) is not
    # graded against an issuer it cannot present. No site yet names its
    # internal CA's CN in committed config, so that case is left unresolved
    # (derive, never invent) until one does, via internal_ca_cn.
    # A goatlite (ADR 1213): one box on its own LAN, rendered from goatlite.yaml
    # (goatlite_host is written only by ops/scripts/goatlite-render.py). Rows
    # for surfaces a goatlite does not have (a relay tier, the relay ingress on
    # 8443, isitup's service list, public names, a presence publisher) read N/A
    # on it through `applies_when: {goatlite: false}`.
    lite_host = _extract(text, "goatlite_host")
    values["goatlite"] = bool(lite_host)
    # A curl on the box reaching the box's own names: the box's resolver does not
    # ask the goatnet's CoreDNS, so on a goatlite the curl options that already
    # carry the goatnet's root (curl_ca_opt) also pin the portal name to the box.
    if lite_host and "{{" not in lite_host and values.get("site_dns_zone"):
        pin = f"--resolve portal.{env}.{values['site_dns_zone']}:443:{lite_host.strip(chr(34))}"
        values["curl_ca_opt"] = (values.get("curl_ca_opt", "") + " " + pin).strip()
    # The person the portal identity rows look up: the declared value, else the
    # first administrator the site declares (site_admins).
    if not values.get("acceptance_known_person_email"):
        m = re.search(r'^site_admins:\s*\n\s*-\s*email:\s*["\']?([^"\'\s#]+)', text, re.M)
        if m:
            values["acceptance_known_person_email"] = m.group(1)

    cert_mode = _extract(text, "dashboard_cert_delivery_mode")
    if cert_mode == "acme":
        values["entrypoint_cert_issuer"] = "Let's Encrypt"
    elif cert_mode:
        ca_cn = _extract(text, "internal_ca_cn")
        if ca_cn:
            values["entrypoint_cert_issuer"] = ca_cn

    return values


def _obs_relay_tls_targets(text, gv_dir, group):
    """`obs_relay_tls_targets` for this goatnet — the relay endpoints it declares
    for TLS-expiry probing. Read from the site's group_vars and from its obs
    group's, because the two stacks put it in different places."""
    out, seen = [], set()
    texts = [text]
    obs_vars = Path(gv_dir).parent / (group[: -len("_hosts")] + "_obs_hosts") / "vars.yml"
    if obs_vars.is_file():
        texts.append(obs_vars.read_text())
    for t in texts:
        lines = t.splitlines()
        try:
            i = next(n for n, l in enumerate(lines)
                     if l.startswith("obs_relay_tls_targets:"))
        except StopIteration:
            continue
        # Walk the block, not a single regex run: a comment or blank line BETWEEN
        # entries must not end the list, because a regex that stops at one reads
        # only part of the declared targets and reports no error, which is the same
        # silent-undercount shape this whole change exists to remove.
        for line in lines[i + 1:]:
            st = line.strip()
            if not st or st.startswith("#"):
                continue
            if not st.startswith("-"):
                break                      # next key at any indent ends the list
            v = st.lstrip("-").strip().strip('"').strip("'")
            if v and v not in seen:
                seen.add(v)
                out.append(v)
    return out


def _inventory_children(inv_path, group):
    """The group names listed under `[group:children]`."""
    if not Path(inv_path).is_file():
        return []
    out, inside = [], False
    for line in Path(inv_path).read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            inside = (s == f"[{group}:children]")
            continue
        if inside and s and not s.startswith("#"):
            out.append(s.split()[0])
    return out


def _read_or_empty(path):
    p = Path(path)
    return p.read_text() if p.is_file() else ""


def _inventory_name_of(inv_path, group, target):
    """The inventory name of the host in `group` whose SSH target
    (`user@addr`, as _inventory_hosts gives it) is `target`; None if none."""
    addr = target.split("@", 1)[-1]
    if not Path(inv_path).is_file():
        return None
    in_group = False
    for line in Path(inv_path).read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_group = (s == f"[{group}]")
            continue
        if in_group and s and not s.startswith("#"):
            kv = dict(re.findall(r'(\w+)=(\S+)', s))
            if kv.get("ansible_host") == addr:
                return s.split()[0]
    return None


def _inventory_host_names(inv_path, group):
    """Inventory host names (first token of each line) in `group`."""
    if not group or not Path(inv_path).is_file():
        return []
    names, in_group = [], False
    for line in Path(inv_path).read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_group = (s == f"[{group}]")
            continue
        if in_group and s and not s.startswith("#"):
            names.append(s.split()[0])
    return names


def _deadman_placement(obs_gv, gv_root, inv_dir):
    """off-site | same-site | none | unknown, for the receiver a site's obs hosts
    send their Watchdog to.

    none: no deadman_webhook_url is declared. off-site: the address belongs to a
    host of a group that sets deadman_watch_enabled AND deadman_watch_off_site.
    same-site: such a group exists at the address and does not declare itself
    off the site, or the URL is built from one of the site's own variables.
    unknown: the address belongs to no declared watcher."""
    try:
        import yaml
    except ImportError:
        return "unknown"

    def merged(d):
        out = {}
        for f in sorted(Path(d).glob("*.yml")) if Path(d).is_dir() else []:
            try:
                doc = yaml.safe_load(f.read_text())
            except yaml.YAMLError:
                continue
            if isinstance(doc, dict):
                out.update(doc)
        return out
    url = str(merged(obs_gv).get("deadman_webhook_url") or "").strip()
    if not url:
        return "none"
    # The first literal address in the value: a plain URL, or the default a
    # lookup falls back to. A value with no literal address is built from the
    # site's own variables (its mesh_ip_a), which is that site.
    def host_groups(host):
        found = []
        for ini in sorted(Path(inv_dir).glob("*.ini")):
            section = None
            for raw in ini.read_text().splitlines():
                line = raw.strip()
                if line.startswith("["):
                    sec = re.match(r"^\[([^\]:]+)\]$", line)
                    section = sec.group(1) if sec else None
                elif section and line and not line.startswith(("#", ";")) and line.split()[0] == host:
                    found.append(section)
        return found

    # A URL that names another host's variable ({{ hostvars['<host>']['<var>'] }})
    # is that variable's value, when it is a literal: the address a stand-up
    # recorded for the goatnet's relay-health box, read from the core group.
    ref = re.search(r"hostvars\[['\"]([^'\"]+)['\"]\]\[['\"]([A-Za-z0-9_]+)['\"]\]", url)
    if ref:
        for g in host_groups(ref.group(1)):
            val = str(merged(Path(gv_root) / g).get(ref.group(2)) or "")
            if re.match(r"^[0-9A-Za-z][0-9A-Za-z.\-]*$", val):
                url = re.sub(r"\{\{[^}]*\}\}", val, url, count=1)
                break
    # A URL that names one variable of the obs group itself ({{ relay_health_mesh_ip }})
    # is that variable's value, when the group holds it as a literal: the address
    # a stand-up's phase 8 records there for the goatnet's relay-health box.
    own = re.search(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", url)
    if own:
        val = str(merged(obs_gv).get(own.group(1)) or "")
        if re.match(r"^[0-9A-Za-z][0-9A-Za-z.\-]*$", val):
            url = url.replace(own.group(0), val, 1)
    m = re.search(r"https?://([0-9A-Za-z][0-9A-Za-z.\-]*):\d+", url)
    if not m:
        return "same-site" if "{" in url else "unknown"
    addr = m.group(1)
    for d in sorted(Path(gv_root).iterdir()) if Path(gv_root).is_dir() else []:
        gv = merged(d)
        if not _bool(gv.get("deadman_watch_enabled")):
            continue
        for ini in sorted(Path(inv_dir).glob("*.ini")):
            section = None
            for raw in ini.read_text().splitlines():
                line = raw.strip()
                sec = re.match(r"^\[([^\]:]+)\]$", line)
                if line.startswith("["):
                    section = sec.group(1) if sec else None
                    continue
                if section == d.name and re.search(r"\b(ansible_host|mesh_ip_a)=%s(\s|$)" % re.escape(addr), line):
                    return "off-site" if _bool(gv.get("deadman_watch_off_site")) else "same-site"
    return "unknown"


def _inventory_hosts(inv_path, group, default_role="A"):
    """{role: 'user@addr'} for the inventory group — an SSH target the probes use
    directly (`ssh {orin_a} …`). Role from router_role= (default A, or C for an
    obs group); user from ansible_user= on the host line, else from the group's
    `[group:vars]` section (where obs groups set it), else goat."""
    if not Path(inv_path).is_file():
        return {}
    out, in_group, in_vars, group_user = {}, False, False, None
    rows = []
    for line in Path(inv_path).read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_group = (s == f"[{group}]")
            in_vars = (s == f"[{group}:vars]")
            continue
        if not s or s.startswith("#"):
            continue
        if in_vars and s.startswith("ansible_user="):
            group_user = s.split("=", 1)[1].strip()
        if in_group:
            rows.append(s)
    for s in rows:
        kv = dict(re.findall(r'(\w+)=(\S+)', s))
        addr = kv.get("ansible_host")
        role = kv.get("router_role", default_role)
        user = kv.get("ansible_user", group_user or "goat")
        if addr and not addr.startswith("TBD_"):
            out[role] = f"{user}@{addr}"
    return out


def _inventory_ssh_args(inv_path, group):
    """The `-o Key=Value` words of ansible_ssh_common_args on the group's first
    host line (or its [group:vars]), as one string; "" when there are none.
    Only -o options are kept: they go onto an ssh command line."""
    import shlex
    if not Path(inv_path).is_file():
        return ""
    in_group = in_vars = False
    for line in Path(inv_path).read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_group, in_vars = s == f"[{group}]", s == f"[{group}:vars]"
            continue
        if not s or s.startswith("#") or not (in_group or in_vars):
            continue
        m = re.search(r"""ansible_ssh_common_args=(["'])(.*?)\1""", s)
        if not m:
            continue
        try:
            words = shlex.split(m.group(2).replace('\\"', '"'))
        except ValueError:
            return ""
        kept, i = [], 0
        while i < len(words):
            if words[i] == "-o" and i + 1 < len(words) and re.match(r"^[A-Za-z]+=[^\s;|&$`]+$", words[i + 1]) \
                    and not words[i + 1].startswith("ProxyCommand="):
                kept += ["-o", words[i + 1]]
                i += 2
            else:
                i += 1
        return " ".join(shlex.quote(w) for w in kept)
    return ""


def _role_users(base_inv, mesh_inv, group):
    """{router_role: ssh_user} for the group, keyed by HOST NAME so a pair whose
    mesh-inventory lines omit router_role does not collide. Role comes from
    whichever inventory declares it (the base carries router_role even when its
    addr is still a TBD_ placeholder); the login user from ansible_user."""
    role_by_name, user_by_name = {}, {}
    for inv in (base_inv, mesh_inv):
        if not inv or not Path(inv).is_file():
            continue
        in_group = False
        for line in Path(inv).read_text().splitlines():
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                in_group = (s == f"[{group}]")
                continue
            if not s or s.startswith("#") or not in_group:
                continue
            name = s.split()[0]
            kv = dict(re.findall(r'(\w+)=(\S+)', s))
            if "router_role" in kv:
                role_by_name[name] = kv["router_role"]
            if "ansible_user" in kv:
                user_by_name[name] = kv["ansible_user"]
    return {role: user_by_name.get(name, "goat")
            for name, role in role_by_name.items()}


def _isitup_services(text, site_id, zone):
    """The declared service FQDNs the mesh DNS should resolve — taken from each
    isitup_services entry's own `fqdn:` field, NOT synthesised as
    <id>.<site>.<zone>. Many services do not follow that shape (goat-get serves
    at get.<zone>, onboarding-guide at guide.<zone>), so synthesising the name
    made the resolve check false-fail on real, resolvable services. The `fqdn:`
    field is the authority; its {{ site_id }}/{{ site_dns_zone }} jinja is
    resolved from the values we already have. Entries without a `fqdn:` are
    skipped (nothing to resolve)."""
    fqdns, in_block = [], False
    entry = {}

    def emit():
        # An `type: external` entry runs off the goatnet's hosts (a cloud VM
        # whose own record names its own address), so it is not expected to
        # resolve to the management host.
        f = entry.get("fqdn")
        if not f or entry.get("type") == "external":
            return
        if site_id:
            f = f.replace("{{ site_id }}", site_id)
        if zone:
            f = f.replace("{{ site_dns_zone }}", zone)
        if "{{" not in f:                     # only emit fully-resolved names
            fqdns.append(f)

    for line in text.splitlines():
        if re.match(r'^isitup_services:', line):
            in_block = True
            continue
        if in_block:
            if re.match(r'^\S', line):        # next top-level key ends the block
                break
            if re.match(r'^\s+-\s', line):     # a new entry
                emit()
                entry = {}
            m = re.match(r'^\s+(?:-\s+)?(fqdn|type):\s*(.+?)\s*(?:#.*)?$', line)
            if m:
                entry[m.group(1)] = m.group(2).strip().strip('"').strip("'").strip()
    emit()
    return fqdns


def _public_auth_fqdns(text, site_id, zone, apex):
    """The public login/consent surfaces the Safe Browsing gate row checks: the
    enrollment apex (the dashboard/login origin) plus every isitup_services
    entry declared `access: public` — the off-mesh-reachable surfaces, which
    are exactly the ones a fresh zone gets flagged on. Grouped per entry so the
    fqdn is only emitted when THAT entry is public; entries with no fqdn or a
    still-templated fqdn are skipped."""
    out = []
    if apex:
        out.append(apex)
    cur_fqdn = cur_access = None
    in_block = False

    def flush():
        if cur_fqdn and cur_access == "public":
            f = cur_fqdn
            if site_id:
                f = f.replace("{{ site_id }}", site_id)
            if zone:
                f = f.replace("{{ site_dns_zone }}", zone)
            if "{{" not in f and f not in out:
                out.append(f)

    for line in text.splitlines():
        if re.match(r'^isitup_services:', line):
            in_block = True
            continue
        if not in_block:
            continue
        if re.match(r'^\S', line):            # top-level key ends the block
            flush()
            break
        if re.match(r'^\s+-\s+id:', line):    # new entry — flush the previous
            flush()
            cur_fqdn = cur_access = None
            continue
        m = re.match(r'^\s+fqdn:\s*(.+?)\s*(?:#.*)?$', line)
        if m:
            cur_fqdn = m.group(1).strip().strip('"').strip("'").strip()
            continue
        m = re.match(r'^\s+access:\s*(\S+)', line)
        if m:
            cur_access = m.group(1).strip().strip('"').strip("'")
    else:
        flush()                               # block ran to EOF
    return out


def _isitup_containers(text):
    """The container name each declared service is backed by — the `container:`
    field of every isitup_services entry that has one. This is what makes the
    'actually deployed' gate row EXACT: a declared service whose container is not
    running is a hard failure, so a goatnet can't pass the gate missing services.
    Entries with no container (pure page/URL checks) contribute none."""
    out, in_block = [], False
    for line in text.splitlines():
        if re.match(r'^isitup_services:', line):
            in_block = True
            continue
        if in_block:
            if re.match(r'^\S', line):
                break
            m = re.match(r'^\s+container:\s*(\S+)', line)
            if m:
                c = m.group(1).strip().strip('"').strip("'")
                # skip jinja-templated container names ({{ zenoh_stack }}-router,
                # etc.) — cannot resolve them here without ansible, and those
                # services carry their own dedicated gate rows. A literal name only.
                if c and "{{" not in c:
                    out.append(c)
    return out


def _relay_public_ips(apex):
    """The relay round-robin = the PUBLIC A records of the enrollment apex, as
    a peer that is not yet enrolled sees them. Asked of a public resolver: on a
    machine that is a mesh peer, the system resolver hands the name to the mesh
    DNS, whose answer is the enrolled peers' fallback list (mesh IP first, see
    `_mesh_apex_fallback_ips`), not the public relay tier. Mesh addresses
    (100.64.0.0/10) are never relays. Empty (rows stay UNKNOWN) if it does not
    resolve."""
    if not apex:
        return []
    # A site with no route out (goatbuilder --offline) asks no outside resolver, only
    # the system one, which there is the site's own DNS.
    import os
    offline = os.environ.get("GOAT_DEPLOY_OFFLINE") == "1"
    import ipaddress
    import shutil
    import socket
    import subprocess
    found = []
    if not offline and shutil.which("dig"):
        try:
            out = subprocess.run(["dig", "+short", "+time=3", "+tries=1", "A", apex, "@1.1.1.1"],
                                 capture_output=True, text=True, timeout=10)
            found = [l.strip() for l in out.stdout.splitlines() if re.match(r"^\d+\.\d+\.\d+\.\d+$", l.strip())]
        except (OSError, subprocess.TimeoutExpired):
            found = []
    if not found:
        try:
            infos = socket.getaddrinfo(apex, 443, proto=socket.IPPROTO_TCP)
            found = [i[4][0] for i in infos if ":" not in i[4][0]]
        except OSError:
            return []
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    return sorted({ip for ip in found if ipaddress.ip_address(ip) not in cgnat})


def _mesh_apex_fallback_ips(text):
    """The relay addresses the mesh DNS hands enrolled peers as their fallback
    for the enrollment apex: the `dns_extra_hosts` entry whose fqdn is the
    zone apex, minus its mesh address. They must be this goatnet's own relays,
    the same set its public apex answers with."""
    out, in_entry = [], False
    for line in text.splitlines():
        if re.match(r'^\s+-\s+fqdn:\s*"?\{\{\s*site_dns_zone\s*\}\}"?\s*$', line):
            in_entry = True
            continue
        if in_entry:
            if re.match(r'^\s+-\s+fqdn:', line) or re.match(r'^\S', line):
                break
            m = re.match(r'^\s+-\s+"?(\d+\.\d+\.\d+\.\d+)"?', line)
            if m:
                out.append(m.group(1))
    import ipaddress
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    return sorted({ip for ip in out if ipaddress.ip_address(ip) not in cgnat})


def render(values):
    lines = ["# Generated by ops/validation/generate-values.py — derived from the",
             f"# goatnet's own config. Do not hand-edit; re-generate. env={values['site_id']}"]
    for k in sorted(values):
        v = values[k]
        if isinstance(v, list):
            lines.append(f"{k}:")
            lines.extend(f'  - "{it}"' for it in v)
        else:
            v = "true" if v is True else "false" if v is False else f'"{v}"'
            lines.append(f"{k}: {v}")
    return "\n".join(lines) + "\n"


def self_test():
    import tempfile
    d = Path(tempfile.mkdtemp())
    (d / "gv").mkdir(); (d / "gv" / "vars.yml").write_text(
        'site_dns_zone: netbird.demo.net\nmesh_ip_a: "100.127.0.7"\n'
        'name_snapshot_enabled: true\nhas_obs_host: false\nintra_site_pair: false\n'
        'dashboard_cert_delivery_mode: acme\n')
    inv = d / "inv.ini"
    inv.write_text("[demo_hosts]\nmgmt-demo-01 ansible_host=100.127.0.7 router_role=A\n")
    v = generate("demo", gv_dir=d / "gv", inv_path=inv)
    problems = []
    # The dead-man receiver's placement, from the declaration alone.
    pl = Path(tempfile.mkdtemp())
    for g, body in (("x_obs_hosts", 'deadman_webhook_url: "http://100.127.0.9:9099/{{ inventory_hostname }}"\n'),
                    ("x_relay_health", "deadman_watch_enabled: true\ndeadman_watch_off_site: true\n"),
                    ("x_hosts", "deadman_watch_enabled: true\n"),
                    ("y_obs_hosts", 'deadman_webhook_url: "http://100.127.0.7:9099/{{ inventory_hostname }}"\n'),
                    ("z_obs_hosts", 'deadman_webhook_url: "http://{{ mesh_ip_a }}:9099/{{ inventory_hostname }}"\n'),
                    ("w_obs_hosts", 'deadman_webhook_url: "http://100.127.9.9:9099/x"\n'),
                    ("v_obs_hosts", 'deadman_webhook_url: ""\n'),
                    ("u_obs_hosts", 'deadman_webhook_url: "http://{{ hostvars[\'core\'][\'relay_health_mesh_ip\'] }}:9099/{{ inventory_hostname }}"\n'),
                    ("t_obs_hosts", 'deadman_webhook_url: "http://{{ hostvars[\'core\'][\'mesh_ip_a\'] }}:9099/{{ inventory_hostname }}"\n')):
        (pl / "gv" / g).mkdir(parents=True); (pl / "gv" / g / "vars.yml").write_text(body)
    (pl / "gv" / "x_hosts" / "vars.yml").write_text('deadman_watch_enabled: true\nrelay_health_mesh_ip: "100.127.0.9"\nmesh_ip_a: "100.127.0.7"\n')
    (pl / "inv").mkdir()
    (pl / "inv" / "a.ini").write_text("[x_relay_health]\nbox ansible_host=i-0abc mesh_ip_a=100.127.0.9\n[x_hosts]\ncore ansible_host=100.127.0.7\n")
    for g, want in (("x_obs_hosts", "off-site"), ("y_obs_hosts", "same-site"), ("z_obs_hosts", "same-site"),
                    ("w_obs_hosts", "unknown"), ("v_obs_hosts", "none"),
                    ("u_obs_hosts", "off-site"), ("t_obs_hosts", "same-site")):
        got = _deadman_placement(pl / "gv" / g, pl / "gv", pl / "inv")
        if got != want: problems.append(f"deadman placement {g}: {got}, wanted {want}")
    if v.get("site_dns_zone") != "netbird.demo.net": problems.append("site_dns_zone not derived")
    if v.get("mesh_ip_a") != "100.127.0.7": problems.append("mesh_ip_a not derived")
    if v.get("name_snapshot_enabled") is not True: problems.append("name_snapshot_enabled not bool-true")
    if v.get("has_obs_host") is not False: problems.append("has_obs_host not bool-false")
    if v.get("orin_a") != "goat@100.127.0.7": problems.append("orin_a not user@addr")
    if v.get("public_mgmt_fqdn") != "netbird.demo.net": problems.append("public_mgmt_fqdn fallback failed")
    if v.get("pubsub_state_repl_enabled") is not False: problems.append("pubsub flag not false")
    if v.get("nb_api_token_env") != "DEMO_NB_API_TOKEN": problems.append("nb_api_token_env not <SITE>_NB_API_TOKEN")
    if v.get("entrypoint_cert_issuer") != "Let's Encrypt": problems.append("acme site: entrypoint_cert_issuer should be Let's Encrypt")
    if problems:
        print("SELF-TEST FAILED:"); [print("  -", p) for p in problems]; return 2

    # --- enrollment entrypoint issuer: internal-CA site (ADR-less today; a
    # site declares its own CA's CN once it exists, never invented) ----------
    d4 = Path(tempfile.mkdtemp())
    (d4 / "ca_hosts").mkdir(parents=True)
    (d4 / "ca_hosts" / "vars.yml").write_text(
        'site_dns_zone: netbird.ca-site.net\nmesh_ip_a: "100.127.0.20"\n'
        'dashboard_cert_delivery_mode: file\ninternal_ca_cn: ca-site-internal-ca\n')
    inv4 = d4 / "inv.ini"
    inv4.write_text("[ca_hosts]\nmgmt-ca-01 ansible_host=100.127.0.20 router_role=A\n")
    v4 = generate("ca-site", gv_dir=d4 / "ca_hosts", inv_path=inv4)
    if v.get("curl_ca_opt") != "":
        problems.append(f"acme site: curl_ca_opt should be empty (got {v.get('curl_ca_opt')!r})")
    if v4.get("curl_ca_opt") != "--cacert /etc/ca-site-ca/root-cert.pem":
        problems.append(f"internal-CA site: curl_ca_opt should name the root on the host (got {v4.get('curl_ca_opt')!r})")
    if v4.get("entrypoint_cert_issuer") != "ca-site-internal-ca":
        problems.append(f"internal-CA site: entrypoint_cert_issuer should be the declared CN "
                        f"(got {v4.get('entrypoint_cert_issuer')!r})")

    # A non-acme site that names no internal_ca_cn yet must NOT get a value —
    # the row should read UNKNOWN, not FAIL against an invented issuer.
    d5 = Path(tempfile.mkdtemp())
    (d5 / "nocn_hosts").mkdir(parents=True)
    (d5 / "nocn_hosts" / "vars.yml").write_text(
        'site_dns_zone: netbird.nocn.net\nmesh_ip_a: "100.127.0.21"\n'
        'dashboard_cert_delivery_mode: file\n')
    inv5 = d5 / "inv.ini"
    inv5.write_text("[nocn_hosts]\nmgmt-nocn-01 ansible_host=100.127.0.21 router_role=A\n")
    v5 = generate("nocn", gv_dir=d5 / "nocn_hosts", inv_path=inv5)
    if "entrypoint_cert_issuer" in v5:
        problems.append("non-acme site with no internal_ca_cn: must not invent entrypoint_cert_issuer")

    if problems:
        print("SELF-TEST FAILED:"); [print("  -", p) for p in problems]; return 2
    # --- observability location, both stacks -----------------------------
    # These four assertions are the point of the change: a goatnet is
    # checked because it RUNS a Prometheus, not because a hand-set topology flag
    # says it has a separate box for one.
    if v.get("obs_prometheus_host") != "goat@100.127.0.7":
        problems.append("co-resident obs: prometheus host should be orin_a")
    if v.get("obs_prometheus_url") != "http://localhost:9192":
        problems.append("co-resident obs: goat-obs serves :9192, not :9090")
    if v.get("obs_alertmanager_config") != "/opt/demo-obs/alertmanager/alertmanager.yml":
        problems.append("co-resident obs: alertmanager path should be per-site")

    # Dedicated obs node: same three values, resolved off the obs group.
    d2 = Path(tempfile.mkdtemp())
    (d2 / "ded_hosts").mkdir(parents=True)
    (d2 / "ded_hosts" / "vars.yml").write_text(
        'site_dns_zone: netbird.ded.net\nmesh_ip_a: "100.127.0.16"\n'
        'has_obs_host: true\nintra_site_pair: false\n')
    # …and its relay TLS targets declared in the OBS group, not the site group —
    # the placement that hides a declaration from every check.
    # The comment BETWEEN entries is deliberate: a regex-run reader stops there
    # and reports part of the targets with no error.
    (d2 / "ded_obs_hosts").mkdir(parents=True)
    (d2 / "ded_obs_hosts" / "vars.yml").write_text(
        'obs_relay_tls_targets:\n'
        '  - "relay-a.ded.net:33073"\n'
        '  # a sibling goatnet with no obs host of its own, watched here\n'
        '  - "relay-b.ded.net:33073"\n'
        'obs_blackbox_enabled: true\n')
    inv2 = d2 / "inv.ini"
    inv2.write_text("[ded_hosts]\nmgmt-ded-01 ansible_host=100.127.0.16 router_role=A\n"
                    "[ded_obs_hosts]\nmgmt-ded-obs ansible_host=100.127.0.18 router_role=C\n")
    v2 = generate("ded", gv_dir=d2 / "ded_hosts", inv_path=inv2)
    if v2.get("obs_prometheus_url") != "http://localhost:9090":
        problems.append("dedicated obs: obs-host serves :9090")
    if v2.get("obs_alertmanager_config") != "/opt/obs-host/alertmanager.yml":
        problems.append("dedicated obs: alertmanager path is the role's")
    if not (v2.get("obs_prometheus_host") or "").endswith("100.127.0.18"):
        problems.append("dedicated obs: prometheus host should be the obs group's node")
    if v2.get("obs_relay_tls_targets") != ["relay-a.ded.net:33073", "relay-b.ded.net:33073"]:
        problems.append("declared relay TLS targets: obs-group placement, comment mid-list "
                        f"(got {v2.get('obs_relay_tls_targets')})")

    if problems:
        print("self-test FAILED:")
        for pr in problems:
            print("  -", pr)
        return 1

    # --- federation joiner axis (ADR 1084) ---------------------------------
    # A joiner (participates_in_spock + goatnet_founder:false) with a peer group.
    d3 = Path(tempfile.mkdtemp())
    (d3 / "join_hosts").mkdir(parents=True)
    (d3 / "join_hosts" / "vars.yml").write_text(
        'site_dns_zone: netbird.join.net\nmesh_ip_a: "100.127.0.59"\n'
        'participates_in_spock: true\ngoatnet_founder: false\nintra_site_pair: false\n'
        'ory_spock_enabled: true\n'
        'inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - orig\n')
    # the founder ("orig") the joiner peers with — its mesh_ip_a is the DSN host.
    (d3 / "orig_hosts").mkdir(parents=True)
    (d3 / "orig_hosts" / "vars.yml").write_text(
        'site_dns_zone: netbird.join.net\nmesh_ip_a: "100.127.0.58"\n'
        'participates_in_spock: true\ngoatnet_founder: true\n'
        'spock_mesh_publisher_host: "{{ mesh_ip_a }}"\n')
    inv3 = d3 / "inv.ini"
    inv3.write_text("[join_hosts]\nmgmt-join-01 ansible_host=100.127.0.59 router_role=A\n")
    vj = generate("join", gv_dir=d3 / "join_hosts", inv_path=inv3)
    if vj.get("spock_joiner") is not True:
        problems.append("joiner: spock_joiner should be true")
    if vj.get("spock_local_node") != "join":
        problems.append(f"joiner: spock_local_node (got {vj.get('spock_local_node')})")
    if vj.get("spock_peer_node") != "orig":
        problems.append(f"joiner: spock_peer_node (got {vj.get('spock_peer_node')})")
    if vj.get("spock_inbound_sub") != "sub_orig_to_join":
        problems.append(f"joiner: spock_inbound_sub (got {vj.get('spock_inbound_sub')})")
    if vj.get("spock_peer_dsn_host") != "100.127.0.58":
        problems.append(f"joiner: peer DSN host should be the founder's mesh_ip_a "
                        f"(got {vj.get('spock_peer_dsn_host')})")
    if vj.get("spock_ory_dbs") != ["kratos", "hydra"]:
        problems.append(f"joiner: spock_ory_dbs (got {vj.get('spock_ory_dbs')})")
    if not (vj.get("spock_seed_marker") or "").endswith("migrations.allow"):
        problems.append("joiner: spock_seed_marker not derived")
    # A joiner that names its founder takes the founder's ACL scope, never
    # its own site id (which no ACL declaration carries).
    (d3 / "join_hosts" / "vars.yml").write_text(
        (d3 / "join_hosts" / "vars.yml").read_text() + "join_founder_site: orig\n")
    vj = generate("join", gv_dir=d3 / "join_hosts", inv_path=inv3)
    if vj.get("acl_scope") != "orig":
        problems.append(f"joiner: acl_scope should be the founder's goatnet (got {vj.get('acl_scope')})")
    if vj.get("goatnet_founder") is not False:
        problems.append("joiner: goatnet_founder should read false (founder-only rows N/A)")

    # goatbuilder's environment is the goatnet that lists the site's group as
    # a member; a site no goatnet lists keeps its group's stem.
    pins3 = d3 / "fleet-pins.yaml"
    pins3.write_text("goatnets:\n  orig:\n    description: x\n    members:\n"
                     "      - orig_hosts\n      - join_hosts   # second site\n"
                     "    ca_id_var: goat_ca_id\n  other:\n    members: [other_hosts]\n"
                     "components: {}\n")
    vp = generate("join", gv_dir=d3 / "join_hosts", inv_path=inv3, pins_path=pins3)
    if vp.get("goatbuilder_env") != "orig":
        problems.append(f"joiner: goatbuilder_env should be its goatnet (got {vp.get('goatbuilder_env')})")
    if _goatnet_of("other_hosts", pins3) != "other" or _goatnet_of("absent_hosts", pins3) is not None:
        problems.append("goatnet lookup: inline members list or an unlisted group")
    if vj.get("goatbuilder_env") != "join":
        problems.append(f"unlisted site: goatbuilder_env should be the group stem (got {vj.get('goatbuilder_env')})")
    # A goatlite's goatnet is in the lite sidecar beside the pin table: a site
    # it grew is found there.
    (d3 / "lite-pins.yaml").write_text("goatnets:\n  orig:\n    members: [orig_hosts, grown_hosts]\n")
    if _goatnet_of("grown_hosts", pins3) != "orig" or _goatnet_of("join_hosts", pins3) != "orig":
        problems.append("goatnet lookup: the lite sidecar's members, then the pin table's")

    # A single-site founder emits NONE of the joiner values (rows stay N/A).
    vf = generate("orig", gv_dir=d3 / "orig_hosts", inv_path=inv3)
    if vf.get("spock_joiner") is not False:
        problems.append("founder: spock_joiner should be false")
    if "spock_inbound_sub" in vf or "spock_peer_dsn_host" in vf:
        problems.append("founder: must not emit joiner-only values")
    if vf.get("acl_scope") != "orig":
        problems.append(f"founder: acl_scope should be its own site id (got {vf.get('acl_scope')})")

    # The founder's half (tutorial 2, checkpoint 3): the subscriptions the
    # founder holds FROM each peer, named as the roles name them, for the peers
    # spock-mesh-peering wires: participating sites with a primary (router_role
    # A) host in [mgmt_hosts:children], filtered by the founder's topology
    # (none: no peer; explicit: inter_site_spock_peers; full_mesh: all). The
    # Ory subscriptions only for peers that enable ory_narrow too.
    import shutil
    d6 = Path(tempfile.mkdtemp())
    def site6(name, text):
        (d6 / f"{name}_hosts").mkdir(parents=True, exist_ok=True)
        (d6 / f"{name}_hosts" / "vars.yml").write_text(text)
    def inv6(*groups):
        body = "".join(f"[{g}_hosts]\n" + (f"mgmt-{g}-01 ansible_host=192.0.2.{10 + i} router_role={r}\n" if r else "")
                       for i, (g, r) in enumerate(groups))
        (d6 / "inv.ini").write_text(body + "[mgmt_hosts:children]\n" + "".join(f"{g}_hosts\n" for g, _ in groups))
        return d6 / "inv.ini"
    def f6(inv):
        return generate("orig", gv_dir=d6 / "orig_hosts", inv_path=inv)
    FOUNDER = "participates_in_spock: true\ngoatnet_founder: true\nory_spock_enabled: true\n"
    JOINER = "participates_in_spock: true\ngoatnet_founder: false\njoin_founder_site: orig\n"
    site6("orig", FOUNDER + "inter_site_spock_topology: full_mesh\n")
    site6("join", JOINER)
    site6("far", "participates_in_spock: true\ngoatnet_founder: true\n")
    keys6 = ("spock_founder_subs", "spock_founder_kratos_subs", "spock_founder_hydra_subs")
    v = f6(inv6(("orig", "A")))
    if any(k in v for k in keys6):
        problems.append(f"founder alone: no founder subscription values (got {[k for k in keys6 if k in v]})")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if v.get("spock_founder_subs") != ["sub_join_to_orig"]:
        problems.append(f"founder + joiner (full_mesh): spock_founder_subs (got {v.get('spock_founder_subs')})")
    if "spock_founder_kratos_subs" in v:
        problems.append("founder + a netbird-only joiner: no Ory subscription is expected")
    v = f6(inv6(("orig", "A"), ("join", "")))
    if "spock_founder_subs" in v:
        problems.append("a peer group with no host yet is not a peer")
    v = f6(inv6(("orig", "A"), ("join", "B")))
    if "spock_founder_subs" in v:
        problems.append("a peer group with only a B (standby) host is not a peer")
    site6("join", JOINER + "intra_site_pair: true\nory_spock_enabled: true\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if v.get("spock_founder_subs") != ["sub_join_a_to_orig"]:
        problems.append(f"an A/B peer's node is <site>_a (got {v.get('spock_founder_subs')})")
    if (v.get("spock_founder_kratos_subs"), v.get("spock_founder_hydra_subs")) != (
            ["ory_sub_join_a_kratos_to_orig_kratos"], ["ory_sub_join_a_hydra_to_orig_hydra"]):
        problems.append(f"Ory subscriptions for an Ory peer (got {v.get('spock_founder_kratos_subs')}, {v.get('spock_founder_hydra_subs')})")
    site6("join", JOINER)
    site6("orig", FOUNDER + "inter_site_spock_topology: none\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if any(k in v for k in keys6):
        problems.append("founder with topology none: the role wires nothing, so nothing is expected")
    site6("orig", FOUNDER)
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if any(k in v for k in keys6):
        problems.append("founder with no topology declared (none by default): nothing is expected")
    # Two goatnets in one inventory, and explicit topology: only the named peer.
    site6("orig", FOUNDER + "inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - join\n")
    v = f6(inv6(("orig", "A"), ("join", "A"), ("far", "A")))
    if v.get("spock_founder_subs") != ["sub_join_to_orig"]:
        problems.append(f"explicit topology: only the listed peer, not another goatnet's founder (got {v.get('spock_founder_subs')})")
    site6("orig", FOUNDER + "inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - far\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if any(k in v for k in keys6):
        problems.append("explicit topology naming a site not in the inventory: nothing is expected")
    # full_mesh wires every participating site the walk finds, so the role
    # subscribes to another goatnet's site in the same inventory too.
    site6("orig", FOUNDER + "inter_site_spock_topology: full_mesh\n")
    v = f6(inv6(("orig", "A"), ("join", "A"), ("far", "A")))
    if v.get("spock_founder_subs") != ["sub_far_to_orig", "sub_join_to_orig"]:
        problems.append(f"full_mesh: every participating site with a primary host (got {v.get('spock_founder_subs')})")
    # A peer is named by the site_id its group_vars declare, as the roles name
    # it (spock-mesh-peering's registry, ory-narrow-repset's peer sites),
    # falling back to the group stem; the explicit list is compared raw.
    site6("join", JOINER + "site_id: join-b\n")
    site6("orig", FOUNDER + "inter_site_spock_topology: full_mesh\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if v.get("spock_founder_subs") != ["sub_join_b_to_orig"]:
        problems.append(f"a peer's node comes from its site_id (got {v.get('spock_founder_subs')})")
    site6("orig", FOUNDER + "inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - join-b\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if v.get("spock_founder_subs") != ["sub_join_b_to_orig"]:
        problems.append(f"explicit: the list names the peer's site_id (got {v.get('spock_founder_subs')})")
    site6("orig", FOUNDER + "inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - join_b\n")
    v = f6(inv6(("orig", "A"), ("join", "A")))
    if "spock_founder_subs" in v:
        problems.append("explicit: the list is compared raw, as the role compares it (join_b is not join-b)")
    site6("join", JOINER)
    site6("orig", FOUNDER + "inter_site_spock_topology: mesh\ninter_site_spock_peers:\n  - join\n")
    v = f6(inv6(("orig", "A"), ("join", "A"), ("far", "A")))
    if v.get("spock_founder_subs") != ["sub_join_to_orig"]:
        problems.append(f"an unknown topology is read as explicit, the roles' else branch (got {v.get('spock_founder_subs')})")
    shutil.rmtree(d6)

    # The Postgres encoding rows expect the goatnet's encoding: UTF8 when
    # nothing is declared; the founder's declaration on the founder AND on
    # every joiner (which initialises with the founder's), even when the
    # joiner's own group_vars say otherwise.
    if vf.get("postgres_encoding") != "UTF8" or vj.get("postgres_encoding") != "UTF8":
        problems.append("encoding: an undeclared goatnet should expect UTF8")
    (d3 / "orig_hosts" / "vars.yml").write_text(
        (d3 / "orig_hosts" / "vars.yml").read_text() + "postgres_initdb_encoding: SQL_ASCII\n")
    (d3 / "join_hosts" / "vars.yml").write_text(
        (d3 / "join_hosts" / "vars.yml").read_text() + "postgres_initdb_encoding: UTF8\n")
    vf = generate("orig", gv_dir=d3 / "orig_hosts", inv_path=inv3)
    vj = generate("join", gv_dir=d3 / "join_hosts", inv_path=inv3)
    if vf.get("postgres_encoding") != "SQL_ASCII":
        problems.append(f"encoding: the founder's declaration (got {vf.get('postgres_encoding')})")
    if vj.get("postgres_encoding") != "SQL_ASCII":
        problems.append(f"encoding: a joiner expects its founder's encoding (got {vj.get('postgres_encoding')})")

    if problems:
        print("self-test FAILED:")
        for pr in problems:
            print("  -", pr)
        return 1
    print("self-test OK — values derived from config (scalars, bool flags, inventory host, "
          "fallback, obs location for both stacks, declared relay TLS targets, "
          "federation joiner axis).")
    return 0


def main():
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        raise SystemExit("usage: generate-values.py <env> [--stdout]")
    env = args[0]
    values = generate(env)
    out = render(values)
    if "--stdout" in sys.argv:
        sys.stdout.write(out)
    else:
        dest = HERE / f"values-{env}.yaml"
        dest.write_text(out)
        # A stand-up's phase 13 writes this file into the tree it runs from. It is
        # recorded as the stand-up's own write, so the source-of-record check does
        # not refuse the next run of the same tree for it (a later hand edit
        # changes the bytes and is refused as before).
        try:
            sys.path.insert(0, str(REPO / "ops/scripts/lib"))
            sys.dont_write_bytecode = True
            import standup_written
            standup_written.record(str(REPO), [str(dest)])
        except Exception:  # noqa: BLE001 - the record is a convenience, never a failure of the generator
            pass
        print(f"wrote {dest.relative_to(REPO)}  ({len(values)} values)")


if __name__ == "__main__":
    main()
