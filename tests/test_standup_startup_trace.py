#!/usr/bin/env python3
"""A stand-up step's start-up trace and the controller as a measured input
(docs/design/goatbuilder-speed.md, "Where a step's start-up goes" and "The
controller as a measured input").

- ops/scripts/standup-phase-run, given GOAT_STARTUP_TRACE_DIR, gives the step its
  own trace file (mode 0600, in a directory of mode 0700). Each layer the step
  passes through appends its name and the time: standup-phase-run, with-aws,
  ansible-preflight.sh, and Ansible's callback (playbook read, first task).
  Nothing else reaches the file: a fake secret in the environment and the
  command's arguments are not in it.
- ops/scripts/controller-facts.sh prints the controller's cores, load and free
  memory, and warns when the load or the memory would slow the run.
"""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHASE_RUN = ROOT / "ops/scripts/standup-phase-run"
FACTS = ROOT / "ops/scripts/controller-facts.sh"
SPLIT = ROOT / "ops/goatbuilder/speed/startup-split.py"
FAKE = "fake-secret-7f3c9e1d-never-in-a-trace"
LINE = re.compile(r"^[0-9]+(\.[0-9]+)?\t[a-z-]+$")


def run_step(trace_dir, cmd, extra_env=None):
    env = dict(os.environ)
    env.update({
        "GOAT_STARTUP_TRACE_DIR": str(trace_dir),
        "GOAT_SECRET_STORE": "1password",
        "GOAT_FAKE_PASSWORD": FAKE,
        "GOAT_SKIP_ANSIBLE_PREFLIGHT": "1",
        "GOAT_SKIP_GHCR_PARITY": "1",
        "ANSIBLE_CONFIG": str(ROOT / "ops/ansible/ansible.cfg"),
    })
    for k in ("GOAT_STARTUP_TRACE", "GOAT_STANDUP_PHASE_LOADED", "GOAT_SECRETS_RESOLVED"):
        env.pop(k, None)
    env.update(extra_env or {})
    return subprocess.run([str(PHASE_RUN), cmd], cwd=ROOT / "ops/ansible", env=env, capture_output=True, text=True, timeout=300)


