"""Phase-1 live checks, each with fakes: no test reads a host, a registry or a
real container runtime (docs/design/federation-preflight.md)."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import preflight_live as live  # noqa: E402


def load_preflight():
    spec = importlib.util.spec_from_file_location("preflight_under_test", HERE / "preflight.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# `chronyc -c tracking` of a host synchronized to an outside server, 1.2 ms off.
CHRONY_GOOD = ("C0000201,192.0.2.123,3,1794571200.123456789,0.001234567,-0.000020000,0.000300000,"
               "-3.141,0.002,0.050,0.012345678,0.000456789,64.5,Normal\n")


def host(ss="", wg="", containers="", pids="", ss_ok=True, name="edge-1", chrony=CHRONY_GOOD, chrony_ok=True,
         timedatectl="", timedatectl_ok=False):
    return {"host": name, "ss": ss, "wg": wg, "containers": containers, "pids": pids, "ss_ok": ss_ok,
            "chrony": chrony, "chrony_ok": chrony_ok, "timedatectl": timedatectl, "timedatectl_ok": timedatectl_ok}


NETBIRD_WG = "udp   UNCONN 0      0            0.0.0.0:51820      0.0.0.0:*\n"
EDGE_TCP = 'tcp   LISTEN 0      4096   192.0.2.10:7448   0.0.0.0:*    users:(("zenohd",pid=4242,fd=9))\n'


class EdgePorts(unittest.TestCase):
    def check(self, facts, wg_port=51820, edge_port=7448, bind=None):
        return live.check_edge_ports({"edge-1": facts}, ["edge-1"], wg_port, "wg-fed0", edge_port,
                                     "goat-zenoh-edge-xab", "xab_edge", bind)

    def test_free_ports_pass(self):
        r = self.check(host(ss='tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\n'))
        self.assertEqual(r.outcome, live.PASS, r)

    def test_netbird_holding_the_tunnel_port_is_a_collision(self):
        # The 9 Nov run: NetBird's own WireGuard interface held UDP 51820.
        r = self.check(host(ss=NETBIRD_WG, wg="wt0\t51820\n"))
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-131"), r)
        self.assertIn("WireGuard interface wt0", r.detail)
        self.assertIn("NetBird holds UDP 51820", r.fix)

    def test_a_userspace_process_holding_the_port_is_named(self):
        r = self.check(host(ss='udp UNCONN 0 0 [::]:51820 [::]:* users:(("netbird",pid=77,fd=5))\n'))
        self.assertEqual(r.outcome, live.FAIL)
        self.assertIn("process netbird (pid 77)", r.detail)

    def test_this_peerings_own_interface_on_a_rerun_is_not_a_collision(self):
        r = self.check(host(ss=NETBIRD_WG, wg="wg-fed0\t51820\n"))
        self.assertEqual(r.outcome, live.PASS, r)
        self.assertIn("own service", r.detail)

    def test_this_peerings_own_edge_container_is_not_a_collision(self):
        r = self.check(host(ss=EDGE_TCP, pids="4242 /goat-zenoh-edge-xab\n"))
        self.assertEqual(r.outcome, live.PASS, r)

    def test_another_peerings_edge_router_on_our_address_is_a_collision(self):
        # Same address, same port: the two routers cannot both listen.
        r = self.check(host(ss=EDGE_TCP, pids="4242 /goat-zenoh-edge-xac\n"), bind="192.0.2.10")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-131"), r)
        self.assertIn("container goat-zenoh-edge-xac", r.detail)

    def test_another_peerings_edge_router_on_its_own_link_address_does_not_collide(self):
        # The shared edge: the first peering's router holds 7448 on its link
        # address; ours binds a different link address.
        first = 'tcp LISTEN 0 4096 169.254.77.0:7448 0.0.0.0:* users:(("zenohd",pid=4242,fd=9))\n'
        r = self.check(host(ss=first, pids="4242 /goat-zenoh-edge-xab2\n"), bind="169.254.77.2")
        self.assertEqual(r.outcome, live.PASS, r)
        self.assertIn("on another address", r.detail)
        # Before phase 9 the link address is not known yet: a holder on a
        # specific address still does not collide.
        self.assertEqual(self.check(host(ss=first, pids="4242 /goat-zenoh-edge-xab2\n"), bind="pending").outcome,
                         live.PASS)

    def test_a_wildcard_on_either_side_is_a_collision(self):
        wild = 'tcp LISTEN 0 4096 0.0.0.0:7448 0.0.0.0:* users:(("zenohd",pid=4242,fd=9))\n'
        wild6 = 'tcp LISTEN 0 4096 [::]:7448 [::]:* users:(("zenohd",pid=4242,fd=9))\n'
        pids = "4242 /goat-zenoh-edge-xac\n"
        for ss in (wild, wild6):
            for bind in ("169.254.77.2", "pending"):
                self.assertEqual(self.check(host(ss=ss, pids=pids), bind=bind).outcome, live.FAIL, (ss, bind))
        specific = 'tcp LISTEN 0 4096 169.254.77.0:7448 0.0.0.0:* users:(("zenohd",pid=4242,fd=9))\n'
        self.assertEqual(self.check(host(ss=specific, pids=pids), bind="0.0.0.0").outcome, live.FAIL)
        # A container publishing the port on every address collides too.
        self.assertEqual(self.check(host(containers="goat-zenoh-edge-xac\t0.0.0.0:7448->7448/tcp\n"),
                                    bind="169.254.77.2").outcome, live.FAIL)
        self.assertEqual(self.check(host(containers="goat-zenoh-edge-xac\t169.254.77.0:7448->7448/tcp\n"),
                                    bind="169.254.77.2").outcome, live.PASS)

    def test_the_bind_address_comes_from_apply_then_the_deployment_else_it_is_pending(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(live.edge_bind_address(t, t, "xab_edge", {})[0], "pending")
            gv = Path(t) / "ops/ansible/group_vars/xab_edge"
            gv.mkdir(parents=True)
            (gv / "edge.yml").write_text('goat_zenoh_edge_bind_address: "0.0.0.0"\n')
            self.assertEqual(live.edge_bind_address(t, t, "xab_edge", {})[0], "0.0.0.0")
            ap = Path(t) / "applied/ops/ansible/group_vars/xab_edge"
            ap.mkdir(parents=True)
            (ap / "federation-xab-transport.yml").write_text('goat_zenoh_edge_bind_address: "169.254.77.2"\n')
            self.assertEqual(live.edge_bind_address(t, t, "xab_edge", {})[0], "169.254.77.2")
            self.assertEqual(live.edge_bind_address(t, t, "xab_edge", {"FED_EDGE_BIND_ADDRESS": "x"})[0], "x")

    def test_docker_proxy_for_our_published_port_is_ours(self):
        ss = 'tcp LISTEN 0 4096 192.0.2.10:7448 0.0.0.0:* users:(("docker-proxy",pid=900,fd=4))\n'
        cont = "goat-zenoh-edge-xab\t192.0.2.10:7448->7448/tcp\n"
        self.assertEqual(self.check(host(ss=ss, containers=cont)).outcome, live.PASS)
        self.assertEqual(self.check(host(ss=ss, containers="other\t192.0.2.10:7448->7448/tcp\n")).outcome, live.FAIL)

    def test_a_port_published_without_a_socket_is_a_collision(self):
        # Docker's userland proxy off: the published port has no listening socket.
        cont = "goat-zenoh-edge-xac\t0.0.0.0:7448->7448/tcp\n"
        r = self.check(host(containers=cont))
        self.assertEqual(r.outcome, live.FAIL, r)
        self.assertIn("published by container goat-zenoh-edge-xac", r.detail)
        self.assertEqual(self.check(host(containers="goat-zenoh-edge-xab\t0.0.0.0:7448->7448/tcp\n")).outcome,
                         live.PASS)

    def test_no_probe_answer_is_a_failure_not_a_pass(self):
        r = live.check_edge_ports({}, ["edge-1"], 51820, "wg-fed0", 7448, "x", "xab_edge")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-133"))

    def test_ss_missing_is_a_failure(self):
        self.assertEqual(self.check(host(ss_ok=False)).code, "GB-133")

    def test_an_empty_group_is_blocked(self):
        r = live.check_edge_ports({}, [], 51820, "wg-fed0", 7448, "x", "xab_edge")
        self.assertEqual(r.outcome, live.BLOCKED)


class CorePorts(unittest.TestCase):
    def test_metrics_port_held_by_another_service(self):
        ss = 'tcp LISTEN 0 4096 127.0.0.1:9310 0.0.0.0:* users:(("prometheus",pid=55,fd=7))\n'
        r = live.check_core_ports({"core-1": host(ss=ss, name="core-1")}, ["core-1"], 9310,
                                  "goat-fed-republisher-xab", "xab_core")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-132"))

    def test_metrics_port_held_by_our_republisher(self):
        ss = 'tcp LISTEN 0 4096 127.0.0.1:9310 0.0.0.0:* users:(("republisher",pid=56,fd=7))\n'
        r = live.check_core_ports({"core-1": host(ss=ss, pids="56 /goat-fed-republisher-xab\n", name="core-1")},
                                  ["core-1"], 9310, "goat-fed-republisher-xab", "xab_core")
        self.assertEqual(r.outcome, live.PASS, r)



# Our SPIRE server's container, as `docker ps` lists it: a goatlite's server deployed
# with spire_federation_enabled: false publishes its admin port alone (GB-638).
SPIRE_ADMIN_ONLY = "spire-server\t127.0.0.1:8083->8081/tcp\n"
SPIRE_ADMIN_SS = 'tcp LISTEN 0 4096 127.0.0.1:8083 0.0.0.0:* users:(("docker-proxy",pid=71,fd=8))\n'
SPIRE_PUBLISHED = "spire-server\t127.0.0.1:8083->8081/tcp, 192.0.2.20:8444->8443/tcp\n"
SPIRE_PUBLISHED_SS = SPIRE_ADMIN_SS + 'tcp LISTEN 0 4096 192.0.2.20:8444 0.0.0.0:* users:(("docker-proxy",pid=72,fd=8))\n'


def write_spire_peering(repo, edge_group="xab_edge", server_host="core-1", server_addr="192.0.2.20"):
    """What `goatbuilder federate allocate` writes for a rendered peering whose
    phase 13 federates SPIRE, and roles/spire's publish port default."""
    gv = Path(repo) / "ops/ansible/group_vars" / edge_group
    gv.mkdir(parents=True, exist_ok=True)
    (gv / "peering-values.yml").write_text(f'peering_spire_server_host: "{server_host}"\n')
    (gv / "peering-deployment.yml").write_text(f'peering_spire_enabled: true\npeering_spire_server_addr: "{server_addr}"\n')
    d = Path(repo) / "ops/ansible/roles/spire/defaults"
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.yml").write_text('spire_federation_bundle_host_port: "8444"\n')
    d = Path(repo) / "ops/ansible/roles/goat-peering-spire/defaults"
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.yml").write_text("peering_spire_enabled: false\npeering_spire_container: spire-server\n"
                                "peering_spire_server_bundle_port: \"{{ spire_federation_bundle_host_port | default('8444') }}\"\n")


