#!/usr/bin/env python3
"""goat-relay deploys onto a relay host built by relay-server.yml and replaces its relay.

goatbuilder's stand-up phase 7 runs goat-relay-colocated.yml (goat-relay-deploy.yml,
then goat-relay-rathole.yml) on the hosts of the relay inventory. relay-server.yml
installs no certbot deploy hook, so its NetBird relay container kept serving the
certificate it started with after certbot renewed the file. goat-relay-deploy.yml
installs a hook that re-stages the renewed certificate and restarts goat-relay.

Checked, in the play and the role:
  - the goat-relay role removes the NetBird relay container (netbird-relay, same
    port) and its certbot deploy hook after the image is pulled and before
    goat-relay starts, so a deploy that stops earlier leaves that relay serving;
  - a missing container is not an error; any other failure of the removal is;
  - the play reads the public address from instance metadata when the inventory
    gives none, so coturn's external-ip is not the instance's private address;
  - the play leaves its certbot dry run to relay-renewal-proof.yml when told
    (relay_renewal_proof_later), as relay-server.yml did;
  - goat-relay-colocated.yml runs the data plane before the rathole ingress;
  - a relay with no DNS-01 declared takes its Let's Encrypt certificate by
    HTTP-01, as relay-server.yml issued it, when the run asks for it
    (goat_relay_le_http01, which stand-up phase 7 passes): a lineage the relay
    already holds is kept and staged, the renewal hook is installed, and the
    self-signed certificate NetBird clients reject is never generated;
  - under either challenge, the deploy runs the installed renewal hook and
    fails unless goat-relay restarted, then fails unless goat-relay on 33073
    serves the certificate on disk (relay-server.yml's two deploy proofs);
  - the hook fails when the restart fails, so certbot logs it.

Run: python3 -m pytest tests/test_goat_relay_replaces_netbird_relay.py -v
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"


def tasks(path):
    return yaml.safe_load(path.read_text())


def names(seq):
    return [t.get("name", "") for t in seq]


class TheRoleReplacesTheNetbirdRelay(unittest.TestCase):
    def setUp(self):
        self.tasks = tasks(ANSIBLE / "roles/goat-relay/tasks/main.yml")
        self.names = names(self.tasks)

    def index(self, prefix):
        hits = [i for i, n in enumerate(self.names) if n.startswith(prefix)]
        self.assertEqual(len(hits), 1, (prefix, self.names))
        return hits[0]

    def test_the_container_and_its_hook_go_after_the_pull_and_before_goat_relay_starts(self):
        pull = self.index("Pull goat-relay image")
        rm = self.index("Replace the NetBird relay container")
        hook = self.index("Remove the NetBird relay container's certbot deploy hook")
        start = self.index("F-027 — run goat-relay container")
        self.assertTrue(pull < rm < hook < start, self.names)

    def test_the_removal_fails_only_on_a_real_error(self):
        t = self.tasks[self.index("Replace the NetBird relay container")]
        self.assertEqual(t["ansible.builtin.command"]["argv"], ["docker", "rm", "-f", "netbird-relay"])
        self.assertIn("No such container", t["failed_when"])
        self.assertIn("rc != 0", t["failed_when"])

    def test_the_hook_removed_is_the_one_relay_server_installs(self):
        t = self.tasks[self.index("Remove the NetBird relay container's certbot deploy hook")]
        self.assertEqual(t["ansible.builtin.file"],
                         {"path": "/etc/letsencrypt/renewal-hooks/deploy/netbird-relay-restart.sh", "state": "absent"})


class ThePlay(unittest.TestCase):
    def setUp(self):
        plays = tasks(ANSIBLE / "goat-relay-deploy.yml")
        self.deploy = next(p for p in plays if p.get("hosts") == "goat_relay_hosts")
        self.pre = self.deploy["pre_tasks"]
        self.pre_names = names(self.pre)

    def test_the_public_ip_comes_from_instance_metadata_when_the_inventory_has_none(self):
        i = next(i for i, n in enumerate(self.pre_names) if n.startswith("Detect public IP from EC2 metadata"))
        detect = self.pre[i]
        self.assertIn("meta-data/public-ipv4", detect["ansible.builtin.shell"])
        self.assertIn("goat_relay_public_ip is not defined", detect["when"])
        setter = self.pre[i + 1]
        self.assertIn("goat_relay_public_ip", setter["ansible.builtin.set_fact"])
        # The role reads it for coturn's external-ip.
        coturn = yaml.safe_load((ANSIBLE / "roles/coturn/defaults/main.yml").read_text())
        self.assertTrue(coturn["coturn_external_ip"].startswith("{{ goat_relay_public_ip"), coturn["coturn_external_ip"])

    def test_the_dry_run_is_left_to_the_proof_play_when_told(self):
        t = next(t for t in self.pre if t.get("name", "").startswith("LE — prove unattended renewal"))
        self.assertIn("not (relay_renewal_proof_later | default(false) | bool)", t["when"])
        self.assertIn("goat_relay_le_mode | length > 0", t["when"])

    def test_coturn_comes_with_the_role_when_asked(self):
        roles = [r if isinstance(r, dict) else {"role": r} for r in self.deploy["roles"]]
        self.assertEqual([r["role"] for r in roles], ["goat-relay", "coturn"])
        self.assertIn("deploy_coturn", roles[1]["when"])


class TheCertificateMode(unittest.TestCase):
    def setUp(self):
        plays = tasks(ANSIBLE / "goat-relay-deploy.yml")
        self.pre = next(p for p in plays if p.get("hosts") == "goat_relay_hosts")["pre_tasks"]
        self.by = {t.get("name", ""): t for t in self.pre}
        self.order = names(self.pre)

    def when(self, name):
        w = self.by[name]["when"]
        return w if isinstance(w, list) else [w]

    def test_dns01_wins_then_http01_then_none(self):
        t = self.by["LE — choose the challenge (DNS-01, HTTP-01 or none)"]
        expr = t["ansible.builtin.set_fact"]["goat_relay_le_mode"]
        env = jinja2.Environment()
        env.filters["bool"] = lambda v: v in (True, "true", "True", "yes", 1)
        for dns01, http01, want in [(True, True, "dns01"), (True, False, "dns01"), (False, True, "http01"), (False, False, "")]:
            got = env.from_string(expr).render(goat_relay_le_dns01=dns01, goat_relay_le_http01=http01).strip()
            self.assertEqual(got, want, (dns01, http01))

    def test_http01_issues_only_where_no_lineage_exists(self):
        t = self.by["LE — obtain cert via certbot HTTP-01 (standalone, port 80)"]
        argv = t["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[:5], ["certbot", "certonly", "--standalone", "--preferred-challenges", "http"])
        self.assertIn("goat_relay_le_mode == 'http01'", self.when(t["name"]))
        self.assertIn("not (le_cert.stat.exists | default(false))", self.when(t["name"]))

    def test_either_challenge_installs_the_hook_and_stages_the_certificate(self):
        for n in ("LE — install certbot deploy-hook (restage cert + restart goat-relay)",
                  "LE — check for an existing cert",
                  "LE — require the certificate on disk before it is staged",
                  "LE — stage cert into the role's mount path"):
            self.assertEqual(self.when(n), ["goat_relay_le_mode | length > 0"], n)
        i = self.order.index
        self.assertTrue(i("LE — choose the challenge (DNS-01, HTTP-01 or none)")
                        < i("LE — check for an existing cert")
                        < i("LE — obtain cert via certbot HTTP-01 (standalone, port 80)")
                        < i("LE — require the certificate on disk before it is staged")
                        < i("LE — stage cert into the role's mount path")
                        < i("Generate self-signed cert"), self.order)

    def test_dns01_only_steps_stay_dns01(self):
        for n in ("LE — write Cloudflare DNS-01 credentials (0600)", "LE — obtain cert via certbot DNS-01 (Cloudflare)"):
            self.assertTrue(any("goat_relay_le_dns01" in w for w in self.when(n)), n)

    def test_no_self_signed_certificate_under_either_challenge(self):
        for n in ("Generate self-signed cert", "Chmod self-signed cert + key for Chainguard nonroot reader"):
            self.assertIn("goat_relay_le_mode | length == 0", self.when(n), n)
        defaults = yaml.safe_load((ANSIBLE / "roles/goat-relay/defaults/main.yml").read_text())
        self.assertIs(defaults["goat_relay_le_http01"], False)


# A docker stub: `inspect` prints the container's start time from a file, and
# `restart` moves it, unless DOCKER_RESTART_FAILS is set.
DOCKER = """#!/bin/bash
state="$STUB_DIR/started"
case "$1" in
  inspect) cat "$state" ;;
  restart) [ -n "${DOCKER_RESTART_FAILS:-}" ] && { echo "restart failed" >&2; exit 1; }
           echo "t$(( $(tr -dc 0-9 < "$state") + 1 ))" > "$state"; echo "$2" ;;
  *) exit 2 ;;
