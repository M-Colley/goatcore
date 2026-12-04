"""A SPIRE agent-only node attests to its own site's server, its workload's entry is
parented to its agent, and the server's attestation port is published only where a
site declares it.

Every site runs its own SPIRE server (ADR 1164). A site's network-jump machine runs
an agent-only SPIRE node so its herd connector gets an SVID; that agent:
  - attests to the server join-node names for it (spire_agent_ca_holder), which must
    be another inventory host with the same site_id (tasks/agent-ca-holder.yml);
  - serves only entries parented to it, so the connector's entry names it in
    `parent_node` (tasks/entries.yml).
The server publishes its attestation port on loopback, on a LAN address the site
declares, or on its mesh address only with spire_server_bind_on_mesh, and never on
every interface (tasks/server-bind.yml).

Each case runs one task file with ansible-playbook on local inventory hosts; the
entries case uses a stand-in docker that keeps the server's entries.

Checked:
  - a named CA holder of the same site is taken; one of another site, one outside
    the inventory, or the node itself is refused; with none named, the play's
    spire_enabled host, as before;
  - an entry with parent_node is checked and created under that host's agent; one
    without it under this host's agent;
  - the port on loopback or a LAN address passes; on the mesh address only with the
    switch; the switch with another address, and 0.0.0.0, are refused.

Run: python3 -m pytest tests/test_spire_agent_only_site.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks"
TD = "zagros-b.zagros.lan"

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    state = os.environ["FAKE_SPIRE_STATE"]
    entries = json.load(open(state))
    def flag(n):
        return args[args.index(n) + 1] if n in args else None
    if "show" in args:
        n = sum(1 for e in entries if e["parent"] == flag("-parentID") and e["spiffe_id"] == flag("-spiffeID"))
        print(f"Found {n} entries" if n != 1 else "Found 1 entry")
    elif "create" in args:
        entries.append({"parent": flag("-parentID"), "spiffe_id": flag("-spiffeID")})
        json.dump(entries, open(state, "w"))
        print("Entry ID : x")
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class AgentOnlySite(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "inventory.ini").write_text(
            "[zagros_b_hosts]\nzagros-b-core-1 ansible_connection=local site_id=zagros-b spire_enabled=true\n"
            "[zagros_b_jump_hosts]\nzagros-b-jump-1 ansible_connection=local site_id=zagros-b\n"
            "zagros-b-jump-2 ansible_connection=local\n"
            "[zagros_hosts]\nmgmt-zagros-01 ansible_connection=local site_id=zagros\n")

    def play(self, hosts, tasks_file, vars_, env=None, limit=None, extra=None):
        p = self.tmp / "play.yml"
        p.write_text(textwrap.dedent(f"""\
            - hosts: {hosts}
              gather_facts: false
              vars: {json.dumps(vars_)}
              tasks:
                - ansible.builtin.import_tasks: {TASKS / tasks_file}
                - ansible.builtin.copy:
                    dest: {self.tmp}/out.json
                    content: "{{{{ {{'holder': spire_ca_holder | default('')}} | to_json }}}}"
                  when: "{json.dumps(tasks_file == 'agent-ca-holder.yml')} | bool"
            """))
        args = ["ansible-playbook", "-i", str(self.tmp / "inventory.ini"), str(p)] + (["-l", limit] if limit else [])
        args += ["-e", json.dumps(extra)] if extra else []
        r = subprocess.run(args, env=dict(os.environ, ANSIBLE_NOCOLOR="1", **(env or {})), capture_output=True, text=True)
        return r

    def holder(self, name, limit="zagros-b-jump-1", extra=None):
        r = self.play("all", "agent-ca-holder.yml", {"spire_agent_ca_holder": name}, limit=limit, extra=extra)
        out = self.tmp / "out.json"
        return r, (json.loads(out.read_text())["holder"] if r.returncode == 0 and out.exists() else None)

    def test_the_named_server_of_the_same_site_is_taken(self):
        r, h = self.holder("zagros-b-core-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(h, "zagros-b-core-1")

    def test_a_server_of_another_site_is_refused(self):
        r, _ = self.holder("mgmt-zagros-01")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("attests to its own site's SPIRE server", r.stdout)

    def test_the_site_join_node_names_is_compared_with_the_holders_own_site_id(self):
        # join-node names the node's site as spire_agent_site_id, an extra var
        # that sets no host's site_id, so the holder's own site_id is compared.
        r, h = self.holder("zagros-b-core-1", limit="zagros-b-jump-2", extra={"spire_agent_site_id": "zagros-b"})
        self.assertEqual((r.returncode, h), (0, "zagros-b-core-1"), r.stdout + r.stderr)
        for holder, site, node in (("mgmt-zagros-01", "zagros-b", "zagros-b-jump-2"),
                                   ("zagros-b-core-1", "zagros", "zagros-b-jump-2"),
                                   ("zagros-b-core-1", "zagros", "zagros-b-jump-1")):
            r, _ = self.holder(holder, limit=node, extra={"spire_agent_site_id": site})
            self.assertNotEqual(r.returncode, 0, (holder, site, node, r.stdout))
            self.assertIn("attests to its own site's SPIRE server", r.stdout)
        # Without it, a node with no site_id of its own names no site.
        r, _ = self.holder("zagros-b-core-1", limit="zagros-b-jump-2")
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_a_host_outside_the_inventory_or_the_node_itself_is_refused(self):
        for name in ("spire.elsewhere.example.org", "zagros-b-jump-1"):
            r, _ = self.holder(name)
            self.assertNotEqual(r.returncode, 0, (name, r.stdout))

    def test_with_none_named_the_plays_spire_enabled_host_as_before(self):
        r, h = self.holder("", limit="zagros-b-jump-1,zagros-b-core-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(h, "zagros-b-core-1")

    def test_an_entry_with_parent_node_is_parented_to_that_agent(self):
        (self.tmp / "bin").mkdir()
        (self.tmp / "bin/docker").write_text(STAND_IN)
        (self.tmp / "bin/docker").chmod(0o755)
        state = self.tmp / "state.json"
        state.write_text("[]")
        entries = [
            {"spiffe_id": "herd-connector", "cn_dns_name": "herd-connector-trial-peer", "parent_node": "zagros-b-jump-1",
             "selector": "docker:label:com.docker.compose.service:herd-connector-spiffe-helper"},
            {"spiffe_id": "fabric-health", "cn_dns_name": "fabric-health-trial-peer",
             "selector": "docker:label:com.docker.compose.service:fabric-health-spiffe-helper"},
        ]
        v = {"spire_bin_dir": "/opt/spire/bin", "spire_compose_dir": str(self.tmp), "spire_trust_domain": TD,
             "spire_agent_node_path": "agent/zagros-b-core-1", "spire_default_svid_ttl_seconds": 3600,
             "spire_registration_entries": entries}
        env = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "FAKE_SPIRE_STATE": str(state)}
        r = self.play("zagros-b-core-1", "entries.yml", v, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted((e["parent"], e["spiffe_id"]) for e in json.loads(state.read_text())), [
            (f"spiffe://{TD}/agent/zagros-b-core-1", f"spiffe://{TD}/fabric-health"),
            (f"spiffe://{TD}/agent/zagros-b-jump-1", f"spiffe://{TD}/herd-connector"),
        ])
        # A second run finds both under their parents and creates nothing.
        r = self.play("zagros-b-core-1", "entries.yml", v, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(json.loads(state.read_text())), 2)

    def bind(self, address, on_mesh, mesh="100.127.0.4"):
        return self.play("zagros-b-core-1", "server-bind.yml",
                         {"spire_server_bind_address": address, "spire_server_bind_on_mesh": on_mesh, "mesh_ip_a": mesh})

    def test_the_attestation_port_is_published_only_where_declared(self):
        for address, on_mesh, ok in (("127.0.0.1", False, True), ("192.0.2.20", False, True),
                                     ("100.127.0.4", True, True), ("100.127.0.4", False, False),
                                     ("192.0.2.20", True, False), ("0.0.0.0", False, False)):
            r = self.bind(address, on_mesh)
            self.assertEqual(r.returncode == 0, ok, (address, on_mesh, r.stdout[-600:]))

    def test_a_host_with_no_distinct_mesh_address_binds_its_lan_address_without_the_switch(self):
        # A goatlite's mesh_ip_a is its LAN address, outside NetBird's
        # 100.64.0.0/10: binding there without the switch is the LAN path. An
        # address in that range equal to mesh_ip_a still needs the switch.
        for address, on_mesh, ok in (("192.0.2.2", False, True), ("192.0.2.2", True, True),
                                     ("100.128.0.1", False, True), ("100.63.255.255", False, True),
                                     ("100.64.0.1", False, False), ("100.127.255.254", False, False),
                                     ("100.100.0.9", False, False)):
            r = self.bind(address, on_mesh, mesh=address)
            self.assertEqual(r.returncode == 0, ok, (address, on_mesh, r.stdout[-600:]))


if __name__ == "__main__":
    unittest.main()
