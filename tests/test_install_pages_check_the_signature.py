"""Every first-install page for goat and goatbuilder checks the release signature.

A SHA256SUMS or .sha256 file from the host that serves the binary shows that a download is complete,
not that the project released it; the cosign signature over SHA256SUMS shows that (the mirror is not
in the trust path: docs/design/goat-cli-mesh-download.md). So each page either runs
`cosign verify-blob` over SHA256SUMS before it installs or runs the binary, or links to the step that
does. No section that checks a digest only is called verified, and a Windows block compares the
digest before goat.exe first runs.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TUTORIAL_1 = "docs/tutorials/01-new-goatnet.md"
GUIDE = "docs/operations/goat-cli-install.md"
BOOK = "docs/goat-cli-book/src/install.md"
PAGE = "ops/ansible/roles/goat-get/templates/index.html.j2"
INSTALLS = re.compile(r"install -m 0755 \S*goat|chmod (?:\+x|0755) \S*goat")


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def section(text, heading):
    """The text from a Markdown heading to the next one at its level or above."""
    start = text.index(heading + "\n")
    level = len(heading) - len(heading.lstrip("#"))
    end = re.search(r"^#{1,%d} " % level, text[start + len(heading):], re.M)
    return text[start:start + len(heading) + end.start()] if end else text[start:]


def blocks(text):
    return re.findall(r"```\w*\n(.*?)```", text, re.S)


class InstallPagesCheckTheSignature(unittest.TestCase):
    def assert_signature_before_install(self, block, where):
        verify = block.find("cosign verify-blob")
        self.assertGreaterEqual(verify, 0, f"{where}: no cosign verify-blob")
        self.assertIn("SHA256SUMS.cosign-bundle", block[:verify], f"{where}: the bundle is downloaded first")
        digest = block.find("shasum -a 256 -c", verify)
        self.assertGreater(digest, verify, f"{where}: the binary is checked against the signed list")
        for m in re.finditer(r"install -m 0755 \S*goat", block):
            self.assertGreater(m.start(), digest, f"{where}: installs before the checks")

    def test_tutorial_1_checks_every_program_it_installs(self):
        text = section(read(TUTORIAL_1), "## 1. Get the binary")
        installing = [b for b in blocks(text) if INSTALLS.search(b)]
        self.assertEqual(len(installing), 2, "the goatbuilder block and the goat block")
        for b in installing:
            self.assert_signature_before_install(b, TUTORIAL_1)

    def test_the_readme_and_tutorial_0_link_to_the_signature_step(self):
        for path, link in (("README.md", f"({TUTORIAL_1}#1-get-the-binary)"),
                           ("docs/tutorials/00-goatlite.md", "(01-new-goatnet.md#1-get-the-binary)")):
            near = [p for p in read(path).split("\n\n") if link in p]
            self.assertTrue(any("not that the release is the one the project signed" in p for p in near),
                            f"{path}: says what the checksum does not show, beside the link")

    def test_the_guide_calls_only_a_signature_check_verified(self):
        text = read(GUIDE)
        headings = re.findall(r"^#+ .*verified.*$", text, re.M | re.I)
        self.assertEqual(headings, ["## Verified install (signature, then checksum)"])
        self.assert_signature_before_install(blocks(section(text, headings[0]))[0], GUIDE)

    def test_the_guides_unsigned_blocks_point_to_the_signature_step(self):
        text = read(GUIDE)
        self.assertIn("(#verified-install-signature-then-checksum)",
                      section(text, "## Quick install (one-liner)").split("```")[0])
        self.assertIn("/#signature", section(text, "## Mesh download (on-mesh / vendors)").split("```")[0])

    def test_the_book_checks_the_signature(self):
        text = read(BOOK)
        self.assertIn("(#verify-the-signature-then-install)", section(text, "## Quick install").split("```")[0])
        self.assert_signature_before_install(
            blocks(section(text, "## Verify the signature, then install"))[0], BOOK)

    def test_the_download_page_checks_the_signature(self):
        page = read(PAGE)
        windows, unix = page[page.index("{% if os == 'windows' %}"):].split("{% else %}")[:2]
        self.assertIn('href="#signature"', windows)
        self.assertIn('href="#signature"', unix.split("<pre>")[0], "the link is above the commands")
        step = page[page.index('<h2 id="signature">'):]
        self.assert_signature_before_install(step[step.index("<pre>"):step.index("</pre>")], PAGE)

    def test_windows_compares_the_digest_before_the_first_run(self):
        for path, text in ((GUIDE, section(read(GUIDE), "### Windows install")),
                           (BOOK, section(read(BOOK), "## Quick install")),
                           (PAGE, read(PAGE))):
            run = re.search(r'goat\.exe"?\s+--version', text)
            digest = re.search(r"certutil -hashfile|Get-FileHash", text)
            self.assertTrue(run and digest, path)
            self.assertLess(digest.start(), run.start(), path)


if __name__ == "__main__":
    unittest.main()
