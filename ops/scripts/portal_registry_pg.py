"""Read the portal registry on Postgres (ADR 1165 step A).

A goatnet whose portal runs on Postgres (`portal_store: postgres`) has no
registry.db for host-side scripts to open. They read the same tables through
the Postgres container instead:

    docker exec -i postgres-a psql -U portal -d portal_registry

That is the registry while admin_stores_shared_database is false. With it true
(ADR 1296) the registry is schema portal_registry in the database goat_admin,
and the session's search_path is that schema, so the same unqualified SQL reads
it. A script that knows its goatnet (sync-slot-anchors.py, reap-orphans.py)
takes both from the goatnet's group_vars over goat-zenoh-portal-store's
defaults (location()); --pg-db and --pg-schema name them outright.

Inside the container pg_hba trusts the local socket, so this needs no password:
root on the host reads the registry exactly as it read registry.db before. The
session is read-only (default_transaction_read_only), so a script can never
write a table through it.

Each query is wrapped in json_agg so values come back typed (NULL stays None,
integers stay integers) and parameters are bound as psql variables
(`:'name'`), which psql quotes as literals; nothing is formatted into the SQL.

Used by reap-orphans.py, sync-slot-anchors.py and
ops/goat-id-console/scripts/slot-identity-backfill.py. budget-notify.py carries
its own copy because its role deploys it as a single file.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path

DEFAULT_CONTAINER = "postgres-a"
DEFAULT_DB = "portal_registry"
DEFAULT_USER = "portal"
DEFAULT_SCHEMA = "public"
SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
REPO = Path(__file__).resolve().parents[2]
STORE_DEFAULTS = "ops/ansible/roles/goat-zenoh-portal-store/defaults/main.yml"


class RegistryUnreadable(RuntimeError):
    """The registry could not be read at all (container down, wrong database)."""


def query(sql: str, params: dict[str, str] | None = None, *,
          container: str = DEFAULT_CONTAINER, db: str = DEFAULT_DB,
          user: str = DEFAULT_USER, ssh: str = "", timeout: int = 60,
          schema: str = DEFAULT_SCHEMA) -> list[dict]:
    """Rows of `sql` as dicts. `sql` is one SELECT with no trailing semicolon;
    reference a parameter as :'name' and pass it in `params`.

    `ssh` runs the same command on that host (`ssh <host> sudo -n docker exec
    ...`) for a script run from an operator checkout, the Postgres-era
    equivalent of copying registry.db off the host.

    `schema` is where the registry's tables are: public in its own database,
    the store's schema in the shared one. Any other schema than public is set
    as the session's search_path; public leaves the command as it was."""
    if user == "postgres":
        # The registry's readers name its tables without a schema, which is
        # safe only as the login that owns the database.
        raise RegistryUnreadable(f"{container}/{db}: read as the registry's own login "
                                 f"(portal_db_user), not as postgres")
    if not SCHEMA_NAME.match(schema or ""):
        raise RegistryUnreadable(f"{container}/{db}: schema {schema!r} is not a lowercase name")
    options = "-c default_transaction_read_only=on"
    if schema != DEFAULT_SCHEMA:
        options += f" -c search_path={schema}"
    # psql-search-path: not postgres — refused just above; the reader is the registry's own login
    argv = ["docker", "exec", "-i",
            "-e", f"PGOPTIONS={options}",
            container, "psql", "-X", "-q", "-A", "-t",
            "-v", "ON_ERROR_STOP=1", "-U", user, "-d", db]
    for k, v in (params or {}).items():
        argv += ["-v", f"{k}={v}"]
    if ssh:
        argv = ["ssh", ssh, "sudo -n " + shlex.join(argv)]
    stmt = f"SELECT coalesce(json_agg(t), '[]'::json) FROM ({sql}) t;\n"
    try:
        out = subprocess.run(argv, input=stmt, capture_output=True, text=True,
                             timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RegistryUnreadable(f"{container}/{db}: {exc}") from exc
    if out.returncode != 0:
        raise RegistryUnreadable(f"{container}/{db}: psql exit {out.returncode}: {out.stderr.strip()}")
    try:
        rows = json.loads(out.stdout.strip() or "[]")
    except json.JSONDecodeError as exc:
        raise RegistryUnreadable(f"{container}/{db}: unparseable psql output: {exc}") from exc
    if not isinstance(rows, list):
        raise RegistryUnreadable(f"{container}/{db}: expected a JSON array")
    return rows


def _plain(doc: dict) -> dict:
    """The keys of a YAML document whose values are not templated."""
    return {k: v for k, v in (doc or {}).items() if not (isinstance(v, str) and "{{" in v)}


def _yaml(path: Path) -> dict:
    import yaml  # here, not at the top: a host-side reader that names its database needs no PyYAML
    return yaml.safe_load(path.read_text()) or {}


def store_defaults(repo: Path = REPO) -> dict:
    """goat-zenoh-portal-store's own defaults, plain values only."""
    return _plain(_yaml(Path(repo) / STORE_DEFAULTS))


def location(group: str, repo: Path = REPO) -> tuple[str, str]:
    """(database, schema) of the portal registry for a host group: the group's
    group_vars (group_vars/<group>.yml, then group_vars/<group>/*.yml in name
    order, the last that sets a key winning, as Ansible merges them) over the
    store role's defaults. admin_stores_shared_database true: the shared
    database (admin_stores_database) and the registry's schema there
    (portal_db_schema); false: portal_db_name and public, as the role puts it."""
    values = store_defaults(repo)
    gv = Path(repo) / "ops/ansible/group_vars"
    for f in [gv / f"{group}.yml", gv / f"{group}.yaml"] + sorted((gv / group).glob("*.y*ml")):
        if f.is_file():
            values.update(_plain(_yaml(f)))
    if str(values.get("admin_stores_shared_database")).lower() in ("true", "yes", "on", "1"):
        return str(values["admin_stores_database"]), str(values["portal_db_schema"])
    return str(values.get("portal_db_name") or DEFAULT_DB), DEFAULT_SCHEMA


def add_arguments(ap, path_flag: str) -> None:
    """The flags every reader takes to choose the store. `path_flag` is the
    script's existing SQLite path flag, which the postgres store ignores."""
    ap.add_argument("--registry-store", choices=("sqlite", "postgres"), default="sqlite",
                    help=f"where the portal registry lives: sqlite ({path_flag}) or "
                         "postgres (read through `docker exec <container> psql`; the "
                         "goatnet's portal_store group_var)")
    ap.add_argument("--pg-container", default=DEFAULT_CONTAINER,
                    help="Postgres container (portal_db_container)")
    ap.add_argument("--pg-db", default=None,
                    help="registry database (portal_db_database); default: the goatnet's, from its "
                         "group_vars, where the script knows the goatnet, else " + DEFAULT_DB)
    ap.add_argument("--pg-schema", default=None,
                    help="the registry's schema there: public in its own database, portal_registry in "
                         "goat_admin (admin_stores_shared_database); default as --pg-db")
    ap.add_argument("--pg-user", default=DEFAULT_USER, help="login role (portal_db_user)")
    ap.add_argument("--pg-ssh", default="",
                    help="run the read on this management host over ssh (needs passwordless "
                         "sudo for docker there); omit when running on the host itself")


def kwargs(a, group: str = "", repo: Path = REPO) -> dict[str, str]:
    """The connection keywords for query() from parsed arguments. A database or
    schema not given comes from location(group) when the caller knows the
    goatnet's host group, else the old layout's defaults."""
    db, schema = location(group, repo) if group else (DEFAULT_DB, DEFAULT_SCHEMA)
    return {"container": a.pg_container, "db": a.pg_db or db, "user": a.pg_user, "ssh": a.pg_ssh,
            "schema": a.pg_schema or schema}
