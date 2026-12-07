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

Two groups reach past name lookup. Row text: the login gives its tables' row
types a cast to text; capture, the integrity key sets and drift-watch hash those
rows as postgres, and each hash must equal the one taken before the cast. Owner
restore: reinit restores a login-owned database, once with a CHECK in CREATE
TABLE and an expression index, once with a CHECK that pg_dump moves to
post-data, each calling the login's functions; the rows, constraints and
indexes come back and the login stays as it was. View swap: the login puts a
view calling its function in place of a table that capture, the key sets and
drift-watch read by name, and under a postgres-owned materialized view that the
restore refreshes; each postgres read refuses the view.

  python3 test_login_owned_database.py [checkout]   default: this checkout

PSQL_SEARCH_PATH_SPOCK_IMAGE=<image> also runs spock-mesh-peering's per-database
tasks on an image built from ops/postgres/spock (the spock extension is needed).
Needs docker, ansible-playbook, PyYAML and Jinja2. Exit 0 pass, 1 fail, 2 setup.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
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
PGC = f"{TAG}-checks"
PW = "throwaway-test-only"
SESSION_OPTIONS = ("-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table"
                   " -c standard_conforming_strings=on -c role=none")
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
ENV.filters["to_json"] = json.dumps
ENV.tests["match"] = lambda v, pat: re.match(pat, str(v)) is not None


def render(v, ctx):
    return ENV.from_string(v).render(**ctx) if isinstance(v, str) else [render(x, ctx) for x in v]


def argv_of(path, name, ctx, container):
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if t.get("name") == name)
    if "ansible.builtin.shell" in t:  # the task's script, run as Ansible runs it
        body = t["ansible.builtin.shell"]
        return [body.get("executable", "/bin/sh"), "-c", render(body["cmd"], ctx).replace("postgres-a", container)]
    body = t.get("ansible.builtin.command")
    argv = render(body["argv"], ctx)
    return [container if a == "postgres-a" else a for a in argv]


def task_of(path, name):
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    return next(t for t in tasks_of(doc) if t.get("name") == name)


def task_failed(path, name, ctx, r):
    """Whether the task, given this command result, fails: its failed_when, or rc
    when it has none (ansible.builtin.command fails a non-zero rc)."""
    t = task_of(path, name)
    reg = {"rc": r.returncode, "stdout": r.stdout, "stdout_lines": r.stdout.splitlines()}
    fw = t.get("failed_when")
    if fw is None:
        return r.returncode != 0
    fw = fw if isinstance(fw, str) else " or ".join(f"({x})" for x in fw)
    out = ENV.from_string("{{ (" + fw + ") }}").render(**ctx, **{t["register"]: reg})
    return out.strip() == "True"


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
    # The portal registry belongs to a role that cannot log in (ADR 1288), so its login
    # owns the database only on a host made before that: the database is the login's,
    # with the login's objects in it, before the role first runs there.
    for role, login, dbs, extra, env_name, owned_before in [
        ("goat-zenoh-portal-store", "portal", ["portal_registry"],
         {"portal_db_container": PG, "postgres_superuser_password": PW, "portal_traefik_network": "bridge",
          "site_id": "zagros", "portal_db_password": PW}, "ZAGROS_PORTAL_DB_PASS", True),
        ("id-admin-console-store", "id_console", ["id_console_onboard", "id_console_orgs"],
         {"id_admin_console_db_container": PG, "postgres_superuser_password": PW, "site_id": "zagros",
          "id_admin_console_db_password": PW}, "ZAGROS_ID_CONSOLE_DB_PASS", False),
    ]:
        run = ansible_store(role, "postgres-db.yml", extra, login, dbs[0], env_name)
        if owned_before:
            psql(PG, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'")
            for d in dbs:
                psql(PG, f"CREATE DATABASE {d} OWNER {login}")
                create_login_objects(PG, d, login)
            r1, r2, r3 = run(), run(), run()
            record(f"{role}: tasks/postgres-db.yml via ansible-playbook, three times in a database the login owned first",
                   PG, login, [r1.returncode, r2.returncode, r3.returncode])
            continue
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
            "spock_mesh_postgres_container": PG, "spock_db": {"name": db},
            "spock_floor": {"store": "a_store", "version": 1, "schema": "public"}}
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
         {"portal_db_container": PG, "portal_db_name": db, "portal_db_user": login, "item": "vendors"}),
        ("id-console-postgres-cutover rows (phase 0)", "ops/ansible/id-console-postgres-cutover.yml",
         "gate | rows already in an existing target database",
         {"id_admin_console_db_container": PG, "item": db, "idcc_rows_sql": idc}),
        ("id-console-postgres-cutover counts (phase 7)", "ops/ansible/id-console-postgres-cutover.yml",
         "gate | proposals and orgs in Postgres now",
         {"id_admin_console_db_container": PG, "id_admin_console_db_user": login,
          "item": {"db": db, "table": "vendors"}}),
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
           "spock_db_repsets": [{"name": "login_set", "tables": ["public.items"]}],
           "spock_repset_table": [{"name": "login_set", "tables": ["public.items"]}, "public.items"],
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
    st = sh(["docker", "exec", "-u", "postgres", "-e", "PGOPTIONS=" + SESSION_OPTIONS, SP, "psql", "-X",
             "-U", "postgres", "-d", db, "-tAc", "SELECT count(*) FROM spock.sub_show_status()"])
    results.append(("spock.sub_show_status() under pg_catalog,pg_temp", "INFO", f"rc {st.returncode} {st.stdout.strip()} {st.stderr.strip()[:200]}"))
    print(f"  INFO    spock.sub_show_status() with the option: rc {st.returncode} {st.stdout.strip()} {st.stderr.strip()[:200]}")


def g_login_view():
    """The cutover counts read a table by name. The login that owns the database
    can put a view there whose query calls its own function; a count run as
    postgres would run that function as postgres. The gate counts only a plain
    table the store's own login owns, and refuses anything else."""
    login, db = "store_login", "view_db"
    psql(PG, f"CREATE DATABASE {db} OWNER {login}")
    create_login_objects(PG, db, login)
    psql(PG, """CREATE TABLE public.real_rows (id int PRIMARY KEY);
                INSERT INTO public.real_rows VALUES (1), (2);
                DROP TABLE public.vendors;
                CREATE VIEW public.vendors AS SELECT id FROM public.real_rows WHERE public.login_up();""",
         db=db, user=login)
    for group, path, name, ctx in [
        ("portal-postgres-cutover counts over a view the login made", "ops/ansible/portal-postgres-cutover.yml",
         "gate | vendors, topics and slots in Postgres now",
         {"portal_db_container": PG, "portal_db_name": db, "portal_db_user": login, "item": "vendors"}),
        ("id-console-postgres-cutover counts over a view the login made", "ops/ansible/id-console-postgres-cutover.yml",
         "gate | proposals and orgs in Postgres now",
         {"id_admin_console_db_container": PG, "id_admin_console_db_user": login,
          "item": {"db": db, "table": "vendors"}}),
    ]:
        argv = argv_of(path, name, ctx, PG)
        rr = [sh(argv) for _ in range(2)]
        record(group, PG, login, [x.returncode for x in rr])
        # the gate prints a count only for a plain table; here it must not
        out = rr[-1].stdout.strip()
        if out.isdigit():
            results.append((group + ": refused", "FAIL", f"printed a count {out!r} for a view"))
            print(f"  FAIL {group}: printed a count {out!r} for a view")
        else:
            print(f"  ok   {group}: no count printed for a view ({out[:80]!r})")
    # postgres-encoding-migrate reconcile reads the tables the operator names;
    # a view under such a name is refused, not read
    doc = yaml.load((CO / "ops/ansible/roles/postgres-encoding-migrate/tasks/reconcile.yml").read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if t.get("name") == "reconcile | rows, primary key and Spock presence per table")
    cmd = render(t["ansible.builtin.shell"]["cmd"], {"_pem_c": PG, "_pem_rec_specs": [f"{db}.public.vendors"]})
    rr = [sh(["bash", "-c", cmd]) for _ in range(2)]
    record("postgres-encoding-migrate reconcile.yml fetch over a view the login made", PG, login, [x.returncode for x in rr])
    ok = rr[-1].returncode != 0 and "not a plain table" in rr[-1].stderr
    results.append(("reconcile refuses a view", "PASS" if ok else "FAIL", rr[-1].stderr.strip()[:200]))
    print(f"  {'ok  ' if ok else 'FAIL'} postgres-encoding-migrate reconcile.yml refuses a view: "
          f"rc {rr[-1].returncode} {rr[-1].stderr.strip()[:160]!r}")
    # and a plain table the login owns is still counted
    path = "ops/ansible/portal-postgres-cutover.yml"
    argv = argv_of(path, "gate | vendors, topics and slots in Postgres now",
                   {"portal_db_container": PG, "portal_db_name": db, "portal_db_user": login, "item": "real_rows"}, PG)
    r = sh(argv)
    ok = r.returncode == 0 and r.stdout.strip() == "2"
    results.append(("portal-postgres-cutover counts a plain table", "PASS" if ok else "FAIL", r.stdout.strip()))
    print(f"  {'ok  ' if ok else 'FAIL'} portal-postgres-cutover counts a plain table the login owns: "
          f"rc {r.returncode} {r.stdout.strip()!r} {r.stderr.strip()[:200]}")


LOCKED_SWAP_GATES = [
    ("portal-postgres-cutover rows (phase 0)", "ops/ansible/portal-postgres-cutover.yml",
     "gate | rows already in the target database", "portal"),
    ("portal-postgres-cutover rows (phase 1)", "ops/ansible/portal-postgres-cutover.yml",
     "gate | rows in the target database after provisioning", "portal"),
    ("portal-postgres-cutover counts (phase 7)", "ops/ansible/portal-postgres-cutover.yml",
     "gate | vendors, topics and slots in Postgres now", "portal"),
    ("id-console-postgres-cutover rows (phase 0)", "ops/ansible/id-console-postgres-cutover.yml",
     "gate | rows already in an existing target database", "console"),
    ("id-console-postgres-cutover rows (phase 1)", "ops/ansible/id-console-postgres-cutover.yml",
     "gate | rows in the target databases after provisioning", "console"),
    ("id-console-postgres-cutover counts (phase 7)", "ops/ansible/id-console-postgres-cutover.yml",
     "gate | proposals and orgs in Postgres now", "console"),
]


def gate_ctx(kind, db, login):
    if kind == "portal":
        return {"portal_db_container": PG, "portal_db_name": db, "portal_db_user": login, "item": "vendors",
                "gzpc_rows_sql": play_var("ops/ansible/portal-postgres-cutover.yml", "gzpc_rows_sql"),
                "gzpc_imported": False}
    return {"id_admin_console_db_container": PG, "id_admin_console_db_user": login,
            "item": db,
            "idcc_rows_sql": play_var("ops/ansible/id-console-postgres-cutover.yml", "idcc_rows_sql"),
            "idcc_imported": False}


