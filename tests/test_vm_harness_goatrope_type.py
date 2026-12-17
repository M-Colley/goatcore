#!/usr/bin/env python3
"""ops/e2e/vm/types/goatrope.sh: the goatrope target type in the VM harness (gate row J29).

A goatrope machine is a tap that also runs goatrope's decode-and-send
(ops/goatbuilder/targets/goatrope.yaml). The VM type declares the machine listening on two
ports with two [[send]]s on tap0, one to a file in goatrope's send directory and one to a
network destination, installs goatrope from this checkout's public, opt-in pin, and runs
the steps that show each wrong declaration refused, both sends' output, the tap still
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
    def test_the_machine_declares_a_listening_tap_and_a_send_to_its_own_file_and_one_to_the_network(self):
        hv = yaml.safe_load(var("HOST_VARS"))
        self.assertEqual(hv["tap"]["mode"], "listen")
        self.assertEqual(hv["tap"]["ports"], ["tap0", "tap1"])
        self.assertEqual(hv["goatrope_record"]["ports"], ["tap0", "tap1"])
        rope = tomllib.loads(hv["goatrope_extra_toml"])
        self.assertEqual(set(rope), {"send"})
        send, net = rope["send"]
        self.assertIn(send["port"], hv["tap"]["ports"])
        self.assertEqual(send["match"]["dst_port"], 5000)
        (to,) = send["to"]
        self.assertTrue(to["url"].startswith("file:///var/lib/goatrope/send/"), to)
        self.assertEqual(to["format"], "jsonl")
        # The other goes to this machine, as the VM reaches it over mgmt0, at the port
        # udp-feed.py listens on.
        self.assertEqual((net["port"], net["match"]), ("tap0", {"protocol": "udp", "dst_port": 40200}))
        (url,) = net["to"]
        self.assertRegex(url, r"^udp://10\.0\.2\.2:\d+$")
        feed = var("{ROPE_FEED[*]}").split()
        self.assertEqual(feed[feed.index("--sink") + 1], url.rsplit(":", 1)[1])
        self.assertEqual(feed[feed.index("--port") + 1], "40200")

    def test_each_refused_declaration_has_one_thing_wrong(self):
        good = yaml.safe_load(var("HOST_VARS"))
        sends = tomllib.loads(good.pop("goatrope_extra_toml"))["send"]
        extra = {}
        for name in ("ROPE_EXTRA_TAP", "ROPE_EXTRA_RELAY", "ROPE_BAD_TOML"):
            hv = yaml.safe_load(var(name))
            extra[name] = hv.pop("goatrope_extra_toml")
            self.assertEqual(hv, good, name)
        for name, table in (("ROPE_EXTRA_TAP", "tap"), ("ROPE_EXTRA_RELAY", "relay")):
            doc = tomllib.loads(extra[name])
            self.assertEqual(set(doc), {"send", table}, name)
            self.assertEqual(doc["send"], sends, name)
        with self.assertRaises(tomllib.TOMLDecodeError):
            tomllib.loads(extra["ROPE_BAD_TOML"])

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
        want = {"refused-no-role": "1", "refused-only-records": "1", "refused-tap-table": "1",
                "refused-relay": "1", "refused-bad-toml": "1", "plan-names-the-send": "0", "phase-13": "0",
                "goatrope-check": "0", "send-running": "0", "sent-to-the-file": "0",
                "sent-to-the-network": "0", "listen-sends-nothing": "0",
                "phase-13-again": "0", "goatrope-left-alone": "0", "doctor-live": "1"}
        for name, rc in want.items():
            self.assertEqual(steps.get(name), rc, (name, p.stdout))
        self.assertIn("|decode-and-send: send feed-a on tap0 to 1 destination; send feed-b on tap0 to 1 destination", p.stdout)
        # Every refusal is GB-605, before any phase.
        for line in re.findall(r"^STEP refused-.*$", p.stdout, re.M):
            self.assertIn("|GB-605", line)
            self.assertIn("|!Phase 1 ·", line)
        self.assertIn('|"payload_hex": "', p.stdout)
        # What each step must say, so that a step losing its reason or its count fails here.
        says = {m.group(1): m.group(2).split(" |") for m in re.finditer(r"^STEP (\S+) \d+ \|(.*)$", p.stdout, re.M)}
        for name, text in {"refused-no-role": "its host_vars declare no goatrope_extra_toml",
                           "refused-only-records": "a machine that only records is a network-tap",
                           "refused-tap-table": "[tap] is rendered by goatrope's play",
                           "refused-relay": "it declares [relay]",
                           "refused-bad-toml": "it is not TOML",
                           "sent-to-the-file": "lines: 3",
                           "sent-to-the-network": "received 500 of them at the send's destination"}.items():
            self.assertIn(text, says[name], name)
        self.assertIn("no frame sent", says["sent-to-the-network"])

    def test_the_network_send_fails_when_either_tap_port_sends_a_frame(self):
        # The VM's counters, read once before the feed and once after it.
        run = """vm_ssh() {{ local n=0; [ ! -e "$D/read" ] || n=1; : > "$D/read"
  case "$1" in *tap0*) printf '%s ' $((11 + n * {0})) ;; esac; case "$1" in *tap1*) printf '%s ' $((7 + n * {1})) ;; esac; }}
D="$(mktemp -d)"; trap 'rm -rf "$D"' EXIT; ROPE_FEED=(true); rope_feed"""
        for moved, rc in (((0, 0), 0), ((1, 0), 1), ((0, 1), 1)):
            p = source(then=run.format(*moved))
            self.assertEqual(p.returncode, rc, (moved, p.stdout, p.stderr))
            self.assertIn("before 11 7", p.stdout)

    def test_a_tap_counter_that_cannot_be_read_is_not_silence(self):
        # The steps' own commands, run here on files that stand for the VM's counters.
        run = """D="$(mktemp -d)"; trap 'rm -rf "$D"' EXIT; ROPE_FEED=(true)
for i in {ports}; do mkdir -p "$D/$i/statistics"; echo 7 > "$D/$i/statistics/tx_packets"; done
vm_ssh() {{ local c="${{1//\\/sys\\/class\\/net/$D}}"; sh -c "${{c//sleep 30/:}}"; }}
{step}"""
        for step in ("rope_feed", "tap_silent"):
            for ports, rc in (("tap0 tap1", 0), ("tap0", 1), ("tap1", 1), ("", 1)):
                p = source(then=run.format(ports=ports, step=step))
                self.assertEqual(p.returncode, rc, (step, ports, p.stdout, p.stderr))
                self.assertEqual("no frame sent" in p.stdout, rc == 0, (step, ports, p.stdout))
                if rc == 0:
                    self.assertRegex(p.stdout, r"before 7 7 ?, after 7 7")

    def test_ci_runs_it(self):
        wf = (ROOT / ".github/workflows/vm-types.yml").read_text()
        types = re.search(r"type: \[network-tap, ([^\]]*)\]", wf).group(1)
        self.assertIn("goatrope", [t.strip() for t in types.split(",")])


if __name__ == "__main__":
    unittest.main()
