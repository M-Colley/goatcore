#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The admin stores' replication-set lists match the tables each store declares.

For the portal registry and the id console's two stores, the tables in
spock-mesh-peering's list plus the tables declared local (design 3.2) must be
exactly the store's tables in Go (for the console's onboarding store, its
`Tables` with its `ReplicatedTables`), with no table in both; for the portal,
whose Go source classes its tables, the local list must also be its
LocalTables. A table added to a store without a decision here fails this check.
"""
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
DEFAULTS = REPO / "ops/ansible/roles/spock-mesh-peering/defaults/main.yml"
# store -> ([(Go file, variable naming its tables)], replication-set list). A
# store's name is its schema in goat_admin (ADR 1296 D1) and was its own
# database's name before; this check reads only source files, so the same names
# serve both layouts.
# The portal declares its classes itself: ReplicatedTables and LocalTables
# (schema version 5, slot_leaves from version 19), and TablesSince1, the
# carriage tables versions 3 and 4 added.
# LOCAL_SOURCES names a store's own local list, which must equal
# spock_mesh_admin_local_tables for it.
STORES = {
    "portal_registry": (
        [("ops/goat-zenoh-portal/internal/registry/registry.go", "ReplicatedTables"),
         ("ops/goat-zenoh-portal/internal/registry/registry.go", "LocalTables"),
         ("ops/goat-zenoh-portal/internal/registry/leaves.go", "TablesSince1")],
        "spock_mesh_portal_registry_tables"),
    "id_console_onboard": ([("ops/goat-id-console/internal/onboardstore/store.go", "Tables"),
                            ("ops/goat-id-console/internal/onboardstore/store.go", "ReplicatedTables"),
                            ("ops/goat-id-console/internal/onboardstore/local.go", "LocalTables")],
                           "spock_mesh_id_console_onboard_tables"),
    "id_console_orgs": ([("ops/goat-id-console/internal/orgstore/store.go", "Tables")],
                        "spock_mesh_id_console_orgs_tables"),
}

LOCAL_SOURCES = {
    "portal_registry": ("ops/goat-zenoh-portal/internal/registry/registry.go", "LocalTables"),
    "id_console_onboard": ("ops/goat-id-console/internal/onboardstore/local.go", "LocalTables"),
}


def go_tables(sources):
    out = []
    for path, var in sources:
        m = re.search(r"^var " + re.escape(var) + r" = \[\]string\{([^}]*)\}", (REPO / path).read_text(), re.M)
        if not m:
            raise SystemExit(f"check-admin-repset-tables: no `var {var}` list in {path}")
        out += re.findall(r'"([a-z0-9_]+)"', m.group(1))
    return out


def problems(defaults):
    out = []
    local = defaults.get("spock_mesh_admin_local_tables") or {}
    for store, (sources, var) in STORES.items():
        path = " + ".join(f"{p} {v}" for p, v in sources)
        declared, rep, loc = set(go_tables(sources)), list(defaults.get(var) or []), list(local.get(store) or [])
        for t in sorted(set(rep) & set(loc)):
            out.append(f"{store}: {t} is in {var} and in spock_mesh_admin_local_tables")
        for t in sorted(declared - set(rep) - set(loc)):
            out.append(f"{store}: {t} is in {path} and in neither {var} nor spock_mesh_admin_local_tables")
        for t in sorted((set(rep) | set(loc)) - declared):
            out.append(f"{store}: {t} is listed for replication or as local, and {path} does not declare it")
        if store in LOCAL_SOURCES:
            want = set(go_tables([LOCAL_SOURCES[store]]))
            for t in sorted(want - set(loc)):
                out.append(f"{store}: {t} is in {LOCAL_SOURCES[store][1]} and not in spock_mesh_admin_local_tables")
            for t in sorted(set(loc) - want):
                out.append(f"{store}: {t} is in spock_mesh_admin_local_tables and not in {LOCAL_SOURCES[store][1]}")
        if len(rep) != len(set(rep)):
            out.append(f"{store}: {var} lists a table twice")
    return out


def main():
    defaults = yaml.safe_load(DEFAULTS.read_text())
    if "--self-test" in sys.argv:
        broken = dict(defaults)
        broken["spock_mesh_id_console_orgs_tables"] = [t for t in defaults["spock_mesh_id_console_orgs_tables"] if t != "orgs"]
        if not any("orgs is in" in p for p in problems(broken)):
            raise SystemExit("check-admin-repset-tables: self-test did not catch a missing table")
        broken = dict(defaults)
        broken["spock_mesh_portal_registry_tables"] = [t for t in defaults["spock_mesh_portal_registry_tables"] if t != "slot_leaves"]
        if not any("slot_leaves is in" in p for p in problems(broken)):
            raise SystemExit("check-admin-repset-tables: self-test did not catch a missing replicated table added after version 1")
        broken = dict(defaults)
        broken["spock_mesh_portal_registry_tables"] = list(defaults["spock_mesh_portal_registry_tables"]) + ["portal_site"]
        broken["spock_mesh_admin_local_tables"] = dict(defaults["spock_mesh_admin_local_tables"])
        broken["spock_mesh_admin_local_tables"]["portal_registry"] = [
            t for t in defaults["spock_mesh_admin_local_tables"]["portal_registry"] if t != "portal_site"]
        if not any("portal_site is in LocalTables" in p for p in problems(broken)):
            raise SystemExit("check-admin-repset-tables: self-test did not catch a local table listed for replication")
        print("check-admin-repset-tables: self-test ok")
        return
    bad = problems(defaults)
    for p in bad:
        print(f"FAIL: {p}")
    if bad:
        raise SystemExit(1)
    print("check-admin-repset-tables: ok (3 stores)")


if __name__ == "__main__":
    main()
