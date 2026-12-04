"""ops/scripts/bundle-binaries.py lists each file the roles and the playbooks
goatbuilder runs download, for one architecture, with the digest the repository
declares for it: the binaries a site bundle carries under bin/<sha256>
(docs/design/site-bundle.md, ADR 1279 decisions 1 and 5).

Checked:
  - every row for amd64 and for arm64 carries a 64-hex digest, and its URL is
    a rendered https URL or null (learned at run time); or it is a download the
    gate lists as verified after it or measured at run time, or one the site's
    variables select none of, which carry no digest;
  - the site's variables select a download: with a netbird version and a goat
    release tag, netbird-client-pin and onboard-runner give their digests for
    the architecture;
  - every get_url the download gate walks is a row;
  - an architecture picks its own file and digest (chrony_exporter);
  - a get_url with no declared checksum stops the list, naming its file and
    task, and nothing is printed on standard output.

Run: python3 -m pytest tests/test_bundle_binaries.py
"""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/bundle-binaries.py"
sys.path.insert(0, str(ROOT / "ops/scripts"))
import ansible_downloads  # noqa: E402


def rows(arch, *extra):
    r = subprocess.run([sys.executable, str(SCRIPT), "--arch", arch, *extra],
                       capture_output=True, text=True, timeout=600)
    return r


class BundleBinaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lists = {}
        for arch in ("amd64", "arm64"):
            r = rows(arch)
            assert r.returncode == 0, r.stderr
            cls.lists[arch] = json.loads(r.stdout)

    def test_every_row_is_a_rendered_url_with_its_declared_digest(self):
        for arch, items in self.lists.items():
            self.assertTrue(items, arch)
            for row in items:
                where = f"{arch} {row['file']} {row['task']!r}"
                if row["check"] in ("verified-after", "run-time", "unselected"):
                    self.assertIsNone(row["sha256"], where)
                    continue
                self.assertEqual(row["check"], "declared", where)
                self.assertRegex(row["sha256"] or "", r"^[0-9a-f]{64}$", where)
                if row["url"] is not None:
                    self.assertRegex(row["url"], r"^https://[^{}\s]+$", where)
                self.assertIn(row["kind"], ("binary", "key", "deb"), where)

    def test_every_download_the_gate_walks_is_a_row(self):
        walked = set()
        for f in ansible_downloads.files():
            found = []
            ansible_downloads.walk(ansible_downloads.load(f), {}, found)
            walked |= {(str(f.relative_to(ansible_downloads.ANSIBLE)), name) for name, _s, _v in found}
        for arch, items in self.lists.items():
            self.assertEqual({(r["file"], r["task"]) for r in items}, walked, arch)

    def test_each_architecture_picks_its_own_file_and_digest(self):
        def chrony(arch):
            return next(r for r in self.lists[arch] if "chrony_exporter" in (r["url"] or ""))
        a, b = chrony("amd64"), chrony("arm64")
        self.assertIn("amd64", a["url"])
        self.assertIn("arm64", b["url"])
        self.assertNotEqual(a["sha256"], b["sha256"])

    def test_the_site_variables_select_a_download(self):
        import yaml
        pin = yaml.safe_load((ROOT / "ops/ansible/roles/netbird-client-pin/defaults/main.yml").read_text())
        version = sorted(pin["netbird_client_pin_deb_sha256"])[-1]
        tag = yaml.safe_load((ROOT / "ops/ansible/roles/goat-get/defaults/main.yml").read_text())["goat_get_release_tag"]
        unselected = {r["file"] for r in self.lists["amd64"] if r["check"] == "unselected"}
        self.assertIn("roles/netbird-client-pin/tasks/main.yml", unselected)
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "vars.yml"
            v.write_text(f'netbird_version: "{version}"\ngoat_get_release_tag: "{tag}"\n')
            for arch in ("amd64", "arm64"):
                r = rows(arch, "--vars", str(v))
                self.assertEqual(r.returncode, 0, r.stderr)
                got = {x["file"]: x for x in json.loads(r.stdout)
                       if x["file"] in ("roles/netbird-client-pin/tasks/main.yml", "roles/onboard-runner/tasks/main.yml")}
                self.assertEqual(got["roles/netbird-client-pin/tasks/main.yml"]["sha256"],
                                 pin["netbird_client_pin_deb_sha256"][version][arch])
                self.assertEqual(got["roles/netbird-client-pin/tasks/main.yml"]["kind"], "deb")
                self.assertRegex(got["roles/onboard-runner/tasks/main.yml"]["sha256"] or "", r"^[0-9a-f]{64}$")
                self.assertIn(f"goat-linux-{arch}", got["roles/onboard-runner/tasks/main.yml"]["url"])

    def test_a_download_with_no_declared_checksum_stops_the_list(self):
        with tempfile.TemporaryDirectory() as d:
            tasks = Path(d) / "ops/ansible/roles/fetcher/tasks/main.yml"
            tasks.parent.mkdir(parents=True)
            tasks.write_text(textwrap.dedent("""\
                - name: fetch a tool
                  ansible.builtin.get_url:
                    url: https://example.org/tool
                    dest: /usr/local/bin/tool
                """))
            r = rows("amd64", "--root", d)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(r.stdout, "")
            self.assertIn("roles/fetcher/tasks/main.yml", r.stderr)
            self.assertIn("fetch a tool", r.stderr)
            self.assertTrue(re.search(r"no declared (digest|checksum)", r.stderr), r.stderr)


if __name__ == "__main__":
    unittest.main()
