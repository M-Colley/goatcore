#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Queries run as postgres in a store database resolve names only from pg_catalog.

A store's login owns its database, so the login sets that database's search_path
and owns its public schema. Each command below runs psql as postgres in such a
database, or in one named by configuration, and so starts its session with
PGOPTIONS=-c search_path=pg_catalog,pg_temp.

Against one throwaway postgres:16 container this test:
  1. makes a login own a database, as goat-zenoh-portal-store does, and lets the
     login set the database's search_path to `public, pg_catalog`;
  2. runs each command's real argv, rendered from its task file, with the SQL
     argument replaced by SHOW search_path, and expects `pg_catalog, pg_temp`;
  3. runs the real SQL of the commands whose names a same-named public object
     could answer (a public pg_extension relation, a public xpath(), md5() or
     to_regclass() function that records each call), and expects the same result
     as in a database without those objects and no recorded call;
  4. runs the shell scripts that read every database (spock-forward-origins.sh,
     spock-drift-watch.sh, the spock-hub-directives.sh helper) the same way.

Needs docker and the postgres:16 image; PyYAML and Jinja2 (ansible-core brings
both). Each check prints ok or FAIL; exit 1 on any FAIL.

  python3 ops/ansible/tests/psql-search-path/test_psql_search_path.py
