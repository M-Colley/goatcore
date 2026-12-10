"""Phase 11's edge result for a two-driver peering (ops/ansible/peering-wg.yml).

With `peering_transport_result` (and `peering_transport_peering`), the transport play
ends by reading the federation interface back and writing what it holds to that file
on the driver, as `goatbuilder.phase11-edge/v1`: the interface, each peer's public
key and allowed addresses, and the interface's addresses. The controller's import
checks it holds exactly the partner's key (docs/design/federation-two-drivers.md).
Without the variable the play writes nothing, as with one driver.

goat-peering-wg and goat-host-firewall are stand-ins beside a copy of the play, and
`wg` and `ip` are stand-ins on PATH, so the play's own tasks run unchanged and
nothing needs root.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLAY = REPO / "ops/ansible/peering-wg.yml"
PEER = "IyMPpu2aeZCSOARoJYe7VXyT+FDRzUwmsBx+9vTJ+uE="


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class TransportResult(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="peering-transport-result-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        self.stand_in("wg", "[ \"$*\" = 'show wg-fed9 allowed-ips' ] && "
                      f"{{ printf '%s\\t%s\\n' '{PEER}' '169.254.20.1/32'; exit 0; }}")
        self.stand_in("ip", "[ \"$*\" = '-o -4 addr show dev wg-fed9' ] && "
                      "{ echo '7: wg-fed9    inet 169.254.20.0/31 scope global wg-fed9\\       valid_lft forever'; exit 0; }")
        here = self.tmp / "play"
        for role in ("goat-peering-wg", "goat-host-firewall"):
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

    def play(self, result=None, hosts=("edge-1",)):
        inv = self.tmp / "inventory.ini"
        inv.write_text("[peering_edges]\n" + "".join(f"{h} ansible_connection=local\n" for h in hosts))
        extra = {
            "peering_wg_interface": "wg-fed9",
            "ansible_become": False,
            "ansible_python_interpreter": shutil.which("python3"),
        }
        if result:
            extra["peering_transport_result"] = str(result)
            extra["peering_transport_peering"] = "xab"
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_BECOME="0")
        return subprocess.run(
            ["ansible-playbook", "-i", str(inv), str(self.play_path), "-e", json.dumps(extra)],
            cwd=self.play_path.parent, env=env, capture_output=True, text=True, timeout=180,
        )

    def test_the_play_writes_what_the_interface_holds(self):
        result = self.tmp / "edge" / "handoff/11/edge.json"
        r = self.play(result)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stand-in goat-peering-wg ran", r.stdout)
        doc = json.loads(result.read_text())
        self.assertEqual(doc, {
            "schema": "goatbuilder.phase11-edge/v1",
            "peering": "xab",
            "side": "edge",
            "transport": "wireguard",
            "interface": "wg-fed9",
            "peers": [{"public_key": PEER, "allowed_ips": ["169.254.20.1/32"]}],
            "addresses": ["169.254.20.0/31"],
        })
        self.assertNotIn("PRIVATE", result.read_text())

    def test_without_the_result_variable_nothing_is_written_or_read(self):
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Fact gathering runs `ip` itself; only `wg` is the result's read.
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.assertNotIn("wg show", calls, "the play read the interface for a result nobody asked for")
        self.assertFalse((self.tmp / "edge").exists())

    def test_a_result_without_its_peering_is_refused(self):
        result = self.tmp / "edge" / "handoff/11/edge.json"
        inv = self.tmp / "inventory.ini"
        inv.write_text("[peering_edges]\nedge-1 ansible_connection=local\n")
        extra = {"peering_wg_interface": "wg-fed9", "ansible_become": False,
                 "ansible_python_interpreter": shutil.which("python3"),
                 "peering_transport_result": str(result)}
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1")
        r = subprocess.run(["ansible-playbook", "-i", str(inv), str(self.play_path), "-e", json.dumps(extra)],
                           cwd=self.play_path.parent, env=env, capture_output=True, text=True, timeout=180)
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
        self.assertNotIn("stand-in goat-peering-wg ran", r.stdout, "the role changed hosts before the refusal")


if __name__ == "__main__":
    unittest.main()
