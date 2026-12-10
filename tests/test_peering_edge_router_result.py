"""Phase 12's edge result for a two-driver peering (ops/ansible/peering-zenoh-edge.yml).

With `peering_edge_router_result` (and `peering_edge_router_peering`), the edge router
play ends by writing what each edge host's router runs with to that file on the driver,
once, as `goatbuilder.phase12-edge/v2`: by edge host, whether the router runs, its
configuration's sha256, the sha256 of the leaf its partner-facing listener presents in a
TLS handshake (DER), and the sha256 of the inward leaf and partner CA files the
configuration names. The controller's import checks them against what it carried
(docs/design/federation-two-drivers.md). Without the variable the play writes nothing,
as with one driver.

Ported from the held branch's "feat(federate): a two-driver phase 12 installs the edge
router beside the edge's own keys", whose result named no host.

goat-zenoh-edge is a stand-in beside a copy of the play, and `docker` and `openssl` are
stand-ins on PATH, so the play's own tasks run unchanged and nothing needs root.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLAY = REPO / "ops/ansible/peering-zenoh-edge.yml"
STACK = "goat-zenoh-edge-xab"
DER = "the outward leaf, as DER"


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class EdgeRouterResult(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="peering-edge-router-result-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        self.running = self.tmp / "running"
        self.running.write_text("true")
        self.listening = self.tmp / "listening"
        self.listening.write_text(DER)
        self.stand_in("docker", f"[ \"$*\" = 'inspect -f {{{{.State.Running}}}} {STACK}' ] && "
                      f"{{ cat '{self.running}'; exit 0; }}")
        # s_client prints what the listener presented, then exits 1: the partner-facing
        # listener asks for a client certificate and this handshake offers none, so it
        # fails after the server's certificate was sent (openssl 3.5 s_client against
        # s_server -Verify 1). The partner's edge dials the listener's address and sends no
        # server name; given one such as the peering CN fed.xaa.xab.01, the edge router
        # answers with alert illegal parameter and sends no certificate, as this stand-in
        # does. x509 -outform DER passes a certificate on and, as openssl does, fails on
        # empty input.
        self.stand_in("openssl", "case \"$1\" in s_client) case \" $* \" in *' -servername '*) "
                      "echo 'alert illegal parameter' >&2; exit 1;; esac; "
                      f"[ -s '{self.listening}' ] && cat '{self.listening}'; exit 1;; "
                      "x509) in=$(cat); [ -n \"$in\" ] || exit 1; printf %s \"$in\"; exit 0;; esac")
        self.edge = self.tmp / "edge-host"
        tls = self.edge / "tls"
        tls.mkdir(parents=True)
        for name in ("peering-outward", "peering-inward", "partner-ca"):
            (tls / f"{name}.pem").write_text(f"-----BEGIN CERTIFICATE-----\n{name}\n-----END CERTIFICATE-----\n")
        (tls / "peering-outward-key.pem").write_text("-----BEGIN PRIVATE KEY-----\nedge's own\n-----END PRIVATE KEY-----\n")
        (self.edge / "config.json5").write_text("{ mode: 'router' }\n")
        here = self.tmp / "play"
        tasks = here / "roles" / "goat-zenoh-edge" / "tasks"
        tasks.mkdir(parents=True)
        (tasks / "main.yml").write_text("---\n- name: stand-in goat-zenoh-edge\n  ansible.builtin.debug:\n"
                                        "    msg: stand-in goat-zenoh-edge ran\n")
        # The play's first task includes goat-host-firewall's require.yml (GB-279).
        fw = here / "roles" / "goat-host-firewall" / "tasks"
        fw.mkdir(parents=True)
        (fw / "require.yml").write_text("---\n- name: stand-in goat-host-firewall require.yml\n"
                                        "  ansible.builtin.debug:\n    msg: stand-in goat-host-firewall ran\n")
        (here / "tasks").symlink_to(REPO / "ops/ansible/tasks")
        shutil.copy(PLAY, here / PLAY.name)
        self.play_path = here / PLAY.name

    def stand_in(self, name, body):
        p = self.bin / name
        p.write_text(f"#!/bin/sh\necho \"{name} $*\" >> '{self.calls}'\n{body}\n"
                     f"echo \"{name}: nothing answers $*\" >&2; exit 1\n")
        p.chmod(0o755)

    def play(self, result=None, peering="xab", hosts=("edge-1",), fail_on=None):
        inv = self.tmp / "inventory.ini"
        inv.write_text("[peering_edges]\n" + "".join(f"{h} ansible_connection=local\n" for h in hosts))
        tls = self.edge / "tls"
        extra = {
            "goat_zenoh_edge_stack": STACK,
            "goat_zenoh_edge_inward_cert": str(tls / "peering-inward.pem"),
            "goat_zenoh_edge_partner_ca_path": str(tls / "partner-ca.pem"),
            "goat_zenoh_edge_config_file": str(self.edge / "config.json5"),
            "goat_zenoh_edge_bind_address": "0.0.0.0",
            "goat_zenoh_edge_listen_port": 7448,
            "ansible_become": False,
            "ansible_python_interpreter": shutil.which("python3"),
        }
        if result:
            extra["peering_edge_router_result"] = str(result)
        if peering:
            extra["peering_edge_router_peering"] = peering
        if fail_on:
            # A host the stand-in role fails on writes no entry.
            (self.play_path.parent / "roles/goat-zenoh-edge/tasks/main.yml").write_text(
                "---\n- name: stand-in goat-zenoh-edge\n  ansible.builtin.fail:\n    msg: stand-in failed\n"
                f"  when: inventory_hostname == '{fail_on}'\n")
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_BECOME="0")
        return subprocess.run(
            ["ansible-playbook", "-i", str(inv), str(self.play_path), "-e", json.dumps(extra)],
            cwd=self.play_path.parent, env=env, capture_output=True, text=True, timeout=180,
        )

    def entry(self, **over):
        tls = self.edge / "tls"
        e = {
            "stack": STACK,
            "running": True,
            "config_sha256": sha(self.edge / "config.json5"),
            "presented": hashlib.sha256(DER.encode()).hexdigest(),
            "certificates": {
                "peering-inward": sha(tls / "peering-inward.pem"),
                "partner-ca": sha(tls / "partner-ca.pem"),
            },
        }
        e.update(over)
        return e

    def test_the_play_writes_what_each_edge_hosts_router_runs_with(self):
        result = self.tmp / "driver" / "handoff/12/edge.json"
        r = self.play(result, hosts=("edge-1", "edge-2"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stand-in goat-zenoh-edge ran", r.stdout)
        doc = json.loads(result.read_text())
        self.assertEqual(doc, {
            "schema": "goatbuilder.phase12-edge/v2",
            "peering": "xab",
            "side": "edge",
            "hosts": {"edge-1": self.entry(), "edge-2": self.entry()},
        })
        text = result.read_text()
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn("CERTIFICATE", text, "a file's contents left the edge, not only its digest")
        self.assertIn("openssl s_client -connect 127.0.0.1:7448", self.calls.read_text())

    def test_a_listener_that_asks_for_a_client_certificate_still_gives_its_leaf(self):
        # The handshake fails after the leaf is sent (s_client exits 1): the leaf is what
        # the listener presents, and it is recorded.
        result = self.tmp / "driver" / "handoff/12/edge.json"
        r = self.play(result)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        e = json.loads(result.read_text())["hosts"]["edge-1"]
        self.assertEqual(e["presented"], hashlib.sha256(DER.encode()).hexdigest())

    def test_a_stopped_router_a_missing_file_and_a_silent_listener_are_written_as_they_are(self):
        self.running.write_text("false")
        self.listening.write_text("")
        (self.edge / "tls" / "peering-inward.pem").unlink()
        result = self.tmp / "driver" / "handoff/12/edge.json"
        r = self.play(result)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        e = json.loads(result.read_text())["hosts"]["edge-1"]
        self.assertIs(e["running"], False)
        self.assertEqual(e["presented"], "")
        self.assertEqual(e["certificates"]["peering-inward"], "")

    def test_an_edge_host_with_no_entry_means_no_result(self):
        result = self.tmp / "driver" / "handoff/12/edge.json"
        r = self.play(result, hosts=("edge-1", "edge-2"), fail_on="edge-2")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertFalse(result.exists(), "a result was written without edge-2's entry")

    def test_without_the_result_variable_nothing_is_written_or_read(self):
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.assertNotIn("docker inspect", calls, "the play read the router for a result nobody asked for")
        self.assertNotIn("openssl", calls)
        self.assertFalse((self.tmp / "driver").exists())

    def test_a_result_without_its_peering_is_refused(self):
        result = self.tmp / "driver" / "handoff/12/edge.json"
        r = self.play(result, peering=None)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_edge_router_peering", r.stdout + r.stderr)
        self.assertFalse(result.exists())


if __name__ == "__main__":
    unittest.main()
