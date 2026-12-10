#!/usr/bin/env python3
"""A grant-keyd standby runs only on an image that knows standby, and the deploy
says so when it does not run (GB-494).

(b) tasks/standby-image-known.yml: with grant_keyd_standby true, the role refuses
    before anything is changed unless grant_keyd_image pins a digest that
    ops/goatbuilder/image-features.yaml lists under grant-keyd: standby: images:
    (the file join-node reads). An empty list is refused the same way, naming the
    file and what to list; a file not of that shape is refused with GB-486.
(a) tasks/standby-running.yml: after the containers start, the role waits for
    grant-keyd to be running, not restarting, with the same restart count across
    the settle window, and healthy when it has a healthcheck; otherwise the deploy
    fails naming the image.

Both run with ansible-playbook; docker is a stand-in on PATH that prints the
container state the case gives.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_grant_keyd_standby_image.py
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
ROLE = ROOT / "ops/ansible/roles/grant-keyd"
D1, D2 = "a" * 64, "b" * 64
IMAGE = f"ghcr.io/example/grant-keyd@sha256:{D1}"


def need_ansible(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class Base(unittest.TestCase):
    def setUp(self):
        need_ansible(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def play(self, tasks, v, env=None):
        p = self.tmp / "play.yml"
        p.write_text(json.dumps([{"hosts": "localhost", "gather_facts": False, "vars": v,
                                  "tasks": [{"ansible.builtin.import_tasks": str(ROLE / "tasks" / tasks)}]}]))
        return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(p)],
                              capture_output=True, text=True, timeout=180,
                              env={**os.environ, "ANSIBLE_NOCOLOR": "1", **(env or {})})


class ImageKnowsStandby(Base):
    def run_with(self, features, image=IMAGE, standby=True):
        f = self.tmp / "image-features.yaml"
        if features is not None:
            f.write_text(features if isinstance(features, str) else yaml.safe_dump(features))
        return self.play("standby-image-known.yml", {
            "grant_keyd_standby": standby, "grant_keyd_image": image,
            "grant_keyd_standby_digests_file": str(f)})

    def listing(self, *digests):
        return {"grant-keyd": {"standby": {"images": [f"sha256:{d}" for d in digests]}}}

    def refused(self, code, *words, **kw):
        r = self.run_with(**kw)
        self.assertNotEqual(r.returncode, 0, f"not refused: {kw}")
        for w in (code, *words):
            self.assertIn(w, r.stdout, r.stdout)

    def test_a_listed_image_passes(self):
        r = self.run_with(self.listing(D2, D1))
        self.assertEqual(r.returncode, 0, r.stdout)
        r = self.run_with(self.listing(D2, D1.upper()), image=f"ghcr.io/example/grant-keyd:v1@sha256:{D1}")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_an_image_not_listed_is_refused_naming_what_to_list(self):
        self.refused("GB-494", f"sha256:{D1}", "image-features.yaml", f"sha256:{D2}", features=self.listing(D2))
        self.refused("GB-494", f"sha256:{D1}", "image-features.yaml", "grant-keyd: standby: images:", features=self.listing())
        self.refused("GB-494", "no digest", features=self.listing(D1), image="ghcr.io/example/grant-keyd:latest")

    def test_a_file_not_of_that_shape_is_refused(self):
        self.refused("GB-486", "image-features.yaml", features=None)
        self.refused("GB-486", features={"grant-keyd": {"standby": {}}})
        self.refused("GB-486", features={"grant-keyd": {"standby": {"images": "sha256:" + D1}}})
        self.refused("GB-486", features={"grant-keyd": {"standby": {"images": ["not-a-digest"]}}})
        self.refused("GB-486", features="grant-keyd: [unclosed\n")

    def test_not_a_standby_is_not_judged(self):
        r = self.run_with(self.listing(), standby=False)
        self.assertEqual(r.returncode, 0, r.stdout)


class StandbyRunning(Base):
    """docker inspect prints one state per call, in order; the last repeats."""

    def run_with(self, *states, standby=True):
        bin_ = self.tmp / "bin"
        bin_.mkdir(exist_ok=True)
        (self.tmp / "states.json").write_text(json.dumps(list(states)))
        (self.tmp / "n").unlink(missing_ok=True)
        (bin_ / "docker").write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys, pathlib\n"
            f"d = pathlib.Path({str(self.tmp)!r})\n"
            "assert sys.argv[1:3] == ['inspect', 'grant-keyd'], sys.argv\n"
            "s = json.loads((d / 'states.json').read_text()); n = d / 'n'\n"
            "i = int(n.read_text()) if n.exists() else 0; n.write_text(str(i + 1))\n"
            "print(json.dumps([s[min(i, len(s) - 1)]]))\n")
        (bin_ / "docker").chmod(0o755)
        return self.play("standby-running.yml", {
            "grant_keyd_standby": standby, "grant_keyd_image": IMAGE,
            "grant_keyd_standby_settle_secs": 0, "grant_keyd_standby_wait_retries": 2,
            "grant_keyd_standby_wait_delay": 0},
            env={"PATH": f"{bin_}:{os.environ['PATH']}"})

    @staticmethod
    def st(status="running", restarts=0, health=None):
        s = {"State": {"Status": status, "Running": status == "running",
                       "Restarting": status == "restarting"}, "RestartCount": restarts}
        if health:
            s["State"]["Health"] = {"Status": health}
        return s

    def test_a_steady_container_passes(self):
        for states in ([self.st()], [self.st(health="healthy")], [self.st(restarts=3)],
                       [self.st("created"), self.st(), self.st()]):
            r = self.run_with(*states)
            self.assertEqual(r.returncode, 0, f"{states}: {r.stdout}")

    def test_a_container_that_is_not_steady_fails_naming_the_image(self):
        for states in ([self.st("restarting")], [self.st("exited")],
                       [self.st(restarts=0), self.st(restarts=1)],
                       [self.st(health="unhealthy")], [self.st(health="starting")]):
            r = self.run_with(*states)
            self.assertNotEqual(r.returncode, 0, f"not refused: {states}")
            for w in ("GB-494", IMAGE):
                self.assertIn(w, r.stdout, r.stdout)

    def test_not_a_standby_is_not_waited_for(self):
        r = self.run_with(self.st("restarting"), standby=False)
        self.assertEqual(r.returncode, 0, r.stdout)


class Wiring(unittest.TestCase):
    def test_the_image_check_runs_before_anything_changes_and_the_wait_after_the_start(self):
        names = [t.get("name", "") for t in yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())]
        imports = [t.get("ansible.builtin.import_tasks") for t in yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())]
        self.assertEqual(imports[:2], ["standby-matches-site.yml", "standby-image-known.yml"])
        up = names.index("grant-keyd | bring up grant-keyd")
        self.assertEqual(imports[up + 1], "standby-running.yml")


class RepoListing(unittest.TestCase):
    """The product's own list names the grant-keyd image main built with standby:
    grant-keyd-image.yml's build of 6a345361 (ADR 1287's standby, #1943), the
    image index ghcr.io/usareur-af/grant-keyd:sha-6a34536. Every entry is a
    sha256 digest, the shape join-node and the role read."""

    STANDBY_6A34536 = "af6802b0ab6c1be45755abbf61652c84544f30792eefc719928ecf7c717a53bf"

    def test_the_list_names_the_first_image_built_with_standby(self):
        d = yaml.safe_load((ROOT / "ops/goatbuilder/image-features.yaml").read_text())
        images = d["grant-keyd"]["standby"]["images"]
        for x in images:
            self.assertRegex(x, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(images[0], f"sha256:{self.STANDBY_6A34536}", images)

    def test_a_joining_site_on_the_goatnet_wide_pin_runs_the_standby(self):
        """join-node's key service step (keyd_pinned_digest, then known.contains):
        a site whose own group_vars pin no grant_keyd_image takes group_vars/all's,
        and runs the standby only when that digest is listed."""
        listed = {x.split(":", 1)[1] for x in yaml.safe_load(
            (ROOT / "ops/goatbuilder/image-features.yaml").read_text())["grant-keyd"]["standby"]["images"]}
        pin = yaml.safe_load((ROOT / "ops/ansible/group_vars/all.yml").read_text())["grant_keyd_image"]
        self.assertIn(pin.rsplit("@sha256:", 1)[1].lower(), listed, pin)


if __name__ == "__main__":
    unittest.main()
