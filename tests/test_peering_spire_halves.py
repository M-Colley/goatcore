"""Phase 13's two halves for a two-driver peering (ops/ansible/peering-spire.yml).

peering_spire_half=edge (the edge driver) runs the forwards on the edge and nothing on
our SPIRE server host, and with `peering_spire_result` writes what the forwards hold on
each edge host to that file on the driver, once, as `goatbuilder.phase13-edge/v2`. peering_spire_half=core (the
controller) runs only the tasks delegated to our SPIRE server host and never reaches
the edge host: it gathers no facts there, and it is told where the edge listens for our
server (`peering_spire_outbound_listen`, from the edge result). Unset, the play runs
both, as with one driver (docs/design/federation-two-drivers.md).

The real play and role run. The host each half must not reach is an address nothing
answers on (RFC 5737), so a task that reached it would fail the play. `docker`,
`systemctl` and `ip` are stand-ins on PATH. The edge half runs in check mode, so no unit
file is written and nothing needs root.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLAY = REPO / "ops/ansible/peering-spire.yml"
BUNDLE = '{"keys":[{"use":"x509-svid","kty":"EC","crv":"P-256","x":"QUJD","y":"QUJD"}]}'


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class SpireHalves(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="peering-spire-halves-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        held = self.tmp / "held"
        # What `docker port spire-server` answers: by default the bundle endpoint,
        # published where the inbound forward dials it (GB-638).
        self.published = self.tmp / "published"
        self.published.write_text("8081/tcp -> 127.0.0.1:8083\n8443/tcp -> 198.51.100.5:8444\n")
        # docker exec [-i] <container> <bin> bundle|federation ...; docker port <container>
        self.stand_in("docker", f"""
case "$*" in
  "port "*) cat '{self.published}'; exit 0 ;;
  *"bundle list"*"-format pem"*) [ -f '{held}' ] && {{ echo '-----BEGIN CERTIFICATE-----'; exit 0; }}; exit 1 ;;
  *"bundle list"*) [ -f '{held}' ] && {{ cat '{held}'; exit 0; }}; echo 'no such bundle' >&2; exit 1 ;;
  *"bundle set"*) cat > '{held}'; exit 0 ;;
  *"federation show"*) exit 1 ;;
  *"federation create"*|*"federation update"*) exit 0 ;;
esac""")
        self.stand_in("systemctl", """
case "$1" in
  is-active) echo active; exit 0 ;;
  show) for a; do u=$a; done
        printf 'Id=%s\\nLoadState=loaded\\nActiveState=active\\nSubState=listening\\nUnitFileState=enabled\\n' "$u"; exit 0 ;;
  *) exit 0 ;;
