#!/usr/bin/env python3
"""Probe the password-hash purge and its done check (ADR 1319 decision 11).

Migrates the role's pinned Kratos image's schema into a Postgres container,
writes identities owned by two sites with password, WebAuthn and TOTP
credentials, and runs the role's own scripts, files/kratos-password-purge.sh and
files/kratos-password-rows.sh, against it with `docker exec` as the role does:

  1. one site: with no hub-authority functions, the purge deletes every
     password row and nothing else, and the done check passes;
  2. a gap: an active identity it would purge that holds no passwordless
     passkey makes it refuse (exit 1, naming the identity) and delete nothing;
     once that identity holds one, it purges;
  3. two owners: with goat_local_node, goat_identity_owner and goat_is_this_node
     present (stubbed here as hub-authority/kratos.sql defines their contract),
     the purge at zagros_a deletes zagros_a's identities' password rows only, the
     done check lists zagros_b's with its owner, and the purge at zagros_b
     leaves zero; the identifiers of every deleted row are gone with it.

Replication of a site's delete to the other sites runs through Spock and is not
measured here. Prints one PASS/FAIL line per check, exits 1 on any FAIL.
Needs docker and python3 with pyyaml.

  python3 ops/ansible/roles/ory/tests/password_purge_probe.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

import yaml

ROLE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FILES = os.path.join(ROLE, "files")
IMAGE = os.environ.get("KRATOS_IMAGE") or (yaml.safe_load(open(os.path.join(ROLE, "defaults/main.yml"))))["ory_kratos_image"]
TAG = f"kpp{os.getpid()}"
PG = f"{TAG}-pg"
DB_PW = "probe-db-password-20chars"  # the FIPS image refuses one under 14 bytes
NID = "00000000-0000-0000-0000-000000000001"

FIXTURE = f"""
INSERT INTO networks (id, created_at, updated_at) VALUES ('{NID}', now(), now()) ON CONFLICT DO NOTHING;
CREATE TABLE probe(name text PRIMARY KEY, id uuid DEFAULT gen_random_uuid(), owner text);
INSERT INTO probe(name, owner) VALUES ('a1', 'zagros_a'), ('a2', 'zagros_a'), ('b1', 'zagros_b');
INSERT INTO identities (id, schema_id, traits, metadata_admin, created_at, updated_at, nid, state, state_changed_at)
  SELECT id, 'default', jsonb_build_object('email', name || '@example.org'), jsonb_build_object('owner_site', owner),
         now(), now(), '{NID}', 'active', now() FROM probe;
INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, created_at, updated_at, nid)
  SELECT gen_random_uuid(), cfg::jsonb, (SELECT id FROM identity_credential_types WHERE name = typ), p.id, now(), now(), '{NID}'
    FROM probe p
    CROSS JOIN (VALUES ('password', '{{"hashed_password":"$2a$12$probe"}}'),
                       ('webauthn', '{{"credentials":[{{"id":"AQ==","public_key":"AQ==","is_passwordless":true}}]}}'),
                       ('totp', '{{"totp_url":"otpauth://totp/probe"}}')) AS c(typ, cfg);
INSERT INTO identity_credential_identifiers (id, identifier, identity_credential_id, created_at, updated_at, nid, identity_credential_type_id)
  SELECT gen_random_uuid(), p.name || '@example.org', c.id, now(), now(), '{NID}', c.identity_credential_type_id
    FROM probe p JOIN identity_credentials c ON c.identity_id = p.id
    JOIN identity_credential_types t ON t.id = c.identity_credential_type_id WHERE t.name = 'password';
"""

# The contract of hub-authority/kratos.sql's functions, as a site named `site` sees it.
def owner_functions(site: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.goat_local_node() RETURNS text LANGUAGE sql AS $$ SELECT '{site}'::text $$;
CREATE OR REPLACE FUNCTION public.goat_identity_owner(md jsonb) RETURNS text LANGUAGE sql AS $$ SELECT md ->> 'owner_site' $$;
CREATE OR REPLACE FUNCTION public.goat_is_this_node(name text) RETURNS boolean LANGUAGE sql AS $$ SELECT name = '{site}' $$;
"""

DROP_OWNER_FUNCTIONS = """
DROP FUNCTION IF EXISTS public.goat_local_node(); DROP FUNCTION IF EXISTS public.goat_identity_owner(jsonb);
DROP FUNCTION IF EXISTS public.goat_is_this_node(text);
"""

COUNTS = """
SELECT t.name || '=' || count(*) FROM identity_credentials c JOIN identity_credential_types t ON t.id = c.identity_credential_type_id
 GROUP BY t.name ORDER BY t.name;
SELECT 'identifiers=' || count(*) FROM identity_credential_identifiers;
"""

results: list[bool] = []


def check(ok: bool, what: str, evidence: str) -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {what} ({evidence})", flush=True)


def sh(*args: str) -> str:
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}: {r.stderr.strip()[-400:]}")
    return r.stdout


def psql(sql: str) -> str:
    r = subprocess.run(["docker", "exec", "-i", "-u", "postgres", PG, "psql", "-X", "-q", "-U", "postgres", "-d", "kratos",
                        "-tA", "-v", "ON_ERROR_STOP=1", "-f", "-"], input=sql, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-400:])
    return r.stdout


