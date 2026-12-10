"""Phase 11's edge result for a two-driver peering over ipsec-fips (ops/ansible/peering-edge.yml).

With `peering_transport_result` (and `peering_transport_peering`), the IPsec play ends by
reading back what the edge holds and writing it to that file on the driver, as
`goatbuilder.phase11-edge/v1` with transport `ipsec-fips`: the link's interface and whether
its service is active, the two peering identities, our leaf's subject common name, sha256
and certificate (PEM, so the controller can check it against our IPsec CA), the partner
CA's sha256, and the interface's addresses. Only public material is
read: the certificates' subjects and fingerprints, never the key. The controller's import
checks it against the agreement (docs/design/federation-two-drivers.md). Without the
variable the play writes nothing, as with one driver.

goat-peering-edge and goat-host-firewall are stand-ins beside a copy of the play, and
`systemctl`, `ip` and `openssl` are stand-ins on PATH, so the play's own tasks run
unchanged and nothing needs root.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLAY = REPO / "ops/ansible/peering-edge.yml"
LEAF = "11" * 32
CA = "22" * 32
# Our leaf certificate as `openssl x509 -outform PEM` prints it (public; a stand-in body).
# The result holds it trimmed, with no final line break.
LEAF_PEM = "-----BEGIN CERTIFICATE-----\nTUlJQm91cmxlYWY=\n-----END CERTIFICATE-----\n"


def colons(hexdigits):
    return ":".join(hexdigits[i:i + 2] for i in range(0, len(hexdigits), 2)).upper()


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class EdgeTransportResult(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="peering-edge-transport-result-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        self.cert = self.tmp / "swanctl/x509/xab-cert.pem"
        self.ca = self.tmp / "swanctl/x509ca/xab-partner-ca.pem"
        self.service("active", 0)
        self.stand_in("ip", "[ \"$*\" = '-o -4 addr show dev ipsec-xab' ] && "
                      "{ echo '9: ipsec-xab    inet 169.254.10.0/31 scope global ipsec-xab\\       valid_lft forever'; exit 0; }")
        self.stand_in("openssl", "\n".join([
            f"[ \"$*\" = 'x509 -in {self.cert} -noout -subject -nameopt RFC2253' ] && "
            "{ echo 'subject=CN=fed.xaa.xab.01,O=xaa'; exit 0; }",
            f"[ \"$*\" = 'x509 -in {self.cert} -noout -fingerprint -sha256' ] && "
            f"{{ echo 'sha256 Fingerprint={colons(LEAF)}'; exit 0; }}",
            f"[ \"$*\" = 'x509 -in {self.cert} -outform PEM' ] && "
            f"{{ printf '%s' '{LEAF_PEM}'; exit 0; }}",
            f"[ \"$*\" = 'x509 -in {self.ca} -noout -fingerprint -sha256' ] && "
            f"{{ echo 'SHA256 Fingerprint={colons(CA)}'; exit 0; }}",
        ]))
        here = self.tmp / "play"
        for role in ("goat-peering-edge", "goat-host-firewall"):
            tasks = here / "roles" / role / "tasks"
            tasks.mkdir(parents=True)
            for name in ("main.yml", "off.yml", "require.yml"):
                (tasks / name).write_text(
                    f"---\n- name: stand-in {role} {name}\n  ansible.builtin.debug:\n    msg: stand-in {role} ran\n")
        (here / "tasks").symlink_to(REPO / "ops/ansible/tasks")
        shutil.copy(PLAY, here / PLAY.name)
        self.play_path = here / PLAY.name

    def stand_in(self, name, body):
        p = self.bin / name
        p.write_text(f"#!/bin/sh\necho \"{name} $*\" >> '{self.calls}'\n{body}\n"
                     f"echo \"{name}: nothing answers $*\" >&2; exit 1\n")
        p.chmod(0o755)

    def service(self, state, rc):
        self.stand_in("systemctl", "[ \"$*\" = 'is-active goat-peering-link@xab.service' ] && "
                      f"{{ echo {state}; exit {rc}; }}")

    def play(self, result=None, hosts=("edge-1",), peering="hello-ally"):
        inv = self.tmp / "inventory.ini"
        inv.write_text("[peering_edges]\n" + "".join(f"{h} ansible_connection=local\n" for h in hosts))
        # The values the real role's defaults and the edge group declare.
        extra = {
            "peering_edge_name": "xab",
            "peering_edge_link_ifname": "ipsec-xab",
            "peering_edge_local_id": "fed.xaa.xab.01",
            "peering_edge_remote_id": "fed.xab.xaa.01",
            "peering_edge_cert_path": str(self.cert),
            "peering_edge_key_path": str(self.tmp / "swanctl/private/xab-key.pem"),
            "peering_edge_remote_ca_path": str(self.ca),
            "ansible_become": False,
            "ansible_python_interpreter": shutil.which("python3"),
        }
        if result:
            extra["peering_transport_result"] = str(result)
            if peering:
                extra["peering_transport_peering"] = peering
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_BECOME="0")
        return subprocess.run(
            ["ansible-playbook", "-i", str(inv), str(self.play_path), "-e", json.dumps(extra)],
            cwd=self.play_path.parent, env=env, capture_output=True, text=True, timeout=180,
        )

    def test_the_play_writes_what_the_edge_holds(self):
        result = self.tmp / "edge" / "handoff/11/edge.json"
        r = self.play(result)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stand-in goat-peering-edge ran", r.stdout)
        doc = json.loads(result.read_text())
        self.assertEqual(doc, {
            "schema": "goatbuilder.phase11-edge/v1",
            "peering": "hello-ally",
            "side": "edge",
            "transport": "ipsec-fips",
            "interface": "ipsec-xab",
            "link_service": {"unit": "goat-peering-link@xab.service", "active": True},
            "local_id": "fed.xaa.xab.01",
            "remote_id": "fed.xab.xaa.01",
            "leaf": {"subject_cn": "fed.xaa.xab.01", "sha256": LEAF, "pem": LEAF_PEM.strip()},
            "partner_ca": {"sha256": CA},
            "addresses": ["169.254.10.0/31"],
        })
        calls = self.calls.read_text()
        self.assertNotIn("xab-key.pem", calls, "the result read the private key")

    def test_a_link_service_that_is_not_active_is_written_as_such(self):
        # The import refuses it; the play reports what it found.
        self.service("inactive", 3)
        result = self.tmp / "edge" / "handoff/11/edge.json"
        r = self.play(result)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(result.read_text())
        self.assertEqual(doc["link_service"], {"unit": "goat-peering-link@xab.service", "active": False})

    def test_without_the_result_variable_nothing_is_written_or_read(self):
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Fact gathering runs `ip` and `systemctl --version` itself; only `openssl x509`
        # and `systemctl is-active` are the result's reads.
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.assertNotIn("openssl x509", calls, "the play read the certificates for a result nobody asked for")
        self.assertNotIn("systemctl is-active", calls)
        self.assertFalse((self.tmp / "edge").exists())

    def test_a_result_without_its_peering_is_refused(self):
        result = self.tmp / "edge" / "handoff/11/edge.json"
        r = self.play(result, peering=None)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_transport_peering", r.stdout + r.stderr)
        self.assertFalse(result.exists())

    def test_a_result_for_more_than_one_host_is_refused(self):
        # One driver-side file per run: two hosts would each write it, and the last would win.
        result = self.tmp / "edge" / "handoff/11/edge.json"
        r = self.play(result, hosts=("edge-1", "edge-2"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("exactly one host", r.stdout + r.stderr)
        self.assertFalse(result.exists())
        self.assertNotIn("stand-in goat-peering-edge ran", r.stdout, "the role changed hosts before the refusal")


if __name__ == "__main__":
    unittest.main()
