#!/usr/bin/env python3
"""ops/e2e/vm/types/vendor-gateway.sh: the vendor gateway in the VM harness (gate J19).

The type file is read by ops/e2e/vm/run.sh, which runs it in the vm-types workflow.
Here, without a VM:

  - every type file of the harness is a job of the vm-types workflow, and a change to
    the vendor bridge's play starts it;
  - the bridge it installs is the public pins row at its fleet pin, for both
    architectures, and the goatnet opts in to it;
  - the configuration the type gives the goatnet passes the play's own holds
    (vendor-bridge-deploy.yml goes on to the release-file role, no GB-469);
  - the track is published as the service's user, writing no bytecode into the
    installed tree, which install.sh compares with the archive on a second run;
  - the refusal case takes vendor_bridges out of the group's variables in one pushed
    commit and puts it back in another, leaving the rest as it was.

Run: python3 -m pytest tests/test_vm_type_vendor_gateway.py
"""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/vendor-gateway.sh"
WORKFLOW = ROOT / ".github/workflows/vm-types.yml"
GROUP = "zagros_vendor_gateway_hosts"


def type_vars(arch):
    script = f'VM_ARCH={arch}; . "{TYPE}"; printf "%s\\0" "$PUBLIC" "$OPT_IN" "$VG_FILE" "$GROUP_VARS" "$HOST_VARS"'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
    return out.split("\0")[:5]


def bridge_play_case():
    spec = importlib.util.spec_from_file_location("bridge_play", ROOT / "tests/test_vendor_bridge_play.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class VendorGatewayVm(unittest.TestCase):
    src = TYPE.read_text()

    def test_every_type_file_is_a_job_of_the_workflow_and_the_play_starts_it(self):
        wf = yaml.safe_load(WORKFLOW.read_text())
        matrix = wf["jobs"]["amd64"]["strategy"]["matrix"]["type"]
        types = sorted(p.stem for p in (ROOT / "ops/e2e/vm/types").glob("*.sh"))
        self.assertEqual(sorted(matrix), types)
        paths = wf[True]["pull_request"]["paths"] if True in wf else wf["on"]["pull_request"]["paths"]
        for p in ("ops/ansible/vendor-bridge-deploy.yml", "ops/ansible/files/xf-pipe-unpack.py"):
            self.assertIn(p, paths)

    def test_the_bridge_is_the_public_row_at_its_fleet_pin(self):
        rows = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
        for arch in ("amd64", "arm64"):
            public, opt_in, file_name, _, host_vars = type_vars(arch)
            self.assertEqual(public.split(), ["vendor-bridge-picogrid-ecn"])
            self.assertEqual(opt_in.split(), ["vendor-bridge-picogrid-ecn"])
            row = rows["vendor-bridge-picogrid-ecn"]
            self.assertTrue(row["opt_in"])
            self.assertEqual(row["release"]["files"][arch], file_name)
            family = yaml.safe_load(host_vars)["platform_family"]
            self.assertEqual(family, "host-class" if arch == "amd64" else "small-computer")

    def test_the_goatnets_configuration_passes_the_plays_holds(self):
        mod = bridge_play_case()
        case = mod.BridgePlay("test_no_configuration_is_refused_before_anything_is_installed")
        mod.require_ansible_playbook(self)
        gv = yaml.safe_load(type_vars("amd64")[3])
        self.assertEqual(list(gv), ["vendor_bridges"])
        try:
            r, _ = case.run_play(gv, file_name=mod.GOOD)
        finally:
            case.doCleanups()
        out = r.stdout + r.stderr
        self.assertNotIn("GB-469", out)
        self.assertIn("vendor bridge | 1 the verified archive is in place (release-file)", out)

    def test_the_track_is_published_as_the_service_user_writing_no_bytecode(self):
        # install.sh compares the installed tree with the archive when phase 13 runs
        # again: root running the archive's Python would write __pycache__ into it.
        fn = self.src[self.src.index("vg_track() {"):self.src.index("\n}\n", self.src.index("vg_track() {"))]
        line = next(l for l in fn.splitlines() if "vm_ssh" in l)
        self.assertIn("sudo -u vendor-bridges /usr/bin/python3 -I -B -", line)

    def test_the_refusal_case_takes_the_configuration_out_and_puts_it_back(self):
        _, _, _, group_vars, _ = type_vars("amd64")
        fn = self.src[self.src.index("join_13_unconfigured() {"):self.src.index("\n}\n", self.src.index("join_13_unconfigured() {")) + 3]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            subprocess.run(["git", "init", "-q", "--bare", str(d / "origin.git")], check=True)
            clone = d / "clone"
            subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
            gv = clone / "ops/ansible/group_vars" / GROUP
            gv.mkdir(parents=True)
            (gv / "vars.yml").write_text(group_vars + "\n")
            git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
            subprocess.run(git + ["add", "-A"], check=True)
            subprocess.run(git + ["commit", "-qm", "base"], check=True)
            subprocess.run(git + ["remote", "add", "origin", str(d / "origin.git")], check=True)
            subprocess.run(git + ["push", "-q", "origin", "HEAD:main"], check=True)
            # join_13 stands in for phase 13: it reads the group's variables as pushed.
            stand_in = (f'join_13() {{ git -C "{d}/origin.git" show main:ops/ansible/group_vars/{GROUP}/vars.yml; '
                        'echo "GB-469 stand-in"; return 1; }\n')
            src = f'VM_ARCH=amd64; . "{TYPE}"; GROUP={GROUP}; WORK="{d}"\n' + fn + "\n" + stand_in + "join_13_unconfigured\n"
            p = subprocess.run(["bash", "-c", src], cwd=clone, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertNotIn("vendor_bridges", p.stdout)
            self.assertIn("GB-469 stand-in", p.stdout)
            pushed = subprocess.run(["git", "-C", str(d / "origin.git"), "show", f"main:ops/ansible/group_vars/{GROUP}/vars.yml"],
                                    capture_output=True, text=True, check=True).stdout
            self.assertEqual(pushed, group_vars + "\n")
            log = subprocess.run(["git", "-C", str(d / "origin.git"), "log", "--format=%s", "main"],
                                 capture_output=True, text=True, check=True).stdout.splitlines()
            self.assertEqual(log[:2], ["vm harness: vendor_bridges put back", "vm harness: no vendor_bridges for one run"])


if __name__ == "__main__":
    unittest.main()
