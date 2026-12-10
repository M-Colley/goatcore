"""ops/relay/relay-nameserver-group.sh creates a nameserver group only at the hub, while it replicates (GB-560).

Inventory N17, class 5 (design island-mode-multi-writer.md §3): the relay
pipeline's nameserver step (deploy-relay.sh step 5) updates an existing
<prefix>-mesh-dns group at any site, and creates one only after
ops/ansible/netbird-class5-check.yml finds the management site is the hub and
replicates. The real script runs against a stand-in NetBird management API that
records every request, an inventory where localhost is the site's primary, and
a stand-in docker that answers the Spock read; nothing leaves the machine.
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
SCRIPT = REPO / "ops" / "relay" / "relay-nameserver-group.sh"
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


class NetBird:
    def __init__(self, nameservers):
        self.nameservers = nameservers
        self.writes = []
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
                    # A (code, body) tuple stands in for a failed read.
                    if isinstance(api.nameservers, tuple):
                        return self._send(*api.nameservers)
                    return self._send(200, api.nameservers)
                if self.path == "/api/groups":
                    return self._send(200, [{"id": "g-all", "name": "All"}])
                self._send(404, {})

            def _write(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                api.writes.append((self.command, self.path))
                self._send(200, dict(body, id="ns-new"))

            do_PUT = do_POST = do_DELETE = _write

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def run(tmp, nb, *, hub, spock="sub_zagros_a_elburz_a=replicating", mesh=False, name_site=True):
    host = {"router_role": "A", "site_id": "zagros", "intra_site_pair": True,
            "ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    if hub:
        host["goatnet_hub_site"] = hub
    if mesh:
        host["spock_mesh_databases"] = [{"name": "netbird", "replication_sets": ["netbird_mgmt"]}]
    (tmp / "inventory.yml").write_text(json.dumps({"all": {"children": {"zagros_hosts": {"hosts": {"localhost": host}}}}}))
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    env = dict(os.environ, NETBIRD_API_TOKEN="t" * 32, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(tmp / "ansible"),
               PATH=f"{bindir}:{os.environ['PATH']}", FAKE_SPOCK=spock, FAKE_DOCKER_LOG=str(tmp / "docker.log"),
               TMPDIR=str(tmp))
    if name_site:
        env.update(RELAY_SITE_INVENTORY=str(tmp / "inventory.yml"), RELAY_SITE_GROUP="zagros_hosts")
    argv = [str(SCRIPT), nb.url, "zagros", "zagros.example.org", "192.0.2.10", "192.0.2.11"]
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300)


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
        assert out.returncode == 2, text
        assert "GB-560: " in text and shown in text, text
        assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"
        assert only_reads(tmp_path)
    finally:
        nb.close()


def test_a_create_with_no_site_named_refuses(tmp_path):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub="zagros_a", name_site=False)
        assert out.returncode == 2 and "GB-560: " in out.stderr and "RELAY_SITE_GROUP" in out.stderr, out.stderr
        assert nb.writes == []
    finally:
        nb.close()


@needs_ansible
def test_at_the_hub_replicating_it_creates_the_group(tmp_path):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub="zagros_a")
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("POST", "/api/dns/nameservers")], nb.writes
    finally:
        nb.close()


def test_an_existing_group_is_updated_at_any_site(tmp_path):
    nb = NetBird([{"id": "ns-1", "name": "zagros-mesh-dns"}])
    try:
        out = run(tmp_path, nb, hub="elburz_a", name_site=False)
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("PUT", "/api/dns/nameservers/ns-1")], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_one_site_creates(tmp_path):
    nb = NetBird([])
    try:
        out = run(tmp_path, nb, hub=None, spock="none")
        assert out.returncode == 0, out.stdout + out.stderr
        assert nb.writes == [("POST", "/api/dns/nameservers")], nb.writes
    finally:
        nb.close()


# A failed read of the existing groups is not "no group": taking the create
# path on it, at the hub, would add a second <prefix>-mesh-dns beside the one
# the read missed. Each stops with exit 1 before any write and before the
# class 5 check.
@pytest.mark.parametrize("answer", [(500, {"message": "internal error"}), (401, {"message": "token invalid"}),
                                    (200, {"not": "a list"}), (200, [{"no": "name"}, "x"])])
def test_a_failed_read_of_the_existing_groups_creates_nothing(tmp_path, answer):
    nb = NetBird(answer)
    try:
        out = run(tmp_path, nb, hub="zagros_a")
        text = out.stdout + out.stderr
        assert out.returncode == 1, text
        assert "cannot read the existing nameserver groups" in text, text
        assert nb.writes == [], nb.writes
        assert not (tmp_path / "docker.log").exists(), "stops before the class 5 check"
    finally:
        nb.close()
