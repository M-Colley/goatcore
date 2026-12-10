#!/usr/bin/env python3
"""ops/e2e/vm/laptop-mesh-enrol.sh installs the NetBird client built for the operator
machine's own architecture: the release's netbird_<ver>_linux_<arch>.deb, held to that
file's line in the release's checksums. An amd64 package on an arm64 laptop is refused by
dpkg, and the founder run stops at the laptop joining the mesh.

Step 1 of the script is run here as it is written, with curl, dpkg, netbird and sudo
standing in on PATH, for amd64 and arm64."""
import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm/laptop-mesh-enrol.sh"


def step_one():
    src = SCRIPT.read_text()
    m = re.search(r"\n(# 1\. The pinned NetBird client.*?)\n# 2\. The goatnet", src, re.S)
    assert m, "laptop-mesh-enrol.sh has its step 1"
    return m.group(1)


def run(arch):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        rel = d / "release"
        rel.mkdir()
        sums = []
        for a in ("amd64", "arm64"):
            body = f"deb for {a}\n".encode()
            (rel / f"netbird_0.75.1_linux_{a}.deb").write_bytes(body)
            sums.append(f"{hashlib.sha256(body).hexdigest()}  netbird_0.75.1_linux_{a}.deb")
        (rel / "netbird_0.75.1_checksums.txt").write_text("\n".join(sums) + "\n")
        bins = d / "bin"
        bins.mkdir()
        tools = {
            # curl -fsSL -o OUT URL: the release directory stands in for GitHub.
            "curl": f'#!/bin/bash\nout=""; while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; -*) shift;; *) url="$1"; shift;; esac; done\ncp "{rel}/${{url##*/}}" "$out"\n',
            "dpkg": f"#!/bin/bash\n[ \"$1\" = --print-architecture ] && echo {arch}\n",
            "netbird": "#!/bin/bash\nexit 1\n",
            "sudo": f'#!/bin/bash\nfor a in "$@"; do case "$a" in *.deb) cat "$a" > "{d}/installed";; esac; done\n',
        }
        for name, body in tools.items():
            (bins / name).write_text(body)
            (bins / name).chmod(0o755)
        script = f"set -euo pipefail\nVER=0.75.1\n{step_one()}\n"
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, PATH=f"{bins}:{os.environ['PATH']}"))
        installed = (d / "installed").read_text() if (d / "installed").exists() else ""
        return p, installed


class ClientForTheMachinesArchitecture(unittest.TestCase):
    def test_each_architecture_installs_its_own_package(self):
        for arch in ("amd64", "arm64"):
            with self.subTest(arch=arch):
                p, installed = run(arch)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(installed, f"deb for {arch}\n")


if __name__ == "__main__":
    unittest.main()
