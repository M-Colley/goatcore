#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then obs: the obs machine joins the joining site.

join-node refuses a class its site does not declare in goatbuilder.yaml (GB-247), so
before the first `join-node --class obs` the harness adds `obs` to the joining site's
classes, at that step only, so the core's phases read the site as they did. The edit
is run here against the line the harness writes for the site."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


class ThenObs(unittest.TestCase):
    src = SCRIPT.read_text()

    def obs_block(self):
        return self.src[self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = obs ]; then'):]

    def test_the_class_is_declared_before_the_first_obs_join(self):
        body = self.obs_block()
        self.assertLess(body.index("obs: {}}}"), body.index('step "obs-join-$n"'))
        written = next(l for l in self.src.splitlines() if "role: joiner, joins: $NET, classes:" in l and l.startswith("      - {"))
        self.assertEqual(written.strip(), "- {name: $JSITE, role: joiner, joins: $NET, classes: {$CLASS: {}}}",
                         "the core's phases read the site with its class alone")

    def test_the_edit_adds_obs_to_the_joining_site_and_nothing_else(self):
        line = next(l for l in self.obs_block().splitlines() if "sed -i 's/^" in l and "obs: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = (cmd.replace("$JSITE", "beta").replace("$NET", "zagros").replace("$CLASS", "core")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n"
                         "      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n")
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), "    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n"
                                            "      - {name: beta, role: joiner, joins: zagros, classes: {core: {}, obs: {}}}\n")
            before = f.read_text()
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual((p.returncode, f.read_text()), (0, before), "a second run changes nothing and still passes")

    def test_the_obs_group_declares_the_disk_facts_the_preflight_requires(self):
        # standup-config-preflight row 27: an obs group must state its LUKS volumes
        # and Docker's data root; the lab's image has no LUKS volume.
        body = self.obs_block()
        vars_block = body[body.index("obs_scrape_targets:"):body.index("\nEOF", body.index("obs_scrape_targets:"))]
        self.assertIn("luks_volumes_mgmt_host: []", vars_block)
        self.assertIn('docker_engine_data_root: "/var/lib/docker"', vars_block)

    def test_the_obs_group_declares_the_site_facts_its_plays_read(self):
        # An obs group is not a child of the site's core group, so the facts its
        # plays read are its own: the client (netbird-client-pin does nothing
        # without netbird_version), where it enrols and against whose CA
        # (mesh-enroll-host.yml), and the site's name and zone (the obs-host role).
        body = self.obs_block()
        vars_block = body[body.index("obs_scrape_targets:"):body.index("\nEOF", body.index("obs_scrape_targets:"))]
        for line in ("site_id: $JSITE", "join_founder_site: $NET", "site_dns_zone: $zone",
                     "site_enrollment_dns: netbird.$zone", 'mesh_enrollment_url: "https://netbird.$zone:443"',
                     'netbird_version: "$NB_VERSION"', "luks_passphrase_envvar: ${JUP}_OBS_LUKS_PASS"):
            self.assertIn(line, vars_block)

    def test_the_obs_group_declares_the_storage_tier_of_a_machine_without_the_nvme(self):
        # The obs-host role requires the NVMe mount at /opt/docker-data on its nvme
        # tier; the lab's machine has one disk, so it declares the emmc tier with the
        # size ceiling that tier requires and a data root off /opt/docker-data.
        body = self.obs_block()
        vars_block = body[body.index("obs_scrape_targets:"):body.index("\nEOF", body.index("obs_scrape_targets:"))]
        for line in ("obs_storage_tier: emmc", 'prometheus_retention_size: "4GB"', 'obs_data_root: "/var/lib/goat-observability"',
                     "obs_rule_files_exclude: [mesh-liveness.yml]"):
            self.assertIn(line, vars_block)

    def test_the_record_names_the_declaration(self):
        self.assertIn("the obs class at $JSITE in goatbuilder.yaml", self.obs_block())


if __name__ == "__main__":
    unittest.main()
