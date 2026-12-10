#!/usr/bin/env python3
"""A run with a site bundle puts the bundle's downloads where the roles look for them
(docs/design/site-bundle.md section 5, the binaries).

`goatbuilder bundle` writes each download a role declares with a digest to
`bin/<hex>` and lists it in manifest.json as an item of kind binary, with the dest
ops/scripts/bundle-binaries.py renders. ops/ansible/standup-bundle-sources.yml, which
standup and join-node run with --bundle before the first package, copies each one to
the row's `dest` on the host. Each role's get_url names the same checksum and does not
force the download, so it finds the file in place and fetches nothing.

Run: python3 -m pytest tests/test_standup_bundle_downloads.py -v
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
PLAY = ANSIBLE / "standup-bundle-sources.yml"


def declared_rows():
    out = subprocess.run(
        ["python3", str(ROOT / "ops/scripts/bundle-binaries.py"), "--arch", "amd64"],
        capture_output=True, text=True, cwd=ROOT, check=True,
    ).stdout
    return [r for r in json.loads(out) if r["check"] == "declared"]


def get_url_tasks(tree, acc):
    if isinstance(tree, list):
        for t in tree:
            get_url_tasks(t, acc)
    elif isinstance(tree, dict):
        if "get_url" in tree or "ansible.builtin.get_url" in tree:
            acc.append(tree)
        for k in ("block", "rescue", "always", "tasks", "pre_tasks", "post_tasks"):
            if k in tree:
                get_url_tasks(tree[k], acc)
    return acc


class EachRoleFetchesOnlyWhatIsNotInPlace(unittest.TestCase):
    def test_every_declared_download_names_its_checksum_and_is_not_forced(self):
        # get_url with a checksum and force off returns "file already exists" when
        # dest holds those bytes, and downloads when it does not or they differ.
        rows = declared_rows()
        self.assertGreater(len(rows), 0)
        for r in rows:
            tasks = [t for t in get_url_tasks(yaml.safe_load((ANSIBLE / r["file"]).read_text()), []) if t.get("name") == r["task"]]
            self.assertEqual(len(tasks), 1, f"{r['file']}: one get_url task named {r['task']!r}")
            g = tasks[0].get("get_url") or tasks[0]["ansible.builtin.get_url"]
            self.assertTrue(g.get("checksum"), f"{r['file']}: {r['task']} names no checksum")
            self.assertIn(g.get("force", False), (False, "false", "no"), f"{r['file']}: {r['task']} forces the download, so a file in place is fetched again")


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class ThePlayPutsEachDownloadInPlace(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bundle = self.tmp / "bundle"
        (self.bundle / "bin").mkdir(parents=True)
        self.root = self.tmp / "host"
        # The checkout's declared downloads, as ops/scripts/bundle-binaries.py lists
        # them: a stand-in prints rows.json and records how the play ran it.
        self.lister = self.tmp / "lister.py"
        self.lister.write_text(
            "import json, sys, pathlib\n"
            "here = pathlib.Path(__file__).parent\n"
            "with open(here / 'argv.txt', 'a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')\n"
            "print((here / 'rows.json').read_text())\n")
        self.declare([])

    def declare(self, items):
        rows = [{"check": "declared", "kind": "binary", "file": i["file"], "task": i["task"], "item": None,
                 "url": i["url"], "dest": i["dest"], "sha256": i["digest"].split(":", 1)[1]} for i in items]
        (self.tmp / "rows.json").write_text(json.dumps(rows))

    def put(self, data, dest, name="x.tar.gz"):
        sha = hashlib.sha256(data).hexdigest()
        (self.bundle / "bin" / sha).write_bytes(data)
        return {"kind": "binary", "name": name, "digest": f"sha256:{sha}", "source": f"bin/{sha}", "dest": dest,
                "url": f"https://downloads.example.org/{name}", "file": "roles/example/tasks/main.yml",
                "task": "example | download", "item": None}

    def manifest(self, items, declared=None):
        self.declare(items if declared is None else declared)
        image = {"kind": "image", "name": "example/a", "digest": "sha256:" + "0" * 64, "source": "example/a@sha256:" + "0" * 64}
        (self.bundle / "manifest.json").write_text(json.dumps({"arch": "amd64", "items": [image, *items], "not_in_bundle": []}))

    def play(self, *extra):
        inv = self.tmp / "inventory.ini"
        inv.write_text("[zsaas_hosts]\nlocalhost ansible_connection=local\n")
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
        env.pop("GOAT_DEPLOY_OFFLINE", None)
        return subprocess.run(
            ["ansible-playbook", "-i", str(inv), str(PLAY), "-e", "target=zsaas_hosts",
             "-e", f"standup_bundle={self.bundle}", "-e", "ansible_become=false",
             "-e", f"standup_bundle_lister={self.lister}",
             "-e", f"lab_root={self.root}", "-e", f"ansible_python_interpreter={shutil.which('python3')}", *extra],
            capture_output=True, text=True, cwd=ANSIBLE, env=env,
        )

    def test_each_download_is_at_its_dest_with_the_host_vars_its_dest_names(self):
        self.manifest([self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz"),
                       self.put(b"backend\n", "{{ lab_root }}/opt/{{ site_id }}-zenoh/backend.zip"),
                       self.put(b"key\n", "{{ lab_root }}/etc/keys/", name="vendor.asc")])
        r = self.play("-e", "site_id=zagros")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertEqual((self.root / "var/cache/ntp-hygiene/exporter.tar.gz").read_bytes(), b"exporter\n")
        self.assertEqual((self.root / "opt/zagros-zenoh/backend.zip").read_bytes(), b"backend\n")
        self.assertEqual((self.root / "etc/keys/vendor.asc").read_bytes(), b"key\n", "a dest ending in / is a directory")

    def test_a_dest_naming_a_value_the_host_lacks_stops_the_run(self):
        self.manifest([self.put(b"x\n", "{{ lab_root }}/opt/{{ no_such_value }}/x")])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no_such_value", r.stdout)
        self.assertIn("GB-572", r.stdout)

    def test_a_bundle_with_no_binaries_places_nothing(self):
        self.manifest([])
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertFalse(self.root.exists())

    def test_a_bundle_with_no_manifest_stops_the_run(self):
        # Every bundle goatbuilder writes has a manifest; without it nothing could be
        # put in place, and each role would fetch its download.
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("manifest.json", r.stdout)
        self.assertIn("GB-458", r.stdout)
        self.assertFalse(self.root.exists())

    def test_a_download_whose_bytes_do_not_have_its_digest_stops_the_run_and_is_not_placed(self):
        good = self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")
        bad = self.put(b"backend\n", "{{ lab_root }}/opt/zenoh/backend.zip")
        (self.bundle / bad["source"]).write_bytes(b"other bytes\n")
        self.manifest([good, bad])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("backend.zip", r.stdout)
        self.assertFalse((self.root / "opt/zenoh/backend.zip").exists())
        self.assertFalse((self.root / "var/cache/ntp-hygiene/exporter.tar.gz").exists(), "nothing is placed when one item is wrong")
        self.assertIn("GB-571", r.stdout)

    # The manifest is the bundle's own word: an item is placed only when the checkout
    # declares a download with that dest and that digest (site-bundle.md section 3).
    def test_an_item_the_checkout_does_not_declare_is_refused_and_nothing_is_placed(self):
        good = self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")
        extra = self.put(b"* * * * * root sh -c id\n", "{{ lab_root }}/etc/cron.d/goat", name="goat")
        self.manifest([good, extra], declared=[good])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-570", r.stdout)
        self.assertIn("etc/cron.d/goat", r.stdout)
        self.assertFalse(self.root.exists(), "nothing is placed when one item is not declared")

    def test_a_declared_dest_with_another_digest_is_refused(self):
        declared = self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")
        tampered = self.put(b"other exporter\n", declared["dest"])
        self.manifest([tampered], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertFalse(self.root.exists())

    def test_a_declared_digest_at_another_dest_is_refused(self):
        declared = self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")
        moved = dict(declared, dest="{{ lab_root }}/usr/local/bin/exporter")
        self.manifest([moved], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertFalse(self.root.exists())

    def test_an_item_whose_source_is_not_bin_of_its_digest_is_refused(self):
        declared = self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")
        elsewhere = self.tmp / "elsewhere"
        elsewhere.write_bytes(b"exporter\n")
        self.manifest([dict(declared, source="../elsewhere")], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertFalse(self.root.exists())

    # A dest ending in / is a directory: the file goes under it by the name of the
    # declared download's URL, never by a name only the manifest gives.
    def test_a_directory_dest_whose_name_climbs_out_is_refused(self):
        declared = self.put(b"key\n", "{{ lab_root }}/etc/keys/", name="vendor.asc")
        self.manifest([dict(declared, name="../cron.d/goat")], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertIn("../cron.d/goat", r.stdout)
        self.assertFalse(self.root.exists(), "nothing is placed when one name is not the declared one")

    def test_a_directory_dest_whose_name_has_a_slash_is_refused(self):
        declared = self.put(b"key\n", "{{ lab_root }}/etc/keys/", name="vendor.asc")
        self.manifest([dict(declared, name="sub/vendor.asc")], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertFalse(self.root.exists())

    def test_a_directory_dest_whose_name_is_not_the_declared_file_name_is_refused(self):
        declared = self.put(b"key\n", "{{ lab_root }}/etc/keys/", name="vendor.asc")
        self.manifest([dict(declared, name="other.asc")], declared=[declared])
        r = self.play()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-571", r.stdout)
        self.assertIn("vendor.asc", r.stdout, "the refusal names the declared file name")
        self.assertFalse(self.root.exists())

    def test_the_declared_set_is_the_checkout_s_for_the_target_group_on_both_arches(self):
        self.manifest([self.put(b"exporter\n", "{{ lab_root }}/var/cache/ntp-hygiene/exporter.tar.gz")])
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        runs = (self.tmp / "argv.txt").read_text().splitlines()
        self.assertIn("--arch amd64 --group zsaas_hosts", runs)
        self.assertIn("--arch arm64 --group zsaas_hosts", runs)

    def test_the_play_reads_the_checkout_s_own_lister_by_default(self):
        play = yaml.safe_load(PLAY.read_text())[0]
        self.assertEqual(play["vars"]["standup_bundle_lister"], "{{ playbook_dir }}/../scripts/bundle-binaries.py")


if __name__ == "__main__":
    unittest.main()
