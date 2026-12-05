#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --write-classes: the harness goatnet opens write classes.

A joining site's admin surfaces (the portal, the id console, the onboard runner)
are built by join-node only once the goatnet opens a write class
(island_write_classes; gate rows I3 and I4), and their admin-write guard reads
the list from every host of the inventory and refuses a play whose hosts carry
different lists (ops/ansible/tasks/assert-admin-write-host.yml). So
--write-classes N[,N...] rewrites the one island_write_classes line of
group_vars/all.yml, which every host reads (never a group_vars/all/ directory,
which would hide all.yml): both sites, and an obs or network-jump host too. Whether a class may be opened stays the gate G3
record's: join-node refuses a class G3 has not passed (GB-475), and the harness
does not touch that record. The step is run here as the harness writes it."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import json
import shutil

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def lines():
    return SCRIPT.read_text().splitlines()


def classes_step(net="zagros", jsite="beta", classes="2"):
    line = next(l for l in lines() if "island_write_classes" in l and "on_laptop" in l)
    cmd = re.search(r'on_laptop "cd ~/goatcore/ops/ansible/group_vars && (.*)"$', line).group(1)
    for k, v in (("$WRITE_CLASSES", classes),):
        cmd = cmd.replace(k, v)
    return cmd.replace("\\$", "$").replace('\\"', '"')


GROUPS = ("zagros_hosts", "beta_hosts", "zagros_obs_hosts", "beta_network_jump_hosts")


def run_step(d, classes="2"):
    """The step in a group_vars tree holding this repository's all.yml, which
    declares no class, and a directory for each group."""
    shutil.copy(ROOT / "ops/ansible/group_vars/all.yml", Path(d) / "all.yml")
    for g in GROUPS:
        (Path(d) / g).mkdir(exist_ok=True)
    return subprocess.run(["bash", "-c", classes_step(classes=classes)], cwd=d, capture_output=True, text=True, timeout=30)


def classes_of_every_host(d, var="island_write_classes"):
    """A variable (island_write_classes) as ansible-inventory gives it for one host in each group."""
    inv = Path(d).parent / "hosts.ini"
    inv.write_text("".join(f"[{g}]\nh-{g}\n" for g in GROUPS))
    shutil.move(str(d), str(Path(d).parent / "group_vars"))
    try:
        out = {}
        for g in GROUPS:
            r = subprocess.run(["ansible-inventory", "-i", str(inv), "--host", f"h-{g}"], capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, r.stderr
            out[g] = json.loads(r.stdout).get(var)
        return out
    finally:
        shutil.move(str(Path(d).parent / "group_vars"), str(d))


def usage(*args):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=30)


class WriteClasses(unittest.TestCase):
    def test_the_list_is_written_once_for_every_host(self):
        with tempfile.TemporaryDirectory() as d:
            p = run_step(d, "2")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(yaml.safe_load((Path(d) / "all.yml").read_text())["island_write_classes"], [2])
            self.assertFalse((Path(d) / "all").exists(), "a group_vars/all/ directory hides all.yml")
            self.assertFalse([g for g in GROUPS if any((Path(d) / g).iterdir())], "no per-group copy")

    @unittest.skipUnless(shutil.which("ansible-inventory"), "needs ansible-core (CI installs it)")
    def test_both_sites_and_the_obs_and_network_jump_hosts_carry_the_same_list(self):
        # all.yml declares island_write_classes: []; the step rewrites that one
        # line, so every host ends with the same list and the guard sees one.
        with tempfile.TemporaryDirectory() as top:
            d = Path(top) / "gv"
            d.mkdir()
            self.assertEqual(run_step(d, "2").returncode, 0)
            self.assertEqual(classes_of_every_host(d), {g: [2] for g in GROUPS})

    @unittest.skipUnless(shutil.which("ansible-inventory"), "needs ansible-core (CI installs it)")
    def test_a_value_only_all_yml_declares_is_still_read(self):
        # A group_vars/all/ directory makes Ansible skip group_vars/all.yml, and
        # every value only all.yml declares (ansible_managed among them) is gone.
        want = yaml.safe_load((ROOT / "ops/ansible/group_vars/all.yml").read_text())["ansible_managed"]
        with tempfile.TemporaryDirectory() as top:
            d = Path(top) / "gv"
            d.mkdir()
            self.assertEqual(run_step(d, "2").returncode, 0)
            self.assertEqual(classes_of_every_host(d, "ansible_managed"), {g: want for g in GROUPS})

    def test_an_all_yml_without_the_line_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            run_step(d, "2")
            (Path(d) / "all.yml").write_text("other: 1\n")
            p = subprocess.run(["bash", "-c", classes_step(classes="2")], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual((Path(d) / "all.yml").read_text(), "other: 1\n")

    def test_several_classes_and_a_second_run(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run_step(d, "1,2").returncode, 0)
            self.assertEqual(run_step(d, "1,2").returncode, 0)
            self.assertEqual(yaml.safe_load((Path(d) / "all.yml").read_text())["island_write_classes"], [1, 2])

    def test_the_step_runs_after_the_hub_step(self):
        ls = lines()
        hub = next(i for i, l in enumerate(ls) if "zz-vm-hub.yml" in l and "on_laptop" in l)
        wc = next(i for i, l in enumerate(ls) if "island_write_classes" in l and "on_laptop" in l)
        self.assertGreater(wc, hub)

    def test_a_class_outside_1_to_5_is_refused(self):
        p = usage("--write-classes", "6", "--joiner-site", "beta")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("--write-classes", p.stderr)

    def test_write_classes_needs_a_joining_site(self):
        p = usage("--write-classes", "2")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("--joiner-site", p.stderr)

    def test_the_harness_never_writes_the_g3_record(self):
        code = [l for l in lines() if not l.lstrip().startswith("#")]
        self.assertFalse([l for l in code if "island-write-class-g3" in l])

    def test_help_prints_the_option(self):
        p = usage("--help")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--write-classes N[,N...]", p.stdout)
        self.assertIn("GB-475", p.stdout)


if __name__ == "__main__":
    unittest.main()
