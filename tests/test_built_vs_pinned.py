#!/usr/bin/env python3
"""ops/ci/check-built-vs-pinned.py: an image built on main is pinned soon after.

Each case builds a throwaway repository (a pin commit, then commits that do or
do not touch the image workflow's paths), describes the API and registry
answers as a fixture, and runs the checker's rules at a chosen time. The last
cases run the checker on this tree's pins file."""
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "ops/ci/check-built-vs-pinned.py"

spec = importlib.util.spec_from_file_location("check_built_vs_pinned", CHECK)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

WORKFLOW = ".github/workflows/portal-image.yml"
WORKFLOW_TEXT = """name: portal-image
on:
  push:
    branches: [main]
    paths:
      - 'ops/portal/**'
      - '!ops/portal/README.md'
      - '.github/workflows/portal-image.yml'
"""
PINNED = "sha256:" + "a" * 64
NEWER = "sha256:" + "b" * 64
T0 = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)


def git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


class Repo:
    """pin (the pinned build's commit), then the commits a case adds, each an hour apart."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "test@example.org")
        git(self.path, "config", "user.name", "test")
        git(self.path, "config", "commit.gpgsign", "false")
        (self.path / WORKFLOW).parent.mkdir(parents=True)
        (self.path / WORKFLOW).write_text(WORKFLOW_TEXT)
        self.hour = 0
        self.pin = self.commit("ops/portal/main.go", "feat(portal): the pinned build")

    def commit(self, path, subject, body=""):
        f = self.path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{subject}\n{self.hour}\n")
        git(self.path, "add", path)
        when = (T0 + dt.timedelta(hours=self.hour)).isoformat()
        self.hour += 1
        env = {"GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when, "PATH": "/usr/bin:/bin"}
        msg = ["-m", subject] + (["-m", body] if body else [])
        git(self.path, "commit", "-q", *msg, env=env)
        return git(self.path, "rev-parse", "HEAD")

    def evaluate(self, pins, fixture, now):
        return mod.evaluate(pins, mod.Fixture(fixture), mod.Git(self.path),
                            lambda wf: (self.path / wf).read_text(), now)


def pins(source, fleet="ghcr.io/{{ ghcr_org }}/goat-zenoh-portal@" + PINNED, **extra):
    row = {"var": "portal_image", "image_workflow": WORKFLOW, "source_commit": source, "fleet": fleet}
    row.update(extra)
    return {"components": {"portal": row}}


def run(sha, at):
    return {"head_sha": sha, "time": at.isoformat(), "url": f"https://example.org/runs/{sha[:7]}"}


def built(commit, digest, at, attested=True, runs_before=()):
    """A fixture: main's runs newest first, the image tag of each, and which digests are attested."""
    runs = [run(commit, at)] + [run(c, t) for c, t in runs_before]
    tags = {f"goat-zenoh-portal:sha-{commit[:7]}": digest}
    return {"runs": {WORKFLOW: runs}, "tags": tags, "attested": [digest] if attested else []}


