"""ops/ci/check-pin-move-link.py: a security-property fix that builds a pinned
image names its pin-move pull request (advisory). Fixture trees stand in for
ops/pins/fleet-pins.yaml and the image workflows."""
import importlib.util
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "ops/ci/check-pin-move-link.py"
D1 = REPO / "ops/ci/check-built-vs-pinned.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


m = load(SCRIPT, "check_pin_move_link")

PINS = """\
components:
  zagros-api:
    image_workflow: .github/workflows/zagros-api-image.yml
    fleet: ghcr.io/example/zagros-api@sha256:{z}
  zagros-db:
    image_workflow: .github/workflows/zagros-db-image.yml
    fleet: ghcr.io/example/zagros-db@sha256:{z}
  elsewhere:
    image_workflow: .github/workflows/elsewhere-image.yml
    fleet: ghcr.io/example/elsewhere@sha256:{z}
  no-image:
    image_workflow: null
    fleet: null
""".format(z="0" * 64)

API_WF = """\
name: zagros-api-image
on:
  push:
    branches: [main]
    paths:
      - 'ops/zagros-api/**'
      - 'ops/shared/*.go'
      - .github/workflows/zagros-api-image.yml
permissions:
  contents: read
jobs: {}
"""

DB_WF = """\
name: zagros-db-image
on:
  push:
    branches: [main]
permissions:
  contents: read
jobs: {}
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name)
        (self.repo / "ops/pins").mkdir(parents=True)
        (self.repo / "ops/pins/fleet-pins.yaml").write_text(PINS)
        wf = self.repo / ".github/workflows"
        wf.mkdir(parents=True)
        (wf / "zagros-api-image.yml").write_text(API_WF)
        (wf / "zagros-db-image.yml").write_text(DB_WF)

    def tearDown(self):
        self.tmp.cleanup()

    def run_eval(self, title, body, changed):
        return m.evaluate(title, body, changed, self.repo)


class TheFourCases(Fixture):
    def test_security_fix_with_a_pin_move_link_is_quiet(self):
        r = self.run_eval("fix(sec): zagros-api refuses an unsigned token",
                          "Closes the hole.\n\nPin move: #4242\n", ["ops/zagros-api/main.go"])
        self.assertEqual(r["result"], "quiet")
        self.assertEqual(r["link"], 4242)
        self.assertEqual(r["built"], {"zagros-api": "ops/zagros-api/main.go"})

    def test_security_fix_without_a_link_warns(self):
        r = self.run_eval("fix(sec): zagros-api refuses an unsigned token", "Closes the hole.\n",
                          ["ops/zagros-api/main.go"])
        self.assertEqual(r["result"], "warning")
        self.assertIn("Pin move: #<n>", r["why"])

    def test_a_non_security_pr_is_quiet(self):
        r = self.run_eval("fix(zagros-api): log the request id", "", ["ops/zagros-api/main.go"])
        self.assertEqual(r["result"], "quiet")
        self.assertIsNone(r["security"])

    def test_the_pin_move_itself_is_quiet(self):
        r = self.run_eval("fix(sec): pin zagros-api to the build with the token check", "",
                          ["ops/pins/fleet-pins.yaml"])
        self.assertEqual(r["result"], "quiet")
        self.assertIn("it is the pin move", r["why"])


class WhatCountsAsSecurity(Fixture):
    def test_scoped_sec_and_security_titles(self):
        for title in ("fix(sec-tls): x", "feat(security): x", "fix(sec)!: x"):
            with self.subTest(title=title):
                self.assertIsNotNone(m.security_marked(title, ""))
        for title in ("fix(secrets): x", "fix(zagros): sec fix", "docs: fix(sec) in prose"):
            with self.subTest(title=title):
                self.assertIsNone(m.security_marked(title, ""))

    def test_adr_1302_or_1305_in_title_or_body(self):
        self.assertIsNotNone(m.security_marked("fix(traefik): x", "Row 7 of ADR 1302."))
        self.assertIsNotNone(m.security_marked("fix(traefik): x (ADR-1305)", ""))
        self.assertIsNotNone(m.security_marked("fix(x): y", "docs/adr/1305-every-hop.md"))
        self.assertIsNone(m.security_marked("fix(x): y", "ADR 13020 and port 1302"))

    def test_adr_in_body_and_no_link_warns(self):
        r = self.run_eval("fix(zagros-api): token check", "Meets ADR 1305 row 4.",
                          ["ops/shared/auth.go"])
        self.assertEqual(r["result"], "warning")

    def test_same_patterns_as_the_built_vs_pinned_check(self):
        if not D1.is_file():
            self.skipTest("ops/ci/check-built-vs-pinned.py is not in this tree")
        d1 = load(D1, "check_built_vs_pinned")
        self.assertEqual(m.SECURITY_SUBJECT.pattern, d1.SECURITY_SUBJECT.pattern)
        self.assertEqual(m.SECURITY_ADR.pattern, d1.SECURITY_ADR.pattern)


class WhatCountsAsBuilding(Fixture):
    def test_security_fix_that_builds_no_pinned_image_is_quiet(self):
        r = self.run_eval("fix(sec): tighten a doc", "", ["docs/design/zagros.md", "ops/shared/sub/x.go"])
        self.assertEqual(r["result"], "quiet")
        self.assertEqual(r["built"], {})

    def test_the_workflow_file_itself_builds(self):
        r = self.run_eval("fix(sec): x", "", [".github/workflows/zagros-api-image.yml"])
        self.assertEqual(r["built"], {"zagros-api": ".github/workflows/zagros-api-image.yml"})

    def test_a_workflow_with_no_readable_filter_counts_only_by_its_file(self):
        r = self.run_eval("fix(sec): x", "", ["ops/zagros-db/schema.sql"])
        self.assertEqual(r["built"], {})
        self.assertEqual(r["unread"], ["zagros-db"])
        r = self.run_eval("fix(sec): x", "", [".github/workflows/zagros-db-image.yml"])
        self.assertEqual(r["built"], {"zagros-db": ".github/workflows/zagros-db-image.yml"})

    def test_components_built_in_another_repository_are_skipped(self):
        r = self.run_eval("fix(sec): x", "", [".github/workflows/elsewhere-image.yml"])
        self.assertEqual(r["built"], {})

    def test_glob_semantics_match_github_paths(self):
        g = m.glob_re
        self.assertTrue(g("ops/zagros-api/**").match("ops/zagros-api/a/b/c.go"))
        self.assertTrue(g("ops/shared/*.go").match("ops/shared/auth.go"))
        self.assertFalse(g("ops/shared/*.go").match("ops/shared/sub/auth.go"))
        self.assertTrue(g("**/Dockerfile").match("Dockerfile"))
        self.assertTrue(g("**/Dockerfile").match("ops/x/Dockerfile"))
        self.assertFalse(g("ops/x?.go").match("ops/x/.go"))


class TheLink(Fixture):
    def test_link_forms(self):
        for body, n in (("Pin move: #12", 12), ("pin move: #7 (rc.2)", 7),
                        ("- Pin move: https://github.com/USAREUR-AF/goatcore/pull/3170", 3170),
                        ("> **Pin move:** #9".replace("**", ""), 9)):
            with self.subTest(body=body):
                mm = m.PIN_MOVE.search(body)
                self.assertIsNotNone(mm)
                self.assertEqual(int(mm.group(1) or mm.group(2)), n)

    def test_a_mention_mid_sentence_is_not_the_line(self):
        for body in ("We will do the pin move: #12 later", "Pin move: soon", "Pin move: #"):
            with self.subTest(body=body):
                self.assertIsNone(m.PIN_MOVE.search(body))


class TheCommand(Fixture):
    def run_main(self, title, body, changed, env=None):
        bf = self.repo / "body.md"
        bf.write_text(body)
        cf = self.repo / "changed.txt"
        cf.write_text("\n".join(changed) + "\n")
        out = io.StringIO()
        old = dict(os.environ)
        os.environ.update(env or {})
        try:
            with redirect_stdout(out):
                rc = m.main(["--title", title, "--body-file", str(bf), "--changed-file", str(cf),
                             "--repo", str(self.repo)])
        finally:
            os.environ.clear()
            os.environ.update(old)
        return rc, out.getvalue()

    def test_a_warning_is_an_annotation_and_a_summary_and_exit_0(self):
        summ = self.repo / "summary.md"
        rc, out = self.run_main("fix(sec): x", "", ["ops/zagros-api/main.go"],
                                {"GITHUB_STEP_SUMMARY": str(summ)})
        self.assertEqual(rc, 0)
        self.assertIn("::warning title=Pin move link::", out)
        self.assertIn("| zagros-api | `ops/zagros-api/main.go` |", summ.read_text())

    def test_quiet_prints_no_annotation(self):
        rc, out = self.run_main("fix(sec): x", "Pin move: #5\n", ["ops/zagros-api/main.go"])
        self.assertEqual(rc, 0)
        self.assertNotIn("::warning", out)

    def test_an_unreadable_input_exits_2(self):
        rc = m.main(["--title", "x", "--body-file", str(self.repo / "missing.md"),
                     "--changed-file", str(self.repo / "missing.txt"), "--repo", str(self.repo)])
        self.assertEqual(rc, 2)


class OnThisTree(unittest.TestCase):
    def test_the_real_pins_file_reads_and_a_pinned_source_counts(self):
        """Every in-repository image workflow with a readable filter, and a path
        it lists, makes a security fix warn on this tree."""
        sys.path.insert(0, str(REPO / "ops/release"))
        import graduate
        pins = graduate.load_yaml(REPO / m.PINS_FILE)["components"]
        graduate.REPO = REPO
        name, wf = next((n, graduate.image_workflow(c)) for n, c in sorted(pins.items())
                        if graduate.image_workflow(c)["paths"])
        r = m.evaluate("fix(sec): x", "", [wf["workflow"]], REPO)
        self.assertEqual(r["result"], "warning")
        self.assertIn(name, r["built"])

    def test_the_script_runs_from_git(self):
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.returncode != 0:
            self.skipTest("not a git checkout")
        p = subprocess.run([sys.executable, str(SCRIPT), "--title", "docs: x", "--range", "HEAD", "HEAD"],
                           capture_output=True, text=True, env=dict(os.environ, PR_BODY=""))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("not a security-property fix", p.stdout)


if __name__ == "__main__":
    unittest.main()
