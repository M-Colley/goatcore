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

    def sql(database, statement, fail=False):
        result = psql(database, statement)
        if fail:
            assert result.returncode != 0, "incompatible schema unexpectedly accepted"
        else:
            assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout.strip()

    def check(database, expression, message):
        assert sql(database, "SELECT " + expression + ";") == "t", message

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

    guards = {kind: (GUARDS / (kind + ".sql")).read_text() for kind in ("netbird", "kratos")}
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
                         "fixture_nb_role"):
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
        live = "{netbird.user.role,netbird.user.role.admin,netbird.user.role.auditor,netbird.user.role.network_admin}"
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
        sql("fixture_nb_role", (GUARDS / "netbird-role-caps-remove.sql").read_text())
        sql("fixture_nb_role", "SELECT goat_revocation_kinds_report();", fail=True)
        sql("fixture_nb_role", "UPDATE users SET role='user' WHERE id='admin-user-2';")
        assert events("admin-user-2", "revoke") == "0", "a demotion was recorded after the role caps were removed"
        assert sql("fixture_nb_role", "SELECT count(*) FROM pg_trigger WHERE tgname IN ('goat_capture_role','goat_guard_role');") == "0"
        sql("fixture_nb_role", guards["netbird"])
        print("PASS re-apply records nothing new; unknown kinds refused; no role column applies nothing; the removal step stops capture", flush=True)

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
            print("PASS privileged reinstatement is attributed, activation separate and deleted recovery refused",flush=True)
            print("PASS privileged NetBird role reinstatement lifts the cap, writes no role, and names a user with no cap; "
                  "set-owner repairs an account with no owner and is refused while it has one",flush=True)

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
