"""A host is encrypted before the baseline installs Docker, so Docker's data-root is
created on the mounted encrypted LV. Standup's phase 2, the observability host's
baseline leg and the scripted path (goat-standup.sh) run, in this order:
site-cache-client.yml (apt reaches the site cache before any package is installed),
tang-server.yml, mgmt-host-luks.yml, mgmt-host-baseline.yml. goatbuilder's own plan
is held to the same order by its unit tests.

Tang runs before the baseline, so it must need nothing the baseline sets: the
baseline sets no firewall, Tang installs its own package, and its socket binds with
FreeBind, so the baseline's nonlocal-bind sysctl is not needed for it to listen.

Reads files only; nothing runs on a host.
"""
from pathlib import Path
import re
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
REPO = ANSIBLE.parents[1]
# LUKS runs again after the baseline: the baseline reboots a host whose upgrade
# asks for it, which locks a volume that does not unlock at boot (passphrase,
# FIDO2), and only the LUKS play reopens and mounts it.
ORDER = ["site-cache-client.yml", "tang-server.yml", "mgmt-host-luks.yml", "mgmt-host-baseline.yml", "mgmt-host-luks.yml"]


def plays(cmd):
    """The playbook each `&&`-joined command of a step runs, in order."""
    return [next(w for w in part.split() if w.endswith(".yml")) for part in cmd.split(" && ") if ".yml" in part]


class EncryptBeforeBaseline(unittest.TestCase):
    def test_the_scripted_phase_2_and_obs_leg_run_in_order(self):
        sh = (REPO / "ops/scripts/goat-standup.sh").read_text()
        step2 = re.search(r'^step 2 A [^\n]*\n\s*"([^"]+)"', sh, re.M)
        self.assertTrue(step2, "phase 2's step")
        # The cache step, which a goatlite (no obs host, no cache) leaves out.
        cache = re.search(r'else SITE_CACHE_STEP="([^"]+)"', sh)
        self.assertTrue(cache and "site-cache-client.yml" in cache.group(1))
        cmd = step2.group(1).replace("${SITE_CACHE_STEP}", cache.group(1))
        self.assertEqual(plays(cmd), ORDER, cmd)
        leg = re.search(r'^OBS_LEG_BASELINE="([^"]+)"', sh, re.M)
        self.assertTrue(leg)
        self.assertEqual(plays(leg.group(1)), ORDER, leg.group(1))

    def test_the_obs_types_baseline_leg_runs_in_order(self):
        obs = yaml.safe_load((REPO / "ops/goatbuilder/targets/obs.yaml").read_text())
        leg = next(e for e in obs["phases"] if e.get("leg") == "baseline")
        self.assertEqual([p["play"] for p in leg["plays"]], ORDER)

    def test_tang_needs_nothing_the_baseline_sets(self):
        tang = (ANSIBLE / "roles/tang-server/tasks/main.yml").read_text()
        self.assertIn("FreeBind=true", tang)
        self.assertRegex(tang, r"ansible\.builtin\.apt:\s*\n\s*name: \"\{\{ tang_packages \}\}\"")
        roles = [r["role"] for p in yaml.safe_load((ANSIBLE / "mgmt-host-baseline.yml").read_text()) for r in p.get("roles", [])]
        texts = [(ANSIBLE / "mgmt-host-baseline.yml").read_text()]
        for r in roles:
            texts += [f.read_text() for f in (ANSIBLE / "roles" / r).rglob("*.yml")]
        for t in texts:
            self.assertNotRegex(t, r"community\.general\.ufw|ansible\.builtin\.iptables|\bnft (add|insert|-f)|\bufw (allow|deny|enable)",
                                "the baseline sets a firewall; Tang before it would not see it")


if __name__ == "__main__":
    unittest.main(verbosity=2)
