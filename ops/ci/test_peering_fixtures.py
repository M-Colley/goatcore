#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ops/ci/peering-fixtures.sh, in a throwaway repository, with a stand-in docker on PATH
that records its calls.

While a fixture's Dockerfile is as pin.txt records it, the script pulls the published
image by digest, checks its revision label and tags it; it builds the Dockerfile when no
image is recorded, the Dockerfile changed, or the pull keeps failing."""
import os
import shutil
import subprocess
import tempfile
import unittest

import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/peering-fixtures.yml"
IMAGE = "ghcr.io/example/peering-fixture-forwarder-role@sha256:" + "1" * 64

DOCKER = r'''#!/bin/sh
echo "docker $*" >>"$CALLS"
case "$1" in
pull)
  n=$(cat "$STATE.pull"); echo $((n + 1)) >"$STATE.pull"
  if [ "$n" -lt "${PULL_FAILS:-0}" ]; then echo "pull denied" >&2; exit 1; fi ;;
image) cat "$STATE.label" ;;
build) cat >/dev/null ;;
esac
'''


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def commit(repo, message):
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", message)


class PeeringFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "repo"
        ci = self.repo / "ops/ci"
        (ci / "peering-fixtures").mkdir(parents=True)
        for f in ("peering-fixtures.sh", "docker-build-mirror-fallback.sh"):
            shutil.copy(ROOT / "ops/ci" / f, ci / f)
        for f in (ROOT / "ops/ci/peering-fixtures").iterdir():
            shutil.copy(f, ci / "peering-fixtures" / f.name)
        # The repository's pin.txt with its values cleared: no image recorded.
        pin = ci / "peering-fixtures/pin.txt"
        pin.write_text("".join(l.split("=")[0] + "=\n" if "=" in l and not l.startswith("#") else l
                               for l in pin.read_text().splitlines(keepends=True)))
        git(self.repo, "init", "-q")
        commit(self.repo, "the image's commit")
        self.revision = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                       capture_output=True, text=True, check=True).stdout.strip()
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        (bin_ / "docker").write_text(DOCKER)
        (bin_ / "docker").chmod(0o755)
        self.calls = self.tmp / "calls"
        self.state = self.tmp / "state"
        self.calls.write_text("")
        Path(f"{self.state}.pull").write_text("0\n")
        Path(f"{self.state}.label").write_text(self.revision + "\n")
        self.env = dict(os.environ, PATH=f"{bin_}{os.pathsep}{os.environ['PATH']}",
                        CALLS=str(self.calls), STATE=str(self.state), PEERING_FIXTURES_PULL_WAIT="0")
        for k in ("GHCR_TOKEN", "UBUNTU_MIRROR"):
            self.env.pop(k, None)

    def run_script(self, *args, **env):
        return subprocess.run(["bash", str(self.repo / "ops/ci/peering-fixtures.sh"), *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=30)

    def calls_of(self, verb):
        return [l for l in self.calls.read_text().splitlines() if l.startswith(f"docker {verb}")]

    def pinned(self):
        r = self.run_script("pin", "forwarder-role", IMAGE)
        self.assertEqual(r.returncode, 0, r.stderr)
        commit(self.repo, "pin")
        self.calls.write_text("")
        Path(f"{self.state}.pull").write_text("0\n")

    def test_with_no_image_recorded_it_builds_the_dockerfile(self):
        r = self.run_script("image", "forwarder-role", "fx:t")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no published image is recorded", r.stderr)
        self.assertEqual(self.calls_of("pull"), [])
        self.assertEqual(len(self.calls_of("build")), 1)
        self.assertIn("-t fx:t", self.calls_of("build")[0])

    def test_pin_records_the_image_its_revision_and_the_dockerfile(self):
        self.pinned()
        pin = (self.repo / "ops/ci/peering-fixtures/pin.txt").read_text()
        self.assertIn(f"forwarder-role.image={IMAGE}\n", pin)
        self.assertIn(f"forwarder-role.revision={self.revision}\n", pin)
        self.assertRegex(pin, r"forwarder-role\.inputs=[0-9a-f]{64}\n")
        self.assertIn("host-firewall.image=\n", pin)
        self.assertTrue(pin.startswith("# "))

    def test_pin_refuses_an_image_named_by_tag(self):
        r = self.run_script("pin", "forwarder-role", "ghcr.io/example/x:latest")
        self.assertEqual(r.returncode, 2)

    def test_an_unknown_fixture_is_refused(self):
        r = self.run_script("image", "nope", "fx:t")
        self.assertEqual(r.returncode, 2)

    def test_an_unchanged_dockerfile_pulls_the_pinned_image_and_builds_nothing(self):
        self.pinned()
        r = self.run_script("image", "forwarder-role", "fx:t")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls_of("pull"), [f"docker pull -q {IMAGE}"])
        self.assertIn(f"docker tag {IMAGE} fx:t", self.calls.read_text())
        self.assertEqual(self.calls_of("build"), [])
        self.assertEqual(self.run_script("changed", "forwarder-role").stdout, "changed=false\n")

    def test_another_fixture_without_an_image_still_builds(self):
        self.pinned()
        r = self.run_script("image", "host-firewall", "fx:t")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls_of("pull"), [])
        self.assertEqual(len(self.calls_of("build")), 1)

    def test_a_changed_dockerfile_builds_and_pulls_nothing(self):
        self.pinned()
        with open(self.repo / "ops/ci/peering-fixtures/forwarder-role.Dockerfile", "a") as f:
            f.write("RUN true\n")
        commit(self.repo, "change the fixture")
        r = self.run_script("image", "forwarder-role", "fx:t")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Dockerfile changed since", r.stderr)
        self.assertEqual(self.calls_of("pull"), [])
        self.assertEqual(len(self.calls_of("build")), 1)
        self.assertEqual(self.run_script("changed", "forwarder-role").stdout, "changed=true\n")

    def test_a_pull_that_keeps_failing_builds_after_three_tries(self):
        self.pinned()
        r = self.run_script("image", "forwarder-role", "fx:t", PULL_FAILS="9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls_of("pull")), 3)
        self.assertIn("did not pull after 3 tries", r.stderr)
        self.assertEqual(len(self.calls_of("build")), 1)

    def test_a_pull_that_fails_once_is_tried_again(self):
        self.pinned()
        r = self.run_script("image", "forwarder-role", "fx:t", PULL_FAILS="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls_of("pull")), 2)
        self.assertEqual(self.calls_of("build"), [])

    def test_an_image_labelled_with_another_revision_fails(self):
        self.pinned()
        Path(f"{self.state}.label").write_text("0" * 40 + "\n")
        r = self.run_script("image", "forwarder-role", "fx:t")
        self.assertEqual(r.returncode, 1)
        self.assertIn("is labelled revision '" + "0" * 40 + "'", r.stdout)
        self.assertEqual(self.calls_of("build"), [])
        self.assertNotIn("docker tag", self.calls.read_text())

    def test_a_build_carries_the_revision_label_and_the_dockerfile_on_stdin(self):
        r = self.run_script("build", "host-firewall", "fx:t")
        self.assertEqual(r.returncode, 0, r.stderr)
        build = self.calls_of("build")[0]
        self.assertIn(f"--label org.opencontainers.image.revision={self.revision}", build)
        self.assertTrue(build.endswith(" -"), build)


class PublishingWorkflow(unittest.TestCase):
    """Code a pull request runs never holds a package write."""

    def test_no_job_a_pull_request_reaches_holds_packages_write(self):
        doc = yaml.safe_load(WORKFLOW.read_text())
        on = doc.get("on", doc.get(True))
        self.assertIn("pull_request", on)
        self.assertNotEqual((doc.get("permissions") or {}).get("packages"), "write",
                            "the workflow grants packages: write to every job")
        writers = []
        for name, job in doc["jobs"].items():
            perms = job.get("permissions")
            # A job without permissions of its own takes the workflow's.
            if not isinstance(perms, dict) or perms.get("packages") != "write":
                continue
            writers.append(name)
            cond = str(job.get("if", ""))
            with self.subTest(job=name):
                self.assertIn("github.event_name != 'pull_request'", cond,
                              f"job {name} holds packages: write and a pull request reaches it")
                self.assertIn("github.ref == 'refs/heads/main'", cond,
                              f"job {name} holds packages: write and a branch dispatch reaches it")
        self.assertEqual(writers, ["publish"])


if __name__ == "__main__":
    unittest.main()
