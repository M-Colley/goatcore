#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --write-classes: the lab goatnet is born on goat_admin.

With a write class open, the joining site builds its portal (gate rows I3, I5),
which starts only once the hub's slot ranges reach its registry by replication.
The harness makes the goatnet one that may replicate its admin stores: born on
goat_admin (admin_stores_shared_database true before the founder's standup, ADR
1296 D1), and both sites name goat_admin in spock_mesh_databases with the sets
spock-mesh-peering's spock_mesh_goat_admin_database lists."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
PEERING = ROOT / "ops/ansible/roles/spock-mesh-peering/defaults/main.yml"


def text():
    return SCRIPT.read_text()


def flag_block():
    ls = text().splitlines()
    i = next(i for i, l in enumerate(ls) if "zz-vm-goat-admin.yml\" <<'EOF'" in l)
    start = next(j for j in range(i, 0, -1) if ls[j].startswith("if "))
    end = next(j for j in range(i, len(ls)) if ls[j] == "fi")
    return ls[start:end + 1]


def repl_value():
    """The YAML the harness adds to each site's spock_mesh_databases."""
    m = re.search(r"GOAT_ADMIN_REPL='\n(.*?)'\n", text(), re.S)
    assert m, "GOAT_ADMIN_REPL"
    return m.group(1)


class BornOnGoatAdmin(unittest.TestCase):
    def test_the_flag_is_written_only_with_a_write_class(self):
        self.assertEqual(flag_block()[0], 'if [ -n "$WRITE_CLASSES" ]; then')
        self.assertIn("admin_stores_shared_database: true", flag_block())

    def test_the_flag_is_in_the_founders_group_vars_before_its_standup(self):
        # Turning it on after a store has rows in its own database is refused
        # (GB-593), so it is there before the standup's first deploy.
        t = text()
        flag = t.index("${NET}_hosts/zz-vm-goat-admin.yml")
        self.assertLess(flag, t.index('step founder-to-10 "$TO10"'))

    def test_the_joining_site_takes_it_with_the_founders_group_vars(self):
        # The copy takes every file of the founder's group but vars.yml.
        t = text()
        copy = t.index('for f in ${NET}_hosts/*.yml; do [ \\"\\${f##*/}\\" = vars.yml ] || cp')
        self.assertLess(t.index("${NET}_hosts/zz-vm-goat-admin.yml"), copy)


class GoatAdminReplicates(unittest.TestCase):
    def entry(self):
        return yaml.safe_load(repl_value())[0]

    def test_it_is_empty_without_a_write_class(self):
        self.assertIn('GOAT_ADMIN_REPL=""\n    [ -z "$WRITE_CLASSES" ] || GOAT_ADMIN_REPL=', text())

    def test_both_sites_lists_carry_it(self):
        t = text()
        self.assertEqual(t.count('tables: "{{ spock_mesh_netbird_mgmt_tables }}"${GOAT_ADMIN_REPL}'), 2)
        # The founder's list is in a heredoc that expands it.
        self.assertIn('zz-vm-founder.yml" <<EOF\nspock_mesh_databases:', t)

    def test_the_database_and_its_sets_are_spelled_out(self):
        # The store roles and the NetBird class-5 check read the names and sets
        # without spock-mesh-peering's defaults, so neither is a template.
        e = self.entry()
        self.assertEqual(e["name"], "goat_admin")
        self.assertEqual(e["replication_sets"], ["portal_registry", "id_console"])
        self.assertEqual(e["repsets"], "{{ spock_mesh_goat_admin_database.repsets }}")

    def test_the_sets_are_the_peering_roles_own(self):
        d = yaml.safe_load(PEERING.read_text())
        self.assertIn("spock_mesh_goat_admin_database", d, "spock-mesh-peering names goat_admin's entry")
        ga = d["spock_mesh_goat_admin_database"]
        self.assertEqual(self.entry()["replication_sets"], ga["replication_sets"])
        self.assertEqual(self.entry()["replication_sets"], [r["name"] for r in ga["repsets"]])

    def test_the_lists_stay_yaml(self):
        # Each list as the harness writes it, with the value expanded.
        for head in ("spock_mesh_databases:\n  - name: netbird\n    replication_sets: [netbird_mgmt]\n    repset:\n"
                     "      name: netbird_mgmt\n      tables: \"{{ spock_mesh_netbird_mgmt_tables }}\"",):
            for v in ("", "\n" + repl_value()):
                names = [x["name"] for x in yaml.safe_load(head + v)["spock_mesh_databases"]]
                self.assertEqual(names, ["netbird"] + (["goat_admin"] if v else []))


if __name__ == "__main__":
    unittest.main()
