#!/usr/bin/env python3
"""The advisory watcher's unit, role and image (ADR 1340 decision 4).

- The unit clears a container left by an earlier run before it starts one. systemd
  kills the docker client of a run that outlives TimeoutStartSec, not the container;
  without the clear, every later run fails on the name until that container exits.
- The role refuses a host without node_exporter's textfile directory before it starts
  the timer: the unit writes its last success time there, and with no directory every
  run would end in a failed ExecStartPost.
- The image's build stage checks that GOFIPS140 names the module the toolchain ships as
  certified, and that the binary carries it; the image workflow runs tests/probe.sh on
  the binary as the image builds it, and on a build without GOFIPS140 as the negative
  control."""
import re
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/advisory-watch"
TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
DOCKERFILE = (ROOT / "ops/advisory-watch/Dockerfile").read_text()
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/advisory-watch-image.yml").read_text())
NAME = "advisory-watch"


def render(template, **values):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    return env.from_string((ROLE / "templates" / template).read_text()).render(**values)


def install_block():
    return next(t for t in TASKS if t.get("name") == "advisory-watch | install")["block"]


class Unit(unittest.TestCase):
    def setUp(self):
        self.unit = render(
            "advisory-watch.service.j2",
            advisory_watch_image="ghcr.io/example/goat-advisory-watch@sha256:" + "0" * 64,
            advisory_watch_textfile_dir="/var/lib/node_exporter/textfile",
        )
        self.lines = [l for l in self.unit.splitlines() if not l.startswith("#")]

    def index(self, prefix):
        return next(i for i, l in enumerate(self.lines) if l.startswith(prefix))

    def test_the_container_name_is_fixed(self):
        self.assertIn(f"--name {NAME} ", self.unit)

    def test_a_leftover_container_is_removed_before_the_run(self):
        pre = [l for l in self.lines if l.startswith("ExecStartPre=")]
        self.assertIn(f"ExecStartPre=-/usr/bin/docker rm -f {NAME}", pre, "no ExecStartPre clears a container left by a hung run")
        self.assertLess(self.index(f"ExecStartPre=-/usr/bin/docker rm -f {NAME}"), self.index("ExecStart="))


class TextfileDirectory(unittest.TestCase):
    def test_install_refuses_a_host_without_the_textfile_directory_before_the_timer(self):
        names = [t.get("name") for t in install_block()]
        stat = next(
            (i for i, t in enumerate(install_block())
             if "advisory_watch_textfile_dir" in str(t.get("ansible.builtin.stat", {}).get("path", ""))),
            None,
        )
        self.assertIsNotNone(stat, "install does not stat advisory_watch_textfile_dir")
        reg = install_block()[stat]["register"]
        refuse = next(
            (i for i, t in enumerate(install_block())
             if "ansible.builtin.assert" in t and f"{reg}.stat.isdir" in str(t["ansible.builtin.assert"]["that"])),
            None,
        )
        self.assertIsNotNone(refuse, f"no assert reads {reg}.stat.isdir")
        timer = next(i for i, n in enumerate(names) if n and "timer" in n and "start" in n)
        self.assertLess(refuse, timer, "the timer starts before the textfile directory is checked")


class Image(unittest.TestCase):
    def test_the_build_checks_the_certified_module(self):
        self.assertRegex(DOCKERFILE, r'certified\.txt"\)" = "\$GOFIPS140"')
        self.assertRegex(DOCKERFILE, r'go version -m /out/advisory-watch \| grep -qx "\tbuild\tGOFIPS140=\$GOFIPS140"')

    def test_the_workflow_probes_the_binary_and_a_negative_control(self):
        job = WORKFLOW["jobs"].get("fips-probe")
        self.assertIsNotNone(job, "advisory-watch-image.yml has no fips-probe job")
        runs = "\n".join(s.get("run", "") for s in job["steps"])
        self.assertIn("bash tests/probe.sh /tmp/advisory-watch", runs)
        self.assertIn("diff -u tests/negative-control.txt", runs)
        go = next(s for s in job["steps"] if "setup-go" in s.get("uses", ""))
        builder = re.search(r"^FROM golang:([0-9.]+)-", DOCKERFILE, re.M).group(1)
        self.assertEqual(go["with"]["go-version"], builder, "the probe builds with another toolchain than the image")
        self.assertTrue((ROOT / "ops/advisory-watch/tests/probe.sh").is_file())
        self.assertTrue((ROOT / "ops/advisory-watch/tests/negative-control.txt").is_file())


if __name__ == "__main__":
    unittest.main()
