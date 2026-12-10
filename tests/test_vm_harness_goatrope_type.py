#!/usr/bin/env python3
"""ops/e2e/vm/types/goatrope.sh: the goatrope target type in the VM harness (gate row J29).

A goatrope machine is a tap that also runs goatrope's decode-and-send
(ops/goatbuilder/targets/goatrope.yaml). The VM type declares the machine listening on two
ports with one [[send]] that writes what it matches on tap0 to a file in goatrope's send
directory, installs goatrope from this checkout's public, opt-in pin, and runs the steps
that show the declaration refused without a role, the send's output, the tap still
silent, and doctor --target --live. The script is sourced here with its harness functions
stubbed; type_cases prints the steps it would run."""
import re
import subprocess
import tomllib
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "ops/e2e/vm"
STUBS = r'''
step() { local name="$1" want="$2"; shift 2; local -a says=(); while [ "$1" != -- ]; do says+=("$1"); shift; done; printf 'STEP %s %s' "$name" "$want"; printf ' |%s' "${says[@]}"; echo; }
tap_declare() { :; }; vm_ssh() { :; }
'''


def source(arch="amd64", family=None, then=""):
    env = "" if family is None else f"VM_FAMILY={family}; "
    script = (f"set -euo pipefail\nHERE={VM}; NODE=vm-node-1; SITE=zagros; VM_ARCH={arch}; {env}JOIN=(join); DOCTOR=(doctor)\n"
              f". {VM / 'vm.sh'}; . {VM / 'types/goatrope.sh'}\n{STUBS}\n{then}\n")
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    return p


def var(name, **kw):
    p = source(then=f'printf "%s" "${name}"', **kw)
    assert p.returncode == 0, p.stderr
    return p.stdout


class GoatropeVmType(unittest.TestCase):
    def test_the_machine_declares_a_listening_tap_and_one_send_to_its_own_file(self):
        hv = yaml.safe_load(var("HOST_VARS"))
        self.assertEqual(hv["tap"]["mode"], "listen")
        self.assertEqual(hv["tap"]["ports"], ["tap0", "tap1"])
        self.assertEqual(hv["goatrope_record"]["ports"], ["tap0", "tap1"])
        rope = tomllib.loads(hv["goatrope_extra_toml"])
        self.assertEqual(set(rope), {"send"})
        (send,) = rope["send"]
        self.assertIn(send["port"], hv["tap"]["ports"])
        self.assertEqual(send["match"]["dst_port"], 5000)
        (to,) = send["to"]
        self.assertTrue(to["url"].startswith("file:///var/lib/goatrope/send/"), to)
        self.assertEqual(to["format"], "jsonl")

    def test_goatrope_comes_from_this_checkouts_public_opt_in_pin(self):
        self.assertEqual(var("PUBLIC"), "goatrope")
        self.assertEqual(var("OPT_IN"), "goatrope")
        self.assertEqual(var("COMPONENTS"), "")
        row = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]["goatrope"]
        self.assertTrue(row["opt_in"])
        archive = var("GOATROPE_ARCHIVE")
        self.assertEqual(row["release"]["files"]["amd64"], archive)
        self.assertIn(archive.removesuffix(".tar.gz").removeprefix("goatrope-"), row["fleet"])

    def test_the_family_is_the_chips_unless_named(self):
        self.assertIn("platform_family: host-class", var("HOST_VARS"))
        self.assertIn("platform_family: small-computer", var("HOST_VARS", arch="arm64"))
        self.assertIn("platform_family: small-computer", var("HOST_VARS", family="small-computer"))
        self.assertIn("platform_family: host-class", var("HOST_VARS", arch="arm64", family="host-class"))
        self.assertEqual(yaml.safe_load((ROOT / "ops/goatbuilder/targets/goatrope.yaml").read_text())["families"],
                         ["small-computer", "host-class"])

    def test_the_steps(self):
        p = source(then="type_cases")
        self.assertEqual(p.returncode, 0, p.stderr)
        steps = {m.group(1): m.group(2) for m in re.finditer(r"^STEP (\S+) (\d+)", p.stdout, re.M)}
        want = {"refused-no-role": "1", "refused-only-records": "1", "plan-names-the-send": "0", "phase-13": "0",
                "goatrope-check": "0", "send-running": "0", "sent-to-the-file": "0", "listen-sends-nothing": "0",
                "phase-13-again": "0", "goatrope-left-alone": "0", "doctor-live": "1"}
        for name, rc in want.items():
            self.assertEqual(steps.get(name), rc, (name, p.stdout))
        self.assertIn("|decode-and-send: send feed-a on tap0 to 1 destination", p.stdout)
        self.assertIn('|"payload_hex": "', p.stdout)

    def test_ci_runs_it(self):
        wf = (ROOT / ".github/workflows/vm-types.yml").read_text()
        types = re.search(r"type: \[network-tap, ([^\]]*)\]", wf).group(1)
        self.assertIn("goatrope", [t.strip() for t in types.split(",")])


if __name__ == "__main__":
    unittest.main()
