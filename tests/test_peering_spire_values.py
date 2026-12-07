"""Phase 13's values half for a two-driver peering (ops/ansible/peering-spire.yml).

peering_spire_half=values runs on the controller at the hand-off's commit, before the
edge driver runs phase 13's edge half. It changes nothing and never reaches the edge
host: no facts are gathered and goatbuilder passes `ansible_connection=local`. It
writes, for each edge host, the values the edge half's tasks will use, as Ansible
itself reads them, to `peering_spire_values_result` on the driver as
`goatbuilder.phase13-values/v1`. goatbuilder's import compares the edge driver's result
with this answer, so neither side predicts how Ansible reads its variables
(docs/design/federation-two-drivers.md).

Each case below sets a value in a way Ansible honours (a line break Python splits on,
an executable inventory, a role dependency, an imported playbook, a templated default,
an ansible.cfg setting, ...) and checks that the answer holds the value Ansible reads.
The real play and role run against a copy of their layout. `ssh` is a stand-in on PATH
that records any call, and the edge host's address answers nothing (RFC 5737).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "ops/ansible"
EDGE = ("edge-1 ansible_host=192.0.2.10 ansible_connection=ssh "
        "ansible_ssh_common_args='-o ConnectTimeout=2 -o BatchMode=yes'")


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class SpireValues(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="peering-spire-values-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        ssh = self.bin / "ssh"
        ssh.write_text(f"#!/bin/sh\necho \"ssh $*\" >> '{self.calls}'\nexit 255\n")
        ssh.chmod(0o755)
        self.root = self.tmp / "ansible"
        self.root.mkdir()
        shutil.copy(ANSIBLE / "peering-spire.yml", self.root / "peering-spire.yml")
        (self.root / "tasks").symlink_to(ANSIBLE / "tasks")
        shutil.copytree(ANSIBLE / "roles/goat-peering-spire", self.root / "roles/goat-peering-spire")
        self.write("inventory/peering-edges.ini",
                   f"[hello-ally_edge]\n{EDGE}\n\n[peering_edges:children]\nhello-ally_edge\n")
        self.write("group_vars/hello-ally_edge.yml", "peering_spire_enabled: true\n")
        # What phase 9 rendered for the edge group, which the play reads with include_vars.
        self.work = self.tmp / "work"
        rendered = self.work / "applied/ops/ansible/group_vars/hello-ally_edge/federation-xab.yml"
        rendered.parent.mkdir(parents=True)
        rendered.write_text("peering_spire_partner_id: xab\npeering_spire_local_link_ip: 169.254.10.0\n"
                            "goat_peering_remote_link_ip: 169.254.10.1\n")
        self.write("group_vars/peering_edges.yml", "peering_spire_server_addr: 198.51.100.5\n")
        self.result = self.tmp / "driver" / "handoff/13/values.json"

    def write(self, rel, text, mode=0o644):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(mode)

    def values(self, inventories=("inventory/peering-edges.ini",), local=True):
        """The values half as goatbuilder runs it: the edge command's inventories and
        limit, each value its own -e, and ansible_connection=local (unless `local` is
        false, to test the play's own guard alone)."""
        argv = ["ansible-playbook"]
        for i in inventories:
            argv += ["-i", i]
        argv += ["--limit", "hello-ally_edge", "-e", "fed_edge_group=hello-ally_edge",
                 "-e", f"fed_work={self.work}", "-e", "peering_spire_half=values",
                 "-e", f"peering_spire_values_result={self.result}"]
        if local:
            argv += ["-e", "ansible_connection=local"]
        argv.append("peering-spire.yml")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
        env.update(PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0",
                   ANSIBLE_HOST_KEY_CHECKING="0")
        r = subprocess.run(argv, cwd=self.root, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("UNREACHABLE", r.stdout, "the values half reached the edge host")
        self.assertFalse(self.calls.exists(), "the values half ran ssh: " +
                         (self.calls.read_text() if self.calls.exists() else ""))
        return json.loads(self.result.read_text())

    def port(self, doc, host="edge-1"):
        return doc["hosts"][host]["in_listen"].rsplit(":", 1)[1]

    def test_the_values_half_writes_what_ansible_reads_and_never_reaches_the_edge(self):
        doc = self.values()
        self.assertEqual(doc, {
            "schema": "goatbuilder.phase13-values/v1",
            "hosts": {"edge-1": {
                "enabled": True,
                "partner": "xab",
                "in_listen": "169.254.10.0:8443",
                "outbound_listen": "",
                "outbound_port": "18443",
                "in_target": "198.51.100.5:8444",
                "out_target": "169.254.10.1:8443",
            }},
        })

    def test_the_play_gathers_no_facts_in_the_values_half(self):
        # One guard alone: without ansible_connection=local, the edge host's ssh
        # connection stands, and only the play gathering no facts keeps ssh away.
        self.assertEqual(self.port(self.values(local=False)), "8443")

    def test_ansible_connection_local_alone_keeps_the_values_half_off_the_edge(self):
        # The other guard alone: a copy of the play that gathers facts (as this
        # user, never with become), reached only through ansible_connection=local.
        play = (self.root / "peering-spire.yml").read_text()
        gathers = play.replace("  gather_facts: \"{{ (peering_spire_half | default('both')) not in ['core', 'values'] }}\"\n",
                               "  gather_facts: true\n", 1).replace("  become: true\n", "  become: false\n", 1)
        self.assertEqual(gathers.count("gather_facts: true"), 1)
        self.assertIn("  become: false\n", gathers)
        self.write("peering-spire.yml", gathers)
        self.assertEqual(self.port(self.values()), "8443")

    def test_a_host_vars_target_is_what_ansible_reads(self):
        # The forwards' targets are read as Ansible reads them too: a host_vars value
        # outranks the group's and the rendered default.
        self.write("host_vars/edge-1.yml", "peering_spire_server_addr: 198.51.100.6\n"
                   "peering_spire_remote_link_ip: 169.254.10.3\n")
        e = self.values()["hosts"]["edge-1"]
        self.assertEqual((e["in_target"], e["out_target"]), ("198.51.100.6:8444", "169.254.10.3:8443"))

    def test_the_inbound_target_follows_the_port_spire_publishes_its_bundle_endpoint_on(self):
        # The inbound forward carries the partner's fetch to the host port roles/spire
        # publishes the bundle endpoint on (spire_federation_bundle_host_port), not to
        # the link's bundle port: the listen side stays on peering_spire_bundle_port.
        self.write("group_vars/all.yml", 'spire_federation_bundle_host_port: "9444"\n')
        e = self.values()["hosts"]["edge-1"]
        self.assertEqual((e["in_listen"], e["in_target"]), ("169.254.10.0:8443", "198.51.100.5:9444"))

    def test_spire_off_is_written_as_off(self):
        self.write("group_vars/hello-ally_edge.yml", "peering_spire_enabled: false\n")
        self.assertEqual(self.values()["hosts"], {"edge-1": {"enabled": False}})

    def test_b1_a_line_break_python_splits_on_in_the_inventory(self):
        self.write("inventory/peering-edges.ini",
                   f"[hello-ally_edge]\n{EDGE}\n\n[peering_edges:children]\nhello-ally_edge\n\n"
                   "[peering_edges:vars]\nfoo=1\rpeering_spire_bundle_port=9443\n")
        self.assertEqual(self.port(self.values()), "9443")

    def test_b2_an_executable_inventory(self):
        inv = {"hello-ally_edge": {"hosts": ["edge-1"]}, "peering_edges": {"children": ["hello-ally_edge"]},
               "_meta": {"hostvars": {"edge-1": {"ansible_host": "192.0.2.10", "peering_spire_bundle_port": 9443}}}}
        self.write("inventory/peering-edges.ini",
                   f"#!/bin/sh\n[ \"$1\" = --list ] && echo '{json.dumps(inv)}' || echo '{{}}'\n", mode=0o755)
        self.assertEqual(self.port(self.values()), "9443")

    def test_b3_two_edge_hosts_that_read_different_values(self):
        self.write("inventory/peering-edges.ini",
                   f"[hello-ally_edge]\n{EDGE}\n{EDGE.replace('edge-1', 'edge-2')}\n\n"
                   "[peering_edges:children]\nhello-ally_edge\n")
        self.write("host_vars/edge-2.yml", "peering_spire_bundle_port: 8443\n")
        self.write("group_vars/hello-ally_edge/p.yml", "peering_spire_bundle_port: 9443\n")
        self.write("group_vars/hello-ally_edge/on.yml", "peering_spire_enabled: true\n")
        (self.root / "group_vars/hello-ally_edge.yml").unlink()
        doc = self.values()
        self.assertEqual((self.port(doc, "edge-1"), self.port(doc, "edge-2")), ("9443", "8443"))

    def test_b4_an_inventory_file_the_edge_command_does_not_pass(self):
        self.write("inventory/peering-other.ini", "[x:children]\nhello-ally_edge\n")
        self.write("group_vars/x.yml", "peering_spire_bundle_port: 8443\n")
        self.write("group_vars/all.yml", "peering_spire_bundle_port: 9443\n")
        self.assertEqual(self.port(self.values()), "9443")

    def test_b5_a_dependency_of_the_role(self):
        meta = self.root / "roles/goat-peering-spire/meta/main.yml"
        meta.write_text(meta.read_text() + "dependencies:\n  - role: dep\n")
        self.write("roles/dep/vars/main.yml", "peering_spire_bundle_port: 9443\n")
        self.write("roles/dep/tasks/main.yml", "---\n[]\n")
        self.assertEqual(self.port(self.values()), "9443")

    def test_b6_an_imported_playbook(self):
        play = (self.root / "peering-spire.yml").read_text()
        other = play.replace("  hosts: peering_edges\n", "  hosts: peering_edges\n  vars:\n    peering_spire_bundle_port: 9443\n", 1)
        self.assertNotEqual(other, play)
        self.write("other.yml", other)
        self.write("peering-spire.yml", "---\n- import_playbook: other.yml\n")
        self.assertEqual(self.port(self.values()), "9443")

    def test_b7_a_templated_default(self):
        (self.root / "group_vars/hello-ally_edge.yml").unlink()
        defaults = self.root / "roles/goat-peering-spire/defaults/main.yml"
        text = defaults.read_text()
        self.assertIn("peering_spire_enabled: false\n", text)
        defaults.write_text(text.replace("peering_spire_enabled: false\n", "peering_spire_enabled: \"{{ true }}\"\n"))
        self.assertTrue(self.values()["hosts"]["edge-1"]["enabled"])

    def test_b8_an_ansible_cfg_beside_the_play(self):
        self.write("ansible.cfg", "[defaults]\nyaml_valid_extensions = .yml, .yaml, .json, .txt\n")
        self.write("group_vars/all.txt", "peering_spire_bundle_port: 9443\n")
        self.assertEqual(self.port(self.values()), "9443")

    def test_s1_a_port_yaml_1_1_reads_as_text(self):
        self.write("group_vars/hello-ally_edge.yml", "peering_spire_enabled: true\npeering_spire_bundle_port: 0o20373\n")
        self.assertEqual(self.port(self.values()), "0o20373")


if __name__ == "__main__":
    unittest.main()
