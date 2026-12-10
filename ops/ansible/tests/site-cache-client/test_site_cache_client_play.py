"""site-cache-client.yml points a host's apt at the site cache before anything
else installs packages on it (join-node phase 5 runs it before mgmt-host-luks.yml).
It applies the baseline's own role, site-cache-client, with nothing overridden, so
a host with no site cache declared ends as the baseline's role leaves it: the
role's two files absent and apt as before. Its scope is gated as the baseline's is.

Reads the playbooks only; nothing runs on a host.
"""
from pathlib import Path
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]


def plays(name):
    return yaml.safe_load((ANSIBLE / name).read_text())


class SiteCacheClientPlay(unittest.TestCase):
    def test_the_play_applies_the_baselines_role_unchanged(self):
        ps = plays("site-cache-client.yml")
        applying = [p for p in ps if "roles" in p]
        self.assertEqual(len(applying), 1, ps)
        p = applying[0]
        self.assertEqual(p["roles"], [{"role": "site-cache-client"}])
        self.assertNotIn("vars", p)
        self.assertTrue(p.get("become"))
        self.assertEqual(p["hosts"], "{{ target | mandatory }}")
        base = [r for q in plays("mgmt-host-baseline.yml") for r in q.get("roles", [])]
        self.assertIn({"role": "site-cache-client"}, base, "the baseline runs the same role")

    def test_an_unnarrowed_run_is_refused_as_the_baselines_is(self):
        gate = plays("site-cache-client.yml")[0]
        self.assertEqual(gate["hosts"], "{{ target | mandatory }}")
        assert_task = gate["tasks"][0]["ansible.builtin.assert"]
        base_gate = plays("mgmt-host-baseline.yml")[0]["tasks"][0]["ansible.builtin.assert"]
        self.assertEqual(assert_task["that"], base_gate["that"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