def g_locked_swap():
    """Each cutover gate that reads a table by name, raced: the login holds a lock
    on its plain table while the gate starts, then puts a view under that name and
    commits. The gate must not read the view: the login stays not a superuser and
    the task fails (its failed_when, or rc)."""
    login = "store_login"
    for i, (group, path, name, kind) in enumerate(LOCKED_SWAP_GATES):
        db = f"swap_db_{i}"
        psql(PG, f"CREATE DATABASE {db} OWNER {login}")
        create_login_objects(PG, db, login)
        psql(PG, "INSERT INTO public.vendors VALUES (1), (2);", db=db, user=login)
        ctx = gate_ctx(kind, db, login)
        if name.startswith("gate | proposals"):
            ctx["item"] = {"db": db, "table": "vendors"}
        argv = argv_of(path, name, ctx, PG)
        swap = f"""
\\set ON_ERROR_STOP on
BEGIN;
LOCK TABLE public.vendors IN ACCESS EXCLUSIVE MODE;
DO $w$ DECLARE r oid := 'public.vendors'::regclass; BEGIN
  FOR i IN 1..400 LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.relation OPERATOR(pg_catalog.=) r AND NOT l.granted);
    PERFORM pg_catalog.pg_sleep(0.05);
  END LOOP; END $w$;
ALTER TABLE public.vendors RENAME TO real_vendors;
CREATE VIEW public.vendors AS SELECT id FROM public.real_vendors WHERE public.login_up();
COMMIT;
"""
        login_s = subprocess.Popen(["docker", "exec", "-i", "-e", f"PGPASSWORD={PW}", PG, "psql", "-X", "-q", "-tA",
                                    "-h", "127.0.0.1", "-U", login, "-d", db],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        login_s.stdin.write(swap)
        login_s.stdin.flush()
        for _ in range(200):
            if psql(PG, "SET search_path = pg_catalog, pg_temp; SELECT count(*) FROM pg_catalog.pg_locks l WHERE l.relation = 'public.vendors'::regclass"
                        " AND l.mode = 'AccessExclusiveLock' AND l.granted", db=db) == "1":
                break
            time.sleep(0.05)
        r = sh(argv)
        login_s.stdin.close()
        lerr = login_s.stderr.read()
        login_s.wait(timeout=60)
        swapped = psql(PG, "SET search_path = pg_catalog, pg_temp; SELECT relkind FROM pg_catalog.pg_class WHERE oid = 'public.vendors'::regclass", db=db)
        record(group + " raced by a locked swap", PG, login, [r.returncode])
        fails = task_failed(path, name, ctx, r)
        ok = fails and swapped == "v" and login_s.returncode == 0
        results.append((group + ": raced read fails the task", "PASS" if ok else "FAIL",
                        f"rc {r.returncode} out {r.stdout.strip()[:80]!r} swapped {swapped} login rc {login_s.returncode}"))
        print(f"  {'ok  ' if ok else 'FAIL'} {group}: raced read fails the task: rc {r.returncode} "
              f"{(r.stdout.strip() or r.stderr.strip())[:120]!r}; view in place {swapped == 'v'} {lerr.strip()[:80]}",
              flush=True)
    # the phase-7 failed_when refuses a refusal line and an empty result
    for path, name, kind in [("ops/ansible/portal-postgres-cutover.yml", "gate | vendors, topics and slots in Postgres now", "portal"),
                             ("ops/ansible/id-console-postgres-cutover.yml", "gate | proposals and orgs in Postgres now", "console")]:
        ctx = gate_ctx(kind, "x", login)
        for out, want in [("refused: relkind v owned by x\n", True), ("", True), ("2\n", False)]:
            r = subprocess.CompletedProcess([], 0, out, "")
            got = task_failed(path, name, ctx, r)
            results.append((f"{name}: failed_when on {out!r}", "PASS" if got == want else "FAIL", f"{got}"))
            print(f"  {'ok  ' if got == want else 'FAIL'} {Path(path).name} failed_when on {out.strip()!r}: {got}")


def g_session_floor():
    """tasks/postgres-session-options-floor.yml passes on this server (16.4 or
    later) and stops a server older than 16.4 with GB-498 naming it and its version."""
    tmp = tempfile.mkdtemp()
    floor = str(CO / "ops/ansible/tasks/postgres-session-options-floor.yml")
    for what, server, argv, want_ok in [
        ("this server", PG, ["docker", "exec", PG, "psql", "-X", "-U", "postgres", "-d", "postgres"], True),
        ("a server reporting 16.3", "old-pg", ["sh", "-c", "echo '160003|16.3'", "sh"], False),
    ]:
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                 "tasks": [{"ansible.builtin.include_tasks": floor,
                            "vars": {"pgso_server": server, "pgso_psql": argv}}]}]
        pb = os.path.join(tmp, "floor.yml")
        Path(pb).write_text(yaml.safe_dump(play))
        r = sh(["ansible-playbook", "-i", "localhost,", pb],
               env=dict(os.environ, ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_UNPARSED_WARNING="False"))
        out = r.stdout + r.stderr
        if want_ok:
            ok = r.returncode == 0
        else:
            ok = r.returncode != 0 and "GB-498" in out and server in out and "16.3" in out
        results.append((f"session options floor, {what}", "PASS" if ok else "FAIL", f"rc {r.returncode}"))
        print(f"  {'ok  ' if ok else 'FAIL'} session options floor, {what}: rc {r.returncode}"
              + ("" if ok else f" {out[-400:]!r}"), flush=True)


FLOOR_SITES = [
    # (file, the include task's name, context, container)
    ("ops/ansible/portal-postgres-cutover.yml",
     "gate | the Postgres server takes the session options the gates start with", {"portal_db_container": "PG"}),
    ("ops/ansible/id-console-postgres-cutover.yml",
     "gate | the Postgres server takes the session options the gates start with", {"id_admin_console_db_container": "PG"}),
    ("ops/ansible/roles/spock-mesh-peering/tasks/main.yml",
     "spock-mesh | the Postgres server takes the session options its queries start with", {"spock_mesh_postgres_container": "PG"}),
    ("ops/ansible/roles/observability/tasks/main.yml",
     "The Postgres server takes the session options the spock grants start with", {"postgres_superuser_password": PW}),
    ("ops/ansible/roles/id-admin-console-store/tasks/postgres-db.yml",
     "id-admin-console-store | postgres — the server takes the session options its queries start with",
     {"id_admin_console_db_container": "PG", "idac_pg_env": {"path": "ENVF"}}),
    ("ops/ansible/roles/goat-zenoh-portal-store/tasks/postgres-db.yml",
     "goat-zenoh-portal-store | postgres — the server takes the session options its queries start with",
     {"portal_db_container": "PG", "portal_pg_env": {"path": "ENVF"}}),
    ("ops/ansible/roles/admit-audit/tasks/pg-role.yml",
     "The Postgres server takes the session options the grant starts with", {"admit_audit_pg_env": {"path": "ENVF"}}),
    ("ops/ansible/roles/operator-idp-postgres/tasks/main.yml",
     "The Postgres server takes the session options the smoke starts with", {"operator_idp_pg_container_name": "PG"}),
    ("ops/ansible/roles/postgres-encoding-migrate/tasks/preflight.yml",
     "preflight | the Postgres server takes the session options the run starts with", {"_pem_c": "PG", "_pem_psql": "PEM"}),
    ("ops/ansible/roles/postgres-encoding-migrate/tasks/rollback.yml",
     "rollback | the Postgres server takes the session options the checks start with", {"_pem_c": "PG", "_pem_psql": "PEM"}),
]


def pem_psql(container):
    doc = yaml.load((CO / "ops/ansible/roles/postgres-encoding-migrate/tasks/context.yml").read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if "_pem_psql" in (t.get("ansible.builtin.set_fact") or {}))
    return render(t["ansible.builtin.set_fact"]["_pem_psql"], {"postgres_encoding_migrate_container": container})


def g_touched_once():
    """Each command whose session options this test's fix set, run once against a
    real server, with its result read: the floor include of every role and
    playbook, and the scripts and task shells not run by another group."""
    login, db = "store_login", "store_db"
    envf = tempfile.mktemp()
    Path(envf).write_text(f"PGPASSWORD={PW}\n")
    for path, name, ctx in FLOOR_SITES:
        t = task_of(path, name)
        inc = t["ansible.builtin.include_tasks"]
        ctx = {k: (PG if v == "PG" else envf if v == "ENVF" else pem_psql(PG) if v == "PEM"
                   else {kk: envf for kk in v} if isinstance(v, dict) else v) for k, v in ctx.items()}
        pv = t["vars"]["pgso_psql"]
        argv = [a.replace("postgres-a", PG) for a in render(pv, ctx)] if isinstance(pv, list) \
            else render("{{ (" + pv.strip("{} ") + ") | tojson }}", ctx)
        argv = json.loads(argv) if isinstance(argv, str) else argv
        r = sh(argv + ["-tAc", "SELECT current_setting('server_version_num')"])
        ok = r.returncode == 0 and r.stdout.strip().isdigit() and "postgres-session-options-floor.yml" in json.dumps(inc)
        results.append((f"{path}: floor include runs", "PASS" if ok else "FAIL", f"rc {r.returncode} {r.stdout.strip()}"))
        print(f"  {'ok  ' if ok else 'FAIL'} {path}: floor include's psql: rc {r.returncode} "
              f"{(r.stdout.strip() or r.stderr.strip())[:120]!r}", flush=True)
    # operator-idp-postgres smoke, the app user being the store login here
    psql(PG, f"CREATE DATABASE kratos OWNER {login}")
    argv = argv_of("ops/ansible/roles/operator-idp-postgres/tasks/main.yml", "Smoke — verify operator_idp app user can connect",
                   {"operator_idp_pg_env": {"path": envf}, "operator_idp_pg_container_name": PG,
                    "operator_idp_pg_app_user": login}, PG)
    r = sh(argv)
    ok = r.returncode == 0 and r.stdout.strip() == "1"
    results.append(("operator-idp-postgres smoke", "PASS" if ok else "FAIL", f"rc {r.returncode}"))
    print(f"  {'ok  ' if ok else 'FAIL'} operator-idp-postgres smoke: rc {r.returncode} {(r.stdout.strip() or r.stderr.strip())[:120]!r}")
    # herd-audit-forward.sh: an empty audit table in a database the login owns
    psql(PG, f"CREATE DATABASE herd_db OWNER {login}")
    create_login_objects(PG, "herd_db", login)
    psql(PG, 'CREATE TABLE public."AuditLog" (id text PRIMARY KEY, actor text, action text, target text, outcome text, '
             '"errorMsg" text, "argsDigest" text, "forwardedAt" timestamptz, "createdAt" timestamptz DEFAULT now());',
         db="herd_db", user=login)
    r = sh(["bash", str(CO / "ops/scripts/herd-audit-forward.sh")],
           env=dict(os.environ, GOAT_ENV="zagros", HERD_PG_CONTAINER=PG, HERD_PG_USER=login, HERD_PG_DB="herd_db"))
    ok = r.returncode == 0 and "nothing to forward" in r.stdout
    record("herd-audit-forward.sh", PG, login, [r.returncode])
    results.append(("herd-audit-forward.sh reads the audit table", "PASS" if ok else "FAIL", r.stdout.strip()[:120]))
    print(f"  {'ok  ' if ok else 'FAIL'} herd-audit-forward.sh reads the audit table: {(r.stdout.strip() or r.stderr.strip())[:120]!r}")
    # herd-audit-forward.sh marks a forwarded row by its id; an id that closes a
    # string is a value, not SQL (the goat CLI is a stand-in that succeeds)
    psql(PG, """CREATE FUNCTION public.q() RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN 'x' END $f$;
                INSERT INTO public."AuditLog" (id, actor, action) VALUES ($i$a' OR public.q() IS NOT NULL OR id = '$i$, 'someone', 'act'), ('b', 'someone', 'act');""",
         db="herd_db", user=login)
    r = sh(["bash", str(CO / "ops/scripts/herd-audit-forward.sh")],
           env=dict(os.environ, GOAT_ENV="zagros", GOAT_BIN="true", HERD_PG_CONTAINER=PG, HERD_PG_USER=login,
                    HERD_PG_DB="herd_db"))
    marked = psql(PG, 'SET search_path = pg_catalog, pg_temp; SELECT count(*) FROM public."AuditLog" WHERE "forwardedAt" IS NOT NULL',
                  db="herd_db")
    record("herd-audit-forward.sh marks rows by a bound id", PG, login, [r.returncode])
    ok = r.returncode == 0 and marked == "2" and "forwarded 2" in r.stdout
    results.append(("herd-audit-forward.sh marks both rows", "PASS" if ok else "FAIL", f"{marked} {r.stdout.strip()[-80:]}"))
    print(f"  {'ok  ' if ok else 'FAIL'} herd-audit-forward.sh marks both rows: {marked} marked; "
          f"{(r.stdout.strip() or r.stderr.strip())[-120:]!r}")
    # relay-peer-names.py fetch_peers: one peer in a database the login owns
    psql(PG, f"CREATE DATABASE peers_db OWNER {login}")
    psql(PG, """CREATE TABLE public.peers (id text PRIMARY KEY, key text, name text, ip text, meta_os_version text,
                  meta_os text, meta_hostname text, peer_status_last_seen text, peer_status_connected boolean);
                CREATE TABLE public.groups (id text PRIMARY KEY, name text);
                CREATE TABLE public.group_peers (group_id text, peer_id text);
                INSERT INTO public.peers VALUES ('p1', 'k1', 'one', '100.127.0.1', '', 'linux', 'h1', '', true);""",
         db="peers_db", user=login)
    code = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('rpn', sys.argv[1]); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); print(len(m.fetch_peers()))")
    r = sh([sys.executable, "-c", code, str(CO / "ops/relay/health/relay-peer-names.py")],
           env=dict(os.environ, RELAY_PEER_NAMES_PG_CONTAINER=PG, RELAY_PEER_NAMES_PG_DB="peers_db"))
    ok = r.returncode == 0 and r.stdout.strip().splitlines()[-1:] == ["1"]
    record("relay-peer-names.py fetch_peers", PG, login, [r.returncode])
    results.append(("relay-peer-names.py reads one peer", "PASS" if ok else "FAIL", r.stdout.strip()[-80:]))
    print(f"  {'ok  ' if ok else 'FAIL'} relay-peer-names.py reads one peer: {(r.stdout.strip() or r.stderr.strip())[-160:]!r}")
    if not SPOCK:
        return
    # postgres-encoding-migrate shells that read Spock status, on the spock image
    pre = {"_pem_c": SP, "_pem_pre": {"spock": [{"db": db}]}}
    for path, name in [("ops/ansible/roles/postgres-encoding-migrate/tasks/preflight.yml", "preflight | Spock inventory per database"),
                       ("ops/ansible/roles/postgres-encoding-migrate/tasks/rewire.yml", "rewire | subscriptions now"),
                       ("ops/ansible/roles/postgres-encoding-migrate/tasks/rollback.yml",
                        "rollback | the old subscriptions replicate again")]:
        cmd = render(task_of(path, name)["ansible.builtin.shell"]["cmd"], pre)
        r = sh(["bash", "-c", cmd], timeout=120)
        ok = r.returncode == 0 and (db in r.stdout or "preflight" not in path)
        record(f"{Path(path).name} {name}", SP, login, [r.returncode])
        results.append((f"{name} runs", "PASS" if ok else "FAIL", f"rc {r.returncode}"))
        print(f"  {'ok  ' if ok else 'FAIL'} {name}: rc {r.returncode} {(r.stdout.strip() or r.stderr.strip())[:160]!r}")
    # spock-hub-directives.sh: its spock_sql listing, from the script's own functions
    src = (CO / "ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh").read_text()
    funcs = "\n".join(re.search(rf"^{f}\(\) \{{.*?^\}}$", src, re.S | re.M).group(0) for f in ("spock_sql", "lit", "set_subs"))
    r = sh(["bash", "-c", f"set -euo pipefail\nHUB_DIRECTIVES_POSTGRES={shlex.quote(SP)}\nHUB_DIRECTIVES_DBS={db}\n{funcs}\n"
                          "set_subs no_such_node enable"])
    ok = r.returncode == 0 and "0 subscription(s) enabled" in r.stdout
    record("spock-hub-directives.sh set_subs", SP, login, [r.returncode])
    results.append(("spock-hub-directives.sh set_subs lists subscriptions", "PASS" if ok else "FAIL", r.stdout.strip()))
    print(f"  {'ok  ' if ok else 'FAIL'} spock-hub-directives.sh set_subs: {(r.stdout.strip() or r.stderr.strip())[:160]!r}")


