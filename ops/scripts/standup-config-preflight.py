#!/usr/bin/env python3
"""standup-config-preflight — assert a goatnet's group_vars are standup-ready
BEFORE any play runs against a host.

Each config defect in a standup otherwise surfaces one-per-run at play runtime,
as serial site-bootstrap attempts. Every check below is one such defect; the
number in brackets is its row in the standup friction list.
Run it after editing group_vars, before the first ansible-playbook:
table). Run it after editing group_vars, before the first ansible-playbook:

    ops/scripts/standup-config-preflight.py site_a_hosts [--obs site_a_obs_hosts]
    ops/scripts/standup-config-preflight.py site_c_hosts --class phone

Exit 0 = all checks pass. Non-zero = numbered FAIL lines, each naming the
group_vars key to fix and the failure it prevents. Offline — reads only
ops/ansible/group_vars/; contacts no host.
"""
import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("standup-config-preflight: needs PyYAML (pip3 install pyyaml)")

REPO = Path(__file__).resolve().parents[2]
GV = REPO / "ops" / "ansible" / "group_vars"

FAILS = []
WARNS = []


def fail(msg):
    FAILS.append(msg)


def warn(msg):
    WARNS.append(msg)


# F-393 — the reserved exclusions key that says "this group is a DIFFERENT CLASS
# from the reference", rather than listing the reference's files one by one.
#
# It can be written in .groupvars-parity.yaml with good reasoning and still
# exempt nothing, because both the
# enforcing path and --scaffold-plan matched exclusions by FILENAME: `if f in
# excl`. A key that is not a filename never matches one. Worse, the stale-
# exclusion hygiene loop then fired on it — "names a file no longer in
# reference" — telling the author to delete the decision.
#
# The exemption is deliberately NOT silent. A class that waives twenty files is
# a bigger claim than a per-file exclusion, so it prints what it waived; a
# reviewer sees the count and the reason rather than a clean run.
GROUP_CLASS_KEY = "__group_class__"


def split_exclusions(excl):
    """(per-file exclusions, class reason or None) from one group's excl map."""
    reason = excl.get(GROUP_CLASS_KEY)
    files = {k: v for k, v in excl.items() if k != GROUP_CLASS_KEY}
    return files, reason


def resolve_reference(spec, override=None):
    """(reference group, None) when usable, else (None, why and what to do).

    The reference is one of the operator's own goatnets: its group_vars file set
    is what a new site is checked and scaffolded against. A fresh checkout
    declares none (`reference: ''`), so "none declared" and "declared but not
    found" are told apart and each says how to proceed.
    """
    ref = override or spec.get("reference")
    if not ref:
        return None, (
            "no reference goatnet is declared: `reference:` in "
            "group_vars/.groupvars-parity.yaml is empty. Set it to the group_vars "
            "directory of a goatnet you already run (e.g. reference: <site>_hosts), "
            "or pass --scaffold-from <group> for one run. A goatlite site "
            "(preset: lite) needs neither: ops/scripts/goatlite-render.py writes "
            "its whole config surface.")
    if not (GV / ref).is_dir():
        return None, (
            f"reference '{ref}' has no directory under group_vars/ ({GV / ref}). "
            "Name an existing <site>_hosts directory in .groupvars-parity.yaml "
            "or with --scaffold-from.")
    return ref, None


def check_file_inventory(group):
    """[30/32] Skeleton-as-file-inventory: a new env's config surface is the
    REFERENCE env's FILE SET, not one vars.yml. Every reference file missing
    from this env must be present OR declared as an intentional exclusion (with
    a reason) in .groupvars-parity.yaml. A missing-and-undeclared file FAILS —
    that's how 22 services were declared in isitup_services yet silently never
    deployed (their per-service group_vars file simply didn't exist)."""
    manifest = GV / ".groupvars-parity.yaml"
    if not manifest.is_file():
        return  # no parity manifest → skip (not every env opts in)
    spec = yaml.safe_load(manifest.read_text()) or {}
    ref, why = resolve_reference(spec)
    if why:
        warn(f"file-inventory check skipped: {why}")
        return
    excl = (spec.get("exclusions", {}) or {}).get(group, {}) or {}
    file_excl, group_class = split_exclusions(excl)
    ref_files = {p.name for p in (GV / ref).glob("*.yml")}
    env_files = {p.name for p in (GV / group).glob("*.yml")}
    missing = sorted(ref_files - env_files - {"pins.yml", "vars.yml"})
    by_class = []
    for f in missing:
        if f in file_excl:
            continue
        if group_class:
            # Scoped by construction: `missing` is derived from ref_files, so a
            # class can only ever waive files the reference actually has. It can
            # never invent an exemption for a file nobody ships.
            by_class.append(f)
            continue
        fail(f"[file-inventory] {group} lacks {f} (present in reference {ref}) and "
             f"it is NOT a declared exclusion — port it, or add it to "
             f".groupvars-parity.yaml exclusions.{group} with a reason (row 30/32)")
    if by_class:
        warn(f"[file-inventory] {group}: {len(by_class)} reference file(s) waived by "
             f"{GROUP_CLASS_KEY} — {group_class} · waived: {', '.join(by_class)}")
    # hygiene: an exclusion for a file the reference no longer has is dead.
    # GROUP_CLASS_KEY is not a filename and is exempt from this by definition.
    for f in file_excl:
        if f not in ref_files:
            warn(f"[file-inventory] exclusion {group}.{f} names a file no longer "
                 f"in reference {ref} — remove the stale exclusion")


def check_capability_toggles(group):
    """[F-437] The file-inventory rule above catches a missing FILE. It cannot
    catch a capability the reference turns on with a bare `<thing>_enabled: true`
    INSIDE a file both envs have — vars.yml. Nothing is missing, so nothing is
    reported, and the two envs quietly diverge.

    A sandbox can set `herd_enabled` and `netview_enabled` and carry
    `compliance` / `netview-response` isitup rows that its production sibling
    lacks, while this script and the file-inventory check report OK, because no
    FILE is absent. Surfaces then differ between a sandbox and its production
    sibling with no record saying whether that is a decision.

    OPT-IN, deliberately. Enrolment is per-group under `capability_parity` so
    turning this on cannot red-line every env at once — a fleet-wide flag day
    would be reverted rather than answered. An enrolled group must, for each
    listed toggle, either SET it or carry a reason. Same shape as the file
    rule: absence-as-data, every absence gets a home."""
    manifest = GV / ".groupvars-parity.yaml"
    if not manifest.is_file():
        return
    spec = yaml.safe_load(manifest.read_text()) or {}
    enrolled = (spec.get("capability_parity", {}) or {}).get(group)
    if not enrolled:
        return  # group not enrolled — silent by design
    ref, why = resolve_reference(spec)
    if why:
        warn(f"capability-parity check skipped: {why}")
        return
    ref_vals, _ = load_group(ref)
    env_vals, _ = load_group(group)
    declared = enrolled if isinstance(enrolled, dict) else {}
    # Every *_enabled the REFERENCE turns on is in scope. Deriving the scope
    # from the reference rather than from a hand-list means a capability added
    # to the reference later cannot slip past by nobody remembering to list it.
    ref_on = sorted(k for k, v in ref_vals.items()
                    if k.endswith("_enabled") and v is True)
    for key in ref_on:
        if key in env_vals:
            continue  # target has made a call, either way
        if key in declared:
            continue  # absence has a recorded reason
        fail(f"[capability-parity] {group} does not set {key}, which reference "
             f"{ref} enables — set it, or record why under "
             f"capability_parity.{group} in .groupvars-parity.yaml")
    for key in declared:
        if key not in ref_on:
            warn(f"[capability-parity] {group}.{key} names a toggle reference "
                 f"{ref} no longer enables — remove the stale entry")


