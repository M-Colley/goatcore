#!/usr/bin/env python3
"""goatbuilder extract's reads give a site's records and never a secret.

ops/ansible/files/site-extract/*.sql are run, as site-extract.yml runs them
(psql -X -qAt, ON_ERROR_STOP, the same variables), against a postgres:16
container holding stand-ins for the tables they read. Every column the extract
must never read (docs/design/phoenix-site-extract.md section 3) holds a marker,
and no marker may appear in any output. The cases also check whose records are
read: a person by owner_site (none means the hub), a slot by the range holding
its idx (none means the hub), the current leaf only, a client by its -<site_id>
ending. One case runs site-extract.yml itself on localhost against the container
and reads the files it writes. Skips without docker, unless
GOAT_TEST_REQUIRE_DOCKER=1; the play's case skips without ansible-playbook,
unless GOAT_TEST_REQUIRE_ANSIBLE=1."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "ops/ansible/files/site-extract"
NAME = f"site-extract-test-{os.getpid()}"
MARK = "SECRET-MARKER"

SETUP = {
    "kratos": f"""
CREATE TABLE identities (id uuid PRIMARY KEY, traits jsonb, metadata_public jsonb, metadata_admin jsonb, created_at timestamp);
CREATE TABLE identity_credential_types (id uuid PRIMARY KEY, name text);
CREATE TABLE identity_credentials (id uuid PRIMARY KEY, identity_id uuid, identity_credential_type_id uuid, config jsonb, updated_at timestamp);
INSERT INTO identity_credential_types VALUES
  ('00000000-0000-0000-0000-0000000000a1', 'password'), ('00000000-0000-0000-0000-0000000000a2', 'webauthn'),
  ('00000000-0000-0000-0000-0000000000a3', 'totp'), ('00000000-0000-0000-0000-0000000000a4', 'lookup_secret'),
  ('00000000-0000-0000-0000-0000000000a5', 'oidc');
INSERT INTO identities VALUES
  ('11111111-1111-1111-1111-111111111111', '{{"email":"Bo@example.org","name":"Bo","groups":["users"],"aff":"x","org":"o"}}', '{{"groups":["users"]}}', '{{"owner_site":"zagros_b","created_site":"zagros_a"}}', '2026-01-01 10:00:00'),
  ('22222222-2222-2222-2222-222222222222', '{{"email":"hub@example.org"}}', '{{}}', '{{}}', '2026-01-02 00:00:00'),
  ('33333333-3333-3333-3333-333333333333', '{{"email":"c@example.org"}}', '{{}}', '{{"owner_site":"zagros_c"}}', '2026-01-03 00:00:00');
INSERT INTO identity_credentials VALUES
  (gen_random_uuid(), '11111111-1111-1111-1111-111111111111', '00000000-0000-0000-0000-0000000000a1', '{{"hashed_password":"{MARK}-password"}}', '2026-03-01 00:00:00'),
  (gen_random_uuid(), '11111111-1111-1111-1111-111111111111', '00000000-0000-0000-0000-0000000000a2',
   '{{"credentials":[{{"id":"cred-1","public_key":"pk-1","is_passwordless":true,"display_name":"{MARK}-display","authenticator":{{"aaguid":"{MARK}-aaguid"}}}},{{"id":"cred-2","public_key":"pk-2","display_name":"{MARK}-display-2"}}],"user_handle":"{MARK}-handle"}}', '2026-02-01 00:00:00'),
  (gen_random_uuid(), '11111111-1111-1111-1111-111111111111', '00000000-0000-0000-0000-0000000000a3', '{{"totp_url":"{MARK}-totp"}}', '2026-01-15 00:00:00'),
  (gen_random_uuid(), '11111111-1111-1111-1111-111111111111', '00000000-0000-0000-0000-0000000000a4', '{{"recovery_codes":["{MARK}-lookup"]}}', '2026-01-15 00:00:00'),
  (gen_random_uuid(), '11111111-1111-1111-1111-111111111111', '00000000-0000-0000-0000-0000000000a5', '{{"providers":[{{"initial_access_token":"{MARK}-oidc"}}]}}', '2026-01-15 00:00:00');
""",
    "id_console_onboard": f"""
