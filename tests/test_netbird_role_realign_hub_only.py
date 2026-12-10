"""netbird-role-realign.yml lowers a NetBird role only at the hub, while it replicates (GB-558).

Inventory N7, class 5 (design island-mode-multi-writer.md §3). A PUT of a
NetBird user replaces the whole record, with auto_groups and is_blocked as this
site read them, so at a site that is not the goatnet's hub, or at the hub while
it is cut off, it can undo a group change or a block made elsewhere when the
sites heal. On a goatnet that declares a hub (goatnet_hub_site) the play
lowers only at the hub, and only while every Spock subscription of its NetBird
database replicates (tasks/netbird-class5-may-create.yml). Otherwise it
refuses with GB-558 before any write.

The play runs on localhost, as the site's only host, against a stand-in Kratos
admin API and a stand-in NetBird management API that record every request,
with a stand-in docker that answers the Spock read; nothing leaves the machine.
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PLAY = REPO / "ops" / "ansible" / "netbird-role-realign.yml"
needs_ansible = pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook not installed")

# One person, admin in NetBird, whose Ory groups entitle them to user: the play lowers them.
IDENTITIES = [{"id": "kid-1", "state": "active", "metadata_public": {"groups": ["ZAGROS-OPERATORS"]}}]
USERS = [{"id": "nb-1", "email": "pat@example.org", "role": "admin", "auto_groups": ["g-1"], "is_blocked": False,
          "is_service_user": False}]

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


class Stand:
    """Kratos admin (GET /admin/identities) and NetBird (GET /api/users) on one
    port, every other request recorded as a write."""

    def __init__(self):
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
                if self.path.startswith("/admin/identities"):
                    return self._send(200, IDENTITIES)
                if self.path.startswith("/api/users"):
                    return self._send(200, USERS)
                self._send(404, {})

            def _write(self):
                n = int(self.headers.get("Content-Length") or 0)
                api.writes.append((self.command, self.path, json.loads(self.rfile.read(n) or b"{}")))
                self._send(200, {})

            do_PUT = do_POST = do_DELETE = _write

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def run(tmp, stand, *, hub, spock="sub_zagros_a_elburz_a=replicating", apply=True):
    host = {"router_role": "A", "site_id": "zagros", "intra_site_pair": True,
            "ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    if hub:
        host["goatnet_hub_site"] = hub
    (tmp / "inventory.yml").write_text(json.dumps({"all": {"children": {"zagros_hosts": {"hosts": {"localhost": host}}}}}))
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    env = dict(os.environ, ZAGROS_NB_API_TOKEN="t" * 32, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(tmp / "ansible"),
               PATH=f"{bindir}:{os.environ['PATH']}", FAKE_SPOCK=spock, FAKE_DOCKER_LOG=str(tmp / "docker.log"))
    argv = ["ansible-playbook", "-i", str(tmp / "inventory.yml"), str(PLAY), "-e", "target=zagros_hosts",
            "-e", "ansible_become=false", "-e", f"kratos_admin_host_port={stand.port}",
            "-e", f"netbird_role_realign_api_url=http://127.0.0.1:{stand.port}",
            "-e", f"realign_goat_bin={tmp / 'no-goat'}", "-e", "operator=harness-operator",
            "-e", json.dumps({"netbird_mgmt_role_map": [{"group": "ZAGROS-ADMINS", "role": "admin"}]})]
    if apply:
        argv += ["-e", "apply=true"]
    return subprocess.run(argv, cwd=REPO / "ops" / "ansible", env=env, capture_output=True, text=True, timeout=300)


@pytest.fixture
def stand():
    s = Stand()
    yield s
    s.close()


def only_reads(tmp):
    log = tmp / "docker.log"
    reads = log.read_text() if log.exists() else ""
    return all(w not in reads.upper() for w in ("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE"))


@needs_ansible
@pytest.mark.parametrize("hub,spock,shown", [
    ("elburz_a", "sub_zagros_a_elburz_a=replicating", "zagros_a is not the goatnet's hub (elburz_a)"),
    ("zagros_a", "sub_zagros_a_elburz_a=disabled", "cut off from the other sites (cut off: sub_zagros_a_elburz_a disabled)"),
    ("zagros_a", "fail", "cannot read"),
    (None, "sub_zagros_a_elburz_a=replicating", "the goatnet declares no hub (goatnet_hub_site)"),
])
def test_away_from_the_hub_or_at_a_cut_off_hub_it_refuses_before_any_write(tmp_path, stand, hub, spock, shown):
    out = run(tmp_path, stand, hub=hub, spock=spock)
    text = out.stdout + out.stderr
    assert out.returncode != 0, text
    assert "GB-558" in text and shown in text, text
    assert "pat@example.org admin -> user" in text, "names each role it would have lowered"
    assert stand.writes == [], f"a refusal writes nothing: {stand.writes}"
    assert only_reads(tmp_path)


@needs_ansible
def test_at_the_hub_replicating_it_lowers(tmp_path, stand):
    out = run(tmp_path, stand, hub="zagros_a")
    assert out.returncode == 0, out.stdout + out.stderr
    assert [(m, p, b["role"]) for m, p, b in stand.writes] == [("PUT", "/api/users/nb-1", "user")], stand.writes


@needs_ansible
def test_one_site_with_no_hub_declared_lowers_as_before(tmp_path, stand):
    out = run(tmp_path, stand, hub=None, spock="fail")
    assert out.returncode == 0, out.stdout + out.stderr
    assert [(m, p) for m, p, _ in stand.writes] == [("PUT", "/api/users/nb-1")], stand.writes


@needs_ansible
def test_a_dry_run_away_from_the_hub_reads_and_writes_nothing(tmp_path, stand):
    out = run(tmp_path, stand, hub="elburz_a", apply=False)
    assert out.returncode == 0, out.stdout + out.stderr
    assert stand.writes == []
