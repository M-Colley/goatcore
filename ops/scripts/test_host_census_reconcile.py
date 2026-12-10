#!/usr/bin/env python3
"""Tests for host-census-reconcile.py: the census legs of machine-provenance-guard.

Every fixture is the example goatnet zagros: sites zagros-a and zagros-b are
declared, and zagros-c is a joining site that is live on the mesh and in
spock.node while its inventory change is not on main (the measured case).

Run: python3 ops/scripts/test_host_census_reconcile.py
"""
from __future__ import annotations

import http.server
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
spec = importlib.util.spec_from_file_location("census", HERE / "host-census-reconcile.py")
census = importlib.util.module_from_spec(spec)
spec.loader.exec_module(census)

INFRA = "ZAGROS-INFRA"


def peer(pid, name, ip, *groups, dns_label=None, hostname=None):
    return {"id": pid, "name": name, "ip": ip, "dns_label": dns_label or name + ".netbird.selfhosted",
            "hostname": hostname or name, "groups": [{"name": g} for g in ("All",) + groups]}


DECLARED = {
    "schema": census.DECLARED_SCHEMA,
    "rendered_from": {"commit": "0123456789abcdef0123456789abcdef01234567", "ref": "origin/main",
                      "rendered_at": "2026-12-04T09:00:00Z"},
    "hosts": [
        {"name": "mgmt-zagros-a-01", "addresses": ["100.127.1.10"]},
        {"name": "mgmt-zagros-a-02", "addresses": ["100.127.1.11"]},
        {"name": "mgmt-zagros-b-01", "addresses": ["100.127.2.10"]},
        {"name": "obs-zagros-a-01", "addresses": []},
    ],
    "spock_nodes": [
        {"node": "zagros_a", "site": "zagros-a", "host": "mgmt-zagros-a-01"},
        {"node": "zagros_b", "site": "zagros-b", "host": "mgmt-zagros-b-01"},
    ],
}

PEERS = [
    peer("p-a-01", "mgmt-zagros-a-01", "100.127.1.10", INFRA),
    # dns_label carries a NetBird suffix; the name still matches.
    peer("p-a-02", "mgmt-zagros-a-02", "100.127.1.11", INFRA, dns_label="mgmt-zagros-a-02-210-9.netbird.selfhosted"),
    # Renamed on the box: no name matches, the declared mesh address does.
    peer("p-b-01", "ubuntu", "100.127.2.10", INFRA, dns_label="ubuntu.netbird.selfhosted", hostname="ubuntu"),
    # The joiner: live in the infra group, declared nowhere on main.
    peer("p-c-01", "mgmt-zagros-c-01", "100.127.3.10", INFRA),
    # A person's laptop: outside the infra group, not judged.
    peer("p-jane", "peer-jane-doe-acme-zagros-20260601-laptop", "100.127.9.20", "ZAGROS-DEVELOPER"),
]


