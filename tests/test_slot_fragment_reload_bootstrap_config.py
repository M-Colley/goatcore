#!/usr/bin/env python3
"""The slot-fragment reload unit on a router whose config is the role's bootstrap render.

Where no portal fragment exists yet (a fresh standup, or a joining site's router
before its site has a portal), templates/config.json5.j2 declares every pool
slot with its unassigned CN alone and no fragment digest. The reload watcher
(files/slot-fragment-reload.py) has nothing to load from that region: it exits 0
and writes no loaded record, so the unit does not fail on every tick. Any other
region without a valid digest is refused exactly as before: one assigned CN, a
digest line that does not match, or a bootstrap marker carrying a digest line."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-zenoh"
WATCHER = ROLE / "files/slot-fragment-reload.py"
TEMPLATE = (ROLE / "templates/config.json5.j2").read_text()
MARK = "      // No slot fragment on this host (fresh standup, zenoh_slot_fragment_bootstrap):"
HEAD = "      // slot fragment sha256:"
A = ["0" * 32, "1" * 32, "2" * 32]


def subject(anchor, cn):
    return f'      {{\n        id: "slot-{anchor}",\n        cert_common_names: ["{cn}"],\n      }},\n'


def bootstrap(cns=None):
    """The region as the template's bootstrap branch renders it."""
    cns = cns or [f"{a}.unassigned" for a in A]
    return (MARK + "\n      // every slot is declared with the unassigned CN until the portal renders one.\n"
            + "".join(subject(a, cn) for a, cn in zip(A, cns)))


def config(region):
    return ("access_control: {\n  subjects: [\n      // BEGIN: slot subjects\n" + region
            + "      // END: slot subjects\n  ],\n}\n")


def run(region):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.json5"
        cfg.write_text(config(region))
        p = subprocess.run([sys.executable, str(WATCHER), "--config", str(cfg), "--container", "none",
                            "--restart", "exit 97"], capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, (Path(tmp) / "slot-fragment.loaded.json5").exists()


class ReloadUnitOnABootstrapConfig(unittest.TestCase):
    def test_the_template_renders_the_region_this_test_builds(self):
        self.assertIn(MARK + "\n", TEMPLATE)
        self.assertIn('        id: "slot-{{ _anchor }}",\n        cert_common_names: ["{{ _anchor }}.unassigned"],\n', TEMPLATE)

    def test_the_bootstrap_render_is_nothing_to_load(self):
        rc, out, loaded = run(bootstrap())
        self.assertEqual(rc, 0, out)
        self.assertIn("bootstrap render", out)
        self.assertFalse(loaded, "no loaded record is written")

    def test_one_assigned_cn_without_a_digest_is_refused(self):
        rc, out, loaded = run(bootstrap([f"{A[0]}.unassigned", f"{A[1]}.g1", f"{A[2]}.unassigned"]))
        self.assertEqual(rc, 1, out)
        self.assertIn("fails its digest", out)
        self.assertFalse(loaded)

    def test_a_digest_that_does_not_match_is_refused(self):
        body = "".join(subject(a, f"{a}.unassigned") for a in A)
        rc, out, loaded = run(f"{HEAD}{'0' * 64}\n" + body)
        self.assertEqual(rc, 1, out)
        self.assertIn("fails its digest", out)
        self.assertFalse(loaded)

    def test_the_bootstrap_marker_with_a_digest_line_is_refused(self):
        body = bootstrap()
        rc, out, loaded = run(f"{HEAD}{hashlib.sha256(body.encode()).hexdigest()[::-1]}\n" + body)
        self.assertEqual(rc, 1, out)
        rc2, out2, _ = run(body.replace("\n", f"\n{HEAD}{'a' * 64}\n", 1))
        self.assertEqual(rc2, 1, out2)


if __name__ == "__main__":
    unittest.main()
