#!/usr/bin/env python3
"""The fed-peering job of .github/workflows/vm-types.yml (gate J8): a peering's
acceptance over two federation-boundary machines, ops/e2e/vm/fed-peering.sh, in CI.

The router image live.sh runs is public, so the job holds no secret: it pulls the
image anonymously by the digest live.sh pins, takes goat and goatbuilder from the
workflow's one build job, and runs fed-peering.sh with both."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/vm-types.yml"
LIVE = ROOT / "ops/federation-e2e/live.sh"


def workflow():
    doc = yaml.safe_load(WORKFLOW.read_text())
    # PyYAML reads the key `on` as True.
    return doc, doc.get("on", doc.get(True))


def job():
    return workflow()[0]["jobs"].get("fed-peering") or {}


def runs(j):
    return "\n".join(s.get("run", "") for s in j.get("steps", []))


class FedPeeringJob(unittest.TestCase):
    def test_the_job_exists(self):
        self.assertTrue(job(), "vm-types.yml has no fed-peering job")

    def test_it_runs_fed_peering_with_both_binaries_the_build_job_built(self):
        j = job()
        text = runs(j)
        # Release builds, once, in the build job: a debug build reads its catalogs
        # from the checkout, which the machines the binaries are shipped to do not have.
        build = workflow()[0]["jobs"]["build"]
        self.assertRegex(runs(build), r"cargo build --release[^\n]*-p goat-cli[^\n]*-p goatbuilder")
        self.assertIn("build", [j.get("needs")] if isinstance(j.get("needs"), str) else j.get("needs") or [])
        self.assertNotIn("cargo build", text, "fed-peering builds again instead of taking the build job's binaries")
        fetched = [s for s in j.get("steps", []) if str(s.get("uses", "")).startswith("actions/download-artifact@")]
        self.assertEqual([s.get("with", {}).get("path") for s in fetched], ["crates/target/release"])
        m = re.search(r"ops/e2e/vm/fed-peering\.sh([^\n]*)", text)
        self.assertIsNotNone(m, "no step runs ops/e2e/vm/fed-peering.sh")
        self.assertIn("--goat crates/target/release/goat ", m.group(1))
        self.assertIn("--goatbuilder crates/target/release/goatbuilder ", m.group(1))
        self.assertNotIn("--machines-only", m.group(1))

    def test_it_pulls_the_router_image_by_the_digest_live_sh_pins(self):
        pinned = re.search(r'^ZENOH_IMAGE="([^"]+@sha256:[0-9a-f]{64})"$', LIVE.read_text(), re.M)
        self.assertIsNotNone(pinned, "live.sh pins no zenoh image by digest")
        text = runs(job())
        self.assertIn("docker pull", text)
        # The digest is read from live.sh at run time, never copied into the workflow.
        self.assertIn("ops/federation-e2e/live.sh", text)
        self.assertNotIn(pinned.group(1).split("@")[1], WORKFLOW.read_text())

    def test_docker_keeps_the_index_before_the_pull(self):
        steps = job().get("steps", [])
        runs_ = [s.get("run", "") for s in steps]
        store = next(i for i, r in enumerate(runs_) if "containerd-snapshotter" in r)
        pull = next(i for i, r in enumerate(runs_) if "docker pull" in r)
        self.assertLess(store, pull)
        self.assertIn("io.containerd.snapshotter", runs_[store])

    def test_it_holds_no_secret_and_no_registry_login(self):
        j = job()
        blob = yaml.safe_dump(j)
        self.assertNotIn("secrets.", blob)
        self.assertNotIn("docker login", blob)
        self.assertNotIn("GHCR", blob)
        self.assertNotIn("packages", j.get("permissions", {}) or {})

    def test_it_keeps_its_record(self):
        uploads = [s for s in job().get("steps", []) if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0].get("if"), "always()")

    def test_it_has_a_timeout_and_kvm(self):
        j = job()
        self.assertIsInstance(j.get("timeout-minutes"), int)
        self.assertIn("/dev/kvm", runs(j))

    def test_a_change_to_live_sh_runs_it(self):
        paths = workflow()[1]["pull_request"]["paths"]
        for p in ("ops/federation-e2e/live.sh", "ops/federation-e2e/live-host.sh"):
            self.assertIn(p, paths)


if __name__ == "__main__":
    unittest.main()