class SpireBundle(unittest.TestCase):
    """GB-638 (C4 round 3, stop S8): phase 13 forwards the partner's bundle refreshes
    to our SPIRE server's published bundle endpoint, and phase 14's spire/refresh
    fails on both sides when nothing publishes it. Phase 1 reads it first."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.repo = Path(self.t.name)
        write_spire_peering(self.repo)
        self.inputs = live.spire_bundle_inputs(self.repo, "xab_edge")

    def tearDown(self):
        self.t.cleanup()

    def test_inputs_are_read_where_phase_13_reads_them(self):
        self.assertEqual(self.inputs, {"enabled": True, "server_host": "core-1", "server_addr": "192.0.2.20",
                                       "port": "8444",
                                       "port_from": "roles/spire default spire_federation_bundle_host_port",
                                       "container": "spire-server"})

    def test_a_server_that_publishes_no_bundle_endpoint_is_refused_with_the_lines_and_the_deploy(self):
        gv = self.repo / "ops/ansible/group_vars/zagros_hosts"
        gv.mkdir(parents=True)
        (gv / "spire.yml").write_text("spire_federation_enabled: false\n")
        facts = {"core-1": host(ss=SPIRE_ADMIN_SS, containers=SPIRE_ADMIN_ONLY, name="core-1")}
        r = live.check_spire_bundle(facts, self.inputs, ["core-1"], "zagros", "zagros_hosts",
                                    live.spire_site_settings(self.repo, "zagros_hosts"))
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-638"), r)
        self.assertIn("192.0.2.20:8444", r.detail)
        self.assertIn("nothing listens there", r.detail)
        self.assertIn("ops/ansible/group_vars/zagros_hosts/spire.yml sets spire_federation_enabled: false", r.detail)
        for line in ("ops/ansible/group_vars/zagros_hosts/spire.yml",
                     "  spire_federation_enabled: true\n",
                     "  spire_federation_publish_bundle_endpoint: true\n",
                     '  spire_federation_bundle_host_bind: "{{ mesh_ip_a }}"\n',
                     '  spire_federation_bundle_host_port: "8444"\n',
                     "goatbuilder standup zagros --site zagros --from 9 --to 9"):
            self.assertIn(line, r.fix)

    def test_the_published_bundle_endpoint_passes(self):
        facts = {"core-1": host(ss=SPIRE_PUBLISHED_SS, containers=SPIRE_PUBLISHED, name="core-1")}
        r = live.check_spire_bundle(facts, self.inputs, ["core-1"])
        self.assertEqual(r.outcome, live.PASS, r)
        self.assertIn("spire-server", r.detail)

    def test_a_server_on_the_host_network_listening_there_passes(self):
        ss = 'tcp LISTEN 0 4096 192.0.2.20:8444 0.0.0.0:* users:(("spire-server",pid=81,fd=9))\n'
        facts = {"core-1": host(ss=ss, pids="81 /spire-server\n", containers="spire-server\t\n", name="core-1")}
        r = live.check_spire_bundle(facts, self.inputs, ["core-1"])
        self.assertEqual(r.outcome, live.PASS, r)

    def test_the_bundle_endpoint_on_another_address_is_refused(self):
        containers = "spire-server\t192.0.2.99:8444->8443/tcp\n"
        facts = {"core-1": host(containers=containers, name="core-1")}
        r = live.check_spire_bundle(facts, self.inputs, ["core-1"])
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-638"), r)
        self.assertIn("publishes it elsewhere", r.detail)

    def test_the_port_held_by_something_else_is_refused(self):
        ss = 'tcp LISTEN 0 4096 0.0.0.0:8444 0.0.0.0:* users:(("nginx",pid=9,fd=6))\n'
        r = live.check_spire_bundle({"core-1": host(ss=ss, name="core-1")}, self.inputs, ["core-1"])
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-638"), r)
        self.assertIn("held by something else", r.detail)

    def test_no_spire_federation_in_phase_13_is_not_applicable(self):
        r = live.check_spire_bundle({}, dict(self.inputs, enabled=False), ["core-1"])
        self.assertEqual(r.outcome, live.NA)

    def test_no_server_host_is_blocked(self):
        r = live.check_spire_bundle({}, dict(self.inputs, server_host=""), ["core-1"])
        self.assertEqual((r.outcome, r.code), (live.BLOCKED, "GB-130"))

    def test_no_probe_answer_is_a_failure_not_a_pass(self):
        r = live.check_spire_bundle({}, self.inputs, ["core-1"])
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-133"))


class PortInputs(unittest.TestCase):
    def test_env_then_group_vars_then_role_default(self):
        with tempfile.TemporaryDirectory() as t:
            gv = Path(t) / "ops/ansible/group_vars/xab_edge"
            gv.mkdir(parents=True)
            (gv / "ports.yml").write_text("peering_wg_listen_port: 51830\ngoat_zenoh_edge_listen_port: '{{ x }}'\n")
            rd = Path(t) / "ops/ansible/roles/goat-zenoh-edge/defaults"
            rd.mkdir(parents=True)
            (rd / "main.yml").write_text("goat_zenoh_edge_listen_port: 7448\n")
            got = live.resolve_port_inputs(t, "xab_edge", "xab_core", {"FED_WG_INTERFACE": "wg-fed3"})
        self.assertEqual(got["FED_WG_INTERFACE"][0], "wg-fed3")
        self.assertEqual(got["FED_WG_LISTEN_PORT"], ("51830", "group_vars/xab_edge: peering_wg_listen_port"))
        # A templated group value is not resolved here, and the role default
        # does not stand in for it.
        self.assertIsNone(got["FED_EDGE_LISTEN_PORT"][0])
        self.assertIn("templated", got["FED_EDGE_LISTEN_PORT"][1])
        self.assertIsNone(got["FED_REPUBLISHER_METRICS_PORT"][0])

    def test_a_templated_declaration_blocks_instead_of_falling_back(self):
        with tempfile.TemporaryDirectory() as t:
            for g, body in (("xab_edge", "peering_wg_listen_port: '{{ alloc_port }}'\n"),
                            ("peering_cores", "goat_fed_republisher_metrics_port: 9411\n"),
                            ("all", "goat_zenoh_edge_listen_port: 7450\n")):
                d = Path(t) / "ops/ansible/group_vars" / g
                d.mkdir(parents=True)
                (d / "vars.yml").write_text(body)
            rd = Path(t) / "ops/ansible/roles/goat-peering-wg/defaults"
            rd.mkdir(parents=True)
            (rd / "main.yml").write_text("peering_wg_listen_port: 51820\n")
            got = live.resolve_port_inputs(t, "xab_edge", "xab_core", {})
        self.assertIsNone(got["FED_WG_LISTEN_PORT"][0])
        self.assertIn("templated", got["FED_WG_LISTEN_PORT"][1])
        self.assertEqual(got["FED_REPUBLISHER_METRICS_PORT"], ("9411", "group_vars/peering_cores: goat_fed_republisher_metrics_port"))
        self.assertEqual(got["FED_EDGE_LISTEN_PORT"], ("7450", "group_vars/all: goat_zenoh_edge_listen_port"))

    def test_the_repository_roles_supply_port_defaults(self):
        got = live.resolve_port_inputs(REPO, "no_such_edge", "no_such_core", {})
        for n in ("FED_WG_INTERFACE", "FED_WG_LISTEN_PORT", "FED_EDGE_LISTEN_PORT", "FED_REPUBLISHER_METRICS_PORT"):
            self.assertIsNotNone(got[n][0], n)

    def test_missing_inputs_are_listed_with_where_to_declare(self):
        r = live.check_inputs([("FED_SIGNING_KEY", "goat_federation_signing_key")])
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-130"))
        self.assertIn("goat_federation_signing_key", r.fix)
        self.assertEqual(live.check_inputs([]).outcome, live.PASS)


class SlotAnchors(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        f = Path(self.t.name) / "ops/ansible/group_vars/zagros_hosts/zenoh-lazy-storage.yml"
        f.parent.mkdir(parents=True)
        f.write_text("zenoh_active_slot_anchors: []\n")

    def tearDown(self):
        self.t.cleanup()

    def runner(self, rc, out=b"", err=b""):
        calls = []

        def fake(argv, **kw):
            calls.append(argv)
            return rc, out, err
        return fake, calls

    def test_drift_is_a_failure_with_the_regenerate_command(self):
        fake, calls = self.runner(1, "zagros: live slots 462 · committed 461 · +1 / -0\n  + s-0462\n".encode(),
                                  b"DRIFT: the committed anchor list does not match the live registry.\n")
        r = live.check_slot_anchors(self.t.name, "zagros", {"db": "/srv/registry.db"}, fake)
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-134"))
        self.assertIn("462", r.detail)
        self.assertIn("--check", calls[0])
        self.assertIn("sync-slot-anchors.py --env zagros --db /srv/registry.db\n", r.fix)

    def test_in_sync_passes(self):
        fake, _ = self.runner(0, b"zagros: live slots 462 \xc2\xb7 committed 462\nin sync\n")
        self.assertEqual(live.check_slot_anchors(self.t.name, "zagros", {"db": "/x"}, fake).outcome, live.PASS)

    def test_unreadable_registry_is_not_a_drift_verdict(self):
        fake, _ = self.runner(2, b"", b"UNREADABLE: /x: unable to open database file\n")
        r = live.check_slot_anchors(self.t.name, "zagros", {"db": "/x"}, fake)
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-135"))

    def test_postgres_registry_flags(self):
        argv = live.slot_check_command(self.t.name, "zagros", {"store": "postgres", "pg_ssh": "mgmt-1",
                                                                "pg_container": "portal-db"})
        self.assertEqual(argv[argv.index("--registry-store") + 1], "postgres")
        self.assertEqual(argv[argv.index("--pg-ssh") + 1], "mgmt-1")
        self.assertNotIn("--db", argv)

    def test_postgres_registry_schema_flag(self):
        # A registry in goat_admin (admin_stores_shared_database, ADR 1296)
        # reaches sync-slot-anchors with its database and schema; one in its
        # own database gives no --pg-schema, the command as before.
        argv = live.slot_check_command(self.t.name, "zagros", {"store": "postgres", "pg_ssh": "mgmt-1",
                                                                "pg_db": "goat_admin", "pg_schema": "portal_registry"})
        self.assertEqual(argv[argv.index("--pg-db") + 1], "goat_admin")
        self.assertEqual(argv[argv.index("--pg-schema") + 1], "portal_registry")
        argv = live.slot_check_command(self.t.name, "zagros", {"store": "postgres", "pg_ssh": "mgmt-1",
                                                                "pg_db": "", "pg_schema": ""})
        self.assertNotIn("--pg-schema", argv)
        self.assertNotIn("--pg-db", argv)

    def test_no_lazy_storage_is_not_applicable(self):
        fake, calls = self.runner(0)
        r = live.check_slot_anchors(self.t.name, "other-net", {"db": "/x"}, fake)
        self.assertEqual(r.outcome, live.NA)
        self.assertEqual(calls, [])

    def test_no_registry_named_is_blocked(self):
        fake, calls = self.runner(0)
        r = live.check_slot_anchors(self.t.name, "zagros", {}, fake)
        self.assertEqual((r.outcome, r.code), (live.BLOCKED, "GB-130"))
        self.assertEqual(calls, [])


def fake_runtime(cases):
    """call(tool, args) from {(tool, request): (ok, payload)}."""
    def call(tool, args):
        req = "ps" if args[0] == "ps" else ("exec" if args[0] == "exec" else f"inspect:{args[-1]}")
        return cases.get((tool, req), (False, f"{tool}: no reply for {req}"))
    return call


class CoreRouter(unittest.TestCase):
    def test_the_shared_discovery_cases_hold(self):
        # The same file crates/goat-federation/src/derive.rs reads.
        rows = (HERE / "fixtures/router-discovery.tsv").read_text().splitlines()
        cases, unesc = [], lambda s: s.replace("\\t", "\t").replace("\\n", "\n").replace("\\\\", "\\")
        for line in rows:
            if not line or line.startswith("#"):
                continue
            f = line.split("\t")
            if f[0] == "case":
                cases.append({"name": f[1], "sel": "" if f[2] == "-" else f[2], "tools": f[3].split(","),
                              "expect": f[4], "id": f[5] if len(f) > 5 else "", "replies": {}})
            else:
                cases[-1]["replies"][(f[1], f[2])] = (f[3] == "ok", unesc(f[4] if len(f) > 4 else ""))
        self.assertGreaterEqual(len(cases), 10)
        for c in cases:
            with self.subTest(c["name"]):
                verdict, what, _ = live.select_router(c["sel"], c["tools"], fake_runtime(c["replies"]))
                self.assertEqual(verdict, c["expect"], what)
                if verdict == "ok":
                    self.assertEqual(what, c["id"])

    def test_missing_router_names_the_fix(self):
        call = fake_runtime({("docker", "ps"): (True, "e1\tgoat-zenoh-edge-xab\t\n")})
        r = live.check_core_router("ssh://goat@192.0.2.20", "", call)
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-138"))
        self.assertIn("FED_ROUTER_DOCKER_HOST", r.fix)
        self.assertIn("DOCKER_HOST=ssh://goat@192.0.2.20", r.detail)

    def test_an_underived_router_host_names_where_it_was_looked_for(self):
        call = fake_runtime({("docker", "ps"): (True, "e1\tgoat-zenoh-edge-xab\t\n")})
        old = os.environ.get("FED_ROUTER_DOCKER_HOST_SOURCES")
        os.environ["FED_ROUTER_DOCKER_HOST_SOURCES"] = "peerings[].hosts.core in goatbuilder.yaml; [xab_core]"
        try:
            r = live.check_core_router("", "", call)
        finally:
            if old is None:
                os.environ.pop("FED_ROUTER_DOCKER_HOST_SOURCES", None)
            else:
                os.environ["FED_ROUTER_DOCKER_HOST_SOURCES"] = old
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-138"))
        self.assertIn("was not derived: goatbuilder looked in peerings[].hosts.core", r.fix)
        # With a daemon given, the hint is not added: the router is simply not there.
        os.environ["FED_ROUTER_DOCKER_HOST_SOURCES"] = "x"
        try:
            r = live.check_core_router("ssh://goat@192.0.2.20", "", call)
        finally:
            os.environ.pop("FED_ROUTER_DOCKER_HOST_SOURCES", None)
        self.assertNotIn("was not derived", r.fix)

    def test_several_routers_name_the_selector(self):
        call = fake_runtime({("docker", "ps"): (True, "a\tone-zenoh-router\t\nb\ttwo-zenoh-router\t\n"),
                             ("docker", "inspect:a"): (True, "A\ttrue\timg"),
                             ("docker", "inspect:b"): (True, "B\ttrue\timg")})
        r = live.check_core_router("ssh://goat@192.0.2.20", "", call)
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-139"))

    def test_an_explicit_daemon_is_docker_only(self):
        self.assertEqual(live.router_tools("ssh://goat@192.0.2.20"), ["docker"])
        self.assertEqual(live.router_tools(""), ["docker", "podman"])

    def test_the_daemon_is_the_one_phase_3_reads(self):
        # As derive.rs: an ambient DOCKER_HOST selects Docker on that daemon too.
        self.assertEqual(live.effective_docker_host("", {"DOCKER_HOST": "ssh://goat@192.0.2.21"}), "ssh://goat@192.0.2.21")
        self.assertEqual(live.effective_docker_host("ssh://goat@192.0.2.20", {"DOCKER_HOST": "x"}), "ssh://goat@192.0.2.20")
        self.assertEqual(live.effective_docker_host("", {}), "")

    def test_a_name_with_a_trailing_newline_is_not_a_name(self):
        self.assertFalse(live.container_name("core\n"))
        self.assertTrue(live.container_name("zagros-zenoh-router"))


ADMITS_XAB = ' access_control: { subjects: [ { id: "sovereign-xab", cert_common_names: ["fed.xab.zagros.01"] } ] },'
CORE_WIDE = ('{' + ADMITS_XAB +
             ' plugins: { storage_manager: { storages: { landing: { key_expr: "from/**", volume: "memory" } } } } }')
CORE_SCOPED = ('{' + ADMITS_XAB + ' plugins: { storage_manager: { storages: { landing: { key_expr: "from/**" },'
               ' xab: { key_expr: "from/xab/**" } } } } }')
CORE_NOT_ADMITTED = '{ plugins: { storage_manager: { storages: { landing: { key_expr: "from/**" } } } } }'


class IngressStores(unittest.TestCase):
    def check(self, config, ok=True, receives=True, router=("docker", "full-a")):
        call = fake_runtime({("docker", "exec"): (ok, config)})
        return live.check_ingress_stores(REPO, receives, ["from/xab/**"], "test", router, call,
                                         "/etc/zenoh/config.json5", "xab")

    def test_a_store_wider_than_the_grant_is_refused(self):
        # The 9 Nov run: a core store on from/** while the edge grants from/xab/**.
        r = self.check(CORE_WIDE)
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-136"))
        self.assertIn("from/xab/**", r.detail)
        self.assertIn("the wider from/**", r.detail)

    def test_a_peering_not_yet_admitted_is_not_expected_to_have_its_store(self):
        # A new peering on a role-deployed core: the role renders the store
        # only once the peering is declared and admitted, at phase 10.
        r = self.check(CORE_NOT_ADMITTED)
        self.assertEqual(r.outcome, live.NA, r)
        self.assertIn("not yet expected", r.detail)
        self.assertIn("phase 10", r.detail)

    def test_an_admitted_peering_through_apply_fragment_is_checked(self):
        frag = CORE_WIDE.replace('"sovereign-xab"', '"fed-xab"')
        self.assertEqual(self.check(frag).code, "GB-136")
        self.assertFalse(live.admitted(CORE_WIDE.replace('"sovereign-xab"', '"sovereign-xabc"'), "xab"))

    def test_a_matching_scoped_store_passes_beside_history(self):
        self.assertEqual(self.check(CORE_SCOPED).outcome, live.PASS)

    def test_an_unreadable_config_is_skipped_not_passed(self):
        r = self.check("permission denied", ok=False)
        self.assertEqual((r.outcome, r.code), (live.SKIP, "GB-137"))
        self.assertNotIn("permission denied", r.detail)

    def test_no_router_blocks(self):
        self.assertEqual(self.check(CORE_WIDE, router=None).outcome, live.BLOCKED)

    def test_send_only_is_not_applicable(self):
        self.assertEqual(self.check(CORE_WIDE, receives=False).outcome, live.NA)

    def test_required_scopes_come_from_rendered_vars_else_the_spec_rule(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(live.required_ingress_scopes(t, "xab_edge", "xab", t)[0], ["from/xab/**"])
            f = Path(t) / "applied/ops/ansible/group_vars/xab_edge/federation-xab.yml"
            f.parent.mkdir(parents=True)
            f.write_text('goat_zenoh_edge_ingress_key_exprs:\n  - "from/xab/weather/**"\n')
            self.assertEqual(live.required_ingress_scopes(t, "xab_edge", "xab", t)[0], ["from/xab/weather/**"])


def openssl(*args, input_bytes=None):
    return subprocess.run(["openssl", *args], capture_output=True, input=input_bytes, check=True).stdout


@unittest.skipUnless(subprocess.run(["which", "openssl"], capture_output=True).returncode == 0, "no openssl")
class SigningCA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.TemporaryDirectory()
        d = Path(cls.t.name)
        cls.key, cls.cert, cls.other = d / "ca-key.pem", d / "ca.pem", d / "other-key.pem"
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-keyout", str(cls.key), "-out", str(cls.cert), "-days", "2", "-subj", "/CN=zagros test CA",
                "-addext", "basicConstraints=critical,CA:TRUE")
        openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(cls.other))
        cls.leaf = d / "leaf.pem"
        openssl("req", "-x509", "-key", str(cls.other), "-out", str(cls.leaf), "-days", "2", "-subj", "/CN=leaf",
                "-addext", "basicConstraints=critical,CA:FALSE")

    @classmethod
    def tearDownClass(cls):
        cls.t.cleanup()

    def test_matching_plaintext_key_passes(self):
        self.assertEqual(live.check_signing_ca(str(self.cert), str(self.key), "", "").outcome, live.PASS)

    def test_missing_key_is_refused(self):
        r = live.check_signing_ca(str(self.cert), "/nonexistent/ca-key.pem", "", "")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-141"))

    def test_mismatched_key_is_refused(self):
        r = live.check_signing_ca(str(self.cert), str(self.other), "", "")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-141"))
        self.assertIn("does not match", r.detail)

    def test_a_leaf_is_not_a_ca(self):
        r = live.check_signing_ca(str(self.leaf), str(self.other), "", "")
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-140"))

    def test_no_ca_named_is_blocked(self):
        self.assertEqual(live.check_signing_ca("", "", "", "").outcome, live.BLOCKED)
        self.assertEqual(live.check_signing_ca(str(self.cert), "", "", "").outcome, live.BLOCKED)

    def test_age_key_is_decrypted_in_memory_and_compared(self):
        # A fake `age` hands back the plaintext key; nothing is written.
        real = live.run

        def runner(argv, **kw):
            if argv[0] == "age":
                return 0, self.key.read_bytes(), b""
            return real(argv, **kw)
        with tempfile.NamedTemporaryFile() as enc, tempfile.NamedTemporaryFile() as ident:
            r = live.check_signing_ca(str(self.cert), "", enc.name, ident.name, runner, from_age="1")
            self.assertEqual(r.outcome, live.PASS, r)
            r = live.check_signing_ca(str(self.cert), "", enc.name, "/nonexistent/keys.txt", runner, from_age="1")
            self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-141"))

        def failing(argv, **kw):
            return (1, b"", b"no identity matched") if argv[0] == "age" else real(argv, **kw)
        with tempfile.NamedTemporaryFile() as enc, tempfile.NamedTemporaryFile() as ident:
            r = live.check_signing_ca(str(self.cert), "", enc.name, ident.name, failing, from_age="1")
            self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-141"))

    def test_an_age_encrypted_key_named_as_a_plain_key_says_where_to_name_it(self):
        # C4 round 3 stop S2: FED_CA_KEY pointed at ca.key.age was read as a
        # plain key ("not a private key openssl can read"). Named that way it
        # is refused with the place an age-encrypted key is named instead, by
        # its name or its header, and never decrypted.
        real = live.run
        asked = []

        def runner(argv, **kw):
            if argv[0] == "age":
                asked.append(argv)
            return real(argv, **kw)
        with tempfile.TemporaryDirectory() as t:
            by_name = Path(t) / "ca.key.age"
            by_name.write_bytes(b"age-encryption.org/v1\n-> X25519 x\n")
            armored = Path(t) / "ca-key"
            armored.write_bytes(b"-----BEGIN AGE ENCRYPTED FILE-----\nYWdl\n-----END AGE ENCRYPTED FILE-----\n")
            for key in (by_name, armored):
                for from_age in ("", "1"):
                    r = live.check_signing_ca(str(self.cert), str(key), "", "", runner, from_age=from_age)
                    self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-141"), r)
                    self.assertIn("encrypted with age", r.detail)
                    self.assertNotIn("openssl can read", r.detail)
                    self.assertIn("FED_CA_KEY_AGE", r.fix)
                    self.assertIn("secrets.federation.ca_key", r.fix)
                    self.assertIn("goat_federation_ca_key_from_age: true", r.fix)
        self.assertEqual(asked, [])
        # A plain PEM key is still read as one.
        self.assertEqual(live.check_signing_ca(str(self.cert), str(self.key), "", "").outcome, live.PASS)

    def test_age_key_without_the_opt_in_is_not_opened(self):
        # Phase 8 opens the age-encrypted key only with the opt-in; without
        # it, plan names the opt-in and never decrypts.
        real = live.run
        asked = []

        def runner(argv, **kw):
            if argv[0] == "age":
                asked.append(argv)
                return 0, self.key.read_bytes(), b""
            return real(argv, **kw)
        with tempfile.NamedTemporaryFile() as enc, tempfile.NamedTemporaryFile() as ident:
            for not_in in ("", "0", "true"):
                r = live.check_signing_ca(str(self.cert), "", enc.name, ident.name, runner, from_age=not_in)
                self.assertEqual((r.outcome, r.code), (live.BLOCKED, "GB-130"), not_in)
                self.assertIn(enc.name, r.detail)
                self.assertIn("goat_federation_ca_key_from_age: true", r.fix)
                self.assertIn("FED_CA_KEY_FROM_AGE=1", r.fix)
            # The default is phase 8's: not opted in.
            r = live.check_signing_ca(str(self.cert), "", enc.name, ident.name, runner)
            self.assertEqual((r.outcome, r.code), (live.BLOCKED, "GB-130"))
        self.assertEqual(asked, [])
        # A key file still wins, with or without the opt-in.
        r = live.check_signing_ca(str(self.cert), str(self.key), "/nonexistent/ca.key.age", "", runner)
        self.assertEqual(r.outcome, live.PASS, r)


class LoadedByPath(unittest.TestCase):
    """join-node's clock check (ops/scripts/join-node-clock-check.py) loads
    preflight_live.py by path, from a checkout that may carry only that file,
    with another working directory and sys.path. It must load there, and
    check_signing_ca must read phase 8's rule from preflight_live.py's own
    directory."""

    def load(self, folder):
        cwd = os.getcwd()
        saved_path = list(sys.path)
        try:
            os.chdir(tempfile.gettempdir())
            sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE]
            sys.modules.pop("ca_key_source", None)
            spec = importlib.util.spec_from_file_location("preflight_live_by_path", folder / "preflight_live.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            return mod
        finally:
            os.chdir(cwd)
            sys.path[:] = saved_path
            sys.modules.pop("preflight_live_by_path", None)

    def test_preflight_live_alone_loads_for_the_clock_check(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "preflight_live.py").write_text((HERE / "preflight_live.py").read_text())
            mod = self.load(d)
            self.assertTrue(callable(mod.check_signing_ca))
            self.assertNotIn(str(d), sys.path)

    @unittest.skipUnless(subprocess.run(["which", "openssl"], capture_output=True).returncode == 0, "no openssl")
    def test_check_signing_ca_reads_the_rule_beside_it(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            for f in ("preflight_live.py", "ca_key_source.py"):
                (d / f).write_text((HERE / f).read_text())
            mod = self.load(d)
            key, cert = d / "ca-key.pem", d / "ca.pem"
            openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(key), "-out", str(cert), "-days", "2", "-subj", "/CN=zagros test CA",
                    "-addext", "basicConstraints=critical,CA:TRUE")
            with tempfile.NamedTemporaryFile() as enc:
                r = mod.check_signing_ca(str(cert), "", enc.name, "", from_age="")
                self.assertEqual((r.outcome, r.code), (mod.BLOCKED, "GB-130"), r)
                self.assertIn("FED_CA_KEY_FROM_AGE=1", r.fix)


class CaKeyInput(unittest.TestCase):
    """preflight.py's inputs row reads the same rule as check_signing_ca and
    phase 8: an age-encrypted key without the opt-in is a missing key."""

    def test_the_inputs_row(self):
        pf = load_preflight()
        self.assertIsNone(pf.ca_key_missing({"FED_CA_KEY": "/k.pem"}, "zagros_edge"))
        self.assertIsNone(pf.ca_key_missing({"FED_CA_KEY_AGE": "/k.age", "FED_CA_KEY_FROM_AGE": "1"}, "zagros_edge"))
        name, where = pf.ca_key_missing({"FED_CA_KEY_AGE": "/k.age"}, "zagros_edge")
        self.assertIn("FED_CA_KEY_FROM_AGE", name)
        self.assertIn("/k.age", where)
        self.assertIn("goat_federation_ca_key_from_age: true", where)
        self.assertIn("group_vars/zagros_edge/", where)
        name, where = pf.ca_key_missing({}, "zagros_edge")
        self.assertEqual(name, "FED_CA_KEY or FED_CA_KEY_AGE")


def chrony(refid="C0000201", name="192.0.2.123", stratum=3, offset="0.001234567", leap="Normal"):
    return (f"{refid},{name},{stratum},1794571200.123456789,{offset},-0.000020000,0.000300000,"
            f"-3.141,0.002,0.050,0.012345678,0.000456789,64.5,{leap}\n")


TIMEDATECTL_YES = "NTPSynchronized=yes\nTimeUSec=Fri 2026-11-13 12:00:00.123456 UTC\n"
TIMEDATECTL_NO = "NTPSynchronized=no\nTimeUSec=Fri 2026-11-13 12:00:00.123456 UTC\n"


class Clock(unittest.TestCase):
    """Each host's clock against UTC, as its own time service reports it
    (ADR 1232): chrony first, systemd's flag when chrony does not answer."""

    def check(self, hosts, budget=250, groups=None):
        if groups is None:
            groups = [(side, f"xab_{side}", [h for h in hosts if h.startswith(side)]) for side in ("edge", "core")]
            groups = [g for g in groups if g[2]]
        facts = {h: dict(f, host=h) for h, f in hosts.items() if f is not None}
        return live.check_clock(facts, groups, budget)

    def test_chrony_csv_is_parsed(self):
        c = live.parse_chrony_tracking(chrony(offset="-0.004500000"))
        self.assertEqual((c["reference_id"], c["reference"], c["stratum"], c["leap"]),
                         ("C0000201", "192.0.2.123", 3, "Normal"))
        self.assertAlmostEqual(c["offset_s"], -0.0045)
        self.assertIsNone(live.parse_chrony_tracking("506 Cannot talk to daemon\n"))
        self.assertIsNone(live.parse_chrony_tracking(""))
        self.assertIsNone(live.parse_chrony_tracking(chrony(stratum="x")))

    def test_synchronized_within_the_budget_passes_and_prints_the_offset(self):
        r = self.check({"edge-1": host(), "core-1": host(name="core-1", chrony=chrony(offset="-0.020000000"))})
        self.assertEqual(r.outcome, live.PASS, r)
        self.assertIn("edge-1 offset 1.2 ms", r.detail)
        self.assertIn("core-1 offset 20.0 ms", r.detail)
        self.assertIn("budget 250 ms", r.detail)
        self.assertEqual(r.facts["hosts"]["core-1"]["side"], "core")
        self.assertTrue(r.facts["hosts"]["edge-1"]["grounded"])

    def test_synchronized_over_the_budget_fails_naming_host_offset_budget_and_limit(self):
        r = self.check({"edge-1": host(chrony=chrony(offset="0.312300000")), "core-1": host(name="core-1")})
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-268"), r)
        self.assertIn("edge-1: offset 312.3 ms", r.detail)
        self.assertIn("250 ms budget", r.detail)
        self.assertIn("router limit 500 ms", r.detail)
        self.assertNotIn("core-1", r.detail)
        self.assertIn("Repair time synchronization on edge-1", r.fix)

    def test_a_slow_clock_counts_as_much_as_a_fast_one(self):
        r = self.check({"edge-1": host(chrony=chrony(offset="-0.260000000"))})
        self.assertEqual(r.outcome, live.FAIL, r)
        self.assertIn("260.0 ms", r.detail)

    def test_an_unsynchronized_chrony_fails(self):
        r = self.check({"edge-1": host(chrony=chrony(refid="00000000", name="", stratum=0, offset="0.000000000",
                                                     leap="Not synchronised"))})
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-268"), r)
        self.assertIn("edge-1: not synchronized", r.detail)
        self.assertIn("budget 250 ms, router limit 500 ms", r.detail)
        self.assertFalse(r.facts["hosts"]["edge-1"]["grounded"])

    def test_a_clock_following_only_its_own_local_reference_is_not_synchronized(self):
        # `local stratum 10` with no server: chrony reports Normal against itself.
        r = self.check({"edge-1": host(chrony=chrony(refid="7F7F0101", name="", stratum=10, offset="0.000000000"))})
        self.assertEqual(r.outcome, live.FAIL, r)
        self.assertIn("not synchronized", r.detail)
        self.assertIn("local clock", r.detail)

    def test_timedatectl_is_the_fallback_when_chrony_does_not_answer(self):
        r = self.check({"edge-1": host(chrony="", chrony_ok=False, timedatectl=TIMEDATECTL_YES, timedatectl_ok=True)})
        self.assertEqual(r.outcome, live.PASS, r)
        self.assertIn("edge-1 synchronized (timedatectl; it reports no offset)", r.detail)
        self.assertEqual(r.facts["hosts"]["edge-1"]["method"], "timedatectl")
        self.assertIsNone(r.facts["hosts"]["edge-1"]["offset_ms"])
        r = self.check({"edge-1": host(chrony="", chrony_ok=False, timedatectl=TIMEDATECTL_NO, timedatectl_ok=True)})
        self.assertEqual((r.outcome, r.code), (live.FAIL, "GB-268"), r)
        self.assertIn("not synchronized", r.detail)
        # chronyc answered with something that is not its report: the fallback is read.
        r = self.check({"edge-1": host(chrony="garbage\n", timedatectl=TIMEDATECTL_YES, timedatectl_ok=True)})
        self.assertEqual(r.facts["hosts"]["edge-1"]["method"], "timedatectl")

    def test_an_unreadable_clock_is_skipped_never_passed(self):
        r = self.check({"edge-1": host(chrony="", chrony_ok=False), "core-1": host(name="core-1")})
        self.assertEqual((r.outcome, r.code), (live.SKIP, "GB-268"), r)
        self.assertIn("edge-1: no time service answered (tried chronyc -c tracking and timedatectl show", r.detail)
        self.assertIn("core-1 offset 1.2 ms", r.detail)
        r = self.check({"edge-1": None})
        self.assertEqual(r.outcome, live.SKIP, r)
        self.assertIn("edge-1: no probe answer", r.detail)

    def test_a_failure_wins_over_an_unread_host(self):
        r = self.check({"edge-1": host(chrony="", chrony_ok=False),
                        "core-1": host(name="core-1", chrony=chrony(offset="0.900000000"))})
        self.assertEqual(r.outcome, live.FAIL, r)
        self.assertIn("not read: edge-1", r.detail)

    def test_groups_with_no_host(self):
        r = self.check({}, groups=[("edge", "xab_edge", []), ("core", "xab_core", [])])
        self.assertEqual((r.outcome, r.code), (live.BLOCKED, "GB-130"), r)
        r = self.check({"edge-1": host()}, groups=[("edge", "xab_edge", ["edge-1"]), ("core", "xab_core", [])])
        self.assertEqual(r.outcome, live.SKIP, r)
        self.assertIn("[xab_core] lists no host", r.detail)

    def test_the_budget_input(self):
        self.assertEqual(live.clock_budget({}), (250, None))
        self.assertEqual(live.clock_budget({"FED_CLOCK_BUDGET_MS": "100"}), (100, None))
        self.assertEqual(live.clock_budget({"FED_CLOCK_BUDGET_MS": "500"}), (500, None))
        for bad in ("0", "501", "abc", "-5", "1.5"):
            with self.subTest(bad):
                v, why = live.clock_budget({"FED_CLOCK_BUDGET_MS": bad})
                self.assertIsNone(v)
                self.assertIn("500", why)
        r = self.check({"edge-1": host(chrony=chrony(offset="0.120000000"))}, budget=100)
        self.assertEqual(r.outcome, live.FAIL, r)
        self.assertIn("over the 100 ms budget", r.detail)


