#!/usr/bin/env python3
"""Write a joining site's LAN zone file, as tutorial 2 has an operator write it.

Usage: joiner-lan-zone.py FOUNDER_ZONE SITE ZONE NODE_ADDR OUT

OUT is ops/dns/<site>/<zone>.hosts, the zone the site's lan-coredns serves. It
holds the founder's names as they are (FOUNDER_ZONE, if it exists), then every
name the site serves at the node's own address: mgmt-<site>-01.<zone>, the name
lan-coredns-deploy.yml's smoke test asks, and <service>.<site>.<zone> for each
service the goatlite render lists (ZONE_SERVICES), oauth2.<site>.<zone>, where
the site's own issuer serves sign-in, among them. A line of the founder's file
that names one of the site's own names is dropped, so a second run writes each
name once."""
import importlib.util
import sys
from pathlib import Path

RENDER = Path(__file__).resolve().parents[2] / "scripts/goatlite-render.py"


def zone_services():
    spec = importlib.util.spec_from_file_location("goatlite_render", RENDER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ZONE_SERVICES


def main(argv):
    if len(argv) != 5:
        sys.exit(__doc__.split("\n\n")[1])
    founder, site, zone, addr, out = argv
    node = f"mgmt-{site}-01"
    own = [f"{svc}.{site}.{zone}" for svc in zone_services()]
    mine = {node, f"{node}.{zone}", *own}
    kept = []
    src = Path(founder)
    if src.is_file():
        for line in src.read_text().splitlines():
            names = line.split("#")[0].split()[1:]
            if not mine.intersection(names):
                kept.append(line)
    lines = kept + ([""] if kept else []) + [f"# {site}'s own names, at its node's address", f"{addr}    {node} {node}.{zone}"]
    lines += [f"{addr}    {name}" for name in own]
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