esac
"""


class TheDeployProvesTheHook(unittest.TestCase):
    """The hook-restart proof and the hook itself, run against a docker stub."""

    def setUp(self):
        plays = tasks(ANSIBLE / "goat-relay-deploy.yml")
        deploy = next(p for p in plays if p.get("hosts") == "goat_relay_hosts")
        self.pre = {t.get("name", ""): t for t in deploy["pre_tasks"]}
        self.post = deploy["post_tasks"]
        self.post_by = {t.get("name", ""): t for t in self.post}
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "bin").mkdir()
        (self.d / "bin/docker").write_text(DOCKER)
        (self.d / "bin/docker").chmod(0o755)
        (self.d / "started").write_text("t1\n")
        self.hook = self.d / "goat-relay-restage.sh"

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, text):
        return jinja2.Environment().from_string(text).render(goat_relay_container_name="goat-relay", relay_dns_name="relay-a.zagros.example.org")

    def run_sh(self, script, **env):
        e = dict(os.environ, PATH=f"{self.d / 'bin'}:{os.environ['PATH']}", STUB_DIR=str(self.d), **env)
        return subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True)

    def proof(self):
        t = self.post_by["Prove the renewal hook restarts goat-relay"]
        return self.render(t["ansible.builtin.shell"]).replace("/etc/letsencrypt/renewal-hooks/deploy/goat-relay-restage.sh", str(self.hook))

    def test_both_proofs_run_under_either_challenge_after_the_listener_is_up(self):
        order = names(self.post)
        hook = order.index("Prove the renewal hook restarts goat-relay")
        served = order.index("Prove goat-relay serves the certificate on disk")
        self.assertTrue(order.index("Smoke — assert TCP 33073 listener present") < hook < served, order)
        for n in ("Prove the renewal hook restarts goat-relay", "Prove goat-relay serves the certificate on disk"):
            self.assertEqual(self.post_by[n]["when"], "goat_relay_le_mode | default('') | length > 0", n)
        installed = self.pre["LE — install certbot deploy-hook (restage cert + restart goat-relay)"]["ansible.builtin.copy"]["dest"]
        self.assertIn(installed, self.post_by["Prove the renewal hook restarts goat-relay"]["ansible.builtin.shell"])

    def test_a_hook_that_restarts_passes(self):
        self.hook.write_text("#!/bin/bash\ndocker restart goat-relay\n")
        self.hook.chmod(0o755)
        r = self.run_sh(self.proof())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_hook_that_exits_0_without_restarting_fails(self):
        self.hook.write_text("#!/bin/bash\nexit 0\n")
        self.hook.chmod(0o755)
        r = self.run_sh(self.proof())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did not restart goat-relay", r.stderr)

    def test_no_executable_hook_fails(self):
        r = self.run_sh(self.proof())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no executable deploy hook", r.stderr)

    def test_the_served_certificate_is_compared_with_the_lineage(self):
        sh = self.render(self.post_by["Prove goat-relay serves the certificate on disk"]["ansible.builtin.shell"])
        self.assertIn('-in "/etc/letsencrypt/live/relay-a.zagros.example.org/fullchain.pem"', sh)
        self.assertIn("openssl s_client -connect 127.0.0.1:33073", sh)
        self.assertIn('if [ "$disk" != "$served" ]', sh)

    def test_the_hook_fails_when_the_restart_fails(self):
        hook = self.render(self.pre["LE — install certbot deploy-hook (restage cert + restart goat-relay)"]["ansible.builtin.copy"]["content"])
        self.assertNotIn("|| true", hook)
        # Only the restart, from the installed hook: the staging lines need root paths.
        restart = [l for l in hook.splitlines() if l.startswith("docker restart")]
        self.assertEqual(restart, ["docker restart goat-relay"])
        script = "set -eu\n" + "\n".join(restart) + "\n"
        self.assertEqual(self.run_sh(script).returncode, 0)
        self.assertNotEqual(self.run_sh(script, DOCKER_RESTART_FAILS="1").returncode, 0)
        self.assertIn("set -eu", hook)


class TheColocatedPlay(unittest.TestCase):
    def test_data_plane_then_ingress(self):
        plays = tasks(ANSIBLE / "goat-relay-colocated.yml")
        self.assertEqual([p["ansible.builtin.import_playbook"] for p in plays],
                         ["goat-relay-deploy.yml", "goat-relay-rathole.yml"])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
    def test_it_parses(self):
        inv = "localhost,"
        r = subprocess.run(["ansible-playbook", "--syntax-check", "-i", inv, "-e", "target=goat_relay_hosts",
                            "goat-relay-colocated.yml"], cwd=ANSIBLE, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