def role_script(name: str) -> tuple[int, str]:
    r = subprocess.run(["bash", "-s", "--", PG], stdin=open(os.path.join(FILES, name)), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def counts() -> str:
    return " ".join(psql(COUNTS).split())


def reset() -> None:
    psql("DELETE FROM identities; DROP TABLE IF EXISTS probe;" + DROP_OWNER_FUNCTIONS + FIXTURE)


def main() -> int:
    net = f"{TAG}-net"
    work = tempfile.mkdtemp(prefix="kratos-password-purge-probe-")
    os.chmod(work, 0o755)
    try:
        sh("docker", "network", "create", net)
        sh("docker", "run", "-d", "--name", PG, "--network", net, "--network-alias", "db",
           "-e", "POSTGRES_USER=postgres", "-e", f"POSTGRES_PASSWORD={DB_PW}", "-e", "POSTGRES_DB=kratos",
           os.environ.get("PROBE_PG_IMAGE", "postgres:16-alpine"))
        for _ in range(60):
            if subprocess.run(["docker", "exec", PG, "pg_isready", "-U", "postgres"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        with open(os.path.join(work, "kratos.yaml"), "w") as fh:
            fh.write(f"dsn: postgres://postgres:{DB_PW}@db:5432/kratos?sslmode=disable\n"
                     "identity:\n  default_schema_id: default\n  schemas:\n    - id: default\n      url: base64://e30=\n")
        sh("docker", "run", "--rm", "-v", f"{work}:/etc/config:ro", "--network", net,
           "-e", "SECRETS_COOKIE=probe-cookie-secret-32-characters", "-e", "SECRETS_CIPHER=probe-cipher-secret-32-character",
           IMAGE, "migrate", "sql", "-e", "--yes", "-c", "/etc/config/kratos.yaml")

        # 1. one site
        reset()
        before = counts()
        rc, out = role_script("kratos-password-purge.sh")
        after = counts()
        check(rc == 0 and "deleted 3" in out and "remaining 0" in out and "password=" not in after
              and "totp=3" in after and "webauthn=3" in after and "identifiers=0" in after,
              "one site: the purge deletes every password row and its identifiers, and nothing else",
              f"{before} -> {after}; {out.replace(chr(10), ', ')}")
        rc, out = role_script("kratos-password-rows.sh")
        check(rc == 0 and out == "", "one site: the done check passes", f"exit {rc}")

        # 2. a gap: c1 holds a password only
        reset()
        psql("""INSERT INTO probe(name, owner) VALUES ('c1', 'zagros_a');
INSERT INTO identities (id, schema_id, traits, metadata_admin, created_at, updated_at, nid, state, state_changed_at)
  SELECT id, 'default', jsonb_build_object('email', 'c1@example.org'), '{}'::jsonb, now(), now(), '""" + NID + """', 'active', now()
    FROM probe WHERE name = 'c1';
INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, created_at, updated_at, nid)
  SELECT gen_random_uuid(), '{"hashed_password":"$2a$12$probe"}'::jsonb,
         (SELECT id FROM identity_credential_types WHERE name = 'password'), id, now(), now(), '""" + NID + """'
    FROM probe WHERE name = 'c1';""")
        before = counts()
        rc, out = role_script("kratos-password-purge.sh")
        after = counts()
        c1 = psql("SELECT id FROM probe WHERE name = 'c1'").strip()
        check(rc == 1 and out == c1 and after == before,
              "a gap: an active identity it would purge with no passwordless passkey makes it refuse, delete nothing, and name it by id only",
              f"exit {rc}: {out!r}; {before} -> {after}")
        psql("""INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, created_at, updated_at, nid)
  SELECT gen_random_uuid(), '{"credentials":[{"id":"Bg==","public_key":"Bg==","is_passwordless":true}]}'::jsonb,
         (SELECT id FROM identity_credential_types WHERE name = 'webauthn'), id, now(), now(), '""" + NID + """'
    FROM probe WHERE name = 'c1';""")
        rc, out = role_script("kratos-password-purge.sh")
        check(rc == 0 and "deleted 4" in out and "remaining 0" in out,
              "a gap: once that identity holds a passwordless passkey, it purges", out.replace(chr(10), ", "))

        # 3. two owners
        reset()
        psql(owner_functions("zagros_a"))
        rc, out = role_script("kratos-password-purge.sh")
        after = counts()
        check(rc == 0 and "deleted 2" in out and "remaining 1" in out and "password=1" in after and "identifiers=1" in after,
              "two owners: the purge at zagros_a deletes zagros_a's identities' password rows only", f"{out.replace(chr(10), ', ')}; {after}")
        rc, out = role_script("kratos-password-rows.sh")
        b1 = psql("SELECT id FROM probe WHERE name = 'b1'").strip()
        check(rc == 1 and out == f"{b1} zagros_b",
              "two owners: the done check fails and names zagros_b's row by identity id and its owner, no email", f"exit {rc}: {out}")
        psql(owner_functions("zagros_b"))
        rc, out = role_script("kratos-password-purge.sh")
        after = counts()
        check(rc == 0 and "deleted 1" in out and "remaining 0" in out and "password=" not in after and "identifiers=0" in after,
              "two owners: the purge at zagros_b leaves zero password rows", f"{out.replace(chr(10), ', ')}; {after}")
        rc, out = role_script("kratos-password-rows.sh")
        check(rc == 0, "two owners: the done check then passes", f"exit {rc}")
    finally:
        subprocess.run(["docker", "rm", "-f", PG], capture_output=True)
        subprocess.run(["docker", "network", "rm", net], capture_output=True)
        for f in os.listdir(work):
            os.remove(os.path.join(work, f))
        os.rmdir(work)
    print(f"password purge probe: {sum(results)} of {len(results)} checks passed")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