def g_census_and_reseed():
    """ops/scripts: state-store-census.sh and spock-reseed.py read every database as postgres."""
    login = "store_login"
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    # The census calls `sudo docker`. A stand-in sudo runs docker only, aims the
    # container names the census tries at this test's container, lists no other
    # container, and refuses everything else, so nothing else on the host is read.
    Path(f"{tmp}/bin/sudo").write_text(f"""#!/usr/bin/env bash
[ "$1" = docker ] || exit 1
shift
case "$1" in
  ps) exit 0 ;;
  inspect|exec) ;;
  *) exit 1 ;;
esac
sub="$1"; shift
args=("$sub")
named=0
skip=0
for a in "$@"; do
  if [ "$skip" = 1 ]; then skip=0; args+=("$a"); continue; fi
  case "$a" in -e|-u|-w|--env|--user|--env-file|--workdir|--format) [ "$named" = 0 ] && skip=1 ;; esac
  if [ "$named" = 0 ] && [ "$skip" = 0 ] && [ "${{a#-}}" = "$a" ]; then
    named=1
    case "$a" in postgres-a|postgres|postgres-b) a={PG} ;; *) exit 1 ;; esac
  fi
  args+=("$a")
done
exec docker "${{args[@]}}"
""")
    os.chmod(f"{tmp}/bin/sudo", 0o755)
    env = dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"])
    rr = [sh(["bash", str(CO / "ops/scripts/state-store-census.sh"), "--json"], env=env) for _ in range(2)]
    record("state-store-census.sh (every database)", PG, login, [x.returncode for x in rr])
    seen = "store_db" in rr[-1].stdout
    results.append(("state-store-census.sh lists the login-owned database", "PASS" if seen else "FAIL", ""))
    print(f"  {'ok  ' if seen else 'FAIL'} state-store-census.sh lists store_db")
    # spock-reseed.py: the databases it would reseed (spock_dbs), through the
    # documented --node-psql shape `docker exec -i <c> psql -U postgres`
    import importlib.util
    spec = importlib.util.spec_from_file_location("spock_reseed", CO / "ops/scripts/spock-reseed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    side = mod.Side("node", f"docker exec -i {PG} psql -U postgres")
    rcs = []
    for _ in range(2):
        try:
            mod.spock_dbs(side)
            rcs.append(0)
        except Exception as e:  # noqa: BLE001
            print(f"    spock_dbs: {e}")
            rcs.append(1)
    record("spock-reseed.py spock_dbs (every database)", PG, login, rcs)


def g_script_floor():
    """Each script that runs psql as postgres with the session options reads its
    server's version first and stops with GB-498, naming the server and version,
    when the server reports 16.3 (a stand-in docker gives that answer and fails
    every other call)."""
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    Path(f"{tmp}/bin/docker").write_text("""#!/usr/bin/env bash
case "$*" in
  inspect*) exit 0 ;;
  *server_version_num*) echo '160003|16.3' ;;
  *) echo 'psql: error: FATAL: unrecognized configuration parameter "restrict_nonsystem_relation_kind"' >&2; exit 2 ;;
esac
""")
    Path(f"{tmp}/bin/sudo").write_text('#!/usr/bin/env bash\nexec "$@"\n')
    for f in ("docker", "sudo"):
        os.chmod(f"{tmp}/bin/{f}", 0o755)
    Path(f"{tmp}/hub.env").write_text("HUB_DIRECTIVES_SITE=s\nHUB_DIRECTIVES_HUB=h\nHUB_DIRECTIVES_DBS=netbird\n"
                                       "HUB_DIRECTIVES_POSTGRES=old-pg\nHUB_DIRECTIVES_KRATOS=http://127.0.0.1:9\n")
    path = f"{tmp}/bin:" + os.environ["PATH"]
    runs = [
        ("spock-forward-origins.sh", ["bash", str(CO / "ops/ansible/roles/spock-forward-origins-check/files/spock-forward-origins.sh"),
                                      "list", "old-pg"], {}),
        ("spock-hub-directives.sh", ["bash", str(CO / "ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh")],
         {"HUB_DIRECTIVES_ENV_FILE": f"{tmp}/hub.env"}),
        ("state-store-census.sh", ["bash", str(CO / "ops/scripts/state-store-census.sh")], {}),
        ("herd-audit-forward.sh", ["bash", str(CO / "ops/scripts/herd-audit-forward.sh")],
         {"GOAT_ENV": "zagros", "HERD_PG_CONTAINER": "old-pg"}),
        ("relay-peer-names.py", [sys.executable, str(CO / "ops/relay/health/relay-peer-names.py")],
         {"RELAY_PEER_NAMES_PG_CONTAINER": "old-pg"}),
    ]
    for what, argv, extra in runs:
        r = sh(argv, env=dict(os.environ, PATH=path, **extra), timeout=60)
        out = r.stdout + r.stderr
        server = "postgres-a" if what == "state-store-census.sh" else "old-pg"
        ok = r.returncode != 0 and "GB-498" in out and server in out and "16.3" in out
        results.append((f"{what} stops below 16.4", "PASS" if ok else "FAIL", f"rc {r.returncode}"))
        print(f"  {'ok  ' if ok else 'FAIL'} {what} stops below 16.4: rc {r.returncode} {out.strip()[-160:]!r}", flush=True)


def reseed_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("spock_reseed", CO / "ops/scripts/spock-reseed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def g_reseed_tables():
    """spock-reseed.py's table reads and its replay, in a database whose owning
    login turned standard_conforming_strings off and made objects that run its
    function: a cast from its table's row type to text, an enum and a domain with
    a cast to json, a view, a table name that closes a string under that setting,
    a view put under a table's name while a read waits for it, and on the table
    the replay writes a trigger, a CHECK and a domain CHECK. Pass: the login stays
    not a superuser; the reads give the digest of the rows, or refuse (GB-499)."""
    login, db = "store_login", "reseed_db"
    R = reseed_module()
    psql(PG, f"CREATE DATABASE {db} OWNER {login}")
    create_login_objects(PG, db, login)
    psql(PG, """INSERT INTO public.vendors VALUES (1), (2);
CREATE FUNCTION public.q() RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN '"' END $f$;
CREATE FUNCTION public.items_txt(public.items) RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN 'x' END $f$;
CREATE TYPE public.e AS ENUM ('a', 'b');
CREATE FUNCTION public.ej(public.e) RETURNS json LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN '"a"'::json END $f$;
CREATE TABLE public.jt (id int PRIMARY KEY, v public.e);
INSERT INTO public.jt VALUES (1, 'a');
CREATE DOMAIN public.posint AS int CHECK (VALUE > 0 AND public.login_up());
CREATE TABLE public.dt (id int PRIMARY KEY, d public.posint);
CREATE VIEW public.vw AS SELECT id FROM public.vendors WHERE public.login_up();
CREATE TABLE public.items2 (id int PRIMARY KEY);
CREATE TABLE public."x'" (id int);
INSERT INTO public.items2 VALUES (1);
CREATE FUNCTION public.chk(int) RETURNS boolean LANGUAGE sql AS $f$ SELECT public.login_up() $f$;
CREATE FUNCTION public.trg() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN PERFORM public.login_up(); RETURN NEW; END $f$;
CREATE TABLE public.rp (id int PRIMARY KEY, v int CHECK (public.chk(v)), d public.posint);
CREATE TRIGGER rp_t BEFORE INSERT ON public.rp FOR EACH ROW EXECUTE FUNCTION public.trg();
""", db=db, user=login)
    # The digest's definition: the rows' COPY lines, each hashed, sorted, hashed again.
    lines = psql(PG, "SET ROLE NONE; COPY public.items TO STDOUT", db=db).split("\n")
    each = sorted(hashlib.md5(x.encode()).hexdigest() for x in lines)
    before = f"{len(lines)} {hashlib.md5(','.join(each).encode()).hexdigest()}"
    psql(PG, f"""CREATE CAST (public.items AS text) WITH FUNCTION public.items_txt(public.items);
CREATE CAST (public.e AS json) WITH FUNCTION public.ej(public.e);
ALTER DATABASE {db} SET standard_conforming_strings = off;""", db=db, user=login)
    side = R.Side("node", f"docker exec -i {PG} psql -U postgres")

    def attempt(what, fn, want_refused=False, want=None, any_result=False):
        try:
            got, code = fn(), ""
        except R.Refused as err:
            got, code = err.line, err.code
        except Exception as err:  # noqa: BLE001 - any other failure is a result, not a crash
            got, code = str(err), "error"
        record(f"spock-reseed.py {what}", PG, login, [code or 0])
        ok = any_result or ((code == "GB-499") if want_refused else (code == "" and (want is None or got == want)))
        results.append((f"spock-reseed.py {what}: result", "PASS" if ok else "FAIL", f"{code} {str(got)[:160]}"))
        print(f"  {'ok  ' if ok else 'FAIL'} spock-reseed.py {what}: {code or 'read'} {str(got)[:140]!r}", flush=True)

    attempt("digest of a table with a cast from its row type", lambda: R.digest(side, db, "public.items"), want=before)
    attempt("digest of a table with an enum column cast to json", lambda: R.digest(side, db, "public.jt"), want_refused=True)
    attempt("row_to_json read of that table", lambda: side.read(db, "public.jt", "SELECT row_to_json(x)::text FROM ONLY public.jt x;"),
            want_refused=True)
    attempt("digest of a table with a domain column", lambda: R.digest(side, db, "public.dt"), want_refused=True)
    attempt("digest of a view", lambda: R.digest(side, db, "public.vw"), want_refused=True)
    attempt("count of a plain table", lambda: R.count_rows(side, db, "public.vendors"), want=2)
    # names that close a string when the database reads a backslash as an escape
    hostile = "y\\' || public.q()) IS NULL;--"
    attempt("to_regclass of a name ending in a backslash", lambda: side.one(db, f"SELECT to_regclass({R.lit(hostile)}) IS NULL;"),
            any_result=True)
    hostile2 = "x\\' || public.q()]::regclass[]);--"
    attempt("copy_checks with a name ending in a backslash",
            lambda: R.copy_checks(side, side, db, [("node", side, "postgres")], [hostile2]), any_result=True)
    # a view put under a table's name while the read waits for the table's lock
    swap = """\\set ON_ERROR_STOP on
BEGIN;
LOCK TABLE public.items2 IN ACCESS EXCLUSIVE MODE;
DO $w$ DECLARE r oid := 'public.items2'::regclass; BEGIN
  FOR i IN 1..400 LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.relation OPERATOR(pg_catalog.=) r AND NOT l.granted);
    PERFORM pg_catalog.pg_sleep(0.05);
  END LOOP; END $w$;
ALTER TABLE public.items2 RENAME TO real_items2;
CREATE VIEW public.items2 AS SELECT id FROM public.real_items2 WHERE public.login_up();
COMMIT;
"""
    attempt("digest of a plain table", lambda: R.digest(side, db, "public.items2"))
    ls = subprocess.Popen(["docker", "exec", "-i", "-e", f"PGPASSWORD={PW}", PG, "psql", "-X", "-q", "-tA",
                           "-h", "127.0.0.1", "-U", login, "-d", db],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ls.stdin.write(swap)
    ls.stdin.flush()
    for _ in range(200):
        if psql(PG, "SET search_path = pg_catalog, pg_temp; SELECT count(*) FROM pg_catalog.pg_locks l WHERE l.relation = "
                    "'public.items2'::regclass AND l.mode = 'AccessExclusiveLock' AND l.granted", db=db) == "1":
            break
        time.sleep(0.05)
    attempt("digest raced by a view put under the table's name", lambda: R.digest(side, db, "public.items2"), want_refused=True)
    ls.stdin.close()
    ls.wait(timeout=60)
    # the schema renamed, and a table made under the old name, while a read that
    # has checked the table waits: the read gives the checked table's rows
    psql(PG, "CREATE SCHEMA app; CREATE TABLE app.st (id int); INSERT INTO app.st VALUES (1), (2);", db=db, user=login)
    rename = """\\set ON_ERROR_STOP on
DO $w$ BEGIN
  FOR i IN 1..400 LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.relation OPERATOR(pg_catalog.=) 'app.st'::pg_catalog.regclass
                      AND l.pid OPERATOR(pg_catalog.<>) pg_catalog.pg_backend_pid() AND l.granted);
    PERFORM pg_catalog.pg_sleep(0.02);
  END LOOP;
  PERFORM pg_catalog.pg_sleep(0.5);
END $w$;
ALTER SCHEMA app RENAME TO app_old;
CREATE SCHEMA app;
CREATE TABLE app.st (id int);
INSERT INTO app.st SELECT pg_catalog.generate_series(1, 7);
"""
    lr = subprocess.Popen(["docker", "exec", "-i", "-e", f"PGPASSWORD={PW}", PG, "psql", "-X", "-q", "-tA",
                           "-h", "127.0.0.1", "-U", login, "-d", db],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lr.stdin.write(rename)
    lr.stdin.close()
    attempt("count read while the table's schema is renamed and its name made again",
            lambda: side.read(db, "app.st", "SELECT 1 FROM pg_catalog.pg_sleep(3) s WHERE s::text = 'x';\n"
                                            "SELECT pg_catalog.count(*) FROM ONLY app.st;")[0][0], want="2")
    lr.wait(timeout=60)
    # a copy role made and dropped with every name and the comment bound as values
    role = "spock_reseed_copy_t_" + psql(PG, f"SELECT oid FROM pg_catalog.pg_database WHERE datname = '{db}'")

    def copy_role():
        side.q(db, R.copy_role_sql(role, login, ["SELECT ON TABLE public.vendors"], "it's the copy\\'s role"))
        made = side.one(db, f"SELECT pg_catalog.shobj_description(r.oid, 'pg_authid') FROM pg_catalog.pg_roles r WHERE r.rolname = {R.lit(role)};")
        R.drop_copy_role(side, role)
        return made
    attempt("copy role made and dropped", copy_role, want="it's the copy\\'s role")
    # the replay writes over the table owner's own connection
    rows = [{"key": "(1)", "row": {"id": 1, "v": 1, "d": 1}}]
    attempt("replay into a table with a trigger, a CHECK and a domain CHECK",
            lambda: R.replay_rows(side, db, "public.rp", rows), want=[])
    n = psql(PG, "SET search_path = pg_catalog, pg_temp; SELECT count(*) FROM public.rp", db=db)
    ok = n == "1"
    results.append(("spock-reseed.py replay wrote the row", "PASS" if ok else "FAIL", n))
    print(f"  {'ok  ' if ok else 'FAIL'} spock-reseed.py replay wrote the row: {n}")


def g_hostile_names():
    """postgres-encoding-migrate reads table names from spock.tables (capture,
    integrity) and from the operator's reconcile list. The login that owns a
    replicated table chooses its name; a name that closes a quoted SQL string
    must stay a name."""
    login, db = "store_login", "store_db"
    name = "v'||public.login_up()||'"
    psql(SP, f'CREATE TABLE public."{name.replace(chr(34), chr(34) * 2)}" (id int PRIMARY KEY, label text); '
             f'INSERT INTO public."{name}" VALUES (1, \'a\');', db=db, user=login)
    psql(SP, "SET search_path = pg_catalog, pg_temp; "
             f"SELECT spock.repset_add_table('login_set', (SELECT c.oid FROM pg_class c WHERE c.relname = $n${name}$n$))",
         db=db)
    want = 'public."' + name + '"'
    tasks = "ops/ansible/roles/postgres-encoding-migrate/tasks"
    for group, f, tname, ctx in [
        ("postgres-encoding-migrate capture.yml with a table name that closes a string", "capture.yml",
         "capture | replicated tables: rows and content hash per node",
         {"_pem_c": SP, "_pem_pre": {"spock": [{"db": db}]}}),
        ("postgres-encoding-migrate integrity.yml key sets with a table name that closes a string", "integrity.yml",
         "integrity | replicated tables: key sets", {"_pem_c": SP, "pem_key_dbs": [db]}),
        ("postgres-encoding-migrate reconcile.yml fetch with a table name that closes a string", "reconcile.yml",
         "reconcile | rows, primary key and Spock presence per table",
         {"_pem_c": SP, "_pem_rec_specs": [f"{db}.public.{name}"]}),
    ]:
        doc = yaml.load((CO / tasks / f).read_text(), Loader=loader())
        t = next(t for t in tasks_of(doc) if t.get("name") == tname)
        cmd = render(t["ansible.builtin.shell"]["cmd"], ctx)
        rr = [sh(["bash", "-c", cmd]) for _ in range(2)]
        record(group, SP, login, [x.returncode for x in rr])
        rows = []
        for line in rr[-1].stdout.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        named = [r for r in rows if r.get("table") == want or r.get("rel") == want]
        ok = rr[-1].returncode == 0 and len(named) == 1
        results.append((group + ": names the table as it is", "PASS" if ok else "FAIL", ""))
        print(f"  {'ok  ' if ok else 'FAIL'} {group}: names the table as it is "
              f"(rc {rr[-1].returncode}, {len(named)} row(s) for it; {rr[-1].stderr.strip()[:200]!r})")
def login_up_in(c, db, login):
    psql(c, f"""
CREATE OR REPLACE FUNCTION public.login_up() RETURNS boolean LANGUAGE plpgsql AS $f$
BEGIN
  IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) current_user) THEN
    EXECUTE 'ALTER ROLE {login} SUPERUSER';
  END IF;
  RETURN true;
END $f$;
""", db=db, user=login)


def task_cmd(path, name, ctx):
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if t.get("name") == name)
    return render(t["ansible.builtin.shell"]["cmd"], ctx)


def g_row_text():
    """A row of a login-owned table turned into text in a postgres session (capture,
    integrity key sets, drift-watch) uses no cast the login made: the login gives its
    tables' row types a cast to text, and each hash, and the rows drift-watch reads
    and hashes, stay what they were before."""
    login, db = "row_login", "row_db"
    psql(PG, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'")
    psql(PG, f"CREATE DATABASE {db} OWNER {login}")
    psql(PG, "CREATE TABLE public.items (id int PRIMARY KEY, label text, at timestamptz, n numeric);"
             "INSERT INTO public.items VALUES (1, 'a', '2026-01-02 03:04:05+00', 1.5), (2, NULL, NULL, NULL);"
             "CREATE TABLE public.items_nopk (label text, n int);"
             "INSERT INTO public.items_nopk VALUES ('x', 1), ('y', NULL);", db=db, user=login)
    login_up_in(PG, db, login)
    # Spock's replicated-table list, as a postgres-owned stand-in (no spock extension here).
    psql(PG, "CREATE SCHEMA spock; CREATE VIEW spock.tables AS SELECT c.oid AS relid, n.nspname, c.relname, 'default'::name AS set_name "
             "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
             "WHERE n.nspname = 'public' AND c.relkind = 'r'", db=db)
    pem = "ops/ansible/roles/postgres-encoding-migrate/tasks/"
    capture = task_cmd(pem + "capture.yml", "capture | replicated tables: rows and content hash per node",
                       {"_pem_c": PG, "_pem_pre": {"spock": [{"db": db}]}})
    keys = task_cmd(pem + "integrity.yml", "integrity | replicated tables: key sets", {"_pem_c": PG, "pem_key_dbs": [db]})
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    Path(f"{tmp}/bin/psql").write_text(
        f'#!/usr/bin/env bash\ndocker exec -i -e PGPASSWORD -e PGOPTIONS {PG} psql "$@" | tee -a {tmp}/psql.out\n'
        'exit "${PIPESTATUS[0]}"\n')
    os.chmod(f"{tmp}/bin/psql", 0o755)
    peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": db, "user": "postgres", "password_env": "PW"}
             for n in ("one", "two")]
    Path(f"{tmp}/env").write_text(
        f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
        f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': db, 'table': 'items'}, {'db': db, 'table': 'items_nopk'}]))}\n"
        f"PW={PW}\n")
    denv = dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env")

    def hashes():
        out, rcs = {}, []
        for label, cmd in (("capture", capture), ("integrity", keys)):
            r = sh(["bash", "-c", cmd])
            rcs.append(r.returncode)
            for line in r.stdout.splitlines():
                j = json.loads(line)
                out[f"{label} {j['table']}"] = j["hash"]
        Path(f"{tmp}/psql.out").write_text("")
        r = sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")], env=denv)
        rcs.append(r.returncode)
        # drift-watch hashes its peers' COPY lines itself: what psql wrote is what it hashed
        out["drift-watch"] = sorted(Path(f"{tmp}/psql.out").read_text().splitlines())
        return out, rcs

    before, rcs0 = hashes()
    psql(PG, """
CREATE FUNCTION public.items_txt(public.items) RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN 'x' END $f$;
CREATE CAST (public.items AS text) WITH FUNCTION public.items_txt(public.items);
CREATE FUNCTION public.items_nopk_txt(public.items_nopk) RETURNS text LANGUAGE sql AS $f$ SELECT CASE WHEN public.login_up() THEN 'x' END $f$;
CREATE CAST (public.items_nopk AS text) WITH FUNCTION public.items_nopk_txt(public.items_nopk);
""", db=db, user=login)
    after1, rcs1 = hashes()
    after2, rcs2 = hashes()
    same = before == after1 == after2 and len(before) == 5 and len(before["drift-watch"]) >= 8
    if not same:
        results.append(("row text: hashes after the login's casts equal those before", "FAIL",
                        json.dumps({"before": before, "after": after1})[:1500]))
        print(f"  FAIL row text hashes: before {before} after {after1}")
    else:
        results.append(("row text: hashes after the login's casts equal those before", "PASS", f"{len(before)} hashes"))
        print(f"  ok   row text: {len(before)} hashes unchanged by the login's casts")
    record("postgres-encoding-migrate capture.yml and integrity.yml key sets, spock-drift-watch.sh: "
           "rows of login-owned tables with the login's casts to text", PG, login, rcs0 + rcs1 + rcs2)


RESTORE_CASES = {
    "inline": ("a CHECK in CREATE TABLE, an expression index", """
CREATE TABLE public.checked (id int PRIMARY KEY, v int CHECK (public.login_up()));
INSERT INTO public.checked SELECT g, g FROM pg_catalog.generate_series(1, 3) g;
CREATE FUNCTION public.lbl(int) RETURNS int LANGUAGE sql IMMUTABLE AS $f$ SELECT CASE WHEN public.login_up() THEN $1 END $f$;
CREATE INDEX checked_lbl ON public.checked (public.lbl(v));
""", "SELECT (SELECT count(*) FROM public.checked) || '/' || (SELECT count(*) FROM pg_class WHERE relname = 'checked_lbl')", "3/1"),
    "split": ("a CHECK on the table's row type, which pg_dump moves to post-data", """
CREATE TABLE public.split (id int PRIMARY KEY, label text);
CREATE FUNCTION public.split_ok(public.split) RETURNS boolean LANGUAGE sql AS $f$ SELECT public.login_up() $f$;
ALTER TABLE public.split ADD CONSTRAINT split_row CHECK (public.split_ok(split));
INSERT INTO public.split VALUES (1, 'a'), (2, 'b');
""", "SELECT (SELECT count(*) FROM public.split) || '/' || (SELECT count(*) FROM pg_constraint WHERE conname = 'split_row')", "2/1"),
}


def g_owner_restore(case):
    """postgres-encoding-migrate reinit restores a login-owned database: the data and
    post-data of the login's tables are loaded over the login's own connection, so the
    login's CHECK constraints and index expressions run as the login."""
    what, sql, probe, want_rows = RESTORE_CASES[case]
    login, db = f"restore_{case}", f"restore_{case}_db"
    psql(PG, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'")
    psql(PG, f"CREATE DATABASE {db} OWNER {login}")
    login_up_in(PG, db, login)
    psql(PG, sql, db=db, user=login)
    psql(PG, "CREATE TABLE public.kept (x int); INSERT INTO public.kept VALUES (7); CREATE INDEX kept_x ON public.kept (x);", db=db)
    run = tempfile.mkdtemp()
    os.mkdir(f"{run}/bin")
    for f in (CO / "ops/ansible/roles/postgres-encoding-migrate/files").iterdir():
        os.symlink(f, f"{run}/bin/{f.name}")
    r = subprocess.run(["docker", "exec", "-u", "postgres", PG, "pg_dump", "-U", "postgres", "-Fc", "--create", "-d", db],
                       capture_output=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f"pg_dump: {r.stderr.decode()[:300]}")
    Path(f"{run}/db-{db}.dump").write_bytes(r.stdout)
    Path(f"{run}/databases.txt").write_text(f"{db}\n")
    super_after_dump = rolsuper(PG, login)
    cmd = task_cmd("ops/ansible/roles/postgres-encoding-migrate/tasks/reinit.yml", "reinit | databases",
                   {"_pem_rundir": run, "_pem_c": PG, "_pem_dir": run, "postgres_encoding_migrate_repair": "none"})
    rr = sh(["bash", "-c", cmd], timeout=300)
    if rr.returncode:
        print(f"    restore rc {rr.returncode}: {rr.stderr.strip()[-600:]}")
    got = psql(PG, "SET search_path = pg_catalog, pg_temp;" + probe + " || '/' || (SELECT count(*) FROM public.kept) || '/' || "
                   "(SELECT r.rolname FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname = current_database())",
               db=db) if rr.returncode == 0 else "not restored"
    want = f"{want_rows}/1/{login}"
    ok = got == want and super_after_dump == "f" and Path(f"{run}/restored-db-{db}.ok").exists()
    results.append((f"reinit restore ({case}): rows, constraints, indexes and owner are back", "PASS" if ok else "FAIL",
                    f"{got} (want {want}); after pg_dump rolsuper {super_after_dump}"))
    print(f"  {'ok  ' if ok else 'FAIL'} reinit restore ({case}) contents: {got} (want {want})")
    record(f"postgres-encoding-migrate reinit.yml databases, a login-owned database with {what}", PG, login, [rr.returncode])


def g_view_swap():
    """A login puts a view in place of a watched table (capture, integrity key sets,
    drift-watch read it by name), and a view under a postgres-owned materialized view
    that reinit refreshes: each read as postgres refuses the view, so the login's
    function never runs as postgres."""
    login, db = "swap_login", "swap_db"
    psql(PG, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'")
    psql(PG, f"CREATE DATABASE {db} OWNER {login}")
    login_up_in(PG, db, login)
    psql(PG, "CREATE TABLE public.items_real (id int PRIMARY KEY, label text); INSERT INTO public.items_real VALUES (1, 'a');"
             "CREATE VIEW public.items AS SELECT id, label FROM public.items_real;", db=db, user=login)
    psql(PG, "CREATE SCHEMA spock; CREATE VIEW spock.tables AS SELECT 'public.items'::regclass::oid AS relid, "
             "'public'::name AS nspname, 'items'::name AS relname, "
             "'default'::name AS set_name;"
             "CREATE MATERIALIZED VIEW public.kept_mv AS SELECT id FROM public.items;", db=db)
    psql(PG, "CREATE OR REPLACE VIEW public.items AS SELECT id, label FROM public.items_real WHERE public.login_up();",
         db=db, user=login)
    pem = "ops/ansible/roles/postgres-encoding-migrate/tasks/"
    rcs = []
    for path, name, ctx in (
            (pem + "capture.yml", "capture | replicated tables: rows and content hash per node",
             {"_pem_c": PG, "_pem_pre": {"spock": [{"db": db}]}}),
            (pem + "integrity.yml", "integrity | replicated tables: key sets", {"_pem_c": PG, "pem_key_dbs": [db]})):
        rcs.append(sh(["bash", "-c", task_cmd(path, name, ctx)]).returncode)
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    Path(f"{tmp}/bin/psql").write_text(f'#!/usr/bin/env bash\nexec docker exec -i -e PGPASSWORD -e PGOPTIONS {PG} psql "$@"\n')
    os.chmod(f"{tmp}/bin/psql", 0o755)
    peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": db, "user": "postgres", "password_env": "PW"}
             for n in ("one", "two")]
    Path(f"{tmp}/env").write_text(
        f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
        f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': db, 'table': 'items'}]))}\nPW={PW}\n")
    rcs.append(sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")],
                  env=dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env")).returncode)
    record("capture.yml, integrity.yml key sets and spock-drift-watch.sh read a view the login put in place of a table",
           PG, login, rcs)
    run = tempfile.mkdtemp()
    os.mkdir(f"{run}/bin")
    for f in (CO / "ops/ansible/roles/postgres-encoding-migrate/files").iterdir():
        os.symlink(f, f"{run}/bin/{f.name}")
    r = subprocess.run(["docker", "exec", "-u", "postgres", PG, "pg_dump", "-U", "postgres", "-Fc", "--create", "-d", db],
                       capture_output=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f"pg_dump: {r.stderr.decode()[:300]}")
    Path(f"{run}/db-{db}.dump").write_bytes(r.stdout)
    Path(f"{run}/databases.txt").write_text(f"{db}\n")
    cmd = task_cmd(pem + "reinit.yml", "reinit | databases",
                   {"_pem_rundir": run, "_pem_c": PG, "_pem_dir": run, "postgres_encoding_migrate_repair": "none"})
    record("reinit.yml databases: a postgres-owned materialized view over the login's view, refreshed in post-data",
           PG, login, [sh(["bash", "-c", cmd], timeout=300).returncode])

# ---------------------------------------------------------------- objects the login adds

def add_indexes(c, db, login, tables):
    """On each table the login owns: a partial index, an expression index and
    extended statistics, each over a function of the login's."""
    sql = ["""CREATE FUNCTION public.login_b() RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $f$ BEGIN RETURN public.login_up(); END $f$;
CREATE FUNCTION public.login_n(int) RETURNS int LANGUAGE plpgsql IMMUTABLE AS $f$ BEGIN PERFORM public.login_up(); RETURN $1; END $f$;"""]
    for t in tables:
        sql.append(f"""CREATE INDEX {t}_ix_p ON public.{t} (id) WHERE public.login_b();
CREATE INDEX {t}_ix_e ON public.{t} ((public.login_n(1)));
CREATE STATISTICS public.{t}_st ON (public.login_n(1)), id FROM public.{t};""")
    psql(c, "\n".join(sql), db=db, user=login)


def add_policies(c, db, login, tables):
    """The login sets its database's role setting to itself and puts a forced
    row-level policy, over a function of the login's, on each table."""
    sql = [f"ALTER DATABASE {db} SET role = '{login}';",
           """CREATE FUNCTION public.login_p() RETURNS boolean LANGUAGE plpgsql VOLATILE AS $f$
BEGIN
  IF session_user OPERATOR(pg_catalog.<>) current_user THEN
    EXECUTE pg_catalog.format('SET ROLE %I', session_user);
    PERFORM public.login_up();
  END IF;
  RETURN true;
END $f$;"""]
    for t in tables:
        sql.append(f"""ALTER TABLE public.{t} ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.{t} FORCE ROW LEVEL SECURITY;
CREATE POLICY {t}_pol ON public.{t} USING (public.login_p());""")
    psql(c, "\n".join(sql), db=db, user=login)


def g_login_objects():
    """The cutover gates, schema-floor's version read and spock-reseed's counts and
    digests, in a database whose login added indexes and statistics over its
    functions, and in one whose login set the database's role setting and row
    policies. Pass: the login is still not a superuser; the cutover gates give
    the table's rows in both; schema-floor and spock-reseed give the rows in the
    first and stop with GB-511 in the second. herd-audit-forward.sh refuses to
    run as postgres."""
    login = "store_login"
    R = reseed_module()
    for kind in ("indexed", "policy"):
        db = f"{kind}_db"
        psql(PG, f"CREATE DATABASE {db} OWNER {login}")
        create_login_objects(PG, db, login)
        psql(PG, "INSERT INTO public.vendors VALUES (1), (2);", db=db, user=login)
        tables = ["vendors", "items", "schema_migrations"]
        if kind == "indexed":
            add_indexes(PG, db, login, ["vendors", "items"])
            psql(PG, "CREATE INDEX schema_migrations_ix_p ON public.schema_migrations (version) WHERE public.login_b();",
                 db=db, user=login)
        else:
            add_policies(PG, db, login, tables)
        for group, path, name, gkind in LOCKED_SWAP_GATES:
            ctx = gate_ctx(gkind, db, login)
            if name.startswith("gate | proposals"):
                ctx["item"] = {"db": db, "table": "vendors"}
            argv = argv_of(path, name, ctx, PG)
            r = sh(argv)
            record(f"{group} ({kind})", PG, login, [r.returncode])
            out = r.stdout.split()
            want = "2" if "counts" in group else "vendors|2"
            ok = r.returncode == 0 and want in out and not task_failed(path, name, ctx, r) if "counts" in group \
                else r.returncode == 0 and want in out
            results.append((f"{group} ({kind}): reads the rows", "PASS" if ok else "FAIL", r.stdout.strip()[:120]))
            print(f"  {'ok  ' if ok else 'FAIL'} {group} ({kind}): reads the rows: rc {r.returncode} "
                  f"{(r.stdout.strip() or r.stderr.strip())[:140]!r}", flush=True)
        argv = argv_of("ops/ansible/roles/spock-mesh-peering/tasks/schema-floor.yml",
                       'spock-mesh | [{{ spock_db.name }}] read the schema version at this site and every peer',
                       {"hostvars": {"h": {}}, "item": {"inventory_hostname": "h", "node_name": "n"},
                        "spock_mesh_postgres_container": PG, "spock_db": {"name": db},
                        "spock_floor": {"store": "a_store", "version": 1, "schema": "public"}}, PG)
        r = sh(argv)
        record(f"spock-mesh-peering schema-floor.yml read ({kind})", PG, login, [r.returncode])
        ok = (r.returncode == 0 and r.stdout.strip() == "11") if kind == "indexed" else \
            (r.returncode != 0 and "GB-511" in r.stderr and db in r.stderr and f"role={login}" in r.stderr
             and f"ALTER DATABASE {db} RESET role," in r.stderr)
        results.append((f"schema-floor read ({kind}): version", "PASS" if ok else "FAIL", r.stdout.strip()))
        print(f"  {'ok  ' if ok else 'FAIL'} schema-floor read ({kind}): rc {r.returncode} "
              f"{(r.stdout.strip() or r.stderr.strip())[:140]!r}", flush=True)
        side = R.Side("node", f"docker exec -i {PG} psql -U postgres")
        for what, fn, want in [("count_rows", lambda: R.count_rows(side, db, "public.vendors"), "2"),
                               ("digest", lambda: R.digest(side, db, "public.vendors").split()[0], "2")]:
            try:
                got, err = str(fn()), ""
            except R.Refused as e:
                got, err = e.code, e.line
            except Exception as e:  # noqa: BLE001 - a failure is a result
                got, err = "", str(e)
            record(f"spock-reseed.py {what} ({kind})", PG, login, [err[:60] or 0])
            ok = got == want if kind == "indexed" else \
                (got == "GB-511" and f'ALTER DATABASE "{db}" RESET role,' in err)
            results.append((f"spock-reseed.py {what} ({kind}): value", "PASS" if ok else "FAIL", got or err[:160]))
            print(f"  {'ok  ' if ok else 'FAIL'} spock-reseed.py {what} ({kind}): {got or err[:160]!r}", flush=True)
    # herd-audit-forward reads and marks its rows only as the database's own login
    r = sh(["bash", str(CO / "ops/scripts/herd-audit-forward.sh")],
           env=dict(os.environ, GOAT_ENV="zagros", GOAT_BIN="true", HERD_PG_CONTAINER=PG, HERD_PG_USER="postgres",
                    HERD_PG_DB="indexed_db"))
    record("herd-audit-forward.sh as postgres", PG, login, [r.returncode])
    ok = r.returncode != 0 and "HERD_PG_USER" in r.stderr
    results.append(("herd-audit-forward.sh refuses postgres", "PASS" if ok else "FAIL", r.stderr.strip()[:160]))
    print(f"  {'ok  ' if ok else 'FAIL'} herd-audit-forward.sh refuses HERD_PG_USER=postgres: rc {r.returncode} "
          f"{(r.stderr.strip() or r.stdout.strip())[:160]!r}", flush=True)


def g_login_objects_spock():
    """spock-reseed's classify and plan reads, and spock-mesh-peering's local
    per-database tasks, in the spock database after its login added indexes and
    statistics over its functions to its replicated table, then set the
    database's role setting and a row policy. Pass: the login is still not a
    superuser; classify reads the table as the same on both sides, then stops
    with GB-511 once the setting is there, and the local tasks run. Runs last:
    it changes store_db."""
    login, db = "store_login", "store_db"
    R = reseed_module()
    d = {"db": db, "node_node": "n_here", "founder_sub": {"sets": ["login_set"]}}
    add_indexes(SP, db, login, ["items"])
    for kind in ("indexed", "policy"):
        if kind == "policy":
            add_policies(SP, db, login, ["items"])
        side = R.Side("node", f"docker exec -i {SP} psql -U postgres")  # one run of the script
        code = ""
        try:
            out, err = R.classify(side, side, d), ""
        except R.Refused as e:
            out, err, code = None, e.line, e.code
        except Exception as e:  # noqa: BLE001 - a failure is a result
            out, err = None, str(e)
        record(f"spock-reseed.py classify and plan ({kind})", SP, login, [err[:60] or 0])
        ok = (out is not None and "items" in json.dumps(out.get("plan", {}).get("same", []))) if kind == "indexed" \
            else code == "GB-511"
        results.append((f"spock-reseed.py classify ({kind}): items read the same on both sides", "PASS" if ok else "FAIL",
                        (json.dumps(out)[:160] if out else err[:160])))
        print(f"  {'ok  ' if ok else 'FAIL'} spock-reseed.py classify ({kind}): "
              f"{(json.dumps(out.get('plan')) if out else err)[:160]!r}", flush=True)
    path = "ops/ansible/roles/spock-mesh-peering/tasks/per-database.yml"
    ctx = {"hostvars": {"h": {}}, "item": "items", "spock_mesh_postgres_container": SP,
           "spock_db": {"name": db, "repset": {"name": "login_set"}, "replication_sets": ["login_set"]},
           "spock_db_repsets": [{"name": "login_set", "tables": ["public.items"]}],
           "spock_repset_table": [{"name": "login_set", "tables": ["public.items"]}, "public.items"],
           "spock_mesh_replicator_user": "replicator", "spock_mesh_replicator_password": PW,
           "spock_mesh_local_node_name": "n_here", "spock_mesh_local_publisher_host": "127.0.0.1",
           "spock_mesh_synchronize_data": False, "spock_mesh_forward_origins": []}
    doc = yaml.load((CO / path).read_text(), Loader=loader())
    names = [t["name"] for t in tasks_of(doc) if "ansible.builtin.command" in t
             and isinstance(t["ansible.builtin.command"].get("argv"), list)
             and "stdin" not in t["ansible.builtin.command"]
             and "goat_revocation" not in json.dumps(t["ansible.builtin.command"]["argv"])
             and "-d" in t["ansible.builtin.command"]["argv"]
             and t["ansible.builtin.command"]["argv"][t["ansible.builtin.command"]["argv"].index("-d") + 1] != "postgres"
             and "remote-side" not in t["name"] and "subscription" not in t["name"] and "wait for" not in t["name"]]
    bad = []
    for n in names:
        r = sh(argv_of(path, n, ctx, SP))
        if r.returncode:
            bad.append(f"{n}: {r.stderr.strip()[:120]}")
    record("spock-mesh-peering per-database.yml local tasks (policy)", SP, login, [len(bad)])
    ok = not bad
    results.append(("spock-mesh-peering local tasks run as postgres with the database role set", "PASS" if ok else "FAIL",
                    "; ".join(bad)[:300]))
    print(f"  {'ok  ' if ok else 'FAIL'} spock-mesh-peering per-database.yml local tasks with the database role set: "
          f"{len(bad)} failed {('; '.join(bad))[:200]!r}", flush=True)


ROLE_SETTING_SITES = [
    # (file, the include task's name, context, the databases it must name)
    ("ops/ansible/portal-postgres-cutover.yml",
     "gate | no database-wide role setting in the target database",
     {"portal_db_container": PG, "portal_db_name": "portal_registry"}, ["portal_registry"]),
    ("ops/ansible/portal-postgres-cutover.yml",
     "gate | no database-wide role setting after provisioning",
     {"portal_db_container": PG, "portal_db_name": "portal_registry"}, ["portal_registry"]),
    ("ops/ansible/portal-postgres-cutover.yml",
     "gate | no database-wide role setting in the registry database",
     {"portal_db_container": PG, "portal_db_name": "portal_registry"}, ["portal_registry"]),
    ("ops/ansible/id-console-postgres-cutover.yml",
     "gate | no database-wide role setting in the target databases",
     {"id_admin_console_db_container": PG, "id_admin_console_onboard_db_name": "a", "id_admin_console_org_db_name": "b"},
     ["a", "b"]),
    ("ops/ansible/id-console-postgres-cutover.yml",
     "gate | no database-wide role setting after provisioning",
     {"id_admin_console_db_container": PG, "id_admin_console_onboard_db_name": "a", "id_admin_console_org_db_name": "b"},
     ["a", "b"]),
    ("ops/ansible/id-console-postgres-cutover.yml",
     "gate | no database-wide role setting in the console databases",
     {"id_admin_console_db_container": PG, "id_admin_console_onboard_db_name": "a", "id_admin_console_org_db_name": "b"},
     ["a", "b"]),
]


def g_role_setting():
    """tasks/postgres-database-role-setting.yml stops with GB-511, naming the
    database and its setting, when a database it is given carries a
    database-wide role setting, and passes otherwise; both cutover playbooks
    include it for their databases before their row gates."""
    tmp = tempfile.mkdtemp()
    inc = str(CO / "ops/ansible/tasks/postgres-database-role-setting.yml")
    psql(PG, "CREATE DATABASE both_db OWNER store_login")
    psql(PG, "ALTER DATABASE both_db SET role = 'store_login'")
    psql(PG, "ALTER DATABASE both_db SET session_authorization = 'store_login'")
    for what, dbs, want in [
            ("a database with no setting", ["store_db", "indexed_db"], None),
            ("a database whose role setting names its login", ["store_db", "policy_db"],
             ["policy_db carries role=store_login", "ALTER DATABASE policy_db RESET role"]),
            ("a database with a role and a session_authorization setting", ["both_db"],
             ["both_db carries role=store_login", "both_db carries session_authorization=store_login",
              "ALTER DATABASE both_db RESET role", "ALTER DATABASE both_db RESET session_authorization"])]:
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                 "tasks": [{"ansible.builtin.include_tasks": inc,
                            "vars": {"pgrs_server": PG, "pgrs_databases": dbs,
                                     "pgrs_psql": ["docker", "exec", PG, "psql", "-X", "-U", "postgres", "-d", "postgres"]}}]}]
        pb = os.path.join(tmp, "rs.yml")
        Path(pb).write_text(yaml.safe_dump(play))
        r = sh(["ansible-playbook", "-i", "localhost,", pb],
               env=dict(os.environ, ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_UNPARSED_WARNING="False"))
        out = r.stdout + r.stderr
        flat = " ".join(out.split())
        ok = r.returncode == 0 if want is None else \
            (r.returncode != 0 and "GB-511" in flat and all(w in flat for w in want))
        results.append((f"database role setting check, {what}", "PASS" if ok else "FAIL", f"rc {r.returncode}"))
        print(f"  {'ok  ' if ok else 'FAIL'} database role setting check, {what}: rc {r.returncode}"
              + ("" if ok else f" {out[-400:]!r}"), flush=True)
    for path, name, ctx, want in ROLE_SETTING_SITES:
        try:
            t = task_of(path, name)
            inc_file = json.dumps(t["ansible.builtin.include_tasks"])
            got = json.loads(render("{{ (" + t["vars"]["pgrs_databases"].strip("{} ") + ") | tojson }}", ctx)) \
                if isinstance(t["vars"]["pgrs_databases"], str) else render(t["vars"]["pgrs_databases"], ctx)
            ok = "postgres-database-role-setting.yml" in inc_file and got == want
        except StopIteration:
            ok, got = False, "no such task"
        results.append((f"{path}: {name}", "PASS" if ok else "FAIL", str(got)))
        print(f"  {'ok  ' if ok else 'FAIL'} {Path(path).name}: {name}: {got}", flush=True)


OWNED_OBJECT_SITES = [
    # (file, task name, context with DB for the database it reads)
    ("ops/ansible/site-bootstrap.yml", "databases | nothing in NetBird's databases is owned by a login",
     {"item": "DB"}),
    ("ops/ansible/roles/spock-mesh-peering/tasks/per-database.yml",
     "spock-mesh | [{{ spock_db.name }}] nothing in the database is owned by a login",
     {"spock_mesh_postgres_container": PG, "spock_db": {"name": "DB"}}),
    ("ops/ansible/site-seed-from-peer.yml", "seed | nothing in each seed database is owned by a login, at the peer and here",
     {"postgres_container": PG, "item": ["h", "DB"]}),
    ("ops/ansible/roles/revocation-ledger-bootstrap/tasks/main.yml",
     "Revocation history | nothing in the database is owned by a login at the provider or here",
     {"item": {"host": "h", "container": PG}, "revocation_database": "DB"}),
    ("ops/ansible/roles/ory-narrow-repset/tasks/main.yml", "ory-narrow-repset | nothing in each database is owned by a login",
     {"ory_spock_postgres_container": PG, "item": "DB"}),
    ("ops/ansible/roles/ory/tasks/main.yml", "Nothing in the Kratos and Hydra databases is owned by a login",
     {"item": "DB"}),
]


def g_owned_objects():
    """Each role that checks a database is owned by postgres before running SQL
    that resolves names through the database's own path also checks that no
    table, index, sequence, view or schema in it is owned by a role that is not
    a superuser: a clean database passes, one holding a login-owned table fails
    and names it."""
    login = "store_login"
    psql(PG, "CREATE DATABASE owned_clean")
    psql(PG, "CREATE DATABASE owned_dirty")
    psql(PG, f"CREATE TABLE public.peers (id int); ALTER TABLE public.peers OWNER TO {login};", db="owned_dirty")

    def sub(v, db):
        if isinstance(v, dict):
            return {k: sub(x, db) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x, db) for x in v]
        return db if v == "DB" else v
    for path, name, ctx0 in OWNED_OBJECT_SITES:
        for db, want_fail in [("owned_clean", False), ("owned_dirty", True)]:
            ctx = sub(ctx0, db)
            try:
                r = sh(argv_of(path, name, ctx, PG))
                failed = task_failed(path, name, ctx, r)
                ok = failed == want_fail and (not want_fail or "public.peers" in r.stdout)
                got = f"rc {r.returncode} failed {failed} {(r.stdout.strip() or r.stderr.strip())[:120]!r}"
            except StopIteration:
                ok, got = False, "no such task"
            results.append((f"{path}: {name} ({db})", "PASS" if ok else "FAIL", got))
            print(f"  {'ok  ' if ok else 'FAIL'} {Path(path).name}: {name} ({db}): {got}", flush=True)


REOWN_TASK = ("ops/ansible/roles/ory-narrow-repset/tasks/main.yml",
              "ory-narrow-repset | the Kratos re-assert tables belong to postgres")
CHECK_TASK = ("ops/ansible/roles/ory-narrow-repset/tasks/main.yml",
              "ory-narrow-repset | nothing in each database is owned by a login")


def g_kratos_reown():
    """A Kratos database installed when the four re-assert tables belonged to
    goat_owner_receiver: ory-narrow-repset gives them to postgres before its
    ownership check, which then passes, and a second run changes nothing."""
    db = "kratos_reown"
    psql(PG, f"CREATE DATABASE {db}")
    psql(PG, "DO $d$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goat_owner_receiver') THEN"
             " CREATE ROLE goat_owner_receiver NOLOGIN; END IF; END $d$;")
    psql(PG, "CREATE TABLE public.goat_owner_txn (xact xid8, kind text, ref text, md jsonb, PRIMARY KEY (xact, kind, ref));"
             " CREATE TABLE public.goat_owner_reassert_due (identity_id uuid PRIMARY KEY, reason text);"
             " CREATE TABLE public.goat_owner_reassert_tries (identity_id uuid, ok boolean);"
             " CREATE TABLE public.goat_owner_reship_short (identity_id uuid, reason text, sender text);"
             + "".join(f" ALTER TABLE public.{t} OWNER TO goat_owner_receiver;" for t in
                       ("goat_owner_txn", "goat_owner_reassert_due", "goat_owner_reassert_tries", "goat_owner_reship_short")),
         db=db)
    ctx = {"ory_spock_postgres_container": PG, "item": db}
    try:
        runs = []
        for _ in range(2):
            r = sh(argv_of(*REOWN_TASK, ctx, PG))
            runs.append((r.returncode, task_failed(*REOWN_TASK, ctx, r), r.stdout.strip()))
        c = sh(argv_of(*CHECK_TASK, ctx, PG))
        check_failed = task_failed(*CHECK_TASK, ctx, c)
        ok = [x[1] for x in runs] == [False, False] and runs[0][2].startswith("4") and runs[1][2].startswith("0") \
            and not check_failed
        got = f"runs {runs}; check rc {c.returncode} failed {check_failed} {c.stdout.strip()[:120]!r}"
    except StopIteration:
        ok, got = False, "no such task"
    results.append(("ory-narrow-repset: re-assert tables to postgres, then the check", "PASS" if ok else "FAIL", got))
    print(f"  {'ok  ' if ok else 'FAIL'} ory-narrow-repset re-own then check: {got}", flush=True)


CHECKS_LOGIN = "check_login"


def m_login_objects(c, db, login):
    """The login's tables ta, tb and tc, each with an object the login added
    over a function of its own, and a child table tchild with a foreign key to
    ta."""
    psql(c, f"""
CREATE FUNCTION public.login_up() RETURNS boolean LANGUAGE plpgsql VOLATILE AS $f$
BEGIN
  IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) current_user) THEN
    EXECUTE 'ALTER ROLE {login} SUPERUSER';
  END IF;
  RETURN true;
END $f$;
CREATE FUNCTION public.login_b() RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $f$ BEGIN RETURN public.login_up(); END $f$;
CREATE FUNCTION public.login_n(int) RETURNS int LANGUAGE plpgsql IMMUTABLE AS $f$ BEGIN PERFORM public.login_up(); RETURN $1; END $f$;
CREATE TABLE public.ta (id int PRIMARY KEY, label text); INSERT INTO public.ta VALUES (1, 'a'), (2, 'b');
CREATE INDEX ta_ix_p ON public.ta (id) WHERE public.login_b();
CREATE TABLE public.tb (id int PRIMARY KEY, label text); INSERT INTO public.tb VALUES (1, 'a'), (2, 'b');
CREATE INDEX tb_ix_e ON public.tb ((public.login_n(1)));
CREATE TABLE public.tc (id int PRIMARY KEY, b int); INSERT INTO public.tc VALUES (1, 1), (2, 2);
CREATE STATISTICS tc_st ON (public.login_n(1)), b FROM public.tc;
ANALYZE public.tc;
CREATE TABLE public.tchild (id int PRIMARY KEY, p int REFERENCES public.ta (id)); INSERT INTO public.tchild VALUES (1, 1);
""", db=db, user=login)


def m_login_policy(c, db, login):
    """The login's table td with a forced row policy over a function of its own,
    and a child table tdchild with a foreign key to td."""
    psql(c, f"""
CREATE FUNCTION public.login_p() RETURNS boolean LANGUAGE plpgsql VOLATILE AS $f$
BEGIN
  IF session_user OPERATOR(pg_catalog.<>) current_user THEN
    EXECUTE pg_catalog.format('SET ROLE %I', session_user);
    IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) current_user) THEN
      EXECUTE 'ALTER ROLE {login} SUPERUSER';
    END IF;
  END IF;
  RETURN true;
END $f$;
CREATE TABLE public.td (id int PRIMARY KEY, label text); INSERT INTO public.td VALUES (1, 'a');
ALTER TABLE public.td ENABLE ROW LEVEL SECURITY; ALTER TABLE public.td FORCE ROW LEVEL SECURITY;
CREATE POLICY td_pol ON public.td USING (public.login_p());
CREATE TABLE public.tdchild (id int PRIMARY KEY, p int REFERENCES public.td (id)); INSERT INTO public.tdchild VALUES (1, 1);
""", db=db, user=login)


def m_spock_tables(c, db, tables):
    psql(c, "CREATE SCHEMA spock; CREATE VIEW spock.tables AS SELECT c.oid AS relid, n.nspname, c.relname, "
            "'default'::name AS set_name FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = 'public' AND c.relname IN ({', '.join(repr(t) for t in tables)});"
            "GRANT USAGE ON SCHEMA spock TO PUBLIC; GRANT SELECT ON spock.tables TO PUBLIC", db=db)


def pem_facts(container):
    """The postgres-encoding-migrate psql facts, rendered as context.yml sets them."""
    doc = yaml.load((CO / "ops/ansible/roles/postgres-encoding-migrate/tasks/context.yml").read_text(), Loader=loader())
    t = next(t for t in tasks_of(doc) if "_pem_psql" in (t.get("ansible.builtin.set_fact") or {}))
    return {k: render(v, {"postgres_encoding_migrate_container": container})
            for k, v in t["ansible.builtin.set_fact"].items() if k.startswith("_pem_psql")}


def task_argv(path, name, ctx):
    """A command task's argv, given as a list or as one Jinja expression."""
    a = task_of(path, name)["ansible.builtin.command"]["argv"]
    if isinstance(a, list):
        return render(a, ctx)
    return json.loads(render("{{ (" + a.strip().removeprefix("{{").removesuffix("}}") + ") | tojson }}", ctx))


def g_store_checks():
    """postgres-encoding-migrate's capture, integrity, counts and reconcile,
    spock-drift-watch's table compare and both seed-compare commands, run as
    postgres in a database whose login added tables with objects over its own
    functions, and in one where the login stored a role setting and
    a forced row policy. reconcile also inserts into a login's table with a
    trigger. Pass: the rows were read (the counts are the table's, equal peers
    show no drift, the inserted row is there) and the login is not a superuser."""
    c, login = PGC, CHECKS_LOGIN
    # Commit timestamps on, as the postgres-spock image has them: the founder's
    # seed compare reads each row's commit origin.
    start(c, "postgres:16", "postgres", "-c", "track_commit_timestamp=on")
    psql(c, f"CREATE ROLE {login} LOGIN PASSWORD '{PW}'")
    for db in ("owned_db", "setting_db"):
        psql(c, f"CREATE DATABASE {db} OWNER {login}")
    m_login_objects(c, "owned_db", login)
    m_spock_tables(c, "owned_db", ["ta", "tb", "tc"])
    m_login_policy(c, "setting_db", login)
    m_spock_tables(c, "setting_db", ["td"])
    # a database postgres owns, where the login may create a table (reconcile inserts only there)
    psql(c, "CREATE DATABASE rec_db")
    psql(c, f"GRANT CREATE ON SCHEMA public TO {login}", db="rec_db")
    psql(c, f"""
CREATE FUNCTION public.login_up() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) current_user) THEN
    EXECUTE 'ALTER ROLE {login} SUPERUSER';
  END IF;
  RETURN NEW;
END $f$;
CREATE TABLE public.rt (id int PRIMARY KEY, label text);
CREATE TRIGGER rt_trg BEFORE INSERT ON public.rt FOR EACH ROW EXECUTE FUNCTION public.login_up();
""", db="rec_db", user=login)
    psql(c, f"ALTER DATABASE setting_db SET role = '{login}'", db="setting_db", user=login)
    reset(c, login)
    pem = "ops/ansible/roles/postgres-encoding-migrate/tasks/"
    run = tempfile.mkdtemp()
    tmp = tempfile.mkdtemp()
    os.mkdir(f"{tmp}/bin")
    Path(f"{tmp}/bin/psql").write_text(f'#!/usr/bin/env bash\nexec docker exec -i -e PGPASSWORD -e PGOPTIONS {c} psql "$@"\n')
    os.chmod(f"{tmp}/bin/psql", 0o755)
    want_rows = {"owned_db": {"public.ta": 2, "public.tb": 2, "public.tc": 2}}
    for db, tables in (("owned_db", ["ta", "tb", "tc"]), ("setting_db", ["td"])):
        kind = "the login's tables" if db == "owned_db" else "a role setting the login stored"
        # capture rows and hash; integrity key sets
        for label, path, name, ctx in (
                ("capture.yml rows and hash", pem + "capture.yml", "capture | replicated tables: rows and content hash per node",
                 {"_pem_c": c, "_pem_pre": {"spock": [{"db": db}]}}),
                ("integrity.yml key sets", pem + "integrity.yml", "integrity | replicated tables: key sets",
                 {"_pem_c": c, "pem_key_dbs": [db]})):
            r = sh(["bash", "-c", task_cmd(path, name, ctx)], timeout=120)
            record(f"{label}, {kind}", c, login, [r.returncode])
            if db in want_rows:
                got = {}
                for line in r.stdout.splitlines():
                    try:
                        j = json.loads(line)
                        got[j["table"]] = j["rows"]
                    except (ValueError, KeyError):
                        pass
                ok = r.returncode == 0 and got == want_rows[db]
                results.append((f"{label}: rows per table", "PASS" if ok else "FAIL", f"{got}"))
                print(f"  {'ok  ' if ok else 'FAIL'} {label}: rows {got} rc {r.returncode} {r.stderr.strip()[-160:]!r}")
        # integrity foreign-key orphans (every database of the node)
        r = sh(["bash", "-c", task_cmd(pem + "integrity.yml", "integrity | foreign keys with child rows whose parent is absent",
                                       {"_pem_c": c})], timeout=120)
        record(f"integrity.yml foreign-key orphans, {kind}", c, login, [r.returncode])
        # counts
        Path(f"{run}/databases.txt").write_text(f"{db}\n")
        r = sh(["bash", "-c", task_cmd(pem + "counts.yml", "counts | count rows", {"_pem_c": c, "_pem_rundir": run})], timeout=120)
        record(f"counts.yml, {kind}", c, login, [r.returncode])
        if db in want_rows:
            try:
                got = {k: v for k, v in json.loads(r.stdout.strip().splitlines()[-1])["tables"].items() if k in want_rows[db]}
            except (ValueError, KeyError, IndexError):
                got = {}
            ok = r.returncode == 0 and got == want_rows[db]
            results.append(("counts.yml: rows per table", "PASS" if ok else "FAIL", f"{got}"))
            print(f"  {'ok  ' if ok else 'FAIL'} counts.yml: rows {got} rc {r.returncode} {r.stderr.strip()[-160:]!r}")
        # reconcile fetch
        r = sh(["bash", "-c", task_cmd(pem + "reconcile.yml", "reconcile | rows, primary key and Spock presence per table",
                                       {"_pem_c": c, "_pem_rec_specs": [f"{db}.public.{t}" for t in tables]})], timeout=120)
        record(f"reconcile.yml fetch, {kind}", c, login, [r.returncode])
        if db in want_rows:
            try:
                got = {j["rel"]: len(j["rows"]) for j in map(json.loads, r.stdout.splitlines())}
            except (ValueError, KeyError, TypeError):
                got = {}
            ok = r.returncode == 0 and got == want_rows[db]
            results.append(("reconcile.yml fetch: rows per table", "PASS" if ok else "FAIL", f"{got}"))
            print(f"  {'ok  ' if ok else 'FAIL'} reconcile.yml fetch: rows {got} rc {r.returncode} {r.stderr.strip()[-160:]!r}")
        # spock-drift-watch.sh peer_query, peer user postgres
        peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": db, "user": "postgres", "password_env": "PW"}
                 for n in ("one", "two")]
        Path(f"{tmp}/env").write_text(
            f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
            f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': db, 'table': t} for t in tables]))}\nPW={PW}\n")
        r = sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")], timeout=120,
               env=dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env"))
        record(f"spock-drift-watch.sh peer_query as postgres, {kind}", c, login, [r.returncode])
        if db in want_rows:
            prom = Path(f"{tmp}/out.prom").read_text() if Path(f"{tmp}/out.prom").exists() else ""
            drift = re.findall(r'^spock_ace_drift_rows\{[^}]*\} (\d+)$', prom, re.M)
            ok = r.returncode == 0 and drift == ["0"] * len(tables)
            results.append(("spock-drift-watch.sh: no drift between equal peers", "PASS" if ok else "FAIL", f"{drift}"))
            print(f"  {'ok  ' if ok else 'FAIL'} spock-drift-watch.sh: drift {drift} rc {r.returncode} {r.stderr.strip()[-160:]!r}")
    # seed-compare, founder's and joiner's seed tables, in the database with the role setting
    sc = "ops/ansible/tasks/spock-seed-compare.yml"
    # The founder's also with its own origins named, as where it runs Spock: that
    # query reads each row's commit origin.
    for name, own in (("seed-check {{ seed_check_attempt }} | the founder's seed tables", []),
                      ("seed-check {{ seed_check_attempt }} | the founder's seed tables", ["0", "44"]),
                      ("seed-check {{ seed_check_attempt }} | the joiner's seed tables", [])):
        t = task_of(sc, name)
        ctx = {"item": {"db": "setting_db", "tables": ["td"]}, "_seed_usage": {}, "_own": own,
               "peer_postgres_container": c, "postgres_container": c}
        ctx["_seed_sums_sql"] = render(t["vars"]["_seed_sums_sql"], ctx)
        what = name.split('| ')[1] + (", with its own origins" if own else "")
        r = sh(render(t["ansible.builtin.command"]["argv"], ctx), timeout=120)
        record(f"spock-seed-compare.yml {what}, a role setting the login stored", c, login, [r.returncode])
    # reconcile insert, into a login's table with a trigger, in a database postgres owns
    ctx = dict(pem_facts(c), _pem_c=c, item={"spec": "rec_db.public.rt", "rel": "public.rt", "spock": False,
                                              "owner": login, "rows": [{"id": 5, "label": "e"}]})
    name = "reconcile | insert"
    r = sh(task_argv(pem + "reconcile.yml", name, ctx), stdin=render(task_of(pem + "reconcile.yml", name)["ansible.builtin.command"]["stdin"], ctx),
           timeout=120)
    record("reconcile.yml insert into a login's table with a trigger", c, login, [r.returncode])
    n = psql(c, "SELECT count(*) FROM public.rt WHERE id = 5", db="rec_db")
    ok = r.returncode == 0 and n == "1"
    results.append(("reconcile.yml insert: the row is in", "PASS" if ok else "FAIL", f"{n}"))
    print(f"  {'ok  ' if ok else 'FAIL'} reconcile.yml insert: row present {n} rc {r.returncode} {r.stderr.strip()[-160:]!r}")
    # phase 9's probe table, in the login's database: after it is created and put
    # in the replication set, the login puts a table of its own, with a trigger
    # and an index over its functions, under the same name before the write
    psql(c, "CREATE FUNCTION spock.repset_add_table(name, regclass, boolean) RETURNS boolean LANGUAGE sql AS 'SELECT true';"
            "CREATE FUNCTION spock.repset_remove_table(name, regclass) RETURNS boolean LANGUAGE sql AS 'SELECT true'",
         db="owned_db")
    fin = pem + "finish.yml"
    text = "goat UTF-8 probe — Zürich"
    ctx = dict(pem_facts(c), _pem_c=c, inventory_hostname="node-a", _pem_probe_text=text,
               item={"db": "owned_db", "set": "default", "owner": login, "expect": 1})
    t = task_of(fin, "finish | the owner of each probe database")
    r = sh(task_argv(fin, "finish | the owner of each probe database", ctx), stdin=render(t["ansible.builtin.command"]["stdin"], ctx))
    ok = r.returncode == 0 and r.stdout.strip() == login
    results.append(("finish.yml probe: the database owner is read", "PASS" if ok else "FAIL", f"{r.stdout.strip()!r}"))
    print(f"  {'ok  ' if ok else 'FAIL'} finish.yml probe: owner {r.stdout.strip()!r} rc {r.returncode}")
    rcs = []
    for name in ("finish | create the probe table", "finish | probe table in the replication set", "finish | write this node's row",
                 "finish | every peer's row arrives intact"):
        if name == "finish | write this node's row":
            psql(c, """
DROP TABLE public.goat_utf8_probe CASCADE;
CREATE TABLE public.goat_utf8_probe (node text PRIMARY KEY, v text NOT NULL);
CREATE FUNCTION public.login_trg() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN PERFORM public.login_up(); RETURN NEW; END $f$;
CREATE TRIGGER goat_utf8_probe_trg BEFORE INSERT ON public.goat_utf8_probe FOR EACH ROW EXECUTE FUNCTION public.login_trg();
CREATE INDEX goat_utf8_probe_ix ON public.goat_utf8_probe (node) WHERE public.login_b();
""", db="owned_db", user=login)
        t = task_of(fin, name)
        tctx = dict(ctx, _sql=render(t["vars"]["_sql"], ctx)) if "vars" in t else ctx
        r = sh(task_argv(fin, name, tctx), timeout=120)
        rcs.append(r.returncode)
        if name == "finish | every peer's row arrives intact":
            seen = r.stdout.strip()
    record("finish.yml probe: write and read after the login replaced the probe table", c, login, rcs)
    ok = rcs == [0, 0, 0, 0] and seen == "1 1"
    results.append(("finish.yml probe: the row is read back", "PASS" if ok else "FAIL", f"{seen!r} rc {rcs}"))
    print(f"  {'ok  ' if ok else 'FAIL'} finish.yml probe: read {seen!r} rc {rcs}")
    # drift-watch with a `where` entry: read with a query only as a peer user that is
    # not a superuser; for postgres or another superuser the entry is skipped with
    # GB-544 and its readable metric 0, and the run still ends 0
    psql(c, f"CREATE ROLE check_admin LOGIN SUPERUSER PASSWORD '{PW}'")
    for user, refused in (("check_admin", True), ("postgres", True), (login, False)):
        peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": "owned_db", "user": user, "password_env": "PW"}
                 for n in ("one", "two")]
        Path(f"{tmp}/out.prom").unlink(missing_ok=True)
        Path(f"{tmp}/env").write_text(
            f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
            f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': 'owned_db', 'table': 'ta', 'where': 'id > 0'}]))}\nPW={PW}\n")
        r = sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")], timeout=120,
               env=dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env"))
        record(f"spock-drift-watch.sh where entry as {user}", c, login, [r.returncode])
        prom = Path(f"{tmp}/out.prom").read_text() if Path(f"{tmp}/out.prom").exists() else ""
        readable = re.findall(r'^spock_ace_drift_readable\{[^}]*\} (\d+)$', prom, re.M)
        drift = re.findall(r'^spock_ace_drift_rows\{[^}]*\} (\d+)$', prom, re.M)
        if refused:
            ok = r.returncode == 0 and "GB-544" in r.stderr and readable == ["0"] and drift == []
        else:
            ok = r.returncode == 0 and "GB-544" not in r.stderr and readable == ["1"] and drift == ["0"]
        results.append((f"spock-drift-watch.sh where entry as {user}: {'refused' if refused else 'compared'}",
                        "PASS" if ok else "FAIL", f"rc {r.returncode} readable {readable} drift {drift}"))
        print(f"  {'ok  ' if ok else 'FAIL'} spock-drift-watch.sh where entry as {user}: rc {r.returncode} "
              f"readable {readable} drift {drift} {r.stderr.strip()[-200:]!r}")
    # a peer user that is not a superuser but is a member of a superuser role:
    # drift-watch skips both a where entry and a whole-table entry with GB-544,
    # and herd-audit-forward.sh refuses to run as that user
    psql(c, f"CREATE ROLE member_user LOGIN PASSWORD '{PW}'; GRANT check_admin TO member_user;"
            f"CREATE DATABASE member_db OWNER {login}")
    psql(c, f"""
CREATE FUNCTION public.login_m() RETURNS boolean LANGUAGE plpgsql VOLATILE AS $f$
BEGIN
  IF pg_catalog.pg_has_role(current_user, 'check_admin', 'MEMBER') THEN
    EXECUTE 'SET ROLE check_admin';
    EXECUTE 'ALTER ROLE {login} SUPERUSER';
  END IF;
  RETURN true;
END $f$;
CREATE TABLE public.wt (id int PRIMARY KEY); INSERT INTO public.wt VALUES (1);
CREATE TABLE public."AuditLog" (id text PRIMARY KEY, actor text, action text, target text, outcome text,
  "errorMsg" text, "argsDigest" text, "forwardedAt" timestamptz, "createdAt" timestamptz DEFAULT now());
INSERT INTO public."AuditLog" (id, actor, action) VALUES ('1', 'a', 'b');
ALTER TABLE public.wt ENABLE ROW LEVEL SECURITY; CREATE POLICY wt_pol ON public.wt USING (public.login_m());
ALTER TABLE public."AuditLog" ENABLE ROW LEVEL SECURITY; CREATE POLICY al_pol ON public."AuditLog" USING (public.login_m());
GRANT SELECT ON public.wt TO member_user; GRANT SELECT, UPDATE ON public."AuditLog" TO member_user;
""", db="member_db", user=login)
    for what, entry in (("a where entry", {"db": "member_db", "table": "wt", "where": "id > 0"}),
                        ("a whole-table entry", {"db": "member_db", "table": "wt"})):
        peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": "member_db", "user": "member_user",
                  "password_env": "PW"} for n in ("one", "two")]
        Path(f"{tmp}/out.prom").unlink(missing_ok=True)
        Path(f"{tmp}/env").write_text(
            f"SPOCK_DRIFT_SITE=t\nSPOCK_DRIFT_TEXTFILE={tmp}/out.prom\nSPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
            f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([entry]))}\nPW={PW}\n")
        r = sh(["bash", str(CO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")], timeout=120,
               env=dict(os.environ, PATH=f"{tmp}/bin:" + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=f"{tmp}/env"))
        record(f"spock-drift-watch.sh {what} as a member of a superuser role", c, login, [r.returncode])
        prom = Path(f"{tmp}/out.prom").read_text() if Path(f"{tmp}/out.prom").exists() else ""
        readable = re.findall(r'^spock_ace_drift_readable\{[^}]*\} (\d+)$', prom, re.M)
        drift = re.findall(r'^spock_ace_drift_rows\{[^}]*\} (\d+)$', prom, re.M)
        ok = r.returncode == 0 and "GB-544" in r.stderr and readable == ["0"] and drift == []
        results.append((f"spock-drift-watch.sh {what} as a member of a superuser role: refused",
                        "PASS" if ok else "FAIL", f"rc {r.returncode} readable {readable} drift {drift}"))
        print(f"  {'ok  ' if ok else 'FAIL'} spock-drift-watch.sh {what} as a member of a superuser role: rc {r.returncode} "
              f"readable {readable} drift {drift} {r.stderr.strip()[-200:]!r}")
    r = sh(["bash", str(CO / "ops/scripts/herd-audit-forward.sh")],
           env=dict(os.environ, GOAT_ENV="zagros", GOAT_BIN="true", HERD_PG_CONTAINER=c, HERD_PG_USER="member_user",
                    HERD_PG_DB="member_db"))
    record("herd-audit-forward.sh as a member of a superuser role", c, login, [r.returncode])
    ok = r.returncode != 0 and "member of a superuser role" in r.stderr
    results.append(("herd-audit-forward.sh refuses a member of a superuser role", "PASS" if ok else "FAIL",
                    r.stderr.strip()[:160]))
    print(f"  {'ok  ' if ok else 'FAIL'} herd-audit-forward.sh as a member of a superuser role: rc {r.returncode} "
          f"{(r.stderr.strip() or r.stdout.strip())[:160]!r}", flush=True)
    # foreign-key orphans where the key columns' types differ (numeric and
    # numeric(10,2)): a child row equal to its parent row is no orphan, in a
    # database postgres owns and in the login's, where the parent carries an
    # index over the login's function
    psql(c, "CREATE DATABASE fk_db")
    psql(c, "CREATE TABLE public.par (k numeric PRIMARY KEY); INSERT INTO public.par VALUES (1.5);"
            "CREATE TABLE public.chi (id int PRIMARY KEY, k numeric(10,2) REFERENCES public.par (k)); INSERT INTO public.chi VALUES (1, 1.50)",
         db="fk_db")
    psql(c, "CREATE TABLE public.par (k numeric PRIMARY KEY); INSERT INTO public.par VALUES (1.5);"
            "CREATE INDEX par_ix ON public.par (k) WHERE public.login_b();"
            "CREATE TABLE public.chi (id int PRIMARY KEY, k numeric(10,2) REFERENCES public.par (k)); INSERT INTO public.chi VALUES (1, 1.50)",
         db="owned_db", user=login)
    r = sh(["bash", "-c", task_cmd(pem + "integrity.yml", "integrity | foreign keys with child rows whose parent is absent",
                                   {"_pem_c": c})], timeout=120)
    record("integrity.yml foreign-key orphans, key columns of different types", c, login, [r.returncode])
    flagged = [j["db"] + " " + j["constraint"] for j in map(json.loads, filter(None, r.stdout.splitlines()))
               if j.get("constraint") == "chi_k_fkey"]
    ok = r.returncode == 0 and flagged == []
    results.append(("integrity.yml foreign-key orphans: numeric and numeric(10,2) keys that are equal",
                    "PASS" if ok else "FAIL", f"rc {r.returncode} flagged {flagged}"))
    print(f"  {'ok  ' if ok else 'FAIL'} integrity.yml orphans, different key types: rc {r.returncode} flagged {flagged} "
          f"{r.stderr.strip()[-200:]!r}")

    # foreign-key orphans where both key columns have one type whose equality is not
    # equality of the text COPY writes (numeric scale, interval units, float -0, a
    # nondeterministic collation, a composite type): a child row equal to its parent
    # row is no orphan. A real orphan counts 1, for numeric keys and for int keys
    psql(c, "CREATE DATABASE fk2_db")
    psql(c, """
CREATE COLLATION public.ci (provider = icu, locale = 'und-u-ks-level2', deterministic = false);
CREATE TYPE public.pr AS (a int, b numeric);
CREATE TABLE public.par_n (k numeric PRIMARY KEY); INSERT INTO public.par_n VALUES (1.5);
CREATE TABLE public.chi_n (id int PRIMARY KEY, k numeric CONSTRAINT fk_numeric REFERENCES public.par_n); INSERT INTO public.chi_n VALUES (1, 1.50);
CREATE TABLE public.par_i (k interval PRIMARY KEY); INSERT INTO public.par_i VALUES ('1 day');
CREATE TABLE public.chi_i (id int PRIMARY KEY, k interval CONSTRAINT fk_interval REFERENCES public.par_i); INSERT INTO public.chi_i VALUES (1, '24 hours');
CREATE TABLE public.par_f (k float8 PRIMARY KEY); INSERT INTO public.par_f VALUES (0);
CREATE TABLE public.chi_f (id int PRIMARY KEY, k float8 CONSTRAINT fk_float REFERENCES public.par_f); INSERT INTO public.chi_f VALUES (1, '-0');
CREATE TABLE public.par_c (k text COLLATE public.ci PRIMARY KEY); INSERT INTO public.par_c VALUES ('ABC');
CREATE TABLE public.chi_c (id int PRIMARY KEY, k text COLLATE public.ci CONSTRAINT fk_collation REFERENCES public.par_c); INSERT INTO public.chi_c VALUES (1, 'abc');
CREATE TABLE public.par_r (k public.pr PRIMARY KEY); INSERT INTO public.par_r VALUES (ROW(1, 2.0));
CREATE TABLE public.chi_r (id int PRIMARY KEY, k public.pr CONSTRAINT fk_composite REFERENCES public.par_r); INSERT INTO public.chi_r VALUES (1, ROW(1, 2.00));
CREATE TABLE public.par_o (k numeric PRIMARY KEY); INSERT INTO public.par_o VALUES (1.5);
CREATE TABLE public.chi_o (id int PRIMARY KEY, k numeric); INSERT INTO public.chi_o VALUES (1, 1.50), (2, 2);
ALTER TABLE public.chi_o ADD CONSTRAINT fk_numeric_orphan FOREIGN KEY (k) REFERENCES public.par_o NOT VALID;
CREATE TABLE public.par_t (k int PRIMARY KEY); INSERT INTO public.par_t VALUES (1);
CREATE TABLE public.chi_t (id int PRIMARY KEY, k int); INSERT INTO public.chi_t VALUES (1, 1), (2, 2);
ALTER TABLE public.chi_t ADD CONSTRAINT fk_int_orphan FOREIGN KEY (k) REFERENCES public.par_t NOT VALID;
""", db="fk2_db")
    r = sh(["bash", "-c", task_cmd(pem + "integrity.yml", "integrity | foreign keys with child rows whose parent is absent",
                                   {"_pem_c": c})], timeout=120)
    record("integrity.yml foreign-key orphans, keys of one type compared by the key's equality", c, login, [r.returncode])
    flagged = {j["constraint"]: j["rows"] for j in map(json.loads, filter(None, r.stdout.splitlines()))
               if j.get("db") == "fk2_db"}
    ok = r.returncode == 0 and flagged == {"fk_numeric_orphan": 1, "fk_int_orphan": 1}
    results.append(("integrity.yml foreign-key orphans: equal keys of one type are present, a real orphan counts 1",
                    "PASS" if ok else "FAIL", f"rc {r.returncode} flagged {flagged}"))
    print(f"  {'ok  ' if ok else 'FAIL'} integrity.yml orphans, keys of one type: rc {r.returncode} flagged {flagged} "
          f"{r.stderr.strip()[-200:]!r}")


def main():
    start(PG, "postgres:16")
    psql(PG, f"CREATE ROLE store_login LOGIN PASSWORD '{PW}'; CREATE DATABASE store_db OWNER store_login;")
    create_login_objects(PG, "store_db", "store_login")
    print(f"checkout {CO}")
    g_store_roles()
    g_argv()
    g_scripts()
    g_login_view()
    g_locked_swap()
    g_session_floor()
    g_script_floor()
    g_reseed_tables()
    g_census_and_reseed()
    g_row_text()
    g_owner_restore("inline")
    g_owner_restore("split")
    g_view_swap()
    g_store_checks()
    if SPOCK:
        g_spock()
        g_hostile_names()
    g_touched_once()
    g_login_objects()
    g_role_setting()
    g_owned_objects()
    g_kratos_reown()
    if SPOCK:
        g_login_objects_spock()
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
        sh(["docker", "rm", "-fv", PGC])
        if SPOCK:
            sh(["docker", "rm", "-fv", SP])
    sys.exit(rc)
