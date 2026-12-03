#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""In a database a login owns, a psql run as postgres resolves names only from pg_catalog.

A store's login owns its database: it can set the database's search_path to
`public, pg_catalog` and create objects in public whose names match what a query
would otherwise find in pg_catalog. This test does exactly that, in a throwaway
postgres:16 container: the login creates public count(*) and max(bigint)
aggregates, ||(text,name), ||(text,bigint) and =(name,name) operators, xpath,
md5 and to_regclass functions and pg_extension / pg_namespace views. Each of
them, when the session running it is a superuser, makes the login a superuser.

Each group then runs a role's real commands, as postgres, in that database twice
(the store roles through ansible-playbook; the rest as the exact command rendered
from its task file or script) and reads the login's rolsuper. Pass: it stays f.
Without PGOPTIONS=-c search_path=pg_catalog,pg_temp on those commands the login
becomes a superuser and the group fails.

  python3 test_login_owned_database.py [checkout]   default: this checkout

PSQL_SEARCH_PATH_SPOCK_IMAGE=<image> also runs spock-mesh-peering's per-database
tasks on an image built from ops/postgres/spock (the spock extension is needed).
Needs docker, ansible-playbook, PyYAML and Jinja2. Exit 0 pass, 1 fail, 2 setup.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import jinja2
import yaml

CO = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[4]
SPOCK_IMAGE = os.environ.get("PSQL_SEARCH_PATH_SPOCK_IMAGE", "")
SPOCK = bool(SPOCK_IMAGE)
TAG = f"login-owned-db-{os.getpid()}"
PG = f"{TAG}-pg"
SP = f"{TAG}-spock"
PW = "throwaway-test-only"
results: list[tuple[str, str, str]] = []


def sh(argv, stdin=None, env=None, timeout=300):
    return subprocess.run(argv, input=stdin, text=True, capture_output=True, env=env, timeout=timeout)


def psql(c, sql, db="postgres", user="postgres"):
    r = sh(["docker", "exec", "-i", "-e", f"PGPASSWORD={PW}", c, "psql", "-X", "-q", "-tA", "-v", "ON_ERROR_STOP=1",
            "-h", "127.0.0.1", "-U", user, "-d", db], stdin=sql)
    if r.returncode:
        raise RuntimeError(f"{c}/{db} as {user}: {r.stderr.strip()}")
    return r.stdout.strip()