esac""")
        self.stand_in("ip", "exit 1")
        # `ss` on our SPIRE server host: what listens on the bundle port, by default
        # nothing (the published port above is docker's).
        self.listening = self.tmp / "listening"
        self.listening.write_text("")
        self.stand_in("ss", f"cat '{self.listening}'; exit 0")
        self.work = self.tmp / "work"
        self.work.mkdir()
        (self.work / "theirs.spiffe-bundle").write_text(BUNDLE)
        here = self.tmp / "play"
        here.mkdir()
        for d in ("tasks", "roles"):
            (here / d).symlink_to(REPO / "ops/ansible" / d)
        shutil.copy(PLAY, here / PLAY.name)
        self.play_path = here / PLAY.name

    def stand_in(self, name, body):
        p = self.bin / name
        p.write_text(f"#!/bin/sh\necho \"{name} $*\" >> '{self.calls}'\n{body}\n"
                     f"echo \"{name}: nothing answers $*\" >&2; exit 1\n")
        p.chmod(0o755)

    def play(self, half, extra=None, check=False, edge_local=True, more_edges=""):
        # The edge is this machine for the edge half; for the core half it is an
        # address nothing answers on, and our SPIRE server host is this machine.
        inv = self.tmp / "inventory.ini"
        edge = ("edge-1 ansible_connection=local" if edge_local else
                "edge-1 ansible_host=192.0.2.1 ansible_connection=ssh "
                "ansible_ssh_common_args='-o ConnectTimeout=2 -o BatchMode=yes'")
        spire = ("spire-1 ansible_host=192.0.2.2 ansible_connection=ssh "
                 "ansible_ssh_common_args='-o ConnectTimeout=2 -o BatchMode=yes'" if edge_local else
                 "spire-1 ansible_connection=local")
        inv.write_text(f"[peering_edges]\n{edge}\n{more_edges}[spire]\n{spire}\n")
        v = {
            "peering_spire_enabled": True,
            "peering_spire_server_host": "spire-1",
            "peering_spire_server_addr": "198.51.100.5",
            "peering_spire_partner_trust_domain": "spiffe://xab.example.org",
            "peering_spire_local_link_ip": "169.254.20.0",
            "peering_spire_remote_link_ip": "169.254.20.1",
            "peering_spire_partner_id": "xab",
            "peering_wg_extra_ports": [8443],
            "fed_work": str(self.work),
            "ansible_become": False,
            "ansible_python_interpreter": shutil.which("python3"),
        }
        if half:
            v["peering_spire_half"] = half
        v.update(extra or {})
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_BECOME="0",
                   ANSIBLE_HOST_KEY_CHECKING="0")
        argv = ["ansible-playbook", "-i", str(inv), str(self.play_path), "-e", json.dumps(v)]
        if check:
            argv.append("--check")
        return subprocess.run(argv, cwd=self.play_path.parent, env=env, capture_output=True,
                              text=True, timeout=300)

    def calls_of(self, name):
        if not self.calls.exists():
            return []
        return [c for c in self.calls.read_text().splitlines() if c.startswith(name + " ")]

    def test_the_core_half_runs_on_our_spire_server_host_alone(self):
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("UNREACHABLE", r.stdout, "the core half reached the edge host")
        docker = "\n".join(self.calls_of("docker"))
        self.assertIn("bundle set", docker)
        self.assertIn("federation create", docker)
        self.assertIn("-bundleEndpointURL https://192.0.2.10:18443", docker)
        self.assertEqual(self.calls_of("systemctl"), [], "the core half touched a forward")

    def test_the_core_half_refuses_when_our_server_publishes_no_bundle_endpoint(self):
        # A goatlite's SPIRE server, deployed with spire_federation_enabled: false,
        # publishes its admin port alone: the inbound forward would dial nothing, and
        # phase 14's spire/refresh would fail on both sides (GB-638).
        self.published.write_text("8081/tcp -> 127.0.0.1:8083\n")
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        out = r.stdout + r.stderr
        self.assertIn("GB-638", out)
        self.assertIn("198.51.100.5:8444", out)
        for line in ("spire_federation_enabled: true", "spire_federation_publish_bundle_endpoint: true",
                     'spire_federation_bundle_host_bind: "{{ mesh_ip_a }}"',
                     "goatbuilder standup <env> --site <env> --from 9 --to 9"):
            self.assertIn(line, out)
        docker = "\n".join(self.calls_of("docker"))
        self.assertNotIn("federation create", docker, "declared the relationship before refusing")
        self.assertNotIn("bundle set", docker, "imported a bundle before refusing")

    def test_the_bundle_endpoint_on_another_address_is_refused(self):
        self.published.write_text("8443/tcp -> 192.0.2.99:8444\n")
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("GB-638", r.stdout + r.stderr)

    def test_the_bundle_endpoint_on_every_address_is_where_the_forward_dials(self):
        self.published.write_text("8443/tcp -> 0.0.0.0:8444\n8443/tcp -> [::]:8444\n")
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_server_on_the_host_network_listening_there_passes(self):
        # spire-server with --network host publishes nothing through docker: its own
        # socket on the bundle port is the endpoint.
        self.published.write_text("")
        self.listening.write_text("LISTEN 0      4096   198.51.100.5:8444      0.0.0.0:*\n")
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_socket_on_another_port_is_not_the_endpoint(self):
        self.published.write_text("")
        self.listening.write_text("LISTEN 0      4096   198.51.100.5:18444      0.0.0.0:*\n")
        r = self.play("core", {"peering_spire_outbound_listen": "192.0.2.10"}, edge_local=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("GB-638", r.stdout + r.stderr)

    def test_the_core_half_needs_the_address_the_edge_listens_on(self):
        r = self.play("core", edge_local=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_spire_outbound_listen", r.stdout + r.stderr)
        self.assertNotIn("UNREACHABLE", r.stdout, "the core half reached the edge host")
        self.assertEqual(self.calls_of("docker"), [], "the core half acted before refusing")

    def test_the_edge_half_runs_the_forwards_and_writes_its_result(self):
        result = self.tmp / "driver" / "handoff/13/edge.json"
        r = self.play("edge", {"peering_spire_outbound_listen": "192.0.2.10",
                               "peering_spire_result": str(result),
                               "peering_spire_peering": "hello-ally"}, check=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("UNREACHABLE", r.stdout, "the edge half reached our SPIRE server host")
        self.assertEqual(self.calls_of("docker"), [], "the edge half ran a SPIRE server task")
        self.assertIn("forward units", r.stdout)
        doc = json.loads(result.read_text())
        self.assertEqual(doc, {
            "schema": "goatbuilder.phase13-edge/v2",
            "peering": "hello-ally",
            "side": "edge",
            "hosts": {"edge-1": self.entry("8443")},
        })

    @staticmethod
    def entry(port):
        return {
            "enabled": True,
            "partner": "xab",
            "outbound_listen": "192.0.2.10",
            "forwards": {
                "in": {"unit": "goat-peering-bundle-in-xab.socket", "listen": f"169.254.20.0:{port}",
                       "target": "198.51.100.5:8444", "active": True},
                "out": {"unit": "goat-peering-bundle-out-xab.socket", "listen": "192.0.2.10:18443",
                        "target": f"169.254.20.1:{port}", "active": True},
            },
        }

    def test_the_edge_result_names_each_edge_host_with_what_its_forwards_hold(self):
        # Every edge host writes into the one result: each its own entry, so edge
        # hosts that read different values show as different entries.
        result = self.tmp / "driver" / "handoff/13/edge.json"
        r = self.play("edge", {"peering_spire_outbound_listen": "192.0.2.10",
                               "peering_spire_result": str(result),
                               "peering_spire_peering": "hello-ally",
                               "peering_wg_extra_ports": [8443, 9443]}, check=True,
                      more_edges="edge-2 ansible_connection=local peering_spire_bundle_port=9443\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(result.read_text())
        self.assertEqual(doc["hosts"], {"edge-1": self.entry("8443"), "edge-2": self.entry("9443")})

    def test_an_edge_host_the_play_could_not_reach_is_named_and_no_result_is_written(self):
        # edge-2 is unreachable (a stand-in ssh that fails): the play fails, and the
        # result is not written for the hosts that remained.
        self.stand_in("ssh", "exit 255")
        result = self.tmp / "driver" / "handoff/13/edge.json"
        r = self.play("edge", {"peering_spire_outbound_listen": "192.0.2.10",
                               "peering_spire_result": str(result),
                               "peering_spire_peering": "hello-ally"}, check=True,
                      more_edges="edge-2 ansible_host=192.0.2.77 ansible_connection=ssh\n")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("the edge hosts edge-2 wrote no phase 13 entry", r.stdout + r.stderr)
        self.assertFalse(result.exists(), "a result was written without edge-2")

    def test_an_edge_with_spire_off_writes_that_it_is_off(self):
        result = self.tmp / "driver" / "handoff/13/edge.json"
        r = self.play("edge", {"peering_spire_enabled": False, "peering_spire_result": str(result),
                               "peering_spire_peering": "hello-ally"}, check=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(result.read_text()), {
            "schema": "goatbuilder.phase13-edge/v2", "peering": "hello-ally", "side": "edge",
            "hosts": {"edge-1": {"enabled": False}},
        })

    def test_a_half_that_is_neither_is_refused(self):
        r = self.play("both-ish", {"peering_spire_outbound_listen": "192.0.2.10"})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_spire_half", r.stdout + r.stderr)
        self.assertEqual(self.calls_of("docker"), [])


if __name__ == "__main__":
    unittest.main()
