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
  - every row with a declared digest has a URL a bundle can fetch it from when
    it is built: its rendered URL, or, where the role learns the URL at run time
    (a mirror probe, a release API), `bundle_urls`, the addresses the role
    itself would use, in its order (ADR 1279 decision 5);
  - with the goatnet's release mirror (goat_release_mirror_base) in the site's
    variables, the mirror is the first of those addresses;
  - --group <name> reads the group's variables from the checkout's group_vars
    (<name>.yml, then each file of <name>/), as Ansible would for its hosts;
  - every get_url the download gate walks is a row;
  - an architecture picks its own file and digest (chrony_exporter);
  - a get_url with no declared checksum stops the list, naming its file and
    task, and nothing is printed on standard output;
  - a role's task file that is included only under a condition the site's
    variables make false is "unselected" (goat-get's goatbuilder payload is off
    unless goat_get_goatbuilder_enabled);
  - with --preset lite, a playbook no goatlite runs (one outside the goatlite
    plays record and the playbooks those import) is "unselected", so on a
    goatlite every download has a declared digest or is unselected.

Run: python3 -m pytest tests/test_bundle_binaries.py
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/bundle-binaries.py"
sys.path.insert(0, str(ROOT / "ops/scripts"))
import ansible_downloads  # noqa: E402


