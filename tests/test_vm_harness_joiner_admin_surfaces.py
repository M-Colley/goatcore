#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --write-classes: the joining site declares its onboard runner.

With a write class open (--write-classes, gate rows I3 and I4), join-node builds
each admin surface the joining site declares. The founder's copied group_vars
leave the onboard runner off (onboard_runner_enabled, false by its role's
default), so the harness declares it in a file of its own in the joining site's
group_vars, zz-vm-admin-surfaces.yml: the founder's site is unchanged, and a run
without --write-classes is unchanged.

The runner bind-mounts the host's goat and its role requires goat >= its minimum
on the host (roles/onboard-runner, "Require goat >= ... on the host"). The
harness runs offline and its render serves no goat, so before join-node the
laptop installs its own goat, the one its provisioning built from this
checkout (~/.local/bin/goat), at /usr/local/bin/goat on the joining site's node,
and checks that it runs. Nothing is fetched. The steps are run here as the
harness writes them."""
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def lines():
    return SCRIPT.read_text().splitlines()


def write_classes_block():
    """The lines of the `if [ -n "$WRITE_CLASSES" ]` block that rewrites all.yml."""
    ls = lines()
    start = next(i for i, l in enumerate(ls)
                 if l.strip() == 'if [ -n "$WRITE_CLASSES" ]; then' and "island_write_classes" in ls[i + 1])
    end = next(i for i in range(start, len(ls)) if ls[i].strip() == "fi")
    return ls[start:end + 1]


def surfaces_step(jg="beta_hosts"):
    line = next(l for l in write_classes_block() if "zz-vm-admin-surfaces.yml" in l and "on_laptop" in l)
    cmd = re.search(r'on_laptop "cd ~/goatcore/ops/ansible/group_vars && (.*)"$', line).group(1)
    return cmd.replace("$JG", jg).replace("\\$", "$").replace('\\"', '"')


def goat_step_line():
    return next(l for l in lines() if l.lstrip().startswith("step host-goat "))


def goat_step(node_addr="10.88.0.3", user="ubuntu"):
    """The command the host-goat step runs on the laptop, with this run's values."""
    m = re.search(r'step host-goat "(.*)" \|\|', goat_step_line())
    cmd = m.group(1).replace("$NODE_ADDR", node_addr).replace("$(host_user $NODE_N)", user)
    return cmd.replace("\\$", "$").replace('\\"', '"')


