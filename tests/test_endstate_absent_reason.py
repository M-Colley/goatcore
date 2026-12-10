#!/usr/bin/env python3
"""The end-state model words why a service is absent at a site, and names a gap as a gap.

`goatbuilder join-node` prints, for a joining site, each gap the model names
and each service the site turns off (docs/design/goatbuilder.md, `join-node`
part (d)); the grade reads the same fields, so the plan and the grade cannot
disagree. A service the site turns off reads its flag. Every site is declared to
run every service (ADR 1165, gate group I): an admin surface a joining site
does not run yet is a gap, "declared, not yet built at this site", with the
gate rows that close it, never an absence by design. The same surface turned
off at a founder reads its flag only."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("endstate", ROOT / "ops/goatbuilder/endstate/endstate.py")
ENDSTATE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ENDSTATE)

ADMIN_GAP = {"row": "I1, I4", "why": "an admin surface cannot be turned on at a second site before its store is at the multi-writer schema and its write class is switched on there"}
PORTAL_REPLICATION_GAP = {"row": "I4", "why": "the portal at a joining site starts only once the hub's slot ranges reach its registry, and the registry joins a Spock replication set only at ADR 1165 step 6 (goat-zenoh-portal-store refuses one before then)"}
ADMIN_GAP_TEXT = "declared, not yet built at this site: " + ADMIN_GAP["why"] + " (gate row I1, I4)"


def model(vars_text):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        gv = root / "ops/ansible/group_vars/zagros_b_hosts"
        gv.mkdir(parents=True)
        (gv / "vars.yml").write_text(vars_text)
        return ENDSTATE.model("zagros-b", root)


JOINER = "goatnet_founder: false\njoin_founder_site: zagros\nisitup_enabled: false\nid_admin_console_enabled: false\n"


class AbsentReason(unittest.TestCase):
    def test_a_flag_off_reads_its_flag(self):
        s = model(JOINER)["services"]["isitup"]
        self.assertIs(s["present"], False)
        self.assertEqual(s["reason"], "`isitup_enabled` is false in group_vars")

    def test_an_admin_surface_at_a_joiner_is_a_named_gap(self):
        m = model(JOINER)["services"]
        for svc in ("id-admin-console", "netbird-dashboard"):
            self.assertIs(m[svc]["present"], True, svc)
            self.assertEqual(m[svc]["gap"], ADMIN_GAP, svc)
            self.assertIsNone(m[svc]["reason"], svc)

    def test_an_open_write_class_closes_the_admin_surface_gaps(self):
        # The goatnet opens a write class (design island-mode-multi-writer.md
        # §9.2): the admin-write guard installs the surfaces at every site that
        # declares its name, and join-node builds them, so none is a gap.
        joiner = "goatnet_founder: false\njoin_founder_site: zagros\nisland_write_classes: [1]\n"
        m = model(joiner)["services"]
        for svc in ("id-admin-console", "onboard-runner"):
            self.assertIsNone(m[svc]["gap"], svc)
            self.assertIs(m[svc]["present"], True, svc)
        # The portal also waits on its registry's replication: a joining
        # site's portal starts only once the hub's slot ranges reach it
        # (island-mode-multi-writer.md, version 6), and the registry is in no
        # replication set until ADR 1165 step 6.
        self.assertEqual(m["portal"]["gap"], PORTAL_REPLICATION_GAP)
        replicated = joiner + "spock_mesh_databases:\n  - name: portal_registry\n    replication_sets: [portal_registry]\n"
        self.assertIsNone(model(replicated)["services"]["portal"]["gap"])
        # The NetBird dashboard gates no write by class, so it stays at the
        # admin writer: still a gap at a joining site.
        self.assertEqual(m["netbird-dashboard"]["gap"], ADMIN_GAP)

    def test_an_empty_write_class_list_leaves_the_gaps(self):
        m = model(JOINER + "island_write_classes: []\n")["services"]
        for svc in ("portal", "id-admin-console", "onboard-runner"):
            self.assertEqual(m[svc]["gap"], ADMIN_GAP, svc)

    def test_a_surface_the_site_turns_off_stays_off_when_a_class_opens(self):
        s = model(JOINER + "island_write_classes: [1, 2]\n")["services"]["id-admin-console"]
        self.assertIsNone(s["gap"])
        self.assertIs(s["present"], False)
        self.assertEqual(s["reason"], "`id_admin_console_enabled` is false in group_vars")

    def test_a_portal_at_the_founder_waits_on_nothing(self):
        m = model("island_write_classes: [1]\n")["services"]
        self.assertIsNone(m["portal"]["gap"])

    def test_a_gap_that_waits_on_replication_names_its_own_row(self):
        w = {"database": "db", "row": "I4", "why": "r"}
        spec = {"gap": {"row": "I1, I4", "why": "w", "opens": "island_write_classes", "waits_on_replication": w}}
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, {"island_write_classes": [1]}), {"row": "I4", "why": "r"})
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, {}), {"row": "I1, I4", "why": "w"}, "no class open: the write-class gap")
        on = {"island_write_classes": [1], "spock_mesh_databases": [{"name": "db"}]}
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, on))
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, dict(on, spock_mesh_databases="db")), {"row": "I4", "why": "r"}, "not a list")

    def test_a_store_in_the_shared_database_waits_on_that_database(self):
        # ADR 1296: with admin_stores_shared_database true the portal's store
        # is a schema of goat_admin, so goat_admin replicating closes the gap
        # and portal_registry, which such a goatnet never has, does not.
        w = {"database": "portal_registry", "shared_database": "goat_admin", "row": "I4", "why": "r"}
        spec = {"gap": {"row": "I1, I4", "why": "w", "opens": "island_write_classes", "waits_on_replication": w}}
        shared = {"island_write_classes": [1], "admin_stores_shared_database": True}
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, dict(shared, spock_mesh_databases=[{"name": "goat_admin"}])))
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, dict(shared, spock_mesh_databases=[{"name": "portal_registry"}])),
                         {"row": "I4", "why": "r"}, "the old database replicating does not close it")
        old = {"island_write_classes": [1], "spock_mesh_databases": [{"name": "portal_registry"}]}
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, old), "flag unset: the old database, as before")
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, dict(old, admin_stores_shared_database=False,
                                                              spock_mesh_databases=[{"name": "goat_admin"}])),
                         {"row": "I4", "why": "r"}, "flag false: goat_admin replicating does not close it")

    def test_the_catalog_portal_gap_follows_the_shared_database(self):
        joiner = JOINER + "site_id: zagros-b\nisland_write_classes: [1]\nadmin_stores_shared_database: true\n"
        self.assertIsNotNone(model(joiner)["services"]["portal"]["gap"])
        s = model(joiner + "spock_mesh_databases: [{name: goat_admin}]\n")["services"]["portal"]
        self.assertIsNone(s["gap"])

    def test_a_gap_opens_only_with_the_write_class_switch(self):
        spec = {"gap": {"row": "I1, I4", "why": "w", "opens": "island_write_classes"}}
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, {"island_write_classes": [3]}))
        self.assertEqual(ENDSTATE.gap_at(spec, [], True, {"island_write_classes": "1"}), {"row": "I1, I4", "why": "w"})
        other = {"gap": {"row": "I3", "why": "w"}}
        self.assertEqual(ENDSTATE.gap_at(other, [], True, {"island_write_classes": [1]}), {"row": "I3", "why": "w"})

    def test_a_read_only_dashboard_closes_the_dashboard_gap_at_a_joiner(self):
        # A joining site that runs the read-only dashboard
        # (netbird_dashboard_read_only; mesh-change-control.md §2) builds the
        # dashboard alone: no admin dashboard and no oauth2-proxy, its own
        # client netbird-dashboard-<site_id> written at the hub.
        s = model(JOINER + "site_id: zagros-b\nnetbird_dashboard_read_only: true\n")["services"]["netbird-dashboard"]
        self.assertIsNone(s["gap"])
        self.assertIs(s["present"], True)
        self.assertEqual(s["containers"], ["dashboard"])
        self.assertEqual([sf["id"] for sf in s["surfaces"]], ["dashboard"])
        self.assertEqual(s["oidc_clients"], ["netbird-dashboard-zagros-b"])

    def test_a_joiner_that_is_not_the_hub_expects_its_surfaces_clients_from_the_hub(self):
        # join-node writes each OIDC-gated surface's client at the goatnet's
        # hub under <surface>-<site_id> (site-oidc-client-at-hub.yml); the
        # model expects that id there, never the founder path's.
        on = ("site_id: zagros-b\nisitup_enabled: true\nconsistency_console_enabled: true\n"
              "relay_health_enabled: true\ncompliance_proxy_enabled: true\n")
        joiner = "goatnet_founder: false\njoin_founder_site: zagros\n" + on
        want = {"isitup": ["isitup-zagros-b"], "consistency-console": ["consistency-console-zagros-b"],
                "relay-health": ["relay-health-zagros-b"], "compliance-proxy": ["compliance-proxy-zagros-b"]}
        for hub in ("goatnet_hub_site: zagros\n", ""):
            with self.subTest(hub=hub):
                m = model(joiner + hub)["services"]
                self.assertEqual({k: m[k]["oidc_clients"] for k in want}, want)
        # The hub, joined or founding, and a founder keep the ids standup writes.
        founder_path = {"isitup": ["isitup"], "consistency-console": ["consistency-console"],
                        "relay-health": ["oauth2-proxy-relay-health"], "compliance-proxy": []}
        for vars_text in (joiner + "goatnet_hub_site: zagros_b\n",
                          joiner + "intra_site_pair: true\ngoatnet_hub_site: zagros_b_a\n",
                          on + "goatnet_hub_site: zagros\n", on):
            with self.subTest(vars_text=vars_text):
                m = model(vars_text)["services"]
                self.assertEqual({k: m[k]["oidc_clients"] for k in founder_path}, founder_path)

    def test_a_joiner_without_the_read_only_flag_keeps_the_dashboard_gap(self):
        for flag in ("", "netbird_dashboard_read_only: false\n"):
            with self.subTest(flag=flag):
                s = model(JOINER + flag)["services"]["netbird-dashboard"]
                self.assertEqual(s["gap"], ADMIN_GAP)
                self.assertIn("dashboard-admin", s["containers"])

    def test_the_read_only_flag_is_no_presence_vote_at_a_founder(self):
        s = model("netbird_dashboard_read_only: false\n")["services"]["netbird-dashboard"]
        self.assertIs(s["present"], True)
        self.assertIsNone(s["gap"])
        self.assertIn("dashboard-admin", s["containers"])

    def test_a_gap_closes_with_its_site_switch_only_when_it_is_true(self):
        spec = {"gap": {"row": "I1, I4", "why": "w", "closes_with": "x_read_only", "containers": ["c"]}}
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, {"x_read_only": True}))
        self.assertIsNone(ENDSTATE.gap_at(spec, [], True, {"x_read_only": "true"}))
        for v in ({}, {"x_read_only": False}, {"x_read_only": "no"}):
            with self.subTest(v=v):
                self.assertEqual(ENDSTATE.gap_at(spec, [], True, v), {"row": "I1, I4", "why": "w"})

    def test_the_grade_reads_a_gap_as_a_gap_never_na(self):
        g = ENDSTATE.grade(model(JOINER), {"hosts": {}}, None)
        row = next(r for r in g["services"] if r["service"] == "id-admin-console")
        self.assertEqual(row["presence"]["status"], "GAP")
        self.assertEqual(row["presence"]["why"], ADMIN_GAP_TEXT)
        self.assertNotIn("active", row, "a gap has nothing built to check")

    def test_a_founder_that_turns_an_admin_surface_off_reads_the_flag_only(self):
        s = model("isitup_enabled: false\nid_admin_console_enabled: false\n")["services"]["id-admin-console"]
        self.assertIs(s["present"], False)
        self.assertEqual(s["reason"], "`id_admin_console_enabled` is false in group_vars")

    def test_a_present_service_has_no_reason(self):
        s = model(JOINER.replace("isitup_enabled: false", "isitup_enabled: true"))["services"]["isitup"]
        self.assertIs(s["present"], True)
        self.assertIsNone(s["reason"])

    def test_the_grade_reads_the_same_reason(self):
        m = model(JOINER)
        g = ENDSTATE.grade(m, {"hosts": {}}, None)
        row = next(r for r in g["services"] if r["service"] == "isitup")
        self.assertEqual(row["presence"]["status"], "N/A")
        self.assertEqual(row["presence"]["why"], "declared absent: `isitup_enabled` is false in group_vars")


if __name__ == "__main__":
    sys.exit(unittest.main())