def yaml_load(rel):
    import yaml
    return yaml.safe_load((ROOT / rel).read_text())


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

    def test_every_declared_digest_has_a_url_the_bundle_can_fetch(self):
        for arch, items in self.lists.items():
            for row in items:
                if row["check"] != "declared":
                    continue
                where = f"{arch} {row['file']} {row['task']!r} {row['item']!r}"
                urls = [row["url"]] if row["url"] else row.get("bundle_urls") or []
                self.assertTrue(urls, f"{where}: no URL a bundle can fetch it from")
                for u in urls:
                    self.assertRegex(u, r"^https://[^{}\s]+$", where)
                if row["url"] is None and row["item"]:
                    self.assertTrue(all(u.endswith("/" + row["item"]) for u in urls), where)

    def test_the_goatnet_release_mirror_comes_first(self):
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "vars.yml"
            v.write_text('goat_release_mirror_base: "https://downloads.example.org"\n')
            r = rows("amd64", "--vars", str(v))
            self.assertEqual(r.returncode, 0, r.stderr)
            got = [x for x in json.loads(r.stdout) if x["file"] == "roles/goat-get/tasks/deploy.yml"
                   and x["item"] == "goat-linux-amd64"]
            self.assertEqual(len(got), 1, got)
            tag = yaml_load("ops/ansible/roles/goat-get/defaults/main.yml")["goat_get_release_tag"]
            self.assertEqual(got[0]["bundle_urls"][0], f"https://downloads.example.org/cli/{tag}/goat-linux-amd64")
            self.assertTrue(got[0]["bundle_urls"][-1].startswith("https://github.com/"), got[0])

    def test_a_group_s_variables_are_read_from_group_vars(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            subprocess.run(["cp", "-r", str(ROOT / "ops/ansible"), str(root / "ansible")], check=True)
            (root / "ops").mkdir()
            (root / "ansible").rename(root / "ops/ansible")
            g = root / "ops/ansible/group_vars/pasture_hosts"
            g.mkdir()
            (g / "release.yml").write_text('goat_release_mirror_base: "https://downloads.example.org"\n')
            r = rows("amd64", "--root", d, "--group", "pasture_hosts")
            self.assertEqual(r.returncode, 0, r.stderr)
            got = [x for x in json.loads(r.stdout) if x["item"] == "goat-linux-amd64"]
            self.assertTrue(got[0]["bundle_urls"][0].startswith("https://downloads.example.org/cli/"), got)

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


    def test_on_a_goatlite_every_download_has_a_digest_or_is_unselected(self):
        r = rows("amd64", "--preset", "lite")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        carried = [(x["file"], x["task"], x["check"]) for x in got if x["check"] != "unselected" and not x["sha256"]]
        self.assertEqual(carried, [], "a goatlite download no bundle can carry")
        # An internet goatlite's phase 7 runs goat-relay-deploy.yml with
        # --skip-tags archive_load: the offline image archive is unselected, and
        # every other download of the play carries its digest.
        relay = {x["task"]: x for x in got if x["file"] == "goat-relay-deploy.yml"}
        self.assertEqual(relay["Download the goat-relay image archive from its presigned URL"]["check"], "unselected", relay)
        self.assertTrue(all(x["sha256"] for t, x in relay.items() if x["check"] != "unselected"), relay)

    def test_the_goatbuilder_payload_is_unselected_until_the_site_turns_it_on(self):
        payload = [x for x in self.lists["amd64"] if x["file"] == "roles/goat-get/tasks/goatbuilder.yml"]
        self.assertTrue(payload and all(x["check"] == "unselected" for x in payload), payload)
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "vars.yml"
            v.write_text("goat_get_goatbuilder_enabled: true\n")
            r = rows("amd64", "--vars", str(v))
            self.assertEqual(r.returncode, 0, r.stderr)
            on = [x for x in json.loads(r.stdout) if x["file"] == "roles/goat-get/tasks/goatbuilder.yml"]
            self.assertTrue(on and all(x["check"] == "verified-after" for x in on), on)


class Selection(unittest.TestCase):
    """What a site never runs is "unselected", in a checkout of two files."""

    def tree(self, d):
        a = Path(d) / "ops/ansible"
        (a / "roles/fetcher/tasks").mkdir(parents=True)
        (a / "roles/fetcher/defaults").mkdir(parents=True)
        (a / "roles/fetcher/defaults/main.yml").write_text("fetcher_extra_enabled: false\n")
        (a / "roles/fetcher/tasks/main.yml").write_text(textwrap.dedent("""\
            - name: the extra tool, when the site asks for it
              ansible.builtin.include_tasks: extra.yml
              when: fetcher_extra_enabled | bool
            """))
        get = textwrap.dedent("""\
            - name: fetch {0}
              ansible.builtin.get_url:
                url: https://example.org/{0}
                dest: /usr/local/bin/{0}
                checksum: "sha256:{1}"
            """)
        (a / "roles/fetcher/tasks/extra.yml").write_text(get.format("extra", "a" * 64))
        (a / "site.yml").write_text("- name: the site\n  ansible.builtin.import_playbook: used.yml\n")
        (a / "used.yml").write_text("- hosts: all\n  tasks:\n" + textwrap.indent(get.format("used", "b" * 64), "    "))
        (a / "spare.yml").write_text("- hosts: all\n  tasks:\n" + textwrap.indent(get.format("spare", "c" * 64), "    "))
        s = Path(d) / "ops/scripts/goat-standup.sh"
        s.parent.mkdir(parents=True)
        s.write_text("ansible-playbook site.yml\nansible-playbook used.yml\nansible-playbook spare.yml\n")
        g = Path(d) / "crates/goatbuilder/tests/fixtures/goatlite-plays.golden.json"
        g.parent.mkdir(parents=True)
        g.write_text(json.dumps({"lan": ["site.yml"], "internet": ["site.yml"]}))

    def checks(self, d, *extra):
        r = rows("amd64", "--root", d, *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return {x["task"]: (x["check"], x["sha256"]) for x in json.loads(r.stdout)}

    def test_an_include_the_site_turns_off_is_unselected(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            self.assertEqual(self.checks(d)["fetch extra"], ("unselected", None))
            v = Path(d) / "vars.yml"
            v.write_text("fetcher_extra_enabled: true\n")
            self.assertEqual(self.checks(d, "--vars", str(v))["fetch extra"], ("declared", "a" * 64))

    def test_a_goatlite_does_not_need_a_playbook_it_never_runs(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            every = self.checks(d)
            self.assertEqual(every["fetch spare"], ("declared", "c" * 64))
            lite = self.checks(d, "--preset", "lite")
            self.assertEqual(lite["fetch spare"], ("unselected", None))
            self.assertEqual(lite["fetch used"], ("declared", "b" * 64), "a playbook the record imports is run")



def declared(r):
    """(dest, sha256) of each declared download a bundle-binaries.py run lists."""
    assert r.returncode == 0, r.stderr
    return {(x["dest"], x["sha256"]) for x in json.loads(r.stdout) if x["check"] == "declared" and x["sha256"]}


class AGoatliteBundleCarriesOnlyWhatItsRunDeclares(unittest.TestCase):
    maxDiff = None
    """goatbuilder bundle lists a goatlite's downloads (--preset lite) from goatlite.yaml,
    before the run's phase 1 has rendered its group_vars. The run's play
    (standup-bundle-sources.yml) lists them after the render (--group), and refuses a
    bundle item it does not declare (GB-570). So every download the writer lists is one
    the run declares: the writer reads the value set the render writes."""

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen")
    def test_every_download_the_writer_lists_is_declared_by_the_run_after_the_render(self):
        import importlib.util
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copytree(ROOT / "ops", root / "ops", ignore=shutil.ignore_patterns("__pycache__"))
            golden = "crates/goatbuilder/tests/fixtures/goatlite-plays.golden.json"
            (root / golden).parent.mkdir(parents=True)
            shutil.copy(ROOT / golden, root / golden)
            # goatlite.yaml names the administrator's public key: a throwaway one.
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "admin@example.org", "-f", str(root / "admin")], check=True)
            (root / "goatlite.yaml").write_text(textwrap.dedent(f"""\
                schema: goatbuilder/v1
                preset: lite
                lite:
                  name: pasture
                  host: 192.0.2.10
                  ssh_user: ubuntu
                  admin: admin@example.org
                  ssh_pubkey: {root / "admin.pub"}
                """))
            writer = declared(rows("amd64", "--root", d, "--group", "pasture_hosts", "--preset", "lite"))

            # Phase 1's render writes group_vars/pasture_hosts/vars.yml (goatlite-render.py vars_yml).
            spec = importlib.util.spec_from_file_location("goatlite_render", root / "ops/scripts/goatlite-render.py")
            render = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(render)
            gv = root / "ops/ansible/group_vars/pasture_hosts"
            gv.mkdir(parents=True, exist_ok=True)
            (gv / "vars.yml").write_text(render.vars_yml(render.facts(render.load_config(root / "goatlite.yaml", "pasture"))))
            run = declared(rows("amd64", "--root", d, "--group", "pasture_hosts"))
            # What a goatlite runs needs, read after the render: the bundle carries all of it.
            needed = declared(rows("amd64", "--root", d, "--group", "pasture_hosts", "--preset", "lite"))

            self.assertTrue(writer, "the writer lists the goatlite's downloads")
            self.assertEqual(sorted(writer - run), [], "downloads the bundle would carry that the run refuses (GB-570)")
            self.assertEqual(sorted(needed - writer), [], "downloads the goatlite needs that the bundle would not carry, so the run would fetch them")
            self.assertEqual(writer, needed)
            self.assertFalse([dest for dest, _ in writer if "/goat-docs/" in dest], "a goatlite turns goat-docs off")


if __name__ == "__main__":
    unittest.main()
