#!/usr/bin/env python3
"""A site's Spock wiring goes on while a peer site is down.

spock-mesh-peering and ory-narrow-repset reach every peer they wire, so a peer
that does not answer over SSH used to fail the whole run: a site could not be
added while any other site was down. The playbooks that apply those roles
(spock-mesh-wire.yml, site-bootstrap.yml Phase 7B) now ask each peer first and
wire only the peers that answer, naming each one that did not on a
goatbuilder-owed line. The tasks each play runs before the role run here,
unchanged, followed by the role's own peer walk (tasks/peer-sites.yml), against
an inventory whose peer zagros-c is a documentation address (RFC 5737) that no
machine answers.

The peer-side mirror goatbuilder runs on such a peer (spock-mesh-wire.yml and
spock-drift-watch.yml with spock_peer_owed_if_down) ends for that host with an
owed line instead of failing the join; without the variable it still fails.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
SSH = "ansible_ssh_common_args='-o ConnectTimeout=3 -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null'"
DOWN = f"ansible_host=192.0.2.10 {SSH}"
UP = "ansible_connection=local"


# zagros-c comes before zagros-b, so the peer that does not answer is asked
# first. ansible-core 2.22 reuses a delegated loop's local connection for the
# items after it, so a local peer asked before an SSH one would make the SSH one
# answer. A deployment's peers are all reached over SSH, which it does not reuse.
def inventory(b=UP, c=DOWN, founder=False):
    return f"""