def check_rescue_nodes(values, group):
    """[ADR 1183] A site says what rescue nodes it has, or says why it has none.

    Two classes exist for the worst day a site has — BREAKGLASS (ADR 1114), the
    way in when the mesh and the control plane are both down, and NETWORK-JUMP
    (ADR 1131), the reach to switches, routers and out-of-band gear management.
    Neither was part of the standup path, and the result was a break-glass node
    with no config scope on its own goatnet, a jump class with zero peers
    anywhere, and a 47-hour outage of a rescue node that nothing graded.

    The check is on the ANSWER, not on the node: "none, because the switch is in
    the same cabinet as the operator" is a fine answer for a single-rack site.
    Silence is not, because silence and oversight are the same thing here."""
    for flag, reason_key, adr, what in (
        ("has_breakglass_node", "breakglass_absent_reason", "ADR 1114",
         "a break-glass node — the way in when the mesh and the control plane are both down"),
        ("has_network_jump_node", "network_jump_absent_reason", "ADR 1131",
         "a network-jump host — reach to the switch, the router and out-of-band gear management"),
    ):
        if flag not in values:
            fail(f"{flag} undefined — this site must declare whether it has "
                 f"{what} ({adr}). Set `{flag}: true` with the node in inventory "
                 f"group [{group.replace('_hosts', '')}_{flag[4:-5]}_hosts], or "
                 f"`{flag}: false` with `{reason_key}: <why>` (ADR 1183)")
            continue
        if values[flag] is True:
            continue
        reason = str(values.get(reason_key, "") or "").strip()
        if not reason:
            fail(f"{flag} is false with no {reason_key} — record in one sentence "
                 f"what covers this site instead, or what is on order (ADR 1183)")


def _mgmt_hosts_children(inv):
    """The group names listed under [mgmt_hosts:children] in `inv`, or None
    when the file or the section is absent."""
    if not inv.is_file():
        return None
    out, inside, seen = set(), False, False
    for line in inv.read_text().splitlines():
        st = line.split("#", 1)[0].split(";", 1)[0].strip()
        if st.startswith("["):
            inside = st == "[mgmt_hosts:children]"
            seen = seen or inside
            continue
        if inside and st:
            out.add(st.split()[0])
    return out if seen else None


def _group_hosts(inv, group):
    """The host names listed under [<group>] in `inv` ([] when absent)."""
    if not inv.is_file():
        return []
    out, inside = [], False
    for line in inv.read_text().splitlines():
        st = line.split("#", 1)[0].split(";", 1)[0].strip()
        if st.startswith("["):
            inside = st == f"[{group}]"
            continue
        if inside and st:
            out.append(st.split()[0])
    return out


def check_first_host_name(group, v):
    """[first host] The stand-up limits the plays that run on a site's first
    host alone (SPIRE, the LAN services, the dashboard, the portal, grant-keyd)
    to the host of its group whose inventory line declares router_role=A, else,
    where no host declares it, to the hosts named `mgmt-<site_id>-01*`. A site
    with neither passed every gate, ran eight phases and stopped at the first
    such play (GB-063). Checked only once the group has hosts in the inventory:
    before that there is nothing to name. A joining site (goatnet_founder:
    false) is not judged: standup never runs it, and join-node limits every
    play to the node it names."""
    if not (str(v.get("mgmt_stack_profile", "")).strip() == "full" or v.get("has_mgmt_api") is True):
        return
    if not bool(v.get("goatnet_founder", True)):
        return
    site = str(v.get("site_id") or "").strip()
    if not site or "{{" in site:
        return
    lines = _group_host_lines(REPO / "ops" / "ansible" / "inventory" / "mgmt-hosts.ini", group)
    if not lines:
        return
    if any(w.split("=", 1)[1].strip("'\"") == "A" for line in lines for w in line.split()[1:] if w.startswith("router_role=")):
        return
    import fnmatch
    hosts = [line.split()[0] for line in lines]
    want = f"mgmt-{site}-01*"
    if not any(fnmatch.fnmatch(h, want) for h in hosts):
        fail(f"[first host] no host of [{group}] in inventory/mgmt-hosts.ini declares "
             f"router_role=A or is named {want} (found: {', '.join(hosts)}). The stand-up "
             f"limits its first-host plays to that host and refuses when there is none "
             f"(GB-063). Declare router_role=A on the site's first host's line.")


def _group_host_lines(inv, group):
    """The host lines under [<group>] in `inv`, comments removed ([] when absent)."""
    if not inv.is_file():
        return []
    out, inside = [], False
    for line in inv.read_text().splitlines():
        st = line.split("#", 1)[0].split(";", 1)[0].strip()
        if st.startswith("["):
            inside = st == f"[{group}]"
        elif inside and st:
            out.append(st)
    return out


def check_intra_site_pair(group, v, before_enrolment=False):
    """[pair] intra_site_pair: true runs the intra-site Postgres streaming
    replication play, which reads mesh_ip_b and the router_role=B host. Declared
    before the second core machine exists, the run stopped in phase 6 on
    'mesh_ip_b' is undefined. Refused here unless both are declared. Before
    enrolment (join-node phases 3 and 7 pass --before-enrolment) the standby has
    no mesh address yet, so a mesh placeholder (TBD_<...>MESH_IP<...>) stands for
    mesh_ip_b; the router_role=B host line is required either way. The refusal
    is GB-625 in ops/errors/catalog.d/."""
    if v.get("intra_site_pair") is not True:
        return
    mesh_b = str(v.get("mesh_ip_b") or "").strip()
    has_mesh_b = bool(mesh_b) and (not mesh_b.startswith("TBD_") or (before_enrolment and bool(MESH_PLACEHOLDER.fullmatch(mesh_b))))
    lines = _group_host_lines(REPO / "ops" / "ansible" / "inventory" / "mgmt-hosts.ini", group)
    has_b = any(re.search(r"(^|\s)router_role=['\"]?[Bb]['\"]?(\s|$)", ln) for ln in lines)
    if has_mesh_b and has_b:
        return
    lacking = [w for w, ok in (("mesh_ip_b", has_mesh_b), (f"a router_role=B host under [{group}] in inventory/mgmt-hosts.ini", has_b)) if not ok]
    fail(f"GB-625: [pair] intra_site_pair is true but the standby is not declared: no {' and no '.join(lacking)}. "
         f"The pair play reads both and stops mid-run without them. Set intra_site_pair: false "
         f"until the standby joins, or join the standby (its router_role=B line and mesh_ip_b) first.")


def check_mgmt_hosts_membership(group, v):
    """[Spock discovery] Every inter-site Spock role finds its peers by walking
    groups['mgmt_hosts'] (roles/spock-mesh-peering). A management-stack group
    that is not a child of [mgmt_hosts:children] in inventory/mgmt-hosts.ini is
    invisible to that walk: a founder missing from it leaves every joiner with
    zero peers. Checked for this group and the groups it federates with (its
    join_founder_site and inter_site_spock_peers), each that runs the
    management stack (mgmt_stack_profile: full, or has_mgmt_api: true)."""
    inv = REPO / "ops" / "ansible" / "inventory" / "mgmt-hosts.ini"
    names = [group]
    founder = str(v.get("join_founder_site") or "").strip()
    peers = v.get("inter_site_spock_peers") or []
    for site in ([founder] if founder else []) + [str(p) for p in peers if isinstance(p, str)]:
        if "{{" in site:
            continue
        g = site.replace("-", "_") + "_hosts"
        if g not in names:
            names.append(g)
    needs = []
    for g in names:
        gv = v if g == group else (load_group(g)[0] if (GV / g).is_dir() else None)
        if gv is None:
            continue
        if str(gv.get("mgmt_stack_profile", "")).strip() == "full" or gv.get("has_mgmt_api") is True:
            needs.append(g)
    if not needs:
        return
    children = _mgmt_hosts_children(inv)
    if children is None:
        fail(f"[mgmt_hosts] inventory/mgmt-hosts.ini has no "
             f"[mgmt_hosts:children] section — Spock peer discovery walks groups['mgmt_hosts'] "
             f"and would find none of {', '.join(needs)}. Add the section listing every "
             f"management-stack group.")
        return
    for g in needs:
        if g not in children:
            fail(f"[mgmt_hosts] {g} runs the management stack but is not a child of "
                 f"[mgmt_hosts:children] in inventory/mgmt-hosts.ini — Spock peer discovery "
                 f"walks groups['mgmt_hosts'], so every site federating with it sees zero "
                 f"peers. Add the line `{g}` under [mgmt_hosts:children].")


