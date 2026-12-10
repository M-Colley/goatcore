"""postgres-a's server certificate from the site's SPIRE (design row 5).

docs/design/validated-encryption-every-hop.md row 5: postgres-a serves TLS with
its own SVID. libpq's verify-full compares the host a client dials with the
certificate's DNS names, so the SPIRE entry carries the host's postgres_tls_name
first (the CN; replication peers dial it) and postgres-a (the compose network).
The postgres-a-spiffe-helper compose service writes server.crt, server.key and
ca.crt (this site's bundle only) into the directory postgres-a mounts as /svid;
GOAT_PG_TLS in .env (from postgres_tls, unset = off) turns TLS on.

Checked:
  - roles/spire/tasks/entries.yml passes an entry's extra_dns_names as further
    -dns flags after its cn_dns_name, and an entry without them as before;
  - roles/spire/tasks/postgres-entry.yml adds the postgres-a entry only on a
    host with postgres_tls_name, once, and updates an existing postgres-a entry
    whose DNS names differ (a changed postgres_tls_name);
  - on an agent-only node (a site's streaming standby) the same file creates
    the entry on the CA holder under the node's agent, after the agent holds
    its SVID, and updates it on a changed name;
  - the compose file: the helper is profile-gated, runs as 26:1000 with no
    network and no capabilities, writes the directory postgres-a mounts read
    only at /svid; postgres-a reads GOAT_PG_TLS from .env, empty by default;
    `docker compose config` with no profile leaves the helper out;
  - the helper configuration names the three files goat-pg-entrypoint reads
    and no federated bundles; the reload units watch those files;
  - tasks/postgres-a-tls.yml does nothing on a host with postgres_tls unset
    that never had it on, and on a host that had it on, off stops and removes
    the helper, disables and removes the reload units, and removes the files;
  - tasks/postgres-tls-assert.yml refuses a boolean (YAML's unquoted on and
    off), an unknown value, and on or required without postgres_tls_name;
  - both .env writers carry GOAT_PG_TLS and the helper's memory keys; off
    after on also removes the OpenSSL configuration (ADR 1325) from /svid.
  - site-bootstrap.yml's first play (localhost) refuses postgres_tls other
    than unset, empty or off on any postgres-spock-only host, naming it.

Run: python3 -m pytest tests/test_postgres_a_server_svid.py
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
SPIRE_TASKS = ANSIBLE / "roles/spire/tasks"
COMPOSE = ROOT / "ops/compose/mgmt-host/docker-compose.yml"
TD = "zagros-a.zagros.example"
HELPER_SELECTOR = "docker:label:com.docker.compose.service:postgres-a-spiffe-helper"

RECORDING_DOCKER = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in docker (and systemctl): records each call's argv as one JSON
    # line; answers `entry show -output json` with FAKE_SPIRE_JSON and any other
    # `entry show` with no entries.
    import json, os, sys
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
        log.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + "\\n")
    if "show" in sys.argv:
        if "-output" in sys.argv:
            print(os.environ.get("FAKE_SPIRE_JSON", '{"entries":[]}'))
        else:
            print("Found 0 entries")
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class PlayCase(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        for name in ("docker", "systemctl"):
            tool = self.tmp / "bin" / name
            tool.write_text(RECORDING_DOCKER)
            tool.chmod(0o755)
        self.log = self.tmp / "docker.log"
        self.spire_json = '{"entries":[]}'
        self.log.write_text("")

    def play(self, vars_, tasks, extra=(), ok=True):
        (self.tmp / "play.yml").write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars: {json.dumps(vars_)}
              tasks:
            """) + textwrap.indent(tasks, "    "))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                   FAKE_DOCKER_LOG=str(self.log), FAKE_SPIRE_JSON=self.spire_json, ANSIBLE_NOCOLOR="1")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", *extra, str(self.tmp / "play.yml")],
                           env=env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def calls(self, tool):
        return [c[1:] for c in map(json.loads, self.log.read_text().splitlines()) if c[0] == tool]

    def docker_calls(self):
        return self.calls("docker")


