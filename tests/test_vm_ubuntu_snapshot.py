"""Every VM the harness builds comes from the dated Ubuntu in ops/e2e/vm/ubuntu-snapshot:
the dated cloud-image build, and on amd64 an apt that reads the pinned
snapshot.ubuntu.com point in time, so no run reads an archive that moves under it.

Run: python3 -m unittest tests/test_vm_ubuntu_snapshot.py
"""
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN = ROOT / "ops/e2e/vm/ubuntu-snapshot"
VM_SH = ROOT / "ops/e2e/vm/vm.sh"
WORKFLOW = ROOT / ".github/workflows/vm-types.yml"


def pins():
    snap, images = [], {}
    for line in PIN.read_text().splitlines():
        f = line.split()
        if not f or f[0].startswith("#"):
            continue
        if f[0] == "snapshot":
            snap.append(f[1])
        elif f[0] == "image":
            images[f[1]] = f[2]
        else:
            raise AssertionError(f"unknown pin line: {line}")
    return snap, images


def seed(arch, **env):
    with tempfile.TemporaryDirectory() as d:
        script = (
            f'. "{VM_SH}"; vm_mac() {{ echo 52:54:00:00:00:0$1; }}; '
            "cloud-localds() { :; }; xorriso() { :; }; vm_seed"
        )
        e = {"PATH": "/usr/bin:/bin", "VM_WORK": d, "VM_NAME": "t", "VM_ARCH": arch, "VM_TAPS": "0", **env}
        p = subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True)
        data = (pathlib.Path(d) / "seed/user-data").read_text() if p.returncode == 0 else ""
        return p, data


class PinFile(unittest.TestCase):
    def test_one_snapshot_time(self):
        snap, _ = pins()
        self.assertEqual(len(snap), 1)
        self.assertRegex(snap[0], r"^\d{8}T\d{6}Z$")

    def test_an_image_for_each_release_the_workflow_runs(self):
        _, images = pins()
        matrix = yaml.safe_load(WORKFLOW.read_text())["jobs"]["amd64"]["strategy"]["matrix"]
        for release in matrix["ubuntu"]:
            self.assertRegex(images.get(str(release), ""), r"^release-\d{8}(\.\d+)?$", release)

    def test_snapshot_is_not_older_than_any_image(self):
        snap, images = pins()
        for release, dated in images.items():
            self.assertGreaterEqual(snap[0][:8], re.search(r"\d{8}", dated).group(), release)


class GuestApt(unittest.TestCase):
    def test_amd64_reads_the_snapshot(self):
        p, data = seed("amd64")
        self.assertEqual(p.returncode, 0, p.stderr)
        doc = yaml.safe_load(data)
        want = f"https://snapshot.ubuntu.com/ubuntu/{pins()[0][0]}"
        self.assertEqual(doc["apt"]["primary"][0]["uri"], want)
        self.assertEqual(doc["apt"]["security"][0]["uri"], want)

    def test_arm64_keeps_the_image_sources(self):
        p, data = seed("arm64")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("apt", yaml.safe_load(data))

    def test_none_keeps_the_image_sources(self):
        p, data = seed("amd64", VM_SNAPSHOT="none")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("apt", yaml.safe_load(data))

    def test_a_malformed_snapshot_is_refused(self):
        p, _ = seed("amd64", VM_SNAPSHOT="latest")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("is not a YYYYMMDDTHHMMSSZ time", p.stderr)


class DatedImage(unittest.TestCase):
    def test_the_image_comes_from_the_dated_build(self):
        _, images = pins()
        with tempfile.TemporaryDirectory() as d:
            script = f'. "{VM_SH}"; vm_image'
            e = {"PATH": "/usr/bin:/bin", "VM_WORK": d, "VM_IMAGES": d, "VM_ARCH": "amd64",
                 "VM_UBUNTU": "24.04", "VM_BASE": f"file://{d}/none"}
            p = subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(f"/24.04/{images['24.04']}/SHA256SUMS", p.stderr)

    def test_an_unpinned_release_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            e = {"PATH": "/usr/bin:/bin", "VM_WORK": d, "VM_IMAGES": d, "VM_ARCH": "amd64", "VM_UBUNTU": "22.04"}
            p = subprocess.run(["bash", "-c", f'. "{VM_SH}"; vm_image'], env=e, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("pins no image for 22.04", p.stderr)

    def test_the_arm64_cache_key_reads_the_same_pin(self):
        steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]
        runs = "\n".join(s.get("run", "") for j in steps.values() for s in j.get("steps", []))
        self.assertNotIn("/24.04/release/SHA256SUMS", runs)
        self.assertIn("ops/e2e/vm/ubuntu-snapshot", runs)


if __name__ == "__main__":
    unittest.main()