CREATE TABLE onboard_proposals (id text PRIMARY KEY, sponsor text, email text, status text, manifest_json text);
CREATE TABLE onboard_proposal_keys (id text, secret text);
CREATE TABLE operator_key_secrets (id text, secret text);
INSERT INTO onboard_proposals VALUES ('p1', 'ana', 'bo@example.org', 'onboarded', '{MARK}-manifest'),
  ('p2', 'cy', 'bo@example.org', 'rejected', '{MARK}-manifest2'), ('p3', 'dee', 'c@example.org', 'onboarded', '{MARK}-manifest3');
INSERT INTO onboard_proposal_keys VALUES ('p1', '{MARK}-proposal-key');
INSERT INTO operator_key_secrets VALUES ('k', '{MARK}-operator-key');
""",
    "netbird": f"""
CREATE TABLE peers (id text PRIMARY KEY, account_id text, key text, name text, user_id text, created_at timestamptz,
  last_login timestamptz, peer_status_last_seen timestamptz, setup_key text);
CREATE TABLE groups (id text PRIMARY KEY, name text, issued text);
CREATE TABLE group_peers (group_id text, peer_id text);
INSERT INTO groups VALUES ('g-all', 'All', 'api'), ('g-b', 'zagros-b-users', 'api'), ('g-jwt', 'idp-team', 'jwt');
CREATE TABLE policies (id text PRIMARY KEY, name text, enabled boolean);
INSERT INTO policies VALUES ('pol-1', 'Default', true);
CREATE TABLE policy_rules (id text PRIMARY KEY, policy_id text);
CREATE TABLE routes (id text PRIMARY KEY, net_id text, description text, network text, domains text);
INSERT INTO routes VALUES ('r-1', 'lan', 'by hand', '"192.0.2.0/24"', '[]');
CREATE TABLE accounts (id text PRIMARY KEY, dns_settings_disabled_management_groups text);
INSERT INTO accounts VALUES ('acct', '[]');
CREATE TABLE users (id text PRIMARY KEY, role text, is_service_user boolean, service_user_name text);
CREATE TABLE setup_keys (id text, key text, name text, revoked boolean, auto_groups text);
CREATE TABLE personal_access_tokens (id text, hashed_token text);
INSERT INTO users VALUES ('11111111-1111-1111-1111-111111111111', 'admin', false, NULL), ('svc-1', 'admin', true, 'deploy'),
  ('22222222-2222-2222-2222-222222222222', 'user', false, NULL);
INSERT INTO setup_keys VALUES ('s', '{MARK}-setup-key', 'peer-bo', false, '["g-b"]');
INSERT INTO personal_access_tokens VALUES ('t', '{MARK}-pat');
""",
    "portal_registry": f"""
CREATE TABLE slots (slot_id text PRIMARY KEY, idx bigint, assigned_to text, assigned_at bigint, node_class text, enrolled_by text,
  workloads text, bundle_token text, bundle_path text);
