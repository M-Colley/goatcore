"""Every Ubuntu release a platform family's model is meant to run has a container in
ops/goatbuilder/bundle-ubuntu.yaml, so `goatbuilder bundle --ubuntu <release>` can
resolve its packages (GB-539 otherwise). A release a model marks "not supported"
needs none.

Run: python3 -m unittest tests/test_bundle_ubuntu_releases.py
"""
import pathlib
import re
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
CODENAMES = {"22.04": "jammy", "24.04": "noble", "26.04": "resolute"}


def bundle_releases():
    return yaml.safe_load((ROOT / "ops/goatbuilder/bundle-ubuntu.yaml").read_text())["releases"]


def family_releases():
    wanted = {}
    for path in sorted((ROOT / "ops/goatbuilder/families").glob("*.yaml")):
        family = yaml.safe_load(path.read_text())
        for name, model in (family.get("models") or {}).items():
            for release, status in ((model.get("os") or {}).get("ubuntu") or {}).items():
                if status != "not supported":
                    wanted.setdefault(str(release), []).append(f"{family['family']}/{name}")
    return wanted


class BundleCoversEveryFamilyRelease(unittest.TestCase):
    def test_every_release_a_model_runs_has_a_container(self):
        declared = bundle_releases()
        missing = {r: m for r, m in family_releases().items() if r not in declared}
        self.assertEqual(missing, {}, "releases with no container in bundle-ubuntu.yaml, and the models that name them")

    def test_each_container_is_its_release_pinned_by_digest(self):
        for release, entry in bundle_releases().items():
            with self.subTest(release=release):
                self.assertEqual(entry["codename"], CODENAMES.get(release), "codename")
                self.assertRegex(entry["image"], r"^ubuntu:" + re.escape(release) + r"@sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
