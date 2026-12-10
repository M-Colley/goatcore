#!/usr/bin/env python3
"""Declare the identity console at one site of the VM harness's two-site goatnet.

    admin-console-declare.py <goatnet> <group> <site_id> [<founder site_id>]

Run from the root of a checkout, after the goatlite render. With a write class
open (founder.sh --write-classes), gate rows I3, I4 and I5 measure the console at
both sites, and a goatlite leaves it off: the render pins it absent in
ops/pins/lite-pins.yaml (LITE_ABSENT in ops/scripts/goatlite-render.py) and sets
id_admin_console_enabled: false. This writes, for the one site:

  - group_vars/<group>/zz-vm-console.yml, which sorts after the site's vars.yml:
    the console on, its sign-in proxy on, and every value the console's play
    (ops/ansible/id-admin-console-deploy.yml) asserts, each read from the
    deployer's environment by the name `goatbuilder secrets init` generates a
    value for (<SITE>_..., the site's site_id upper-cased with - as _):
      the proxy's OAuth2 client secret and cookie secret, which a LAN render
      binds to nothing; the console's store, postgres, the one the pinned image
      serves (roles/id-admin-console-store refuses an image of another store),
      with its database password and the Postgres superuser password that
      provisions its databases; and the enrollment watcher's NetBird token,
      which a joining site takes from its founder's NetBird
      (tasks/require-netbird-service-identity.yml), so its name carries the
      founder's site_id;
  - with <goatnet>, the goatlite's absent pin for the console removed from
    lite-pins.yaml (its `# BEGIN goatlite <goatnet> (pins: id-admin-console)`
    block), so `goatbuilder pins` renders the console's image for every member.

A second run writes the same file and finds no block to remove. Exit 1, writing
nothing, names what is wrong.
"""
import re
import sys
from pathlib import Path

REPO = Path.cwd()
LITE = REPO / "ops/pins/lite-pins.yaml"
GROUP_VARS = REPO / "ops/ansible/group_vars"


def env_name(site_id: str, suffix: str) -> str:
    return f"{site_id.upper().replace('-', '_')}_{suffix}"


def lookup(name: str) -> str:
    return f"\"{{{{ lookup('env', '{name}') }}}}\""


def console_vars(site_id: str, founder: str) -> str:
    return "\n".join([
        "# The identity console at this site (ops/e2e/vm/admin-console-declare.py).",
        "id_admin_console_enabled: true",
        "id_admin_console_oauth2_proxy_enabled: true",
        f"id_admin_console_oauth2_proxy_client_secret: {lookup(env_name(site_id, 'ID_ADMIN_CONSOLE_OAUTH2_PROXY_CLIENT_SECRET'))}",
        f"id_admin_console_oauth2_proxy_cookie_secret: {lookup(env_name(site_id, 'ID_ADMIN_CONSOLE_OAUTH2_PROXY_COOKIE_SECRET'))}",
        "id_admin_console_store: postgres",
        f"id_admin_console_db_password: {lookup(env_name(site_id, 'ID_CONSOLE_DB_PASS'))}",
        f"postgres_superuser_password: {lookup(env_name(site_id, 'PG_PASS'))}",
        f"id_admin_console_enroll_watch_nb_token: {lookup(env_name(founder, 'ENROLLWATCH_NB_TOKEN'))}",
        "",
    ])


def without_absent_pin(text: str, goatnet: str) -> str:
    begin = f"# BEGIN goatlite {goatnet} (pins: id-admin-console)"
    end = f"# END goatlite {goatnet} (pins: id-admin-console)"
    lines = text.split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.strip() == begin]
    if not starts:
        return text
    i = starts[0]
    j = next((k for k in range(i + 1, len(lines)) if lines[k].strip() == end), None)
    if j is None:
        raise SystemExit(f"admin-console-declare: {LITE} has '{begin}' and no '{end}'")
    return "\n".join(lines[:i] + lines[j + 1:])


def main(argv: list) -> int:
    if len(argv) not in (3, 4):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    goatnet, group, site_id = argv[:3]
    founder = argv[3] if len(argv) == 4 else site_id
    for v in (goatnet, site_id, founder):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", v):
            print(f"admin-console-declare: not a site name: {v!r}", file=sys.stderr)
            return 1
    gdir = GROUP_VARS / group
    if not gdir.is_dir():
        print(f"admin-console-declare: no group_vars directory {gdir}", file=sys.stderr)
        return 1
    if not LITE.is_file():
        print(f"admin-console-declare: no {LITE}", file=sys.stderr)
        return 1
    pins = without_absent_pin(LITE.read_text(encoding="utf-8"), goatnet)
    (gdir / "zz-vm-console.yml").write_text(console_vars(site_id, founder), encoding="utf-8")
    LITE.write_text(pins, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