CREATE TABLE slot_leaves (slot_id text, generation bigint, serial text, not_after bigint, superseded_at bigint);
CREATE TABLE slot_ranges (site text, lo bigint, hi bigint);
INSERT INTO slot_ranges VALUES ('zagros_b', 100, 199), ('zagros_c', 300, 399), ('zagros_b', 400, 499), ('zagros_c', 450, 460);
INSERT INTO slots VALUES ('slot-b', 150, 'cam-1', 1767225600, 'SENSOR', 'ana', '', '{MARK}-bundle-token', '{MARK}-bundle-path'),
  ('slot-hub', 5, 'hub-1', 1767225600, 'PLATFORM', NULL, 'a,b', NULL, NULL),
  ('slot-free', 160, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
  ('slot-c', 350, 'c-1', 1767225600, 'SENSOR', 'dee', '', NULL, NULL),
  ('slot-overlap', 455, 'o-1', 1767225600, 'SENSOR', 'dee', '', NULL, NULL);
INSERT INTO slot_leaves VALUES ('slot-b', 1, 'old', 1, 1767225700), ('slot-b', 2, '0a', 1798761600, NULL);
-- Registry version 30: the site that claimed the slot, by its Spock node.
ALTER TABLE slots ADD COLUMN claimed_site text NOT NULL DEFAULT '';
UPDATE slots SET claimed_site = 'zagros_b' WHERE slot_id = 'slot-b';
-- A registry below version 30 has no claimed_site column.
CREATE SCHEMA below30;
CREATE TABLE below30.slots (slot_id text PRIMARY KEY, idx bigint, assigned_to text, assigned_at bigint, node_class text,
  enrolled_by text, workloads text);
CREATE TABLE below30.slot_leaves (LIKE slot_leaves);
CREATE TABLE below30.slot_ranges (LIKE slot_ranges);
INSERT INTO below30.slot_ranges VALUES ('zagros_b', 100, 199);
INSERT INTO below30.slots VALUES ('slot-old', 120, 'cam-9', 1767225600, 'SENSOR', 'ana', '');
""",
    "hydra": f"""
CREATE TABLE hydra_client (id text PRIMARY KEY, client_secret text, scope text, redirect_uris text);
CREATE TABLE hydra_jwk (sid text, keydata text);
INSERT INTO hydra_client VALUES ('portal-zagros-b', '{MARK}-client-secret', 'openid', '["https://portal.example.org/cb"]'),
  ('portal-zagros', '{MARK}-hub-secret', 'openid', '[]'),
  ('portal-field-zagros-b', '{MARK}-field-secret', 'openid', '[]');
INSERT INTO hydra_jwk VALUES ('s', '{MARK}-jwk');
""",
}


def docker(*args, stdin=None, check=True):
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, check=check)


def psql(db, sql, **vars_):
    argv = ["exec", "-i", "-u", "postgres", "-e", "PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none",
            NAME, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", db]
    for k, v in vars_.items():
        argv += ["-v", f"{k}={v}"]
    r = docker(*argv, "-f", "-", stdin=sql, check=False)
    if r.returncode != 0:
        raise AssertionError(f"psql -d {db} exited {r.returncode}: {r.stderr}")
    return r.stdout.strip()


@unittest.skipUnless(shutil.which("docker") or os.environ.get("GOAT_TEST_REQUIRE_DOCKER") == "1", "docker is required")
class SiteExtractReads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        docker("run", "--rm", "-d", "--name", NAME, "-e", "POSTGRES_PASSWORD=x", "postgres:16")
        for _ in range(90):
            if docker("exec", NAME, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            docker("rm", "-fv", NAME, check=False)
            raise AssertionError("postgres never answered on TCP within 90 s")
        for db, sql in SETUP.items():
            docker("exec", "-u", "postgres", NAME, "createdb", db)
            psql(db, "SET search_path = public;\n" + sql)

    @classmethod
    def tearDownClass(cls):
        docker("rm", "-fv", NAME, check=False)

    def read(self, site="zagros_b", hub="zagros", suffix="-zagros-b", exclude=("-field-zagros-b",)):
        kratos = psql("kratos", (SQL / "kratos.sql").read_text(), site=site, hub=hub)
        people = json.loads(kratos)
        emails = json.dumps([p["email"].lower() for p in people if isinstance(p.get("email"), str)])
        out = {
            "kratos": kratos,
            "console": psql("id_console_onboard", (SQL / "console.sql").read_text(), schema="public", emails=emails),
            "netbird": psql("netbird", (SQL / "netbird.sql").read_text(), ids=json.dumps([p["id"] for p in people]), site=site),
            "portal": psql("portal_registry", (SQL / "portal.sql").read_text(), schema="public", site=site, hub=hub),
            "hydra": psql("hydra", (SQL / "hydra.sql").read_text(), suffix=suffix, exclude=json.dumps(list(exclude))),
            "netbird_config": psql("netbird", (SQL / "netbird-config.sql").read_text()),
        }
        return out, {k: json.loads(v) for k, v in out.items()}

    def test_no_secret_column_reaches_the_output(self):
        for args in ({}, {"site": "zagros", "suffix": "-zagros"}):
            raw, _ = self.read(**args)
            for store, text in raw.items():
                self.assertNotIn(MARK, text, f"{store} ({args}) carried a value from a column the extract never reads")

    def test_a_sites_records_are_its_own(self):
        _, r = self.read()
        self.assertEqual([p["id"] for p in r["kratos"]], ["11111111-1111-1111-1111-111111111111"])
        bo = r["kratos"][0]
        # is_passwordless is carried (ADR 1319 decision 4); a credential Kratos
        # recorded without the flag reads false, never absent.
        self.assertEqual(bo["passkeys"], [{"id": "cred-1", "public_key": "pk-1", "is_passwordless": True},
                                          {"id": "cred-2", "public_key": "pk-2", "is_passwordless": False}])
        self.assertEqual(bo["created_at"], "2026-01-01T10:00:00Z")
        self.assertIsNone(bo["created_site"], "no Spock node here (one site): a stored created_site is not recorded provenance")
        self.assertEqual(bo["credential_changed_at"], "2026-03-01T00:00:00Z")
        self.assertEqual(r["console"], [{"email": "bo@example.org", "sponsor": "ana"}])
        self.assertEqual((r["netbird"]["mesh"], r["netbird"]["peers"], r["netbird"]["unplaced"]), ("one-site", [], []))
        self.assertEqual(r["netbird"]["roles"], [{"id": "11111111-1111-1111-1111-111111111111", "role": "admin"}])
        self.assertEqual(r["netbird"]["service_users"], [{"id": "svc-1", "service_user_name": "deploy"}])
        self.assertEqual([m["slot_id"] for m in r["portal"]], ["slot-b"])
        self.assertEqual(r["portal"][0]["leaf"], {"serial": "0a", "generation": 2, "not_after": 1798761600})
        self.assertEqual(r["portal"][0]["claimed_site"], "zagros_b", "the claiming site's Spock node (registry version 30)")
        self.assertEqual([c["id"] for c in r["hydra"]], ["portal-zagros-b"])

    def test_a_registry_below_version_30_reads_no_claimed_site(self):
        got = json.loads(psql("portal_registry", (SQL / "portal.sql").read_text(), schema="below30", site="zagros_b", hub="zagros"))
        self.assertEqual([(m["slot_id"], m["claimed_site"]) for m in got], [("slot-old", None)])

    def test_the_settings_are_read_by_name_and_a_missing_table_is_empty(self):
        _, r = self.read()
        c = r["netbird_config"]
        self.assertEqual([g["name"] for g in c["groups"]], ["All", "zagros-b-users", "idp-team"])
        self.assertEqual(c["groups"][2]["issued"], "jwt")
        self.assertEqual(c["policies"], [{"id": "pol-1", "name": "Default", "enabled": True}])
        self.assertEqual([(x["id"], x["name"]) for x in c["routes"]], [("r-1", "lan")])
        # A setup key by name and groups only (ADR 1319 decision 5); its key never.
        self.assertEqual(c["setup_keys"], [{"id": "s", "name": "peer-bo", "revoked": False, "auto_groups": '["g-b"]'}])
        self.assertEqual(c["dns_settings"], [{"id": "acct", "disabled_management_groups": "[]"}])
        for k in ("posture_checks", "networks", "network_routers", "network_resources", "name_server_groups", "zones", "records"):
            self.assertEqual(c[k], [], f"{k}: no such table here")
        # Each table the read could not find is named, so goatbuilder can
        # refuse a missing core table and list the others as unread.
        self.assertEqual(c["absent"], ["name_server_groups", "network_resources", "network_routers", "networks",
                                       "posture_checks", "records", "zones"])

    def test_a_longer_site_id_that_ends_in_this_one_keeps_its_clients(self):
        _, r = self.read(exclude=())
        self.assertEqual([c["id"] for c in r["hydra"]], ["portal-field-zagros-b", "portal-zagros-b"], "the ending alone matches both")
        _, r = self.read()
        self.assertEqual([c["id"] for c in r["hydra"]], ["portal-zagros-b"])

    def test_with_spock_a_person_reads_the_site_that_created_it(self):
        psql("kratos", """CREATE SCHEMA spock; CREATE TABLE spock.node (node_id int, node_name text);
          CREATE TABLE spock.local_node (node_id int); INSERT INTO spock.node VALUES (1, 'zagros_b'); INSERT INTO spock.local_node VALUES (1);""")
        self.addCleanup(psql, "kratos", "DROP SCHEMA spock CASCADE;")
        _, r = self.read()
        self.assertEqual(r["kratos"][0]["created_site"], "zagros_a", "metadata_admin.created_site, not the owner")
        _, r = self.read(site="zagros", suffix="-zagros")
        self.assertIsNone(r["kratos"][0]["created_site"], "none recorded: null, never the owner")

    def test_with_a_spock_schema_and_no_local_node_a_created_site_reads_null(self):
        psql("kratos", "CREATE SCHEMA spock; CREATE TABLE spock.local_node (node_id int);")
        self.addCleanup(psql, "kratos", "DROP SCHEMA spock CASCADE;")
        _, r = self.read()
        self.assertIsNone(r["kratos"][0]["created_site"], "spock installed but no local node: one site")

    def test_the_hub_owns_what_names_no_owner(self):
        _, r = self.read(site="zagros", suffix="-zagros")
        self.assertEqual([p["id"] for p in r["kratos"]], ["22222222-2222-2222-2222-222222222222"])
        self.assertEqual(r["kratos"][0]["owner_site"], "zagros")
        self.assertIsNone(r["kratos"][0]["created_site"], "none recorded: null, never the owner")
        self.assertEqual([m["slot_id"] for m in r["portal"]], ["slot-hub", "slot-overlap"], "a slot two ranges hold is the hub's")
        self.assertEqual(r["console"], [])

    def test_the_play_writes_each_stores_rows(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("ansible-playbook is required")
            self.skipTest("ansible-playbook is required")
        with tempfile.TemporaryDirectory() as d:
            ev = {"site_extract_group": "localhost", "site_extract_site": "zagros_b", "site_extract_hub": "zagros",
                  "site_extract_suffix": "-zagros-b", "site_extract_exclude": ["-field-zagros-b"],
                  "site_extract_dest": d, "site_extract_acl_site": "zagros", "spock_mesh_postgres_container": NAME,
                  "ansible_connection": "local", "ansible_become": False, "ansible_python_interpreter": shutil.which("python3")}
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "site-extract.yml", "-e", json.dumps(ev)],
                               cwd=ROOT / "ops/ansible", capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
            got = {f.stem: json.loads(f.read_text()) for f in Path(d).glob("*.json")}
            self.assertEqual(sorted(got), ["console", "declared", "hydra", "kratos", "netbird", "netbird_config", "portal"])
            # The declared side of the drift report: the taxonomy entry of the ACL
            # site and of the exercise it hosts, and the matrix's rule names.
            self.assertEqual((got["declared"]["acl_site"], got["declared"]["in_taxonomy"]), ("zagros", True))
            self.assertIn("ZAGROS-INFRA", got["declared"]["groups"])
            self.assertIn("EX-DEMO-INFRA", got["declared"]["groups"])
            self.assertIn("all → infra (web/dns/fabric tcp)", got["declared"]["policies"])
            self.assertEqual([g["name"] for g in got["netbird_config"]["groups"]], ["All", "zagros-b-users", "idp-team"])
            self.assertEqual([c["id"] for c in got["hydra"]], ["portal-zagros-b"])
            self.assertEqual(got["console"], [{"email": "bo@example.org", "sponsor": "ana"}])
            self.assertEqual(got["netbird"]["roles"][0]["role"], "admin")
            self.assertEqual([m["slot_id"] for m in got["portal"]], ["slot-b"])
            for f in Path(d).glob("*.json"):
                self.assertNotIn(MARK, f.read_text())
                self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)

    def test_a_store_the_host_does_not_carry_is_written_as_null(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("ansible-playbook is required")
            self.skipTest("ansible-playbook is required")
        with tempfile.TemporaryDirectory() as d:
            ev = {"site_extract_group": "localhost", "site_extract_site": "zagros_b", "site_extract_hub": "zagros",
                  "site_extract_suffix": "-zagros-b", "site_extract_dest": d, "site_extract_acl_site": "zagros",
                  "spock_mesh_postgres_container": NAME,
                  "portal_db_name": "no_such_db", "id_admin_console_onboard_db_name": "no_such_db",
                  "ansible_connection": "local", "ansible_become": False, "ansible_python_interpreter": shutil.which("python3")}
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "site-extract.yml", "-e", json.dumps(ev)],
                               cwd=ROOT / "ops/ansible", capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
            self.assertIsNone(json.loads((Path(d) / "portal.json").read_text()))
            self.assertIsNone(json.loads((Path(d) / "console.json").read_text()))

    def test_a_group_with_no_router_role_a_host_is_refused(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("ansible-playbook is required")
            self.skipTest("ansible-playbook is required")
        with tempfile.TemporaryDirectory() as d:
            ev = {"site_extract_group": "localhost", "site_extract_site": "zagros_b", "site_extract_hub": "zagros",
                  "site_extract_suffix": "-zagros-b", "site_extract_dest": d, "site_extract_acl_site": "zagros",
                  "spock_mesh_postgres_container": NAME,
                  "router_role": "B", "ansible_connection": "local", "ansible_become": False,
                  "ansible_python_interpreter": shutil.which("python3")}
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "site-extract.yml", "-e", json.dumps(ev)],
                               cwd=ROOT / "ops/ansible", capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("GB-652: no host of localhost has router_role A", r.stdout)
            self.assertEqual(list(Path(d).iterdir()), [])

    def peers(self):
        psql("netbird", f"""INSERT INTO public.peers VALUES
          ('p-b', 'acct', 'wg-b', 'bo-laptop', '11111111-1111-1111-1111-111111111111', '2026-03-01 10:00+00', '2026-03-02 00:00+00',
           '2026-03-03 00:00+00', '{MARK}-peer-setup'),
          ('p-hub', 'acct', 'wg-hub', 'hub-relay', '', '2026-03-01 11:00+00', NULL, NULL, '{MARK}-peer-setup'),
          ('p-old', 'acct', 'wg-old', 'old-sensor', '', '2025-01-01 00:00+00', NULL, NULL, '{MARK}-peer-setup');
          INSERT INTO public.group_peers VALUES ('g-all', 'p-b'), ('g-b', 'p-b'), ('g-all', 'p-hub');""")
        self.addCleanup(psql, "netbird", "DELETE FROM public.peers; DELETE FROM public.group_peers;")

    def test_a_one_site_goatnet_reads_every_peer(self):
        self.peers()
        raw, r = self.read()
        nb = r["netbird"]
        self.assertEqual((nb["mesh"], nb["unplaced"]), ("one-site", []))
        self.assertEqual([p["id"] for p in nb["peers"]], ["p-b", "p-hub", "p-old"])
        b = nb["peers"][0]
        self.assertEqual(b, {"id": "p-b", "name": "bo-laptop", "user_id": "11111111-1111-1111-1111-111111111111", "key": "wg-b",
                             "created_at": "2026-03-01T10:00:00Z", "last_login": "2026-03-02T00:00:00Z",
                             "last_seen": "2026-03-03T00:00:00Z", "groups": ["zagros-b-users"]})
        self.assertNotIn(MARK, raw["netbird"])

    def test_with_spock_a_site_reads_its_own_peers_and_every_unplaced_one(self):
        self.peers()
        psql("netbird", """CREATE SCHEMA spock; CREATE TABLE spock.node (node_id int, node_name text);
          CREATE TABLE spock.local_node (node_id int); INSERT INTO spock.node VALUES (1, 'zagros'), (2, 'zagros_b'); INSERT INTO spock.local_node VALUES (1);
          CREATE TABLE public.goat_peer_provenance (peer_id text PRIMARY KEY, account_id text, created_site text, created_at timestamptz DEFAULT now());
          INSERT INTO public.goat_peer_provenance (peer_id, account_id, created_site) VALUES ('p-b', 'acct', 'zagros_b'), ('p-hub', 'acct', 'zagros');""")
        self.addCleanup(psql, "netbird", "DROP SCHEMA spock CASCADE; DROP TABLE IF EXISTS public.goat_peer_provenance, public.peer_connections;")
        raw, r = self.read()
        nb = r["netbird"]
        self.assertEqual((nb["mesh"], nb["provenance"], nb["liveness"], nb["nodes"]), ("spock", True, "peers", ["zagros", "zagros_b"]))
        self.assertEqual([p["id"] for p in nb["peers"]], ["p-b"])
        self.assertEqual(nb["unplaced"], [{"id": "p-old", "name": "old-sensor"}])
        psql("netbird", "INSERT INTO public.goat_peer_provenance (peer_id, account_id, created_site) VALUES ('p-old', 'acct', 'zagros_gone');")
        _, r = self.read()
        self.assertEqual(r["netbird"]["unplaced"], [{"id": "p-old", "name": "old-sensor"}], "a row naming a removed node does not place the peer")
        psql("netbird", "DELETE FROM public.goat_peer_provenance WHERE peer_id = 'p-old';")
        _, r = self.read(site="zagros", suffix="-zagros")
        self.assertEqual([p["id"] for p in r["netbird"]["peers"]], ["p-hub"])
        self.assertNotIn(MARK, raw["netbird"])
        psql("netbird", "CREATE TABLE public.peer_connections (peer_id text, last_seen timestamptz);")
        _, r = self.read()
        self.assertEqual((r["netbird"]["liveness"], r["netbird"]["peers"][0]["last_seen"]), ("peer_connections", None))
        psql("netbird", "DROP TABLE public.goat_peer_provenance;")
        _, r = self.read()
        nb = r["netbird"]
        self.assertEqual((nb["provenance"], nb["peers"]), (False, []))
        self.assertEqual([p["id"] for p in nb["unplaced"]], ["p-b", "p-hub", "p-old"])

if __name__ == "__main__":
    unittest.main()
