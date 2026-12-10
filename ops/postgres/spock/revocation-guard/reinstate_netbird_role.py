#!/usr/bin/env python3
"""Explicit root/privileged-SSH reinstatement of a NetBird user's role (rule X6).

A demotion caps the user's role at every site; only this step lifts the cap.
It writes no role: after it, the grant (`goat admin platform-admin grant`, the
dashboard, or the netbird-admin-reconcile timer) sets the role as usual.

--unblock also lifts a block (kind netbird.user, from a full revoke), so the
grant can unblock the user.

--set-owner repairs an account left with no owner (a transfer that crossed
the new owner's demotion at another site): it lifts the user's caps and makes
the user owner, and is refused while the account has an owner and for a
blocked user: for a blocked user run --unblock first and unblock the user in
NetBird, then --set-owner. Restart NetBird
management at this site afterwards, as goat-netbird-owner-promote.yml does.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", required=True, help="NetBird user id (users.id)")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--config", default="/etc/goat/reinstatement-netbird.json")
    parser.add_argument("--set-owner", action="store_true",
                        help="also make the user owner of an account that has none")
    parser.add_argument("--unblock", action="store_true",
                        help="also lift a block (kind netbird.user) on the user")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9@._:|-]{1,256}", args.user):
        parser.error("user must be a NetBird user id")
    for value, limit in ((args.actor, 256), (args.reason, 512)):
        if not value.strip() or len(value.encode()) > limit or "\n" in value or "\r" in value:
            parser.error("actor and reason must be bounded, nonempty single lines")
    config = json.loads(Path(args.config).read_text())
    container, database = config["postgres_container"], config["database"]
    for value in (container, database):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
            parser.error("invalid configured PostgreSQL container or database")
    # psql-search-path: only netbird — the configured database is NetBird's; its guard's functions use the database's own path
    command = ["docker", "exec", "-i", "-u", "postgres", container, "psql", "-X",
               "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1", "-tAXq",
               "--set=user=" + args.user, "--set=actor=" + args.actor, "--set=reason=" + args.reason]
    step = "goat_netbird_set_owner" if args.set_owner else "goat_reinstate_netbird_role"
    unblock = ("(SELECT count(*) FROM (SELECT goat_reinstate('netbird.user', :'user', :'actor' || ' reason=' || :'reason')"
               " WHERE goat_revoked('netbird.user', :'user')) x)") if args.unblock else "0"
    result = subprocess.run(command, input=f"""
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT {unblock} AS unblocked \\gset
SELECT {step}(:'user', :'actor' || ' reason=' || :'reason') AS reinstated \\gset
SELECT json_build_object('user', :'user', 'actor', :'actor', 'reinstated', :reinstated, 'unblocked', :unblocked,
  'owner', coalesce((SELECT role = 'owner' FROM public.users WHERE id = :'user'), false));
COMMIT;
""", text=True, capture_output=True, timeout=30)
    if result.returncode:
        errors = [line for line in result.stderr.splitlines() if "ERROR:" in line]
        raise SystemExit("refused: " + (errors[-1].split("ERROR:", 1)[1].strip() if errors
                                        else "inspect the privileged database audit/log"))
    receipt = json.loads(result.stdout.strip())
    if receipt.get("user") != args.user or receipt.get("actor") != args.actor:
        raise SystemExit("reinstatement receipt mismatch")
    print(json.dumps(receipt))
    if args.set_owner and not receipt.get("owner"):
        raise SystemExit("the user is not owner after the repair")
    if not receipt.get("reinstated") and not receipt.get("unblocked") and not args.set_owner:
        raise SystemExit("no standing role cap or block for this user here; nothing was reinstated")


if __name__ == "__main__":
    main()
