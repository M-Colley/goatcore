"""The vm-types workflow runs every amd64 VM type on each Ubuntu release the
host-class family supports, 24.04 and 26.04, and keeps each release's record
apart.

Run: python3 -m unittest tests/test_vm_types_ubuntu_axis.py
"""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/vm-types.yml"


def amd64_job():
    wf = yaml.safe_load(WORKFLOW.read_text())
    return wf["jobs"]["amd64"]


class Amd64JobRunsEachRelease(unittest.TestCase):
    def test_the_matrix_has_both_releases(self):
        matrix = amd64_job()["strategy"]["matrix"]
        self.assertEqual([str(u) for u in matrix["ubuntu"]], ["24.04", "26.04"])

    def test_the_release_reaches_run_sh(self):
        runs = [s.get("run", "") for s in amd64_job()["steps"]]
        run = next(r for r in runs if "ops/e2e/vm/run.sh" in r)
        self.assertIn('--ubuntu "${{ matrix.ubuntu }}"', run)

    def test_the_job_name_and_record_name_carry_the_release(self):
        job = amd64_job()
        self.assertIn("${{ matrix.ubuntu }}", job["name"])
        upload = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@"))
        self.assertIn("${{ matrix.ubuntu }}", upload["with"]["name"])

    def test_an_exclude_only_ever_drops_a_26_04_run_of_a_listed_type(self):
        matrix = amd64_job()["strategy"]["matrix"]
        for ex in matrix.get("exclude", []):
            self.assertEqual(str(ex["ubuntu"]), "26.04", ex)
            self.assertIn(ex["type"], matrix["type"], ex)

    def test_a_type_whose_fix_has_landed_runs_on_26_04(self):
        # network-tap: the harness names its interfaces on 26.04 (vm.sh vm_named).
        # vendor-gateway: picogrid-ecn 0.1.1 carries a library set for Python 3.14.
        excluded = {ex["type"] for ex in amd64_job()["strategy"]["matrix"].get("exclude", [])}
        for t in ("network-tap", "vendor-gateway"):
            self.assertNotIn(t, excluded)

    def test_run_sh_takes_the_release(self):
        src = (ROOT / "ops/e2e/vm/run.sh").read_text()
        self.assertIn('--ubuntu) VM_UBUNTU="$2"', src)


if __name__ == "__main__":
    unittest.main()
