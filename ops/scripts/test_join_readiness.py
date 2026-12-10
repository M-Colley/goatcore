"""Tests for ops/scripts/join-readiness.py (join-node phase 0)."""
import importlib.util
import shutil
import sys
import tempfile
import textwrap
import unittest
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("join_readiness", HERE / "join-readiness.py")
jr = importlib.util.module_from_spec(spec)
sys.modules["join_readiness"] = jr
spec.loader.exec_module(jr)

Usage = namedtuple("Usage", "total used free")
PLENTY = lambda _p: Usage(0, 0, 50 * 1024 ** 3)  # noqa: E731

INVENTORY = textwrap.dedent("""\
    [alpha_hosts]
    alpha-core ansible_host=192.0.2.10 router_role=A
    [beta_hosts]
    beta-core ansible_host=192.0.2.20 router_role=A
    [gamma_hosts]
    gamma-core-a ansible_host=192.0.2.30 router_role=A
    gamma-core-b ansible_host=192.0.2.31 router_role=B
    [delta_hosts]
    """)

GAMMA_VARS = textwrap.dedent("""\
    site_id: gamma
    participates_in_spock: true
    goatnet_founder: false
    join_founder_site: alpha
    inter_site_spock_peers: [alpha, beta]
    intra_site_pair: true
    postgres_primary_app_name: core_a
    postgres_standby_app_name: core_b
    ory_spock_enabled: true
    spock_mesh_databases:
      - name: netbird
    cloudflare_api_token: "{{ lookup('env', 'CLOUDFLARE_API_TOKEN_X') }}"
    luks_enabled: true
    luks_passphrase_envvar: "{{ site_id_upper }}_{{ router_role | upper }}_LUKS_PASS"
    mesh_ip_a: "198.51.100.5"
    mesh_ip_b: ""
    goat_zenoh_connect_endpoints:
      - "tls/{{ hostvars['alpha-core'].mesh_ip_a }}:7447"
    """)
GAMMA_VARS_NO_DIAL = GAMMA_VARS.replace("goat_zenoh_connect_endpoints:\n  - \"tls/{{ hostvars['alpha-core'].mesh_ip_a }}:7447\"\n", "")
# The founder lists the joiner's router back by its mesh address (GB-508).
ALPHA_ZENOH = "site_id: alpha\ngoat_zenoh_connect_endpoints:\n  - \"tls/{{ hostvars['gamma-core-a'].mesh_ip_a }}:7447\"\n"

MANIFEST = textwrap.dedent("""\
    leaves:
      - name: router
        cn: goat-zenoh-router
        sans:
          - goat-zenoh-router
          - 198.51.100.5
          - 127.0.0.1
    """)

ENV = {
    "GAMMA_REPLICATOR_PASS": "x", "ALPHA_REPLICATOR_PASS": "x", "BETA_REPLICATOR_PASS": "x",
    "CLOUDFLARE_API_TOKEN_X": "x", "GAMMA_A_LUKS_PASS": "x",
}

# A joining site's obs machine, in a group of its own that is not a child of the
# site's group. Its line carries router_role=C, the site group's template would
# build GAMMA_C_LUKS_PASS from it; its group declares its own variable, and its
# host_vars entry reads it.
OBS_INVENTORY = INVENTORY + "[gamma_obs_hosts]\ngamma-obs-01 ansible_host=192.0.2.40 router_role=C\n"
OBS_VARS = "site_id: gamma\nluks_passphrase_envvar: GAMMA_OBS_A_LUKS_PASS\n"
OBS_HOST_VARS = textwrap.dedent("""\
    luks_installer_partitions:
      - name: root
        device: /dev/nvme0n1p3
        passphrase: "{{ lookup('env', luks_passphrase_envvar) | default('', true) }}"
    """)

# A peer's disk facts: a 4 GiB slot WAL cap and 100 GiB free under PGDATA. The
# run helper adds them to any fixture that does not state its own, so each test
# states only what it is about; the GB-585 tests state them.
DISK = "walcap|4294967296\npgfree|107374182400\n"
HEALTHY = "max|32\nslots|6\norigins|6\nsub|netbird|sub_beta_to_alpha|replicating|beta\n"


class Repo:
    def __init__(self, gvars=GAMMA_VARS, manifest=MANIFEST):
        self.dir = Path(tempfile.mkdtemp())
        gv = self.dir / "ops/ansible/group_vars/gamma_hosts"
        gv.mkdir(parents=True)
        (gv / "vars.yml").write_text(gvars)
        fv = self.dir / "ops/ansible/group_vars/alpha_hosts"
        fv.mkdir(parents=True)
        (fv / "zenoh.yml").write_text(ALPHA_ZENOH)
        if manifest is not None:
            m = self.dir / "ops/enrollment/manifests"
            m.mkdir(parents=True)
            (m / "gamma-certs.yaml").write_text(manifest)

    def run(self, env=ENV, facts=None, usage=PLENTY, node="gamma-core-a"):
        if facts is None:
            facts = {"alpha-core": {"stdout": HEALTHY}, "beta-core": {"stdout": HEALTHY}}
        facts = {h: (dict(f, stdout=f["stdout"] + DISK) if "stdout" in f and "walcap|" not in f["stdout"] and "pgfree|" not in f["stdout"] else f)
                 for h, f in facts.items()}
        return jr.evaluate(self.dir, "gamma", node, "core", env, self.dir / "state", facts, INVENTORY, usage)

    def close(self):
        shutil.rmtree(self.dir)


