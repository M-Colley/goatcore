#!/usr/bin/env python3
"""ops/e2e/vm/types/goat-processors.sh on each architecture (gate J11).

Phase 13 prints one line for a verified release, naming every file of it: goatbuilder
writes "release verified: <file> (<arch>) sha256 <hex>, <file> (<arch>) sha256 <hex>;
signed by ..." (crates/goatbuilder/src/release_deploy.rs, Release::line), with the files
in architecture order. The type's phase-13 step reads that line for the file of the
VM's own architecture. Here the step's expected strings are taken from the type file
as the harness sources it, for amd64 and arm64, and held against that line."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/goat-processors.sh"


def phase_13_expects(arch):
    """The strings the type's phase-13 step expects in its output, with VM_ARCH=arch."""
    script = (
        f'VM_ARCH={arch}; . "{TYPE}"; '
        'step() { local n="$1"; shift 2; [ "$n" = phase-13 ] || return 0; '
        'while [ "$#" -gt 0 ] && [ "$1" != -- ]; do printf "%s\\0" "$1"; shift; done; }; '
        'type_cases'
    )
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
    return [s for s in out.split("\0") if s]


def verified_line(names):
    """Release::line for a release of these files, in architecture order."""
    files = ", ".join("%s (%s) sha256 %s" % (names[a], a, "0" * 64) for a in sorted(names))
    return "release verified: %s; signed by https://github.com/example-org/example/.github/workflows/release.yml@refs/tags/v1, log index 1" % files


class GoatProcessorsArch(unittest.TestCase):
    NAMES = {"amd64": "goat-processors_0.8.1_amd64.deb", "arm64": "goat-processors_0.8.1_arm64.deb"}

    def test_the_verified_file_of_the_vm_architecture_is_read_on_each(self):
        line = verified_line(self.NAMES)
        for arch, name in self.NAMES.items():
            want = [s for s in phase_13_expects(arch) if "verified" in s or ".deb" in s]
            self.assertTrue(any(name in s for s in want), (arch, want))
            for s in want:
                self.assertIn(s, line, (arch, s))

    def test_the_other_architecture_s_file_alone_does_not_pass(self):
        for arch, name in self.NAMES.items():
            other = {a: n for a, n in self.NAMES.items() if a != arch}
            line = verified_line(other)
            want = [s for s in phase_13_expects(arch) if "verified" in s or ".deb" in s]
            self.assertFalse(all(s in line for s in want), (arch, want))


if __name__ == "__main__":
    unittest.main()