class SpireEntry(PlayCase):
    BASE = {
        "spire_bin_dir": "/opt/spire/bin",
        "spire_trust_domain": TD,
        "spire_agent_node_path": "agent/mgmt-zagros-a-01",
        "spire_default_svid_ttl_seconds": 3600,
    }

    def creates(self, entries):
        self.play(dict(self.BASE, spire_compose_dir=str(self.tmp), spire_registration_entries=entries),
                  f"- ansible.builtin.import_tasks: {SPIRE_TASKS / 'entries.yml'}\n")
        return [c for c in self.docker_calls() if "create" in c]

    def test_extra_dns_names_follow_the_cn_name(self):
        [create] = self.creates([{
            "spiffe_id": "postgres-a", "cn_dns_name": "pg.zagros-a.mesh",
            "extra_dns_names": ["postgres-a"], "selector": HELPER_SELECTOR}])
        self.assertEqual(create[create.index("-spiffeID") + 1], f"spiffe://{TD}/postgres-a")
        dns = [create[i + 1] for i, a in enumerate(create) if a == "-dns"]
        self.assertEqual(dns, ["pg.zagros-a.mesh", "postgres-a"])
        self.assertEqual(create[-2:], ["-x509SVIDTTL", "3600"])

    def test_an_entry_without_extra_names_is_created_as_before(self):
        [create] = self.creates([{
            "spiffe_id": "fabric-health", "cn_dns_name": "fabric-health-trial-peer",
            "selector": "docker:label:com.docker.compose.service:fabric-health-spiffe-helper",
            "x509_svid_ttl_seconds": 900}])
        self.assertEqual(create, [
            "exec", "spire-server", "/opt/spire/bin/spire-server", "entry", "create",
            "-parentID", f"spiffe://{TD}/agent/mgmt-zagros-a-01",
            "-spiffeID", f"spiffe://{TD}/fabric-health",
            "-selector", "docker:label:com.docker.compose.service:fabric-health-spiffe-helper",
            "-dns", "fabric-health-trial-peer", "-x509SVIDTTL", "900"])

    def entries_after_fold_in(self, extra_vars):
        out = self.play(dict(self.BASE, spire_compose_dir=str(self.tmp),
                             spire_registration_entries=[{"spiffe_id": "fabric-health"}], **extra_vars),
                        f"- ansible.builtin.import_tasks: {SPIRE_TASKS / 'postgres-entry.yml'}\n"
                        "- ansible.builtin.copy:\n"
                        "    content: \"{{ spire_registration_entries | to_json }}\"\n"
                        f"    dest: {self.tmp / 'entries.json'}\n")
        return json.loads((self.tmp / "entries.json").read_text())

    def test_postgres_entry_on_a_host_with_postgres_tls_name(self):
        entries = self.entries_after_fold_in({"postgres_tls_name": "pg.zagros-a.mesh"})
        self.assertEqual(entries[1], {
            "spiffe_id": "postgres-a", "cn_dns_name": "pg.zagros-a.mesh",
            "extra_dns_names": ["postgres-a"], "selector": HELPER_SELECTOR,
            "x509_svid_ttl_seconds": 3600})
        self.assertEqual(len(entries), 2)

    def test_no_postgres_entry_without_postgres_tls_name(self):
        self.assertEqual(self.entries_after_fold_in({}), [{"spiffe_id": "fabric-health"}])
        self.assertEqual(self.entries_after_fold_in({"postgres_tls_name": ""}), [{"spiffe_id": "fabric-health"}])

    def held(self, dns_names, ttl=1800):
        self.spire_json = json.dumps({"entries": [{
            "id": "64b8cfb7-a785-40fb-88e8-33cef857542b", "dns_names": dns_names, "x509_svid_ttl": ttl,
            "spiffe_id": {"path": "/postgres-a", "trust_domain": TD}}]})

    def updates(self):
        return [c for c in self.docker_calls() if "update" in c]

    def test_a_changed_postgres_tls_name_updates_the_held_entry(self):
        self.held(["pg-old.zagros-a.mesh", "postgres-a"])
        self.entries_after_fold_in({"postgres_tls_name": "pg.zagros-a.mesh"})
        [show] = [c for c in self.docker_calls() if "show" in c]
        self.assertEqual(show[show.index("-parentID") + 1], f"spiffe://{TD}/agent/mgmt-zagros-a-01")
        self.assertEqual(self.updates(), [[
            "exec", "spire-server", "/opt/spire/bin/spire-server", "entry", "update",
            "-entryID", "64b8cfb7-a785-40fb-88e8-33cef857542b",
            "-parentID", f"spiffe://{TD}/agent/mgmt-zagros-a-01",
            "-spiffeID", f"spiffe://{TD}/postgres-a",
            "-selector", HELPER_SELECTOR,
            "-dns", "pg.zagros-a.mesh", "-dns", "postgres-a", "-x509SVIDTTL", "1800"]])

    def test_a_held_entry_with_the_wanted_names_is_left_alone(self):
        self.held(["pg.zagros-a.mesh", "postgres-a"])
        self.entries_after_fold_in({"postgres_tls_name": "pg.zagros-a.mesh"})
        self.assertEqual(self.updates(), [])

    def test_no_held_entry_updates_nothing(self):
        self.entries_after_fold_in({"postgres_tls_name": "pg.zagros-a.mesh"})
        self.assertEqual(self.updates(), [])

    def test_no_entry_read_without_postgres_tls_name(self):
        self.entries_after_fold_in({})
        self.assertEqual(self.docker_calls(), [])

    def test_main_imports_the_postgres_entry_before_the_reconcile(self):
        main = (SPIRE_TASKS / "main.yml").read_text()
        self.assertLess(main.index("import_tasks: postgres-entry.yml"), main.index("import_tasks: entries.yml"))


