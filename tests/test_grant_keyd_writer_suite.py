#!/usr/bin/env python3
"""The grant-keyd role passes the suite v2 writer's options only to an image that
knows them (GB-626).

(a) tasks/writer-suite-known.yml: with grant_keyd_member_hybrid_keys true, the role
    refuses before anything is changed unless grant_keyd_image pins a digest that
    ops/goatbuilder/image-features.yaml lists under grant-keyd: member-hybrid-keys:
    images:; with grant_keyd_crypto_suite set, under grant-keyd: grant-crypto-suite:
    images:. It refuses a suite grant-keyd does not know, and suite v2 without members'
    hybrid keys. With neither option given, nothing is judged.
(b) templates/config.json.j2 writes member_hybrid_keys, member_hybrid_key_state and
    grant_crypto_suite only when given; templates/docker-compose.yml.j2 mounts the state
    directory only with member hybrid keys.
(c) The product's own image-features.yaml has both lists, each a list of sha256 digests.

All run with ansible-playbook.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_grant_keyd_writer_suite.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/grant-keyd"
D1, D2 = "a" * 64, "b" * 64
IMAGE = f"ghcr.io/example/grant-keyd@sha256:{D1}"
V1, V2 = "v1-ecdh-p256", "v2-x25519-mlkem768"


def need_ansible(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def listing(hybrid=(), suite=()):
    return {"grant-keyd": {"standby": {"images": []},
                           "member-hybrid-keys": {"images": [f"sha256:{d}" for d in hybrid]},
                           "grant-crypto-suite": {"images": [f"sha256:{d}" for d in suite]}}}


class Base(unittest.TestCase):
    def setUp(self):
        need_ansible(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_play(self, play):
        p = self.tmp / "play.yml"
        p.write_text(play)
        return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(p)],
                              capture_output=True, text=True, timeout=180,
                              env={**os.environ, "ANSIBLE_NOCOLOR": "1"})


class ImageKnowsWriterOptions(Base):
    def run_with(self, features, hybrid=False, suite="", image=IMAGE):
        f = self.tmp / "image-features.yaml"
        if features is not None:
            f.write_text(features if isinstance(features, str) else yaml.safe_dump(features))
        v = {"grant_keyd_member_hybrid_keys": hybrid, "grant_keyd_crypto_suite": suite,
             "grant_keyd_image": image, "grant_keyd_features_file": str(f)}
        return self.run_play(json.dumps([{"hosts": "localhost", "gather_facts": False, "vars": v,
                                          "tasks": [{"ansible.builtin.import_tasks":
                                                     str(ROLE / "tasks" / "writer-suite-known.yml")}]}]))

    def passes(self, **kw):
        r = self.run_with(**kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def refused(self, *words, **kw):
        r = self.run_with(**kw)
        self.assertNotEqual(r.returncode, 0, f"not refused: {kw}")
        for w in ("GB-626", *words):
            self.assertIn(w, r.stdout, r.stdout)

    def test_neither_option_given_is_not_judged(self):
        self.passes(features=None)

    def test_a_listed_image_passes_for_each_option(self):
        self.passes(features=listing(hybrid=[D2, D1]), hybrid=True)
        self.passes(features=listing(suite=[D1]), suite=V1)
        self.passes(features=listing(hybrid=[D1], suite=[D1]), hybrid=True, suite=V2)
        self.passes(features=listing(hybrid=[D1.upper()]), hybrid=True,
                    image=f"ghcr.io/example/grant-keyd:v1@sha256:{D1}")

    def test_an_image_not_listed_for_an_option_is_refused_naming_the_list(self):
        self.refused(f"sha256:{D1}", "grant-keyd: member-hybrid-keys: images:", f"sha256:{D2}",
                     features=listing(hybrid=[D2]), hybrid=True)
        self.refused("grant-keyd: member-hybrid-keys: images:", "it lists none yet",
                     features=listing(), hybrid=True)
        self.refused("grant-keyd: grant-crypto-suite: images:", "it lists none yet",
                     features=listing(hybrid=[D1]), hybrid=True, suite=V2)
        self.refused("no digest", features=listing(hybrid=[D1]), hybrid=True,
                     image="ghcr.io/example/grant-keyd:latest")

    def test_a_list_not_of_that_shape_is_refused(self):
        self.refused("is not a list of sha256 digests", features=None, hybrid=True)
        self.refused("is not a list of sha256 digests",
                     features={"grant-keyd": {"member-hybrid-keys": {"images": ["not-a-digest"]}}}, hybrid=True)
        self.refused("is not a list of sha256 digests",
                     features={"grant-keyd": {"grant-crypto-suite": {"images": "sha256:" + D1}}}, suite=V1)

    def test_an_unknown_suite_or_v2_without_hybrid_keys_is_refused(self):
        self.refused("v2-x25519-mlkem768", features=listing(suite=[D1]), suite="v3-something")
        self.refused("needs grant_keyd_member_hybrid_keys true", features=listing(suite=[D1]), suite=V2)


class Rendered(Base):
    def render(self, extra):
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        play = textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars_files:
                - {ROLE}/defaults/main.yml
              vars:
                site_id: zagros-a
                spire_trust_domain: zagros-a.zagros.lan
                portal_cert_sign_uri_prefix: "urn:goat:zagros-a:org="
                grant_keyd_portal_token: "{'t' * 40}"
                grant_keyd_image: "{IMAGE}"
              tasks:
                - ansible.builtin.copy:
                    dest: {out}/config.json
                    content: "{{{{ lookup('template', '{ROLE}/templates/config.json.j2') }}}}"
                - ansible.builtin.copy:
                    dest: {out}/compose.yml
                    content: "{{{{ lookup('template', '{ROLE}/templates/docker-compose.yml.j2') }}}}"
            """)
        p = self.tmp / "play.yml"
        p.write_text(play)
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(p), "-e", json.dumps(extra)],
                           capture_output=True, text=True, timeout=180,
                           env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        compose = yaml.safe_load((out / "compose.yml").read_text())
        return json.loads((out / "config.json").read_text()), compose["services"]["grant-keyd"]["volumes"]

    def test_by_default_no_writer_option_is_written_and_no_state_is_mounted(self):
        cfg, vols = self.render({})
        for k in ("member_hybrid_keys", "member_hybrid_key_state", "grant_crypto_suite"):
            self.assertNotIn(k, cfg)
        self.assertFalse([v for v in vols if v.endswith(":/state")], vols)

    def test_member_hybrid_keys_write_the_state_file_and_mount_its_directory(self):
        cfg, vols = self.render({"grant_keyd_member_hybrid_keys": True})
        self.assertIs(cfg["member_hybrid_keys"], True)
        self.assertEqual(cfg["member_hybrid_key_state"], "/state/hybrid-accepted.json")
        self.assertNotIn("grant_crypto_suite", cfg)
        self.assertIn("/opt/grant-keyd/state:/state", vols)

    def test_the_write_suite_is_written_only_when_set(self):
        cfg, _ = self.render({"grant_keyd_member_hybrid_keys": True, "grant_keyd_crypto_suite": V2})
        self.assertEqual(cfg["grant_crypto_suite"], V2)
        cfg, vols = self.render({"grant_keyd_crypto_suite": V1})
        self.assertEqual(cfg["grant_crypto_suite"], V1)
        self.assertNotIn("member_hybrid_keys", cfg)
        self.assertFalse([v for v in vols if v.endswith(":/state")], vols)


class RepoListing(unittest.TestCase):
    def test_both_writer_lists_are_lists_of_digests(self):
        d = yaml.safe_load((ROOT / "ops/goatbuilder/image-features.yaml").read_text())["grant-keyd"]
        for feature in ("member-hybrid-keys", "grant-crypto-suite"):
            images = d[feature]["images"]
            self.assertIsInstance(images, list, feature)
            for x in images:
                self.assertRegex(x, r"^sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