class WholeRun(unittest.TestCase):
    """preflight.py end to end against a fixture repository and fakes."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        root = Path(self.t.name)
        self.repo, self.work, self.profile = root / "repo", root / "work", root / "profile"
        ctx = self.profile / "contexts/default"
        ctx.mkdir(parents=True)
        (ctx / "federation.toml").write_text('sovereign_id = "xaa"\n[data]\nrelease = ["release/weather/**"]\n'
                                             'accept_hz = 10\n')
        (ctx / "mtls.cert.pem").write_text("-----BEGIN CERTIFICATE-----\nx\n")
        (ctx / "ca-roots.pem").write_text("x")
        inv = self.repo / "ops/ansible/inventory"
        inv.mkdir(parents=True)
        (inv / "peering-edges.ini").write_text("[xab_edge]\nedge-1\n[xab_core]\ncore-1\n"
                                               "[peering_edges:children]\nxab_edge\n"
                                               "[peering_cores:children]\nxab_core\n")
        (self.repo / "ops/goatbuilder").mkdir(parents=True)
        (self.repo / "ops/goatbuilder/goatbuilder.yaml").write_text("peerings:\n  - with: xab\n    environment: zagros\n")
        for role, var, val in (("goat-peering-wg", "peering_wg_listen_port", 51820),
                               ("goat-peering-wg", "peering_wg_interface", "wg-fed0"),
                               ("goat-zenoh-edge", "goat_zenoh_edge_listen_port", 7448),
                               ("goat-fed-republisher", "goat_fed_republisher_metrics_port", 9310)):
            d = self.repo / "ops/ansible/roles" / role / "defaults"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "main.yml", "a") as f:
                f.write(f"{var}: {val}\n")
        filt = self.repo / "ops/ansible/filter_plugins"
        filt.mkdir(parents=True)
        (filt / "zenoh_ingress.py").symlink_to(REPO / "ops/ansible/filter_plugins/zenoh_ingress.py")
        (self.repo / "ops/goatbuilder/endstate").mkdir(parents=True)
        (self.repo / "ops/goatbuilder/endstate/edges.py").symlink_to(REPO / "ops/goatbuilder/endstate/edges.py")
        key = root / "signing.key"
        key.write_text("0" * 64)
        stubs = root / "bin"
        stubs.mkdir()
        (stubs / "ansible-playbook").write_text("#!/bin/sh\necho 'ansible-playbook [core 2.20.11]'\n")
        (stubs / "ansible-playbook").chmod(0o755)
        self.env = {"PATH": f"{stubs}{os.pathsep}{os.environ.get('PATH', '')}", "HOME": str(root), "FED_SIGNING_KEY": str(key),
                    "FED_NO_DIRECTORY": "1", "FED_SKIP_LOCAL_DOCKER_CHECK": "1", "FED_CA_CERT": "",
                    "FED_ROUTER_DOCKER_HOST": "ssh://goat@192.0.2.20"}

    def tearDown(self):
        self.t.cleanup()

    def run_main(self, probe_hosts, extra_env=None, args=(), core_config=CORE_SCOPED):
        pf = load_preflight()

        def probe(argv, cwd, env):
            out = Path(argv[argv.index("-e") + 1].split("=", 1)[1])
            for name, facts in probe_hosts.items():
                (out / f"{name}.json").write_text(json.dumps(dict(facts, host=name)))
            return 0, b"", b""
        pf.PROBE = probe
        runtime = fake_runtime({("docker", "ps"): (True, "a1\tzagros-zenoh-router\t\n"),
                                ("docker", "inspect:a1"): (True, "full-a\ttrue\timg"),
                                ("docker", "exec"): (True, core_config)})
        out = io.StringIO()
        env = dict(self.env, **(extra_env or {}))
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(pf.live, "docker_caller", lambda h: runtime), \
                contextlib.redirect_stdout(out):
            rc = pf.main(["xab", "--work", str(self.work), "--profile-dir", str(self.profile),
                          "--repo", str(self.repo), *args])
        result = json.loads((self.work / "preflight/result.json").read_text())
        return rc, out.getvalue(), {r["check"]: r for r in result["results"]}

    def test_the_netbird_collision_stops_phase_one(self):
        rc, out, by = self.run_main({"edge-1": host(ss=NETBIRD_WG, wg="wt0\t51820\n"), "core-1": host(name="core-1")})
        self.assertEqual(rc, 1, out)
        self.assertEqual(by["edge-ports"]["outcome"], "FAIL")
        self.assertEqual(by["edge-ports"]["code"], "GB-131")
        self.assertEqual(by["core-ports"]["outcome"], "PASS")
        self.assertEqual(by["core-router"]["outcome"], "PASS")
        self.assertEqual(by["ingress-stores"]["outcome"], "PASS")
        self.assertIn("NOT READY", out)

    def test_a_spire_server_with_no_bundle_endpoint_stops_phase_one(self):
        # C4 round 3, stop S8: phase 13 would wire a forward to nothing, and phase 14's
        # spire/refresh would fail on both sides.
        write_spire_peering(self.repo)
        rc, out, by = self.run_main({"edge-1": host(),
                                     "core-1": host(ss=SPIRE_ADMIN_SS, containers=SPIRE_ADMIN_ONLY, name="core-1")})
        self.assertEqual(rc, 1, out)
        self.assertEqual((by["spire-bundle"]["outcome"], by["spire-bundle"]["code"]), ("FAIL", "GB-638"), out)
        self.assertIn("goatbuilder standup zagros --site zagros --from 9 --to 9", out)
        self.assertIn("NOT READY", out)

    def test_a_published_bundle_endpoint_passes_phase_one(self):
        write_spire_peering(self.repo)
        rc, out, by = self.run_main({"edge-1": host(),
                                     "core-1": host(ss=SPIRE_PUBLISHED_SS, containers=SPIRE_PUBLISHED, name="core-1")})
        self.assertEqual(by["spire-bundle"]["outcome"], "PASS", out)

    def test_no_spire_federation_is_not_applicable(self):
        rc, out, by = self.run_main({"edge-1": host(), "core-1": host(name="core-1")})
        self.assertEqual(by["spire-bundle"]["outcome"], "NOT APPLICABLE", out)

    def test_missing_ca_is_listed_once_and_blocks_its_check(self):
        rc, out, by = self.run_main({"edge-1": host(), "core-1": host(name="core-1")})
        self.assertEqual(by["inputs"]["outcome"], "FAIL")
        self.assertIn("FED_CA_CERT", by["inputs"]["detail"])
        self.assertEqual(by["signing-ca"]["outcome"], "BLOCKED")
        self.assertEqual(rc, 1)

    def test_a_wide_store_stops_phase_one(self):
        rc, out, by = self.run_main({"edge-1": host(), "core-1": host(name="core-1")}, core_config=CORE_WIDE)
        self.assertEqual(by["ingress-stores"]["code"], "GB-136")

    def test_no_live_reports_skips_not_passes(self):
        rc, out, by = self.run_main({}, {"FED_PREFLIGHT_NO_LIVE": "1"})
        for cid in ("edge-ports", "core-ports", "clock", "core-router", "ingress-stores"):
            self.assertEqual(by[cid]["outcome"], "SKIP", cid)
        self.assertIn("FED_PREFLIGHT_NO_LIVE=1", by["clock"]["detail"])

    def test_only_slot_anchors_runs_just_that_check(self):
        f = self.repo / "ops/ansible/group_vars/zagros_hosts/zenoh-lazy-storage.yml"
        f.parent.mkdir(parents=True)
        f.write_text("zenoh_active_slot_anchors: []\n")
        calls = []

        def runner(argv, **kw):
            calls.append(argv)
            return 1, b"zagros: live slots 462 \xc2\xb7 committed 461\n", b"DRIFT\n"
        with mock.patch.object(live, "run", runner):
            rc, out, by = self.run_main({}, {"FED_SLOT_DB": "/srv/registry.db"}, ["--only", "slot-anchors"])
        self.assertEqual(list(by), ["slot-anchors"])
        self.assertEqual((rc, by["slot-anchors"]["code"]), (1, "GB-134"))
        self.assertIn("--env", calls[0])
        self.assertEqual(calls[0][calls[0].index("--env") + 1], "zagros")

    def test_an_unusable_port_value_blocks_and_never_passes(self):
        for bad in ("70000", "51820x"):
            with self.subTest(bad):
                rc, out, by = self.run_main({"edge-1": host(), "core-1": host(name="core-1")},
                                            {"FED_WG_LISTEN_PORT": bad}, ["--only", "edge-ports"])
                self.assertEqual(by["edge-ports"]["outcome"], "BLOCKED", out)
                self.assertEqual(rc, 1)

    def test_the_restart_recheck_writes_its_own_result(self):
        rc, out, _ = self.run_main({}, {"FED_PREFLIGHT_NO_LIVE": "1"})
        full = (self.work / "preflight/result.json").read_text()
        pf = load_preflight()
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()):
            pf.main(["xab", "--work", str(self.work), "--profile-dir", str(self.profile), "--repo", str(self.repo),
                     "--only", "slot-anchors", "--result", str(self.work / "preflight/slot-recheck.json")])
        self.assertEqual((self.work / "preflight/result.json").read_text(), full)
        recheck = json.loads((self.work / "preflight/slot-recheck.json").read_text())
        self.assertEqual([r["check"] for r in recheck["results"]], ["slot-anchors"])

    def test_strict_refuses_on_a_skip(self):
        self.env.update({"FED_CA_CERT": "/x", "FED_CA_KEY": "/y"})
        rc, out, by = self.run_main({}, {"FED_PREFLIGHT_NO_LIVE": "1", "FED_PREFLIGHT_STRICT": "1"},
                                    ["--only", "core-router"])
        self.assertEqual(by["core-router"]["outcome"], "SKIP")
        self.assertEqual(rc, 1)
        rc, out, _ = self.run_main({}, {"FED_PREFLIGHT_NO_LIVE": "1"}, ["--only", "core-router"])
        self.assertEqual(rc, 0)
        self.assertIn("SKIPPED and not verified", out)


class Sides(unittest.TestCase):
    """Phase 1 by side (docs/design/federation-two-drivers.md, gate row B10): the
    edge driver reaches the edge and not the core, and holds no CA key; the
    controller reaches the core and not the edge. Each runs the checks of its
    side, and asks only for the inputs those checks need."""

    setUp = WholeRun.setUp
    tearDown = WholeRun.tearDown

    def run_side(self, side, probe_hosts, extra_env=None):
        seen = {"limits": [], "docker": 0}
        pf = load_preflight()

        def probe(argv, cwd, env):
            seen["limits"].append(argv[argv.index("--limit") + 1] if "--limit" in argv else "")
            out = Path(argv[argv.index("-e") + 1].split("=", 1)[1])
            for name, facts in probe_hosts.items():
                (out / f"{name}.json").write_text(json.dumps(dict(facts, host=name)))
            return 0, b"", b""
        pf.PROBE = probe
        runtime = fake_runtime({("docker", "ps"): (True, "a1\tzagros-zenoh-router\t\n"),
                                ("docker", "inspect:a1"): (True, "full-a\ttrue\timg"),
                                ("docker", "exec"): (True, CORE_SCOPED)})

        def caller(h):
            seen["docker"] += 1
            return runtime
        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(self.env, **(extra_env or {})), clear=True), \
                mock.patch.object(pf.live, "docker_caller", caller), \
                contextlib.redirect_stdout(out):
            rc = pf.main(["xab", "--work", str(self.work), "--profile-dir", str(self.profile),
                          "--repo", str(self.repo), "--side", side])
        result = json.loads((self.work / "preflight/result.json").read_text())
        live_ids = [r["check"] for r in result["results"] if r["check"] in live.SIDES]
        return rc, out.getvalue(), live_ids, {r["check"]: r for r in result["results"]}, seen, result

    def test_the_edge_side_checks_the_edge_and_asks_nothing_of_the_core(self):
        # No CA, no core certificate names, no signing key: the edge driver holds none of them.
        env = {"FED_CA_CERT": "", "FED_SIGNING_KEY": "", "FED_CORE_SAN": "", "FED_ROUTER_DOCKER_HOST": ""}
        rc, out, ids, by, seen, result = self.run_side("edge", {"edge-1": host()}, env)
        self.assertEqual(ids, ["inputs", "edge-ports", "clock"], out)
        self.assertEqual(by["inputs"]["outcome"], "PASS", out)
        self.assertEqual(by["edge-ports"]["outcome"], "PASS", out)
        self.assertEqual(by["clock"]["outcome"], "PASS", out)
        self.assertEqual(set(by["clock"]["facts"]["hosts"]), {"edge-1"}, "the edge side reads only the edge's clock")
        self.assertEqual(seen["limits"], ["xab_edge"], "the probe reaches only the edge")
        self.assertEqual(seen["docker"], 0, "nothing asks the core's container runtime")
        self.assertEqual(result["side"], "edge")
        static = {r["check"] for r in result["results"]} - set(live.SIDES)
        self.assertEqual(static & {"profile certificate", "CA root bundle", "signing key", "peering directory",
                                   "republisher inventory", "core certificate SANs (phase 8)"}, set(), out)
        self.assertTrue({"working directory", "edge inventory"} <= static, static)
        self.assertNotIn("declaration", static, "only the core side's checks read the declaration")
        self.assertEqual(rc, 0, out)

    def test_the_edge_side_needs_no_declaration(self):
        # The operator's federation.toml is the controller's: the edge's checks read none of it, and
        # phase 1's hand-off carries nothing to the edge driver (docs/design/federation-two-drivers.md).
        (self.profile / "contexts/default/federation.toml").unlink()
        env = {"FED_CA_CERT": "", "FED_SIGNING_KEY": "", "FED_CORE_SAN": "", "FED_ROUTER_DOCKER_HOST": ""}
        rc, out, ids, by, seen, result = self.run_side("edge", {"edge-1": host()}, env)
        self.assertNotIn("declaration", by, out)
        self.assertNotIn("GB-144", out)
        self.assertEqual(rc, 0, out)

    def test_the_core_side_still_refuses_without_a_declaration(self):
        (self.profile / "contexts/default/federation.toml").unlink()
        rc, out, ids, by, seen, result = self.run_side("core", {"core-1": host(name="core-1")}, {"FED_CORE_SAN": "core-1"})
        self.assertIn("declaration", by, out)
        self.assertEqual(by["declaration"]["code"], "GB-144", out)
        self.assertEqual(rc, 1, out)

    def test_the_core_side_checks_the_core_and_asks_nothing_of_the_edge(self):
        # An edge input that would block the edge's ports check is not the core's to need.
        env = {"FED_WG_LISTEN_PORT": "70000", "FED_CORE_SAN": "core-1"}
        rc, out, ids, by, seen, result = self.run_side("core", {"core-1": host(name="core-1")}, env)
        self.assertEqual(ids, ["inputs", "core-ports", "clock", "spire-bundle", "slot-anchors", "core-router",
                               "ingress-stores", "signing-ca"], out)
        self.assertNotIn("FED_WG_LISTEN_PORT", by["inputs"]["detail"], out)
        self.assertEqual(by["core-ports"]["outcome"], "PASS", out)
        self.assertEqual(by["clock"]["outcome"], "PASS", out)
        self.assertEqual(set(by["clock"]["facts"]["hosts"]), {"core-1"}, "the core side reads only the core's clock")
        self.assertEqual(by["core-router"]["outcome"], "PASS", out)
        self.assertEqual(seen["limits"], ["xab_core"], "the probe reaches only the core")
        self.assertEqual(result["side"], "core")
        static = {r["check"] for r in result["results"]} - set(live.SIDES)
        self.assertNotIn("edge inventory", static, out)
        self.assertTrue({"declaration", "profile certificate", "signing key", "republisher inventory"} <= static, static)

    def test_a_check_of_the_other_side_is_refused(self):
        pf = load_preflight()
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = pf.main(["xab", "--work", str(self.work), "--profile-dir", str(self.profile),
                          "--repo", str(self.repo), "--side", "edge", "--only", "signing-ca"])
        self.assertEqual(rc, 2)
        self.assertIn("signing-ca", err.getvalue())
        self.assertIn("core", err.getvalue())

    def test_every_check_has_a_side(self):
        self.assertEqual({c for c, _, _ in live.CHECKS}, set(live.SIDES))
        self.assertLessEqual(set(live.SIDES.values()), {"edge", "core", "both"})


class ClockRun(unittest.TestCase):
    """The clock check through preflight.py: --only clock, by side, its input."""

    setUp = WholeRun.setUp
    tearDown = WholeRun.tearDown

    def run_clock(self, probe_hosts, extra_env=None, args=("--only", "clock")):
        limits = []
        pf = load_preflight()

        def probe(argv, cwd, env):
            limits.append(argv[argv.index("--limit") + 1])
            out = Path(argv[argv.index("-e") + 1].split("=", 1)[1])
            for name, facts in probe_hosts.items():
                if name in ("edge-1",) and "xab_edge" not in limits[-1]:
                    continue
                if name in ("core-1",) and "xab_core" not in limits[-1]:
                    continue
                (out / f"{name}.json").write_text(json.dumps(dict(facts, host=name)))
            return 0, b"", b""
        pf.PROBE = probe
        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(self.env, **(extra_env or {})), clear=True), \
                mock.patch.object(pf.live, "docker_caller", lambda h: self.fail("the clock reads no container")), \
                contextlib.redirect_stdout(out):
            rc = pf.main(["xab", "--work", str(self.work), "--profile-dir", str(self.profile),
                          "--repo", str(self.repo), *args])
        result = json.loads((self.work / "preflight/result.json").read_text())
        return rc, out.getvalue(), {r["check"]: r for r in result["results"]}, limits

    BOTH = {"edge-1": host(), "core-1": host(name="core-1")}

    def test_only_clock_runs_just_that_check_on_both_sides(self):
        rc, out, by, limits = self.run_clock(self.BOTH)
        self.assertEqual(list(by), ["clock"], out)
        self.assertEqual(by["clock"]["outcome"], "PASS", out)
        self.assertEqual(limits, ["xab_edge:xab_core"])
        self.assertEqual(set(by["clock"]["facts"]["hosts"]), {"edge-1", "core-1"})
        self.assertEqual(rc, 0, out)

    def test_a_bad_clock_stops_phase_one(self):
        hosts = dict(self.BOTH, **{"core-1": host(name="core-1", chrony=chrony(offset="17.000000000"))})
        rc, out, by, _ = self.run_clock(hosts)
        self.assertEqual((rc, by["clock"]["outcome"], by["clock"]["code"]), (1, "FAIL", "GB-268"), out)
        self.assertIn("core-1: offset 17000.0 ms", out)
        self.assertIn("NOT READY", out)

    def test_an_unread_clock_is_skipped_and_strict_refuses(self):
        hosts = dict(self.BOTH, **{"edge-1": host(chrony="", chrony_ok=False)})
        rc, out, by, _ = self.run_clock(hosts)
        self.assertEqual((rc, by["clock"]["outcome"]), (0, "SKIP"), out)
        self.assertIn("SKIPPED and not verified: clock synchronized", out)
        rc, out, by, _ = self.run_clock(hosts, {"FED_PREFLIGHT_STRICT": "1"})
        self.assertEqual(rc, 1, out)

    def test_no_live_skips_the_clock_and_probes_nothing(self):
        rc, out, by, limits = self.run_clock(self.BOTH, {"FED_PREFLIGHT_NO_LIVE": "1"})
        self.assertEqual(by["clock"]["outcome"], "SKIP")
        self.assertEqual(limits, [])

    def test_side_edge_reads_only_the_edge(self):
        rc, out, by, limits = self.run_clock(self.BOTH, args=("--only", "clock", "--side", "edge"))
        self.assertEqual(limits, ["xab_edge"])
        self.assertEqual(set(by["clock"]["facts"]["hosts"]), {"edge-1"})
        self.assertEqual((rc, by["clock"]["outcome"]), (0, "PASS"), out)

    def test_side_core_reads_only_the_core(self):
        hosts = dict(self.BOTH, **{"edge-1": host(chrony=chrony(offset="9.0"))})  # not the core side's to see
        rc, out, by, limits = self.run_clock(hosts, args=("--only", "clock", "--side", "core"))
        self.assertEqual(limits, ["xab_core"])
        self.assertEqual(set(by["clock"]["facts"]["hosts"]), {"core-1"})
        self.assertEqual((rc, by["clock"]["outcome"]), (0, "PASS"), out)

    def test_an_unusable_budget_is_a_missing_input_and_blocks(self):
        rc, out, by, limits = self.run_clock(self.BOTH, {"FED_CLOCK_BUDGET_MS": "900"},
                                             args=("--only", "inputs,clock"))
        self.assertEqual(by["inputs"]["outcome"], "FAIL", out)
        self.assertIn("FED_CLOCK_BUDGET_MS", by["inputs"]["detail"])
        self.assertEqual((by["clock"]["outcome"], by["clock"]["code"]), ("BLOCKED", "GB-130"))
        self.assertEqual(limits, [], "a blocked check probes nothing")
        self.assertEqual(rc, 1)

    def test_the_budget_input_is_used(self):
        hosts = dict(self.BOTH, **{"edge-1": host(chrony=chrony(offset="0.060000000"))})
        rc, out, by, _ = self.run_clock(hosts, {"FED_CLOCK_BUDGET_MS": "50"})
        self.assertEqual(by["clock"]["outcome"], "FAIL", out)
        self.assertIn("over the 50 ms budget", by["clock"]["detail"])

    def test_list_names_the_clock_check(self):
        pf = load_preflight()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = pf.main(["xab", "--work", str(self.work), "--list"])
        self.assertEqual(rc, 0)
        line = [l for l in out.getvalue().splitlines() if " clock " in l]
        self.assertEqual(len(line), 1, out.getvalue())
        self.assertTrue(line[0].strip().startswith("--only  clock"), line)
        self.assertIn("(GB-268)", line[0])


class CheckList(unittest.TestCase):
    def test_goatbuilder_lists_the_same_checks(self):
        rs = (REPO / "crates/goatbuilder/src/federate/preflight.rs").read_text()
        for cid, _, code in live.CHECKS:
            self.assertIn(f'"{cid}",', rs, cid)
            self.assertIn(f'"{code}"', rs, code)

    def test_every_code_is_in_the_catalog(self):
        # catalog.yaml and one file per code under catalog.d/ (ADR 1281).
        cat = "\n".join(p.read_text() for p in [REPO / "ops/errors/catalog.yaml",
                                                 *sorted((REPO / "ops/errors/catalog.d").glob("*.yaml"))])
        src = (HERE / "preflight_live.py").read_text() + (HERE / "preflight.py").read_text()
        import re
        for code in sorted(set(re.findall(r'"(GB-\d{3})"', src))):
            self.assertIn(f"code: {code}", cat, code)


if __name__ == "__main__":
    unittest.main()