class Compare(unittest.TestCase):
    def test_the_joiner_is_named_and_every_other_kind_of_match_is_declared(self):
        v = census.compare(DECLARED, PEERS, INFRA, {"netbird": ["zagros_a", "zagros_b", "zagros_c"],
                                                    "kratos": ["zagros_a", "zagros_c"]})
        self.assertEqual([u["name"] for u in v["undeclared_mesh_peers"]], ["mgmt-zagros-c-01"])
        self.assertEqual(v["undeclared_spock_nodes"], [{"node": "zagros_c", "databases": ["kratos", "netbird"]}])
        self.assertEqual((v["peers_judged"], v["peers_not_judged"]), (4, 1))
        self.assertEqual(v["declared_off_mesh"], ["obs-zagros-a-01"])

    def test_a_peer_wearing_a_declared_name_at_another_address_is_not_that_host(self):
        impostor = peer("p-x", "mgmt-zagros-a-01", "100.127.7.7", INFRA, hostname="mgmt-zagros-a-01")
        v = census.compare(DECLARED, PEERS + [impostor], INFRA, None)
        found = {u["id"]: u for u in v["undeclared_mesh_peers"]}
        self.assertEqual(sorted(found), ["p-c-01", "p-x"])
        self.assertIn("mgmt-zagros-a-01", found["p-x"]["reason"])
        self.assertEqual(found["p-c-01"]["reason"], "no inventory record")

    def test_two_live_peers_matching_one_declared_host_are_both_named(self):
        # obs-zagros-a-01 has no address in the inventory, so it is matched by name.
        twins = [peer("p-o-1", "obs-zagros-a-01", "100.127.1.20", INFRA),
                 peer("p-o-2", "obs-zagros-a-01", "100.127.1.21", INFRA)]
        v = census.compare(DECLARED, PEERS + twins, INFRA, None)
        found = {u["id"]: u for u in v["undeclared_mesh_peers"]}
        self.assertEqual(sorted(found), ["p-c-01", "p-o-1", "p-o-2"])
        for pid in ("p-o-1", "p-o-2"):
            self.assertIn("2 live peers matching declared host obs-zagros-a-01", found[pid]["reason"])

    def test_two_peers_with_one_name_are_two_metric_series(self):
        twins = [peer("p-o-1", "obs-zagros-a-01", "100.127.1.20", INFRA),
                 peer("p-o-2", "obs-zagros-a-01", "100.127.1.21", INFRA)]
        text = census.prom_lines(census.compare(DECLARED, PEERS + twins, INFRA, None), "")
        series = [l.rsplit(" ", 1)[0] for l in text.splitlines()
                  if l.startswith("machine_provenance_guard_undeclared_machine{")]
        self.assertEqual(len(series), len(set(series)))
        self.assertEqual(len(series), 3)

    def test_one_peer_named_and_one_at_the_address_of_a_host_are_both_named(self):
        # The real host renamed on the box answers at its declared address; another
        # machine wears its name elsewhere: the address wins, the other is named.
        renamed = peer("p-a-01", "ubuntu", "100.127.1.10", INFRA)
        wearer = peer("p-y", "mgmt-zagros-a-01", "100.127.1.99", INFRA)
        v = census.compare(DECLARED, [renamed, wearer], INFRA, None)
        self.assertEqual([u["id"] for u in v["undeclared_mesh_peers"]], ["p-y"])

    def test_spock_not_read_is_not_a_clean_spock_leg(self):
        v = census.compare(DECLARED, PEERS, INFRA, None)
        self.assertFalse(v["spock_read"])
        self.assertNotIn('kind="spock_node"} 0', census.prom_lines(v, ""))

    def test_metrics_name_each_machine_and_the_declared_commit_time(self):
        v = census.compare(DECLARED, PEERS, INFRA, {"netbird": ["zagros_a", "zagros_c"]})
        text = census.prom_lines(v, DECLARED["rendered_from"]["rendered_at"])
        self.assertIn('machine_provenance_guard_undeclared{kind="mesh_peer"} 1', text)
        self.assertIn('machine_provenance_guard_undeclared{kind="spock_node"} 1', text)
        self.assertIn('machine_provenance_guard_undeclared_machine{kind="mesh_peer",name="mgmt-zagros-c-01",id="p-c-01"} 1', text)
        self.assertIn('machine_provenance_guard_undeclared_machine{kind="spock_node",name="zagros_c",databases="netbird"} 1', text)
        self.assertIn("machine_provenance_guard_census_not_judged_peers 1", text)
        self.assertIn("machine_provenance_guard_census_declared_rendered_timestamp_seconds 1796374800", text)

    def test_inventory_ini_reads_the_address_wherever_it_sits_on_the_line(self):
        with tempfile.TemporaryDirectory() as d:
            ini = Path(d, "mgmt-hosts.ini")
            ini.write_text("[zagros_a_hosts]\n"
                           "mgmt-zagros-a-01 ansible_user=goat ansible_host=100.127.1.10\n"
                           "mgmt-zagros-a-02 ansible_host=100.127.1.11 ansible_user=goat\n"
                           "[zagros_a_hosts:vars]\nsite_id=zagros-a\n"
                           "[other_hosts]\nmgmt-other-01 ansible_host=192.0.2.5\n")
            doc = census.read_inventory_ini([str(ini)], "zagros_")
        self.assertEqual({h["name"]: h["addresses"] for h in doc["hosts"]},
                         {"mgmt-zagros-a-01": ["100.127.1.10"], "mgmt-zagros-a-02": ["100.127.1.11"]})


class FakeNetBird:
    """GET /api/peers with a fixed answer, or a fixed status."""

    def __init__(self, peers, status=200):
        body = json.dumps(peers).encode()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                ok = self.path == "/api/peers" and self.headers.get("Authorization") == "Token nb-test-token"
                self.send_response(status if ok else 401)
                self.end_headers()
                if ok and status == 200:
                    self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


