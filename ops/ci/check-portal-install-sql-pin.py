#!/usr/bin/env python3
"""The pinned portal image and the store role's portal_store_install_sql agree.

roles/goat-zenoh-portal-store installs the registry schema from the portal
image (`install-sql`, tasks/schema-install.yml) only when
portal_store_install_sql is true; with it false the portal migrates its own
database, which is what an image without `install-sql` does. An image built
before the installer path (ADR 1288) has no `install-sql`, so the default has
to follow the pin:

  - the portal row's pinned digest (ops/pins/fleet-pins.yaml, var portal_image)
    is in INSTALL_SQL below, which records for each digest whether its image
    has `install-sql` (read from the image: `goat-zenoh-portal install-sql
    --schema-version` prints a version, or the image prints its usage);
  - the role's default (defaults/main.yml) equals that digest's entry.

  - that image's install-sql takes --schema (SCHEMA below, read from the
    image: `install-sql -h` lists -schema). A new goatnet is born on goat_admin
    (ADR 1296: goatlite-render writes admin_stores_shared_database: true), where
    the registry installs into schema portal_registry, and the store role
    refuses an image without --schema (tasks/schema-install.yml), so a pin
    older than that image fails every fresh goatnet at standup phase 12.
So moving the pin fails here until the new digest is recorded, and the
default changes only with the pin. Offline: reads two files.

    check-portal-install-sql-pin.py [--self-test]
"""
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
PINS = "ops/pins/fleet-pins.yaml"
DEFAULTS = "ops/ansible/roles/goat-zenoh-portal-store/defaults/main.yml"
VAR = "portal_image"

# Each portal image digest the fleet row has pinned since the installer path,
# and whether that image has `install-sql`.
INSTALL_SQL = {
    "sha256:6cf2252dc27403da513907f2e97c2af5e20d2aaa9b2c57adbae1ea6b18e586b5": False,
    "sha256:48e871d5e0491d974279587f7b27fe4cc1d8727dc11a2aff7cd607010cef1367": True,
    "sha256:1360bfa70d4a43b9ffaad2d907b50ff2800fb3927cfdf435890e085e1c303c88": True,
    "sha256:a3e0d0c6932a8e3696da865ee8ed394f76f140ae1cd76fe82d23dc88ad6afb62": True,
}
# The digests of INSTALL_SQL whose install-sql takes --schema: install into a
# schema of a shared database. sha256:48e871d5... (built from ca953761) answers
# "flag provided but not defined: -schema"; sha256:1360bfa7... (built from
# bc991254, registry schema version 27) and sha256:a3e0d0c6... (built from
# 152d96db, registry schema version 31) install into "portal_registry".
SCHEMA = {
    "sha256:1360bfa70d4a43b9ffaad2d907b50ff2800fb3927cfdf435890e085e1c303c88",
    "sha256:a3e0d0c6932a8e3696da865ee8ed394f76f140ae1cd76fe82d23dc88ad6afb62",
}


def pinned_digest(pins: dict) -> str:
    rows = [r for r in (pins.get("components") or {}).values() if isinstance(r, dict) and r.get("var") == VAR]
    if len(rows) != 1:
        raise ValueError(f"{PINS}: {len(rows)} rows pin {VAR}; want one")
    m = re.search(r"@(sha256:[0-9a-f]{64})$", str(rows[0].get("fleet") or ""))
    if not m:
        raise ValueError(f"{PINS}: the {VAR} row's fleet value is not an image by digest")
    return m.group(1)


def problems(pins: dict, defaults: dict, table: dict, schema: set = frozenset()) -> list:
    digest = pinned_digest(pins)
    if digest not in table:
        return [f"{PINS} pins {VAR} at {digest}, which ops/ci/check-portal-install-sql-pin.py does not "
                "record: run `goat-zenoh-portal install-sql --schema-version` in that image, add the digest "
                "to INSTALL_SQL with whether it has install-sql, and set portal_store_install_sql in "
                f"{DEFAULTS} to match, in the same change"]
    want = table[digest]
    got = defaults.get("portal_store_install_sql")
    if got is not want:
        return [f"{DEFAULTS} sets portal_store_install_sql: {str(got).lower()}, and the pinned portal "
                f"image ({digest}) {'has' if want else 'has no'} install-sql: set it to "
                f"{str(want).lower()}, or move the pin with it"]
    if digest not in schema:
        return [f"{PINS} pins {VAR} at {digest}, whose install-sql takes no --schema: a new goatnet is born "
                "on goat_admin (ADR 1296), where goat-zenoh-portal-store installs the registry into schema "
                "portal_registry and refuses this image, so every fresh goatnet fails standup phase 12. Pin "
                "an image whose `install-sql -h` lists -schema and add its digest to SCHEMA"]
    return []


def self_test() -> int:
    old = "sha256:" + "a" * 64
    new = "sha256:" + "b" * 64
    newer = "sha256:" + "d" * 64
    table = {old: False, new: True, newer: True}
    schema = {newer}

    def pins(d):
        return {"components": {"goat-zenoh-portal": {"var": VAR, "fleet": f"ghcr.io/{{{{ ghcr_org }}}}/p@{d}"},
                               "other": {"var": "other_image", "fleet": "x@" + new}}}

    cases = [
        ("the old image with the default off", pins(old), {"portal_store_install_sql": False}, "takes no --schema"),
        ("the default turned on without the pin", pins(old), {"portal_store_install_sql": True}, "has no install-sql"),
        ("the pin moved to an unrecorded digest", pins("sha256:" + "c" * 64), {"portal_store_install_sql": False},
         "does not record"),
        ("the pin moved with the default, to an image without --schema", pins(new), {"portal_store_install_sql": True},
         "takes no --schema"),
        ("the pin moved without the default", pins(new), {"portal_store_install_sql": False}, "has install-sql"),
        ("the pin at an image with --schema, the default on", pins(newer), {"portal_store_install_sql": True}, None),
        ("no default at all", pins(old), {}, "sets portal_store_install_sql: none"),
    ]
    bad = 0
    for name, p, d, want in cases:
        got = problems(p, d, table, schema)
        ok = (not got) if want is None else (len(got) == 1 and want in got[0])
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {got}"))
    try:
        problems({"components": {}}, {}, table, schema)
        print("FAIL no portal row is refused: no error")
        bad += 1
    except ValueError:
        print("ok   no portal row is refused")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    pins = yaml.safe_load((REPO / PINS).read_text())
    defaults = yaml.safe_load((REPO / DEFAULTS).read_text())
    try:
        found = problems(pins, defaults, INSTALL_SQL, SCHEMA)
    except ValueError as e:
        found = [str(e)]
    for p in found:
        print(f"check-portal-install-sql-pin: {p}")
    if found:
        return 1
    print("check-portal-install-sql-pin: PASS, the pinned portal image and portal_store_install_sql agree, and its install-sql takes --schema")
    return 0


if __name__ == "__main__":
    sys.exit(main())