"""
from __future__ import annotations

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

REPO = Path(__file__).resolve().parents[4]
IMAGE = os.environ.get("PSQL_SEARCH_PATH_IMAGE", "postgres:16")
CONTAINER = f"psql-search-path-{os.getpid()}"
PASSWORD = "throwaway-test-only"
LOGIN = "store_login"
DB = "store_db"
WANT_PATH = "pg_catalog,pg_temp"


def shown_path(r: subprocess.CompletedProcess) -> str:
    """The search_path a SHOW printed, spaces removed; the stderr when none."""
    for line in r.stdout.splitlines():
        if "pg_" in line or "public" in line:
            return line.replace(" ", "").strip()
    return r.stderr.strip()

failures: list[str] = []


def say(ok: bool, what: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}{'' if ok else ': ' + detail}")
    if not ok:
        failures.append(what)


def sh(argv: list[str], stdin: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, text=True, capture_output=True, env=env, timeout=120)


def psql(sql: str, db: str = "postgres", user: str = "postgres") -> str:
    r = sh(["docker", "exec", "-i", "-e", f"PGPASSWORD={PASSWORD}", CONTAINER, "psql", "-X", "-q", "-tA",
            "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", user, "-d", db], stdin=sql)
    if r.returncode != 0:
        raise RuntimeError(f"setup SQL failed: {r.stderr.strip()}")
    return r.stdout.strip()


# ---------------------------------------------------------------- the database

def setup() -> None:
    r = sh(["docker", "run", "-d", "--name", CONTAINER, "-e", f"POSTGRES_PASSWORD={PASSWORD}", IMAGE])
    if r.returncode != 0:
        raise RuntimeError(f"docker run: {r.stderr.strip()}")
    for _ in range(60):
        if sh(["docker", "exec", CONTAINER, "pg_isready", "-U", "postgres", "-h", "127.0.0.1"]).returncode == 0:
            break
        time.sleep(1)
    else:
        raise RuntimeError("postgres did not become ready")
    time.sleep(1)
    psql(f"CREATE ROLE {LOGIN} LOGIN PASSWORD '{PASSWORD}';")
    for db in (DB, "kratos", "plain_db"):
        psql(f"CREATE DATABASE {db} OWNER {LOGIN};")
    # plain_db: the same tables, no same-named objects and the default path; the
    # reference each result is compared with.
    tables = """
        CREATE TABLE public.schema_migrations (version bigint PRIMARY KEY);
        INSERT INTO public.schema_migrations VALUES (3), (7);
        CREATE TABLE public.items (id int PRIMARY KEY, label text);
        INSERT INTO public.items VALUES (1, 'a'), (2, 'b');
        CREATE TABLE public.vendors (id int PRIMARY KEY);
        INSERT INTO public.vendors VALUES (1);
        CREATE TABLE public.name_lookups (name text);
        CREATE TABLE public.pg_extension (extname name);
        INSERT INTO public.pg_extension VALUES ('spock');
    """
    psql(tables, db="plain_db", user=LOGIN)
    for db in (DB, "kratos"):
        # As the login that owns the database: its own search_path, and public
        # objects named like the catalog objects the commands use. Each function
        # records that it was called, then answers as the catalog one would.
        psql(f"""
            ALTER DATABASE {db} SET search_path = public, pg_catalog;
            {tables}
            GRANT INSERT ON public.name_lookups TO PUBLIC;
            CREATE FUNCTION public.xpath(text, xml) RETURNS xml[] LANGUAGE sql AS
              $$ INSERT INTO public.name_lookups VALUES ('xpath'); SELECT pg_catalog.xpath($1, $2) $$;
            CREATE FUNCTION public.md5(text) RETURNS text LANGUAGE sql AS
              $$ INSERT INTO public.name_lookups VALUES ('md5'); SELECT pg_catalog.md5($1) $$;
            CREATE FUNCTION public.to_regclass(text) RETURNS regclass LANGUAGE sql AS
              $$ INSERT INTO public.name_lookups VALUES ('to_regclass'); SELECT 'pg_class'::pg_catalog.regclass $$;
        """, db=db, user=LOGIN)


def teardown() -> None:
    sh(["docker", "rm", "-fv", CONTAINER])


def lookups(db: str = DB) -> list[str]:
    out = psql("SELECT coalesce(string_agg(name, ',' ORDER BY name), '') FROM public.name_lookups", db=db)
    psql("TRUNCATE public.name_lookups", db=db)
    return [x for x in out.split(",") if x]


# ---------------------------------------------------------------- task argv

def loader():
    class L(yaml.SafeLoader):
        pass
    for tag in ("!unsafe", "!vault"):
        L.add_constructor(tag, lambda ld, node: ld.construct_scalar(node))
    return L


def tasks_of(doc):
    for t in doc or []:
        if not isinstance(t, dict):
            continue
        yield t
        for k in ("block", "rescue", "always", "tasks", "pre_tasks", "post_tasks"):
            yield from tasks_of(t.get(k))


def task(path: str, name: str) -> dict:
    doc = yaml.load((REPO / path).read_text(encoding="utf-8"), Loader=loader())
    for t in tasks_of(doc):
        if t.get("name") == name:
            return t
    raise LookupError(f"{path}: no task named {name!r}")


def play_vars(path: str) -> dict:
    doc = yaml.load((REPO / path).read_text(encoding="utf-8"), Loader=loader())
    return doc[0].get("vars", {})


ENV = jinja2.Environment(undefined=jinja2.StrictUndefined)
ENV.filters["quote"] = shlex.quote
ENV.filters["bool"] = lambda v: str(v).lower() in ("1", "true", "yes", "on")


def render(value, ctx: dict):
    if isinstance(value, str):
        return ENV.from_string(value).render(**ctx)
    return [render(v, ctx) for v in value]


def argv_of(path: str, name: str, ctx: dict) -> list[str]:
    t = task(path, name)
    body = t.get("ansible.builtin.command") or t.get("command")
    argv = render(body["argv"], ctx)
    # A literal container name in a task is the site's postgres-a; this test's
    # container stands in for it.
    return [CONTAINER if a == "postgres-a" else a for a in argv]


def shell_cmd(path: str, name: str, ctx: dict) -> str:
    """A shell task's command, rendered; Ansible runs it with /bin/bash -c."""
    t = task(path, name)
    body = t.get("ansible.builtin.shell") or t.get("shell")
    return render(body["cmd"] if isinstance(body, dict) else body, ctx)