class Check(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.declared = self.d / "declared.json"
        self.declared.write_text(json.dumps(DECLARED))
        self.report = self.d / "census.json"
        self.prom = self.d / "census.prom"
        # A fake psql on PATH: prints the node names of the database it is
        # asked about from <db>.nodes beside it, or fails as psql does.
        self.bin = self.d / "bin"
        self.bin.mkdir()
        psql = self.bin / "psql"
        psql.write_text("#!/bin/sh\n"
                        "db=''\nwhile [ $# -gt 0 ]; do [ \"$1\" = -d ] && db=$2; shift; done\n"
                        f"f='{self.bin}'/$db.nodes\n"
                        "[ -f \"$f\" ] || { echo \"psql: error: connection to server failed\" >&2; exit 2; }\n"
                        "cat \"$f\"\n")
        psql.chmod(psql.stat().st_mode | stat.S_IEXEC)
        self.env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "NB_API_TOKEN": "nb-test-token"}

    def nodes(self, db, *names):
        (self.bin / f"{db}.nodes").write_text("".join(n + "\n" for n in names))

    def run_check(self, *extra, url=None, env=None):
        argv = ["--goatnet", "zagros", "--declared", str(self.declared), "--report", str(self.report),
                "--prom", str(self.prom), *extra]
        if url:
            argv += ["--api-url", url]
        old = dict(os.environ)
        for k in ("NB_API_URL", "NB_API_TOKEN", "PGPASSWORD"):
            os.environ.pop(k, None)
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
        os.environ.update(self.env if env is None else env)
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = census.main(argv)
        finally:
            os.environ.clear()
            os.environ.update(old)
        return rc, out.getvalue(), err.getvalue()

    def spock(self):
        return ["--spock-host", "100.127.1.10", "--spock-user", "replicator", "--spock-db", "netbird"]

    def test_measured_case_exits_1_and_names_the_joiner_in_report_and_metrics(self):
        self.nodes("netbird", "zagros_a", "zagros_b", "zagros_c")
        with FakeNetBird(PEERS) as nb:
            rc, out, _ = self.run_check(*self.spock(), url=nb.url)
        self.assertEqual(rc, 1, out)
        self.assertIn("mgmt-zagros-c-01", out)
        self.assertIn("zagros_c", out)
        r = json.loads(self.report.read_text())
        self.assertTrue(r["read"])
        self.assertEqual(r["declared_from"]["commit"][:12], "0123456789ab")
        self.assertEqual(r["undeclared_spock_nodes"], [{"node": "zagros_c", "databases": ["netbird"]}])
        self.assertIn('name="mgmt-zagros-c-01"', self.prom.read_text())

    def test_everything_declared_exits_0(self):
        self.nodes("netbird", "zagros_a", "zagros_b")
        with FakeNetBird([p for p in PEERS if p["id"] != "p-c-01"]) as nb:
            rc, out, _ = self.run_check(*self.spock(), url=nb.url)
        self.assertEqual(rc, 0, out)
        self.assertIn('machine_provenance_guard_undeclared{kind="mesh_peer"} 0', self.prom.read_text())

    def test_the_report_is_owner_only_and_owned_by_its_reader(self):
        self.nodes("netbird", "zagros_a", "zagros_b")
        peers = [p for p in PEERS if p["id"] != "p-c-01"]
        with FakeNetBird(peers) as nb:
            self.run_check(*self.spock(), url=nb.url)
        self.assertEqual(stat.S_IMODE(self.report.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.prom.stat().st_mode), 0o600)
        # A chown to this test's own uid is allowed without privilege.
        env = dict(self.env, CENSUS_REPORT_UID=str(os.getuid()))
        with FakeNetBird(peers) as nb:
            rc, out, _ = self.run_check(*self.spock(), url=nb.url, env=env)
        self.assertEqual(rc, 0, out)
        st = self.report.stat()
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_uid), (0o600, os.getuid()))

    def test_a_report_uid_that_is_not_a_number_is_gb_677(self):
        env = dict(self.env, CENSUS_REPORT_UID="console")
        with FakeNetBird(PEERS) as nb:
            rc, out, err = self.run_check(*self.spock(), url=nb.url, env=env)
        self.assertEqual(rc, 2)
        self.assertIn("GB-677", out + err + self.report.read_text())
        self.assertIn("CENSUS_REPORT_UID", self.report.read_text())

    def test_unreadable_mesh_exits_2_writes_an_unread_report_and_no_metric(self):
        with FakeNetBird(PEERS, status=500) as nb:
            rc, _, err = self.run_check(url=nb.url)
        self.assertEqual(rc, 2)
        self.assertIn("not a clean result", err)
        r = json.loads(self.report.read_text())
        self.assertFalse(r["read"])
        self.assertIn("mesh could not be read", r["unread_reason"])
        self.assertFalse(self.prom.exists())

    def test_unreadable_spock_database_exits_2(self):
        self.nodes("netbird", "zagros_a", "zagros_b")
        with FakeNetBird(PEERS) as nb:
            rc, _, err = self.run_check(*self.spock(), "--spock-db", "kratos", url=nb.url)
        self.assertEqual(rc, 2)
        self.assertIn("spock.node could not be read in kratos", err)
        self.assertFalse(self.prom.exists())
        self.assertFalse(json.loads(self.report.read_text())["read"])

    def test_no_peer_in_the_infra_group_is_unread_not_clean(self):
        with FakeNetBird(PEERS) as nb:
            rc, _, err = self.run_check("--infra-group", "ZAGROS-NOSUCH-INFRA", url=nb.url)
        self.assertEqual(rc, 2)
        self.assertIn("no peer on the mesh is in ZAGROS-NOSUCH-INFRA", err)
        self.assertFalse(json.loads(self.report.read_text())["read"])

    def test_missing_url_or_token_is_gb_677_and_nothing_is_compiled_in(self):
        rc, _, err = self.run_check(env={"PATH": self.env["PATH"]})
        self.assertEqual(rc, 2)
        self.assertIn("GB-677", err)
        self.assertIn("--api-url (or NB_API_URL)", err)
        self.assertIn("$NB_API_TOKEN", err)
        self.assertFalse(json.loads(self.report.read_text())["read"])
        source = (HERE / "host-census-reconcile.py").read_text()
        self.assertNotIn("netbird.{", source)

    def test_spock_db_without_host_is_gb_677(self):
        with FakeNetBird(PEERS) as nb:
            rc, _, err = self.run_check("--spock-db", "netbird", url=nb.url)
        self.assertEqual(rc, 2)
        self.assertIn("GB-677", err)
        self.assertIn("--spock-host", err)

    def test_unreadable_declared_set_exits_3(self):
        self.declared.write_text("{}")
        with FakeNetBird(PEERS) as nb:
            rc, _, _ = self.run_check(url=nb.url)
        self.assertEqual(rc, 3)
        self.assertFalse(json.loads(self.report.read_text())["read"])