def codes(res):
    return [f.code for f in res.findings]


class ReadinessTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()

    def tearDown(self):
        self.repo.close()

    def test_a_ready_goatnet_passes(self):
        res = self.repo.run()
        self.assertEqual(codes(res), [], [f.text for f in res.findings])

    def test_a_peers_replicator_password_is_required(self):
        env = dict(ENV)
        del env["BETA_REPLICATOR_PASS"]
        res = self.repo.run(env=env)
        self.assertEqual(codes(res), ["GB-501"])
        self.assertIn("BETA_REPLICATOR_PASS", res.findings[0].text)

    def test_a_joiners_own_replicator_password_is_the_founders_until_phase_3_writes_it(self):
        # The replicator password is shared by every site: phase 3
        # (join-site-secrets.py) gives the joiner's name the founder's value, so
        # phase 0 takes the founder's in its place.
        env = dict(ENV)
        del env["GAMMA_REPLICATOR_PASS"]
        res = self.repo.run(env=env)
        self.assertEqual(codes(res), [], [f.text for f in res.findings])
        self.assertTrue(any("ALPHA_REPLICATOR_PASS" in o and "phase 3" in o for o in res.ok), res.ok)
        del env["ALPHA_REPLICATOR_PASS"]
        res = self.repo.run(env=env)
        self.assertEqual(codes(res), ["GB-501"], [f.text for f in res.findings])
        self.assertIn("ALPHA_REPLICATOR_PASS", res.findings[0].text)
        self.assertNotIn("GAMMA_REPLICATOR_PASS", res.findings[0].text)

    def test_an_unresolved_reference_is_not_a_value(self):
        env = dict(ENV, CLOUDFLARE_API_TOKEN_X="op://vault/item/field")
        res = self.repo.run(env=env)
        self.assertEqual(codes(res), ["GB-501"])
        self.assertIn("with-secrets", res.findings[0].text)

    def test_the_luks_variable_follows_the_nodes_router_role(self):
        env = dict(ENV)
        del env["GAMMA_A_LUKS_PASS"]
        res = self.repo.run(env=env)
        self.assertEqual(codes(res), ["GB-501"])
        self.assertIn("GAMMA_A_LUKS_PASS", res.findings[0].text)

    def run_obs(self, env, host_vars=None, obs_vars=OBS_VARS, inventory=OBS_INVENTORY):
        ov = self.repo.dir / "ops/ansible/group_vars/gamma_obs_hosts"
        ov.mkdir(parents=True, exist_ok=True)
        (ov / "vars.yml").write_text(obs_vars)
        if host_vars is not None:
            hv = self.repo.dir / "ops/ansible/host_vars"
            hv.mkdir(parents=True, exist_ok=True)
            (hv / "gamma-obs-01.yml").write_text(host_vars)
        return jr.evaluate(self.repo.dir, "gamma", "gamma-obs-01", "obs", env, self.repo.dir / "state", None, inventory, PLENTY)

    def test_an_obs_nodes_luks_variable_is_the_one_its_own_group_declares(self):
        # The obs group is not a child of the site's group: its own
        # luks_passphrase_envvar is what its host_vars entry reads, and the site
        # group's template filled with the node's router_role is named nowhere.
        env = {"GAMMA_OBS_A_LUKS_PASS": "x"}
        res = self.run_obs(env, host_vars=OBS_HOST_VARS)
        self.assertEqual(codes(res), [], [f.text for f in res.findings])
        self.assertTrue(any("GAMMA_OBS_A_LUKS_PASS" in o for o in res.ok), res.ok)
        res = self.run_obs({}, host_vars=OBS_HOST_VARS)
        self.assertEqual(codes(res), ["GB-501"], [f.text for f in res.findings])
        self.assertIn("GAMMA_OBS_A_LUKS_PASS", res.findings[0].text)
        self.assertNotIn("GAMMA_C_LUKS_PASS", res.findings[0].text)

    def test_an_entry_that_names_its_own_variable_is_read_by_that_name(self):
        hv = OBS_HOST_VARS.replace("lookup('env', luks_passphrase_envvar)", "lookup('env', 'GAMMA_OBS_DISK_PASS')")
        res = self.run_obs({"GAMMA_OBS_A_LUKS_PASS": "x"}, host_vars=hv)
        self.assertEqual(codes(res), ["GB-501"], [f.text for f in res.findings])
        self.assertIn("GAMMA_OBS_DISK_PASS", res.findings[0].text)
        res = self.run_obs({"GAMMA_OBS_DISK_PASS": "x"}, host_vars=hv)
        self.assertEqual(codes(res), [], [f.text for f in res.findings])

    def test_an_obs_node_with_no_luks_entry_needs_no_luks_variable(self):
        # The site group's luks_enabled does not reach a machine outside it.
        res = self.run_obs({})
        self.assertEqual(codes(res), [], [f.text for f in res.findings])

    def test_a_node_in_a_child_group_of_the_site_group_takes_its_luks_settings(self):
        inv = OBS_INVENTORY + "[gamma_hosts:children]\ngamma_obs_hosts\n"
        res = self.run_obs({}, obs_vars="site_id: gamma\n", inventory=inv)
        self.assertEqual(codes(res), ["GB-501"], [f.text for f in res.findings])
        self.assertIn("GAMMA_C_LUKS_PASS", res.findings[0].text)

    def test_a_core_pair_must_declare_its_app_names(self):
        self.repo.close()
        self.repo = Repo(gvars=GAMMA_VARS.replace("postgres_standby_app_name: core_b\n", ""))
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-502"])
        self.assertIn("postgres_standby_app_name", res.findings[0].text)

    def test_the_router_leaf_must_carry_a_declared_mesh_address(self):
        self.repo.close()
        self.repo = Repo(manifest=MANIFEST.replace("      - 198.51.100.5\n", "      - TBD_ROUTER_MESH_IP\n"))
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-503"])
        self.assertIn("198.51.100.5", res.findings[0].text)
        self.assertIn("TBD_ROUTER_MESH_IP", res.findings[0].text)
        self.assertIn("mint-site-certs.sh gamma --only router", res.findings[0].text)

    def test_tbd_before_enrolment_is_fine(self):
        self.repo.close()
        self.repo = Repo(gvars=GAMMA_VARS.replace('mesh_ip_a: "198.51.100.5"', 'mesh_ip_a: ""'), manifest=MANIFEST.replace("      - 198.51.100.5\n", "      - TBD_ROUTER_MESH_IP\n"))
        self.assertEqual(codes(self.repo.run()), [])

    def test_a_full_peer_is_refused_with_the_shipped_limit(self):
        full = "max|10\nslots|9\norigins|8\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": full}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-504"])
        self.assertIn("peer alpha", res.findings[0].text)
        self.assertIn("postgres_spock_image pin", res.findings[0].text)
        self.assertIn("postgres-spock-deploy.yml", res.findings[0].text)
        self.assertIn("Do not ALTER SYSTEM a primary", res.findings[0].text)

    def test_room_already_taken_by_this_site_counts(self):
        # A re-run: gamma's three subscriptions already exist on the peer.
        st = "max|10\nslots|10\norigins|10\n" + "".join(f"sub|{d}|s_{d}|replicating|gamma_a{'' if d == 'netbird' else '_' + d}\n" for d in ("netbird", "kratos", "hydra"))
        res = self.repo.run(facts={"alpha-core": {"stdout": st}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), [])

    def test_dead_state_is_refused_with_the_sql(self):
        st = HEALTHY + "lost|spk_netbird_old\nsub|kratos|ory_sub_delta_kratos_to_alpha_kratos|down|delta_kratos\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": st}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-505"])
        t = res.findings[0].text
        self.assertIn("pg_drop_replication_slot", t)
        self.assertIn("spock.sub_drop('ory_sub_delta_kratos_to_alpha_kratos')", t)

    def test_orphaned_origin_states_are_named_only_when_room_is_short(self):
        roomy = HEALTHY + "orphan|7915\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": roomy}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), [])
        self.assertTrue(any("7915" in l for l in res.ok))
        tight = "max|10\nslots|4\norigins|9\norphan|7915\norphan|40417\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": tight}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-504"])
        self.assertIn("40417", res.findings[0].text)

    def test_a_replicating_provider_outside_the_inventory_is_left_alone(self):
        st = HEALTHY + "sub|netbird|sub_remote_to_alpha|replicating|remote\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": st}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), [])

    def test_a_founder_that_does_not_answer_is_refused(self):
        res = self.repo.run(facts={"alpha-core": {"unreachable": True, "msg": "timed out"}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-506"])
        self.assertIn("timed out", res.findings[0].text)
        self.assertEqual(res.owed, [])

    def test_a_peer_besides_the_founder_that_does_not_answer_is_owed_not_refused(self):
        # Phase 13 wires the new site to the peers that answer and names this
        # one as owed (ops/ansible/tasks/spock-peers-owed.yml), so phase 0
        # does not stop the join for it.
        res = self.repo.run(facts={"alpha-core": {"stdout": HEALTHY}, "beta-core": {"unreachable": True, "msg": "timed out"}})
        self.assertEqual(codes(res), [])
        self.assertEqual(len(res.owed), 1)
        self.assertIn("peer beta (beta-core) did not answer", res.owed[0])

    def test_a_peer_besides_the_founder_that_answers_but_returns_nothing_is_still_refused(self):
        res = self.repo.run(facts={"alpha-core": {"stdout": HEALTHY}, "beta-core": {"stdout": "", "stderr": "psql: could not connect"}})
        self.assertEqual(codes(res), ["GB-506"])
        self.assertEqual(res.owed, [])

    def test_a_peer_short_of_disk_for_its_wal_cap_is_refused(self):
        # 4 GiB cap needs 8 GiB (twice the cap, and the 8 GiB floor); 6 GiB free is short.
        short = HEALTHY + "walcap|4294967296\npgfree|6442450944\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": short}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-585"])
        self.assertIn("needs 8 GiB", res.findings[0].text)

    def test_a_larger_cap_needs_twice_its_size(self):
        big = HEALTHY + "walcap|8589934592\npgfree|12884901888\n"  # 8 GiB cap, 12 GiB free, needs 16
        res = self.repo.run(facts={"alpha-core": {"stdout": big}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-585"])
        self.assertIn("needs 16 GiB", res.findings[0].text)

    def test_unread_disk_facts_are_refused(self):
        unread = HEALTHY + "walcap|4294967296\npgfree|\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": unread}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-585"])

    def test_an_unlimited_wal_cap_is_refused(self):
        unlimited = HEALTHY + "walcap|-1\npgfree|107374182400\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": unlimited}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-585"])

    def test_low_disk_is_refused(self):
        res = self.repo.run(usage=lambda _p: Usage(0, 0, 1 * 1024 ** 3))
        self.assertEqual(codes(res), ["GB-507"])

    def test_a_non_core_node_skips_the_spock_checks(self):
        res = jr.evaluate(self.repo.dir, "gamma", "gamma-obs", "obs", {}, self.repo.dir / "state", None, INVENTORY, PLENTY)
        self.assertEqual(codes(res), [])

    def test_provider_site_maps_pair_and_ory_nodes(self):
        declared = {"alpha", "gamma"}
        self.assertEqual(jr.provider_site("gamma_a_kratos", declared), "gamma")
        self.assertEqual(jr.provider_site("alpha_hydra", declared), "alpha")
        self.assertIsNone(jr.provider_site("delta", declared))

    def test_inventory_ignores_empty_groups(self):
        self.assertNotIn("delta", jr.declared_sites(jr.inventory_groups(INVENTORY)))

    def _peer_vars(self, group, text):
        d = self.repo.dir / "ops/ansible/group_vars" / group
        d.mkdir(parents=True, exist_ok=True)
        (d / "zenoh.yml").write_text(text)

    def test_a_dialled_site_without_router_endpoints_is_refused(self):
        self._peer_vars("gamma_hosts", 'goat_zenoh_connect_endpoints:\n  - "tls/192.0.2.10:7447"\n')
        self._peer_vars("alpha_hosts", "site_id: alpha\n")
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-508"])
        self.assertIn("group_vars/alpha_hosts/zenoh.yml", res.findings[0].text)
        self._peer_vars("alpha_hosts", 'site_id: alpha\ngoat_zenoh_connect_endpoints:\n  - "tls/192.0.2.30:7447"\n')
        self.assertEqual(codes(self.repo.run()), [])

    def test_a_joiner_whose_router_dials_no_site_is_refused(self):
        self.repo.close()
        self.repo = Repo(gvars=GAMMA_VARS_NO_DIAL)
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-602"])
        text = res.findings[0].text
        self.assertIn("group_vars/gamma_hosts/zenoh.yml", text)
        self.assertIn("goat_zenoh_connect_endpoints", text)
        self.assertIn("tls/{{ hostvars['alpha-core'].mesh_ip_a }}:7447", text, "names the founder router's mesh address to dial")
        self.assertIn("group_vars/alpha_hosts/zenoh.yml", text, "names where the founder lists the joiner back")
        self.assertIn("tls/{{ hostvars['gamma-core-a'].mesh_ip_a }}:7447", text, "by the joiner's mesh address")

    def test_a_router_named_by_its_mesh_address_is_a_dialled_site(self):
        # GB-508 reads a dial written as a reference to the other host's mesh_ip_a.
        self._peer_vars("alpha_hosts", "site_id: alpha\n")
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-508"])
        self.assertIn("group_vars/alpha_hosts/zenoh.yml", res.findings[0].text)

    def test_a_founder_running_join_readiness_owes_no_dial(self):
        self.repo.close()
        self.repo = Repo(gvars=GAMMA_VARS_NO_DIAL.replace("goatnet_founder: false\n", "goatnet_founder: true\n"))
        self.assertNotIn("GB-602", codes(self.repo.run()))

    def test_a_joiner_does_not_take_identity_from_spire(self):
        self._peer_vars("gamma_hosts", 'fabric_health_identity_source: "spire"\n')
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-509"])
        self._peer_vars("gamma_hosts", 'fabric_health_identity_source: "static"\n')
        self.assertEqual(codes(self.repo.run()), [])

    def test_gb509_names_the_file_that_sets_spire_when_a_later_file_wins(self):
        # Tutorial 2's joiner: "static" in fabric-health.yml, and the founder's
        # spire.yml copied beside it with "spire". spire.yml is read after
        # fabric-health.yml, so it wins, and the refusal names spire.yml.
        d = self.repo.dir / "ops/ansible/group_vars/gamma_hosts"
        d.mkdir(parents=True, exist_ok=True)
        (d / "fabric-health.yml").write_text('fabric_health_identity_source: "static"\n')
        (d / "spire.yml").write_text('fabric_health_identity_source: "spire"\n')
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-509"])
        text = res.findings[0].text
        self.assertIn("group_vars/gamma_hosts/spire.yml", text)
        self.assertNotIn("in group_vars/gamma_hosts/fabric-health.yml", text)
        (d / "spire.yml").write_text("spire_trust_domain: gamma.lan\n")
        self.assertEqual(codes(self.repo.run()), [])

    def test_a_member_group_without_rendered_pins_is_refused(self):
        # gamma_hosts is a member of a goatnet in the pins table, and generate-pins.py
        # never wrote its pins.yml: phase 5 would start the site's images with no pins.
        pins = self.repo.dir / "ops/pins"
        pins.mkdir(parents=True)
        (pins / "lite-pins.yaml").write_text("goatnets:\n  zagros:\n    members: [alpha_hosts, gamma_hosts]\n")
        res = self.repo.run()
        self.assertEqual(codes(res), ["GB-614"])
        self.assertIn("ops/ansible/group_vars/gamma_hosts/pins.yml", res.findings[0].text)
        self.assertIn("python3 ops/pins/generate-pins.py", res.findings[0].text)
        self.assertIn("ops/pins/lite-pins.yaml", res.findings[0].text)
        (self.repo.dir / "ops/ansible/group_vars/gamma_hosts/pins.yml").write_text("goat_zenoh_image: x\n")
        self.assertEqual(codes(self.repo.run()), [])

    def test_a_group_in_no_goatnets_members_is_not_this_check(self):
        # Membership is phase 3's preflight (GB-582); this check reads members only.
        pins = self.repo.dir / "ops/pins"
        pins.mkdir(parents=True)
        (pins / "fleet-pins.yaml").write_text("goatnets:\n  zagros:\n    members: [alpha_hosts]\ncomponents: {}\n")
        self.assertEqual(codes(self.repo.run()), [])

    def test_endpoint_host(self):
        self.assertEqual(jr.endpoint_host("tls/192.0.2.1:7447"), "192.0.2.1")
        self.assertEqual(jr.endpoint_host("tls/[2001:db8::1]:7447"), "2001:db8::1")
        self.assertEqual(jr.endpoint_host("tcp/zenoh.alpha.example:7447#iface=wt0"), "zenoh.alpha.example")

    def test_a_failed_read_says_why_and_never_a_credential(self):
        err = "psql: error: unrecognized configuration parameter\npassword=hunter2 host=x user=replicator\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": "", "stderr": err}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-506"])
        self.assertIn("unrecognized configuration parameter", res.findings[0].text)
        self.assertNotIn("hunter2", res.findings[0].text)

    def test_a_failed_subscription_read_is_not_no_subscriptions(self):
        res = self.repo.run(facts={"alpha-core": {"stdout": HEALTHY + "suberr|kratos\n"}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-506"])
        self.assertIn("kratos", res.findings[0].text)

    def nospock(self):
        return "".join(f"nospock|{db}\n" for db in ("netbird", "kratos", "hydra"))

    def founder_peers(self, peers):
        (self.repo.dir / "ops/ansible/group_vars/alpha_hosts/spock.yml").write_text(f"inter_site_spock_peers: {peers}\n")

    def test_a_founder_with_no_spock_node_and_no_other_peer_passes_and_says_so(self):
        # A goatlite founder has no Spock node until phase 13's mirror makes one.
        self.founder_peers(["gamma"])
        res = self.repo.run(facts={"alpha-core": {"stdout": "max|32\nslots|0\norigins|0\n" + self.nospock()}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), [], [f.text for f in res.findings])
        self.assertTrue(any("alpha" in o and "no Spock node yet" in o and "phase 13" in o for o in res.ok), res.ok)

    def test_a_founder_with_no_spock_node_that_lists_another_peer_is_refused(self):
        # A founder already federated with another site has lost its node: refused.
        self.founder_peers(["beta", "gamma"])
        res = self.repo.run(facts={"alpha-core": {"stdout": "max|32\nslots|0\norigins|0\n" + self.nospock()}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-506"], [f.text for f in res.findings])
        self.assertIn("no Spock node", res.findings[0].text)

    def test_a_peer_that_is_not_the_founder_with_no_spock_node_is_refused(self):
        # Only the founder-side mirror makes a node; phase 13 would stop at any other peer.
        self.founder_peers(["gamma"])
        res = self.repo.run(facts={"alpha-core": {"stdout": HEALTHY}, "beta-core": {"stdout": "max|32\nslots|0\norigins|0\n" + self.nospock()}})
        self.assertEqual(codes(res), ["GB-506"], [f.text for f in res.findings])
        self.assertIn("beta", res.findings[0].text)

    def test_a_failed_read_of_a_database_the_site_does_not_replicate_is_ignored(self):
        res = self.repo.run(facts={"alpha-core": {"stdout": HEALTHY + "suberr|other\n"}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), [])

    def test_a_printed_sub_drop_doubles_its_quotes(self):
        st = HEALTHY + "sub|netbird|it's_old|down|delta\n"
        res = self.repo.run(facts={"alpha-core": {"stdout": st}, "beta-core": {"stdout": HEALTHY}})
        self.assertEqual(codes(res), ["GB-505"])
        self.assertIn("spock.sub_drop('it''s_old')", res.findings[0].text)



class LockTest(unittest.TestCase):
    """Phase 0 reads the goatnet's mutation lock (ADR 1294) through the runner it is given."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)

    def run_with(self, code, text):
        seen = []

        def lock(group):
            seen.append(group)
            return code, text

        res = jr.evaluate(self.repo, "gamma-x", "node-x", "obs", {}, self.repo, None, "", usage=PLENTY, lock=lock)
        return res, seen

    def test_a_free_lock_passes_and_names_the_sites_group(self):
        res, seen = self.run_with(0, "goatnet zagros_net: not locked")
        self.assertEqual(seen, ["gamma_x_hosts"])
        self.assertFalse([f for f in res.findings if f.code in ("GB-510", "GB-517")])
        self.assertTrue(any("goatnet lock" in o for o in res.ok))

    def test_a_held_lock_is_gb_510(self):
        res, _ = self.run_with(3, "GB-510: goatnet zagros_net is locked by someone")
        self.assertEqual([f.code for f in res.findings if f.code.startswith("GB-51")], ["GB-510"])

    def test_an_unreadable_lock_is_gb_511(self):
        res, _ = self.run_with(4, "GB-517: the lock for goatnet zagros_net could not be read")
        self.assertEqual([f.code for f in res.findings if f.code.startswith("GB-51")], ["GB-517"])

    def test_no_runner_means_no_lock_check(self):
        res = jr.evaluate(self.repo, "gamma-x", "node-x", "obs", {}, self.repo, None, "", usage=PLENTY)
        self.assertFalse(any("goatnet lock" in o for o in res.ok))


def fake_play(d: Path, rc: int, out: str) -> str:
    """A stand-in for the run's ansible-preflight prefix: records its arguments, prints `out`, exits `rc`."""
    f = d / "play.sh"
    f.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" > {d}/args\ncat <<'OUT'\n{out}\nOUT\nexit {rc}\n")
    f.chmod(0o755)
    return str(f)


class MintHostTest(unittest.TestCase):
    """GBI-48: phase 10 mints a joiner node's setup key on the founder's first host,
    whatever the node's class, so phase 0 pings that host and stops when it does not answer."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def evaluate(self, mint_group, mint):
        return jr.evaluate(self.dir, "gamma-x", "node-x", "obs", {}, self.dir, None, "", usage=PLENTY, mint_group=mint_group, mint=mint)

    def test_an_unreachable_mint_host_is_gb_518(self):
        seen = []
        res = self.evaluate("alpha_hosts", lambda g: (seen.append(g), (False, "unreachable: timed out"))[1])
        self.assertEqual(seen, ["alpha_hosts"])
        self.assertEqual([f.code for f in res.findings], ["GB-518"])
        self.assertIn("alpha_hosts", res.findings[0].text)
        self.assertIn("timed out", res.findings[0].text)
        self.assertIn("--via door", res.findings[0].text)

    def test_a_mint_host_that_answers_passes(self):
        res = self.evaluate("alpha_hosts", lambda g: (True, ""))
        self.assertEqual(res.findings, [])
        self.assertTrue(any("first host of alpha_hosts answers" in o for o in res.ok), res.ok)

    def test_no_mint_group_pings_nothing(self):
        res = self.evaluate(None, lambda g: self.fail("pinged with no mint group"))
        self.assertEqual(res.findings, [])

    def test_the_ping_runs_the_mint_play_with_the_runs_prefix(self):
        play = fake_play(self.dir, 0, "ok: [alpha-core]\nPLAY RECAP\nalpha-core : ok=1 unreachable=0 failed=0")
        self.assertEqual(jr.run_mint_ping(play, "alpha_hosts", self.dir), (True, ""))
        args = (self.dir / "args").read_text().split("\n")
        self.assertEqual(args[:3], ["join-mint-host-answers.yml", "-e", '{"mint_group": "alpha_hosts"}'])

    def test_an_unreachable_host_is_named_with_ansibles_reason(self):
        out = 'fatal: [alpha-core]: UNREACHABLE! => {"changed": false, "msg": "Failed to connect to the host via ssh: Connection timed out", "unreachable": true}'
        ok, why = jr.run_mint_ping(fake_play(self.dir, 4, out), "alpha_hosts", self.dir)
        self.assertFalse(ok)
        self.assertEqual(why, "unreachable: Failed to connect to the host via ssh: Connection timed out")

    def test_a_group_with_no_host_is_not_an_answer(self):
        # ansible-playbook exits 0 when the pattern matches no host.
        ok, why = jr.run_mint_ping(fake_play(self.dir, 0, "[WARNING]: Could not match supplied host pattern, ignoring: alpha_hosts[0]\nskipping: no hosts matched"), "alpha_hosts", self.dir)
        self.assertFalse(ok)
        self.assertIn("no host in alpha_hosts", why)

    def test_a_refusal_of_the_prefix_is_shown(self):
        ok, why = jr.run_mint_ping(fake_play(self.dir, 1, "REFUSE: local trunk is behind origin/main"), "alpha_hosts", self.dir)
        self.assertFalse(ok)
        self.assertIn("REFUSE: local trunk is behind origin/main", why)

    def test_main_passes_the_mint_group_to_the_ping(self):
        import contextlib
        import io
        (self.dir / "ops/ansible").mkdir(parents=True)
        out = 'fatal: [alpha-core]: UNREACHABLE! => {"changed": false, "msg": "no route to host", "unreachable": true}'
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = jr.main(["gamma-x", "--node", "node-x", "--converge", "obs", "--state-dir", str(self.dir / "state"),
                          "--mint-group", "alpha_hosts", "--play", fake_play(self.dir, 4, out), "--repo", str(self.dir)])
        self.assertEqual(rc, 1)
        self.assertIn("GB-518: the first host of alpha_hosts was not reached from this machine (unreachable: no route to host)", buf.getvalue())

    def test_the_play_pings_the_first_host_of_the_group_only(self):
        import yaml
        play = yaml.safe_load((HERE.parent / "ansible/join-mint-host-answers.yml").read_text())
        self.assertEqual(len(play), 1)
        self.assertEqual(play[0]["hosts"], "{{ mint_group | default('__no_mint_group__') }}[0]")
        self.assertFalse(play[0]["gather_facts"])
        self.assertEqual([list(t)[1] for t in play[0]["tasks"]], ["ansible.builtin.ping"])


FAKE_DOCKER = """#!/usr/bin/env bash
# A stand-in for `docker exec <c> psql ... -d <db> ... -c <sql>` and `docker exec <c> df`.
db=""; sql=""
while [ $# -gt 0 ]; do
  case "$1" in
    -d) db="$2"; shift ;;
    -c) sql="$2"; shift ;;
    df) echo "Filesystem 1024-blocks Used Available"; echo "x 1 1 1048576"; exit 0 ;;
  esac
  shift
done
case "$db|$sql" in
  postgres*max_replication_slots*) echo "max|32" ;;
  postgres*data_directory*) echo "/var/lib/postgresql/data" ;;
  postgres*) ;;
  netbird?*pg_proc*) echo 1 ;;
  netbird?*public.goat_hub_authorized*) echo "admit|t" ;;
  *pg_extension*) case "$db" in kratos) echo 0 ;; *) echo 1 ;; esac ;;
  *spock.local_node*) case "$db" in netbird) echo 0 ;; *) echo 1 ;; esac ;;
  *sub_show_status*) echo "ERROR: current database is not configured as spock node" >&2; exit 1 ;;
