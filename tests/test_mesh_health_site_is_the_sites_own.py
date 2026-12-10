#!/usr/bin/env python3
"""mesh-health publishes ops/mesh/health/<site> under the site's own id.

The role's default is `mesh_health_site: "{{ site_id }}"`. Group vars outrank
role defaults, so a value in group_vars/all would put every site that sets none
under that one name, and the acceptance row health-keys-carry-own-site-id,
which listens on ops/mesh/health/<site_id>, would hear nothing. A value in
group_vars/all is a deployment's value in the one build; none is allowed there.
"""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GV = ROOT / "ops/ansible/group_vars"


def all_vars():
    files = [GV / "all.yml"] if (GV / "all.yml").is_file() else []
    if (GV / "all").is_dir():
        files += sorted((GV / "all").glob("*.yml"))
    out = {}
    for f in files:
        out.update(yaml.safe_load(f.read_text()) or {})
    return out


class MeshHealthSite(unittest.TestCase):
    def test_group_vars_all_sets_no_mesh_health_site(self):
        self.assertNotIn("mesh_health_site", all_vars())

    def test_the_role_default_is_the_sites_own_id(self):
        d = yaml.safe_load((ROOT / "ops/ansible/roles/mesh-health/defaults/main.yml").read_text())
        self.assertEqual(d["mesh_health_site"], "{{ site_id }}")

    def test_it_resolves_to_site_id_at_a_site_that_sets_none(self):
        # The value a host gets: its groups' vars over group_vars/all over the
        # role default, rendered with the host's site_id.
        import jinja2
        site_vars = {"site_id": "beta"}
        role = yaml.safe_load((ROOT / "ops/ansible/roles/mesh-health/defaults/main.yml").read_text())
        merged = {**role, **all_vars(), **site_vars}
        got = jinja2.Template(str(merged["mesh_health_site"])).render(**merged)
        self.assertEqual(got, "beta")


if __name__ == "__main__":
    unittest.main()
