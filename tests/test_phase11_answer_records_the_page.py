#!/usr/bin/env python3
"""ops/vm-image/zero-saas/phase11-answer.mjs (LAB ONLY: the lab's stand-in for the
person at phase 11) says what the page held when it fails, so a failed sign-in can be
read from the run's record: the page's path, the names and sizes of what the page keeps
in sessionStorage and localStorage (never a value: they hold the access token), the
page's visible text, and each console error and failed or refused request seen during
the run (method, status, path). The one-time password and the token stay blanked."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "ops/vm-image/zero-saas/phase11-answer.mjs").read_text()


class RecordsThePage(unittest.TestCase):
    def test_it_listens_for_console_errors_and_failed_requests(self):
        self.assertIn("page.on('console'", SRC)
        self.assertIn("page.on('requestfailed'", SRC)
        self.assertIn("page.on('response'", SRC)

    def test_on_failure_it_prints_storage_names_and_sizes_never_values(self):
        catch = SRC[SRC.index("} catch (e) {"):]
        self.assertIn("phase11-answer: sessionStorage", catch)
        self.assertIn("phase11-answer: localStorage", catch)
        self.assertRegex(catch, r"Object\.keys\(sessionStorage\)\.map\(\(k\) => `\$\{k\}\(\$\{\(sessionStorage\.getItem\(k\) \|\| ''\)\.length\}\)`\)")
        self.assertNotRegex(catch, r"console\.error\([^)]*sessionStorage\.getItem\(k\)\)")

    def test_on_failure_it_prints_the_page_text_and_what_it_saw(self):
        catch = SRC[SRC.index("} catch (e) {"):]
        self.assertIn("phase11-answer: the page said", catch)
        self.assertIn("phase11-answer: seen:", catch)

    def test_secrets_stay_blanked_in_everything_it_prints(self):
        self.assertRegex(SRC, r"const blank = \(s\) =>")
        for line in re.findall(r"console\.error\(`phase11-answer: (?:the page said|seen:)[^\n]*", SRC):
            self.assertIn("blank(", line)


class ConsoleTextLosesQueries(unittest.TestCase):
    """A console error can quote the sign-in callback URL, whose query holds the
    authorization code and state: the record keeps each URL's path only."""

    def test_the_console_listener_strips_query_and_fragment(self):
        line = next(l for l in SRC.splitlines() if "page.on('console'" in l)
        self.assertIn("noQuery(m.text())", line)

    def test_no_query_drops_what_follows_the_path(self):
        import shutil, subprocess
        if not shutil.which("node"):
            self.skipTest("node runs the function")
        fn = next(l for l in SRC.splitlines() if l.startswith("const noQuery = "))
        js = fn + "\nconsole.log(noQuery(process.argv[1]));"
        msg = "Failed to load https://dashboard.zagros.zagros.lan/auth?code=abc123&state=xyz#frag and 'https://oauth2.zagros.zagros.lan/oauth2/auth?client_id=d&state=s' done"
        out = subprocess.run(["node", "-e", js, msg], capture_output=True, text=True, timeout=30).stdout.strip()
        self.assertEqual(out, "Failed to load https://dashboard.zagros.zagros.lan/auth and 'https://oauth2.zagros.zagros.lan/oauth2/auth' done")
        self.assertNotIn("abc123", out)


if __name__ == "__main__":
    unittest.main()
