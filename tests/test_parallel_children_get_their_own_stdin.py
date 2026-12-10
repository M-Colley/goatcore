"""Steps a stand-up starts together (a phase-12 wave, the observability legs,
the image pull) must not share one standard input. Sharing it let one child
set the open file non-blocking for all of them, and Ansible in the others
stopped with "Ansible requires blocking IO on stdin/stdout/stderr". Each child
opens /dev/null for itself, in the binary and in the script."""
import os
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class OwnStdin(unittest.TestCase):
    def test_every_spawn_in_the_binary_sets_a_null_stdin(self):
        src = (ROOT / "crates/goatbuilder/src/standup.rs").read_text()
        # One builder chain per statement: rustfmt lays a chain over many lines.
        statements = re.sub(r"\s*\n\s*", " ", src).split(";")
        spawns = [s for s in statements if ".spawn()" in s and "site_phase_command(" in s]
        self.assertGreaterEqual(len(spawns), 3)
        for s in spawns:
            self.assertIn(".stdin(Stdio::null())", s, s[:120])

    def test_every_background_start_in_the_script_redirects_stdin(self):
        src = (ROOT / "ops/scripts/goat-standup.sh").read_text()
        starts = [l for l in src.splitlines() if "standup-phase-run" in l and l.rstrip().endswith("&")]
        self.assertGreaterEqual(len(starts), 3)
        for l in starts:
            self.assertRegex(l, r"\) </dev/null >", l[:120])

    def test_the_mechanism_a_shared_stdin_carries_the_flag_and_an_own_one_does_not(self):
        """Two children of one parent: the first sets O_NONBLOCK on its stdin,
        the second reports whether its own stdin is non-blocking."""
        setter = "import fcntl,os;f=fcntl.fcntl(0,fcntl.F_GETFL);fcntl.fcntl(0,fcntl.F_SETFL,f|os.O_NONBLOCK)"
        reader = "import fcntl,os;print(bool(fcntl.fcntl(0,fcntl.F_GETFL)&os.O_NONBLOCK))"
        r, w = os.pipe()
        try:
            subprocess.run([sys.executable, "-c", setter], stdin=r, check=True)
            shared = subprocess.run([sys.executable, "-c", reader], stdin=r, capture_output=True, text=True, check=True)
            own = subprocess.run([sys.executable, "-c", reader], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        finally:
            os.close(r)
            os.close(w)
        self.assertEqual(shared.stdout.strip(), "True")
        self.assertEqual(own.stdout.strip(), "False")


if __name__ == "__main__":
    unittest.main()
