#!/usr/bin/env python3
"""The zero-SaaS lab gives its box a LAN time server (ops/vm-image/zero-saas/).

A goatlite with no route out reaches no public NTS server, so it declares a time
server on its LAN (`lite.time_sources`); with none, phase 5 stops with GB-514. In
the lab the laptop VM is that LAN time server: lab-sntp.py answers on the
laptop's segment address for the run, lab.sh's goatlite.yaml declares it, and the
run's summary.json lists it among the lab's arrangements.

Run: python3 -m pytest tests/test_zero_saas_lab.py -v
"""
import importlib.util
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "ops/vm-image/zero-saas"
LAB_SH = (LAB / "lab.sh").read_text()
LAPTOP_LAN = "10.88.0.1"  # the laptop's address on the lab's private segment (lab.sh)
NTP_DELTA = 2208988800


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def client_request(transmit=0x1122334455667788, version=4):
    # LI 0, the given version, mode 3 (client); everything else zero but the transmit time.
    return bytes([(version << 3) | 3]) + bytes(39) + struct.pack("!Q", transmit)


class LabTimeServer(unittest.TestCase):
    def setUp(self):
        self.sntp = load("zero_saas_lab_sntp", LAB / "lab-sntp.py")

    def test_a_client_request_gets_a_server_reply(self):
        now = 1_764_806_400.25
        r = self.sntp.reply(client_request(), now, now + 0.001)
        self.assertEqual(len(r), 48)
        self.assertEqual(r[0] & 0x7, 4, "mode 4, server")
        self.assertEqual((r[0] >> 3) & 0x7, 4, "the client's version, echoed")
        self.assertEqual(r[0] >> 6, 0, "leap indicator: no warning, so chrony can select it")
        self.assertEqual(r[1], 2, "stratum 2")
        self.assertEqual(r[24:32], struct.pack("!Q", 0x1122334455667788), "origin = the client's transmit time")
        recv_sec = struct.unpack("!I", r[32:36])[0]
        self.assertEqual(recv_sec, int(now) + NTP_DELTA)

    def test_the_client_version_is_echoed(self):
        r = self.sntp.reply(client_request(version=3), 1.0, 1.0)
        self.assertEqual((r[0] >> 3) & 0x7, 3)

    def test_a_short_or_non_client_packet_gets_no_reply(self):
        self.assertIsNone(self.sntp.reply(b"\x23" * 47, 1.0, 1.0))
        server_mode = bytes([(4 << 3) | 4]) + bytes(47)
        self.assertIsNone(self.sntp.reply(server_mode, 1.0, 1.0))


class LabDeclaresIt(unittest.TestCase):
    def goatlite_yaml(self):
        m = re.search(r'^goatlite_yaml\(\) \{\n  cat <<EOF\n(.*?)\nEOF\n', LAB_SH, re.S | re.M)
        self.assertIsNotNone(m, "lab.sh writes goatlite.yaml from a heredoc in goatlite_yaml()")
        return yaml.safe_load(m.group(1).replace("$NAME", "zsaas"))

    def test_goatlite_yaml_declares_the_laptop_as_time_source(self):
        self.assertEqual(self.goatlite_yaml()["lite"]["time_sources"], [LAPTOP_LAN])

    def test_the_render_gives_the_box_that_time_server(self):
        render = load("goatlite_render_lab", ROOT / "ops/scripts/goatlite-render.py")
        doc = self.goatlite_yaml()
        with tempfile.TemporaryDirectory() as d:
            pub = Path(d) / "k.pub"
            pub.write_text("placeholder\n")
            doc["lite"]["ssh_pubkey"] = str(pub)
            cfg = Path(d) / "goatlite.yaml"
            cfg.write_text(yaml.safe_dump(doc))
            gv = yaml.safe_load(render.vars_yml(render.facts(render.load_config(cfg, "zsaas"))))
        self.assertEqual(gv["chrony_plain_ntp_sources"], [LAPTOP_LAN])
        self.assertEqual(gv["chrony_nts_sources"], [], "no public NTS name for the box to look up")

    def test_the_time_server_answers_before_the_clock_starts(self):
        start = LAB_SH.find("lab-sntp.py " + LAPTOP_LAN)
        listening = LAB_SH.find(LAPTOP_LAN + ":123")
        clock = LAB_SH.find('t0="$(date +%s.%N)"')
        self.assertGreater(start, 0, "lab.sh starts lab-sntp.py on the laptop's segment address")
        self.assertGreater(listening, start, "lab.sh checks it listens on udp 123")
        self.assertGreater(clock, listening, "both before the clock")

    def test_the_summary_lists_the_lab_arrangements(self):
        self.assertIn('"lab_arrangements"', LAB_SH)
        self.assertRegex(LAB_SH, r"lab time server: .*lab-sntp\.py", "the time server is one of them, by name")


def function_body(name):
    """The body of a shell function in lab.sh, from its opening line to the first closing brace at column 0."""
    m = re.search(r"^" + name + r"\(\) \{\n(.*?)^\}", LAB_SH, re.S | re.M)
    assert m, f"lab.sh defines {name}()"
    return m.group(1)


class LabStandsUpFromTheSiteBundle(unittest.TestCase):
    """The box installs its packages from a site bundle the laptop built before the clock.

    A site with no route out brings its packages with it (docs/design/site-bundle.md):
    `goatbuilder bundle --ubuntu` builds the package mirror where the network is, and
    `standup --bundle` makes it each host's apt source; with --offline, the only one.
    """

    def test_the_laptop_builds_the_bundle_before_the_clock(self):
        prepare = function_body("prepare_laptop")
        self.assertRegex(prepare, r"goatbuilder bundle \$NAME --site \$NAME --arch \$ARCH --ubuntu \$UBUNTU --out ~/site-bundle",
                         "prepare-laptop, with outside network, builds the site bundle")
        self.assertNotIn("goatbuilder bundle", function_body("run"), "nothing is fetched on the clock")

    def test_goatlite_yaml_is_in_place_before_the_bundle_reads_the_checkout(self):
        prepare = function_body("prepare_laptop")
        self.assertLess(prepare.find("goatlite_yaml |"), prepare.find("goatbuilder bundle $NAME"),
                        "the bundle takes a goatlite's images from goatlite.yaml, so it is written first")

    def test_both_standup_calls_install_from_the_bundle(self):
        calls = re.findall(r'gb "goatbuilder \$GB_FLAGS standup [^"]*"', function_body("run"))
        self.assertEqual(len(calls), 2, calls)
        for c in calls:
            self.assertIn("--bundle ~/site-bundle", c)

    def test_the_run_is_offline_so_the_bundle_is_the_only_apt_source(self):
        self.assertIn('GB_FLAGS="${LAB_GOATBUILDER_FLAGS---offline}"', LAB_SH)

    def test_the_laptop_has_what_the_bundle_needs(self):
        prov = (LAB / "laptop-provision.sh").read_text()
        self.assertRegex(prov, r"apt-get[^\n]*install[^\n]*\bdocker\.io\b", "docker, from the Ubuntu archive")
        self.assertRegex(prov, r"go install github\.com/google/go-containerregistry/cmd/crane@v\d+\.\d+\.\d+",
                         "crane, at a pinned version")


if __name__ == "__main__":
    unittest.main()
