"""The snitch-bundle role installs bundle-extract on the Go Cryptographic Module and checks it twice.

tasks/bundle-extract.yml builds the helper on the controller with GOFIPS140 and refuses a build whose
`go version -m` lacks the module setting or fips140=only; Linux.yml and Darwin.yml include it only when
snitch_probe_key_inventory is empty and run the installed path. The key step logs nothing (its stdout is the
key); the task right after it fails unless it exited 0 and its start line names module v1.0.0, enabled and
enforced, and shows its stderr when it does. An edit that drops one of these fails here.
"""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/snitch-bundle/tasks"
FIPSMODE = ROOT / "ops/enrollment/internal/fipsmode/fipsmode.go"
MODULE = "v1.0.0-c2097c7c"
START_LINE = "Go Cryptographic Module v1.0.0 (GOFIPS140=v1.0.0-c2097c7c), fips140 enabled=true enforced=true"


def tasks(name):
    return yaml.safe_load((ROLE / name).read_text(encoding="utf-8"))


def named(items, prefix):
    found = [t for t in items if str(t.get("name", "")).startswith(prefix)]
    if len(found) != 1:
        raise AssertionError("%d tasks named %r" % (len(found), prefix))
    return found[0]


class BundleExtractBuild(unittest.TestCase):
    def setUp(self):
        self.items = tasks("bundle-extract.yml")

    def test_build_carries_the_module_without_cgo(self):
        build = named(self.items, "Build bundle-extract on the controller")
        self.assertEqual(build["environment"]["GOFIPS140"], MODULE)
        self.assertEqual(build["environment"]["CGO_ENABLED"], "0")
        self.assertEqual(build["delegate_to"], "localhost")
        self.assertIn("./cmd/bundle-extract", build["ansible.builtin.command"]["argv"])

    def test_build_is_refused_without_the_module_setting_and_fips140_only(self):
        check = named(self.items, "Refuse a bundle-extract not built")
        that = " ".join(check["ansible.builtin.assert"]["that"])
        self.assertIn("GOFIPS140=v1\\.0\\.0-c2097c7c", that)
        self.assertIn("fips140=only", that)

    def test_install_path_is_the_one_the_key_step_runs(self):
        install = named(self.items, "Install bundle-extract on the host")
        self.assertEqual(install["ansible.builtin.copy"]["dest"], "/usr/local/bin/bundle-extract")


class KeyStepChecksTheStartLine(unittest.TestCase):
    def test_start_line_is_the_one_fipsmode_writes(self):
        # Module version and GOFIPS140 fill the two %s; bundle-extract runs fips140=only, so %t prints true.
        self.assertIn("Go Cryptographic Module %s (GOFIPS140=%s), fips140 enabled=true enforced=%t",
                      FIPSMODE.read_text(encoding="utf-8"))

    def _check(self, name, suffix):
        items = tasks(name)
        include = named(items, "Build and install bundle-extract" + suffix)
        self.assertEqual(include["ansible.builtin.include_tasks"], "bundle-extract.yml")
        self.assertEqual(include["when"], "snitch_probe_key_inventory | length == 0")
        extract = named(items, "Extract snitch probe key from offline-enrollment bundle" + suffix)
        self.assertTrue(extract["ansible.builtin.command"]["cmd"].startswith("/usr/local/bin/bundle-extract "))
        self.assertTrue(extract["no_log"])
        check = named(items, "Check bundle-extract ran on the Go Cryptographic Module" + suffix)
        that = " ".join(check["ansible.builtin.assert"]["that"])
        self.assertIn(START_LINE, that)
        self.assertIn("bundle_extract_result.rc == 0", that)
        self.assertIn("bundle_extract_result.stderr", check["ansible.builtin.assert"]["fail_msg"])
        self.assertFalse(check.get("no_log", False))
        self.assertEqual(check["when"], extract["when"])
        key = named(items, "Set snitch_probe_key_resolved from bundle" + suffix)
        self.assertLess(items.index(include), items.index(extract))
        self.assertEqual(items.index(check), items.index(extract) + 1)
        self.assertLess(items.index(check), items.index(key))

    def test_linux(self):
        self._check("Linux.yml", "")

    def test_darwin(self):
        self._check("Darwin.yml", " (Darwin)")


if __name__ == "__main__":
    unittest.main()
