#!/usr/bin/env python3
"""signal-federation-proven — checkpoint 3's signal federation evidence for a
joiner site (acceptance row fed-signal-federation-proven, tutorial 2).

    ops/validation/signal-federation-proven.py <joiner-site> [--repo DIR]

Reads the joiner's group_vars as ops/scripts/signal-federation-check.py does:
  - federation on (federation_peers_for_a set): runs
    ops/ansible/signal-federation-verify.yml for the joiner and the founder it
    joins (join_founder_site); prints "signal-federation: PASS" and exits 0
    only when the play passes, else exits 1;
  - off (signal_federation_absent_reason set, federation_peers_for_a not): prints the reason verbatim and
    exits 0 without "PASS"; the acceptance runner reads that row as SKIP before
    it runs this (declared_off_by);
  - neither declared: exits 1, naming both keys.
Exit 2 = usage or no group_vars for the site.
"""
import argparse
import importlib.util
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def side_class(repo):
    path = repo / "ops/scripts/signal-federation-check.py"
    spec = importlib.util.spec_from_file_location("signal_federation_check", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.Side


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("site")
    ap.add_argument("--repo", default=str(ROOT))
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    side = side_class(repo)(a.site, repo / "ops/ansible/group_vars")
    if side.missing:
        print(f"signal-federation: no group_vars for {a.site} ({side.path})")
        return 2
    # On wins over a reason, as in signal-federation-check.py.
    reason = str(side.get("signal_federation_absent_reason")).strip()
    if reason and not side.on:
        print(f"signal-federation: declared off at {a.site}: {reason}")
        return 0
    if not side.on:
        print(f"signal-federation: FAIL {side.path} declares neither federation_peers_for_a (federation on) "
              f"nor signal_federation_absent_reason (off, with the reason)")
        return 1
    founder = str(side.get("join_founder_site")).strip()
    if not founder:
        print(f"signal-federation: FAIL {side.path} turns federation on and names no join_founder_site")
        return 1
    ansible = repo / "ops/ansible"
    inv = ["-i", "inventory/mgmt-hosts.ini"]
    if (ansible / "inventory/mgmt-hosts-mesh.ini").is_file():
        inv += ["-i", "inventory/mgmt-hosts-mesh.ini"]
    cmd = [str(repo / "ops/scripts/ansible-preflight.sh"), *inv, "signal-federation-verify.yml",
           "-e", f"federation_site={a.site}", "-e", f"federation_peer_site={founder}"]
    p = subprocess.run(cmd, cwd=ansible, capture_output=True, text=True)
    sys.stdout.write("\n".join((p.stdout + p.stderr).strip().splitlines()[-12:]) + "\n")
    if p.returncode != 0:
        print(f"signal-federation: FAIL signal-federation-verify.yml exited {p.returncode}")
        return 1
    print("signal-federation: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
