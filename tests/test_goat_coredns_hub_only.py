"""goat-coredns.yml creates a NetBird nameserver group only at the hub, while it replicates (GB-560).

Inventory N17, class 5 (design island-mode-multi-writer.md §3). NetBird
assigns a created nameserver group's id, so two sites that each create
<site_id>-mesh-dns leave two groups after the heal. On a goatnet of more than
one site the play creates one only at the hub, and only while every Spock
subscription of the hub's NetBird database replicates
(tasks/netbird-class5-may-create.yml); it decides before the CoreDNS role
deploys anything. Updating an existing group by its id runs at any site.

The play's NetBird part runs alone (--tags netbird-nameserver) on localhost, as
the site's only host, against a stand-in NetBird management API that records
every request, with a stand-in docker that answers the Spock read; nothing
leaves the machine.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PLAY = REPO / "ops" / "ansible" / "goat-coredns.yml"
needs_ansible = pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook not installed")

FAKE_DOCKER = """#!/usr/bin/env bash
sql="${@: -1}"
printf '%s\\n' "$sql" >> "$FAKE_DOCKER_LOG"
case "$FAKE_SPOCK" in fail) echo "psql: connection refused" >&2; exit 2;; esac
case "$sql" in
  *to_regnamespace*) [ "$FAKE_SPOCK" = none ] && echo f || echo t ;;
  *sub_show_status*) IFS=, ; for kv in $FAKE_SPOCK; do printf '%s|%s\\n' "${kv%%=*}" "${kv#*=}"; done ;;
  *) echo "unexpected SQL: $sql" >&2; exit 9 ;;
esac
"""

EXISTING = {"id": "ns-1", "name": "zagros-mesh-dns", "description": "d", "domains": ["zagros.example.org"],
            "groups": ["g-all"], "nameservers": [], "enabled": True, "primary": False, "search_domains_enabled": False}


class NetBird:
    """GET nameserver groups and groups; every other request recorded as a write."""

    def __init__(self, nameservers):
        self.nameservers = nameservers
        self.writes = []
        self.bodies = []
        api = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/dns/nameservers":
                    return self._send(200, api.nameservers)
                if self.path == "/api/groups":
                    return self._send(200, [{"id": "g-all", "name": "All"}])
                self._send(404, {})

            def _write(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                api.writes.append((self.command, self.path))
                api.bodies.append(body)
                self._send(200, dict(body, id="ns-new"))

            do_PUT = do_POST = do_DELETE = _write

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def run(tmp, nb, *, hub, spock="sub_zagros_a_elburz_a=replicating", mesh=False, extra=()):
    host = {"router_role": "A", "site_id": "zagros", "intra_site_pair": True, "site_dns_zone": "zagros.example.org",
            "mesh_ip_a": "100.127.0.10", "ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    if hub:
        host["goatnet_hub_site"] = hub
    if mesh:
        host["spock_mesh_databases"] = [{"name": "netbird", "replication_sets": ["netbird_mgmt"]}]
    (tmp / "inventory.yml").write_text(json.dumps({"all": {"children": {"zagros_hosts": {"hosts": {"localhost": host}}}}}))
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    env = dict(os.environ, ZAGROS_NB_API_TOKEN="t" * 32, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(tmp / "ansible"),
               PATH=f"{bindir}:{os.environ['PATH']}", FAKE_SPOCK=spock, FAKE_DOCKER_LOG=str(tmp / "docker.log"))
    argv = ["ansible-playbook", "-i", str(tmp / "inventory.yml"), str(PLAY), "--tags", "netbird-nameserver",
            "-e", "ansible_become=false", "-e", f"netbird_api={nb.url}", "-e", "netbird_api_ca=public", *extra]
    return subprocess.run(argv, cwd=REPO / "ops" / "ansible", env=env, capture_output=True, text=True, timeout=300)


def only_reads(tmp):
    log = tmp / "docker.log"
    reads = log.read_text() if log.exists() else ""
    return all(w not in reads.upper() for w in ("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE"))


@needs_ansible
@pytest.mark.parametrize("hub,spock,mesh,shown", [
    ("elburz_a", "sub_zagros_a_elburz_a=replicating", False, "zagros_a is not the goatnet's hub (elburz_a)"),
    ("zagros_a", "sub_zagros_a_elburz_a=disabled", False, "cut off: sub_zagros_a_elburz_a disabled"),
    ("zagros_a", "fail", False, "cannot read"),
    (None, "none", True, "the goatnet declares no hub (goatnet_hub_site)"),
])
def test_away_from_the_hub_or_at_a_cut_off_hub_it_creates_no_group(tmp_path, hub, spock, mesh, shown):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub=hub, spock=spock, mesh=mesh)
        text = out.stdout + out.stderr
        assert out.returncode != 0, text
        assert "GB-560" in text and shown in text, text
        assert "zagros-mesh-dns (NetBird assigns its id)" in text, "names each group it would have created"
        assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"
        assert only_reads(tmp_path)
    finally:
        nb.close()


@needs_ansible
def test_at_the_hub_replicating_it_creates_the_group(tmp_path):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub="zagros_a")
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("POST", "/api/dns/nameservers")], nb.writes
        assert " zagros CoreDNS replica" in nb.bodies[0]["description"], "a site's own group names the site"
    finally:
        nb.close()


@needs_ansible
def test_at_the_hub_a_joining_sites_group_describes_the_joining_site(tmp_path):
    """Written at the hub for a joining site (goatbuilder's join-node phase 13),
    the group serves the joining site's replicas: its description names that
    site, never the hub whose play writes it."""
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub="zagros_a", extra=["-e", "netbird_nameserver_group_name=elburz-mesh-dns",
                                                       "-e", "mesh_dns_group_site=elburz"])
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("POST", "/api/dns/nameservers")], nb.writes
        desc = nb.bodies[0]["description"]
        assert " elburz CoreDNS replica" in desc and "zagros CoreDNS" not in desc, desc
    finally:
        nb.close()


@needs_ansible
def test_away_from_the_hub_it_still_updates_an_existing_group(tmp_path):
    nb = NetBird([EXISTING])
    try:
        out = run(tmp_path, nb, hub="elburz_a")
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("PUT", "/api/dns/nameservers/ns-1")], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_one_site_creates_as_before(tmp_path):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub=None, spock="none")
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("POST", "/api/dns/nameservers")], nb.writes
    finally:
        nb.close()