class SpireEntryOnANode(SpireEntry):
    """An agent-only node (a site's streaming standby): the entry is created on
    the CA holder, under the node's agent, not folded into a server's list."""
    NODE = dict(SpireEntry.BASE, spire_agent_only=True, spire_ca_holder="localhost",
                spire_agent_node_path="agent/zagros-a-core-b")

    def run_node(self, extra_vars):
        self.play(dict(self.NODE, spire_compose_dir=str(self.tmp), spire_registration_entries=[], **extra_vars),
                  f"- ansible.builtin.import_tasks: {SPIRE_TASKS / 'postgres-entry.yml'}\n"
                  "- ansible.builtin.copy:\n"
                  "    content: \"{{ spire_registration_entries | to_json }}\"\n"
                  f"    dest: {self.tmp / 'entries.json'}\n")
        return json.loads((self.tmp / "entries.json").read_text())

    def test_a_node_creates_its_entry_under_its_own_agent(self):
        self.assertEqual(self.run_node({"postgres_tls_name": "pg-b.zagros-a.mesh"}), [])
        self.assertEqual([c for c in self.docker_calls() if "create" in c], [[
            "exec", "spire-server", "/opt/spire/bin/spire-server", "entry", "create",
            "-parentID", f"spiffe://{TD}/agent/zagros-a-core-b",
            "-spiffeID", f"spiffe://{TD}/postgres-a",
            "-selector", HELPER_SELECTOR,
            "-dns", "pg-b.zagros-a.mesh", "-dns", "postgres-a", "-x509SVIDTTL", "3600"]])
        self.assertEqual(self.updates(), [])

    def test_a_node_holding_its_entry_creates_nothing(self):
        self.held(["pg-b.zagros-a.mesh", "postgres-a"])
        self.run_node({"postgres_tls_name": "pg-b.zagros-a.mesh"})
        self.assertEqual([c for c in self.docker_calls() if "create" in c or "update" in c], [])

    def test_a_node_whose_name_changed_updates_its_entry(self):
        self.held(["pg-old.zagros-a.mesh", "postgres-a"])
        self.run_node({"postgres_tls_name": "pg-b.zagros-a.mesh"})
        self.assertEqual([c for c in self.docker_calls() if "create" in c], [])
        [update] = self.updates()
        self.assertEqual(update[update.index("-parentID") + 1], f"spiffe://{TD}/agent/zagros-a-core-b")
        self.assertEqual([update[i + 1] for i, a in enumerate(update) if a == "-dns"], ["pg-b.zagros-a.mesh", "postgres-a"])

    def test_a_node_without_postgres_tls_name_calls_nothing(self):
        self.run_node({})
        self.assertEqual(self.docker_calls(), [])

    def test_the_selector_cannot_take_another_helpers_svid(self):
        # A compose service label is matched whole: the replicator's helper is
        # another value of the same label.
        self.assertTrue(HELPER_SELECTOR.endswith(":postgres-a-spiffe-helper"))
        self.assertNotIn("postgres-a-replicator-helper", (SPIRE_TASKS / "postgres-entry.yml").read_text().split("block:")[1])

    def test_agent_only_creates_it_after_the_svid_and_before_the_ledger(self):
        tasks = (SPIRE_TASKS / "agent-only.yml").read_text()
        at = tasks.index("import_tasks: postgres-entry.yml")
        self.assertLess(tasks.index("the agent must actually obtain an SVID"), at)
        self.assertLess(at, tasks.index("tasks_from: promote"))


