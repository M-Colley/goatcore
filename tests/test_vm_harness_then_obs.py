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

    def vars_block(self):
        body = self.obs_block()
        return body[body.index("obs_scrape_targets:"):body.index("\nEOF", body.index("obs_scrape_targets:"))]

    def test_the_site_turns_its_obs_services_on_before_the_first_obs_join(self):
        # With the switches off the site declares Prometheus absent, and phase 15 reads
        # every observability row N/A: the obs type's own acceptance row ungraded.
        body = self.obs_block()
        line = next(l for l in body.splitlines() if "prometheus_enabled: true" in l)
        for v in ("prometheus_enabled: true", "alertmanager_enabled: true", "grafana_enabled: true"):
            self.assertIn(v, line)
        self.assertIn("group_vars/$JG/zz-vm-obs.yml", line)
        self.assertLess(body.index("prometheus_enabled: true"), body.index('step "obs-join-$n"'))

    def test_the_dead_man_watcher_is_the_founders_machine_off_the_site_deployed_first(self):
        body = self.obs_block()
        decl = next(l for l in body.splitlines() if "deadman_watch_enabled: true" in l)
        for v in ("deadman_watch_off_site: true", "deadman_watch_expected_sources: [$OBS]", "group_vars/${NET}_hosts/zz-vm-deadman.yml"):
            self.assertIn(v, decl)
        deploy = next(l for l in body.splitlines() if "step deadman-watch " in l)
        self.assertIn("deadman-watch-deploy.yml -e target=${NET}_hosts", deploy)
        self.assertLess(body.index("step deadman-watch "), body.index('step "obs-join-$n"'))
        self.assertIn('deadman_webhook_url: "http://10.88.0.2:9099/{{ inventory_hostname }}"', self.vars_block())

    def test_the_token_is_read_from_the_laptop_file_and_never_written_in_a_command(self):
        body = self.obs_block()
        self.assertIn("deadman_webhook_token: \"{{ lookup('env', 'DEADMAN_WATCH_TOKEN') }}\"", self.vars_block())
        for marker in ('step "obs-join-$n"', "step deadman-watch "):
            line = next(l for l in body.splitlines() if marker in l)
            self.assertIn("DEADMAN_WATCH_TOKEN=\\$(cat ~/.vm-deadman-token)", line)
        self.assertIn('"$WORK/deadman-token"', self.src[self.src.index("finish() {"):])
        self.assertIn('"step": "deadman-token-in-no-log"', body)

    def test_the_token_check_passes_when_no_file_holds_the_token(self):
        # The run sets -euo pipefail; the check counts the files that hold the token, and
        # a count of 0 (grep's exit 1) must reach the PASS line, not end the run.
        line = next(l for l in self.obs_block().splitlines() if l.strip().startswith('dmhits="$('))
        head = self.src[:self.src.index("\n", self.src.index("set -euo pipefail"))].splitlines()[-1]
        self.assertEqual(head, "set -euo pipefail")
        with tempfile.TemporaryDirectory() as d:
            for name, held in (("clean", ""), ("leaked", "tok-1234\n")):
                root = Path(d) / name
                (root / "record").mkdir(parents=True)
                (root / ".goat/state").mkdir(parents=True)
                (root / "deadman-token").write_text("tok-1234")
                (root / "record/step.log").write_text("ok\n" + held)
                (root / ".goat/state/run.json").write_text("{}")
                cmd = ("set -euo pipefail\n"
                       f'WORK="{root}"; RECORD="{root}/record"; HOME="{root}"\n'
                       'on_laptop() { bash -c "$1"; }\n'
                       f'cp "{root}/deadman-token" "{root}/.vm-deadman-token"\n'
                       + line.strip() + '\necho "dmhits=$dmhits"\n')
                p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, f"{name}: {p.stderr}")
                self.assertEqual(p.stdout.strip(), "dmhits=0" if name == "clean" else "dmhits=1", name)

    def test_the_declared_watcher_reads_as_off_site_to_the_gate(self):
        # generate-values' own placement reading, on the files the harness writes: the
        # obs machine's receiver is a watcher of another site, so deadman-receiver-is-
        # off-site can pass; with no watcher declared it reads "none" and the row fails.
        import importlib.util
        spec = importlib.util.spec_from_file_location("gv", ROOT / "ops/validation/generate-values.py")
        gv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gv)
        body = self.obs_block()
        decl = next(l for l in body.splitlines() if "deadman_watch_enabled: true" in l)
        watcher = re.search(r"printf '([^']*)'", decl).group(1).replace("\\n", "\n").replace("$OBS", "beta-obs-1")
        url = next(l for l in self.vars_block().splitlines() if l.startswith("deadman_webhook_url:"))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "gv/zagros_hosts").mkdir(parents=True)
            (root / "gv/beta_obs_hosts").mkdir(parents=True)
            (root / "inv").mkdir()
            (root / "inv/mgmt-hosts.ini").write_text(
                "[zagros_hosts]\nmgmt-zagros-01 ansible_host=10.88.0.2 ansible_user=ubuntu\n"
                "[beta_hosts]\nbeta-core-1 ansible_host=10.88.0.3 ansible_user=ubuntu\n"
                "[beta_obs_hosts]\nbeta-obs-1 ansible_host=10.88.0.4 ansible_user=ubuntu\n")
            (root / "gv/beta_obs_hosts/vars.yml").write_text(url + "\n")
            self.assertEqual(gv._deadman_placement(root / "gv/beta_obs_hosts", root / "gv", root / "inv"), "unknown",
                             "a receiver address no watcher declares is not off the site")
            (root / "gv/zagros_hosts/zz-vm-deadman.yml").write_text(watcher)
            self.assertEqual(gv._deadman_placement(root / "gv/beta_obs_hosts", root / "gv", root / "inv"), "off-site")

    def test_the_record_names_the_declaration(self):
        self.assertIn("the obs class at $JSITE in goatbuilder.yaml", self.obs_block())


if __name__ == "__main__":
    unittest.main()
