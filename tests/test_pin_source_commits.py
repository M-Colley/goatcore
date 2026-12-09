#!/usr/bin/env python3
"""A pinned first-party image carries every commit a role says it needs.

Each first-party row of ops/pins/fleet-pins.yaml (a row with an
image_workflow) names the commit its pinned image was built from
(`source_commit`). A role that depends on a change in an image says so in
ops/ansible/roles/<role>/meta/image-needs.yml, and
ops/ci/check-pin-source-commits.py refuses a pin whose source commit does not
contain that change. These cases run the checker's rules on a throwaway git
repository, then the checker itself on this tree."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "ops/ci/check-pin-source-commits.py"

spec = importlib.util.spec_from_file_location("check_pin_source_commits", CHECK)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Repo:
    """A repository with three commits in a line: old, needed, new."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        git(self.path, "init", "-q")
        git(self.path, "config", "user.email", "test@example.org")
        git(self.path, "config", "user.name", "test")
        git(self.path, "config", "commit.gpgsign", "false")
        (self.path / WORKFLOW).parent.mkdir(parents=True)
        (self.path / WORKFLOW).write_text("name: portal\n")
        git(self.path, "add", WORKFLOW)
        self.commits = {}
        for name in ("old", "needed", "new"):
            (self.path / name).write_text(name)
            git(self.path, "add", name)
            git(self.path, "commit", "-q", "-m", name)
            self.commits[name] = git(self.path, "rev-parse", "HEAD")
        self.git = mod.Git(self.path)


WORKFLOW = ".github/workflows/portal.yml"


def row(source=None, fleet="ghcr.io/o/portal@sha256:" + "a" * 64):
    r = {"var": "portal_image", "image_workflow": WORKFLOW, "fleet": fleet}
    if source is not None:
        r["source_commit"] = source
    return r


def need(commit, needed_by="tasks/router-wait.yml"):
    return {"role": "goat-zenoh-portal", "component": "portal", "commit": commit,
            "needed_by": needed_by, "what": "the portal logs its slot-fragment render"}