class AdminSurfacesAtTheJoiningSite(unittest.TestCase):
    def test_the_flag_is_written_to_the_joining_sites_own_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "beta_hosts").mkdir()
            p = subprocess.run(["bash", "-c", surfaces_step()], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            got = yaml.safe_load((Path(d) / "beta_hosts/zz-vm-admin-surfaces.yml").read_text())
            self.assertEqual(got, {"onboard_runner_enabled": True})

    def test_a_second_run_writes_the_same_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "beta_hosts").mkdir()
            for _ in range(2):
                p = subprocess.run(["bash", "-c", surfaces_step()], cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            got = yaml.safe_load((Path(d) / "beta_hosts/zz-vm-admin-surfaces.yml").read_text())
            self.assertEqual(got, {"onboard_runner_enabled": True})

    @unittest.skipUnless(shutil.which("ansible-inventory"), "needs ansible-core (CI installs it)")
    def test_the_joining_site_declares_the_runner_and_the_founders_site_does_not(self):
        with tempfile.TemporaryDirectory() as top:
            gv = Path(top) / "group_vars"
            for g in ("zagros_hosts", "beta_hosts"):
                (gv / g).mkdir(parents=True)
            p = subprocess.run(["bash", "-c", surfaces_step()], cwd=gv, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            inv = Path(top) / "hosts.ini"
            inv.write_text("[zagros_hosts]\nmgmt-zagros-01\n[beta_hosts]\nbeta-core-1\n")
            got = {}
            for h in ("mgmt-zagros-01", "beta-core-1"):
                r = subprocess.run(["ansible-inventory", "-i", str(inv), "--host", h], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)
                v = json.loads(r.stdout)
                got[h] = v.get("onboard_runner_enabled")
            self.assertEqual(got, {"mgmt-zagros-01": None, "beta-core-1": True})

    def test_the_flag_is_declared_only_with_write_classes(self):
        self.assertTrue([l for l in write_classes_block() if "zz-vm-admin-surfaces.yml" in l])
        guarded = write_classes_block() + founder_block()
        outside = [l for l in lines() if "zz-vm-admin-surfaces.yml" in l and l not in guarded]
        self.assertFalse([l for l in outside if not l.lstrip().startswith("#")])


def founder_block():
    """The `if` block in which the founding site goes live with its onboard runner."""
    ls = lines()
    at = next(i for i, l in enumerate(ls) if l.lstrip().startswith("step founder-host-goat "))
    start = max(i for i in range(at) if ls[i].lstrip().startswith("if "))
    end = next(i for i in range(at, len(ls)) if ls[i].strip() == "fi")
    return ls[start:end + 1]


def founder_flag_step(net="zagros"):
    line = next(l for l in founder_block() if "zz-vm-admin-surfaces.yml" in l and "on_laptop" in l)
    cmd = re.search(r'on_laptop "cd ~/goatcore/ops/ansible/group_vars && (.*?)" \|\|', line).group(1)
    return cmd.replace("${NET}", net).replace("\\$", "$").replace('\\"', '"')


class TheFounderGoesLiveWithItsRunner(unittest.TestCase):
    """The drill admits a person at each site; an approval at the founder is minted by the
    founder's own runner, which the role keeps down until onboard_runner_enabled is set."""

    def test_the_block_runs_only_with_write_classes_and_a_joining_site(self):
        head = founder_block()[0]
        self.assertIn('[ -n "$WRITE_CLASSES" ]', head)
        self.assertIn('[ -n "$JSITE" ]', head)

    def test_the_flag_is_written_to_the_founders_own_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "zagros_hosts").mkdir()
            p = subprocess.run(["bash", "-c", founder_flag_step()], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            got = yaml.safe_load((Path(d) / "zagros_hosts/zz-vm-admin-surfaces.yml").read_text())
            self.assertEqual(got, {"onboard_runner_enabled": True})

    def test_goat_reaches_the_founders_core_and_runs_there(self):
        line = next(l for l in founder_block() if l.lstrip().startswith("step founder-host-goat "))
        self.assertIn("ubuntu@10.88.0.2", line)
        self.assertIn("sudo tee /usr/local/bin/goat", line)
        self.assertIn("/usr/local/bin/goat --version", line)

    def test_standup_phase_12_deploys_it_after_the_console_and_before_the_join(self):
        ls = [l.lstrip() for l in lines()]
        def first(prefix):
            return next(i for i, l in enumerate(ls) if prefix in l)
        console, goat, flag, runner = (first("step console-hub "), first("step founder-host-goat "),
                                       first("${NET}_hosts/zz-vm-admin-surfaces.yml"),
                                       first("step founder-onboard-runner "))
        join = first('step "join-$n"')
        self.assertLess(console, goat)
        self.assertLess(goat, flag)
        self.assertLess(flag, runner)
        self.assertLess(runner, join)
        self.assertIn("standup $NET$SITEARG$MODEARG --from 12 --to 12", ls[runner])


class HostGoatAtTheJoiningSite(unittest.TestCase):
    def run_goat_step(self, goat_body="#!/bin/sh\necho 'goat 0.5.20'\n", ssh_rc=0):
        """The step with a stand-in ssh on PATH that records its arguments and the
        bytes it is sent, and a stand-in goat in ~/.local/bin."""
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        home, bindir = d / "home", d / "bin"
        (home / ".local/bin").mkdir(parents=True)
        bindir.mkdir()
        goat = home / ".local/bin/goat"
        goat.write_text(goat_body)
        goat.chmod(0o755)
        ssh = bindir / "ssh"
        ssh.write_text(
            "#!/bin/bash\n"
            f'n=$(ls {d}/call.* 2>/dev/null | wc -l)\n'
            f'printf "%s\\n" "$@" > {d}/call.$n.args\n'
            f'cat > {d}/call.$n.stdin\n'
            f'case "$*" in *--version*) echo "goat 0.5.20" ;; esac\n'
            f"exit {ssh_rc}\n")
        ssh.chmod(0o755)
        env = dict(os.environ, HOME=str(home), PATH=f"{bindir}:{os.environ['PATH']}")
        p = subprocess.run(["bash", "-c", goat_step()], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        calls = sorted(d.glob("call.*.args"), key=lambda f: int(f.name.split(".")[1]))
        return p, goat, [(c.read_text(), Path(str(c)[:-5] + ".stdin").read_bytes()) for c in calls]

    def test_the_laptops_goat_is_installed_on_the_node_and_runs(self):
        p, goat, calls = self.run_goat_step()
        self.assertEqual(p.returncode, 0, p.stderr)
        sent = [stdin for args, stdin in calls if "/usr/local/bin/goat" in args and "--version" not in args]
        self.assertEqual(sent, [goat.read_bytes()], "the node is sent the laptop's own goat, byte for byte")
        self.assertTrue([args for args, _ in calls if "ubuntu@10.88.0.3" in args and "/usr/local/bin/goat --version" in args],
                        "the step checks that the installed goat runs")

    def test_every_call_reaches_the_joining_sites_node(self):
        _, _, calls = self.run_goat_step()
        self.assertTrue(calls)
        self.assertFalse([args for args, _ in calls if "ubuntu@10.88.0.3" not in args.splitlines()])

    def test_a_failed_install_stops_the_step(self):
        p, _, _ = self.run_goat_step(ssh_rc=1)
        self.assertNotEqual(p.returncode, 0)

    def test_no_goat_on_the_laptop_stops_the_step_before_the_node(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        (d / "bin").mkdir()
        (d / "bin/ssh").write_text(f"#!/bin/sh\ntouch {d}/called\n")
        (d / "bin/ssh").chmod(0o755)
        env = dict(os.environ, HOME=str(d), PATH=f"{d}/bin:{os.environ['PATH']}")
        p = subprocess.run(["bash", "-c", goat_step()], env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse((d / "called").exists())

    def test_the_step_fetches_nothing(self):
        self.assertFalse(re.search(r"curl|wget|https?://", goat_step_line()))

    def test_it_runs_only_with_write_classes_and_a_joining_site_before_join_node(self):
        ls = lines()
        i = next(n for n, l in enumerate(ls) if l.lstrip().startswith("step host-goat "))
        guard = ls[i - 1] if not ls[i].lstrip().startswith("if ") else ls[i]
        self.assertRegex(guard + ls[i], r'\[ -n "\$WRITE_CLASSES" \]')
        self.assertRegex(guard + ls[i], r'\[ -n "\$JSITE" \]')
        first_join = next(n for n, l in enumerate(ls) if 'step "join-$n"' in l)
        self.assertLess(i, first_join)


if __name__ == "__main__":
    unittest.main()
