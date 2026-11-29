#!/usr/bin/env python3
"""nb-token-count.py <site> <group>: how many tokens the site's bootstrap service user
holds on the management API, as one number. LAB ONLY: the founder VM harness runs it
before and after a re-run of standup phase 11 (gate row J7: a re-run mints nothing).

It names the user and the address as phase 11 does (ops/scripts/standup-bootstrap-token.py)
and authenticates with the stored bootstrap token, which the declared secrets posture
puts in this process's environment (run it under `ops/secrets/posture.py exec --`).
It prints the count and nothing else: no token, no token name, no identifier."""
import importlib.util
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: nb-token-count.py <site> <group>")
    site, group = sys.argv[1:]
    spec = importlib.util.spec_from_file_location("ids", REPO / "ops/scripts/netbird-service-identities.py")
    ids = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ids)
    reg = ids.load_registry()
    key = next(k for k, v in reg["identities"].items() if v.get("bootstrap"))
    ident = reg["identities"][key]
    value = os.environ.get(ids.expand(ident["token_env"], site), "")
    if not value:
        sys.exit("nb-token-count: the bootstrap token is not in the environment (run under posture.py exec)")
    gvars = ids.load_group(group)
    user = ids.service_user_name(key, ident, site, gvars)
    nb = ids.NetBird(f"https://{gvars['public_mgmt_fqdn']}", value, site=site)
    found = nb.users().get(user)
    if found is None:
        sys.exit(f"nb-token-count: no service user {user}")
    held = nb.tokens(found["id"])
    if held is None:
        sys.exit("nb-token-count: the user's tokens could not be listed")
    print(len(held))


if __name__ == "__main__":
    main()