esac
"""


class ReadinessPlayReadsEachDatabase(unittest.TestCase):
    """The readiness play's read, run against a stand-in docker: a database with no
    Spock extension, or with the extension and no Spock node yet, holds no
    subscription, dead or alive (a goatlite founder before phase 13 makes its
    node), and is not an unreadable one. Only a database with a node whose
    subscriptions cannot be read is."""

    def test_a_database_with_no_spock_node_is_not_an_unread_one(self):
        import os
        import subprocess
        import jinja2
        import yaml
        play = yaml.safe_load((HERE.parent / "ansible/join-readiness.yml").read_text())
        task = next(t for p in play for t in p.get("tasks", []) if "read slots" in t.get("name", ""))
        env = jinja2.Environment()
        env.filters["quote"] = __import__("shlex").quote
        script = env.from_string(task["ansible.builtin.shell"]).render(readiness_dbs=["netbird", "kratos", "hydra"])
        d = Path(tempfile.mkdtemp())
        try:
            (d / "docker").write_text(FAKE_DOCKER)
            (d / "docker").chmod(0o755)
            out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}).stdout
        finally:
            shutil.rmtree(d)
        self.assertIn("nospock|netbird", out)
        self.assertIn("nospock|kratos", out)
        self.assertIn("suberr|hydra", out, "a node whose subscriptions cannot be read is still unread")
        st = jr.parse_peer(out)
        self.assertEqual(st.suberr, ["hydra"])


class HubAdmitTest(unittest.TestCase):
    """GB-646 (ADR 1205 D9, ADR 1309): a site other than the hub joins once the hub
    has admitted it, read from the hub's netbird ledger, or once the hub already
    subscribes from it."""

    def run_hub(self, alpha_extra, hub="alpha_a"):
        repo = Repo(gvars=GAMMA_VARS + f"goatnet_hub_site: {hub}\n")
        try:
            return repo.run(facts={"alpha-core": {"stdout": HEALTHY + alpha_extra}, "beta-core": {"stdout": HEALTHY}})
        finally:
            repo.close()

    def test_a_site_the_hub_has_not_admitted_is_refused_with_the_command(self):
        res = self.run_hub("admit|f\n")
        self.assertEqual(codes(res), ["GB-646"])
        self.assertIn("gamma_a", res.findings[0].text)
        self.assertIn("goatbuilder admit-site <env> --site gamma --reason", res.findings[0].text)

    def test_a_site_the_hub_has_admitted_passes(self):
        res = self.run_hub("admit|t\n")
        self.assertEqual(codes(res), [], [f.text for f in res.findings])

    def test_a_site_the_hub_already_subscribes_from_needs_no_admit(self):
        res = self.run_hub("admit|f\nsub|netbird|sub_gamma_a_to_alpha_a|replicating|gamma_a\n")
        self.assertEqual(codes(res), [], [f.text for f in res.findings])

    def test_a_hub_without_the_function_is_refused(self):
        res = self.run_hub("admit|none\n")
        self.assertEqual(codes(res), ["GB-646"])
        self.assertIn("spock-hub-directives", res.findings[0].text)

    def test_a_hub_with_no_peer_yet_is_not_checked(self):
        # ADR 1311: the first join into a hub is not checked there; the hub has
        # no subscription in netbird, and no ledger to answer from.
        repo = Repo(gvars=GAMMA_VARS + "goatnet_hub_site: alpha_a\n")
        try:
            res = repo.run(facts={"alpha-core": {"stdout": "max|32\nslots|6\norigins|6\nadmit|none\n"}, "beta-core": {"stdout": HEALTHY}})
        finally:
            repo.close()
        self.assertNotIn("GB-646", codes(res), [f.text for f in res.findings])
        self.assertTrue(any("first join" in t for t in res.ok), res.ok)

    def test_an_unread_answer_is_refused(self):
        self.assertEqual(codes(self.run_hub("admiterr|netbird\n")), ["GB-646"])
        self.assertEqual(codes(self.run_hub("")), ["GB-646"])

    def test_the_hub_itself_is_not_checked(self):
        self.assertEqual(codes(self.run_hub("admit|f\n", hub="gamma_a")), [])

    def test_no_hub_named_is_not_checked(self):
        self.assertEqual(codes(Repo().run(facts={"alpha-core": {"stdout": HEALTHY + "admit|f\n"}, "beta-core": {"stdout": HEALTHY}})), [])

    def test_the_play_reads_the_admit_at_each_site(self):
        import os
        import subprocess
        import jinja2
        import yaml
        play = yaml.safe_load((HERE.parent / "ansible/join-readiness.yml").read_text())
        task = next(t for p in play for t in p.get("tasks", []) if "read slots" in t.get("name", ""))
        env = jinja2.Environment(autoescape=jinja2.select_autoescape(enabled_extensions=("html",), default_for_string=False))
        env.filters["quote"] = __import__("shlex").quote
        d = Path(tempfile.mkdtemp())
        try:
            (d / "docker").write_text(FAKE_DOCKER)
            (d / "docker").chmod(0o755)
            run = lambda **v: subprocess.run(["bash", "-c", env.from_string(task["ansible.builtin.shell"]).render(readiness_dbs=["netbird"], **v)],
                                             capture_output=True, text=True, env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}).stdout
            with_node, without = run(readiness_admit_node="gamma_a"), run()
        finally:
            shutil.rmtree(d)
        self.assertEqual(jr.parse_peer(with_node).admit, "t")
        self.assertNotIn("admit|", without)


if __name__ == "__main__":
    unittest.main()