class Compose(unittest.TestCase):
    def setUp(self):
        self.services = yaml.safe_load(COMPOSE.read_text())["services"]

    def test_helper_is_profile_gated_and_least_privileged(self):
        h = self.services["postgres-a-spiffe-helper"]
        self.assertEqual(h["profiles"], ["postgres-tls"])
        self.assertEqual(h["user"], "26:1000")
        self.assertEqual(h["network_mode"], "none")
        self.assertEqual(h["cap_drop"], ["ALL"])
        self.assertIn("@sha256:", h["image"])
        self.assertIn("${POSTGRES_A_SVID_DIR:-/opt/docker-data/postgres-a-svid}:/svid", h["volumes"])
        self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", h["volumes"])

    def test_postgres_a_reads_the_helper_files_read_only(self):
        pg = self.services["postgres-a"]
        self.assertIn("${POSTGRES_A_SVID_DIR:-/opt/docker-data/postgres-a-svid}:/svid:ro", pg["volumes"])
        self.assertEqual(pg["environment"]["GOAT_PG_TLS"], "${GOAT_PG_TLS:-}")
        self.assertEqual(pg["environment"]["GOAT_PG_TLS_DIR"], "/svid")
        self.assertNotIn("depends_on", pg)

    def test_compose_config_without_the_profile_leaves_the_helper_out(self):
        if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"],
                                                        capture_output=True).returncode != 0:
            self.skipTest("docker compose is required")
        image = "registry.example/x@sha256:" + "a" * 64
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"),
               "POSTGRES_SUPERUSER_PASSWORD": "p" * 16, "POSTGRES_SPOCK_IMAGE": image,
               "SIGNAL_SERVER_IMAGE": image, "MGMT_HOST_BOOTSTRAP_IMAGE": image}
        # Every ${VAR:?} the file requires, so config interpolates.
        required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", COMPOSE.read_text()))
        self.assertLessEqual(required, set(env))
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(["docker", "compose", "--project-directory", d, "-f", str(COMPOSE),
                                "config", "--format", "json"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            cfg = json.loads(r.stdout)
            self.assertNotIn("postgres-a-spiffe-helper", cfg["services"])
            self.assertEqual(cfg["services"]["postgres-a"]["environment"]["GOAT_PG_TLS"], "")
            r = subprocess.run(["docker", "compose", "--project-directory", d, "-f", str(COMPOSE),
                                "--profile", "postgres-tls", "config", "--format", "json"],
                               env=dict(env, GOAT_PG_TLS="required"), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            cfg = json.loads(r.stdout)
            self.assertIn("postgres-a-spiffe-helper", cfg["services"])
            self.assertEqual(cfg["services"]["postgres-a"]["environment"]["GOAT_PG_TLS"], "required")


class Rendered(PlayCase):
    def render(self, name, vars_):
        dest = self.tmp / name
        self.play(vars_, f"- ansible.builtin.template:\n"
                         f"    src: {ANSIBLE / 'templates' / (name + '.j2')}\n"
                         f"    dest: {dest}\n")
        return dest.read_text()

    def test_helper_conf_writes_the_entrypoint_files_and_this_site_bundle_only(self):
        conf = self.render("postgres-a-spiffe-helper.conf", {"postgres_tls_name": "pg.zagros-a.mesh"})
        settings = dict(line.split("=", 1) for line in conf.splitlines()
                        if "=" in line and not line.startswith("#"))
        settings = {k.strip(): v.strip().strip('"') for k, v in settings.items()}
        self.assertEqual(settings["cert_dir"], "/svid")
        self.assertEqual(settings["svid_file_name"], "server.crt")
        self.assertEqual(settings["svid_key_file_name"], "server.key")
        self.assertEqual(settings["svid_bundle_file_name"], "ca.crt")
        self.assertEqual(settings["agent_address"], "/run/spire/sockets/agent.sock")
        self.assertNotIn("include_federated_domains", settings)

    def test_reload_units_watch_the_three_files_and_reload_postgres(self):
        vars_ = {"postgres_tls_svid_dir": "/opt/docker-data/postgres-a-svid", "postgres_tls_reload_settle_s": 5}
        path = self.render("postgres-a-tls-reload.path", vars_)
        watched = [line.split("=", 1)[1] for line in path.splitlines() if line.startswith("PathChanged=")]
        self.assertEqual(watched, [f"/opt/docker-data/postgres-a-svid/{f}" for f in ("server.crt", "server.key", "ca.crt")])
        self.assertIn("Unit=postgres-a-tls-reload.service", path)
        service = self.render("postgres-a-tls-reload.service", vars_)
        self.assertIn("ExecStartPre=/bin/sleep 5", service)
        self.assertIn('ExecStart=/usr/bin/docker exec postgres-a psql -U postgres -AtXqc "SELECT pg_reload_conf()"', service)


class TlsOff(PlayCase):
    def vars_(self, value):
        v = {"compose_dir": str(self.tmp / "compose"), "postgres_tls_svid_dir": str(self.tmp / "svid"),
             "postgres_tls_systemd_dir": str(self.tmp / "systemd")}
        if value is not None:
            v["postgres_tls"] = value
        return v

    def run_tasks(self, value, ok=True, name=None):
        v = self.vars_(value)
        if name is not None:
            v["postgres_tls_name"] = name
        self.play(v, f"- ansible.builtin.include_tasks: {ANSIBLE / 'tasks/postgres-a-tls.yml'}\n", ok=ok)

    def test_unset_and_off_touch_nothing_on_a_host_that_never_had_it(self):
        for value in (None, "off", ""):
            self.run_tasks(value)
            self.assertEqual(self.log.read_text(), "")
            for d in ("svid", "compose", "systemd"):
                self.assertFalse((self.tmp / d).exists())

    def test_off_after_on_removes_the_helper_units_and_files(self):
        compose, svid, systemd = (self.tmp / d for d in ("compose", "svid", "systemd"))
        for d in (compose, svid, systemd):
            d.mkdir()
        (compose / "postgres-a-spiffe-helper.conf").write_text("x")
        for f in ("server.crt", "server.key", "ca.crt", "openssl-pq-groups.cnf"):
            (svid / f).write_text("x")
        for u in ("path", "service"):
            (systemd / f"postgres-a-tls-reload.{u}").write_text("x")
        self.run_tasks("off")
        self.assertEqual(self.calls("systemctl"), [["disable", "--now", "postgres-a-tls-reload.path"], ["daemon-reload"]])
        self.assertEqual(self.docker_calls(), [["compose", "rm", "--stop", "--force", "postgres-a-spiffe-helper"]])
        self.assertEqual(list(svid.iterdir()), [])
        self.assertEqual(list(systemd.iterdir()), [])
        self.assertFalse((compose / "postgres-a-spiffe-helper.conf").exists())

    def test_a_boolean_or_unknown_value_is_refused_before_anything_runs(self):
        # YAML's unquoted on and off: the play's vars pass them as booleans.
        for value in (True, False, "yes", "On"):
            self.run_tasks(value, ok=False, name="pg.zagros-a.mesh")
            self.assertEqual(self.log.read_text(), "")
        self.run_tasks("on", ok=False)
        self.assertEqual(self.log.read_text(), "")


class RequiredLeavesSpireAWay(PlayCase):
    """postgres_tls 'required' needs SPIRE's datastore on the socket or on
    verify-full, refused before .env carries it."""

    def run_assert(self, extra, ok):
        v = {"postgres_tls": "required", "postgres_tls_name": "pg.zagros-a.mesh", **extra}
        return self.play(v, f"- ansible.builtin.import_tasks: {ANSIBLE / 'tasks/postgres-tls-assert.yml'}\n", ok=ok)

    def test_required_with_tcp_is_refused_without_spire_enabled(self):
        # mgmt-host.yml never has spire_enabled (spire-deploy.yml gets it with -e).
        out = self.run_assert({}, ok=False)
        self.assertIn("would refuse the SPIRE server", out)
        self.run_assert({"spire_datastore_connection_string": "dbname=spire host=postgres-a sslmode=disable"}, ok=False)

    def test_the_socket_or_verify_full_or_another_host_pass(self):
        self.run_assert({"spire_enabled": True, "spire_datastore_socket": True}, ok=True)
        for dsn in ("dbname=spire host=postgres-a sslmode=verify-full sslrootcert=/x",
                    "postgres://spire@postgres-a/spire?sslmode=verify-full"):
            self.run_assert({"spire_enabled": True, "spire_datastore_connection_string": dsn}, ok=True)
        self.run_assert({"spire_datastore_socket": True}, ok=True)
        self.run_assert({"postgres_tls": "on"}, ok=True)


class EnvWriters(unittest.TestCase):
    def test_both_writers_carry_the_tls_switch_and_the_helper_memory(self):
        play = (ANSIBLE / "mgmt-host.yml").read_text()
        task = (ANSIBLE / "tasks/mgmt-host-ceilings-env.yml").read_text()
        self.assertIn("GOAT_PG_TLS={{ postgres_tls | default('', true) }}", play)
        self.assertIn('line: "GOAT_PG_TLS={{ postgres_tls | default(\'\', true) }}"', task)
        self.assertIn("import_tasks: postgres-tls-assert.yml", task)
        for key in ("POSTGRES_A_SPIFFE_HELPER_MEMORY", "POSTGRES_A_SPIFFE_HELPER_MEMORY_RESERVATION"):
            self.assertIn(f"['{key}',", play)
            self.assertIn(f"{{ key: {key}, var:", task)

    def test_the_play_starts_the_helper_before_the_stack(self):
        play = (ANSIBLE / "mgmt-host.yml").read_text()
        self.assertLess(play.index("include_tasks: tasks/postgres-a-tls.yml"), play.index("- name: Bring up stack"))
        self.assertLess(play.index("import_tasks: tasks/postgres-tls-assert.yml"), play.index("- name: Render this play's .env keys"))



class SpockOnlyHost(PlayCase):
    """site-bootstrap.yml's postgres-spock-only profile carries no GOAT_PG_TLS
    and starts no helper, so the first play, the pre-flight gate on localhost,
    refuses postgres_tls on such a host before any play touches one."""

    def refusal(self):
        plays = yaml.safe_load((ANSIBLE / "site-bootstrap.yml").read_text())
        self.assertIn("pre-flight environment gate", plays[0]["name"])
        self.assertEqual(plays[0]["hosts"], "localhost")
        [task] = [t for t in plays[0]["tasks"] if t["name"] == "postgres_tls is refused on a postgres-spock-only host"]
        return task

    def run_refusal(self, hosts, ok):
        inv = self.tmp / "inventory.yml"
        inv.write_text(yaml.safe_dump({"all": {"hosts": {"localhost": {"ansible_connection": "local"}},
                                               "children": {"zagros_a_hosts": {"hosts": hosts}}}}))
        return self.play({"site_id": "zagros-a"}, yaml.safe_dump([self.refusal()]), extra=("-i", str(inv)), ok=ok)

    def spock_only(self, value):
        v = {"mgmt_stack_profile": "postgres-spock-only"}
        if value is not None:
            v["postgres_tls"] = value
        return v

    def test_unset_empty_and_off_pass(self):
        for value in (None, "", "off"):
            self.run_refusal({"core-a": self.spock_only(value)}, ok=True)

    def test_on_required_and_booleans_are_refused_naming_the_host(self):
        for value in ("on", "required", True, False):
            out = self.run_refusal({"core-a": {}, "core-b": self.spock_only(value)}, ok=False)
            self.assertIn("not built", out)
            self.assertIn("core-b, a postgres-spock-only host", out)

    def test_a_host_of_another_profile_is_left_to_mgmt_host(self):
        self.run_refusal({"core-a": {"mgmt_stack_profile": "full", "postgres_tls": "on"}}, ok=True)

    def test_it_runs_before_any_play_on_the_hosts(self):
        plays = yaml.safe_load((ANSIBLE / "site-bootstrap.yml").read_text())
        self.assertEqual(plays[0]["hosts"], "localhost")
        self.assertIsNotNone(self.refusal())


class SpockOnlyHostItself(PlayCase):
    """The refusal also runs on the host: in the postgres-spock-only play (a
    run with --limit <host> matches no host in play 1) and in the
    postgres-spock-image role, which recreates postgres-a from its .env."""

    def bootstrap_task(self):
        plays = yaml.safe_load((ANSIBLE / "site-bootstrap.yml").read_text())
        [play] = [p for p in plays if "postgres-spock only" in p.get("name", "")]
        [block] = [t for t in play["tasks"] if "block" in t]
        [task] = [t for t in block["block"] if t.get("name") == "postgres_tls is refused on a postgres-spock-only host (this host)"]
        self.assertEqual(block["block"].index(task), 0)
        return task

    def role_task(self):
        tasks = yaml.safe_load((ANSIBLE / "roles/postgres-spock-image/tasks/main.yml").read_text())
        self.assertEqual(tasks[0]["name"], "postgres-spock-image | postgres_tls is refused on a postgres-spock-only host")
        return tasks[0]

    def run_task(self, task, vars_, ok):
        return self.play(vars_, yaml.safe_dump([task]), ok=ok)

    def test_the_spock_only_play_refuses_first_on_the_host(self):
        task = self.bootstrap_task()
        for value in ("on", "required", True):
            out = self.run_task(task, {"postgres_tls": value}, ok=False)
            self.assertIn("not built", out)
        for value in (None, "", "off"):
            self.run_task(task, {} if value is None else {"postgres_tls": value}, ok=True)

    def test_the_image_role_refuses_on_a_spock_only_host_only(self):
        task = self.role_task()
        out = self.run_task(task, {"mgmt_stack_profile": "postgres-spock-only", "postgres_tls": "on"}, ok=False)
        self.assertIn("without TLS", out)
        self.run_task(task, {"mgmt_stack_profile": "postgres-spock-only", "postgres_tls": "off"}, ok=True)
        self.run_task(task, {"mgmt_stack_profile": "postgres-spock-only"}, ok=True)
        self.run_task(task, {"mgmt_stack_profile": "full", "postgres_tls": "on"}, ok=True)


if __name__ == "__main__":
    unittest.main()
