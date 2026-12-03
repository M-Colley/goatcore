#!/usr/bin/env python3
"""spire-federation-effective-check.py: a joining site's SPIRE federation, judged
on the values Ansible resolves for its node (ADR 1164 D2; GB-482, GB-468).

join-node judges the joining site's group_vars when it makes the plan. Ansible
also applies host_vars, the node's inventory line and every parent group, so
phase 13 runs this check as a gate before the site's own spire-deploy.yml, on
`ansible-inventory --host <node>` (precedence resolved, nothing templated):

  GB-482  a spire_federates_with entry for any trust domain but the founder's
          (every entry when the founder's trust domain could not be read), or a
          list of federated edges, live or retired, that is not empty. A
          templated value is counted: it cannot be shown to be empty.
  GB-467  the founder's entry carries bundle_b64, or names no bootstrap_from:
          its bundle is read on the founder's own server.
  GB-468  a site's trust domain could not be read (--unread), and federation is
          switched on (spire_federation_enabled, as Ansible's bool reads it, or
          templated).

Run from ops/ansible, with the plan's inventories:

    spire-federation-effective-check.py SITE NODE [--founder-td TD] [--unread SITES]
        -i inventory/mgmt-hosts.ini [-i ...]

Read-only. Exit 0 = nothing beyond the founder's federation, 1 = refused (the
code leads each line), 2 = undecided: the node's values could not be read, so
the gate stops the run.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

EDGES = ("spire_trust_sync_federated_edges", "spire_trust_sync_federated_edges_retired")
# ansible-core's BOOLEANS_TRUE, as its bool filter reads a string.
TRUE = {"y", "yes", "on", "1", "true", "t", "1.0"}


def templated(v) -> bool:
    return isinstance(v, str) and ("{{" in v or "{%" in v)


def on(v) -> bool:
    """Not shown to be empty or off, as GB-482 counts a value."""
    if v is None or v is False:
        return False
    if isinstance(v, str):
        return bool(v.strip()) and v.strip().lower() != "false"
    if isinstance(v, (list, dict)):
        return bool(v)
    return True


def switched_on(v) -> bool:
    """spire_federation_enabled as Ansible's bool reads it; a template counts."""
    if v is True or (not isinstance(v, bool) and isinstance(v, (int, float)) and v == 1):
        return True
    return isinstance(v, str) and (v.strip().lower() in TRUE or templated(v))


def judge(hv: dict, founder_td: str | None, unread: list[str]) -> list[tuple[str, str]]:
    """(code, problem) for each setting the node carries beyond its founder."""
    out = []
    entries = hv.get("spire_federates_with")
    if isinstance(entries, list):
        for e in entries:
            td = e.get("trust_domain") if isinstance(e, dict) else None
            td = td.strip().removeprefix("spiffe://") if isinstance(td, str) else None
            if founder_td is None:
                out.append(("GB-482", f"a spire_federates_with entry for {td or 'no trust_domain'}, which cannot be shown "
                                      "to be the founder's: the founder's SPIRE trust domain cannot be read from its group_vars; "
                                      "set spire_trust_domain plainly in the founder's group_vars, or its site_id and site_dns_zone"))
            elif td != founder_td:
                out.append(("GB-482", f"a spire_federates_with entry for {td or 'no trust_domain'}"))
            else:
                # The founder's bundle is read on its own server (bootstrap_from),
                # never set from a bundle written in the vars.
                if "bundle_b64" in e:
                    out.append(("GB-467", f"the spire_federates_with entry for {td} carries bundle_b64; its bundle is "
                                          "read from bootstrap_from, the founder's own server"))
                if not (isinstance(e.get("bootstrap_from"), str) and e["bootstrap_from"].strip()):
                    out.append(("GB-467", f"the spire_federates_with entry for {td} names no bootstrap_from, the "
                                          "founder's SPIRE server host its bundle is read from"))
    elif on(entries):
        out.append(("GB-482", "spire_federates_with"))
    for k in EDGES:
        if on(hv.get(k)):
            out.append(("GB-482", k))
    if unread and switched_on(hv.get("spire_federation_enabled")):
        out.append(("GB-468", f"spire_federation_enabled is on, and the SPIRE trust domain of {' and '.join(unread)} cannot be "
                              "read from group_vars; set spire_trust_domain plainly in that site's group_vars, or its "
                              "site_id and site_dns_zone"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("site")
    ap.add_argument("node")
    ap.add_argument("--founder-td", default=None)
    ap.add_argument("--unread", default="", help="the sites whose trust domain cannot be read, comma-separated")
    ap.add_argument("-i", dest="inventories", action="append", required=True)
    ap.add_argument("--playbook-dir", default=".")
    a = ap.parse_args()
    head = f"{a.site}'s SPIRE federation, on {a.node}'s effective values (ADR 1164 D2)"
    argv = ["ansible-inventory", "--playbook-dir", a.playbook_dir, "--host", a.node]
    for i in a.inventories:
        argv += ["-i", i]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"GB-482: {head}: undecided, ansible-inventory could not run ({type(e).__name__}); nothing is deployed", file=sys.stderr)
        return 2
    try:
        hv = json.loads(r.stdout) if r.returncode == 0 else None
    except json.JSONDecodeError:
        hv = None
    if not isinstance(hv, dict):
        print(f"GB-482: {head}: undecided, ansible-inventory does not hold {a.node} in {', '.join(a.inventories)} "
              f"(exit {r.returncode}); nothing is deployed", file=sys.stderr)
        return 2
    td = a.founder_td.strip().removeprefix("spiffe://") if a.founder_td else None
    problems = judge(hv, td, [s for s in a.unread.split(",") if s])
    if problems:
        for code, p in problems:
            print(f"{code}: {head}: {p}. A joining site's own SPIRE server federates with its founder's and with "
                  "nothing else in this step; remove it from wherever Ansible reads it for the node (host_vars, the "
                  "inventory line, the site's group, a parent group or all)", file=sys.stderr)
        return 1
    print(f"{a.site}: {a.node} carries no SPIRE federation beyond its founder's")
    return 0


if __name__ == "__main__":
    sys.exit(main())