class Cases(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()

    def one(self, results):
        self.assertEqual(len(results), 1)
        return results[0]

    def test_pinned_is_newest_is_quiet(self):
        fx = built(self.repo.pin, PINNED, T0)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, T0 + dt.timedelta(days=30)))
        self.assertEqual(r["state"], "current")

    def test_newer_build_under_24_hours_is_quiet(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        fx = built(c, NEWER, T0 + dt.timedelta(hours=1, minutes=20))
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, T0 + dt.timedelta(hours=20)))
        self.assertEqual(r["state"], "unpinned-recent")
        self.assertEqual([x["sha"] for x in r["commits"]], [c])

    def test_newer_build_over_24_hours_is_flagged(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        at = T0 + dt.timedelta(hours=1, minutes=20)
        fx = built(c, NEWER, at)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, at + dt.timedelta(hours=24, minutes=1)))
        self.assertEqual(r["state"], "unpinned")
        self.assertFalse(r["security"])
        body = mod.issue_body([r], at + dt.timedelta(hours=25))
        self.assertIn(mod.MARKER, body)
        self.assertIn(NEWER, body)
        self.assertIn(PINNED, body)
        self.assertIn(c[:9] + " feat(portal): a new handler", body)

    def test_age_counts_from_the_first_unpinned_build(self):
        # The newest build is an hour old, but the first change past the pin was
        # built 30 hours ago and nobody pinned it.
        first = self.repo.commit("ops/portal/a.go", "feat(portal): a")
        self.repo.hour = 29
        last = self.repo.commit("ops/portal/b.go", "feat(portal): b")
        now = T0 + dt.timedelta(hours=31)
        fx = built(last, NEWER, now - dt.timedelta(hours=1),
                   runs_before=[(first, T0 + dt.timedelta(hours=1, minutes=20))])
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, now))
        self.assertEqual(r["state"], "unpinned")
        self.assertEqual(r["since"], T0 + dt.timedelta(hours=1, minutes=20))

    def test_security_marked_build_over_2_hours_is_flagged(self):
        c = self.repo.commit("ops/portal/tls.go", "fix(sec): the portal refuses a classical-only TLS offer")
        at = T0 + dt.timedelta(hours=1, minutes=20)
        fx = built(c, NEWER, at)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, at + dt.timedelta(hours=2, minutes=1)))
        self.assertEqual(r["state"], "unpinned")
        self.assertTrue(r["security"])
        self.assertIn("(security)", mod.issue_body([r], at))

    def test_security_marked_build_under_2_hours_is_quiet(self):
        c = self.repo.commit("ops/portal/tls.go", "feat(portal): hybrid key exchange", body="ADR 1305 step 2.")
        at = T0 + dt.timedelta(hours=1, minutes=20)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), built(c, NEWER, at), at + dt.timedelta(minutes=90)))
        self.assertEqual(r["state"], "unpinned-recent")
        self.assertTrue(r["security"])

    def test_security_markers(self):
        def c(subject, body=""):
            return {"subject": subject, "body": body}
        for yes in (c("fix(sec): x"), c("fix(sec-tls)!: x"), c("fix(security): x"), c("feat(portal): x", "Implements ADR 1302."),
                    c("docs(adr): 1305-hybrid-key-exchange-everywhere.md row 4"), c("feat(x): ADR-1305 step 1")):
            self.assertTrue(mod.security_marked(yes), yes)
        for no in (c("fix(portal): x"), c("feat(secrets): x"), c("docs: ADR 1303"), c("fix(x): 13020 rows")):
            self.assertFalse(mod.security_marked(no), no)

    def test_image_with_no_attested_build_is_named_not_an_error(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        fx = built(c, NEWER, T0, attested=False)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, T0 + dt.timedelta(days=3)))
        self.assertEqual(r["state"], "no-attested-build")
        none = self.one(self.repo.evaluate(pins(self.repo.pin), {}, T0))
        self.assertEqual(none["state"], "no-attested-build")
        table = mod.summary([r], mod.Fixture({}))
        self.assertIn("| portal | goat-zenoh-portal |", table)
        self.assertIn(mod.STATE_TEXT["no-attested-build"], table)

    def test_older_attested_build_is_used_when_the_newest_is_not_attested(self):
        a = self.repo.commit("ops/portal/a.go", "feat(portal): a")
        b = self.repo.commit("ops/portal/b.go", "feat(portal): b")
        fx = {"runs": {WORKFLOW: [run(b, T0 + dt.timedelta(hours=3)), run(a, T0 + dt.timedelta(hours=2))]},
              "tags": {f"goat-zenoh-portal:sha-{b[:7]}": "sha256:" + "c" * 64,
                       f"goat-zenoh-portal:sha-{a[:7]}": NEWER},
              "attested": [NEWER]}
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, T0 + dt.timedelta(hours=4)))
        self.assertEqual(r["newest"]["commit"], a)
        self.assertEqual([x["sha"] for x in r["commits"]], [a])

    def test_rebuild_with_no_change_to_the_paths_is_dated_from_the_build(self):
        self.repo.commit("docs/other.md", "docs: unrelated")
        self.repo.commit("ops/portal/README.md", "docs(portal): the README the paths exclude")
        head = git(self.repo.path, "rev-parse", "HEAD")
        at = T0 + dt.timedelta(hours=2)
        fx = built(head, NEWER, at)
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, at + dt.timedelta(hours=23)))
        self.assertEqual((r["state"], r["detail"]), ("unpinned-recent", "rebuild"))
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, at + dt.timedelta(hours=25)))
        self.assertEqual((r["state"], r["detail"]), ("unpinned", "rebuild"))

    def test_a_source_commit_ahead_of_the_build_does_not_make_the_pin_current(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        fx = built(self.repo.pin, NEWER, T0)
        r = self.one(self.repo.evaluate(pins(c), fx, T0 + dt.timedelta(days=10)))
        self.assertEqual((r["state"], r["detail"]), ("unpinned", "claims-ahead"))

    # The laptop coordinator's case: the pin kept an old digest while its tag and
    # source_commit moved to the newest build. Only the digest proves the image.
    def test_old_digest_with_the_newest_builds_commit_is_flagged_at_once(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        at = T0 + dt.timedelta(hours=1)
        fx = built(c, NEWER, at)
        moved = pins(c, fleet=f"ghcr.io/{{{{ ghcr_org }}}}/goat-zenoh-portal:sha-{c[:7]}@{PINNED}")
        r = self.one(self.repo.evaluate(moved, fx, at + dt.timedelta(minutes=5)))
        self.assertEqual((r["state"], r["detail"]), ("unpinned", "claims-newest"))
        body = mod.issue_body([r], at)
        self.assertIn(PINNED, body)
        self.assertIn(NEWER, body)
        self.assertIn("flagged at once", body)

    def test_old_digest_with_a_source_commit_moved_past_the_changes_is_not_current(self):
        a = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        b = self.repo.commit("docs/other.md", "docs: unrelated")
        at = T0 + dt.timedelta(hours=3)
        fx = built(b, NEWER, at)
        r = self.one(self.repo.evaluate(pins(a), fx, at + dt.timedelta(hours=25)))
        self.assertEqual((r["state"], r["detail"]), ("unpinned", "rebuild"))

    def test_same_digest_is_current_whatever_source_commit_says(self):
        c = self.repo.commit("ops/portal/handler.go", "feat(portal): a new handler")
        fx = built(c, PINNED, T0 + dt.timedelta(hours=1))
        r = self.one(self.repo.evaluate(pins(self.repo.pin), fx, T0 + dt.timedelta(days=30)))
        self.assertEqual(r["state"], "current")

    def test_rows_it_does_not_judge(self):
        p = pins(self.repo.pin, fleet=None)
        p["components"]["herd"] = {"image_workflow": ".github/workflows/herd.yml", "image_repository": "o/goatstuff",
                                   "fleet": "ghcr.io/o/herd@" + PINNED, "source_commit": "f" * 40}
        p["components"]["vendor"] = {"var": "x", "image_workflow": None, "fleet": "docker.io/x@" + PINNED}
        r = self.one(self.repo.evaluate(p, {}, T0))
        self.assertEqual((r["component"], r["state"]), ("portal", "no-pin"))

    def test_a_fleet_value_it_cannot_read_is_an_error(self):
        with self.assertRaises(ValueError):
            self.repo.evaluate(pins(self.repo.pin, fleet="ghcr.io/o/portal:latest"), {}, T0)

    def test_pathspecs(self):
        self.assertEqual(mod.pathspecs(WORKFLOW_TEXT),
                         [":(glob)ops/portal/**", ":(exclude,glob)ops/portal/README.md",
                          ":(glob).github/workflows/portal-image.yml"])
        self.assertEqual(mod.pathspecs("on:\n  push:\n    branches: [main]\n"), [])
        self.assertEqual(mod.pathspecs("on: [push]\n"), [])

    def test_cli_with_a_fixture(self):
        c = self.repo.commit("ops/portal/handler.go", "fix(sec): a fix")
        pinsfile = self.repo.path / mod.PINS
        pinsfile.parent.mkdir(parents=True)
        pinsfile.write_text(json.dumps(pins(self.repo.pin)))
        fx = self.repo.path / "fixture.json"
        fx.write_text(json.dumps(built(c, NEWER, T0 + dt.timedelta(hours=1))))
        out = self.repo.path / "summary.md"
        p = subprocess.run([sys.executable, str(CHECK), "--root", str(self.repo.path), "--fixture", str(fx),
                            "--repository", mod.pins_rules.THIS_REPOSITORY,
                            "--now", "2026-12-01T16:00:00Z", "--summary", str(out)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("1 flagged of 1 rows", p.stdout)
        self.assertIn("(security)", out.read_text())
        self.assertIn("GitHub API calls: 2. Registry reads: 1.", out.read_text())


class ThisTree(unittest.TestCase):
    def test_every_built_row_is_read(self):
        pins = mod.yaml.safe_load((ROOT / mod.PINS).read_text())
        results = mod.evaluate(pins, mod.Fixture({}), mod.Git(ROOT), lambda wf: (ROOT / wf).read_text(), T0)
        self.assertTrue(results)
        for r in results:
            self.assertIn(r["state"], ("no-attested-build", "no-pin"), r["component"])
            self.assertTrue(r["image"] or r["state"] == "no-pin", r["component"])


if __name__ == "__main__":
    unittest.main()
