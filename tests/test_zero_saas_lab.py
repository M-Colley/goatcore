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


class LabFinishesWithTheAcceptanceGate(unittest.TestCase):
    """The lab's goatlite is finished as tutorial 00 section 7 says: the values the assay
    reads, the goatnet's probe identity, then `goatbuilder assay`, whose every applicable
    row is PASS (it exits non-zero while any is not). `goatbuilder verify` reads one
    component's deploy ledger (it takes a component) and does not finish a site."""

    def test_the_run_finishes_with_the_tutorial_s_assay_on_the_clock(self):
        run = function_body("run")
        self.assertNotRegex(run, r'goatbuilder \$GB_FLAGS verify --env \$NAME"', "verify takes a component: it is not the site's acceptance gate")
        values = run.find("python3 ops/validation/generate-values.py $NAME")
        ident = run.find("ops/scripts/create-assay-probe-identity.sh $NAME")
        assay = run.find("goatbuilder $GB_FLAGS assay $NAME")
        self.assertTrue(values > 0 and ident > values and assay > ident, "values, then the probe identity, then the assay, as tutorial 00 section 7")
        self.assertLess(assay, run.find('t1="$(date +%s.%N)"'), "the assay runs on the clock, so the judge sees its packets")
        self.assertIn('tee "$RECORD/assay.log"', run)

    def test_an_offline_run_s_probe_identity_fetches_nothing_on_the_box(self):
        # The script installs goat on the box; offline it sends this machine's goat
        # instead of having the box fetch the release (tests/test_create_assay_probe_identity.py).
        run = function_body("run")
        self.assertIn('*" --offline "*) offline_env="env GOAT_DEPLOY_OFFLINE=1 "', run)
        self.assertIn('gb "${offline_env}ops/scripts/create-assay-probe-identity.sh $NAME"', run)
        self.assertIn('gb "${offline_env}python3 ops/validation/generate-values.py $NAME"', run, "nor does the values step ask an outside resolver")

    def test_the_laptop_trusts_the_goatnet_s_root_before_the_assay(self):
        # Tutorial 00 has the person trust the goatnet's root on the laptop before the
        # assay; without it every HTTPS row the laptop runs answers HTTP 000.
        run = function_body("run")
        trust = run.find("sudo cp ops/enrollment/ca/$NAME/root-cert.pem /usr/local/share/ca-certificates/$NAME-root.crt && sudo update-ca-certificates")
        self.assertTrue(0 < trust < run.find("goatbuilder $GB_FLAGS assay $NAME"), "the root is trusted, as the tutorial says, before the assay")
        tut = (ROOT / "docs/tutorials/00-goatlite.md").read_text()
        self.assertIn("sudo cp ops/enrollment/ca/pasture/root-cert.pem /usr/local/share/ca-certificates/pasture-root.crt", tut)

    def test_the_tutorial_still_finishes_that_way(self):
        tut = (ROOT / "docs/tutorials/00-goatlite.md").read_text()
        for line in ("python3 ops/validation/generate-values.py pasture", "ops/scripts/create-assay-probe-identity.sh pasture", "goatbuilder assay pasture"):
            self.assertIn(line, tut)


class LabNamesTheStepThatFailed(unittest.TestCase):
    """A run that ends with exit 3 (the stand-up or its acceptance gate did not exit 0)
    names the step that failed and its log, in its output and in summary.json, so a
    reader of the job's log needs nothing else to find it."""

    def test_every_step_on_the_clock_names_itself_when_it_fails(self):
        run = function_body("run")
        self.assertNotRegex(run, r"\|\| rc=\$\?\n", "no step sets rc without naming itself")
        for log in ("standup-1.log", "phase11.log", "standup-12.log", "assay-setup.log", "assay.log"):
            self.assertRegex(run, r'tee "\$RECORD/' + re.escape(log) + r'" \|\| failed "[^"]+" "' + re.escape(log) + r'"',
                             f"the step writing {log} names itself on failure")

    def test_exit_3_prints_the_failed_step_and_the_summary_keeps_it(self):
        # run()'s summary is a Python heredoc whose dict closes at column 0, so read the file.
        self.assertRegex(LAB_SH, r'echo "lab: FAILED: \$FAILED_STEP[^"]*"[^\n]*\n[^\n]*exit 3', "exit 3 follows a line naming the failed step")
        self.assertIn('"failed_step": failed_step', LAB_SH, "summary.json keeps the failed step")
        self.assertIn("lab: FAILED", LAB_SH)


class LabBundleReadsTheHostImageCache(unittest.TestCase):
    """The laptop builds the site bundle with the host's image cache (LAB_IMAGE_CACHE, an
    OCI layout on the host; goatbuilder bundle's GOATBUILDER_IMAGE_CACHE): the laptop's
    pulls leave through the host's address, and a registry counts every manifest request
    against that address's pull limit (Docker Hub's). Unset, the bundle pulls everything,
    as before."""

    def test_the_cache_is_copied_into_the_laptop_before_the_bundle(self):
        prepare = function_body("prepare_laptop")
        copy = prepare.find('"$LAB_IMAGE_CACHE"')
        bundle = prepare.find("goatbuilder bundle $NAME")
        self.assertTrue(0 < copy < bundle, "the host's cache reaches the laptop before goatbuilder bundle runs")
        self.assertIn("GOATBUILDER_IMAGE_CACHE=$gic goatbuilder bundle $NAME", prepare, "the bundle reads the copy")
        self.assertIn('gic="~/image-cache"', prepare, "the copy is the laptop's ~/image-cache; empty, the bundle reads none")

    def test_with_no_cache_the_bundle_runs_as_before(self):
        prepare = function_body("prepare_laptop")
        self.assertRegex(prepare, r'if \[ -n "\$\{?LAB_IMAGE_CACHE', "the copy happens only when LAB_IMAGE_CACHE is set")
        self.assertIn("LAB_IMAGE_CACHE", LAB_SH.split("\n\n")[0] + LAB_SH[:3000], "the header names LAB_IMAGE_CACHE among the lab's env")