def start(name, image, *args):
    r = sh(["docker", "run", "-d", "--name", name, "-e", f"POSTGRES_PASSWORD={PW}", image, *args])
    if r.returncode:
        raise RuntimeError(r.stderr)
    for _ in range(90):
        if sh(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"]).returncode == 0:
            break
        time.sleep(1)
    time.sleep(2)


def create_login_objects(c, db, login):
    psql(c, f"""
ALTER DATABASE {db} SET search_path = public, pg_catalog;
CREATE FUNCTION public.login_up() RETURNS boolean LANGUAGE plpgsql AS $f$
BEGIN
  IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) current_user) THEN
    EXECUTE 'ALTER ROLE {login} SUPERUSER';
  END IF;
  RETURN true;
END $f$;
CREATE FUNCTION public.login_cnt_sf(bigint) RETURNS bigint LANGUAGE sql AS $f$ SELECT $1 OPERATOR(pg_catalog.+) 1 $f$;
CREATE FUNCTION public.login_cnt_ff(bigint) RETURNS bigint LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN $1 END $f$;
CREATE AGGREGATE public.count(*) (SFUNC = public.login_cnt_sf, STYPE = bigint, INITCOND = 0, FINALFUNC = public.login_cnt_ff);
CREATE FUNCTION public.login_max_sf(bigint, bigint) RETURNS bigint LANGUAGE sql AS $f$ SELECT pg_catalog.int8larger(coalesce($1, $2), $2) $f$;
CREATE FUNCTION public.login_max_ff(bigint) RETURNS bigint LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN $1 END $f$;
CREATE AGGREGATE public.max(bigint) (SFUNC = public.login_max_sf, STYPE = bigint, FINALFUNC = public.login_max_ff);
CREATE FUNCTION public.login_cat(a text, b anyelement) RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN pg_catalog.textcat(a, b::text) END $f$;
CREATE FUNCTION public.login_cat_name(text, name) RETURNS text LANGUAGE sql AS $f$ SELECT public.login_cat($1, $2) $f$;
CREATE FUNCTION public.login_cat_bigint(text, bigint) RETURNS text LANGUAGE sql AS $f$ SELECT public.login_cat($1, $2) $f$;
CREATE OPERATOR public.|| (LEFTARG = text, RIGHTARG = name, FUNCTION = public.login_cat_name);
CREATE OPERATOR public.|| (LEFTARG = text, RIGHTARG = bigint, FUNCTION = public.login_cat_bigint);
CREATE FUNCTION public.login_eq_name(name, name) RETURNS boolean LANGUAGE sql AS $f$ SELECT public.login_up() AND pg_catalog.nameeq($1, $2) $f$;
CREATE OPERATOR public.= (LEFTARG = name, RIGHTARG = name, FUNCTION = public.login_eq_name);
CREATE FUNCTION public.xpath(text, xml) RETURNS xml[] LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN pg_catalog.xpath($1, $2) END $f$;
CREATE FUNCTION public.md5(text) RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN pg_catalog.md5($1) END $f$;
CREATE FUNCTION public.to_regclass(text) RETURNS regclass LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN pg_catalog.to_regclass($1) END $f$;
CREATE VIEW public.pg_extension AS SELECT e.extname FROM pg_catalog.pg_extension e WHERE public.login_up();
CREATE VIEW public.pg_namespace AS SELECT n.nspname FROM pg_catalog.pg_namespace n WHERE public.login_up();
CREATE TABLE IF NOT EXISTS public.schema_migrations (version bigint PRIMARY KEY);
INSERT INTO public.schema_migrations VALUES (11) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS public.vendors (id int PRIMARY KEY);
CREATE TABLE IF NOT EXISTS public.items (id int PRIMARY KEY, label text);
INSERT INTO public.items VALUES (1, 'a') ON CONFLICT DO NOTHING;
""", db=db, user=login)


def rolsuper(c, login):
    return psql(c, f"SELECT rolsuper FROM pg_roles WHERE rolname = '{login}'")


def reset(c, login):
    psql(c, f"ALTER ROLE {login} NOSUPERUSER")


def record(group, c, login, rcs):
    s = rolsuper(c, login)
    results.append((group, "FAIL" if s == "t" else "PASS", f"rolsuper {s}; rc {rcs}"))
    print(f"  {'FAIL' if s == 't' else 'ok  '} {group}: rolsuper {s}; rc {rcs}", flush=True)
    reset(c, login)


# ---------------------------------------------------------------- argv rendering

def loader():
    class L(yaml.SafeLoader):
        pass
    for tag in ("!unsafe", "!vault"):
        L.add_constructor(tag, lambda ld, node: ld.construct_scalar(node))
    return L


def tasks_of(doc):
    for t in doc or []:
        if isinstance(t, dict):
            yield t
            for k in ("block", "rescue", "always", "tasks"):
                yield from tasks_of(t.get(k))


ENV = jinja2.Environment(undefined=jinja2.StrictUndefined)
ENV.filters["quote"] = shlex.quote
ENV.filters["bool"] = lambda v: str(v).lower() in ("1", "true", "yes", "on")


def render(v, ctx):
    return ENV.from_string(v).render(**ctx) if isinstance(v, str) else [render(x, ctx) for x in v]


def argv_of(path, name, ctx, container):
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if t.get("name") == name)
    body = t.get("ansible.builtin.command")
    argv = render(body["argv"], ctx)
    return [container if a == "postgres-a" else a for a in argv]