class StartupTrace(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.trace_dir = self.tmp / "standup-zagros-startup"

    def traces(self):
        return sorted(self.trace_dir.iterdir()) if self.trace_dir.exists() else []

    def test_a_tool_step_records_its_runner_layers(self):
        r = run_step(self.trace_dir, f"echo {FAKE} >/dev/null")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.traces()
        self.assertEqual(len(files), 1, files)
        rows = files[0].read_text().splitlines()
        self.assertEqual([x.split("\t")[1] for x in rows], ["phase-run", "command"])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
    def test_an_ansible_step_records_every_layer_in_order_and_nothing_else(self):
        play = self.tmp / "one-task.yml"
        play.write_text("- hosts: localhost\n  gather_facts: false\n  tasks:\n    - ansible.builtin.debug:\n        msg: \"{{ lookup('env', 'GOAT_FAKE_PASSWORD') | length }}\"\n")
        cmd = f"GOAT_AWS_MODE=none ../scripts/with-aws default -- ../scripts/ansible-preflight.sh -i localhost, -e password={FAKE} {play}"
        r = run_step(self.trace_dir, cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        files = self.traces()
        self.assertEqual(len(files), 1, files)
        text = files[0].read_text()
        rows = text.splitlines()
        self.assertTrue(all(LINE.match(x) for x in rows), rows)
        self.assertEqual([x.split("\t")[1] for x in rows], ["phase-run", "command", "with-aws", "preflight", "ansible", "playbook", "first-task"])
        times = [float(x.split("\t")[0]) for x in rows]
        self.assertEqual(times, sorted(times))
        self.assertNotIn(FAKE, text)
        self.assertNotIn(str(play), text)
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.trace_dir.stat().st_mode), 0o700)

    def test_the_split_reads_the_traces_back(self):
        self.trace_dir.mkdir(mode=0o700)
        (self.trace_dir / "step-a").write_text("10.0\tphase-run\n10.5\tcommand\n12.5\tansible\n14.0\tfirst-task\n")
        (self.trace_dir / "step-b").write_text("20.0\tphase-run\n21.0\tcommand\n")
        r = subprocess.run(["python3", str(SPLIT), str(self.trace_dir)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 steps traced", r.stdout)
        self.assertRegex(r.stdout, r"phase-run -> command\s+2\s+0\.75\s+1\.5")
        self.assertIn("start to first task: 1 steps, median 4.00 s, total 4.0 s", r.stdout)

    @unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
    def test_the_callback_does_nothing_when_no_trace_is_named(self):
        play = self.tmp / "one-task.yml"
        play.write_text("- hosts: localhost\n  gather_facts: false\n  tasks:\n    - ansible.builtin.debug:\n        msg: hello\n")
        work = self.tmp / "cwd"
        work.mkdir()

        # The same configuration without the callback: its two lines left out,
        # its relative paths made absolute, since it is read from elsewhere.
        cfg = ROOT / "ops/ansible/ansible.cfg"
        plain = self.tmp / "ansible-plain.cfg"
        lines = [l for l in cfg.read_text().splitlines() if not l.startswith(("callback_plugins", "callbacks_enabled"))]
        plain.write_text("\n".join(l.replace("= ./", f"= {cfg.parent}/") for l in lines) + "\n")

        def run(config):
            env = dict(os.environ, ANSIBLE_CONFIG=str(config), HOME=str(self.tmp / "home"))
            env.pop("GOAT_STARTUP_TRACE", None)
            env.pop("GOAT_STARTUP_TRACE_DIR", None)
            return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)], cwd=work, env=env, capture_output=True, text=True, timeout=300)

        on, off = run(cfg), run(plain)
        self.assertEqual((on.returncode, off.returncode), (0, 0), on.stdout + on.stderr)
        self.assertEqual(on.stdout, off.stdout, "the same output with the callback enabled and with none")
        self.assertEqual(on.stderr, off.stderr)
        self.assertEqual(sorted(p.name for p in work.iterdir()), [], "no file written")

    def test_no_directory_named_no_trace(self):
        r = run_step(self.trace_dir, "true", {"GOAT_STARTUP_TRACE_DIR": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.traces(), [])

    def test_check_only_writes_no_trace(self):
        env = dict(os.environ, GOAT_STARTUP_TRACE_DIR=str(self.trace_dir), GOAT_SECRET_STORE="1password")
        env.pop("GOAT_STARTUP_TRACE", None)
        r = subprocess.run([str(PHASE_RUN), "--check", "true"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.traces(), [])


@unittest.skipUnless(os.uname().sysname == "Linux", "reads a stand-in /proc")
class ControllerFacts(unittest.TestCase):
    def facts(self, loadavg, mem_kb):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "cpuinfo").write_text("processor\t: 0\nmodel name\t: x\n\nprocessor\t: 1\nmodel name\t: x\n")
        (d / "loadavg").write_text(loadavg + " 1/100 12345\n")
        (d / "meminfo").write_text(f"MemTotal: 8000000 kB\nMemAvailable: {mem_kb} kB\n")
        r = subprocess.run([str(FACTS)], env=dict(os.environ, GOAT_CONTROLLER_PROC=str(d)), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def cores(self):
        return 2  # the stand-in cpuinfo's processors

    def test_a_quiet_controller_is_recorded_with_no_warning(self):
        out = self.facts("0.00 0.10 0.20", 4096000)
        self.assertEqual(out, [f"cores={self.cores()} load1=0.00 load5=0.10 load15=0.20 mem_available_mb=4000"])

    def test_a_loaded_controller_is_warned_about(self):
        load = f"{self.cores() * 0.75 + 0.5:.2f}"
        out = self.facts(f"{load} 1.00 1.00", 4096000)
        self.assertEqual(len(out), 2, out)
        self.assertTrue(out[1].startswith(f"warn: the one-minute load is {load} on {self.cores()} cores"), out)

    def test_little_free_memory_is_warned_about(self):
        out = self.facts("0.00 0.00 0.00", 512000)
        self.assertEqual(out[1], "warn: only 500 MB of memory is available (under 1024 MB): Ansible's workers may swap")


if __name__ == "__main__":
    unittest.main()