class Rules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Repo()
        cls.c = cls.repo.commits

    def problems(self, rows, needs, files=("tasks/router-wait.yml",)):
        return mod.problems({"components": rows}, needs, self.repo.git,
                            lambda role, path: path in files)

    def test_a_pin_built_after_the_needed_commit_passes(self):
        self.assertEqual(self.problems({"portal": row(self.c["new"])}, [need(self.c["needed"])]), [])

    def test_a_pin_built_at_the_needed_commit_passes(self):
        self.assertEqual(self.problems({"portal": row(self.c["needed"])}, [need(self.c["needed"])]), [])

    def test_a_pin_built_before_the_needed_commit_is_refused_naming_both(self):
        out = self.problems({"portal": row(self.c["old"])}, [need(self.c["needed"])])
        self.assertEqual(len(out), 1)
        for word in ("goat-zenoh-portal", "tasks/router-wait.yml", self.c["needed"][:12], self.c["old"][:12]):
            self.assertIn(word, out[0])

    def test_a_needed_row_without_source_commit_is_refused(self):
        out = self.problems({"portal": row()}, [need(self.c["needed"])])
        self.assertEqual(len(out), 1)
        self.assertIn("source_commit", out[0])

    def test_a_commit_the_repository_does_not_have_is_refused(self):
        out = self.problems({"portal": row("f" * 40)}, [need(self.c["needed"])])
        self.assertTrue(any("f" * 12 in p for p in out), out)
        out = self.problems({"portal": row(self.c["new"])}, [need("e" * 40)])
        self.assertTrue(any("e" * 12 in p for p in out), out)

    def test_a_short_or_malformed_commit_is_refused(self):
        out = self.problems({"portal": row(self.c["new"][:9])}, [])
        self.assertTrue(any("40" in p for p in out), out)

    def test_a_need_on_a_component_with_no_first_party_row_is_refused(self):
        n = need(self.c["needed"])
        n["component"] = "no-such"
        self.assertTrue(self.problems({"portal": row(self.c["new"])}, [n]))

    def test_a_need_whose_task_file_is_gone_is_refused(self):
        out = self.problems({"portal": row(self.c["new"])}, [need(self.c["needed"], "tasks/gone.yml")])
        self.assertTrue(any("tasks/gone.yml" in p for p in out), out)

    def test_a_first_party_pin_of_an_image_must_name_its_source_commit(self):
        out = self.problems({"portal": row()}, [])
        self.assertEqual(len(out), 1)
        self.assertIn("source_commit", out[0])

    def test_a_first_party_row_that_pins_no_image_needs_no_source_commit(self):
        self.assertEqual(self.problems({"portal": row(fleet=None)}, []), [])

    def test_a_pin_built_here_names_a_commit_that_has_its_workflow(self):
        r = row(self.c["new"])
        r["image_workflow"] = ".github/workflows/renamed.yml"
        out = self.problems({"portal": r}, [])
        self.assertEqual(len(out), 1, out)
        self.assertIn(".github/workflows/renamed.yml", out[0])

    def test_a_sha_tag_that_names_the_source_commit_passes(self):
        c = self.c["new"]
        r = row(c, fleet=f"ghcr.io/o/portal:sha-{c[:7]}@sha256:" + "a" * 64)
        self.assertEqual(self.problems({"portal": r}, []), [])

    def test_a_sha_tag_that_names_another_commit_is_refused(self):
        r = row(self.c["new"], fleet=f"ghcr.io/o/portal:sha-{self.c['old'][:7]}@sha256:" + "a" * 64)
        out = self.problems({"portal": r}, [])
        self.assertEqual(len(out), 1, out)
        self.assertIn(f"sha-{self.c['old'][:7]}", out[0])

    def test_a_pin_with_no_sha_tag_is_not_tied_to_a_tag(self):
        r = row(self.c["new"], fleet="ghcr.io/o/portal:v1.2.3@sha256:" + "a" * 64)
        self.assertEqual(self.problems({"portal": r}, []), [])

    def test_a_pin_built_in_another_repository_names_a_commit_of_that_repository(self):
        r = row("d" * 40)
        r["image_repository"] = "USAREUR-AF/goatstuff"
        r["image_workflow"] = ".github/workflows/elsewhere-image.yml"
        self.assertEqual(self.problems({"portal": r}, []), [])

    def test_a_pin_built_here_names_a_commit_this_repository_has(self):
        r = row("d" * 40)
        r["image_repository"] = "USAREUR-AF/goatcore"
        out = self.problems({"portal": r}, [])
        self.assertTrue(any("d" * 12 in p for p in out), out)

    def test_a_pin_built_here_is_recognised_in_any_letter_case(self):
        r = row("d" * 40)
        r["image_repository"] = "usareur-af/GoatCore"
        out = self.problems({"portal": r}, [])
        self.assertTrue(any("d" * 12 in p for p in out), out)

    def test_a_malformed_commit_of_another_repository_is_refused(self):
        r = row("d" * 12)
        r["image_repository"] = "USAREUR-AF/goatstuff"
        out = self.problems({"portal": r}, [])
        self.assertTrue(any("40" in p for p in out), out)

    def test_an_image_repository_that_is_not_owner_and_name_is_refused(self):
        r = row(self.c["new"])
        r["image_repository"] = "goatstuff"
        out = self.problems({"portal": r}, [])
        self.assertTrue(any("<owner>/<name>" in p for p in out), out)

    def test_a_workflow_of_this_repository_cannot_name_another_repository(self):
        r = row("d" * 40)
        r["image_repository"] = "USAREUR-AF/goatstuff"
        out = mod.problems({"components": {"portal": r}}, [], self.repo.git,
                           lambda role, path: True, lambda path: path == ".github/workflows/portal.yml")
        self.assertEqual(len(out), 1, out)
        self.assertIn("USAREUR-AF/goatstuff", out[0])

    def test_a_need_on_an_image_built_in_another_repository_is_refused(self):
        r = row("d" * 40)
        r["image_repository"] = "USAREUR-AF/goatstuff"
        out = self.problems({"portal": r}, [need(self.c["needed"])])
        self.assertEqual(len(out), 1, out)
        self.assertIn("USAREUR-AF/goatstuff", out[0])

    def test_an_exempt_pin_with_a_reason_and_an_owner_needs_no_source_commit(self):
        r = row()
        r["exempt"] = {"reason": "moves with the upgrade", "owner": "enc-netbird"}
        self.assertEqual(self.problems({"portal": r}, []), [])

    def test_an_exempt_entry_without_an_owner_is_refused(self):
        for bad in ({"reason": "moves with the upgrade"}, {"reason": "x", "owner": " "}, "because"):
            r = row()
            r["exempt"] = bad
            out = self.problems({"portal": r}, [])
            self.assertTrue(any("reason and an owner" in p for p in out), (bad, out))

    def test_an_exempt_entry_on_a_row_that_needs_none_is_refused(self):
        r = row(self.c["new"])
        r["exempt"] = {"reason": "stale", "owner": "enc-x"}
        out = self.problems({"portal": r}, [])
        self.assertEqual(len(out), 1, out)
        self.assertIn("needs none", out[0])

    def test_a_need_on_an_exempt_row_is_refused(self):
        r = row()
        r["exempt"] = {"reason": "moves with the upgrade", "owner": "enc-x"}
        out = self.problems({"portal": r}, [need(self.c["needed"])])
        self.assertEqual(len(out), 1, out)
        self.assertIn("exempt", out[0])

    def test_an_overlay_null_workflow_where_goatcore_builds_one_needs_exempt(self):
        upstream = {"components": {"spire": {"image_workflow": ".github/workflows/spire-fips-image.yml",
                                             "fleet": "ghcr.io/o/spire@sha256:" + "b" * 64}}}
        r = {"var": "spire_image", "image_workflow": None, "fleet": "ghcr.io/spiffe/spire-server@sha256:" + "c" * 64}
        out = mod.problems({"components": {"spire": r}}, [], self.repo.git, lambda role, path: False,
                           this_repository="example-org/overlay", upstream=upstream)
        self.assertEqual(len(out), 1, out)
        self.assertIn("spire-fips-image.yml", out[0])
        r["exempt"] = {"reason": "the FIPS build replaces it after wave 1", "owner": "enc-spire"}
        self.assertEqual(mod.problems({"components": {"spire": r}}, [], self.repo.git, lambda role, path: False,
                                      this_repository="example-org/overlay", upstream=upstream), [])

    def test_an_overlay_names_its_own_repository_for_pins_built_there(self):
        r = row("d" * 40)
        r["image_repository"] = "example-org/overlay"
        out = mod.problems({"components": {"portal": r}}, [], self.repo.git, lambda role, path: False,
                           this_repository="example-org/overlay")
        self.assertTrue(any("not in this repository's history" in p for p in out), out)

    def test_a_third_party_row_needs_no_source_commit(self):
        rows = {"x": {"var": "x_image", "fleet": "docker.io/x@sha256:" + "c" * 64}}
        self.assertEqual(self.problems(rows, []), [])


SHALLOW = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-shallow-repository"],
                         capture_output=True, text=True).stdout.strip() != "false"


@unittest.skipIf(SHALLOW, "a shallow checkout has no ancestry to read; the pin-source-commits job "
                          "(.github/workflows/ansible-syntax-check.yml) runs these with the full history")
class ThisTree(unittest.TestCase):
    def test_the_checker_passes_on_this_tree(self):
        r = subprocess.run([sys.executable, str(CHECK)], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_portal_role_declares_the_boot_render_it_waits_for(self):
        needs = mod.load_needs(ROOT)
        got = [n for n in needs if n["role"] == "goat-zenoh-portal" and n["needed_by"] == "tasks/router-wait.yml"]
        self.assertEqual(len(got), 1, needs)
        self.assertTrue(got[0]["commit"].startswith("69f4a7450"))

    def test_the_store_role_declares_the_installer(self):
        needs = mod.load_needs(ROOT)
        got = [n for n in needs if n["role"] == "goat-zenoh-portal-store" and n["needed_by"] == "tasks/schema-install.yml"]
        self.assertEqual(len(got), 1, needs)
        self.assertTrue(got[0]["commit"].startswith("e1d6cbbec"))


if __name__ == "__main__":
    unittest.main()
