#!/usr/bin/env python3
"""A node's consistency publisher and the goatnet's rollup run with two identities.

The router lets the publisher's certificate (CN=goat-consistency-health-trial-peer)
write ops/consistency/report/** and the rollup's
(CN=goat-consistency-rollup-trial-peer) write ops/consistency/health/**, the
goatnet's grade (docs/design/consistency-foundation.md, section 5.1a). The
consistency-health role holds its own half:

  - the rollup's container mounts the rollup's own leaf directory and reads the
    rollup's leaf; the publisher's container mounts neither;
  - the role refuses a rollup with no leaf of its own, a rollup leaf with any
    other CN, a rollup leaf kept in the publisher's directory, and a publisher
    whose leaf is not the publisher's identity (the rollup's included).

The task file tasks/leaf-identities.yml runs on this machine against leaves made
here with openssl. Nothing outside the test's directory is written.

Run: python3 -m pytest tests/test_consistency_health_leaf_identities.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/consistency-health"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
PUBLISHER_CN = "goat-consistency-health-trial-peer"
ROLLUP_CN = "goat-consistency-rollup-trial-peer"


def require(case, tool):
    if shutil.which(tool):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail(f"GOAT_TEST_REQUIRE_ANSIBLE=1 but {tool} is not on PATH")
    case.skipTest(f"{tool} is required")


class Compose(unittest.TestCase):
    """The rendered compose file: which container reads which leaf."""

    def services(self, **over):
        try:
            from jinja2 import Environment, FileSystemLoader
        except ImportError:
            self.skipTest("jinja2 is required")
        env = Environment(loader=FileSystemLoader(str(ROLE / "templates")), trim_blocks=True)
        env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "yes", "1")
        v = {k: val for k, val in DEFAULTS.items() if "{{" not in str(val)}
        v.update(ansible_managed="test", consistency_health_image="example.org/img@sha256:0",
                 consistency_health_node="zagros-a", consistency_health_site="zagros",
                 consistency_health_zenoh_endpoint="tls/zagros-zenoh-router:7447",
                 consistency_health_zenoh_network="zagros-zenoh_default",
                 consistency_health_ca_root_src="/etc/zagros-zenoh/tls/ca-root-cert.pem")
        v.update(over)
        return yaml.safe_load(env.get_template("docker-compose.yml.j2").render(**v))["services"]

    def test_the_rollup_reads_its_own_leaf_and_the_publisher_never_mounts_it(self):
        s = self.services(consistency_health_rollup_enabled=True)
        pub, roll = s["consistency-health"], s["consistency-health-rollup"]
        rollup_dir, pub_dir = DEFAULTS["consistency_health_rollup_cert_dir"], DEFAULTS["consistency_health_cert_dir"]
        self.assertNotEqual(rollup_dir, pub_dir)
        self.assertFalse(rollup_dir.startswith(pub_dir.rstrip("/") + "/"), "the publisher's mount would carry the rollup's key")
        self.assertIn(f"{rollup_dir}:/certs:ro", roll["volumes"])
        self.assertEqual(roll["environment"]["GCH_CERT"], "/certs/consistency-rollup-cert.pem")
        self.assertEqual(roll["environment"]["GCH_KEY_FILE"], "/certs/consistency-rollup-key.pem")
        self.assertFalse([m for m in roll["volumes"] if m.startswith(pub_dir + ":")], "the rollup mounts the publisher's leaf")
        self.assertIn(f"{pub_dir}:/certs:ro", pub["volumes"])
        self.assertEqual(pub["environment"]["GCH_CERT"], "/certs/consistency-health-cert.pem")
        self.assertFalse([m for m in pub["volumes"] if m.startswith(rollup_dir)], "the publisher mounts the rollup's leaf")
        self.assertEqual(pub["environment"]["GCH_MODE"], "publish")
        self.assertEqual(roll["environment"]["GCH_MODE"], "rollup")

    def test_a_node_without_the_rollup_renders_no_rollup_leaf(self):
        s = self.services(consistency_health_rollup_enabled=False)
        self.assertEqual(sorted(s), ["consistency-health"])
        self.assertNotIn("rollup", json.dumps(s["consistency-health"]))

    def test_the_role_names_the_two_cns(self):
        self.assertEqual(DEFAULTS["consistency_health_publisher_cn"], PUBLISHER_CN)
        self.assertEqual(DEFAULTS["consistency_health_rollup_cn"], ROLLUP_CN)


class LeafIdentities(unittest.TestCase):
    def setUp(self):
        require(self, "ansible-playbook")
        require(self, "openssl")
        self.tmp = Path(tempfile.mkdtemp(prefix="gch-leaves-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pub, self.roll = self.tmp / "certs", self.tmp / "rollup-certs"
        (self.tmp / "play.yml").write_text(
            "- hosts: localhost\n  gather_facts: false\n"
            f"  vars_files:\n    - {ROLE}/defaults/main.yml\n  tasks:\n"
            f"    - ansible.builtin.include_tasks: {ROLE}/tasks/leaf-identities.yml\n")

    def leaf(self, directory, name, cn):
        directory.mkdir(exist_ok=True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "1", "-subj", f"/O=zagros/CN={cn}",
                        "-keyout", str(directory / f"{name}-key.pem"), "-out", str(directory / f"{name}-cert.pem")],
                       check=True, capture_output=True)

    def run_tasks(self, rollup, rollup_dir=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        v = {"consistency_health_cert_dir": str(self.pub),
             "consistency_health_rollup_cert_dir": str(rollup_dir or self.roll),
             "consistency_health_rollup_enabled": rollup,
             "consistency_health_zenoh_endpoint": "tls/zagros-zenoh-router:7447"}
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", "-e", "ansible_become=false",
                            "-e", json.dumps(v), str(self.tmp / "play.yml")],
                           cwd=self.tmp, env=env, capture_output=True, text=True, timeout=300)
        return r, r.stdout + r.stderr

    def test_two_leaves_with_their_own_identities_pass(self):
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        self.leaf(self.roll, "consistency-rollup", ROLLUP_CN)
        r, out = self.run_tasks(rollup=True)
        self.assertEqual(r.returncode, 0, out[-4000:])

    def test_a_node_without_the_rollup_needs_only_the_publisher_leaf(self):
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        r, out = self.run_tasks(rollup=False)
        self.assertEqual(r.returncode, 0, out[-4000:])

    def test_a_publisher_with_the_rollups_identity_is_refused(self):
        # On a node that runs no rollup too: this is the leaf that would let a
        # node write the goatnet's grade.
        for rollup in (False, True):
            with self.subTest(rollup=rollup):
                self.leaf(self.pub, "consistency-health", ROLLUP_CN)
                self.leaf(self.roll, "consistency-rollup", ROLLUP_CN)
                r, out = self.run_tasks(rollup=rollup)
                self.assertNotEqual(r.returncode, 0, out[-4000:])
                self.assertIn("is not the publisher's identity", out)
                self.assertIn(f"does not carry CN={PUBLISHER_CN}", " ".join(out.split()))

    def test_a_rollup_without_its_own_leaf_is_refused(self):
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        r, out = self.run_tasks(rollup=True)
        self.assertNotEqual(r.returncode, 0, out[-4000:])
        self.assertIn("the rollup's leaf is missing", " ".join(out.split()))
        self.assertIn("consistency-rollup", out)

    def test_a_rollup_with_only_a_certificate_and_no_key_is_refused(self):
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        self.leaf(self.roll, "consistency-rollup", ROLLUP_CN)
        (self.roll / "consistency-rollup-key.pem").unlink()
        r, out = self.run_tasks(rollup=True)
        self.assertNotEqual(r.returncode, 0, out[-4000:])
        self.assertIn("the rollup's leaf is missing", " ".join(out.split()))

    def test_a_rollup_running_with_the_publishers_identity_is_refused(self):
        # The pre-split layout: one leaf for both. The router would refuse this
        # leaf the grade without an error the rollup can see.
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        self.leaf(self.roll, "consistency-rollup", PUBLISHER_CN)
        r, out = self.run_tasks(rollup=True)
        self.assertNotEqual(r.returncode, 0, out[-4000:])
        self.assertIn(f"does not carry CN={ROLLUP_CN}", " ".join(out.split()))

    def test_the_rollups_leaf_in_the_publishers_directory_is_refused(self):
        self.leaf(self.pub, "consistency-health", PUBLISHER_CN)
        self.leaf(self.pub, "consistency-rollup", ROLLUP_CN)
        self.leaf(self.pub / "rollup", "consistency-rollup", ROLLUP_CN)
        for same in (self.pub, str(self.pub) + "/", self.pub / "rollup"):
            with self.subTest(same=str(same)):
                r, out = self.run_tasks(rollup=True, rollup_dir=same)
                self.assertNotEqual(r.returncode, 0, out[-4000:])
                self.assertIn("Give the rollup's leaf its own directory", " ".join(out.split()))


if __name__ == "__main__":
    unittest.main()
