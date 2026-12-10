#!/usr/bin/env python3
"""ops/e2e/vm/types/first-bite.sh: the rollback run (gate J20).

After the first release's cases, the type moves first-bite's pin to a second attested
release, installs it with phase 13, rolls back with `goatbuilder rollback first-bite`
and reads the first release running again. The re-pin is run here against the pins
ops/e2e/vm/run.sh writes from this type file, in a checkout with an origin to push to."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/first-bite.sh"


def type_vars(arch):
    script = f'VM_ARCH={arch}; . "{TYPE}"; printf "%s\\0" "$COMPONENTS" "$GROUP_PINS" "$FB_PIN" "$FB_PIN2" "$FB_FILE" "$FB_FILE2"'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
    return out.split("\0")[:6]


class FirstBiteRollback(unittest.TestCase):
    src = TYPE.read_text()

    def cases(self):
        return self.src[self.src.index("type_cases() {"):self.src.index("\n}\n", self.src.index("type_cases() {"))]

    def test_the_second_release_is_installed_then_rolled_back_after_the_first_releases_cases(self):
        c = self.cases()
        order = [c.index(s) for s in ("step phase-13-put-right", "step repin", "step phase-13-second-release",
                                      "step installed-second", "step rollback", "step installed-after-rollback",
                                      "step decodes-after-rollback")]
        self.assertEqual(order, sorted(order))
        self.assertIn('"$GB" rollback first-bite 1 --site "$SITE" --yes', c)
        line = next(l for l in c.splitlines() if "step installed-after-rollback" in l)
        self.assertIn('"$FB_PIN"', line)
        self.assertIn('"!$FB_PIN2"', line)

    def test_the_second_release_is_another_tag_of_the_same_signer(self):
        for arch, suffix in (("amd64", "x86_64-linux-gnu"), ("arm64", "aarch64-linux-gnu")):
            _, _, pin, pin2, f, f2 = type_vars(arch)
            self.assertEqual(pin.split("@")[0], pin2.split("@")[0])
            self.assertNotEqual(pin.split("@")[1], pin2.split("@")[1])
            self.assertRegex(pin2, r"@sha256:[0-9a-f]{64}$")
            self.assertTrue(f.endswith(suffix + ".tar.gz") and f2.endswith(suffix + ".tar.gz"), (f, f2))

    def test_the_repin_moves_the_row_and_the_groups_pin_in_one_pushed_commit(self):
        components, group_pins, pin, pin2, _, _ = type_vars("amd64")
        fn = self.src[self.src.index("fb_repin() {"):self.src.index("\n}\n", self.src.index("fb_repin() {")) + 3]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            subprocess.run(["git", "init", "-q", "--bare", str(d / "origin.git")], check=True)
            clone = d / "clone"
            subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
            # As run.sh writes them.
            (clone / "ops/pins").mkdir(parents=True)
            (clone / "ops/pins/fleet-pins.yaml").write_text(
                "goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_first_bite_hosts]\ncomponents:\n"
                "  svc:\n    var: svc_image\n    fleet: null\n" + components)
            gv = clone / "ops/ansible/group_vars/zagros_first_bite_hosts"
            gv.mkdir(parents=True)
            (gv / "pins.yml").write_text(group_pins + "\n")
            git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
            subprocess.run(git + ["add", "-A"], check=True)
            subprocess.run(git + ["commit", "-qm", "base"], check=True)
            subprocess.run(git + ["remote", "add", "origin", str(d / "origin.git")], check=True)
            subprocess.run(git + ["push", "-q", "origin", "HEAD:main"], check=True)
            src = (f'VM_ARCH=amd64; . "{TYPE}"; GROUP=zagros_first_bite_hosts\n' + fn + "\nfb_repin\n")
            p = subprocess.run(["bash", "-c", src], cwd=clone, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("pinned " + pin2, p.stdout)
            row = yaml.safe_load((clone / "ops/pins/fleet-pins.yaml").read_text())["components"]["first-bite"]
            self.assertEqual(row["fleet"], pin2)
            self.assertEqual(row["release"]["files"], {"amd64": "first-bite-1.2.0-rc.2-x86_64-linux-gnu.tar.gz",
                                                       "arm64": "first-bite-1.2.0-rc.2-aarch64-linux-gnu.tar.gz"})
            self.assertEqual(yaml.safe_load((gv / "pins.yml").read_text())["first_bite_release"], pin2)
            pushed = subprocess.run(["git", "-C", str(d / "origin.git"), "show", "main:ops/ansible/group_vars/zagros_first_bite_hosts/pins.yml"],
                                    capture_output=True, text=True, check=True).stdout
            self.assertIn(pin2, pushed)
            self.assertNotIn(pin, pushed)


if __name__ == "__main__":
    unittest.main()
