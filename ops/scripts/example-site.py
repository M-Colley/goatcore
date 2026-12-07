#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Write the example site a new goatnet starts from: group_vars/_examples/zagros_hosts.

A goatnet with no goatnet of its own to copy starts a site with

    ops/scripts/standup-config-preflight.py <site>_hosts --scaffold <site> \\
        --scaffold-from _examples/zagros_hosts

The example is one core host on a LAN for the synthetic goatnet zagros
(documentation address 192.0.2.10). Its files are written from the goatlite
preset at this tree (ops/scripts/goatlite-render.py), so the example is never
older than the release it ships in: tests/test_example_site.py runs this script
with --check.

  *.yml                          the site's group_vars (vars, spire, minio,
                                 audit-subscriber, grant-keyd); a scaffold copies
                                 these and re-threads the name zagros
  absent-components.yaml         the components a one-core-host site declares
                                 absent under `deviations:` in
                                 ops/pins/fleet-pins.yaml
  netbird-acl.example.yaml       the goatnet's ACL rules and the assertions the
                                 assay checks (ops/warrant/rule-intents/netbird-acl.yaml)
  netbird-acl-taxonomy.example.yaml  its ACL groups (ops/ansible/netbird_acl_taxonomy.yml)
  site-files/*.example           the site's entries in the files outside group_vars
                                 (inventory, doors, LAN zone, certificate
                                 manifest, cross-env, runners), each headed with
                                 the file it goes into; joiner-certs.yaml.example
                                 is a second site's certificate manifest, which
                                 keeps the founder's CA (tutorial 2)

None of these is read by a play: `_examples` is no inventory group.

Usage: example-site.py [--check]
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import sys
import tempfile

import yaml

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "ops/ansible/group_vars/_examples/zagros_hosts"
NAME, HOST = "zagros", "192.0.2.10"
# The second site of zagros's goatnet that tutorial 2 adds: its cert manifest only.
JOINER = "zagros-b"
# The example's CA id. The preset dates a new CA id by the day it renders and
# reads a minted CA's id back from ops/enrollment/public-keys, so the example
# names its own: the committed files are the same on any day and in any checkout.
CA_ID = "dev-zagros-ca-ecdsa-2026-12-05"
# standup-config-preflight.py --scaffold drops the header up to this line.
HEADER_END = "# -- end of the example's header --"

HEADER = """\
# Example site: one core host on a LAN for the synthetic goatnet zagros, written
# by ops/scripts/example-site.py from the goatlite preset at this release. Start a
# site from it with
#   ops/scripts/standup-config-preflight.py <site>_hosts --scaffold <site> --scaffold-from _examples/zagros_hosts
# which re-threads the name zagros and marks every decision TBD_. Comments below
# that say "goatlite" describe the preset these values come from.
# -- end of the example's header --
"""


def load_render():
    spec = importlib.util.spec_from_file_location("goatlite_render", REPO / "ops/scripts/goatlite-render.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def facts(render) -> dict:
    with tempfile.TemporaryDirectory() as d:
        pub = Path(d) / "admin.pub"
        pub.write_text("an example: load_config only checks that the file exists\n")
        cfg = Path(d) / "goatlite.yaml"
        cfg.write_text(yaml.safe_dump({"schema": "goatbuilder/v1", "preset": "lite", "lite": {
            "name": NAME, "host": HOST, "ssh_user": "ubuntu", "admin": "admin@example.org",
            "ssh_pubkey": str(pub)}}))
        return {**render.facts(render.load_config(cfg, NAME)), "ca_id": CA_ID}


def joiner_manifest(render, founder: dict) -> str:
    """The cert manifest of JOINER, a second site of zagros's goatnet (tutorial 2): the
    founder's, with the site's own name in its site_id, out_dir, names and URI SANs, in
    the founder's zone, and the founder's CA block unchanged, since a joining site's
    leaves are signed by its founder's CA (mint-site-certs.sh, GB-588)."""
    own_text = render.manifest_yaml({**founder, "name": JOINER, "upper": JOINER.replace("-", "_").upper()})
    ca_lines = ("  root_cert:", "  root_key:", "  ca_id:")
    theirs = {ln.split(":", 1)[0]: ln for ln in render.manifest_yaml(founder).splitlines() if ln.startswith(ca_lines)}
    body = own_text[own_text.index("site_id:"):]
    body = "\n".join(theirs.get(ln.split(":", 1)[0], ln) if ln.startswith(ca_lines) else ln for ln in body.splitlines())
    return (f"# Goes into ops/enrollment/manifests/<joiner-site>-certs.yaml: the whole file, the leaf\n"
            f"# certificates of a site that joins the goatnet (tutorial 2). Re-thread the name\n"
            f"# {JOINER} for the joiner and {NAME} for the founder. The ca block\n"
            f"# is the founder's, copied unchanged from ops/enrollment/manifests/<founder-site>-certs.yaml:\n"
            f"# the joiner's leaves are signed by the founder's CA, and mint-site-certs.sh refuses\n"
            f"# a joiner's manifest that names another (GB-588). Phase 4 mints the leaves only.\n\n"
            + body.rstrip("\n") + "\n")


def own(text: str) -> str:
    """The render's text with its generated-file line replaced by the example's header."""
    lines = [ln for ln in text.splitlines() if not ln.startswith("# generated by ops/scripts/goatlite-render.py")]
    return HEADER + "\n".join(lines).rstrip("\n") + "\n"


def absent_components(render) -> str:
    out = ["# The components a one-core-host site does not run: each is declared absent",
           "# for the goatnet under its `deviations:` in ops/pins/fleet-pins.yaml. A",
           "# scaffold from this example prints the block for the new goatnet.",
           "components:"]
    for cname, dev in render.lite_deviations("").items():
        if dev[0] != "absent":
            continue
        why = ("its fleet row is null and this goatnet runs no image of its own for it"
               if dev[1] == "null" else
               "not run on one core host started from this example (LITE_ABSENT in "
               "ops/scripts/goatlite-render.py says why)")
        out += [f"  {cname}:", f"    {NAME}:", "      absent: true", f"      reason: {why}"]
    return "\n".join(out) + "\n"


def files(render) -> dict:
    f = facts(render)
    acl = ("# The goatnet's ACL rules (under netbird_acl_matrix:) and the assertions the\n"
           "# assay's goat-acl-declaration-holds row checks (under netbird_acl_tests:), as\n"
           "# they go into ops/warrant/rule-intents/netbird-acl.yaml.\n"
           "netbird_acl_matrix:\n" + render.acl_intents_block(f).rstrip("\n") + "\n"
           "netbird_acl_tests:\n" + render.acl_tests_block(f).rstrip("\n") + "\n")
    taxonomy = ("# The goatnet's ACL groups, as they go into ops/ansible/netbird_acl_taxonomy.yml:\n"
                "# the goatnet's stanza under netbird_acl_taxonomy:, that file's first key.\n"
                "netbird_acl_taxonomy:\n" + render.acl_taxonomy_block(f).rstrip("\n") + "\n")
    def site_file(dest: str, how: str, text: str) -> str:
        lines = [ln for ln in text.splitlines()
                 if not ln.startswith("# generated by ops/scripts/goatlite-render.py")]
        return (f"# Goes into {dest}: {how}.\n"
                f"# Re-thread the name {NAME} and the documentation address {HOST} for your site.\n"
                + "\n".join(lines).rstrip("\n") + "\n")

    return {
        "site-files/mgmt-hosts.ini.example": site_file(
            "ops/ansible/inventory/mgmt-hosts.ini",
            "one line under its [mgmt_hosts:children] section, and the site's group",
            f"[mgmt_hosts:children]\n{f['group']}\n\n" + render.inventory_block(f)),
        "site-files/doors.yaml.example": site_file(
            "ops/ansible/inventory/doors.yaml", "the goatnet's entry under its top-level map",
            render.doors_block(f)),
        "site-files/lan.hosts.example": site_file(
            "ops/dns/<site>/<site>.lan.hosts", "the whole file, the LAN zone the site's CoreDNS serves",
            render.zone_hosts(f)),
        "site-files/certs.yaml.example": site_file(
            "ops/enrollment/manifests/<site>-certs.yaml", "the whole file, the leaf certificates phase 4 mints",
            render.manifest_yaml(f)),
        "site-files/joiner-certs.yaml.example": joiner_manifest(render, f),
        "site-files/cross-env.yaml.example": site_file(
            "ops/goatnets/cross-env.yaml", "the goatnet's entry under its top-level map", render.cross_env_block(f)),
        "site-files/goatnet-runners.yaml.example": site_file(
            "ops/validation/goatnet-runners.yaml", "the goatnet's entry under its top-level map",
            render.runners_block(f)),
        "vars.yml": own(render.vars_yml(f)),
        "spire.yml": own(render.spire_yml(f)),
        "fabric-health.yml": own(render.fabric_health_yml(f)),
        "minio.yml": own(render.minio_yml(f)),
        "audit-subscriber.yml": own(render.audit_subscriber_yml(f)),
        "grant-keyd.yml": own(render.grant_keyd_yml(f)),
        "absent-components.yaml": absent_components(render),
        "netbird-acl.example.yaml": acl,
        "netbird-acl-taxonomy.example.yaml": taxonomy,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="fail unless the committed example is current")
    args = ap.parse_args()
    want = files(load_render())
    stale = []
    for name, text in want.items():
        path = OUT / name
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    have = [str(p.relative_to(OUT)) for p in OUT.rglob("*") if p.is_file()] if OUT.is_dir() else []
    extra = sorted(name for name in have if name not in want)
    if args.check:
        if stale or extra:
            for name in stale:
                print(f"FAIL: {OUT.relative_to(REPO)}/{name} is not what this tree writes")
            for name in extra:
                print(f"FAIL: {OUT.relative_to(REPO)}/{name} is not written by this script")
            print("Regenerate with: python3 ops/scripts/example-site.py")
            return 1
        print(f"ok: {OUT.relative_to(REPO)} is current ({len(want)} files)")
        return 0
    for name in extra:
        (OUT / name).unlink()
    print(f"wrote {OUT.relative_to(REPO)} ({len(want)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
