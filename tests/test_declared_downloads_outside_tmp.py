"""A file a role downloads lands outside /tmp, so a site bundle can place it first.

A site bundle carries each declared download under bin/<sha256> and places it at
the task's dest during the stand-up (docs/design/site-bundle.md). get_url with a
declared checksum then finds the file, checks it and fetches nothing. A dest under
/tmp does not hold the file until the role runs: the baseline play can reboot the
host after the files are placed, and a host whose /tmp is a tmpfs empties it on
every boot. The download is then made from the internet after all.

The rows are ops/scripts/bundle-binaries.py's, for both architectures.
"""
import functools
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LIST = os.path.join(ROOT, "ops", "scripts", "bundle-binaries.py")


@functools.lru_cache(maxsize=None)
def rows(arch):
    o = subprocess.run([sys.executable, LIST, "--arch", arch, "--root", ROOT],
                       capture_output=True, text=True, cwd=ROOT)
    if o.returncode != 0:
        raise AssertionError("bundle-binaries.py --arch %s: rc %d: %s" % (arch, o.returncode, o.stderr))
    text = o.stdout.strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    return data


class DeclaredDownloadsOutsideTmp(unittest.TestCase):
    def test_no_declared_download_lands_under_tmp(self):
        found = []
        for arch in ("amd64", "arm64"):
            for r in rows(arch):
                dest = r.get("dest") or ""
                if dest == "/tmp" or dest.startswith("/tmp/"):
                    found.append("%s (%s): %s -> %s" % (r.get("file"), arch, r.get("task"), dest))
        self.assertEqual(found, [])

    def test_the_lab_finding_is_among_the_rows(self):
        names = [r.get("url") or "" for r in rows("arm64")]
        self.assertTrue(any("chrony_exporter" in n for n in names), "chrony_exporter is a declared download")


if __name__ == "__main__":
    unittest.main()
