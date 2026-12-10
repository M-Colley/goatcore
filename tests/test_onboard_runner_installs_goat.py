"""The onboard-runner play puts goat on a host that has none, from the pinned
release, verified, before the step that requires it. A founder stand-up
reaches the runner on a host nothing has installed goat on."""
import pathlib
import unittest

import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1] / "ops/ansible/roles/onboard-runner"


def names(tasks):
    return [t.get("name", "") for t in tasks]


class InstallsGoat(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        self.defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())

    def test_the_release_install_comes_before_the_requirement(self):
        n = names(self.tasks)
        install = n.index("Install the pinned goat-cli release on a host with no usable goat")
        require = next(i for i, x in enumerate(n) if x.startswith("Require goat >="))
        probe = n.index("Probe the host goat binary version")
        self.assertLess(install, probe)
        self.assertLess(probe, require)

    def test_nothing_is_installed_unverified(self):
        block = next(t for t in self.tasks if t.get("name", "").startswith("Install the pinned goat-cli release"))["block"]
        self.assertNotIn("curl", str(block))
        fetch = [t["ansible.builtin.get_url"] for t in block if "ansible.builtin.get_url" in t]
        self.assertEqual(len(fetch), 1)
        self.assertEqual(fetch[0]["dest"], "{{ onboard_runner_goat_bin_host }}")
        self.assertEqual(fetch[0]["checksum"], "sha256:{{ onboard_runner_goat_release_sha256"
                         "[onboard_runner_goat_release_tag][onboard_runner_goat_release_asset] }}")
        n = names(block)
        self.assertLess(n.index("The release asset has a declared digest"),
                        n.index("Download the release asset, checked against its declared digest, and install it"))

    def test_the_declared_digests_are_goat_gets_for_the_same_tag(self):
        goat_get = yaml.safe_load((ROLE.parent / "goat-get/defaults/main.yml").read_text())
        mine = self.defaults["onboard_runner_goat_release_sha256"]
        self.assertIn(goat_get["goat_get_release_tag"], mine)
        for tag, assets in mine.items():
            self.assertEqual(set(assets), {"goat-linux-amd64", "goat-linux-arm64"}, tag)
            theirs = goat_get["goat_get_release_sha256"].get(tag, {})
            for asset, digest in assets.items():
                self.assertEqual(digest, theirs.get(asset), f"{tag} {asset}")

    def test_a_host_with_a_usable_goat_or_a_served_copy_is_left_alone(self):
        block = next(t for t in self.tasks if t.get("name", "").startswith("Install the pinned goat-cli release"))
        when = " ".join(str(w) for w in block["when"])
        self.assertIn("onboard_runner_served_bin.stat.exists", when)
        self.assertIn("onboard_runner_min_goat_version", when)

    def test_one_pin(self):
        self.assertIn("goat_get_release_tag", self.defaults["onboard_runner_goat_release_tag"])


if __name__ == "__main__":
    unittest.main()
