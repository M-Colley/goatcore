#!/usr/bin/env python3
"""Exercise actual guard SQL against populated, isolated PostgreSQL databases.

This verifies SQL migration and replica-trigger behavior, not Spock transport.
No host mounts, network, published ports or production credentials are used.

Default substrate is a throwaway postgres:16 container. With PG_BINDIR set to
a directory holding initdb/pg_ctl/psql, a temporary local cluster on a Unix
socket is used instead, and the container-only helper check is skipped.
"""

from pathlib import Path
import os
import shutil
import subprocess
import json
import tempfile
import sys
import time
import uuid


GUARDS = Path(__file__).resolve().parents[2] / "revocation-guard"
IMAGE = "postgres:16@sha256:ca0bd484cb98bf4b24eb1010e73fb3fcbd6714d240fbc1a10eea5b7dbecb641d"
IDENTITY = "00000000-0000-4000-8000-000000000001"
ACTIVE = "00000000-0000-4000-8000-000000000002"


def main():
    name = "revocation-rollout-" + uuid.uuid4().hex[:12]
    bindir = os.environ.get("PG_BINDIR")
    cluster = Path(tempfile.mkdtemp(prefix="rr-")) if bindir else None

    def docker(*args, **kwargs):
        return subprocess.run(
            ["docker", *args], text=True, capture_output=True, timeout=60, **kwargs
        )

    def psql(database, statement):
        if cluster:
            return subprocess.run(
                [str(Path(bindir) / "psql"), "-X", "-h", str(cluster), "-p", "5432", "-U", "postgres",
                 "-d", database, "-v", "ON_ERROR_STOP=1", "-tAXq"],
                input=statement, text=True, capture_output=True, timeout=60,
            )
        return docker(
            "exec", "-i", name, "psql", "-X", "-U", "postgres", "-d", database,
            "-v", "ON_ERROR_STOP=1", "-tAXq", input=statement,
        )

    def psql_background(database, statement):
        if cluster:
            argv = [str(Path(bindir) / "psql"), "-X", "-h", str(cluster), "-p", "5432", "-U", "postgres",
                    "-d", database, "-v", "ON_ERROR_STOP=1", "-tAXq"]
        else:
            argv = ["docker", "exec", "-i", name, "psql", "-X", "-U", "postgres", "-d", database,
                    "-v", "ON_ERROR_STOP=1", "-tAXq"]
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        proc.stdin.write(statement)
        proc.stdin.close()
        return proc

    def sql(database, statement, fail=False):
        result = psql(database, statement)
        if fail:
            assert result.returncode != 0, "incompatible schema unexpectedly accepted"
        else:
            assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout.strip()

    def check(database, expression, message):
        assert sql(database, "SELECT " + expression + ";") == "t", message

    def wait_sleeping(database):
        # The background session has run the statements before its pg_sleep,
        # and holds their locks, once pg_sleep is active in another backend.
        for _ in range(120):
            if sql(database, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                             "AND state = 'active' AND query LIKE '%pg_sleep%' AND pid <> pg_backend_pid();") == "1":
                return
            time.sleep(0.25)
        raise AssertionError("the background transaction never reached its pg_sleep")

    def start_container():
        result = docker(
            "run", "-d", "--rm", "--name", name, "--network", "none", "--read-only",
            "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,nodev",
            "--tmpfs", "/var/run/postgresql:rw,nosuid,nodev", "--tmpfs", "/tmp:rw,nosuid,nodev",
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMAGE,
        )
        assert result.returncode == 0, result.stderr
        for _ in range(60):
            # TCP distinguishes the final server from entrypoint's temporary
            # Unix-socket-only initialization server.
            if docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres").returncode == 0:
                return
            time.sleep(0.25)
        raise AssertionError("fixture PostgreSQL never became ready")

    guards = {kind: (GUARDS / (kind + ".sql")).read_text() for kind in ("netbird", "kratos", "hydra")}
    try:
        if cluster:
            run = lambda *a: subprocess.run([str(Path(bindir) / a[0]), *a[1:]], text=True,
                                            capture_output=True, timeout=60)
            result = run("initdb", "-D", str(cluster / "data"), "-U", "postgres", "-A", "trust")
            assert result.returncode == 0, result.stderr
            result = run("pg_ctl", "-D", str(cluster / "data"), "-w", "-l", str(cluster / "log"), "-o",
                         f"-c listen_addresses='' -c unix_socket_directories={cluster} -p 5432", "start")
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            start_container()

        for database in ("fixture_nb", "fixture_kr", "fixture_bad", "fixture_nb_peer", "fixture_kr_peer", "kratos",
                         "fixture_nb_role", "fixture_kr_group", "fixture_kr_sess", "fixture_hy_consent", "fixture_nb_subj", "fixture_nb_hold", "fixture_nb_hold_fk",
                         "fixture_kr_rebuild"):
            sql("postgres", "CREATE DATABASE " + database + ";")
        sql("fixture_nb", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, blocked boolean NOT NULL DEFAULT false);
            CREATE TABLE peers(id text PRIMARY KEY, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            INSERT INTO setup_keys VALUES ('legacy-key',true),('active-key',false);
            INSERT INTO users VALUES ('legacy-user',true),('active-user',false);
            INSERT INTO peers VALUES ('legacy-peer','legacy-user',false),('active-peer','active-user',false);
        """)
        schema = """
            CREATE TABLE identities(id uuid PRIMARY KEY,state text NOT NULL,state_changed_at timestamptz);
            CREATE TABLE sessions(id text PRIMARY KEY,identity_id uuid);
        """
        sql("fixture_kr", schema + f"""
            INSERT INTO identities VALUES ('{IDENTITY}','inactive',now()),('{ACTIVE}','active',now());
            INSERT INTO sessions VALUES ('legacy-session','{IDENTITY}'),('active-session','{ACTIVE}');
        """)

        sql("fixture_nb", guards["netbird"])
        sql("fixture_kr", guards["kratos"])
        check("fixture_nb", "count(*)=2 FROM goat_revocations", "existing NetBird revocations not backfilled")
        check("fixture_kr", "count(*)=1 FROM goat_revocations", "existing inactive identity not backfilled")
        for database in ("fixture_nb", "fixture_kr"):
            check(database, "bool_and(at='-infinity'::timestamptz AND actor='guard-backfill') FROM goat_revocations",
                  "historical state must not outrank an explicit decision")
        check("fixture_kr", "count(*)=1 AND min(id)='active-session' FROM sessions", "session cleanup affected wrong identity")
        check("fixture_nb", "NOT peer_status_login_expired FROM peers WHERE id='active-peer'", "active bystander changed")
        print("PASS populated rollout: prior revocations captured, sessions cut, active rows retained", flush=True)

        for database, kind in (("fixture_nb", "netbird"), ("fixture_kr", "kratos")):
            sql(database, guards[kind])
        check("fixture_nb", "count(*)=2 FROM goat_revocations", "NetBird reinstall duplicated history")
        check("fixture_kr", "count(*)=1 FROM goat_revocations", "Kratos reinstall duplicated history")
        sql("fixture_nb", """
            SET session_replication_role=replica;
            UPDATE setup_keys SET revoked=false WHERE id='legacy-key';
            UPDATE users SET blocked=false WHERE id='legacy-user';
            UPDATE peers SET peer_status_login_expired=false WHERE id='legacy-peer';
            SET session_replication_role=origin;
        """)
        sql("fixture_kr", f"SET session_replication_role=replica; UPDATE identities SET state='active' WHERE id='{IDENTITY}';")
        check("fixture_nb", "revoked FROM setup_keys WHERE id='legacy-key'", "replica unrevoked historical key")
        check("fixture_nb", "blocked FROM users WHERE id='legacy-user'", "replica unblocked historical user")
        check("fixture_nb", "peer_status_login_expired FROM peers WHERE id='legacy-peer'", "replica restored blocked user's peer")
        check("fixture_kr", f"state='inactive' FROM identities WHERE id='{IDENTITY}'", "replica reactivated historical identity")
        print("PASS stale replica writes cannot restore pre-install access", flush=True)

        # Reinstall between the explicit decision and API update must not undo it.
        sql("fixture_nb", "SELECT goat_reinstate('netbird.user','legacy-user','fixture-operator');")
        sql("fixture_kr", f"SELECT goat_reinstate('kratos.identity','{IDENTITY}','fixture-operator');")
        sql("fixture_nb", guards["netbird"])
        sql("fixture_kr", guards["kratos"])
        # A disconnected site's baseline may arrive after that decision. It is
        # the same event (derived id, no site), delivered as the bootstrap
        # role delivers history, so the reinstatement already cancels it.
        for database, kind, subject in (("fixture_nb", "netbird.user", "legacy-user"),
                                        ("fixture_kr", "kratos.identity", IDENTITY)):
            baseline = json.dumps([{"id": sql(database, f"SELECT goat_revocation_baseline_id('{kind}','{subject}');"),
                                    "kind": kind, "subject_id": subject, "action": "revoke", "at": "-infinity",
                                    "actor": "guard-backfill", "site": None, "cancels": None}])
            assert sql(database, f"SELECT goat_revocations_merge('{baseline}'::jsonb);") == "0", \
                "another site's baseline is not the same event as this site's"
        sql("fixture_nb", "UPDATE users SET blocked=false WHERE id='legacy-user';")
        sql("fixture_kr", f"UPDATE identities SET state='active' WHERE id='{IDENTITY}';")
        check("fixture_nb", "NOT blocked FROM users WHERE id='legacy-user'", "baseline overrode explicit reinstatement")
        check("fixture_kr", f"state='active' FROM identities WHERE id='{IDENTITY}'", "baseline overrode identity reinstatement")
        print("PASS reinstall and late baseline preserve explicit reinstatement", flush=True)

        sql("fixture_nb", "UPDATE users SET blocked=true WHERE id='legacy-user'; UPDATE users SET blocked=false WHERE id='legacy-user';")
        sql("fixture_kr", f"UPDATE identities SET state='inactive' WHERE id='{IDENTITY}'; UPDATE identities SET state='active' WHERE id='{IDENTITY}';")
        check("fixture_nb", "blocked FROM users WHERE id='legacy-user'", "new revocation did not supersede reinstatement")
        check("fixture_kr", f"state='inactive' FROM identities WHERE id='{IDENTITY}'", "new identity revocation was lost")
        print("PASS fresh revocation still supersedes explicit reinstatement", flush=True)

        # ADR 1193 cancel sets: a reinstatement cancels the revoke events it
        # names, never "everything older by clock". Two sites are simulated in
        # one database by the events each would hold.
        sql("fixture_nb", "INSERT INTO users VALUES ('skew-user',false); INSERT INTO peers VALUES ('skew-peer','skew-user',false);")
        sql("fixture_nb", "UPDATE users SET blocked=true WHERE id='skew-user';")
        sql("fixture_nb", "SELECT goat_reinstate('netbird.user','skew-user','site-a-operator');")
        sql("fixture_nb", "UPDATE users SET blocked=false WHERE id='skew-user';")
        check("fixture_nb", "NOT blocked FROM users WHERE id='skew-user'", "normal reinstatement did not unblock")
        check("fixture_nb", """(SELECT cancels FROM goat_revocations WHERE subject_id='skew-user' AND action='reinstate')
                              = (SELECT array_agg(id) FROM goat_revocations WHERE subject_id='skew-user' AND action='revoke')""",
              "reinstatement did not name the revoke events visible at its site")
        # Site B, cut off and with its clock an hour behind, revoked the same
        # user; site A's reinstatement above could not have seen it. Its `at`
        # sorts BEFORE the reinstatement, as a skewed clock would stamp it.
        sql("fixture_nb", """INSERT INTO goat_revocations(kind,subject_id,action,at,actor,site)
                             SELECT 'netbird.user','skew-user','revoke',min(at) - interval '1 hour','site-b-operator','site-b'
                               FROM goat_revocations WHERE subject_id='skew-user' AND action='reinstate';""")
        check("fixture_nb", """(SELECT at FROM goat_revocations WHERE site='site-b' AND subject_id='skew-user')
                              < (SELECT at FROM goat_revocations WHERE action='reinstate' AND subject_id='skew-user')""",
              "fixture did not stamp the late revoke earlier than the reinstatement")
        check("fixture_nb", "goat_revoked('netbird.user','skew-user')", "an earlier-stamped revoke from another site was cancelled by clock")
        check("fixture_nb", "blocked FROM users WHERE id='skew-user'", "arriving revoke was not applied")
        check("fixture_nb", "peer_status_login_expired FROM peers WHERE id='skew-peer'", "arriving revoke left the user's peer logged in")
        sql("fixture_nb", "UPDATE users SET blocked=false WHERE id='skew-user';")
        check("fixture_nb", "blocked FROM users WHERE id='skew-user'", "unblock undid an uncancelled revoke")
        print("PASS a revoke the reinstating site never saw stands, whatever its timestamp", flush=True)
        # A second reinstatement, made after site B's revoke arrived, names it.
        sql("fixture_nb", "SELECT goat_reinstate('netbird.user','skew-user','site-a-operator');")
        sql("fixture_nb", "UPDATE users SET blocked=false WHERE id='skew-user';")
        check("fixture_nb", "NOT blocked FROM users WHERE id='skew-user'", "reinstatement naming every revoke did not unblock")
        # A revoke after that reinstatement re-revokes.
        sql("fixture_nb", "UPDATE users SET blocked=true WHERE id='skew-user';")
        sql("fixture_nb", "UPDATE users SET blocked=false WHERE id='skew-user';")
        check("fixture_nb", "blocked FROM users WHERE id='skew-user'", "revoke after reinstatement did not re-revoke")
        # The decision never reads `at`: re-stamping every event (as a copy to
        # a fresh table) leaves the answer unchanged. A reinstate row written
        # before cancel sets existed cancels nothing.
        check("fixture_nb", "count(*)=0 FROM goat_revocations WHERE action='reinstate' AND cancels IS NULL",
              "goat_reinstate wrote a reinstatement without a cancel set")
        sql("fixture_nb", "INSERT INTO goat_revocations(kind,subject_id,action,actor) VALUES ('netbird.user','skew-user','reinstate','pre-cancel-set');")
        check("fixture_nb", "goat_revoked('netbird.user','skew-user')", "a reinstatement without a cancel set cancelled a revoke")
        sql("fixture_nb", "INSERT INTO goat_revocations(kind,subject_id,action,actor,cancels) VALUES ('netbird.user','skew-user','revoke','bad','{}');", fail=True)
        print("PASS reinstate, re-revoke and legacy reinstate rows follow the cancel-set rule", flush=True)

        # Rule X6, role caps (netbird.user.role*). The site's ledger predates
        # the kinds (an earlier guard's kind list), as at a site upgraded in place.
        sql("fixture_nb_role", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, account_id text NOT NULL DEFAULT 'acct', blocked boolean NOT NULL DEFAULT false,
                               role text NOT NULL DEFAULT 'user');
            CREATE TABLE peers(id text PRIMARY KEY, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            INSERT INTO users(account_id, id, role) VALUES ('solo','solo-owner','owner'),('solo','solo-new','admin');
            INSERT INTO users(id, role) VALUES ('admin-user','admin'),('owner-user','owner'),('staged-user','admin'),
                ('aud-user','admin'),('net-user','network_admin'),('merge-user','admin'),('aud2-user','admin'),('aud3-user','auditor'),('na-user','network_admin');
            CREATE TABLE goat_revocations (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                kind text NOT NULL CHECK (kind IN ('netbird.setup_key','netbird.setup_key.deleted','netbird.user','netbird.peer.deleted')),
                subject_id text NOT NULL, action text NOT NULL CHECK (action IN ('revoke','reinstate')),
                at timestamptz NOT NULL DEFAULT clock_timestamp(), actor text NOT NULL DEFAULT current_user,
                site text DEFAULT current_setting('cluster_name', true));
        """)
        sql("fixture_nb_role", guards["netbird"])
        role = lambda u: sql("fixture_nb_role", "SELECT role FROM users WHERE id='" + u + "';")
        events = lambda u, action: sql("fixture_nb_role", "SELECT count(*) FROM goat_revocations WHERE subject_id='" + u
                                       + "' AND kind LIKE 'netbird.user.role%' AND action='" + action + "';")
        replica = lambda stmt: sql("fixture_nb_role", "SET session_replication_role=replica; " + stmt + " SET session_replication_role=origin;")

        sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='staged-user';")
        assert events("staged-user", "revoke") == "0", "a staged kind was recorded before it was live"
        print("PASS a staged role kind records nothing until it is live", flush=True)
        report = sql("fixture_nb_role", "SELECT goat_revocation_kinds_report();")
        older = json.dumps({"accepts": ["netbird.setup_key", "netbird.setup_key.deleted", "netbird.user", "netbird.peer.deleted"], "live": []})
        reconcile = lambda peers: sql("fixture_nb_role", "SELECT goat_revocation_kinds_reconcile('[" + ",".join(peers) + "]'::jsonb);")
        assert reconcile([report, older]) == "{}", "a kind was made live while a peer's copy refuses it"
        sql("fixture_nb_role", "SELECT goat_revocation_kinds_reconcile('[[]]'::jsonb);", fail=True)
        sql("fixture_nb_role", """SELECT goat_revocation_kinds_reconcile('[{"accepts": [], "live": ["netbird.user.rolex"]}]'::jsonb);""", fail=True)
        live = "{netbird.hold,netbird.rebuild_hold,netbird.subject,netbird.user.role,netbird.user.role.admin,netbird.user.role.auditor,netbird.user.role.network_admin}"
        assert reconcile([report]) == live, "staged kinds not live once every peer accepts them"
        assert reconcile([report, older]) == "{}", "a kind stayed live after a peer with an older copy appeared"
        assert reconcile([report]) == live
        print("PASS a staged kind is live exactly while every peer's copy accepts it; a peer recording an unknown kind is refused", flush=True)

        sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='admin-user';")
        check("fixture_nb_role", "goat_revoked('netbird.user.role','admin-user')", "a demotion to user was not captured")
        replica("UPDATE users SET role='admin' WHERE id='admin-user';")
        assert role("admin-user") == "user", "a replicated row restored a demoted role"
        sql("fixture_nb_role", "UPDATE users SET role=role, blocked=blocked WHERE id='admin-user';")
        sql("fixture_nb_role", "UPDATE users SET role='admin' WHERE id='admin-user';")
        assert role("admin-user") == "user", "a local write of a higher role re-granted without a reinstatement"
        check("fixture_nb_role", "goat_revoked('netbird.user.role','admin-user')", "a local save cancelled the cap")
        assert events("admin-user", "revoke") == "1" and events("admin-user", "reinstate") == "0", "a save added ledger events"
        replica("INSERT INTO users(id, role) VALUES ('admin-user-2','admin');")
        assert role("admin-user-2") == "admin", "the guard touched a user with no cap"
        print("PASS a demotion caps the user; replicated rows and local saves, of any role, stay under the cap", flush=True)

        assert sql("fixture_nb_role", "SELECT goat_reinstate_netbird_role('admin-user','fixture');") == "1"
        check("fixture_nb_role", """(SELECT cancels FROM goat_revocations WHERE subject_id='admin-user' AND action='reinstate')
                                   = (SELECT array_agg(id) FROM goat_revocations WHERE subject_id='admin-user' AND action='revoke')""",
              "the reinstatement did not name the caps visible here")
        sql("fixture_nb_role", "UPDATE users SET role='admin' WHERE id='admin-user';")
        assert role("admin-user") == "admin", "a grant after the reinstatement was undone"
        replica("""INSERT INTO goat_revocations(kind,subject_id,action,actor,site)
                   VALUES ('netbird.user.role','admin-user','revoke','site-b-operator','site-b');""")
        assert role("admin-user") == "user", "a cap the reinstating site never saw was not applied on arrival"
        print("PASS only goat_reinstate_netbird_role re-grants; an unseen cap from another site still wins", flush=True)

        # A replicated write the guard lowers notes no role asked for: the
        # origin-only capture never runs for it, so a note would outlive it
        # and decide a later local demotion of the same user in the transaction.
        sql("fixture_nb_role", "INSERT INTO users(id, role) VALUES ('f4-user','admin');")
        sql("fixture_nb_role", "UPDATE users SET role='auditor' WHERE id='f4-user';")
        sql("fixture_nb_role", """BEGIN;
            SET LOCAL session_replication_role = replica;
            UPDATE users SET role='admin' WHERE id='f4-user';
            SET LOCAL session_replication_role = origin;
            UPDATE users SET role='user' WHERE id='f4-user';
            COMMIT;""")
        assert role("f4-user") == "user"
        check("fixture_nb_role", "goat_revoked('netbird.user.role','f4-user')",
              "a lowered replicated write left a note that hid a later local demotion")
        print("PASS a lowered replicated write notes no role asked for", flush=True)

        # With cluster_name unset, as at every site today, the report names no
        # site rather than an empty one.
        check("fixture_nb_role", "current_setting('cluster_name', true) = ''", "the fixture sets cluster_name")
        check("fixture_nb_role", "goat_revocation_kinds_report()->'site' = 'null'::jsonb",
              "the kinds report named an empty site")
        print("PASS the kinds report names no site when cluster_name is unset", flush=True)

        sql("fixture_nb_role", "UPDATE users SET role='auditor' WHERE id='aud-user';")
        check("fixture_nb_role", "goat_revoked('netbird.user.role.auditor','aud-user') AND NOT goat_revoked('netbird.user.role','aud-user')",
              "a demotion to auditor was not captured as an auditor cap")
        replica("UPDATE users SET role='admin' WHERE id='aud-user';")
        assert role("aud-user") == "auditor", "a replicated admin row passed an auditor cap"
        replica("UPDATE users SET role='network_admin' WHERE id='aud-user';")
        assert role("aud-user") == "user", "network_admin passed an auditor cap"
        sql("fixture_nb_role", "UPDATE users SET role='auditor' WHERE id='net-user';")
        check("fixture_nb_role", "goat_revoked('netbird.user.role.auditor','net-user')", "network_admin to auditor was not captured")
        sql("fixture_nb_role", "SELECT goat_revoke('netbird.user.role.auditor','aud3-user','fixture');")
        print("PASS roles are ordered by permission: auditor and network_admin caps; a sideways move is a demotion", flush=True)

        sql("fixture_nb_role", "UPDATE users SET role='admin' WHERE id='owner-user'; UPDATE users SET role='owner' WHERE id='aud2-user';")
        check("fixture_nb_role", "goat_revoked('netbird.user.role.admin','owner-user')", "an owner handing ownership on was not capped")
        replica("UPDATE users SET role='owner' WHERE id='owner-user';")
        assert role("owner-user") == "admin", "a stale owner row made the former owner owner again"
        sql("fixture_nb_role", "UPDATE users SET role='owner' WHERE id='admin-user';", fail=True)
        assert role("admin-user") == "user", "a refused ownership transfer changed the row"
        sql("fixture_nb_role", "UPDATE users SET role='brand_new_role' WHERE id='aud-user';")
        assert role("aud-user") == "user", "a role NetBird does not define passed a cap"
        sql("fixture_nb_role", "UPDATE users SET role='network_admin' WHERE id='aud3-user';")
        check("fixture_nb_role", "NOT goat_revoked('netbird.user.role','aud3-user')", "a role the guard lowered was recorded as a new cap")
        sql("fixture_nb_role", "SELECT goat_revoke('netbird.user.role.network_admin','na-user','fixture');")
        sql("fixture_nb_role", "UPDATE users SET role='auditor' WHERE id='na-user';")
        assert role("na-user") == "user", "the guard did not hold the asked role under the cap"
        check("fixture_nb_role", "goat_revoked('netbird.user.role.auditor','na-user')", "a demotion the guard lowered was not recorded at the role asked for")
        replica("UPDATE users SET role='network_admin' WHERE id='na-user';")
        assert role("na-user") == "user"
        assert sql("fixture_nb_role", "SELECT goat_netbird_role_ceiling('na-user');") == "user", "the ceiling is not the meet of the caps"
        assert sql("fixture_nb_role", "SELECT goat_netbird_role_ceiling('admin-user-2') IS NULL;") == "t", "an uncapped user has a ceiling"
        # A cap lowers an account's only owner too, so the demotion holds; the
        # account is reported and repaired only by goat_netbird_set_owner.
        sql("fixture_nb_role", "SELECT goat_revoke('netbird.user.role','solo-owner','fixture');")
        replica("UPDATE users SET role='owner' WHERE id='solo-owner';")
        assert role("solo-owner") == "user", "a cap did not lower an account's only owner"
        assert sql("fixture_nb_role", "SELECT finding FROM goat_netbird_role_report() WHERE account_id='solo';") == "0 owners", \
            "an account without an owner was not reported"
        sql("fixture_nb_role", "UPDATE users SET role='owner' WHERE id='solo-owner';", fail=True)
        assert sql("fixture_nb_role", "SELECT goat_netbird_set_owner('solo-new','fixture');") == "0"
        assert role("solo-new") == "owner" and role("solo-owner") == "user"
        assert sql("fixture_nb_role", "SELECT count(*) FROM goat_netbird_role_report() WHERE account_id='solo';") == "0"
        sql("fixture_nb_role", "SELECT goat_netbird_set_owner('solo-owner','fixture');", fail=True)
        check("fixture_nb_role", "goat_revoked('netbird.user.role','solo-owner')", "a refused set-owner cancelled a cap")
        sql("fixture_nb_role", "INSERT INTO users(account_id, id, role) VALUES ('solo2','solo2-owner','owner');")
        replica("""INSERT INTO goat_revocations(kind,subject_id,action,actor,site)
                   VALUES ('netbird.user.role','solo2-owner','revoke','site-b-operator','site-b');""")
        assert role("solo2-owner") == "user", "a cap arriving from another site did not lower an only owner"
        assert sql("fixture_nb_role", "SELECT goat_netbird_set_owner('solo2-owner','fixture');") == "1"
        assert role("solo2-owner") == "owner"
        check("fixture_nb_role", "NOT goat_revoked('netbird.user.role','solo2-owner')", "set-owner did not lift the cap")
        sql("fixture_nb_role", """ALTER TABLE users ADD COLUMN is_service_user boolean NOT NULL DEFAULT false;
            INSERT INTO users(account_id, id, role, is_service_user) VALUES ('solo4','solo4-svc','admin',true);
            INSERT INTO users(account_id, id, role, blocked) VALUES ('solo4','solo4-blocked','admin',true);""")
        sql("fixture_nb_role", "SELECT goat_netbird_set_owner('solo4-svc','fixture');", fail=True)
        sql("fixture_nb_role", "SELECT goat_netbird_set_owner('solo4-blocked','fixture');", fail=True)
        assert role("solo4-svc") == "admin" and role("solo4-blocked") == "admin", "set-owner made a service or blocked user owner"
        # dashboard-deploy.yml's first-admin promotion, its SQL as the play runs
        # it: a capped earliest user is held, and the statement fails rather
        # than reporting a promotion.
        play = (Path(__file__).resolve().parents[5] / "ops" / "ansible" / "dashboard-deploy.yml").read_text().splitlines()
        start = next(i for i, line in enumerate(play) if "first-admin | Promote earliest non-service user" in line)
        folded = next(i for i in range(start, len(play)) if play[i].strip() == "- >-")
        end = next(i for i in range(folded + 1, len(play)) if play[i].strip().startswith("register:"))
        first_admin = " ".join(line.strip() for line in play[folded + 1:end])
        sql("postgres", "CREATE DATABASE fixture_first_admin;")
        sql("fixture_first_admin", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, account_id text NOT NULL DEFAULT 'acct', blocked boolean NOT NULL DEFAULT false,
                               role text NOT NULL DEFAULT 'user', is_service_user boolean NOT NULL DEFAULT false,
                               created_at timestamptz NOT NULL DEFAULT clock_timestamp());
            CREATE TABLE peers(id text PRIMARY KEY, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            INSERT INTO users(id, role, created_at) VALUES ('first','owner','2001-01-01'),('earliest','user','2002-01-01'),('later','user','2003-01-01');""")
        sql("fixture_first_admin", guards["netbird"])
        sql("fixture_first_admin", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        sql("fixture_first_admin", "UPDATE users SET role='user' WHERE id='first'; SELECT goat_revoke('netbird.user.role','first','fixture');")
        held = psql("fixture_first_admin", first_admin)
        assert held.returncode != 0 and "goat-reinstate-netbird-role" in held.stderr, \
            "first-admin reported a promotion the guard held: " + held.stdout + held.stderr
        assert sql("fixture_first_admin", "SELECT role FROM users WHERE id='first';") == "user"
        sql("fixture_first_admin", "SELECT goat_reinstate_netbird_role('first','fixture');")
        done = psql("fixture_first_admin", first_admin)
        assert done.returncode == 0 and "first-admin: promoted" in done.stderr, done.stdout + done.stderr
        assert sql("fixture_first_admin", "SELECT role FROM users WHERE id='first';") == "admin"
        print("PASS dashboard-deploy's first-admin promotion fails when a cap holds the user", flush=True)

        print("PASS the owner role is ordered like any other; a local transfer to a capped user is refused; "
              "an undefined role is held down; a lowered write records the role asked for; "
              "a cap lowers an only owner, the account is reported, and only set-owner repairs it", flush=True)
        sql("fixture_nb_role", """SELECT goat_revocations_merge(jsonb_build_array(jsonb_build_object(
            'id', gen_random_uuid(), 'kind', 'netbird.user.role.auditor', 'subject_id', 'merge-user', 'action', 'revoke',
            'at', now(), 'actor', 'site-b', 'site', 'site-b', 'cancels', null)));""")
        assert role("merge-user") == "auditor" and events("merge-user", "revoke") == "1", \
            "re-applying an imported cap recorded a new local cap"
        sql("fixture_nb_role", "INSERT INTO goat_revocations(kind,subject_id,action,actor) VALUES ('netbird.user.rolex','admin-user','revoke','bad');", fail=True)
        sql("fixture_nb", guards["netbird"])
        sql("fixture_nb", "SELECT goat_revoke('netbird.user.role','no-role-column','fixture');")
        # Rollback without the remove script: an older copy of netbird.sql
        # replaces goat_revocation_apply with one that has no role branch and
        # leaves the role triggers. The role kinds then read as not live and
        # not accepted: a local demotion saves and records nothing.
        sql("fixture_nb_role", "INSERT INTO users(id, role) VALUES ('rollback-user','admin');")
        sql("fixture_nb_role", """CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                                  LANGUAGE plpgsql AS $$
                                  BEGIN
                                    CASE p_kind
                                      WHEN 'netbird.setup_key' THEN RETURN 0;
                                      WHEN 'netbird.user' THEN RETURN 0;
                                    END CASE;
                                  END $$;""")
        check("fixture_nb_role", "NOT goat_revocation_kind_live('netbird.user.role')", "a role kind stays live under an apply without it")
        check("fixture_nb_role", "NOT (goat_revocation_kinds_report()->'accepts' ? 'netbird.user.role') "
                                 "AND goat_revocation_kinds_report()->'live' = '[]'::jsonb",
              "the report still offers the role kinds to peers")
        sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='rollback-user';")
        assert role("rollback-user") == "user" and events("rollback-user", "revoke") == "0", \
            "a demotion was recorded, or refused, under an apply without the role kinds"
        assert sql("fixture_nb_role", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));") == "{}", \
            "reconcile made a role kind live under an apply without it"
        sql("fixture_nb_role", guards["netbird"])
        sql("fixture_nb_role", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_role", "goat_revocation_kind_live('netbird.user.role')", "reinstalling the guard did not bring the role kinds back")
        print("PASS an older apply installed over the guard turns the role kinds off: demotions save, nothing is offered", flush=True)
        sql("fixture_nb_role", (GUARDS / "netbird-role-caps-remove.sql").read_text())
        sql("fixture_nb_role", "SELECT goat_revocation_kinds_report();", fail=True)
        sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='admin-user-2';")
        assert events("admin-user-2", "revoke") == "0", "a demotion was recorded after the role caps were removed"
        assert sql("fixture_nb_role", "SELECT count(*) FROM pg_trigger WHERE tgname IN ('goat_capture_role','goat_guard_role');") == "0"
        sql("fixture_nb_role", guards["netbird"])
        print("PASS re-apply records nothing new; unknown kinds refused; no role column applies nothing; the removal step stops capture", flush=True)

        # Rule X5, a revocation recorded against the subject (netbird.subject):
        # the offboard and the portal's machine cut act only on what their site
        # lists, so a key minted or a peer enrolled for the same subject at
        # another site while cut off has ids the row-keyed kinds never named.
        # The subject is a name stem; a name belongs to it when it is the stem
        # or starts with the stem and the separator.
        sql("fixture_nb_subj", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, name text, revoked boolean NOT NULL DEFAULT false,
                                    used_times integer NOT NULL DEFAULT 0);
            CREATE TABLE users(id text PRIMARY KEY, blocked boolean NOT NULL DEFAULT false);
            CREATE TABLE peers(id text PRIMARY KEY, name text, user_id text,
                               peer_status_login_expired boolean NOT NULL DEFAULT false);
            INSERT INTO setup_keys(id, name) VALUES ('ada-key','peer-ada-acme-zagros-2026-12-01'),
                ('adam-key','peer-adam-acme-zagros-2026-12-01'),('ada-other-site','peer-ada-acme-nova-2026-12-01'),
                ('hm1-key','machine-hm1'),('hm10-key','machine-hm10'),('bob-key','peer-bob-zagros-2026-12-01');
            INSERT INTO peers(id, name) VALUES ('ada-peer','peer-ada-acme-zagros-2026-12-01-laptop'),
                ('adam-peer','peer-adam-acme-zagros-2026-12-01-laptop'),('hm1-peer','machine-hm1-b'),('hm10-peer','machine-hm10'),
                ('hm1-bare','hm1'),('hm1-bare-host','hm1-host'),
                ('bob-peer','peer-bob-zagros-2026-12-01-phone');
        """)
        sql("fixture_nb_subj", guards["netbird"])
        subj = lambda stmt: sql("fixture_nb_subj", stmt)
        sql("fixture_nb_subj", "SELECT goat_revoke_netbird_subject('peer-ada-acme-zagros','fixture');", fail=True)
        assert subj("SELECT count(*) FROM goat_revocations WHERE kind='netbird.subject';") == "0", \
            "a staged subject kind was recorded before it was live"
        subj("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_subj", "goat_revocation_kind_live('netbird.subject')", "the subject kind is not live once every peer accepts it")
        print("PASS a staged subject kind records nothing until it is live", flush=True)

        for bad in ("", "peer", "peer-ada", "ada-", "-ada", "peer-ada acme-zagros", "x", "machine", "machine-", "hm1", "=", "= x"):
            sql("fixture_nb_subj", "SELECT goat_revoke_netbird_subject('" + bad + "','fixture');", fail=True)
        assert subj("SELECT count(*) FROM goat_revocations WHERE kind='netbird.subject';") == "0"
        print("PASS a subject stem that names no one principal is refused", flush=True)

        subj("SELECT goat_revoke_netbird_subject('peer-ada-acme-zagros','fixture');")
        check("fixture_nb_subj", "goat_revoked('netbird.subject','peer-ada-acme-zagros')", "the subject revocation was not recorded")
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='ada-key'", "the subject's key was not revoked")
        check("fixture_nb_subj", "NOT EXISTS (SELECT 1 FROM peers WHERE id='ada-peer')", "the subject's peer was not cut")
        check("fixture_nb_subj", "NOT revoked FROM setup_keys WHERE id='adam-key'", "an org-mate's key was revoked")
        check("fixture_nb_subj", "NOT revoked FROM setup_keys WHERE id='ada-other-site'", "the subject's key on another goatnet was revoked")
        check("fixture_nb_subj", "EXISTS (SELECT 1 FROM peers WHERE id='adam-peer')", "an org-mate's peer was cut")
        print("PASS recording a subject cuts its peers and revokes its keys at this site, and nothing of another principal", flush=True)

        sql("fixture_nb_subj", "INSERT INTO setup_keys(id, name) VALUES ('ada-new','peer-ada-acme-zagros-2026-12-03');", fail=True)
        sql("fixture_nb_subj", "INSERT INTO peers(id, name) VALUES ('ada-new-peer','peer-ada-acme-zagros-2026-12-03-phone');", fail=True)
        sql("fixture_nb_subj", "UPDATE peers SET name='peer-ada-acme-zagros-2026-12-03-x' WHERE id='adam-peer';", fail=True)
        subj("INSERT INTO setup_keys(id, name) VALUES ('adam-new','peer-adam-acme-zagros-2026-12-03');")
        print("PASS a local key, peer or rename into a revoked subject is refused; another principal's is not", flush=True)

        # The other site's writes made while cut off arrive by replication.
        subj("""SET session_replication_role=replica;
                INSERT INTO setup_keys(id, name, used_times) VALUES ('ada-b-key','peer-ada-acme-zagros-2026-12-02',1);
                INSERT INTO peers(id, name) VALUES ('ada-b-peer','peer-ada-acme-zagros-2026-12-02-tablet');
                UPDATE setup_keys SET revoked=false WHERE id='ada-key';
                UPDATE peers SET peer_status_login_expired=true WHERE id='adam-peer';
                SET session_replication_role=origin;""")
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='ada-b-key'", "a replicated key of a revoked subject is usable")
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='ada-key'", "a replicated save un-revoked the subject's key")
        check("fixture_nb_subj", "NOT EXISTS (SELECT 1 FROM peers WHERE id='ada-b-peer')", "a replicated peer of a revoked subject was kept")
        check("fixture_nb_subj", "peer_status_login_expired FROM peers WHERE id='adam-peer'", "a replicated write of another principal's peer was dropped")
        print("PASS a replicated key of a revoked subject is stored revoked and its peer dropped", flush=True)

        # A mint and an enrolment still in flight when the subject is recorded
        # are cut once they commit: the recording waits for them.
        inflight = psql_background("fixture_nb_subj", """BEGIN;
            INSERT INTO setup_keys(id, name) VALUES ('dan-inflight','peer-dan-zagros-2026-12-03');
            INSERT INTO peers(id, name) VALUES ('dan-inflight-peer','peer-dan-zagros-2026-12-03-x');
            SELECT pg_sleep(3);
            COMMIT;""")
        time.sleep(1)
        subj("SELECT goat_revoke_netbird_subject('peer-dan-zagros','fixture');")
        assert inflight.wait(timeout=60) == 0, inflight.stderr.read()
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='dan-inflight'", "a key minted in flight survived the subject's recording")
        check("fixture_nb_subj", "NOT EXISTS (SELECT 1 FROM peers WHERE id='dan-inflight-peer')", "a peer enrolled in flight survived the subject's recording")
        print("PASS a key or peer still in flight when the subject is recorded is cut when it commits", flush=True)
        sql("fixture_nb_subj", "BEGIN ISOLATION LEVEL REPEATABLE READ; SELECT goat_revoke_netbird_subject('peer-erin-zagros','fixture'); COMMIT;", fail=True)
        # A subject row from before the ledger check (a branch-era copy) is
        # not acted on and can be reinstated.
        subj("""ALTER TABLE goat_revocations DROP CONSTRAINT goat_revocations_subject_check;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site) VALUES ('netbird.subject','peer','revoke','old','old');""")
        subj(guards["netbird"])
        check("fixture_nb_subj", "EXISTS (SELECT 1 FROM peers WHERE id='adam-peer')", "an old invalid subject row cut a peer")
        subj("INSERT INTO setup_keys(id, name) VALUES ('fay-key','peer-fay-zagros-2026-12-03');")
        check("fixture_nb_subj", "NOT revoked FROM setup_keys WHERE id='fay-key'", "an old invalid subject row held a key down")
        subj("SELECT goat_reinstate('netbird.subject','peer','fixture');")
        check("fixture_nb_subj", "NOT goat_revoked('netbird.subject','peer')", "an old invalid subject row could not be reinstated")
        print("PASS recording refuses a snapshot isolation level; an old invalid subject row is not acted on and can be reinstated", flush=True)

        # The ledger row arriving from the other site re-runs the cut here.
        subj("""SET session_replication_role=replica;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site)
                VALUES ('netbird.subject','peer-bob-zagros','revoke','site-b-operator','site-b');
                SET session_replication_role=origin;""")
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='bob-key'", "an arriving subject revocation left its key usable")
        check("fixture_nb_subj", "NOT EXISTS (SELECT 1 FROM peers WHERE id='bob-peer')", "an arriving subject revocation left its peer")
        assert subj("SELECT goat_revoke_netbird_subject('machine-hm1','fixture');") == "1", "a new subject was not reported recorded"
        assert subj("SELECT goat_revoke_netbird_subject('=hm1','fixture');") == "1"
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='hm1-key' AND NOT (SELECT revoked FROM setup_keys WHERE id='hm10-key')",
              "a machine anchor's key, or a longer anchor's, was handled wrongly")
        check("fixture_nb_subj", "NOT EXISTS (SELECT 1 FROM peers WHERE id IN ('hm1-peer','hm1-bare')) "
                                 "AND EXISTS (SELECT 1 FROM peers WHERE id='hm10-peer') AND EXISTS (SELECT 1 FROM peers WHERE id='hm1-bare-host')",
              "a machine's key stem or exact name matched wrongly")
        sql("fixture_nb_subj", "INSERT INTO peers(id, name) VALUES ('hm1-again','hm1');", fail=True)
        n_events = subj("SELECT count(*) FROM goat_revocations WHERE kind='netbird.subject';")
        assert subj("SELECT goat_revoke_netbird_subject('machine-hm1','fixture');") == "0", "a standing subject was reported recorded again"
        assert subj("SELECT count(*) FROM goat_revocations WHERE kind='netbird.subject';") == n_events, \
            "recording a standing subject again added an event"
        assert subj("SELECT goat_revocation_sweep();") == "0", "the sweep changed a converged site"
        for bad in ("peer", "x"):
            sql("fixture_nb_subj", "SET session_replication_role=replica; INSERT INTO goat_revocations(kind, subject_id, action, actor, site) "
                                   "VALUES ('netbird.subject','" + bad + "','revoke','site-b-operator','site-b');", fail=True)
        sql("fixture_nb_subj", """SELECT goat_revocations_merge(jsonb_build_array(jsonb_build_object('id', gen_random_uuid(),
            'kind', 'netbird.subject', 'subject_id', 'peer', 'action', 'revoke', 'at', now(), 'actor', 'b', 'site', 'b', 'cancels', null)));""", fail=True)
        check("fixture_nb_subj", "EXISTS (SELECT 1 FROM peers WHERE id='adam-peer')", "a stem naming no one principal cut a peer")
        print("PASS an arriving subject revocation re-runs the cut; a machine matches its key stem or exact name only; "
              "a ledger row naming no one principal is refused however it arrives", flush=True)

        subj("SELECT goat_reinstate('netbird.subject','peer-ada-acme-zagros','fixture');")
        subj("INSERT INTO setup_keys(id, name) VALUES ('ada-back','peer-ada-acme-zagros-2026-12-04');")
        check("fixture_nb_subj", "NOT revoked FROM setup_keys WHERE id='ada-back'", "a key minted after reinstatement was revoked")
        subj("""SET session_replication_role=replica;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site)
                VALUES ('netbird.subject','peer-ada-acme-zagros','revoke','site-b-operator','site-b');
                SET session_replication_role=origin;""")
        check("fixture_nb_subj", "revoked FROM setup_keys WHERE id='ada-back'", "a revoke the reinstating site never saw did not stand")
        print("PASS reinstatement lets the subject's keys be minted again; an unseen revoke from another site still wins", flush=True)

        # Rollback without the remove script: an older apply turns the kind off.
        subj("""CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                LANGUAGE plpgsql AS $$ BEGIN RETURN 0; END $$;""")
        check("fixture_nb_subj", "NOT goat_revocation_kind_live('netbird.subject')", "the subject kind stays live under an apply without it")
        sql("fixture_nb_subj", "SELECT goat_revoke_netbird_subject('peer-carl-zagros','fixture');", fail=True)
        # The site can no longer take a reinstatement of the kind, so its guard
        # stands down: a standing subject's key is minted as usual.
        subj("INSERT INTO setup_keys(id, name) VALUES ('hm1-under-old','machine-hm1-x');")
        check("fixture_nb_subj", "NOT revoked FROM setup_keys WHERE id='hm1-under-old'", "the subject guard kept enforcing under an apply without the kind")
        subj(guards["netbird"])
        subj("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_subj", "goat_revocation_kind_live('netbird.subject')", "reinstalling the guard did not bring the subject kind back")
        subj((GUARDS / "netbird-subject-remove.sql").read_text())
        check("fixture_nb_subj", "NOT goat_revocation_kind_live('netbird.subject')", "the removal step left the subject kind live")
        assert subj("SELECT count(*) FROM pg_trigger WHERE tgname = 'goat_guard_subject';") == "0", "the removal step left the subject guard"
        subj("INSERT INTO setup_keys(id, name) VALUES ('hm1-after-remove','machine-hm1-after');")
        subj(guards["netbird"])
        print("PASS an older apply turns the subject kind off; the removal step drops its guard", flush=True)
        sql("fixture_nb", "SELECT goat_revoke_netbird_subject('peer-ada-acme-zagros','fixture');", fail=True)
        print("PASS a site whose peers and setup_keys have no name column records no subject", flush=True)

        # Rule X6, a hold (netbird.hold): the quarantine lane moves a peer out
        # of its groups into a probation group. Each prior group is a ledger
        # row, subject <peer id>/<group id>, so the hold's record is in the
        # replicated ledger and a write that puts the peer back, at any site,
        # stays under it until a release names it.
        sql("fixture_nb_hold", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, blocked boolean NOT NULL DEFAULT false);
            CREATE TABLE peers(id text PRIMARY KEY, account_id text, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            CREATE TABLE group_peers(account_id text, group_id text NOT NULL, peer_id text NOT NULL,
                                     PRIMARY KEY (group_id, peer_id));
            INSERT INTO group_peers(account_id, group_id, peer_id) VALUES
                ('acct','role','p1'),('acct','prob','p1'),('acct','role','p2'),('acct','gear','p2'),
                ('acct','role','p3'),('acct','role','p4'),('acct','role','p5');
            INSERT INTO peers(id, account_id) VALUES ('p1','acct'),('p2','acct'),('p3','acct'),('p4','acct'),('p5','acct'),('p6','acct');
        """)
        sql("fixture_nb_hold", guards["netbird"])
        hold = lambda stmt: sql("fixture_nb_hold", stmt)
        member = lambda g, p: hold("SELECT count(*) FROM group_peers WHERE group_id='" + g + "' AND peer_id='" + p + "';")
        sql("fixture_nb_hold", "SELECT goat_netbird_hold('p1', ARRAY['role'], 'prob', 'fixture');", fail=True)
        assert hold("SELECT count(*) FROM goat_revocations WHERE kind='netbird.hold';") == "0", "a staged hold was recorded before it was live"
        hold("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_hold", "goat_revocation_kind_live('netbird.hold')", "the hold kind is not live once every peer accepts it")
        for bad in ("'', ARRAY['role'], 'prob'", "'p1', ARRAY[]::text[], 'prob'", "'p1', ARRAY[''], 'prob'", "'p1', ARRAY['ro/le'], 'prob'",
                    "'p/1', ARRAY['role'], 'prob'", "'p1', NULL, 'prob'", "'p1', ARRAY['+role'], 'prob'", "'p1', ARRAY['role'], NULL",
                    "'p1', ARRAY['role'], ''", "'p1', ARRAY['role'], '+prob'", "'p1', ARRAY['role'], 'pr/ob'", "'p1', ARRAY['role'], 'role'"):
            sql("fixture_nb_hold", "SELECT goat_netbird_hold(" + bad + ", 'fixture');", fail=True)
        sql("fixture_nb_hold", "BEGIN ISOLATION LEVEL REPEATABLE READ; SELECT goat_netbird_hold('p1', ARRAY['role'], 'prob', 'fixture'); COMMIT;", fail=True)
        for bad in ("p1/", "/role", "p1//role", "p1/+", "p1/++prob", "p1/ro/le"):
            sql("fixture_nb_hold", "SET session_replication_role=replica; INSERT INTO goat_revocations(kind, subject_id, action, actor, site) "
                                   "VALUES ('netbird.hold','" + bad + "','revoke','site-b-operator','site-b');", fail=True)
        print("PASS a staged hold kind records nothing until it is live; a hold naming no peer or group is refused", flush=True)

        # p1: the lane has already moved it through the API; p2: recording
        # takes it out of both prior groups itself.
        hold("DELETE FROM group_peers WHERE group_id='role' AND peer_id='p1';")
        assert hold("SELECT goat_netbird_hold('p1', ARRAY['role'], 'prob', 'fixture');") == "1"
        assert hold("SELECT goat_netbird_hold('p2', ARRAY['role','gear','role'], 'prob', 'fixture');") == "2"
        n_holds = hold("SELECT count(*) FROM goat_revocations WHERE kind='netbird.hold' AND subject_id LIKE 'p1/%';")
        assert hold("SELECT goat_netbird_hold('p1', ARRAY['role'], 'prob', 'fixture');") == "1", "holding a held peer again recorded nothing"
        assert int(hold("SELECT count(*) FROM goat_revocations WHERE kind='netbird.hold' AND subject_id LIKE 'p1/%';")) == int(n_holds) + 2, \
            "holding again did not record a new event per group, so a release elsewhere that saw only the first would end it"
        check("fixture_nb_hold", "goat_revoked('netbird.hold','p1/role') AND goat_revoked('netbird.hold','p2/gear')", "the hold was not recorded")
        assert member("role", "p2") == "0" and member("gear", "p2") == "0", "recording a hold left the peer in a prior group"
        assert member("prob", "p1") == "1", "a hold took the peer out of its probation group"
        assert hold("SELECT goat_netbird_holds('p2');") == "{gear,role}", "the held groups are not listed"
        check("fixture_nb_hold", "goat_revoked('netbird.hold','p1/+prob') AND goat_revoked('netbird.hold','p2/+prob')",
              "the hold did not record the probation group it keeps the peer in")
        print("PASS a hold is one ledger row per prior group, and one for the probation group, and takes the peer out of each prior group", flush=True)

        # While the hold stands the peer stays in its probation group: a delete
        # of that row, local or replicated, is put back when its transaction
        # commits. A whole-group save that deletes every member and writes the
        # list again still works, and a peer deleted with its rows stays gone.
        hold("DELETE FROM group_peers WHERE group_id='prob' AND peer_id='p1';")
        assert member("prob", "p1") == "1", "a local delete took a held peer out of its probation group"
        hold("""SET session_replication_role=replica;
                DELETE FROM group_peers WHERE group_id='prob' AND peer_id='p1';
                SET session_replication_role=origin;""")
        assert member("prob", "p1") == "1", "a replicated delete took a held peer out of its probation group"
        hold("""BEGIN; DELETE FROM group_peers WHERE group_id='prob';
                INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','prob','p1'); COMMIT;""")
        assert member("prob", "p1") == "1", "a whole-group save lost a held peer's probation row"
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','prob','p9');")
        assert hold("SELECT goat_netbird_hold('p9', ARRAY['role'], 'prob', 'fixture');") == "1"
        hold("DELETE FROM group_peers WHERE group_id='prob' AND peer_id='p9';")
        assert member("prob", "p9") == "0", "a probation row was put back for a peer that no longer exists"
        hold("UPDATE group_peers SET group_id='elsewhere' WHERE group_id='prob' AND peer_id='p1';")
        assert member("prob", "p1") == "1", "an update moving a held peer's probation row took it out of probation"
        hold("DELETE FROM group_peers WHERE group_id='elsewhere' AND peer_id='p1';")
        # The other site's order: the lane's move into probation arrived, a
        # writer here took the peer back out before the hold's rows came; the
        # arriving probation row puts it back, so both sites hold it.
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p6');")
        hold("""SET session_replication_role=replica;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site) VALUES
                  ('netbird.hold','p6/role','revoke','site-a-sweep','site-a'), ('netbird.hold','p6/+prob','revoke','site-a-sweep','site-a');
                SET session_replication_role=origin;""")
        assert member("role", "p6") == "0" and member("prob", "p6") == "1", "an arriving hold did not put the peer in its probation group here"
        assert hold("SELECT goat_revocation_sweep();") == "0", "the sweep changed a converged site"
        print("PASS a held peer stays in its probation group through a local, replicated or whole-group delete or a move; an arriving hold puts it there; a deleted peer stays gone", flush=True)

        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p1') ON CONFLICT DO NOTHING;")
        hold("""SET session_replication_role=replica;
                INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','gear','p2');
                SET session_replication_role=origin;""")
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','other','p1'), ('acct','gear','p3');")
        assert member("role", "p1") == "0", "a local write put a held peer back in its group"
        assert member("gear", "p2") == "0", "a replicated write put a held peer back in its group"
        assert member("other", "p1") == "1" and member("gear", "p3") == "1", "a write the hold does not name was dropped"
        print("PASS a local or replicated write putting a held peer back in a held group is dropped; other writes stand", flush=True)

        hold("""SET session_replication_role=replica;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site)
                VALUES ('netbird.hold','p4/role','revoke','site-b-operator','site-b');
                SET session_replication_role=origin;""")
        assert member("role", "p4") == "0", "an arriving hold left the peer in the held group"
        assert hold("SELECT goat_revocation_sweep();") == "0", "the sweep changed a converged site"
        print("PASS an arriving hold takes the peer out of the group here", flush=True)

        assert hold("SELECT goat_netbird_hold_release('p2', 'fixture');") == "{gear,role}", "a release did not return the held groups"
        assert hold("SELECT goat_netbird_hold_release('p2', 'fixture');") == "{}", "a second release found a hold"
        check("fixture_nb_hold", "NOT goat_revoked('netbird.hold','p2/+prob')", "a release left the probation hold standing")
        hold("DELETE FROM group_peers WHERE group_id='prob' AND peer_id='p2';")
        assert member("prob", "p2") == "0", "a released peer could not leave its probation group"
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p2'),('acct','gear','p2');")
        assert member("role", "p2") == "1" and member("gear", "p2") == "1", "a released peer could not be put back"
        hold("""SET session_replication_role=replica;
                INSERT INTO goat_revocations(kind, subject_id, action, actor, site)
                VALUES ('netbird.hold','p2/role','revoke','site-b-operator','site-b');
                SET session_replication_role=origin;""")
        assert member("role", "p2") == "0" and member("gear", "p2") == "1", "a hold the releasing site never saw did not stand"
        assert hold("SELECT goat_netbird_hold_release('nobody', 'fixture');") == "{}"
        print("PASS a release names the holds it ends and returns their groups; an unseen hold from another site still wins", flush=True)

        # Rebuild holds (netbird.rebuild_hold, phoenix-import.md §2): the
        # import holds a peer as a hold does, under a kind of its own, and its
        # release leaves a probation hold standing.
        RH = "phoenix-import-hold:" + "c" * 64
        RR = "phoenix-import:" + "d" * 64
        hold("""INSERT INTO peers(id, account_id) VALUES ('r1','acct'),('r2','acct');
                INSERT INTO group_peers(account_id, group_id, peer_id) VALUES
                  ('acct','role','r1'),('acct','gear','r1'),('acct','role','r2');""")
        # This fixture's earlier reconcile made every accepted kind live; as at
        # a site whose peers do not all accept it yet:
        hold("DELETE FROM goat_revocation_kinds_live WHERE kind='netbird.rebuild_hold';")
        sql("fixture_nb_hold", f"SELECT goat_netbird_rebuild_hold('r1', ARRAY['role','gear'], 'rebuild', '{RH}');", fail=True)
        assert member("role", "r1") == "1", "a staged rebuild hold moved the peer"
        hold("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_hold", "goat_revocation_kind_live('netbird.rebuild_hold')", "the rebuild hold kind did not go live")
        for bad in (f"'r1', ARRAY['role'], 'rebuild', 'fixture'", f"'r1', ARRAY['role'], 'role', '{RH}'",
                    f"'r/1', ARRAY['role'], 'rebuild', '{RH}'", f"'r1', ARRAY['ro/le'], 'rebuild', '{RH}'"):
            sql("fixture_nb_hold", "SELECT goat_netbird_rebuild_hold(" + bad + ");", fail=True)
        print("PASS a staged rebuild hold records nothing; one naming no extract, or its hold group as a held group, is refused", flush=True)

        assert hold(f"SELECT goat_netbird_rebuild_hold('r1', ARRAY['role','gear'], 'rebuild', '{RH}');") == "2"
        assert hold(f"SELECT goat_netbird_rebuild_hold('r2', ARRAY[]::text[], 'rebuild', '{RH}');") == "0"
        assert member("role", "r1") == "0" and member("gear", "r1") == "0", "a rebuild hold left the peer in a group"
        assert member("rebuild", "r1") == "1" and member("rebuild", "r2") == "1", "a rebuild hold did not put the peer in the hold group"
        assert hold("SELECT count(*) FROM goat_revocations WHERE kind='netbird.hold' AND subject_id LIKE 'r1/%';") == "0", \
            "a rebuild hold was recorded as a probation hold"
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','r1');")
        hold("""SET session_replication_role=replica;
                INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','gear','r1');
                DELETE FROM group_peers WHERE group_id='rebuild' AND peer_id='r1';
                SET session_replication_role=origin;""")
        assert member("role", "r1") == "0" and member("gear", "r1") == "0", "a write put a rebuild-held peer back in a group"
        assert member("rebuild", "r1") == "1", "a replicated delete took a rebuild-held peer out of the hold group"
        print("PASS a rebuild hold moves the peer into the import's hold group; no write, local or replicated, undoes it", flush=True)

        # A probation hold made during the rebuild hold outlives the release.
        assert hold("SELECT goat_netbird_hold('r1', ARRAY['gear'], 'prob', 'quarantine-lane');") == "1"
        sql("fixture_nb_hold", "SELECT goat_netbird_rebuild_release('r1', 'fixture');", fail=True)
        assert hold(f"SELECT goat_netbird_rebuild_release('r1', '{RR}');") == "{role}", "the release returned a group a probation hold keeps"
        assert hold(f"SELECT goat_netbird_rebuild_release('r1', '{RR}');") == "{}", "a second release found a rebuild hold"
        check("fixture_nb_hold", "goat_revoked('netbird.hold','r1/gear') AND NOT goat_revoked('netbird.rebuild_hold','r1/+rebuild')",
              "the release cancelled the probation hold, or left its own")
        hold("DELETE FROM group_peers WHERE group_id='rebuild' AND peer_id='r1';")
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','r1'),('acct','gear','r1');")
        assert member("rebuild", "r1") == "0", "a released peer could not leave the hold group"
        assert member("role", "r1") == "1" and member("gear", "r1") == "0", "the release lifted the probation hold, or kept its own"
        check("fixture_nb_hold", f"(SELECT bool_and(actor = '{RR}') FROM goat_revocations WHERE kind='netbird.rebuild_hold' AND action='reinstate')",
              "a release does not name its validation record")
        print("PASS the rebuild release cancels only rebuild holds, names its record, and leaves a probation hold standing", flush=True)

        # Two releases of different kinds for one peer and group, at once: the
        # second waits for the first and returns the group, so one of them puts
        # the peer back. Without the release lock each reads the other's hold
        # as standing and neither returns it.
        hold("INSERT INTO peers(id, account_id) VALUES ('r3','acct');")
        assert hold("SELECT goat_netbird_hold('r3', ARRAY['gear'], 'prob', 'quarantine-lane');") == "1"
        assert hold(f"SELECT goat_netbird_rebuild_hold('r3', ARRAY['gear'], 'rebuild', '{RH}');") == "1"
        first = psql_background("fixture_nb_hold", """BEGIN;
            SELECT goat_netbird_hold_release('r3', 'fixture');
            SELECT pg_sleep(5);
            COMMIT;""")
        wait_sleeping("fixture_nb_hold")
        second = hold(f"SELECT goat_netbird_rebuild_release('r3', '{RR}');")
        assert first.wait(timeout=60) == 0, first.stderr.read()
        assert first.stdout.read().split()[0] == "{gear}", "the probation release did not return its group"
        assert second == "{gear}", "a rebuild release run beside a probation release did not return the group neither now holds"
        sql("fixture_nb_hold", f"BEGIN ISOLATION LEVEL REPEATABLE READ; SELECT goat_netbird_rebuild_release('r3', '{RR}'); COMMIT;", fail=True)
        print("PASS two releases of one peer's holds run one after the other; the second returns the group the first freed", flush=True)

        # A hold of a peer waits for a release of that peer in flight, so the
        # release sees every hold made here before it.
        hold("INSERT INTO peers(id, account_id) VALUES ('r4','acct');")
        assert hold("SELECT goat_netbird_hold('r4', ARRAY['gear'], 'prob', 'quarantine-lane');") == "1"
        releasing = psql_background("fixture_nb_hold", """BEGIN;
            SELECT goat_netbird_hold_release('r4', 'fixture');
            SELECT pg_sleep(5);
            COMMIT;""")
        wait_sleeping("fixture_nb_hold")
        blocked = psql("fixture_nb_hold", f"SET lock_timeout = '1s'; SELECT goat_netbird_rebuild_hold('r4', ARRAY['gear'], 'rebuild', '{RH}');")
        assert blocked.returncode != 0 and "lock timeout" in blocked.stderr, \
            "a rebuild hold did not wait for a release of the same peer in flight: " + blocked.stdout + blocked.stderr
        assert releasing.wait(timeout=60) == 0, releasing.stderr.read()
        assert hold(f"SELECT goat_netbird_rebuild_hold('r4', ARRAY['gear'], 'rebuild', '{RH}');") == "1"
        check("fixture_nb_hold", "goat_revoked('netbird.rebuild_hold','r4/gear')", "a hold made after a release was cancelled")
        assert hold(f"SELECT goat_netbird_rebuild_release('r4', '{RR}');") == "{gear}"
        print("PASS a hold of a peer waits for a release of that peer in flight, and stands once made", flush=True)

        # A hold of the same peer and group replicated in from another site
        # while a release is writing its cancels takes no lock here. The
        # release cancels only the hold events it read, so the late hold
        # stands and the guard keeps the peer out. A fixture trigger parks the
        # release at its first cancel until the other site's hold has landed.
        hold("""CREATE FUNCTION fixture_park_reinstate() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM pg_advisory_lock(4242); PERFORM pg_advisory_unlock(4242); RETURN NEW; END $$;
                CREATE TRIGGER fixture_park_reinstate BEFORE INSERT ON goat_revocations
                  FOR EACH ROW WHEN (NEW.action = 'reinstate') EXECUTE FUNCTION fixture_park_reinstate();""")
        hold("CREATE TABLE fixture_park_gate(x int);")
        for kind, peer, take, release, actor in (
                ("netbird.hold", "r5", "goat_netbird_hold('r5', ARRAY['g1','g2'], 'prob', 'quarantine-lane')",
                 "goat_netbird_hold_release('r5', 'fixture')", "site-b-operator"),
                ("netbird.rebuild_hold", "r6", f"goat_netbird_rebuild_hold('r6', ARRAY['g1','g2'], 'rebuild', '{RH}')",
                 f"goat_netbird_rebuild_release('r6', '{RR}')", RH)):
            hold(f"INSERT INTO peers(id, account_id) VALUES ('{peer}','acct');")
            assert hold(f"SELECT {take};") == "2"
            # The blocker keeps the lock until the replicated hold has
            # committed and the test opens the gate, so the release cannot
            # finish before that hold exists.
            parked = psql_background("fixture_nb_hold", """SELECT pg_advisory_lock(4242);
                DO $$ BEGIN
                  FOR i IN 1..1200 LOOP
                    EXIT WHEN EXISTS (SELECT 1 FROM fixture_park_gate);
                    PERFORM pg_sleep(0.05);
                  END LOOP;
                  IF NOT EXISTS (SELECT 1 FROM fixture_park_gate) THEN RAISE EXCEPTION 'the park gate never opened'; END IF;
                END $$;
                SELECT pg_advisory_unlock(4242);""")
            wait_sleeping("fixture_nb_hold")
            releasing = psql_background("fixture_nb_hold", f"SELECT {release};")
            for _ in range(120):
                if hold("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = 4242 AND NOT granted;") == "1":
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("the release never reached its first cancel")
            hold(f"""SET session_replication_role=replica;
                    INSERT INTO goat_revocations(kind, subject_id, action, actor, site) VALUES ('{kind}','{peer}/g2','revoke','{actor}','site-b');
                    SET session_replication_role=origin;""")
            assert hold("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = 4242 AND NOT granted;") == "1", \
                "the release was not still parked when the replicated hold committed"
            hold("INSERT INTO fixture_park_gate VALUES (1);")
            assert parked.wait(timeout=90) == 0, parked.stderr.read()
            assert releasing.wait(timeout=60) == 0, releasing.stderr.read()
            assert releasing.stdout.read().split()[0] == "{g1,g2}", "the release did not return the groups it read"
            check("fixture_nb_hold", f"goat_revoked('{kind}','{peer}/g2') AND NOT goat_revoked('{kind}','{peer}/g1')",
                  f"a {kind} replicated in during a release was cancelled with the holds the release read")
            hold(f"INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','g1','{peer}'),('acct','g2','{peer}');")
            assert member("g1", peer) == "1" and member("g2", peer) == "0", "the guard did not keep the peer out of the group a late hold holds"
            hold("DELETE FROM fixture_park_gate;")
        hold("DROP TRIGGER fixture_park_reinstate ON goat_revocations; DROP FUNCTION fixture_park_reinstate(); DROP TABLE fixture_park_gate;")
        print("PASS a hold replicated in while a release writes its cancels stands, and keeps the peer out", flush=True)
        hold("DROP ROLE IF EXISTS fixture_nb_caller; CREATE ROLE fixture_nb_caller;")
        check("fixture_nb_hold", "has_function_privilege('fixture_nb_caller', 'goat_netbird_peer_lock(text)', 'EXECUTE') "
                                 "AND has_function_privilege('fixture_nb_caller', 'goat_netbird_hold(text,text[],text,text)', 'EXECUTE')",
              "a role that may call goat_netbird_hold may not take the peer lock it calls")
        hold("DROP ROLE fixture_nb_caller;")
        print("PASS the peer lock has the callers goat_netbird_hold has", flush=True)

        sql("fixture_nb_hold", (GUARDS / "netbird-rebuild-hold-remove.sql").read_text())
        check("fixture_nb_hold", "NOT goat_revocation_kind_live('netbird.rebuild_hold') "
                                 "AND to_regprocedure('goat_netbird_rebuild_hold(text,text[],text,text)') IS NULL",
              "the remove script left the rebuild hold live")
        sql("fixture_nb_hold", guards["netbird"])
        hold("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        print("PASS netbird-rebuild-hold-remove.sql takes the kind out of live before a rollback", flush=True)

        # A group save still in flight when the hold is recorded is taken back
        # out when it commits: the recording waits for it.
        hold("DELETE FROM group_peers WHERE group_id='role' AND peer_id='p3';")
        inflight = psql_background("fixture_nb_hold", """BEGIN;
            INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p3');
            SELECT pg_sleep(3);
            COMMIT;""")
        time.sleep(1)
        hold("SELECT goat_netbird_hold('p3', ARRAY['role'], 'prob', 'fixture');")
        assert inflight.wait(timeout=60) == 0, inflight.stderr.read()
        assert member("role", "p3") == "0", "a group save in flight put the peer back after its hold was recorded"
        print("PASS a group save still in flight when the hold is recorded leaves the peer out once it commits", flush=True)

        hold("""CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                LANGUAGE plpgsql AS $$ BEGIN RETURN 0; END $$;""")
        check("fixture_nb_hold", "NOT goat_revocation_kind_live('netbird.hold')", "the hold kind stays live under an apply without it")
        sql("fixture_nb_hold", "SELECT goat_netbird_hold('p5', ARRAY['role'], 'prob', 'fixture');", fail=True)
        # The site can no longer take a release of the kind, so the hold
        # guards stand down: p1's group writes go through as written.
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p1');")
        hold("DELETE FROM group_peers WHERE group_id='prob' AND peer_id='p1';")
        assert member("role", "p1") == "1" and member("prob", "p1") == "0", "the hold guards kept enforcing under an apply without the kind"
        hold("DELETE FROM group_peers WHERE group_id='role' AND peer_id='p1'; INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','prob','p1');")
        hold(guards["netbird"])
        hold("SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check("fixture_nb_hold", "goat_revocation_kind_live('netbird.hold')", "reinstalling the guard did not bring the hold kind back")
        hold((GUARDS / "netbird-hold-remove.sql").read_text())
        hold((GUARDS / "netbird-hold-remove.sql").read_text())
        check("fixture_nb_hold", "NOT goat_revocation_kind_live('netbird.hold')", "the removal step left the hold kind live")
        assert hold("SELECT count(*) FROM pg_trigger WHERE tgname IN ('goat_guard_hold','goat_guard_hold_keep');") == "0", "the removal step left a hold guard"
        hold("INSERT INTO group_peers(account_id, group_id, peer_id) VALUES ('acct','role','p1');")
        hold(guards["netbird"])
        print("PASS an older apply turns the hold kind off; the removal step drops its guard and is idempotent", flush=True)
        sql("fixture_nb", "SELECT goat_netbird_hold('p1', ARRAY['role'], 'prob', 'fixture');", fail=True)
        print("PASS a site with no group_peers table records no hold", flush=True)

        # NetBird's group writes lock the group row FOR UPDATE, then write
        # group_peers. A hold recorded meanwhile waits for that, not deadlocks.
        sql("fixture_nb_hold_fk", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, blocked boolean NOT NULL DEFAULT false);
            CREATE TABLE peers(id text PRIMARY KEY, account_id text, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            CREATE TABLE groups(id text PRIMARY KEY, account_id text);
            CREATE TABLE group_peers(account_id text, group_id text NOT NULL REFERENCES groups(id) ON DELETE CASCADE, peer_id text NOT NULL,
                                     PRIMARY KEY (group_id, peer_id));
            INSERT INTO groups VALUES ('g','acct'),('q','acct');
            INSERT INTO peers(id, account_id) VALUES ('p11','acct'),('p12','acct');
            INSERT INTO group_peers VALUES ('acct','g','p11');
        """)
        sql("fixture_nb_hold_fk", guards["netbird"])
        sql("fixture_nb_hold_fk", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        netbird_save = psql_background("fixture_nb_hold_fk", """BEGIN;
            SELECT 1 FROM groups WHERE id='q' FOR UPDATE;
            SELECT pg_sleep(3);
            INSERT INTO group_peers VALUES ('acct','q','p12');
            COMMIT;""")
        time.sleep(1)
        assert sql("fixture_nb_hold_fk", "SELECT goat_netbird_hold('p11', ARRAY['g'], 'q', 'fixture');") == "1"
        assert netbird_save.wait(timeout=60) == 0, netbird_save.stderr.read()
        check("fixture_nb_hold_fk", "(SELECT count(*) FROM group_peers WHERE group_id='q') = 2 AND NOT EXISTS (SELECT 1 FROM group_peers WHERE group_id='g')",
              "a hold recorded during a NetBird group write did not land beside it")
        print("PASS a hold recorded while NetBird writes the probation group waits for it instead of deadlocking", flush=True)

        # A second populated site has independent history before membership.
        # No session_replication_role trick copies history: exercise the actual
        # importer with JSON snapshots as the Ansible tasks do.
        sql("fixture_nb_peer", """
            CREATE TABLE setup_keys(id text PRIMARY KEY, revoked boolean NOT NULL DEFAULT false);
            CREATE TABLE users(id text PRIMARY KEY, blocked boolean NOT NULL DEFAULT false);
            CREATE TABLE peers(id text PRIMARY KEY, user_id text, peer_status_login_expired boolean NOT NULL DEFAULT false);
            INSERT INTO users VALUES ('peer-user',true);
        """)
        sql("fixture_kr_peer", schema + f"INSERT INTO identities VALUES ('{ACTIVE}','inactive',now());")
        for local, peer, kind in (("fixture_nb","fixture_nb_peer","netbird"), ("fixture_kr","fixture_kr_peer","kratos")):
            sql(peer,guards[kind])
            def snapshot(db):
                return sql(db,"SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY id),'[]'::jsonb) FROM goat_revocations r;")
            def merge(db, events, fail=False):
                return sql(db,"SELECT goat_revocations_merge('"+events.replace("'","''")+"'::jsonb);",fail=fail)
            original_peer = json.loads(snapshot(peer))
            original_local = json.loads(snapshot(local))
            merge(local,snapshot(peer))
            merge(peer,snapshot(local))
            union = snapshot(local)
            assert json.loads(union)==json.loads(snapshot(peer)), "history union differs"
            assert all(row in json.loads(union) for row in original_peer+original_local), "event metadata changed"
            assert merge(local,union)=="0" and merge(peer,union)=="0", "reimport not idempotent"
            # A reused ID with a different actor must roll back the entire
            # batch, including previously inserted events and their triggers.
            collision=json.loads(union)[0]
            collision['actor']='conflicting actor'
            fresh=dict(collision,id=str(uuid.uuid4()),actor='fixture-new-event')
            merge(local,json.dumps([fresh,collision]),fail=True)
            assert snapshot(local)==union,"collision partially changed history"
            merge(local,'{}',fail=True)
            merge(local,'[{"kind":"kratos.identity"}]',fail=True)
            for statement in ["UPDATE goat_revocations SET actor='overwrite'", "DELETE FROM goat_revocations"]:
                sql(local,"SET session_replication_role=replica; "+statement+";",fail=True)
            assert snapshot(local)==union,"replica mode rewrote append-only history"
        print("PASS two-site snapshots preserve event identity, union, idempotence and atomic collision refusal",flush=True)

        # An identity revoked at two sites: each deactivation stamps its own
        # clock, so the stamp is taken from the ledger, the latest revoke
        # event, at every site and on every write; a backfilled event (at
        # -infinity) never becomes a stamp.
        stamped = "00000000-0000-4000-8000-000000000003"
        stamp = lambda: sql("fixture_kr", f"SELECT state_changed_at = goat_revoked_at('kratos.identity','{stamped}') "
                                          f"FROM identities WHERE id='{stamped}';")
        sql("fixture_kr", f"INSERT INTO identities VALUES ('{stamped}','active',now());")
        sql("fixture_kr", f"UPDATE identities SET state='inactive', state_changed_at='2001-01-01 00:00:00+00' WHERE id='{stamped}';")
        assert stamp() == "t", "a local deactivation kept this site's own stamp"
        sql("fixture_kr", f"""SET session_replication_role=replica;
            INSERT INTO goat_revocations(kind,subject_id,action,actor,site,at)
            VALUES ('kratos.identity','{stamped}','revoke','kratos','site-b',now() + interval '1 second');""")
        assert stamp() == "t", "a revoke arriving from another site did not move the stamp to the latest event"
        sql("fixture_kr", f"SET session_replication_role=replica; UPDATE identities SET state_changed_at='2002-01-01 00:00:00+00' WHERE id='{stamped}';")
        assert stamp() == "t", "a replicated row carried another site's stamp past the guard"
        sql("fixture_kr", "SELECT goat_revocation_sweep();")
        check("fixture_kr", f"isfinite(state_changed_at) FROM identities WHERE id='{IDENTITY}'", "a backfilled revoke became a stamp")
        print("PASS a revoked identity's state_changed_at is the latest revoke event at every site", flush=True)

        # Group removals (kratos.identity.group): an identity row carries its
        # admin-managed groups in metadata_public.groups.
        G = "fixture_kr_group"
        groups_of = lambda i: sql(G, f"SELECT metadata_public->'groups' FROM identities WHERE id='{i}';")
        group_events = lambda i, g, action: sql(G, "SELECT count(*) FROM goat_revocations WHERE kind='kratos.identity.group' "
                                                f"AND subject_id='{i}/{g}' AND action='{action}';")
        sql(G, f"""
            CREATE TABLE identities(id uuid PRIMARY KEY,state text NOT NULL,state_changed_at timestamptz,metadata_public jsonb);
            CREATE TABLE sessions(id text PRIMARY KEY,identity_id uuid);
            INSERT INTO identities VALUES
              ('{IDENTITY}','active',now(),'{{"groups":["ops","eng","team/a",7],"note":"kept"}}'),
              ('{ACTIVE}','active',now(),'{{"groups":["ops"]}}');
            INSERT INTO sessions VALUES ('group-session','{IDENTITY}');
        """)
        sql(G, guards["kratos"])
        sql(G, f"""UPDATE identities SET metadata_public='{{"groups":["ops"]}}' WHERE id='{ACTIVE}';""")
        sql(G, f"""UPDATE identities SET metadata_public='{{"groups":[]}}' WHERE id='{ACTIVE}';""")
        assert group_events(ACTIVE, "ops", "revoke") == "0", "a staged group kind was recorded before it was live"
        sql(G, f"""UPDATE identities SET metadata_public='{{"groups":["ops"]}}' WHERE id='{ACTIVE}';""")
        assert groups_of(ACTIVE) == '["ops"]', "a group was stripped while its kind was staged"
        print("PASS a staged group kind records and strips nothing until it is live", flush=True)

        sql(G, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(G, "goat_revocation_kind_live('kratos.identity.group')", "the group kind did not go live")
        sql(G, f"""UPDATE identities SET metadata_public=jsonb_set(metadata_public,'{{groups}}','["eng",7]') WHERE id='{IDENTITY}';""")
        assert group_events(IDENTITY, "ops", "revoke") == "1", "removing ops was not captured"
        assert group_events(IDENTITY, "team/a", "revoke") == "1", "removing a group whose name holds '/' was not captured"
        assert group_events(IDENTITY, "eng", "revoke") == "0", "a kept group was captured"
        check(G, f"goat_revoked('kratos.identity.group', goat_group_subject('{IDENTITY}','team/a'))",
              "the subject of a group whose name holds '/' does not round-trip")
        check(G, f"goat_group_subject_group(goat_group_subject('{IDENTITY}','team/a'))='team/a' "
                 f"AND goat_group_subject_identity(goat_group_subject('{IDENTITY}','team/a'))='{IDENTITY}'",
              "a group subject does not split back into identity and group")
        check(G, "count(*)=1 FROM sessions WHERE id='group-session'", "a group removal ended the person's sessions")
        print("PASS removing a group records one revoke per group, '/' in a name included; sessions stay", flush=True)

        stale = '{"groups":["ops","eng","team/a",7,"new"],"note":"kept"}'
        sql(G, f"SET session_replication_role=replica; UPDATE identities SET metadata_public='{stale}' WHERE id='{IDENTITY}';")
        assert groups_of(IDENTITY) == '["eng", 7, "new"]', "a replicated stale row re-added a removed group: " + groups_of(IDENTITY)
        sql(G, f"UPDATE identities SET metadata_public='{stale}' WHERE id='{IDENTITY}';")
        assert groups_of(IDENTITY) == '["eng", 7, "new"]', "a local whole-row save re-added a removed group"
        check(G, f"metadata_public->>'note'='kept' FROM identities WHERE id='{IDENTITY}'", "the guard changed other metadata")
        assert group_events(IDENTITY, "ops", "revoke") == "1", "a stripped write captured the removal again"
        sql(G, f"""SET session_replication_role=replica;
                   INSERT INTO identities VALUES ('00000000-0000-4000-8000-000000000003','active',now(),'{{"groups":["ops"]}}');""")
        print("PASS a replicated or local write cannot re-add a removed group; other groups and metadata kept", flush=True)

        # A removal made at another site lands as a ledger row; its re-apply
        # takes the group off here without recording a second removal.
        event = json.dumps([{"id": str(uuid.uuid4()), "kind": "kratos.identity.group", "subject_id": IDENTITY + "/eng",
                             "action": "revoke", "at": "2026-01-01T00:00:00Z", "actor": "peer-operator", "site": "peer",
                             "cancels": None}])
        assert sql(G, f"SELECT goat_revocations_merge('{event}'::jsonb);") == "1"
        assert groups_of(IDENTITY) == '[7, "new"]', "a replicated removal was not applied: " + groups_of(IDENTITY)
        assert group_events(IDENTITY, "eng", "revoke") == "1", "the re-apply recorded its own correction"
        print("PASS a removal from another site is applied on arrival and records nothing new", flush=True)

        sql(G, f"SELECT goat_reinstate_identity_group('{IDENTITY}','ops','');", fail=True)
        sql(G, f"SELECT goat_reinstate_identity_group('{IDENTITY}','','fixture-operator');", fail=True)
        sql(G, "SELECT goat_reinstate_identity_group('00000000-0000-4000-8000-0000000000ff','ops','fixture-operator');", fail=True)
        assert groups_of(IDENTITY) == '[7, "new"]', "a reinstatement wrote a group"
        assert sql(G, f"SELECT goat_reinstate_identity_group('{IDENTITY}','ops','fixture-operator');") == "t"
        assert groups_of(IDENTITY) == '[7, "new"]', "a reinstatement wrote a group"
        sql(G, f"""UPDATE identities SET metadata_public=jsonb_set(metadata_public,'{{groups}}','["ops","team/a",7,"new"]')
                   WHERE id='{IDENTITY}';""")
        assert groups_of(IDENTITY) == '["ops", 7, "new"]', "a reinstated group was stripped, or another one let back"
        # A removal the reinstating site never saw still stands when it lands.
        late = json.dumps([{"id": str(uuid.uuid4()), "kind": "kratos.identity.group", "subject_id": IDENTITY + "/ops",
                            "action": "revoke", "at": "2000-01-01T00:00:00Z", "actor": "peer-operator", "site": "peer",
                            "cancels": None}])
        sql(G, f"SELECT goat_revocations_merge('{late}'::jsonb);")
        assert groups_of(IDENTITY) == '[7, "new"]', "a removal the reinstating site never saw was lost"
        print("PASS only goat_reinstate_identity_group gives a group back; an unseen removal still wins", flush=True)

        # A whole-row save built from a read taken before a replicated grant
        # landed drops that group, and is recorded as its removal: the hub's
        # next grant of it is then held, and names the reinstatement.
        sql(G, f"""SET session_replication_role=replica;
                   UPDATE identities SET metadata_public=jsonb_set(metadata_public,'{{groups}}','[7,"new","late"]') WHERE id='{IDENTITY}';""")
        sql(G, f"""UPDATE identities SET metadata_public=jsonb_set(metadata_public,'{{groups}}','[7,"new"]') WHERE id='{IDENTITY}';""")
        assert group_events(IDENTITY, "late", "revoke") == "1", "a stale save after a replicated grant was not recorded"
        print("PASS a local save built from a read before a replicated grant records that group's removal", flush=True)

        # Rollback without the remove script: an older copy of kratos.sql
        # replaces goat_revocation_apply with one that has no group branch
        # and leaves the group triggers. The kind then reads as not live and
        # not accepted: a local removal saves and records nothing.
        sql(G, """CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                  LANGUAGE plpgsql AS $$
                  BEGIN
                    CASE p_kind
                      WHEN 'kratos.identity' THEN RETURN 0;
                      WHEN 'kratos.identity.deleted' THEN RETURN 0;
                    END CASE;
                  END $$;""")
        check(G, "NOT goat_revocation_kind_live('kratos.identity.group')", "the kind stays live under an apply without it")
        check(G, "NOT (goat_revocation_kinds_report()->'accepts' ? 'kratos.identity.group') "
                 "AND NOT (goat_revocation_kinds_report()->'live' ? 'kratos.identity.group')",
              "the report still offers the kind to peers")
        before = sql(G, "SELECT count(*) FROM goat_revocations;")
        sql(G, f"""UPDATE identities SET metadata_public=jsonb_set(metadata_public,'{{groups}}','[7]') WHERE id='{IDENTITY}';""")
        assert sql(G, "SELECT count(*) FROM goat_revocations;") == before, "a removal was recorded under an apply without the kind"
        assert sql(G, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));") == "{}", \
            "reconcile made the kind live under an apply without it"
        sql(G, guards["kratos"])
        sql(G, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(G, "goat_revocation_kind_live('kratos.identity.group')", "reinstalling the guard did not bring the kind back")
        print("PASS an older apply installed over the guard turns the group kind off: removals save, nothing is offered", flush=True)

        sql(G, (GUARDS / "kratos-identity-group-remove.sql").read_text())
        check(G, "NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname IN ('goat_guard_groups','goat_capture_groups'))",
              "the removal script left a group trigger")
        check(G, "NOT EXISTS (SELECT 1 FROM goat_revocation_kinds_live WHERE kind='kratos.identity.group')",
              "the removal script left the group kind live")
        check(G, "to_regprocedure('goat_revocation_kinds_report()') IS NULL", "the removal script left the kinds report")
        sql(G, (GUARDS / "kratos-identity-group-remove.sql").read_text())
        sql(G, guards["kratos"])
        check(G, "NOT goat_revocation_kind_live('kratos.identity.group')", "a reinstall made the group kind live by itself")
        print("PASS the removal script takes the group kind out at a site and is idempotent; a reinstall stages it again",
              flush=True)

        # Session ends (kratos.sessions), on a sessions table shaped as Kratos
        # makes it: issued_at and expires_at are UTC without zone, and an
        # identity delete cascades to its sessions.
        S = "fixture_kr_sess"
        P, Q, D, R, E = (f"00000000-0000-4000-8000-00000000005{n}" for n in range(5))
        sess_events = lambda i: sql(S, "SELECT count(*) FROM goat_revocations WHERE kind='kratos.sessions' "
                                       f"AND subject_id='{i}' AND action='revoke';")
        def login(name, identity, issued="0 minutes", expires="1 day"):
            sql(S, f"INSERT INTO sessions(id, identity_id, issued_at, expires_at) VALUES ('{name}', '{identity}', "
                   f"(clock_timestamp() AT TIME ZONE 'UTC') - interval '{issued}', "
                   f"(clock_timestamp() AT TIME ZONE 'UTC') + interval '{expires}');")
        held = lambda name: sql(S, f"SELECT count(*) FROM sessions WHERE id='{name}';") == "1"
        sql(S, f"""
            CREATE TABLE identities(id uuid PRIMARY KEY,state text NOT NULL,state_changed_at timestamptz,metadata_public jsonb);
            CREATE TABLE sessions(id text PRIMARY KEY,
                                  identity_id uuid NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
                                  issued_at timestamp NOT NULL, expires_at timestamp NOT NULL,
                                  active boolean NOT NULL DEFAULT true);
            INSERT INTO identities VALUES ('{P}','active',now(),'{{}}'),('{Q}','active',now(),'{{}}'),
                                          ('{D}','active',now(),'{{}}'),('{R}','active',now(),'{{}}'),
                                          ('{E}','active',now(),'{{}}');
        """)
        sql(S, guards["kratos"])
        check(S, "EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='goat_capture_sessions')", "the session capture was not installed")
        login("p-staged", P)
        sql(S, f"DELETE FROM sessions WHERE identity_id='{P}';")
        assert sess_events(P) == "0", "a staged session kind was recorded before it was live"
        print("PASS a staged session kind records nothing until it is live", flush=True)

        sql(S, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(S, "goat_revocation_kind_live('kratos.sessions')", "the session kind did not go live")
        login("p-1", P); login("p-2", P); login("q-1", Q)
        sql(S, f"DELETE FROM sessions WHERE identity_id='{P}';")
        assert sess_events(P) == "1", "a revoke-all of an identity's sessions was not recorded once"
        assert held("q-1") and sess_events(Q) == "0", "another identity's session or record was touched"
        sql(S, "UPDATE sessions SET active=false WHERE id='q-1';")
        login("q-expired", Q, issued="2 days", expires="-1 hour")
        sql(S, "DELETE FROM sessions WHERE expires_at <= clock_timestamp() AT TIME ZONE 'UTC';")
        assert sess_events(Q) == "0", "a single-session revoke or the expiry cleanup was recorded as a revoke-all"
        login("d-1", D)
        sql(S, f"DELETE FROM identities WHERE id='{D}';")
        assert sess_events(D) == "0", "an identity delete's cascade was recorded as a session revoke"
        login("r-1", R)
        sql(S, f"UPDATE identities SET state='inactive' WHERE id='{R}';")
        assert not held("r-1") and sess_events(R) == "0", \
            "a deactivation did not end the sessions, or its session delete was recorded as a separate revoke"
        # Kratos's revoke-all deletes expired rows too and answers 204: a
        # person whose only rows at this site have expired is still recorded.
        login("e-expired", E, issued="3 days", expires="-2 days")
        sql(S, f"DELETE FROM sessions WHERE identity_id = '{E}';")
        assert sess_events(E) == "1", "a revoke-all over expired rows only was not recorded"
        print("PASS a revoke-all is recorded once, expired rows only included; a single-session revoke, expiry cleanup, "
              "identity delete and deactivation are not", flush=True)

        # Arrival from another site: every session held here ends, a login
        # made after the event's own time (while cut off) included.
        # p-cutoff is issued after the latest revoke, p-ahead by a clock ahead
        # of this database's: only the arrival rule ends them.
        login("p-before", P, issued="2 hours"); login("p-cutoff", P); login("p-ahead", P, issued="-2 minutes")
        sql(S, f"""SET session_replication_role=replica;
                   INSERT INTO goat_revocations(kind,subject_id,action,at,actor,site)
                   VALUES ('kratos.sessions','{P}','revoke',now() - interval '1 hour','kratos','site-b');
                   SET session_replication_role=origin;""")
        assert not held("p-before") and not held("p-cutoff") and not held("p-ahead"), \
            "a session survived the arrival of a revoke-all"
        assert sess_events(P) == "2", "the arrival recorded a new revoke"
        # A later re-apply ends only sessions issued up to the latest revoke.
        login("p-old", P, issued="3 hours"); login("p-later", P)
        sql(S, "SELECT goat_revocation_sweep();")
        assert not held("p-old"), "a re-apply kept a session issued before the revoke"
        assert held("p-later"), "a re-apply ended a login made after the revoke"
        assert sess_events(P) == "2", "a re-apply recorded a new revoke"
        print("PASS on arrival every session ends; a re-apply ends only those issued up to the revoke and records nothing", flush=True)

        sql(S, """CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                  LANGUAGE plpgsql AS $$
                  BEGIN
                    CASE p_kind
                      WHEN 'kratos.identity' THEN RETURN 0;
                      WHEN 'kratos.identity.deleted' THEN RETURN 0;
                      WHEN 'kratos.identity.group' THEN RETURN 0;
                    END CASE;
                  END $$;""")
        check(S, "NOT goat_revocation_kind_live('kratos.sessions')", "the session kind stays live under an apply without it")
        check(S, "NOT (goat_revocation_kinds_report()->'accepts' ? 'kratos.sessions') "
                 "AND NOT (goat_revocation_kinds_report()->'live' ? 'kratos.sessions')",
              "the report still offers the session kind to peers")
        sql(S, f"DELETE FROM sessions WHERE identity_id='{P}';")
        assert sess_events(P) == "2", "a revoke-all was recorded under an apply without the kind"
        assert "kratos.sessions" not in sql(S, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));"), \
            "reconcile made the session kind live under an apply without it"
        sql(S, guards["kratos"])
        sql(S, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(S, "goat_revocation_kind_live('kratos.sessions')", "reinstalling the guard did not bring the session kind back")
        print("PASS an older apply installed over the guard turns the session kind off", flush=True)

        # A copy installed over a ledger that holds a kind it does not list (a
        # rollback after a newer copy recorded it) installs: the ledger keeps
        # every row, and the check refuses only new rows of that kind.
        sql(S, """ALTER TABLE goat_revocations DROP CONSTRAINT goat_revocations_kind_check;
                  INSERT INTO goat_revocations(kind,subject_id,action,actor) VALUES ('kratos.future','x','revoke','newer');""")
        sql(S, guards["kratos"])
        sql(S, "INSERT INTO goat_revocations(kind,subject_id,action,actor) VALUES ('kratos.future','y','revoke','newer');", fail=True)
        print("PASS a guard installs over a ledger holding a newer kind and refuses new rows of it", flush=True)

        sql(S, (GUARDS / "kratos-sessions-remove.sql").read_text())
        check(S, "NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='goat_capture_sessions')",
              "the removal script left the session capture")
        check(S, "NOT EXISTS (SELECT 1 FROM goat_revocation_kinds_live WHERE kind='kratos.sessions')",
              "the removal script left the session kind live")
        login("p-after-remove", P)
        sql(S, f"DELETE FROM sessions WHERE identity_id='{P}';")
        assert sess_events(P) == "2", "a revoke-all was recorded after the removal script"
        sql(S, (GUARDS / "kratos-sessions-remove.sql").read_text())
        sql(S, guards["kratos"])
        check(S, "NOT goat_revocation_kind_live('kratos.sessions')", "a reinstall made the session kind live by itself")
        print("PASS the removal script takes the session kind out at a site and is idempotent; a reinstall stages it again",
              flush=True)

        # Consent ends (hydra.consent), on tables shaped as the pinned Hydra
        # makes them: a flow per login and consent, its tokens referencing the
        # flow's consent_challenge_id with ON DELETE CASCADE, a client whose
        # delete cascades to its flows, times UTC without zone.
        H = "fixture_hy_consent"
        hy_events = lambda s: sql(H, "SELECT count(*) FROM goat_revocations WHERE kind='hydra.consent' "
                                     f"AND subject_id='{s}' AND action='revoke';")
        TOKENS = ("hydra_oauth2_access", "hydra_oauth2_refresh", "hydra_oauth2_code", "hydra_oauth2_oidc", "hydra_oauth2_pkce")
        def consent(cid, subject, client="c1", state=6, requested="0 minutes", error="'{}'"):  # Hydra's '{}' when none
            sql(H, f"INSERT INTO hydra_oauth2_flow(login_challenge, subject, client_id, state, requested_at, consent_challenge_id, consent_error) "
                   f"VALUES ('l-{cid}', '{subject}', '{client}', {state}, "
                   f"(clock_timestamp() AT TIME ZONE 'UTC') - interval '{requested}', '{cid}', {error});"
                   + "".join(f"INSERT INTO {tb}(signature, request_id, challenge_id, subject, requested_at) "
                             f"VALUES ('{tb}-{cid}', '{cid}', '{cid}', '{subject}', clock_timestamp() AT TIME ZONE 'UTC');" for tb in TOKENS))
        held_flow = lambda cid: sql(H, f"SELECT count(*) FROM hydra_oauth2_flow WHERE consent_challenge_id='{cid}';") == "1"
        held_tokens = lambda cid: sql(H, " + ".join(f"(SELECT count(*) FROM {tb} WHERE challenge_id='{cid}')" for tb in TOKENS).join(["SELECT ", ";"]))
        revoke_all = lambda s: sql(H, f"""DELETE FROM hydra_oauth2_access WHERE request_id IN (SELECT consent_challenge_id FROM hydra_oauth2_flow WHERE subject='{s}');
                                          DELETE FROM hydra_oauth2_refresh WHERE request_id IN (SELECT consent_challenge_id FROM hydra_oauth2_flow WHERE subject='{s}');
                                          DELETE FROM hydra_oauth2_flow AS hydra_oauth2_flow WHERE consent_challenge_id  IN (SELECT consent_challenge_id FROM hydra_oauth2_flow
                                                                                                        WHERE consent_challenge_id IS NOT NULL AND subject='{s}');""")
        sql(H, "CREATE TABLE hydra_client(id text PRIMARY KEY);"
               "CREATE TABLE hydra_oauth2_flow(login_challenge text PRIMARY KEY, subject text NOT NULL, "
               "client_id text NOT NULL REFERENCES hydra_client(id) ON DELETE CASCADE, state integer NOT NULL, "
               "requested_at timestamp NOT NULL, consent_challenge_id text UNIQUE, consent_error text);"
               + "".join(f"CREATE TABLE {tb}(signature text PRIMARY KEY, request_id text NOT NULL, subject text NOT NULL, "
                         f"challenge_id text REFERENCES hydra_oauth2_flow(consent_challenge_id) ON DELETE CASCADE, "
                         f"requested_at timestamp NOT NULL);" for tb in TOKENS)
               + "INSERT INTO hydra_client VALUES ('c1'), ('c2'), ('gone');")
        sql(H, guards["hydra"])
        check(H, "EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='goat_capture_consent')", "the consent capture was not installed")
        consent("s-staged", "p")
        revoke_all("p")
        assert hy_events("p") == "0", "a staged consent kind was recorded before it was live"
        print("PASS a staged consent kind records nothing until it is live", flush=True)

        sql(H, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(H, "goat_revocation_kind_live('hydra.consent')", "the consent kind did not go live")
        consent("p-1", "p"); consent("p-2", "p", client="c2"); consent("q-1", "q")
        revoke_all("p")
        assert hy_events("p") == "1", "a consent revoke of a subject was not recorded once"
        assert held_flow("q-1") and hy_events("q") == "0", "another subject's consent or record was touched"
        consent("q-old", "q", state=2, requested="2 days", error="'{\"error\":\"request_denied\"}'")
        consent("q-granted-old", "q", state=5, requested="2 days")
        # As the pinned Hydra's janitor flushes requests: one statement
        # selects them by requested_at, a second deletes them by login_challenge.
        old = sql(H, "SELECT string_agg(quote_literal(login_challenge), ',') FROM hydra_oauth2_flow "
                     "WHERE requested_at < (clock_timestamp() AT TIME ZONE 'UTC') - interval '1 day' AND state <> 6;")
        sql(H, f"DELETE FROM hydra_oauth2_flow AS hydra_oauth2_flow WHERE login_challenge in ({old});")
        assert held_flow("q-1"), "the janitor's flush ended a live consent"
        assert hy_events("q") == "0", "the janitor's flush of unfinished or denied requests was recorded as a revoke"
        consent("q-denied", "q", state=5, error="'{\"error\":\"access_denied\"}'"); consent("q-unfinished", "q", state=4)
        sql(H, "DELETE FROM hydra_oauth2_flow AS hydra_oauth2_flow WHERE consent_challenge_id  IN ('q-denied', 'q-unfinished');")
        assert hy_events("q") == "0", "a delete of a denied or unfinished consent was recorded as a revoke"
        consent("g-1", "g", client="gone")
        sql(H, "DELETE FROM hydra_client WHERE id='gone';")
        assert hy_events("g") == "0", "a client delete's cascade was recorded as a consent revoke"
        consent("c-1", "c"); consent("c-2", "c", client="c2")
        sql(H, "DELETE FROM hydra_oauth2_flow AS hydra_oauth2_flow WHERE consent_challenge_id  IN (SELECT consent_challenge_id FROM hydra_oauth2_flow "
               "WHERE consent_challenge_id IS NOT NULL AND subject='c' AND client_id='c2');")
        assert hy_events("c") == "1", "a revoke for one client was not recorded for the subject"
        assert held_flow("c-1") and held_tokens("c-1") == "5", \
            "a revoke for one client ended the subject's consent for another client at the site that revoked"
        print("PASS a consent revoke is recorded once per subject; the janitor's flush and a client delete's cascade are not; "
              "at the revoking site only what Hydra deleted ends",
              flush=True)

        # Arrival from another site: every consent of the subject held here
        # ends with its tokens, one given after the event's own time
        # included; the tokens go by explicit delete, since a replicated
        # apply runs with foreign-key cascades off.
        consent("p-before", "p", requested="2 hours"); consent("p-cutoff", "p"); consent("p-ahead", "p", requested="-2 minutes")
        sql(H, """SET session_replication_role=replica;
                  INSERT INTO goat_revocations(kind,subject_id,action,at,actor,site)
                  VALUES ('hydra.consent','p','revoke',now() - interval '1 hour','hydra','site-b');
                  SET session_replication_role=origin;""")
        for cid in ("p-before", "p-cutoff", "p-ahead"):
            assert not held_flow(cid) and held_tokens(cid) == "0", f"a consent or token survived the arrival: {cid}"
        assert held_flow("q-1") and held_tokens("q-1") == "5", "the arrival touched another subject"
        assert hy_events("p") == "2", "the arrival recorded a new revoke"
        # A later re-apply ends only consents given up to the latest revoke.
        consent("p-old", "p", requested="3 hours"); consent("p-later", "p")
        # The call's text names the flow table, as an operator's might: the
        # re-apply's own deletes must still record nothing.
        sql(H, "SELECT goat_revocation_sweep() WHERE NOT EXISTS (SELECT 1 FROM hydra_oauth2_flow WHERE false);")
        assert not held_flow("p-old") and held_tokens("p-old") == "0", "a re-apply kept a consent given before the revoke"
        assert held_flow("p-later"), "a re-apply ended a consent given after the revoke"
        assert hy_events("p") == "2", "a re-apply recorded a new revoke"
        print("PASS on arrival every consent and its tokens end; a re-apply ends only those given up to the revoke and records nothing",
              flush=True)

        sql(H, """CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
                  LANGUAGE plpgsql AS $$ BEGIN RETURN 0; END $$;""")
        check(H, "NOT goat_revocation_kind_live('hydra.consent')", "the consent kind stays live under an apply without it")
        revoke_all("p")
        assert hy_events("p") == "2", "a consent revoke was recorded under an apply without the kind"
        sql(H, guards["hydra"])
        sql(H, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(H, "goat_revocation_kind_live('hydra.consent')", "reinstalling the guard did not bring the consent kind back")
        print("PASS an older apply installed over the guard turns the consent kind off", flush=True)

        sql(H, (GUARDS / "hydra-consent-remove.sql").read_text())
        check(H, "NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='goat_capture_consent')",
              "the removal script left the consent capture")
        check(H, "NOT EXISTS (SELECT 1 FROM goat_revocation_kinds_live WHERE kind='hydra.consent')",
              "the removal script left the consent kind live")
        consent("p-after-remove", "p")
        revoke_all("p")
        assert hy_events("p") == "2", "a consent revoke was recorded after the removal script"
        sql(H, (GUARDS / "hydra-consent-remove.sql").read_text())
        sql(H, guards["hydra"])
        check(H, "NOT goat_revocation_kind_live('hydra.consent')", "a reinstall made the consent kind live by itself")
        print("PASS the removal script takes the consent kind out at a site and is idempotent; a reinstall stages it again",
              flush=True)

        # Exercise the installed privileged helper, not a copied SQL snippet.
        if cluster:
            print("SKIP privileged helper: it runs psql through docker exec", flush=True)
        else:
            sql("kratos", schema + f"INSERT INTO identities VALUES ('{IDENTITY}','inactive',now());")
            sql("kratos", guards["kratos"])
            with tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp)/"reinstatement.json"
                config.write_text(json.dumps({"postgres_container":name}))
                command = [sys.executable,str(GUARDS/"reinstate_identity.py"),"--config",str(config),
                           "--identity",IDENTITY,"--actor","fixture-operator","--reason","return approved; owner's request"]
                result = subprocess.run(command,text=True,capture_output=True,timeout=40)
                assert result.returncode==0,result.stdout+result.stderr
                assert json.loads(result.stdout)=={"id":IDENTITY,"actor":"fixture-operator","reinstated":True}
                check("kratos",f"state='inactive' FROM identities WHERE id='{IDENTITY}'","helper activated without console verification")
                check("kratos",f"NOT goat_revoked('kratos.identity','{IDENTITY}')","explicit reinstatement missing")
                sql("kratos",f"UPDATE identities SET state='active' WHERE id='{IDENTITY}';")
                check("kratos",f"state='active' FROM identities WHERE id='{IDENTITY}'","explicit recovery cannot activate")
                sql("kratos",f"SELECT goat_revoke('kratos.identity.deleted','{IDENTITY}','fixture-revoke');")
                before=sql("kratos","SELECT count(*) FROM goat_revocations;")
                result=subprocess.run(command,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0,"deleted identity silently reinstated"
                assert sql("kratos","SELECT count(*) FROM goat_revocations;")==before,"refused recovery appended a decision"

                # --group lifts one group's removal and writes no group.
                sql("kratos", "ALTER TABLE identities ADD COLUMN metadata_public jsonb;")
                sql("kratos", guards["kratos"])
                sql("kratos", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
                sql("kratos", f"""INSERT INTO identities VALUES ('{ACTIVE}','active',now(),'{{"groups":["ops","eng"]}}');""")
                sql("kratos", f"""UPDATE identities SET metadata_public='{{"groups":["eng"]}}' WHERE id='{ACTIVE}';""")
                group_command = command[:command.index("--identity")] + ["--identity",ACTIVE,"--actor","fixture-operator",
                                                                        "--reason","group returned","--group","ops"]
                result = subprocess.run(group_command,text=True,capture_output=True,timeout=40)
                assert result.returncode==0,result.stdout+result.stderr
                assert json.loads(result.stdout)=={"id":ACTIVE,"group":"ops","actor":"fixture-operator","reinstated":True}
                assert sql("kratos",f"SELECT metadata_public->'groups' FROM identities WHERE id='{ACTIVE}';")=='["eng"]',"the helper wrote a group"
                check("kratos",f"state='active' FROM identities WHERE id='{ACTIVE}'","the group helper changed activation")
                sql("kratos",f"""UPDATE identities SET metadata_public='{{"groups":["eng","ops"]}}' WHERE id='{ACTIVE}';""")
                assert sql("kratos",f"SELECT metadata_public->'groups' FROM identities WHERE id='{ACTIVE}';")=='["eng", "ops"]',\
                    "a grant after the group helper was stripped"
                before=sql("kratos","SELECT count(*) FROM goat_revocations;")
                result=subprocess.run(group_command,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0 and "nothing was reinstated" in result.stderr,"a group not held reported as reinstated"
                bad=group_command[:-1]+["ops\nadmin"]
                result=subprocess.run(bad,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0 and "single lines" in result.stderr,"a multi-line group was accepted"
                assert sql("kratos","SELECT count(*) FROM goat_revocations;")==before,"a refused group reinstatement appended a decision"

                # The removal step above took the role kinds out of live; this site's only peer is itself.
                sql("fixture_nb_role", "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
                sql("fixture_nb_role", "INSERT INTO users(id, role) VALUES ('helper-user','admin');")
                sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='helper-user';")
                config.write_text(json.dumps({"postgres_container":name,"database":"fixture_nb_role"}))
                command = [sys.executable,str(GUARDS/"reinstate_netbird_role.py"),"--config",str(config),
                           "--user","helper-user","--actor","fixture-operator","--reason","grant approved"]
                result = subprocess.run(command,text=True,capture_output=True,timeout=40)
                assert result.returncode==0,result.stdout+result.stderr
                assert json.loads(result.stdout)=={"user":"helper-user","actor":"fixture-operator","reinstated":1,"unblocked":0,"owner":False}
                assert sql("fixture_nb_role","SELECT role FROM users WHERE id='helper-user';")=="user","the helper wrote a role"
                sql("fixture_nb_role","UPDATE users SET role='admin' WHERE id='helper-user';")
                assert sql("fixture_nb_role","SELECT role FROM users WHERE id='helper-user';")=="admin","a grant after the helper was held down"
                before=sql("fixture_nb_role","SELECT count(*) FROM goat_revocations;")
                result=subprocess.run(command,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0 and "nothing was reinstated" in result.stderr,"a user with no cap reported as reinstated"
                assert sql("fixture_nb_role","SELECT count(*) FROM goat_revocations;")==before,"a refused reinstatement appended a decision"
                sql("fixture_nb_role", "INSERT INTO users(account_id, id, role) VALUES ('solo3','helper-owner','admin');")
                sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='helper-owner';")
                owner_command = command[:command.index("--user")] + ["--user","helper-owner","--actor","fixture-operator",
                                                                    "--reason","account left without an owner","--set-owner"]
                result = subprocess.run(owner_command,text=True,capture_output=True,timeout=40)
                assert result.returncode==0,result.stdout+result.stderr
                assert json.loads(result.stdout)=={"user":"helper-owner","actor":"fixture-operator","reinstated":1,"unblocked":0,"owner":True}
                assert sql("fixture_nb_role","SELECT role FROM users WHERE id='helper-owner';")=="owner"
                result = subprocess.run(owner_command,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0 and "has an owner" in result.stderr,result.stdout+result.stderr
                sql("fixture_nb_role", "INSERT INTO users(id, role) VALUES ('helper-block','user');")
                sql("fixture_nb_role", "UPDATE users SET blocked=true WHERE id='helper-block';")
                check("fixture_nb_role", "goat_revoked('netbird.user','helper-block')", "a block was not captured")
                block_command = command[:command.index("--user")] + ["--user","helper-block","--actor","fixture-operator",
                                                                    "--reason","return approved"]
                result = subprocess.run(block_command,text=True,capture_output=True,timeout=40)
                assert result.returncode!=0 and "nothing was reinstated" in result.stderr,"a block was lifted without --unblock"
                result = subprocess.run(block_command+["--unblock"],text=True,capture_output=True,timeout=40)
                assert result.returncode==0,result.stdout+result.stderr
                assert json.loads(result.stdout)=={"user":"helper-block","actor":"fixture-operator","reinstated":0,"unblocked":1,"owner":False}
                sql("fixture_nb_role","UPDATE users SET blocked=false WHERE id='helper-block';")
                check("fixture_nb_role","NOT blocked FROM users WHERE id='helper-block'","an unblock after --unblock was undone")
            print("PASS privileged reinstatement is attributed, activation separate and deleted recovery refused; "
                  "--group lifts one group's removal, writes no group, and names a group not held",flush=True)
            print("PASS privileged NetBird role reinstatement lifts the cap, writes no role, and names a user with no cap; "
                  "set-owner repairs an account with no owner and is refused while it has one",flush=True)

        # Rebuild holds (kratos.identity.rebuild_hold, phoenix-import.md §2):
        # the import shuts a person off before a rebuild and releases them on
        # a pass, under a kind of its own, so an offboard made meanwhile stands.
        R = "fixture_kr_rebuild"
        HELD = "00000000-0000-4000-8000-000000000011"
        OFF = "00000000-0000-4000-8000-000000000012"
        HOLD = "phoenix-import-hold:" + "a" * 64
        RELEASE = "phoenix-import:" + "b" * 64
        state = lambda i: sql(R, f"SELECT state FROM identities WHERE id='{i}';")
        offboards = lambda i: sql(R, f"SELECT count(*) FROM goat_revocations WHERE kind='kratos.identity' AND subject_id='{i}';")
        sql(R, schema + f"""INSERT INTO identities VALUES ('{HELD}','active',now()),('{OFF}','active',now());
            INSERT INTO sessions VALUES ('held-session','{HELD}'),('off-session','{OFF}');""")
        sql(R, guards["kratos"])
        sql(R, f"SELECT goat_rebuild_hold_identity('{HELD}','{HOLD}');", fail=True)
        assert state(HELD) == "active", "a staged rebuild hold shut the identity off"
        sql(R, "SELECT goat_revocation_kinds_reconcile(jsonb_build_array(goat_revocation_kinds_report()));")
        check(R, "goat_revocation_kind_live('kratos.identity.rebuild_hold')", "the rebuild hold kind did not go live")
        sql(R, f"SELECT goat_rebuild_hold_identity('{HELD}','fixture-operator');", fail=True)
        print("PASS a staged rebuild hold records nothing; a hold that names no extract is refused", flush=True)

        for i in (HELD, OFF):
            assert sql(R, f"SELECT goat_rebuild_hold_identity('{i}','{HOLD}');") == "t"
        assert state(HELD) == "inactive" and state(OFF) == "inactive", "a rebuild hold left the identity active"
        check(R, "count(*)=0 FROM sessions", "a rebuild hold left a session")
        assert offboards(HELD) == "0", "the hold's state change was recorded as a kratos.identity revoke"
        sql(R, f"SET session_replication_role=replica; UPDATE identities SET state='active' WHERE id='{HELD}';")
        assert state(HELD) == "inactive", "a replicated write made a held identity active"
        sql(R, f"UPDATE identities SET state='active' WHERE id='{HELD}';")
        assert state(HELD) == "inactive", "a local write made a held identity active"
        check(R, f"state_changed_at = goat_revoked_at('kratos.identity.rebuild_hold','{HELD}') FROM identities WHERE id='{HELD}'",
              "a held identity's stamp is not the hold's")
        print("PASS a rebuild hold shuts the identity off and ends its sessions; no write turns it on; no offboard is recorded", flush=True)

        assert sql(R, f"SELECT goat_revoke_identity('{OFF}','offboard-operator');") == "t"
        assert offboards(OFF) == "1", "an offboard during the hold wrote no row of its own"
        sql(R, guards["kratos"])
        assert offboards(HELD) == "0", "reinstalling the guard backfilled an offboard for a held identity"
        sql(R, f"SELECT goat_rebuild_release_identity('{HELD}','fixture-operator');", fail=True)
        assert sql(R, f"SELECT goat_rebuild_release_identity('{HELD}','{RELEASE}');") == "t", "a held-only identity is not free"
        assert sql(R, f"SELECT goat_rebuild_release_identity('{OFF}','{RELEASE}');") == "f", "an offboarded identity read as free"
        check(R, f"NOT goat_revoked('kratos.identity.rebuild_hold','{OFF}') AND goat_revoked('kratos.identity','{OFF}')",
              "the release cancelled another kind, or left the hold")
        sql(R, f"UPDATE identities SET state='active' WHERE id IN ('{HELD}','{OFF}');")
        assert state(HELD) == "active", "a released identity could not be made active"
        assert state(OFF) == "inactive", "the release undid an offboard made during the hold"
        check(R, f"(SELECT actor FROM goat_revocations WHERE kind='kratos.identity.rebuild_hold' AND action='reinstate' "
                 f"AND subject_id='{HELD}') = '{RELEASE}'", "the release does not name its validation record")
        print("PASS the release cancels only rebuild holds and names its record; an offboard made during the hold stands", flush=True)

        # A hold made at another site, not yet seen by the releasing site,
        # still stands when it lands.
        sql(R, f"SELECT goat_rebuild_hold_identity('{HELD}','{HOLD}');")
        sql(R, f"""INSERT INTO goat_revocations(kind,subject_id,action,actor,cancels)
                   SELECT 'kratos.identity.rebuild_hold','{HELD}','reinstate','{RELEASE}', array_agg(id)
                     FROM goat_revocations WHERE kind='kratos.identity.rebuild_hold' AND subject_id='{HELD}' AND action='revoke';""")
        sql(R, f"SELECT goat_rebuild_hold_identity('{HELD}','{HOLD}');")
        assert state(HELD) == "inactive", "a hold made after a release did not stand"
        assert sql(R, f"SELECT goat_rebuild_release_identity('{HELD}','{RELEASE}');") == "t"
        print("PASS each hold is its own event: a release names only the holds it saw", flush=True)

        # The limit the console and goat-cli guard (phoenix-import.md §2): a
        # deactivation written over a held, already inactive identity records
        # no offboard, so the release frees it. Those paths refuse it and send
        # the decision through goat_revoke_identity instead.
        sql(R, f"SELECT goat_rebuild_hold_identity('{HELD}','{HOLD}');")
        sql(R, f"UPDATE identities SET state='inactive' WHERE id='{HELD}';")
        assert offboards(HELD) == "0", "an inactive-over-inactive write was recorded as an offboard"
        assert sql(R, f"SELECT goat_rebuild_release_identity('{HELD}','{RELEASE}');") == "t"
        print("PASS a deactivation written over a held identity records nothing (the API paths refuse it)", flush=True)

        sql(R, (GUARDS / "kratos-rebuild-hold-remove.sql").read_text())
        check(R, "NOT goat_revocation_kind_live('kratos.identity.rebuild_hold') "
                 "AND to_regprocedure('goat_rebuild_hold_identity(uuid,text)') IS NULL",
              "the remove script left the rebuild hold live")
        sql(R, guards["kratos"])
        print("PASS kratos-rebuild-hold-remove.sql takes the kind out of live before a rollback", flush=True)

        sql("fixture_bad", f"""
            CREATE TABLE identities(id uuid PRIMARY KEY,state text NOT NULL,state_changed_at timestamptz);
            CREATE TABLE sessions(id text PRIMARY KEY);
            INSERT INTO identities VALUES ('{IDENTITY}','inactive',now());
        """)
        sql("fixture_bad", guards["kratos"], fail=True)
        check("fixture_bad", "to_regclass('public.goat_revocations') IS NULL", "failed installation left partial guard")
        print("PASS incompatible schema rolls back installation atomically", flush=True)
    finally:
        if cluster:
            subprocess.run([str(Path(bindir) / "pg_ctl"), "-D", str(cluster / "data"), "-m", "immediate", "stop"],
                           capture_output=True, timeout=60)
            shutil.rmtree(cluster, ignore_errors=True)
        else:
            docker("rm", "-f", name)


if __name__ == "__main__":
    main()
