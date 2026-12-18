#!/usr/bin/env python3
"""gen-roster.py stops on a manifest it cannot use, names it and writes nothing.
Standalone, no pytest. Run: python3 ops/operators/test_gen_roster_broken_manifest.py"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("gen_roster", HERE / "gen-roster.py")
gen_roster = importlib.util.module_from_spec(_spec)
sys.modules["gen_roster"] = gen_roster
_spec.loader.exec_module(gen_roster)

GOOD = "identity: {handle: amira, email: amira@example.org}\n"
BROKEN = {
    "unparseable": b"identity: {handle: tomas\n",
    "not UTF-8": b"identity: {handle: \xff}\n",
    "no identity": b"status: active\n",
    "empty file": b"",
}


class BrokenManifest(unittest.TestCase):
    def run_main(self, manifest: bytes | None, *flags: str,
                 name: str = "tomas.yml") -> tuple[int, str, bool]:
        """(exit code, stderr, whether either output file was written)."""
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / "manifests" / "zagros"
            env.mkdir(parents=True)
            (env / "amira.yml").write_text(GOOD)
            if manifest is not None:
                (env / name).write_bytes(manifest)
            outputs = (Path(td) / "out" / "roster.md", Path(td) / "out" / "roster.json")
            argv = ["gen-roster.py", "--env", "zagros", "--org-source", "manifests",
                    "--manifests-dir", str(env.parent), *flags]
            err = io.StringIO()
            with mock.patch.object(gen_roster, "artifact_paths", lambda env: outputs), \
                    mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = gen_roster.main()
            return rc, err.getvalue(), any(p.exists() for p in outputs)

    def test_good_manifests_write_the_roster(self):
        rc, _, wrote = self.run_main(None)
        self.assertEqual((rc, wrote), (0, True))

    def test_a_broken_manifest_stops_the_run(self):
        for flags in ((), ("--check",)):
            for name, manifest in BROKEN.items():
                with self.subTest(name, flags=flags):
                    rc, err, wrote = self.run_main(manifest, *flags)
                    self.assertEqual((rc, wrote), (2, False))
                    self.assertIn("tomas.yml", err)
                    self.assertNotIn("amira.yml", err)

    def test_a_macos_sidecar_file_is_not_a_manifest(self):
        rc, err, wrote = self.run_main(b"\x00\x05\x16\x07", name="._amira.yml")
        self.assertEqual((rc, wrote), (0, True), err)


if __name__ == "__main__":
    unittest.main()
