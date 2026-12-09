#!/usr/bin/env python3
"""Render the real roles/spire server.conf.j2 for a sovereign's hermetic SPIRE server.

    render-spire.py <template> <trust-domain> <out> [<bundle endpoint address> [<port>]]

Federation on, as a goatnet federating with a partner sets it. The datastore is
Postgres, as on a goatnet (the FIPS server is built without cgo and has no sqlite3):
the template's own connection string, database spire as user postgres at
postgres-a:5432, unless SPIRE_DB_ADDR (<host>:<port>) names another address. The
password stays ${SPIRE_DB_PASSWORD}, expanded by the server's -expandEnv. The block
under test is the template's own, including the bundle endpoint's serving profile.
"""
import os
import sys

import jinja2

tmpl, td, out = sys.argv[1:4]
addr = sys.argv[4] if len(sys.argv) > 4 else "0.0.0.0"
port = int(sys.argv[5]) if len(sys.argv) > 5 else 8443
db = {}
if os.environ.get("SPIRE_DB_ADDR"):
    dbhost, dbport = os.environ["SPIRE_DB_ADDR"].rsplit(":", 1)
    db["spire_datastore_connection_string"] = (
        "dbname=spire user=postgres password=${SPIRE_DB_PASSWORD} host=%s port=%d sslmode=disable" % (dbhost, int(dbport)))
env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("y", "yes", "on", "1", "true", "t", "1.0")  # ansible-core BOOLEANS_TRUE
with open(tmpl, encoding="utf-8") as fh:
    t = env.from_string(fh.read())
with open(out, "w", encoding="utf-8") as fh:
    fh.write(t.render(
        ansible_managed="rendered by ops/federation-e2e/render-spire.py",
        spire_trust_domain=td,
        spire_log_level="INFO",
        spire_ca_ttl="2160h",
        spire_default_svid_ttl="1h",
        spire_agent_svid_ttl="360h",
        spire_federation_enabled=True,
        spire_federates_with=[],
        spire_federation_bundle_endpoint_address=addr,
        spire_federation_bundle_endpoint_port=port,
        spire_db_name="spire", spire_db_user="postgres",
        **db,
    ))