# A mesh address is known only once the node has enrolled (join-node phase 10),
# so its placeholder is the one TBD_ sentinel a run before enrolment expects.
MESH_PLACEHOLDER = re.compile(r"TBD_[A-Z0-9_]*MESH_IP[A-Z0-9_]*")


def check_tbd_sentinels(raw, before_enrolment=False):
    """[P1] TBD_ sentinels — the runbook's own first-boot gate, surfaced early.

    With before_enrolment, a mesh-address placeholder (TBD_<...>MESH_IP<...>)
    is a WARN, not a FAIL: join-node's phases 3 and 7 run before the node has
    a mesh address, and phase 12 runs this check again without the flag, after
    the address is filled. Every other sentinel fails either way."""
    for m in sorted(set(re.findall(r"TBD_[A-Z0-9_]+", raw))):
        if before_enrolment and MESH_PLACEHOLDER.fullmatch(m):
            warn(f"mesh-address placeholder {m}: allowed before enrolment; "
                 "it fails once the hosts have enrolled (a founder's standup phase 8 "
                 "records them, a joining node's join-node phase 12 checks)")
        else:
            fail(f"TBD sentinel still present: {m}")


def state_dir():
    """The project's local state directory, as goatbuilder and standup-mesh-record.py
    read it: `deploy.state_dir` in ops/goatbuilder/goatbuilder.yaml, else ~/.goat/state."""
    try:
        cfg = yaml.safe_load((REPO / "ops/goatbuilder/goatbuilder.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        cfg = {}
    return Path(str((cfg.get("deploy") or {}).get("state_dir") or "~/.goat/state")).expanduser()


def founder_before_enrolment(v):
    """A founder site's hosts get their mesh addresses at standup phase 8, which
    records them (standup-mesh-record.py) from <state_dir>/standup-<site>-mesh-ips.json.
    Until that record exists, a founder's mesh-address placeholders are expected at
    phase 1, exactly as a joining node's are before join-node phase 10. Once it
    exists, a placeholder left over fails as before. A joining site
    (goatnet_founder: false) passes --before-enrolment itself and is not judged here."""
    if not bool(v.get("goatnet_founder", True)):
        return False
    site = str(v.get("site_id") or "").strip()
    if not site:
        return False
    return not (state_dir() / f"standup-{site}-mesh-ips.json").exists()


# --- machine class -----------------------------------------------------------
# A machine class declares, once, what every node of the class differs in
# (docs/design/phone-node.md; gate row H5). Its declarations are the variables
# of the Ansible group class_<name>, in group_vars/class_<name>.yml; a node is
# in the class when inventory/mgmt-hosts.ini lists it under [class_<name>].
# The one key `machine_class` describes the class to this check and is not a
# value a site could repeat.
CLASS_FAILS = []
CLASS_META_KEY = "machine_class"


def class_fail(msg):
    CLASS_FAILS.append(msg)
    fail(msg)


def _inventory_section(inv, section):
    """{host: its line} for one bare section of an inventory, in order; None
    when the file or the section is absent."""
    if not inv.is_file():
        return None
    out, inside, seen = {}, False, False
    for line in inv.read_text().splitlines():
        st = line.split("#", 1)[0].split(";", 1)[0].strip()
        if st.startswith("["):
            inside = st == f"[{section}]"
            seen = seen or inside
            continue
        if inside and st:
            out[st.split()[0]] = st
    return out if seen else None


def apply_machine_class(name, group, v):
    """--class <name>: the site's values with the class's declarations under
    them, after checking the site holds what the class declares.

      * the class has its file, group_vars/class_<name>.yml;
      * every host of the site's group is in [class_<name>] in
        inventory/mgmt-hosts.ini, or no play would give it the class's values;
      * the site's own group_vars set none of the class's keys to another
        value (the same value is a WARN: it is written twice);
      * the site sets no key the class rules out (`site_must_not_set`);
      * a class with `lan_address: none` has no ansible_host on its hosts'
        lines in inventory/mgmt-hosts.ini.

    Each failure is a FAIL line, and one GB-301 line follows them."""
    tag = f"[class {name}]"
    path = GV / f"class_{name}.yml"
    if not path.is_file():
        class_fail(f"{tag} no declarations for the machine class: {path.relative_to(REPO)} "
                   "is not in this checkout")
        return v
    try:
        declared = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        sys.exit(f"unparseable {path}: {e}")
    meta = declared.pop(CLASS_META_KEY, None) or {}
    where = f"group_vars/{group}/"
    for key, want in declared.items():
        if key not in v:
            continue
        if v[key] != want:
            class_fail(f"{tag} {where} sets {key}: {v[key]!r}, and the class declares "
                       f"{want!r} ({path.relative_to(REPO)}). Remove {key} from {where}; "
                       "a node that needs another value is not of this class")
        else:
            warn(f"{tag} {where} repeats {key}, which the class declares "
                 f"({path.relative_to(REPO)}); remove it from {where}")
    for prefix in meta.get("site_must_not_set") or []:
        for key in sorted(k for k in v if k.startswith(str(prefix))):
            class_fail(f"{tag} {where} sets {key}, and a {name} node takes none of "
                       f"{prefix}* ({path.relative_to(REPO)}, machine_class.site_must_not_set)")
    inv = REPO / "ops" / "ansible" / "inventory" / "mgmt-hosts.ini"
    hosts = _inventory_section(inv, group)
    members = _inventory_section(inv, f"class_{name}")
    if not hosts:
        class_fail(f"{tag} inventory/mgmt-hosts.ini lists no host under [{group}]")
    for host, line in (hosts or {}).items():
        if host not in (members or {}):
            class_fail(f"{tag} {host} is not under [class_{name}] in inventory/mgmt-hosts.ini, "
                       "so no play gives it the class's values. Add the section and the "
                       f"line `{host}`")
        if str(meta.get("lan_address", "")) == "none" and re.search(r"\bansible_host=", line):
            class_fail(f"{tag} {host} has an ansible_host in inventory/mgmt-hosts.ini, and a "
                       f"{name} node has no LAN address. Leave the line as the name alone; "
                       "its mesh address goes in inventory/mgmt-hosts-mesh.ini")
    return {**declared, **v}


def _load_module(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _acl_tests():
    """netbird_acl_tests from ops/warrant/rule-intents/netbird-acl.yaml, by goatnet."""
    path = REPO / "ops/warrant/rule-intents/netbird-acl.yaml"
    if not path.is_file():
        return {}
    return (yaml.safe_load(path.read_text()) or {}).get("netbird_acl_tests") or {}


def _acl_scope(v):
    """The goatnet scope a site's ACL declaration is read under, and whether the
    site is a joiner. ACL declarations are per goatnet: a joining site
    (goatnet_founder: false) enrols into its founder's goatnet, so its scope is
    join_founder_site; a founder's is its own site_id. The same rule gives the
    acceptance rows their acl_scope (ops/validation/generate-values.py)."""
    joiner = str(v.get("goatnet_founder", "")).lower() == "false"
    founder = str(v.get("join_founder_site") or "").strip()
    if joiner and founder and "{{" not in founder:
        return founder, True
    return str(v.get("site_id", "") or ""), False


def check_assay_probe_blocks(v, raw, acl_tests=None):
    """[assay probe] A site that turns the assay probe on gives it the two things
    its goat rows need: fabric read (zenoh_universal_read_cns lists its CN, rule 2
    of ops/ci/check-assay-probe-identity.py) and ACL assertions for the goatnet
    (netbird_acl_tests.<scope>). Without the first, fabric-put-subscribe-roundtrip
    hears nothing; without the second, goat-acl-declaration-holds has nothing to
    hold. The scope is the one that row checks (_acl_scope): a joining site's is
    its founder's, so a joiner needs no entry of its own (GBI-46).
    group_vars/_examples/zagros_hosts carries both."""
    if str(v.get("assay_probe_enabled", "")).lower() != "true":
        return
    rule = REPO / "ops/ci/check-assay-probe-identity.py"
    why = None
    if rule.is_file():
        why = _load_module("check_assay_probe_identity", rule).universal_read_error(raw)
    else:
        warn(f"assay probe fabric-read check skipped: this tree has no {rule.relative_to(REPO)}")
    if why:
        fail(f"assay_probe_enabled is true, but {why}. Add it under zenoh_universal_read_cns, "
             "as group_vars/_examples/zagros_hosts/vars.yml does")
    scope, joiner = _acl_scope(v)
    tests = _acl_tests() if acl_tests is None else acl_tests
    if (tests or {}).get(scope):
        return
    if joiner:
        fail(f"assay_probe_enabled is true, but netbird_acl_tests has no assertions for {scope}, "
             "the founder this site joins (join_founder_site), in "
             "ops/warrant/rule-intents/netbird-acl.yaml, so the assay row goat-acl-declaration-holds "
             "fails: a joining site is checked against its founder's assertions. Add them under "
             f"{scope}: (or alias it to the goatnet's anchor), then run ops/warrant/generate.py")
    else:
        fail(f"assay_probe_enabled is true, but netbird_acl_tests has no assertions for {scope} "
             "in ops/warrant/rule-intents/netbird-acl.yaml, so the assay row "
             "goat-acl-declaration-holds fails. Add them as "
             "group_vars/_examples/zagros_hosts/netbird-acl.example.yaml does")


def _acl_taxonomy():
    path = REPO / "ops/ansible/netbird_acl_taxonomy.yml"
    return yaml.safe_load(path.read_text()) if path.is_file() else None


def check_acl_taxonomy_stanza(v, taxonomy=None):
    """[ACL taxonomy] The goatnet's ACL groups are declared under
    netbird_acl_taxonomy: in ops/ansible/netbird_acl_taxonomy.yml. Phase 1's ACL
    gate (netbird-policy-posture.py --declared) refuses a site without them; a
    joining site's ACL is its founder's (join_founder_site), as there."""
    joiner = str(v.get("goatnet_founder", "")).lower() == "false"
    site = str((v.get("join_founder_site") if joiner else v.get("site_id")) or "")
    tax = _acl_taxonomy() if taxonomy is None else taxonomy
    if tax is None:
        warn("ACL taxonomy check skipped: this tree has no ops/ansible/netbird_acl_taxonomy.yml")
        return
    if site and site not in (tax.get("netbird_acl_taxonomy") or {}):
        fail(f"'{site}' has no stanza under netbird_acl_taxonomy: in ops/ansible/netbird_acl_taxonomy.yml, "
             "so phase 1's ACL gate refuses it. Add it as "
             "group_vars/_examples/zagros_hosts/netbird-acl-taxonomy.example.yaml does")


_COMPOSE_REQUIRED = re.compile(r"\$\{([A-Z0-9_]+_IMAGE):\?")


def check_compose_required_present(group, pins, compose):
    """[compose pins] A component whose image the management compose file requires
    (an `_IMAGE` variable it interpolates with `:?`) cannot be declared absent for this goatnet: the image var
    goes unset and phase 5 stops when compose interpolates the file."""
    required = set(_COMPOSE_REQUIRED.findall(compose))
    goatnet = next((gn for gn, spec in (pins.get("goatnets") or {}).items()
                    if group in ((spec or {}).get("members") or [])), None)
    for cname, spec in (pins.get("components") or {}).items():
        env_var = str(spec.get("var", "")).upper()
        if env_var not in required:
            continue
        devs = spec.get("deviations") or {}
        dev = devs.get(group) or (devs.get(goatnet) if goatnet else None) or {}
        if dev.get("absent") is True:
            fail(f"{cname} is declared absent for {goatnet or group} in ops/pins/fleet-pins.yaml, "
                 f"but ops/compose/mgmt-host/docker-compose.yml requires {env_var} (its "
                 f"{spec.get('var')} pin). Remove the deviation; phase 5 stops without it")


def check_audit_subscriber_cutover(group, v, pins):
    """[audit cutover] The audit-subscriber pin row says in `cutover:` whether its
    image is the metadata-only (V2) writer (v2 or none, from the image's
    io.goat.audit-subscriber.cutover label); a deviation that declares no
    `cutover:` inherits the row's. Phase 13's role gate
    (roles/audit-subscriber/tasks/cutover-gate.yml) refuses the image unless
    audit_subscriber_v2_enabled agrees with the label. Say so before the node
    changes (GB-612)."""
    row = next((s for s in (pins.get("components") or {}).values()
                if (s or {}).get("var") == "audit_subscriber_image"), None)
    if row is None or row.get("cutover") not in ("v2", "none"):
        return
    goatnet = next((gn for gn, spec in (pins.get("goatnets") or {}).items()
                    if group in ((spec or {}).get("members") or [])), None)
    devs = row.get("deviations") or {}
    picked, where = row, "the fleet value"
    for scope in (group, goatnet):
        if scope and scope in devs:
            picked, where = devs[scope] or {}, f"deviation '{scope}'"
            break
    if picked.get("absent") is True or (picked is row and row.get("fleet") is None):
        return
    flag = v.get("audit_subscriber_v2_enabled", False)
    if isinstance(flag, str):
        if "{{" in flag:
            return
        flag = flag.strip().lower() in ("true", "yes", "1")
    v2 = picked.get("cutover", row["cutover"]) == "v2"
    if v2 == bool(flag):
        return
    pin = f"{where} of the audit-subscriber row in ops/pins/fleet-pins.yaml"
    if v2:
        fail(f"GB-612: the pinned audit subscriber ({pin}, cutover: v2) is the metadata-only writer, "
             f"and {group} has not cut over to it: phase 13's audit-subscriber role refuses the image "
             f"unless audit_subscriber_v2_enabled: true. Cut the site over in "
             f"ops/ansible/group_vars/{group}/ (audit_subscriber_v2_enabled: true, "
             "audit_subscriber_receiving_site, a seeded state directory and, with storage, "
             "minio_tls_enabled: true and an https:// endpoint; docs/operations/audit-replay-cutover.md), "
             f"or declare audit-subscriber absent for {group} in ops/pins/fleet-pins.yaml "
             "(deviations, absent: true, with its reason).")
    else:
        fail(f"GB-612: {group} sets audit_subscriber_v2_enabled: true, and the pinned audit subscriber "
             f"({pin}, cutover: none) predates the metadata-only writer: phase 13's audit-subscriber role "
             "refuses it, because it would ignore the V2 settings and keep storing message bodies. Pin the "
             "released metadata-only image with cutover: v2 (docs/operations/audit-replay-cutover.md), or "
             f"set audit_subscriber_v2_enabled: false in ops/ansible/group_vars/{group}/ until it is pinned.")


def _pin_tables():
    """fleet-pins.yaml merged with its lite sidecar, as the resolver reads them;
    None when they cannot be read here."""
    lib = REPO / "ops/consistency/python"
    if not (lib / "goat_consistency/resolve.py").is_file():
        warn(f"compose-pins check skipped: this tree has no pin resolver ({lib.relative_to(REPO)})")
        return None
    sys.path.insert(0, str(lib))
    from goat_consistency import resolve
    try:
        t = resolve.load_tables()
    except (resolve.SchemaError, OSError) as e:  # generate-pins.py reports a bad table
        warn(f"compose-pins check skipped: the pin tables did not load ({e})")
        return None
    # goatnets is already the merged table (fleet + lite sidecar); lite_goatnets is
    # only the set of names the sidecar declared.
    return {"goatnets": dict(t.goatnets or {}), "components": t.components}


def _portal_declared_absent(group):
    """Whether ops/pins/fleet-pins.yaml declares the portal absent for this
    group or its goatnet: such a site runs no portal play (standup plans it as a
    SKIPPED line), so it owes none of the portal's keys. A goatlite's goatnet is
    in the sidecar, which marks components absent for other reasons; it is not
    read here, as standup does not read it for this."""
    def load(p):
        try:
            return (yaml.safe_load(p.read_text()) or {}) if p.is_file() else {}
        except (OSError, yaml.YAMLError):
            return {}
    fleet = load(REPO / "ops/pins/fleet-pins.yaml")
    goatnets = dict(fleet.get("goatnets") or {})
    devs = dict(((fleet.get("components") or {}).get("portal") or {}).get("deviations") or {})
    goatnet = next((n for n, g in goatnets.items() if group in ((g or {}).get("members") or [])), None)
    dev = next((devs[s] for s in (group, goatnet) if s and s in devs), None)
    return isinstance(dev, dict) and dev.get("absent") is True


def _portal_renders(v, group):
    """Whether the portal renders into this group: not where the pins declare
    it absent; elsewhere, the same parsed keys the cert-identity check below
    reads (F-394)."""
    if _portal_declared_absent(group):
        return False
    return any(k == "portal_image" or k.startswith("portal_cert_sign_")
               or k == "portal_identity_model" for k in v)


def check_portal_release_sets(group, v):
    """The portal's release-set decision (GB-573). A portal that renders a
    release-set registry takes this goatnet's own sets (portal_release_sets) or
    the example registry on purpose (portal_release_sets_use_example: true);
    with neither, phase 12 stops at roles/goat-zenoh-portal/tasks/
    release-sets-guard.yml. The role's default takes the example only on the
    example goatnet (site_id zagros or zagros-*), and portal_release_sets_path ""
    turns the release reveal off."""
    if not _portal_renders(v, group):
        return
    if str(v.get("portal_release_sets_path", "x") or "") == "":
        return
    sets = v.get("portal_release_sets") or []
    if isinstance(sets, list) and sets:
        return
    if isinstance(sets, str) and "{{" in sets:
        return
    use = v.get("portal_release_sets_use_example")
    if use is None:
        use = re.match(r"^zagros(-|$)", str(v.get("site_id", "") or "")) is not None
    elif isinstance(use, str):
        if "{{" in use:
            return
        use = use.strip().lower() in ("true", "yes", "1")
    if bool(use):
        return
    fail(f"GB-573: {group} renders the portal and makes no release-set decision: declare "
         f"this goatnet's sets as portal_release_sets in group_vars/{group}/data-access.yml, "
         "or set portal_release_sets_use_example: true to take the example registry "
         "(ops/permissions/release-sets.yaml) on purpose, or portal_release_sets_path: \"\" "
         "to turn the release reveal off. Otherwise phase 12's portal role stops at "
         "tasks/release-sets-guard.yml.")


def load_group(group):
    d = GV / group
    if not d.is_dir():
        sys.exit(f"standup-config-preflight: no group_vars dir {d}")
    merged, raw = {}, ""
    for f in sorted(d.glob("*.yml")):
        text = f.read_text()
        raw += text
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError as e:
            sys.exit(f"unparseable {f}: {e}")
        if isinstance(data, dict):
            merged.update(data)
    return merged, raw


def scaffold_plan(group, ref_override=None):
    """--scaffold-plan: what config surface does this goatnet still owe?

    The rest of this script refuses when group_vars/<group>/ is absent, which is
    correct before a play runs and useless to the person who has not authored the
    surface yet — the state EVERY new goatnet starts in. This mode answers the
    prior question: given the reference env's file set, which files does this env
    have, which are missing, and which absences are already declared. Offline,
    read-only, and safe to run against a group that does not exist at all.
    """
    manifest = GV / ".groupvars-parity.yaml"
    if not manifest.is_file():
        sys.exit(f"scaffold-plan: no {manifest} — nothing defines 'complete'")
    spec = yaml.safe_load(manifest.read_text()) or {}
    ref, why = resolve_reference(spec, ref_override)
    if why:
        sys.exit(f"scaffold-plan: {why}")
    excl = (spec.get("exclusions", {}) or {}).get(group, {}) or {}
    file_excl, group_class = split_exclusions(excl)
    ref_files = sorted(q.name for q in (GV / ref).glob("*.yml"))
    have = {q.name for q in (GV / group).glob("*.yml")} if (GV / group).is_dir() else set()

    print(f"scaffold-plan: {group}  (reference: {ref})")
    if not (GV / group).is_dir():
        print(f"  group_vars/{group}/ does not exist yet — every file below is owed.")
    if group_class:
        print(f"  class: {group_class}")
        print("  Files below marked by-class are waived by that declaration, not ported.")
    print()
    owed, declared, classed = [], [], []
    for f in ref_files:
        note = ""
        if f in have:
            mark = "have"
        elif f in file_excl:
            mark = "excluded"
            declared.append(f)
            note = f"   ({file_excl[f]})"
        elif group_class:
            mark = "by-class"
            classed.append(f)
        else:
            mark = "MISSING"
            owed.append(f)
        print(f"  {mark:9s} {f}{note}")
    print()
    print(f"  {len(have & set(ref_files))} present · {len(owed)} missing · "
          f"{len(declared)} declared-absent · {len(classed)} waived-by-class · "
          f"{len(ref_files)} in reference")
    if owed:
        print()
        print("  Each MISSING file is a decision, not a chore: port it with every")
        print(f"  value re-threaded for {group}, or declare the absence with a reason")
        print(f"  in {manifest.relative_to(REPO)} under exclusions.{group}.")
        print("  Copying a reference file without re-threading mints the WRONG")
        print("  goatnet's identity — URI SANs and anchors are freeze-critical")
        print("  (Class A, docs/design/instance-variability-model.md §1).")
    return 1 if owed else 0



# --- scaffold ---------------------------------------------------------------
# Values a scaffold may derive mechanically, because they are a pure function of
# the new site's identity. Everything else is either a secret or a decision, and
# both become TBD_ sentinels rather than a copied value.
#
# WHY NOT JUST COPY: copying a reference file without re-threading mints the
# WRONG goatnet's identity — URI SANs and storage anchors are freeze-critical
# (Class A, docs/design/instance-variability-model.md §1). Two real environments
# differ in over a hundred keys, so
# "copy and edit what looks wrong" misses most of them silently.

# key suffix -> how to fill it. Anything not listed becomes TBD_ if its value
# looks env-specific (see _looks_env_specific).
_DERIVE_SUFFIX = ("_site", "_site_id")

# Keys ending _site that name ANOTHER site of the goatnet (its founder, its hub),
# not the site being scaffolded. The derive rule must not rewrite them to the new
# site: a joiner that names itself as its founder joins nothing. A site scaffolded
# from a site of its own goatnet has the same founder and hub, so the reference's
# value is kept, with a comment that says where it came from.
_GOATNET_SITE_KEYS = ("join_founder_site", "goatnet_hub_site")

# Keys whose value is one of the reference's machines: its mesh addresses and its
# Zenoh router's identity. A new site's machines have their own.
_REFERENCE_MACHINE_KEY = re.compile(r"^(mesh_ip(_[a-z0-9]+)?|[a-z0-9_]*_zid)$")

# Keys that describe the reference site's hardware or its size: its disks, its
# Docker data mount, whether it has a second core machine, its tier ceiling. They
# are true of the reference's machines, not of the new site's. A scaffold from an
# example site keeps them: there they are the preset's, and the tutorial says
# which to check.
_HARDWARE_KEY = re.compile(
    r"^(luks_volumes_[a-z0-9_]+|require_docker_data_separate_mount|docker_engine_(data|containerd)_root"
    r"|intra_site_pair|site_deploy_tier_max)$")
_HARDWARE_NOTE = "set from this site's own hardware"

# The first lines of a file a generator writes. A scaffold does not copy one: its
# generator writes it for the new site (GBI-9). The marker is the word GENERATED;
# the generator is the script path or the backticked command after "by" or "via".
_GENERATED_MARK = re.compile(r"GENERATED\b")
_GENERATED_BY = re.compile(r"GENERATED\b.*?(?:by|via)[\s#]+(?:`([^`]+)`|(\S+\.py))", re.S)


def _generator_of(text):
    """The generator a reference file names in its header, or None for a hand-kept file."""
    head = "\n".join(text.split("\n")[:6])
    if not _GENERATED_MARK.search(head):
        return None
    m = _GENERATED_BY.search(head)
    return (m.group(1) or m.group(2)) if m else "the generator its header names"

# A literal public IPv4 in the reference names one of ITS hosts (a relay, an
# ingress) even though it names no environment, so a name check cannot see it.
# Another goatnet's relay IPs can survive this way in a scaffolded enrolment-name
# record. Every such literal becomes TBD_.
_PUBLIC_V4 = re.compile(r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?![\d.])")


def _names_reference_address(val):
    import ipaddress
    for ip in _PUBLIC_V4.findall(val or ""):
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_global and a not in ipaddress.ip_network("100.64.0.0/10"):
            return True
    return False


# A value carrying any of these is a secret or a pin. Never carried across.
# Goatnet names as a human writes them in prose. Derived stems miss these:
# the group dir is `nova_hosts`, but nobody writes "nova" in a comment.
def _declared_goatnet_names():
    """`goatnet_prose_names` in ops/goatnets/cross-env.yaml; none on an instance without it."""
    path = Path(__file__).resolve().parents[1] / "goatnets" / "cross-env.yaml"
    try:
        doc = yaml.safe_load(path.read_text()) or {}
    except OSError:
        return ()
    return tuple(doc.get("goatnet_prose_names") or ())


_KNOWN_GOATNETS = _declared_goatnet_names()

_NEVER_CARRY = (
    "_secret", "_password", "_api_key", "_access_key", "_secret_key",
    "_token", "_image", "_digest", "_passphrase",
)


# A secret's binding names the environment variable that holds it, never the
# value: `"{{ lookup('env', 'MEADOW_RELAY_SECRET') }}"`, or a bare variable name
# under a key ending in _envvar. From the example site, whose name the scaffold
# re-threads first, a binding under the new site's prefix (or built from
# site_id_upper) is a function of the site, so the scaffold keeps it. A real
# goatnet's group is not re-threaded: its bindings name its own variables, and a
# prefix check alone would keep ALPHA_TWO_ for a site alpha, so none is kept.
_ENV_LOOKUP = re.compile(r"""^"?\{\{\s*lookup\('env',\s*'([A-Z0-9_]+)'\)(?:\s*\|\s*default\('',\s*true\))?\s*\}\}"?$""")
_ENV_NAME = re.compile(r'^"?((?:[A-Z0-9_]|\{\{\s*[a-z_]+(?:\s*\|\s*upper)?\s*\}\})+)"?$')


def _env_binding(key, val, upper):
    """Is `val` a binding to an environment variable of this site's prefix?"""
    m = _ENV_LOOKUP.match(val)
    if m:
        return m.group(1).startswith(upper + "_")
    if key.endswith("_envvar"):
        m = _ENV_NAME.match(val)
        if m:
            name = m.group(1)
            return name.startswith(upper + "_") or name.startswith("{{ site_id_upper }}_")
    return False


def _names_other_goatnet(site, text):
    """Does this prose name a goatnet that is not this one?

    Comments ride across a copy untouched and then read as statements about the
    new site. A reference vars.yml can open with lines describing another site
    (wrong zone, wrong hardware, wrong runbook) because it was copied and the
    prose was never re-threaded.
    """
    low = text.lower()
    site_l = site.lower()
    for name in _KNOWN_GOATNETS:
        if name in site_l or site_l in name:
            continue
        if re.search(rf"\b{re.escape(name)}\b", low):
            return True
    return False


def _known_env_stems():
    """Every goatnet name the repo knows, so a scaffold can spot one anywhere.

    Checking only the reference env is not enough: a reference file can carry a
    comment about a THIRD environment ("no obs host at that site today"), which
    then rides into the new site's config looking like a statement about it.
    """
    stems = set()
    for d in GV.glob("*_hosts"):
        stem = d.name.replace("_hosts", "")
        stems.add(stem)
        stems.add(stem.replace("_", "-"))
    return {s for s in stems if len(s) > 2}


def _looks_env_specific(ref_env, site, val):
    """Does this literal name SOME environment rather than state a fact?"""
    if not isinstance(val, str) or not val.strip():
        return False
    low = val.lower()
    site_stem = site.replace("-", "_")
    for stem in _known_env_stems():
        if stem in (site, site_stem):
            continue
        if stem in low:
            return True
    return False


# A reference under group_vars/_examples/ is an example site for a synthetic
# goatnet (ops/scripts/example-site.py), not a goatnet of the operator's. Its
# name is re-threaded to the new site, which is a pure function of the site; its
# documentation addresses (RFC 5737) name the example's host and become TBD_.
EXAMPLES_DIR = "_examples/"
EXAMPLE_HEADER_END = "# -- end of the example's header --"
_DOC_V4 = re.compile(r"(?<![\d.])(?:192\.0\.2|198\.51\.100|203\.0\.113)\.\d{1,3}(?![\d.])")


def _example_name(ref):
    """The example goatnet's name when the reference is an example site, else None."""
    if not ref.startswith(EXAMPLES_DIR):
        return None
    return Path(ref).name.removesuffix("_hosts")


def _rethread(text, example, site):
    """`text` with the example goatnet's name replaced by the new site's."""
    us = site.replace("-", "_")
    text = text.replace(example.upper(), us.upper()).replace(example.capitalize(), site.capitalize())
    text = re.sub(rf"{re.escape(example)}(?=_)", us, text)
    return text.replace(example, site)


def _example_absent_block(ref, site):
    """The deviations a new goatnet copies from the example's absent-components.yaml."""
    path = GV / ref / "absent-components.yaml"
    if not path.is_file():
        return ""
    example = _example_name(ref)
    comps = (yaml.safe_load(path.read_text()) or {}).get("components") or {}
    out = []
    for cname, by_goatnet in comps.items():
        dev = (by_goatnet or {}).get(example) or {}
        out += [f"  {cname}:", "    deviations:", f"      {site}:", "        absent: true",
                f"        reason: {_rethread(str(dev.get('reason', '')), example, site)}"]
    return "\n".join(out)


def scaffold(group, site, ref_override=None, force=False):
    """--scaffold: write the owed config surface as reviewable TBD_-marked files.

    --scaffold-plan answers "what do I owe"; this answers "give me something to
    edit". It never invents an identity: a value that is a secret, an image pin,
    or that names the reference environment becomes a TBD_ sentinel, which the
    normal preflight run already fails closed on ("TBD sentinel still present").
    So a scaffolded surface cannot be deployed until a human has been through it.
    """
    manifest = GV / ".groupvars-parity.yaml"
    if not manifest.is_file():
        sys.exit(f"scaffold: no {manifest} — nothing defines 'complete'")
    spec = yaml.safe_load(manifest.read_text()) or {}
    ref, why = resolve_reference(spec, ref_override)
    if why:
        sys.exit(f"scaffold: {why}")
    excl = (spec.get("exclusions", {}) or {}).get(group, {}) or {}
    file_excl, group_class = split_exclusions(excl)

    example = _example_name(ref)
    dest = GV / group
    dest.mkdir(parents=True, exist_ok=True)
    upper = site.replace("-", "_").upper()

    written, skipped, generated, tbds = [], [], [], 0
    for src in sorted((GV / ref).glob("*.yml")):
        if src.name in file_excl or group_class:
            skipped.append(src.name)
            continue
        generator = _generator_of(src.read_text(errors="ignore"))
        if generator:
            generated.append((src.name, generator))
            continue
        out = dest / src.name
        if out.exists() and not force:
            skipped.append(src.name)
            continue
        lines, n, stale = [], 0, []
        parent = "VALUE"
        dropping = False
        source = src.read_text(errors="ignore")
        if example:
            if EXAMPLE_HEADER_END in source:
                source = source.split(EXAMPLE_HEADER_END + "\n", 1)[1]
            source = _rethread(source, example, site)
        for line in source.split("\n"):
            m = re.match(r"^([a-z0-9_]+):[ \t]*(.*)$", line)
            if dropping and not m and (line[:1] in (" ", "\t", "-") or not line.strip()):
                # The body of a hardware key replaced by its sentinel.
                if not line.strip():
                    dropping = False
                    lines.append(line)
                continue
            dropping = False
            if not m:
                if line.lstrip().startswith("#"):
                    if _names_other_goatnet(site, line):
                        stale.append(line.lstrip()[:88])
                    lines.append(line)
                    continue
                # A list item or an indented value is config too. Carrying these
                # across unchecked is how a new goatnet ends up using a sibling's
                # STUN servers: `stun_hosts:` matches above, its list items do not,
                # and they are copied verbatim.
                code = line.split(" #", 1)[0]
                item = re.match(r"^(\s*)-\s+(.*)$", code)
                nested = re.match(r"^(\s+)([A-Za-z0-9_]+):[ \t]*(.+)$", code)
                val = item.group(2) if item else (nested.group(3) if nested else "")
                if val and (_looks_env_specific(ref, site, val) or _names_reference_address(val)
                            or (example and _DOC_V4.search(val))):
                    if item:
                        lines.append(f"{item.group(1)}- TBD_{parent.upper()}   # was: {val.strip()[:48]}")
                    else:
                        lines.append(f"{nested.group(1)}{nested.group(2)}: TBD_{parent.upper()}_{nested.group(2).upper()}   # was: {val.strip()[:48]}")
                    n += 1
                else:
                    lines.append(line)
                continue
            parent = m.group(1)
            key, val = m.group(1), m.group(2).strip()
            if not example and _HARDWARE_KEY.match(key):
                lines.append(f"{key}: TBD_{key.upper()}   # {_HARDWARE_NOTE}; was: {val[:40]}")
                dropping = True
                n += 1
            elif not example and _REFERENCE_MACHINE_KEY.match(key) and val and not val.startswith("#"):
                lines.append(f"{key}: TBD_{key.upper()}   # a machine of {ref}; was: {val[:40]}")
                n += 1
            elif key in _GOATNET_SITE_KEYS and not example:
                lines.append(f"{key}: {val}   # the goatnet's founder, as {ref} names it")
            elif any(key.endswith(x) for x in _DERIVE_SUFFIX):
                lines.append(f"{key}: {site}")
            elif example and any(x in key for x in _NEVER_CARRY) and _env_binding(key, val, upper):
                lines.append(line)
            elif any(x in key for x in _NEVER_CARRY) and val and not val.startswith("#"):
                lines.append(f"{key}: TBD_{key.upper()}")
                n += 1
            elif (_looks_env_specific(ref, site, val) or _names_reference_address(val)
                  or (example and _DOC_V4.search(val.split(" #", 1)[0]))):
                lines.append(f"{key}: TBD_{key.upper()}   # was: {val[:48]}")
                n += 1
            else:
                lines.append(line)
        hdr = (
            f"# SCAFFOLDED from group_vars/{ref}/{src.name} for {group}.\n"
            f"# Every TBD_ below is a decision this scaffold refused to guess: a secret,\n"
            f"# an image pin, or a value that named {ref} rather than stating a fact.\n"
            f"# `standup-config-preflight.py {group}` fails closed while any remain.\n"
            f"# Env-var prefix for this site is {upper}_.\n"
        )
        if example:
            hdr += (f"# The reference is the example site for the synthetic goatnet {example}:\n"
                    f"# its name is re-threaded to {site}, and comments that say \"goatlite\"\n"
                    f"# describe the preset its values come from.\n"
                    f"# A secret keeps its binding to a variable of this site's prefix;\n"
                    f"# `goatbuilder secrets init` writes the variable.\n")
        if stale:
            hdr += (
                f"#\n# {len(stale)} comment line(s) below name another goatnet and were\n"
                f"# carried across verbatim. Re-thread or delete them — prose that names\n"
                f"# the wrong environment reads as a statement about this one:\n"
                + "".join(f"#   {t}\n" for t in stale[:6])
                + ("#   ...\n" if len(stale) > 6 else "")
            )
        out.write_text(hdr + "\n".join(lines))
        written.append((src.name, n, len(stale)))
        tbds += n

    print(f"scaffold: {group}  (from reference: {ref}, site id: {site})")
    for f, n, st in written:
        bits = []
        if n: bits.append(f"{n} TBD_")
        if st: bits.append(f"{st} stale comment(s)")
        print(f"  wrote     {f}" + (f"   [{', '.join(bits)}]" if bits else ""))
    for f in skipped:
        print(f"  skipped   {f}   (already present, or excluded/by-class)")
    for f, gen in generated:
        print(f"  skipped   {f}   (generated: run {gen} once the site's inputs are filled)")
    print()
    stale_total = sum(st for _, _, st in written)
    print(f"  {len(written)} written · {len(skipped)} skipped · {tbds} TBD_ sentinels"
          + (f" · {stale_total} stale comment line(s) flagged" if stale_total else ""))
    print()
    block = _example_absent_block(ref, site) if example else ""
    if block:
        print(f"  Pins: a one-core-host site runs none of the components below. Add this")
        print(f"  absent block for {site} under each one's `deviations:` in")
        print(f"  ops/pins/fleet-pins.yaml, then run python3 ops/pins/generate-pins.py:")
        print(block)
        print()
    print("  NOTHING HERE IS DEPLOYABLE YET, by design. Each TBD_ is a decision the")
    print("  scaffold refused to guess. Work through them, then run:")
    print(f"    ops/scripts/standup-config-preflight.py {group}")
    print("  which fails closed on any TBD_ that remains.")
    return 1 if tbds else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("group", help="mgmt host group, e.g. zagros_prod_hosts")
    ap.add_argument("--obs", help="obs host group, e.g. zagros_prod_obs_hosts")
    ap.add_argument("--scaffold", metavar="SITE_ID",
                    help="write the owed config surface, TBD_-marking every value "
                         "that is a secret, a pin, or names the reference env")
    ap.add_argument("--scaffold-from", metavar="GROUP",
                    help="reference group for --scaffold and --scaffold-plan "
                         "(default: the parity manifest's `reference`)")
    ap.add_argument("--before-enrolment", action="store_true",
                    help="the node has not enrolled yet: a mesh-address "
                         "placeholder (TBD_..MESH_IP..) is a warning, not a "
                         "failure (join-node phases 3 and 7)")
    ap.add_argument("--class", dest="machine_class", metavar="NAME",
                    help="the machine class of the site's node (join-node "
                         "--class phone): check the site against "
                         "group_vars/class_<NAME>.yml and judge it with the "
                         "class's declarations under its own")
    ap.add_argument("--force", action="store_true",
                    help="overwrite files that already exist")
    ap.add_argument("--scaffold-plan", action="store_true",
                    help="list the config files this env still owes relative to "
                         "the reference env, then exit; works before "
                         "group_vars/<group>/ exists")
    args = ap.parse_args()

    if args.scaffold:
        sys.exit(scaffold(args.group, args.scaffold, args.scaffold_from, args.force))
    if args.scaffold_plan:
        sys.exit(scaffold_plan(args.group, args.scaffold_from))

    v, raw = load_group(args.group)

    # [H5] the machine class's declarations stand under the site's own
    if args.machine_class:
        v = apply_machine_class(args.machine_class, args.group, v)

    # [30/32] the config surface is a FILE SET, not one vars.yml
    check_file_inventory(args.group)

    # [Spock discovery] management-stack groups are children of mgmt_hosts
    check_mgmt_hosts_membership(args.group, v)

    # [first host] the stand-up's first-host plays match mgmt-<site_id>-01*
    check_first_host_name(args.group, v)

    # [ADR 1183] the two rescue classes are declared, or their absence is
    check_rescue_nodes(v, args.group)

    # [P2] no value names another goatnet's domain (list items included) unless
    # the line says `# cross-goatnet: <reason>`. Same check CI runs over every
    # group; running it here fails the standup before a deploy, not after.
    fg = REPO / "ops" / "ci" / "check-no-foreign-goatnet-config.py"
    if fg.is_file():
        import importlib.util
        spec = importlib.util.spec_from_file_location("foreign_goatnet", fg)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for path, n, group, mine, other, code in mod.scan(GV):
            if group == args.group or (args.obs and group == args.obs):
                fail(f"{path}:{n} names {other}, another goatnet's domain "
                     f"(this goatnet is {mine}): {code[:80]}")
        # [P2b] the same, for relay ADDRESSES: a bare IP names no domain, so the
        # check above cannot see a sibling's relays answering this goatnet's enrolment name.
        if hasattr(mod, "scan_relay_ips"):
            mine_dirs = {args.group} | ({args.obs} if args.obs else set())
            for path, n, where, mine, other, what in mod.scan_relay_ips(REPO):
                if where in mine_dirs:
                    fail(f"{path}{':' + str(n) if n else ''}: {what} (this goatnet is {mine}; "
                         f"use its own relays from ops/relay/health/relays*.conf)")

    # [P1] TBD_ sentinels — the runbook's own first-boot gate, surfaced early.
    check_tbd_sentinels(raw, args.before_enrolment or founder_before_enrolment(v))

    # [22] cleartext signal: peers register but stay Signal-disconnected.
    if str(v.get("signal_proto", "http")).lower() != "https":
        fail("signal_proto is not 'https' — peers dial cleartext h2c and the "
             "TLS-scoped signal router never matches (row 22)")

    # [21] empty netbird OIDC auth fields render clean, fail at first login.
    for key in ("auth_issuer", "auth_audience", "auth_oidc_config_endpoint"):
        val = str(v.get(key, "") or "")
        if not val.strip():
            fail(f"{key} empty/undefined — management.json renders with empty "
                 "auth fields and rejects every dashboard token (row 21)")
    issuer = str(v.get("auth_issuer", "") or "")
    if issuer and not issuer.endswith("/"):
        fail("auth_issuer lacks the trailing slash the netbird OIDC validator "
             "requires (zagros_hosts vars.yml comment block)")

    # [20] Ory secret env mappings present (spot the family, not every key).
    ory_keys = [k for k in v if re.match(r"(kratos|hydra|ory)_", k)]
    if not ory_keys:
        fail("no kratos_/hydra_/ory_* keys — Ory secret env mappings missing "
             "from this goatnet's group_vars (row 20)")

    # [25] pin/flag coupling: zenoh-pqc-fips image REQUIRES fips_variant true,
    # else every storage dies behind a healthy container.
    zimg = ""
    for k, val in v.items():
        if re.search(r"zenoh.*image$", k) and isinstance(val, str):
            zimg = val
            break
    fips_flag = bool(v.get("goat_zenoh_fips_variant", False))
    if "pqc-fips" in zimg and not fips_flag:
        fail("zenoh image pin is the pqc-fips variant but "
             "goat_zenoh_fips_variant is not true — storages fail to "
             "spawn while the container reports healthy (row 25, F-260 class)")
    if fips_flag and zimg and "fips" not in zimg:
        fail("goat_zenoh_fips_variant true but the pinned zenoh image is "
             "not a fips variant — the paired pin moved without its partner")

    # [assay probe] fabric read and ACL assertions for the probe identity.
    check_assay_probe_blocks(v, raw)

    # [ACL taxonomy] phase 1's ACL gate refuses a site with no stanza.
    check_acl_taxonomy_stanza(v)

    # [pair] intra_site_pair needs its standby declared before the pair play.
    check_intra_site_pair(args.group, v, args.before_enrolment or founder_before_enrolment(v))

    # [compose pins] nothing the management compose file requires is absent.
    compose = REPO / "ops/compose/mgmt-host/docker-compose.yml"
    pins = _pin_tables() if compose.is_file() else None
    if pins is not None:
        check_compose_required_present(args.group, pins, compose.read_text())
        # [audit cutover] the audit subscriber's pin and the site's cutover agree.
        check_audit_subscriber_cutover(args.group, v, pins)

    # [54-class] six Class-A cert-identity strings (CI also gates these once
    # portal_image renders; assert here so it fails BEFORE generate-pins).
    # F-394 — decide "does the portal render here?" from the PARSED keys, not
    # from a substring of the concatenated raw file text. `raw` includes
    # comments, and generate-pins.py writes the words "portal_image" into the
    # prose explaining why a group has NO portal:
    #
    #   # implying a service that isn't there, rendering portal_image into
    #
    # so a joiner that correctly declares the portal absent would be told its
    # cert identity is undefined — three FAILs describing the opposite of the
    # truth.
    # Same signal set as ops/ci/check-portal-cert-identity-override.sh, and the
    # Keeping the two in step is the point — the preflight exists to fail before
    # CI does, never to disagree with it.
    portal_renders_here = _portal_renders(v, args.group)
    # A named LAN site is a standalone LAN instance that keeps the legacy identity; same
    # allowlist as ops/ci/check-portal-cert-identity-override.sh.
    nova_lan = args.group == "nova_lan_hosts"
    for key in ("portal_cert_sign_uri_prefix", "portal_cert_sign_cn_suffix",
                "portal_cert_sign_dns_suffix"):
        if portal_renders_here and not nova_lan and key not in v:
            fail(f"{key} undefined while portal renders into this env — certs "
                 "would mint with the nova identity (turnkey doc Class-A)")

    # [19] capability flags that need their substrate.
    if bool(v.get("snitch_enabled", False)):
        col = str(v.get("snitch_collector_url", "") or "")
        if (not col.strip()) or col.startswith("TBD_"):
            fail("snitch_enabled true but snitch_collector_url empty/TBD — "
                 "probe-key extract fails on fresh hosts (row 19)")

    # [27] obs leg: per-Orin facts must exist in the OBS group too, because
    # site-bootstrap's F-093 assert never runs there.
    if args.obs:
        ov, _oraw = load_group(args.obs)
        if "luks_volumes_mgmt_host" not in ov:
            fail(f"{args.obs}: luks_volumes_mgmt_host undefined — "
                 "mgmt-host-luks.yml aborts (row 27)")
        if "docker_engine_data_root" not in ov:
            fail(f"{args.obs}: docker_engine_data_root undefined — daemon.json "
                 "renders with no data-root and Docker writes to unencrypted "
                 "eMMC while the LUKS volume sits empty (row 27, silent)")

    check_portal_release_sets(args.group, v)
    check_capability_toggles(args.group)

    print(f"standup-config-preflight: {args.group}"
          + (f" + {args.obs}" if args.obs else ""))
    for w in WARNS:
        print(f"  WARN: {w}")
    if FAILS:
        for f_ in FAILS:
            print(f"  FAIL: {f_}")
        if CLASS_FAILS:
            print(f"GB-301: {args.group} does not hold what the machine class "
                  f"{args.machine_class} declares: {len(CLASS_FAILS)} [class "
                  f"{args.machine_class}] line(s) above")
        print(f"{len(FAILS)} check(s) failed — fix group_vars before the "
              "first play; each failure above cost a live retry on 2026-08-04.")
        return 1
    print("  OK: all standup-config checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
