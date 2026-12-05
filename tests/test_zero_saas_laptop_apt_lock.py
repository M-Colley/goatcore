#!/usr/bin/env python3
"""The zero-SaaS lab's laptop VM waits for apt's locks before it installs anything.

A fresh Ubuntu 24.04 cloud VM starts apt-daily and unattended-upgrades on its first
boot, and they hold apt's locks while laptop-provision.sh runs. Its own apt-get calls
and the one `npx playwright install --with-deps` makes then fail on "Could not get
lock /var/lib/dpkg/lock-frontend ... held by ... (unattended-upgr)".

apt 2.8 waits for the dpkg lock when DPkg::Lock::Timeout is set, but `apt-get update`
does not wait for the package-list lock with it. So before the first apt call the
script stops the apt timers, waits for a run already started (both services are
oneshot: a start job ordered after them waits for them), and sets DPkg::Lock::Timeout
in /etc/apt/apt.conf.d, where every apt call on the machine reads it, playwright's
included.

1. Run as written up to its first apt call, with sudo, systemctl, systemd-run and
   dpkg stood in for, the script makes those three steps, in that order, first.
2. Every apt call in the script, and the playwright step that runs apt, comes after
   the lock timeout is set.

Run: python3 -m pytest tests/test_zero_saas_laptop_apt_lock.py -v
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/vm-image/zero-saas/laptop-provision.sh"
TEXT = SCRIPT.read_text()
CONF = "/etc/apt/apt.conf.d/90-lab-apt-lock-timeout"

# A line that runs apt: apt-get, or playwright installing its system packages.
RUNS_APT = re.compile(r"\bapt-get\b|playwright install --with-deps")


def first_apt_line():
    for i, line in enumerate(TEXT.splitlines()):
        if not line.lstrip().startswith("#") and RUNS_APT.search(line):
            return i
    raise AssertionError("laptop-provision.sh runs no apt")


class WaitsBeforeTheFirstAptCall(unittest.TestCase):
    def run_head(self):
        """The script up to and including its first apt call, against stand-ins that log."""
        lines = TEXT.splitlines()
        head = "\n".join(lines[: first_apt_line() + 1]).rstrip(" \\")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            log = d / "calls.log"
            # sudo logs its command and what it was given on stdin; the rest log their name.
            (d / "bin/sudo").write_text(
                '#!/bin/sh\n{ printf "%s\\n" "$*"; [ -t 0 ] || sed "s/^/  stdin: /"; } >> "$CALLS"\n')
            for name in ("dpkg",):
                (d / "bin" / name).write_text('#!/bin/sh\necho amd64\n')
            for f in (d / "bin").iterdir():
                f.chmod(0o755)
            (d / "head.sh").write_text(head + "\n")
            env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", CALLS=str(log))
            r = subprocess.run(["bash", str(d / "head.sh"), "/tmp/none.bundle", "0" * 40],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return log.read_text().splitlines()

    def test_timers_stopped_runs_waited_for_and_the_timeout_set_before_apt(self):
        calls = self.run_head()
        steps = [c for c in calls if not c.startswith("  stdin:")]
        at = {}
        for i, c in enumerate(steps):
            if c.startswith("systemctl stop") and "apt-daily.timer" in c and "apt-daily-upgrade.timer" in c:
                at.setdefault("timers", i)
            if c.startswith("systemd-run") and "--wait" in c and "After=apt-daily.service" in c \
                    and "After=apt-daily-upgrade.service" in c:
                at.setdefault("wait", i)
            if c.startswith("tee") and CONF in c:
                at.setdefault("timeout", i)
            if "apt-get" in c:
                at.setdefault("apt", i)
        self.assertEqual(sorted(at), ["apt", "timeout", "timers", "wait"], steps)
        self.assertLess(at["timers"], at["wait"])
        self.assertLess(at["wait"], at["timeout"])
        self.assertLess(at["timeout"], at["apt"])
        written = [c for c in calls if c.startswith("  stdin:")]
        self.assertTrue(any(re.search(r'DPkg::Lock::Timeout "\d{3,}";', c) for c in written), calls)


class EveryAptCallComesAfter(unittest.TestCase):
    def test_no_apt_call_before_the_timeout_is_set(self):
        lines = TEXT.splitlines()
        set_at = next(i for i, l in enumerate(lines) if CONF in l and not l.lstrip().startswith("#"))
        early = [l for l in lines[:set_at] if RUNS_APT.search(l) and not l.lstrip().startswith("#")]
        self.assertEqual(early, [])
        self.assertTrue(any("playwright install --with-deps" in l for l in lines[set_at:]),
                        "the playwright step that runs apt is after it")


if __name__ == "__main__":
    unittest.main()