def session_fn(cmd: str) -> str:
    """The one shell function a shell task opens every psql session through. A
    task with a psql outside it, or with more than one such function, is refused."""
    word = r"(?<![\w-])psql(?![\w-])"  # the command, not a container name that holds the word
    fns = re.findall(r"^[ \t]*(q\(\) \{.*" + word + r".*\})[ \t]*$", cmd, re.M)
    sessions = len(re.findall(word, cmd))
    if len(fns) != 1 or sessions != 1:
        raise ValueError(f"expected every psql session in one q() function, found {len(fns)} function(s) "
                         f"and {sessions} psql")
    return fns[0]


def with_sql(argv: list[str], sql: str) -> list[str]:
    """The argv with its -c SQL argument replaced."""
    out = list(argv)
    for i, a in enumerate(out):
        if a.startswith("-") and not a.startswith("--") and a.endswith("c") and i + 1 < len(out):
            out[i + 1] = sql
            return out
    raise ValueError("no -c argument")


def run(argv: list[str]) -> subprocess.CompletedProcess:
    return sh(argv)


# ---------------------------------------------------------------- the cases

def main() -> int:
    tmp = tempfile.mkdtemp()
    env_file = os.path.join(tmp, "pg.env")
    Path(env_file).write_text(f"PGPASSWORD={PASSWORD}\n")
    hv = {"h": {}}
    base = {"hostvars": hv, "item": {"inventory_hostname": "h", "node_name": "n", "publisher_host": "h",
                                     "site_id": "s", "db": DB, "table": "vendors"},
            "spock_mesh_postgres_container": CONTAINER,
            "spock_db": {"name": DB, "repset": {"name": "r"}, "replication_sets": ["r"]},
            "spock_db_repsets": [{"name": "r", "tables": ["public.vendors"]}],
            "spock_repset_table": [{"name": "r", "tables": ["public.vendors"]}, "public.vendors"],
            # schema-floor.yml reads one store's schema_migrations, here in public
            "spock_floor": {"store": "a_store", "version": 1, "schema": "public"},
            "spock_mesh_replicator_user": "r", "spock_mesh_local_node_name": "n",
            "spock_mesh_local_publisher_host": "h", "spock_mesh_replicator_password": "p",
            "spock_mesh_synchronize_data": False, "spock_mesh_forward_origins": [],
            "spock_mesh_replicating_timeout_seconds": 1, "spock_mesh_replicating_poll_interval_seconds": 1}

    print("SHOW search_path through each command's real argv, in a database its login owns")
    show = []
    for name in [
        'spock-mesh | [{{ spock_db.name }}] install the spock extension',
        'spock-mesh | [{{ spock_db.name }}] grant spock-schema permissions to replicator',
        'spock-mesh | [{{ spock_db.name }}] ensure local Spock node {{ spock_mesh_local_node_name }} exists',
        'spock-mesh | [{{ spock_db.name }}] self-heal local node interface host if it drifted from {{ spock_mesh_local_publisher_host }}',
        'spock-mesh | [{{ spock_db.name }}] ensure each named repset exists',
        'spock-mesh | [{{ spock_db.name }}] curate repset membership per-table',
        'spock-mesh | [{{ spock_db.name }}] remote-side: install the spock extension on each peer',
        'spock-mesh | [{{ spock_db.name }}] remote-side: ensure spock-schema grants for replicator on each peer',
        'spock-mesh | [{{ spock_db.name }}] remote-side: ensure peer node exists (idempotent precondition)',
        'spock-mesh | [{{ spock_db.name }}] remote-side: ensure each named repset exists on each peer (precondition for local pull)',
        'spock-mesh | [{{ spock_db.name }}] local-side: ensure subscription pulling FROM each peer',
        'spock-mesh | [{{ spock_db.name }}] remote-side: ensure subscription pulling FROM local site',
        'spock-mesh | [{{ spock_db.name }}] wait for local subs to report `replicating`',
        'spock-mesh | [{{ spock_db.name }}] wait for remote-side subs to report `replicating`',
    ]:
        show.append(("ops/ansible/roles/spock-mesh-peering/tasks/per-database.yml", name, base))
    show += [
        ("ops/ansible/roles/spock-mesh-peering/tasks/schema-floor.yml",
         'spock-mesh | [{{ spock_db.name }}] read the schema version at this site and every peer', base),
        ("ops/ansible/roles/goat-zenoh-portal-store/tasks/postgres-db.yml",
         "goat-zenoh-portal-store | postgres — the database does not carry the spock extension",
         {"portal_pg_env": {"path": env_file}, "portal_db_container": CONTAINER, "portal_db_database": DB}),
        ("ops/ansible/roles/id-admin-console-store/tasks/postgres-db.yml",
         "id-admin-console-store | postgres — neither database carries the spock extension",
         {"idac_pg_env": {"path": env_file}, "id_admin_console_db_container": CONTAINER, "item": DB}),
        ("ops/ansible/roles/observability/tasks/main.yml",
         "Grant USAGE + SELECT on spock schema to 'monitoring' (best-effort)",
         {"postgres_superuser_password": PASSWORD, "item": DB, "pg_monitoring_role": "monitoring"}),
        ("ops/ansible/roles/admit-audit/tasks/pg-role.yml",
         "Grant SELECT on public.peers to 'admit_audit' (best-effort)",
         {"admit_audit_pg_env": {"path": env_file}, "pg_admit_audit_db": DB, "pg_admit_audit_role": "admit_audit"}),
        ("ops/ansible/roles/operator-idp-postgres/tasks/main.yml", "Smoke — verify operator_idp app user can connect",
         {"operator_idp_pg_env": {"path": env_file}, "operator_idp_pg_container_name": CONTAINER,
          "operator_idp_pg_app_user": "postgres"}),
    ]
    portal_vars = {"portal_db_container": CONTAINER, "portal_db_name": DB, "portal_db_user": LOGIN, "item": "vendors"}
    console_vars = {"id_admin_console_db_container": CONTAINER, "id_admin_console_db_user": LOGIN, "item": {"db": DB, "table": "vendors"}}
    # The cutover row gates are shell tasks: every psql session in each one goes
    # through its q() function, which is run with SHOW search_path.
    show_shell = [
        ("ops/ansible/portal-postgres-cutover.yml", "gate | rows already in the target database",
         dict(portal_vars, gzpc_rows_sql="")),
        ("ops/ansible/portal-postgres-cutover.yml", "gate | vendors, topics and slots in Postgres now", portal_vars),
        ("ops/ansible/id-console-postgres-cutover.yml", "gate | rows already in an existing target database",
         {"id_admin_console_db_container": CONTAINER, "item": DB, "idcc_rows_sql": ""}),
        ("ops/ansible/id-console-postgres-cutover.yml", "gate | proposals and orgs in Postgres now", console_vars),
    ]
    for path, name, ctx in show_shell:
        try:
            fn = session_fn(shell_cmd(path, name, ctx))
            r = sh(["bash", "-c", fn + '\nq -tA -c "SHOW search_path"'])
            got = shown_path(r)
            say(r.returncode == 0 and got == WANT_PATH, f"{path}: {render(name, ctx)}", f"search_path {got!r}")
        except Exception as e:  # noqa: BLE001 - a case that cannot run is a failure
            say(False, f"{path}: {name}", str(e))
    for path, name, ctx in show:
        try:
            argv = argv_of(path, name, ctx)
            r = run(with_sql(argv, "SHOW search_path"))
            got = shown_path(r)
            say(r.returncode == 0 and got == WANT_PATH, f"{path}: {render(name, ctx)}", f"search_path {got!r}")
        except Exception as e:  # noqa: BLE001 - a case that cannot run is a failure
            say(False, f"{path}: {name}", str(e))

    print("the postgres-encoding-migrate psql commands")
    ctx = {"postgres_encoding_migrate_container": CONTAINER}
    doc = yaml.load((REPO / "ops/ansible/roles/postgres-encoding-migrate/tasks/context.yml").read_text(), Loader=loader())
    pem = next(t for t in tasks_of(doc) if "_pem_psql" in (t.get("ansible.builtin.set_fact") or {}))
    pem_psql = render(pem["ansible.builtin.set_fact"]["_pem_psql"], ctx)
    r = run(pem_psql + ["-d", DB, "-tAc", "SHOW search_path"])
    say(shown_path(r) == WANT_PATH, "context.yml: _pem_psql", f"search_path {shown_path(r)!r}")
    tasks_dir = REPO / "ops/ansible/roles/postgres-encoding-migrate/tasks"
    arrays = 0
    for f in sorted(tasks_dir.glob("*.yml")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            m = re.match(r"\s*(P=\(docker exec .*psql .*\))\s*$", line)
            if not m or " -d " in m.group(1):
                continue
            arrays += 1
            array = ENV.from_string(m.group(1)).render(_pem_c=CONTAINER)
            r = sh(["bash", "-c", array + f' && "${{P[@]}}" -d {DB} -c "SHOW search_path"'])
            say(shown_path(r) == WANT_PATH, f"{f.name}:{n}: P=(...)", f"search_path {shown_path(r)!r}")
        # the replicated-table listings: a psql command of their own over "$d"
        text = f.read_text()
        for m in re.finditer(r'oids=\$\((docker exec [^\n]*\\\n\s*psql [^\n]*-d "\$d" \\\n\s*)-c "[^"\n]*" </dev/null\)', text):
            arrays += 1
            n = text.count("\n", 0, m.start()) + 1
            cmd = ENV.from_string(m.group(1)).render(_pem_c=CONTAINER)
            r = sh(["bash", "-c", f'd={DB}; {cmd}-c "SHOW search_path"'])
            say(shown_path(r) == WANT_PATH, f"{f.name}:{n}: the replicated-table listing", f"search_path {shown_path(r)!r}")
    say(arrays >= 8, "every psql array and listing without a database was read", f"{arrays} read")

    print("the commands' own SQL: same result as in a plain database, no public object answered")
    gz = play_vars("ops/ansible/portal-postgres-cutover.yml")["gzpc_rows_sql"]
    for path, name, ctx, sql_override in [
        ("ops/ansible/roles/goat-zenoh-portal-store/tasks/postgres-db.yml",
         "goat-zenoh-portal-store | postgres — the database does not carry the spock extension",
         {"portal_pg_env": {"path": env_file}, "portal_db_container": CONTAINER, "portal_db_database": DB}, None),
        ("ops/ansible/roles/spock-mesh-peering/tasks/schema-floor.yml",
         'spock-mesh | [{{ spock_db.name }}] read the schema version at this site and every peer', base, None),
    ]:
        try:
            argv = argv_of(path, name, ctx)
            got = run(argv)
            ref = run([("plain_db" if a == DB else a) for a in argv])
            seen = lookups()
            ok = got.returncode == 0 and got.stdout == ref.stdout and not seen
            say(ok, f"{path}: {render(name, ctx)}",
                f"rc {got.returncode}, {got.stdout.strip()!r} vs {ref.stdout.strip()!r}, public objects answered: {seen}")
        except Exception as e:  # noqa: BLE001
            say(False, f"{path}: {name}", str(e))

    # The cutover row gates, run whole as Ansible runs them (bash -c), in the
    # login's database and in plain_db.
    for path, name, ctx in [
        ("ops/ansible/portal-postgres-cutover.yml", "gate | rows already in the target database",
         dict(portal_vars, gzpc_rows_sql=gz)),
        ("ops/ansible/portal-postgres-cutover.yml", "gate | vendors, topics and slots in Postgres now", portal_vars),
    ]:
        try:
            got = sh(["bash", "-c", shell_cmd(path, name, ctx)])
            ref = sh(["bash", "-c", shell_cmd(path, name, dict(ctx, portal_db_name="plain_db"))])
            seen = lookups()
            ok = got.returncode == 0 and ref.returncode == 0 and got.stdout.strip() != "" and got.stdout == ref.stdout and not seen
            say(ok, f"{path}: {render(name, ctx)}",
                f"rc {got.returncode}/{ref.returncode}, {got.stdout.strip()!r} vs {ref.stdout.strip()!r}, "
                f"public objects answered: {seen}")
        except Exception as e:  # noqa: BLE001
            say(False, f"{path}: {name}", str(e))

    print("the scripts that read every database")
    script = REPO / "ops/ansible/roles/spock-forward-origins-check/files/spock-forward-origins.sh"
    r = sh(["bash", str(script), "list", CONTAINER])
    seen = lookups()
    say(r.returncode == 0 and not seen, "spock-forward-origins.sh list",
        f"rc {r.returncode} {r.stderr.strip()!r}, public objects answered: {seen}")

    hub = (REPO / "ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh").read_text()
    m = re.search(r"^spock_sql\(\) \{.*?^\}", hub, re.S | re.M)
    if not m:
        say(False, "spock-hub-directives.sh spock_sql", "no spock_sql() helper")
    else:
        r = sh(["bash", "-c", f'{m.group(0)}\nspock_sql {DB} "SHOW search_path"'],
               env=dict(os.environ, HUB_DIRECTIVES_POSTGRES=CONTAINER))
        say(shown_path(r) == WANT_PATH, "spock-hub-directives.sh spock_sql", f"search_path {shown_path(r)!r}")

    # drift-watch connects over TCP with psql on the host; a stand-in psql runs
    # the container's, passing the session's PGOPTIONS and password through.
    bindir = os.path.join(tmp, "bin")
    os.mkdir(bindir)
    stand_in = os.path.join(bindir, "psql")
    Path(stand_in).write_text(
        "#!/usr/bin/env bash\n"
        f'exec docker exec -i -e PGPASSWORD -e PGOPTIONS {CONTAINER} psql "$@"\n')
    os.chmod(stand_in, 0o755)
    textfile = os.path.join(tmp, "drift.prom")
    peers = [{"name": n, "host": "127.0.0.1", "port": 5432, "dbname": DB, "user": "postgres", "password_env": "PW"}
             for n in ("one", "two")]
    env_drift = os.path.join(tmp, "drift.env")
    Path(env_drift).write_text(
        f"SPOCK_DRIFT_SITE=test\nSPOCK_DRIFT_TEXTFILE={shlex.quote(textfile)}\n"
        f"SPOCK_DRIFT_PEERS={shlex.quote(json.dumps(peers))}\n"
        f"SPOCK_DRIFT_TABLES={shlex.quote(json.dumps([{'db': DB, 'table': 'items'}]))}\n"
        f"PW={PASSWORD}\n")
    r = sh(["bash", str(REPO / "ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh")],
           env=dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], SPOCK_DRIFT_ENV_FILE=env_drift))
    prom = Path(textfile).read_text() if os.path.exists(textfile) else ""
    seen = lookups()
    say(r.returncode == 0 and f'db="{DB}",table_pair="one-vs-two/items"}} 0' in prom and not seen,
        "spock-drift-watch.sh: a watched table in a database its login owns",
        f"rc {r.returncode} {r.stderr.strip()[-200:]!r}, public objects answered: {seen}")

    print(f"psql-search-path: {'FAILED, ' + str(len(failures)) + ' check(s)' if failures else 'passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        setup()
        rc = main()
    except Exception as e:  # noqa: BLE001 - setup failure is a failed run
        print(f"psql-search-path: {e}", file=sys.stderr)
        rc = 2
    finally:
        teardown()
    sys.exit(rc)