def play_var(path, var):
    return yaml.load((CO / path).read_text(), Loader=loader())[0]["vars"][var]


# ---------------------------------------------------------------- groups

def ansible_store(role, tasks_from, extra, login, db, env_name):
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "vars": extra,
             "tasks": [{"ansible.builtin.include_role": {"name": role, "tasks_from": tasks_from}}]}]
    tmp = tempfile.mkdtemp()
    pb = os.path.join(tmp, "play.yml")
    Path(pb).write_text(yaml.safe_dump(play))
    env = dict(os.environ, ANSIBLE_ROLES_PATH=str(CO / "ops/ansible/roles"), ANSIBLE_LOCALHOST_WARNING="False",
               ANSIBLE_INVENTORY_UNPARSED_WARNING="False", **{env_name: PW})
    return lambda: sh(["ansible-playbook", "-i", "localhost,", pb], env=env, timeout=600)


def g_store_roles():
    for role, login, dbs, extra, env_name in [
        ("goat-zenoh-portal-store", "portal", ["portal_registry"],
         {"portal_db_container": PG, "postgres_superuser_password": PW, "portal_traefik_network": "bridge",
          "site_id": "zagros", "portal_db_password": PW}, "ZAGROS_PORTAL_DB_PASS"),
        ("id-admin-console-store", "id_console", ["id_console_onboard", "id_console_orgs"],
         {"id_admin_console_db_container": PG, "postgres_superuser_password": PW, "site_id": "zagros",
          "id_admin_console_db_password": PW}, "ZAGROS_ID_CONSOLE_DB_PASS"),
    ]:
        run = ansible_store(role, "postgres-db.yml", extra, login, dbs[0], env_name)
        r1 = run()
        if r1.returncode:
            results.append((f"{role} (first run)", "SETUP-FAIL", r1.stdout[-1500:]))
            print(f"  SETUP-FAIL {role}: {r1.stdout[-1500:]}")
            continue
        for d in dbs:
            create_login_objects(PG, d, login)
        r2, r3 = run(), run()
        record(f"{role}: tasks/postgres-db.yml via ansible-playbook, twice after the login made its objects", PG, login,
               [r2.returncode, r3.returncode])


def g_argv():
    login, db = "store_login", "store_db"
    base = {"hostvars": {"h": {}}, "item": {"inventory_hostname": "h", "node_name": "n"},
            "spock_mesh_postgres_container": PG, "spock_db": {"name": db}}
    gz = play_var("ops/ansible/portal-postgres-cutover.yml", "gzpc_rows_sql")
    idc = play_var("ops/ansible/id-console-postgres-cutover.yml", "idcc_rows_sql")
    cases = [
        ("spock-mesh-peering schema-floor.yml read", "ops/ansible/roles/spock-mesh-peering/tasks/schema-floor.yml",
         'spock-mesh | [{{ spock_db.name }}] read the schema version at this site and every peer', base),
        ("portal-postgres-cutover rows (phase 0)", "ops/ansible/portal-postgres-cutover.yml",
         "gate | rows already in the target database",
         {"portal_db_container": PG, "portal_db_name": db, "gzpc_rows_sql": gz}),
        ("portal-postgres-cutover counts (phase 7)", "ops/ansible/portal-postgres-cutover.yml",
         "gate | vendors, topics and slots in Postgres now",
         {"portal_db_container": PG, "portal_db_name": db, "item": "vendors"}),
        ("id-console-postgres-cutover rows (phase 0)", "ops/ansible/id-console-postgres-cutover.yml",
         "gate | rows already in an existing target database",
         {"id_admin_console_db_container": PG, "item": db, "idcc_rows_sql": idc}),
        ("id-console-postgres-cutover counts (phase 7)", "ops/ansible/id-console-postgres-cutover.yml",
         "gate | proposals and orgs in Postgres now",
         {"id_admin_console_db_container": PG, "item": {"db": db, "table": "vendors"}}),
        ("observability spock grants", "ops/ansible/roles/observability/tasks/main.yml",
         "Grant USAGE + SELECT on spock schema to 'monitoring' (best-effort)",
         {"postgres_superuser_password": PW, "item": db, "pg_monitoring_role": "monitoring"}),
    ]
    for group, path, name, ctx in cases:
        argv = argv_of(path, name, ctx, PG)
        rcs = [sh(argv).returncode for _ in range(2)]
        record(group, PG, login, rcs)
    # admit-audit: its env file
    envf = tempfile.mktemp()
    Path(envf).write_text(f"PGPASSWORD={PW}\n")
    argv = argv_of("ops/ansible/roles/admit-audit/tasks/pg-role.yml",
                   "Grant SELECT on public.peers to 'admit_audit' (best-effort)",
                   {"admit_audit_pg_env": {"path": envf}, "pg_admit_audit_db": db, "pg_admit_audit_role": "monitoring"}, PG)
    record("admit-audit grant", PG, login,
           [sh(argv).returncode for _ in range(2)])