[zagros_a_hosts]
here ansible_connection=local site_id=zagros-a goatnet_founder={str(founder).lower()} join_founder_site=zagros-b inter_site_spock_peers='["zagros-b","zagros-c"]'
[zagros_c_hosts]
peer_c {c} site_id=zagros-c inter_site_spock_peers='["zagros-a","zagros-b"]'
[zagros_b_hosts]
peer_b {b} site_id=zagros-b inter_site_spock_peers='["zagros-a","zagros-c"]'
[mgmt_hosts:children]
zagros_a_hosts
zagros_c_hosts
zagros_b_hosts
[mgmt_hosts:vars]
participates_in_spock=true
inter_site_spock_topology=explicit
ansible_python_interpreter=auto_silent
"""


SHOW = {"name": "show what the roles would wire", "ansible.builtin.debug": {"msg": (
    "WIRE={{ spock_mesh_target_peers | map(attribute='site_id') | join(',') }} "
    "ORY={{ ory_spock_explicit_peers | default(inter_site_spock_peers) | join(',') }} "
    "TOPO={{ spock_mesh_topology | default('unset') }}")}}
WALK = {"name": "the role's own peer walk", "ansible.builtin.include_role": {
    "name": "spock-mesh-peering", "tasks_from": "peer-sites.yml"}}


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def before(play, role):
    """The play's tasks before it applies `role`, less the forward-origins
    check (it reads Postgres; its own test covers a peer that does not answer),
    with each tasks/ include made absolute."""
    out = []
    for t in play["tasks"]:
        if (t.get("ansible.builtin.include_role") or t.get("ansible.builtin.import_role") or {}).get("name") == role:
            return out
        inc = t.get("ansible.builtin.include_role") or {}
        if inc.get("name") == "spock-forward-origins-check":
            continue
        t = dict(t)
        if str(t.get("ansible.builtin.include_tasks", "")).startswith("tasks/"):
            t["ansible.builtin.include_tasks"] = str(ANSIBLE / t["ansible.builtin.include_tasks"])
        out.append(t)
    raise AssertionError(f"the play never applies {role}")


def play_named(path, name):
    return next(p for p in yaml.safe_load(path.read_text()) if p.get("name") == name)


def run(case, inv, playbook, *extra):
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "inv.ini").write_text(inv)
        pb = playbook
        if not isinstance(playbook, Path):
            pb = Path(d) / "play.yml"
            pb.write_text(yaml.safe_dump(playbook))
        env = dict(os.environ, ANSIBLE_ROLES_PATH=str(ANSIBLE / "roles"), ANSIBLE_HOST_KEY_CHECKING="False",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        r = subprocess.run(["ansible-playbook", "-i", str(Path(d) / "inv.ini"), str(pb), *extra],
                           capture_output=True, text=True, timeout=300, env=env)
    return r.returncode, r.stdout + r.stderr


def shown(out, key):
    line = next(l for l in out.splitlines() if "WIRE=" in l)
    return dict(kv.split("=", 1) for kv in line.split('"msg": "')[1].rstrip('"').split())[key]


class WiringWithAPeerDown(unittest.TestCase):
    def wire(self, play, role="spock-mesh-peering", **inv):
        require_ansible_playbook(self)
        tasks = before(play, role) + [WALK, SHOW]
        return run(self, inventory(**inv), [{"hosts": "here", "gather_facts": False, "tasks": tasks}])

    def mesh_wire(self, **inv):
        return self.wire(yaml.safe_load((ANSIBLE / "spock-mesh-wire.yml").read_text())[0], **inv)

    def bootstrap(self, **inv):
        return self.wire(play_named(ANSIBLE / "site-bootstrap.yml",
                                    "site-bootstrap: inter-site Spock auto-mesh (when participates_in_spock + topology set)"), **inv)

    def test_spock_mesh_wire_wires_the_peer_that_answers_and_names_the_other_as_owed(self):
        rc, out = self.mesh_wire()
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(shown(out, "WIRE"), "zagros-b")
        self.assertEqual(shown(out, "ORY"), "zagros-b")
        self.assertIn("goatbuilder-owed: spock-mesh zagros-c not wired with zagros-a: peer_c did not answer over SSH", out)
        self.assertNotIn("goatbuilder-owed: spock-mesh zagros-b", out)

    def test_site_bootstrap_phase_7b_wires_the_peer_that_answers(self):
        rc, out = self.bootstrap()
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(shown(out, "WIRE"), "zagros-b")
        self.assertIn("goatbuilder-owed: spock-mesh zagros-c not wired with zagros-a", out)

    def test_every_peer_answering_changes_nothing(self):
        rc, out = self.mesh_wire(c=UP)
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(sorted(shown(out, "WIRE").split(",")), ["zagros-b", "zagros-c"])
        self.assertEqual(shown(out, "TOPO"), "unset")
        self.assertNotIn("goatbuilder-owed:", out)

    def test_a_joiner_none_of_whose_peers_answers_is_refused(self):
        rc, out = self.mesh_wire(b=DOWN.replace("192.0.2.10", "192.0.2.11"))
        self.assertNotEqual(rc, 0, out[-3000:])
        self.assertIn("none of its Spock peers answered over SSH", out)

    def test_a_founder_none_of_whose_peers_answers_wires_none(self):
        rc, out = self.mesh_wire(b=DOWN.replace("192.0.2.10", "192.0.2.11"), founder=True)
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(shown(out, "WIRE"), "")


class MirrorOnAPeerDown(unittest.TestCase):
    def test_spock_mesh_wire_on_a_peer_that_does_not_answer_ends_as_owed(self):
        require_ansible_playbook(self)
        rc, out = run(self, inventory(), ANSIBLE / "spock-mesh-wire.yml", "--limit", "peer_c",
                      "-e", '{"inter_site_spock_peers":["zagros-a"],"spock_peer_owed_if_down":true}')
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(out.count("goatbuilder-owed: spock-mesh-wire.yml on peer_c (zagros-c) not run"), 1, out[-3000:])

    def test_spock_mesh_wire_on_a_peer_that_does_not_answer_still_fails_without_the_variable(self):
        require_ansible_playbook(self)
        rc, out = run(self, inventory(), ANSIBLE / "spock-mesh-wire.yml", "--limit", "peer_c",
                      "-e", '{"inter_site_spock_peers":["zagros-a"]}')
        self.assertNotEqual(rc, 0, out[-3000:])
        self.assertNotIn("goatbuilder-owed: spock-mesh-wire.yml", out)

    def drift_watch(self, *extra):
        play = yaml.safe_load((ANSIBLE / "spock-drift-watch.yml").read_text())[0]
        tasks = before(play, "spock-drift-watch") + [
            {"name": "reaches the host", "ansible.builtin.command": "true", "changed_when": False}]
        return run(self, inventory(), [{"hosts": "all", "gather_facts": False, "tasks": tasks}], "--limit", "peer_c", *extra)

    def test_spock_drift_watch_on_a_peer_that_does_not_answer_ends_as_owed(self):
        require_ansible_playbook(self)
        rc, out = self.drift_watch("-e", "spock_peer_owed_if_down=true")
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn("goatbuilder-owed: spock-drift-watch.yml on peer_c (zagros-c) not run", out)
        self.assertNotIn("reaches the host", out)

    def test_spock_drift_watch_on_a_peer_that_does_not_answer_still_fails_without_the_variable(self):
        require_ansible_playbook(self)
        rc, out = self.drift_watch()
        self.assertNotEqual(rc, 0, out[-3000:])


if __name__ == "__main__":
    unittest.main()