class Render(unittest.TestCase):
    """The declared set is written only from a checkout on main."""

    def git(self, cwd, *args):
        subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
                                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org"))

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.origin = self.d / "origin.git"
        self.repo = self.d / "checkout"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        self.git(self.repo, "config", "commit.gpgsign", "false")
        ps = self.repo / census.PEER_SITES
        ps.parent.mkdir(parents=True)
        shutil.copy(REPO / census.PEER_SITES, ps)
        inv = self.repo / "ops/ansible/inventory"
        inv.mkdir(parents=True)
        (inv / "mgmt-hosts.ini").write_text(
            "[zagros_a_hosts]\n"
            "mgmt-zagros-a-01 ansible_host=100.127.1.10 router_role=A\n"
            "mgmt-zagros-a-02 ansible_host=100.127.1.11 router_role=B\n"
            "[zagros_b_hosts]\nmgmt-zagros-b-01 ansible_host=100.127.2.10\n"
            "[mgmt_hosts:children]\nzagros_a_hosts\nzagros_b_hosts\n")
        gv = self.repo / "ops/ansible/group_vars"
        (gv / "zagros_a_hosts").mkdir(parents=True)
        (gv / "zagros_a_hosts/vars.yml").write_text(
            "site_id: zagros-a\nparticipates_in_spock: true\nintra_site_pair: true\nspock_node_name: zagros_a\n")
        (gv / "zagros_b_hosts").mkdir(parents=True)
        (gv / "zagros_b_hosts/vars.yml").write_text("site_id: zagros-b\nparticipates_in_spock: true\n")
        self.inv_json = self.d / "inventory.json"
        self.inv_json.write_text(json.dumps({
            "_meta": {"hostvars": {
                "mgmt-zagros-a-01": {"ansible_host": "100.127.1.10", "router_role": "A", "site_id": "zagros-a",
                                     "participates_in_spock": True, "intra_site_pair": True},
                "mgmt-zagros-a-02": {"ansible_host": "100.127.1.11", "router_role": "B", "site_id": "zagros-a",
                                     "participates_in_spock": True, "intra_site_pair": True},
                "mgmt-zagros-b-01": {"ansible_host": "100.127.2.10", "site_id": "zagros-b",
                                     "participates_in_spock": "yes"},
                "obs-zagros-a-01": {"site_id": "zagros-a"},
            }},
            "all": {"children": ["ungrouped", "mgmt_hosts"]},
        }))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "inventory")
        self.git(self.repo, "remote", "add", "origin", str(self.origin))
        self.git(self.repo, "push", "-q", "origin", "main")
        self.out = self.d / "declared.json"

    def render(self, *extra):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = census.main(["render", "--repo", str(self.repo), "--out", str(self.out), *extra])
        return rc, out.getvalue() + err.getvalue()

    def test_on_main_renders_hosts_addresses_and_each_sites_own_node_name(self):
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, 0, out)
        doc = json.loads(self.out.read_text())
        head = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(doc["rendered_from"]["commit"], head)
        self.assertEqual(doc["rendered_from"]["ref"], "origin/main")
        self.assertEqual({h["name"]: h["addresses"] for h in doc["hosts"]}["mgmt-zagros-a-02"], ["100.127.1.11"])
        # intra_site_pair true -> <site>_a; one node per site, A host only.
        self.assertEqual([(n["node"], n["host"]) for n in doc["spock_nodes"]],
                         [("zagros_a_a", "mgmt-zagros-a-01"), ("zagros_b", "mgmt-zagros-b-01")])

    def test_a_declared_spock_node_name_wins_as_spock_mesh_peering_says(self):
        inv = json.loads(self.inv_json.read_text())
        inv["_meta"]["hostvars"]["mgmt-zagros-a-01"]["spock_node_name"] = "zagros_a"
        self.inv_json.write_text(json.dumps(inv))
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, 0, out)
        self.assertIn("zagros_a", [n["node"] for n in json.loads(self.out.read_text())["spock_nodes"]])

    def test_a_branch_not_on_main_is_not_rendered(self):
        self.git(self.repo, "switch", "-q", "-c", "join-zagros-c")
        (self.repo / "ops/ansible/inventory/mgmt-hosts.ini").write_text("[zagros_c_hosts]\nmgmt-zagros-c-01\n")
        self.git(self.repo, "commit", "-q", "-am", "declare zagros-c")
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, census.EXIT_NOT_RENDERED)
        self.assertIn("is not on origin/main", out)
        self.assertFalse(self.out.exists())

    def test_uncommitted_inventory_is_not_rendered(self):
        with open(self.repo / "ops/ansible/inventory/mgmt-hosts.ini", "a") as fh:
            fh.write("mgmt-zagros-c-01\n")
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, census.EXIT_NOT_RENDERED)
        self.assertIn("uncommitted changes", out)

    def test_a_failed_fetch_is_not_rendered(self):
        self.git(self.repo, "remote", "set-url", "origin", str(self.d / "no-such-remote.git"))
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, census.EXIT_NOT_RENDERED)
        self.assertIn("git fetch origin main failed", out)
        self.assertFalse(self.out.exists())

    def test_an_unrendered_template_in_a_node_name_input_is_refused(self):
        inv = json.loads(self.inv_json.read_text())
        inv["_meta"]["hostvars"]["mgmt-zagros-b-01"]["site_id"] = "{{ zagros_site }}"
        self.inv_json.write_text(json.dumps(inv))
        rc, out = self.render("--inventory-json", str(self.inv_json))
        self.assertEqual(rc, census.EXIT_DECLARED_UNREADABLE)
        self.assertIn("mgmt-zagros-b-01's site_id is a template", out)

    @unittest.skipUnless(shutil.which("ansible-inventory"), "ansible-inventory is not installed")
    def test_reads_the_inventory_through_ansible_inventory_with_group_vars(self):
        rc, out = self.render()
        self.assertEqual(rc, 0, out)
        doc = json.loads(self.out.read_text())
        self.assertEqual(sorted(h["name"] for h in doc["hosts"]),
                         ["mgmt-zagros-a-01", "mgmt-zagros-a-02", "mgmt-zagros-b-01"])
        self.assertEqual([n["node"] for n in doc["spock_nodes"]], ["zagros_a", "zagros_b"])


if __name__ == "__main__":
    unittest.main()