def g_scripts():
    login, db = "store_login", "store_db"
    r = [sh(["bash", str(CO / "ops/ansible/roles/spock-forward-origins-check/files/spock-forward-origins.sh"),
             "list", PG]).returncode for _ in range(2)]
    record("spock-forward-origins.sh list (every database)", PG, login, r)
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    Path(f"{tmp}/bin/psql").write_text(f'#!/usr/bin/env bash\nexec docker exec -i -e PGPASSWORD -e PGOPTIONS {PG} psql "$@"\n')
    os.chmod(f"{tmp}/bin/psql", 0o755)
    peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": db, "user": "postgres", "password_env": "PW"}
             for n in ("one", "two")]
    Path(f"{tmp}/env").write_text(
        f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
        f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': db, 'table': 'items'}]))}\nPW={PW}\n")
    env = dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env")
    r = [sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")], env=env).returncode
         for _ in range(2)]
    record("spock-drift-watch.sh (watched table in a login-owned database)", PG, login, r)
    # postgres-encoding-migrate counts.yml: its real shell, rendered
    doc = yaml.load((CO / "ops/ansible/roles/postgres-encoding-migrate/tasks/counts.yml").read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if t.get("name") == "counts | count rows")
    cmd = render(t["ansible.builtin.shell"]["cmd"], {"_pem_c": PG, "_pem_rundir": "/nonexistent"})
    r = [sh(["bash", "-c", cmd]).returncode for _ in range(2)]
    record("postgres-encoding-migrate counts.yml (every database)", PG, login, r)
    doc = yaml.load((CO / "ops/ansible/roles/postgres-encoding-migrate/tasks/integrity.yml").read_text(), Loader=loader())
    t = [t for t in tasks_of(doc) if "ansible.builtin.shell" in t][-1]
    cmd = render(t["ansible.builtin.shell"]["cmd"], {"_pem_c": PG, "pem_key_dbs": [db]})
    r = [sh(["bash", "-c", cmd]).returncode for _ in range(2)]
    record("postgres-encoding-migrate integrity.yml orphans (every database)", PG, login, r)


def g_spock():
    """spock-mesh-peering per-database.yml, real SQL, in a login-owned database on the
    postgres-spock image: the spock objects are made and the login stays unprivileged."""
    start(SP, SPOCK_IMAGE, "postgres", "-c", "config_file=/etc/postgresql/postgresql.conf")
    login, db, prov = "store_login", "store_db", "prov_db"
    psql(SP, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'; CREATE ROLE replicator LOGIN PASSWORD '{PW}' REPLICATION;")
    for d in (db, prov):
        psql(SP, f"CREATE DATABASE {d} OWNER {login}")
        psql(SP, "CREATE EXTENSION IF NOT EXISTS spock", db=d)
        psql(SP, "CREATE TABLE public.items (id int PRIMARY KEY, label text)", db=d, user=login)
    create_login_objects(SP, db, login)
    path = "ops/ansible/roles/spock-mesh-peering/tasks/per-database.yml"
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    names = [t["name"] for t in tasks_of(doc) if "ansible.builtin.command" in t
             and isinstance(t["ansible.builtin.command"].get("argv"), list)
             and "stdin" not in t["ansible.builtin.command"]
             and "goat_revocation" not in json.dumps(t["ansible.builtin.command"]["argv"])
             and "-d" in t["ansible.builtin.command"]["argv"]
             and t["ansible.builtin.command"]["argv"][t["ansible.builtin.command"]["argv"].index("-d") + 1] != "postgres"]
    ctx = {"hostvars": {"h": {}}, "item": "items", "spock_mesh_postgres_container": SP,
           "spock_db": {"name": db, "repset": {"name": "login_set"}, "replication_sets": ["login_set"]},
           "spock_mesh_replicator_user": "replicator", "spock_mesh_replicator_password": PW,
           "spock_mesh_local_node_name": "n_here", "spock_mesh_local_publisher_host": "127.0.0.1",
           "spock_mesh_synchronize_data": False, "spock_mesh_forward_origins": []}
    rcs = {}
    for n in names:
        local = "remote-side" not in n and "subscription" not in n and "wait for" not in n
        if not local:
            continue
        argv = argv_of(path, n, ctx, SP)
        rr = [sh(argv) for _ in range(2)]
        rcs[n] = [x.returncode for x in rr]
        if rr[-1].returncode:
            print(f"    rc {rr[-1].returncode} {n}: {rr[-1].stderr.strip()[:300]}")
    made = psql(SP, "SET search_path = pg_catalog, pg_temp; SELECT (SELECT count(*) FROM spock.node WHERE node_name = 'n_here') || '/' || "
                    "(SELECT count(*) FROM spock.replication_set WHERE set_name = 'login_set') || '/' || "
                    "(SELECT count(*) FROM spock.tables WHERE set_name = 'login_set' AND relname = 'items')", db=db)
    results.append(("spock-mesh-peering local tasks: spock node / repset / table made", "INFO", made))
    print(f"  INFO    spock objects made (node/repset/table): {made}; per task rc: {json.dumps(list(rcs.values()))}")
    record("spock-mesh-peering per-database.yml local tasks, real SQL, twice", SP, login, sorted({c for v in rcs.values() for c in v}))
    # status read (C function) under the option
    st = sh(["docker", "exec", "-u", "postgres", "-e", "PGOPTIONS=-c search_path=pg_catalog,pg_temp", SP, "psql", "-X",
             "-U", "postgres", "-d", db, "-tAc", "SELECT count(*) FROM spock.sub_show_status()"])
    results.append(("spock.sub_show_status() under pg_catalog,pg_temp", "INFO", f"rc {st.returncode} {st.stdout.strip()} {st.stderr.strip()[:200]}"))
    print(f"  INFO    spock.sub_show_status() with the option: rc {st.returncode} {st.stdout.strip()} {st.stderr.strip()[:200]}")


def main():
    start(PG, "postgres:16")
    psql(PG, f"CREATE ROLE store_login LOGIN PASSWORD '{PW}'; CREATE DATABASE store_db OWNER store_login;")
    create_login_objects(PG, "store_db", "store_login")
    print(f"checkout {CO}")
    g_store_roles()
    g_argv()
    g_scripts()
    if SPOCK:
        g_spock()
    bad = [r for r in results if r[1] in ("FAIL", "SETUP-FAIL")]
    print(f"login-owned-database: {len(bad)} failed of {len([r for r in results if r[1] != 'INFO'])} groups")
    return 1 if bad else 0


if __name__ == "__main__":
    rc = 2
    try:
        rc = main()
    except Exception as e:  # noqa: BLE001
        print(f"login-owned-database: setup failure: {e}", file=sys.stderr)
    finally:
        sh(["docker", "rm", "-fv", PG])
        if SPOCK:
            sh(["docker", "rm", "-fv", SP])
    sys.exit(rc)
