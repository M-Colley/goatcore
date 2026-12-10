#!/usr/bin/env python3
"""Tutorial 1 takes a reader who has no team store, no accounts and no goatnet yet.

A first goatnet is stood up by someone with none of the team's machinery: no
password store, no cloud account, no existing site to copy. Each check below is
a step tutorial 1 must name for that reader, where the reader needs it:

  * section 1: where cosign comes from, and the goat client beside goatbuilder
    (phase 12's assay probe runs `goat`);
  * section 3: the pins are generated, and a component the site does not run is
    declared absent; the setup with no team store (the env-file store, made by
    `goatbuilder secrets init`, and no AWS); the Ubuntu tool install; that the
    first standup needs no signed intent; that one core host with no
    observability host is a whole first site;
  * section 4: the laptop resolves the goatnet's names before the standup, on a
    LAN site too (phase 11 calls the management service from the laptop), and
    the laptop trusts the goatnet's root certificate before phase 13's assay;
  * section 5: checkpoint 3 waits for a second goatnet.

A second cold read, which reached green, added the steps it had to find for
itself: the cosign download and its checksum; that the scaffold exits 1 until
every TBD_ is filled; the values of a host with no data disk and the parity
entry that records the choice; one starting file for the cert manifest; the
command that writes the ACL matrix; and which of tutorial 0's tools a reader
of the release binaries needs; and that the observability host is optional,
with where adding one is described.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/tutorials/01-new-goatnet.md"


def section(text, number):
    """The body of `## <number>. ...`, up to the next `## ` heading."""
    m = re.search(rf"^## {number}\. [^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else ""


class TutorialOneWithoutATeamStore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = PAGE.read_text()
        cls.s1, cls.s3, cls.s4, cls.s5 = (section(cls.text, n) for n in (1, 3, 4, 5))
        for n, body in zip((1, 3, 4, 5), (cls.s1, cls.s3, cls.s4, cls.s5)):
            assert body, f"tutorial 1 has no section {n}"

    def test_section_1_says_where_cosign_comes_from(self):
        self.assertRegex(self.s1, r"github\.com/sigstore/cosign/releases",
                         "section 1 runs cosign and does not say where it comes from")

    def test_section_1_installs_the_goat_client(self):
        self.assertIn("goat_get_release_tag", self.s1, "section 1 does not find the goat release the checkout serves")
        self.assertIn("goat --version", self.s1, "section 1 does not install the goat client phase 12 runs")

    def test_section_3_generates_the_pins_and_declares_absent_components(self):
        self.assertIn("python3 ops/pins/generate-pins.py", self.s3, "section 3 does not run the pins generator")
        self.assertRegex(self.s3, r"absent: true", "section 3 does not show a component declared absent")

    def test_section_3_has_the_setup_with_no_team_store(self):
        for needed in ("ops/goatbuilder/posture.yml", "goatbuilder secrets init --env", "env-file",
                       "GOAT_AWS_MODE=none"):
            self.assertIn(needed, self.s3, f"section 3's setup with no team store does not name {needed}")

    def test_section_3_links_the_ubuntu_tool_install(self):
        self.assertIn("00-goatlite.md#on-ubuntu-2404", self.s3, "section 3 does not link the Ubuntu 24.04 install")

    def test_section_3_says_the_first_standup_needs_no_signed_intent(self):
        self.assertRegex(self.s3, r"STALE", "section 3 does not answer the stale-signature line the pins print")

    def test_section_3_says_one_core_host_is_a_whole_first_site(self):
        self.assertIn("has_obs_host", self.s3, "section 3 does not say how a site with no observability host is declared")

    def test_section_4_resolves_the_zone_before_the_standup(self):
        hosts = self.s4.find("/etc/hosts")
        self.assertGreaterEqual(hosts, 0, "section 4 does not make the laptop resolve the goatnet's names")
        self.assertLess(hosts, self.s4.find("goatbuilder standup <env> --site <founder-site> --ack"),
                        "the laptop resolves the names only after the standup starts")

    def test_section_4_trusts_the_root_before_the_assay(self):
        trust = self.s4.find("update-ca-certificates")
        self.assertGreaterEqual(trust, 0, "section 4 does not have the laptop trust the goatnet's root certificate")
        self.assertIn("--to 12", self.s4, "section 4 does not stop the run before phase 13's assay")
        self.assertLess(self.s4.find("--to 12"), trust, "the root is trusted before the run reaches it")
        self.assertIn("--from 13", self.s4[trust:], "section 4 does not resume at phase 13 once the root is trusted")

    def test_section_5_says_checkpoint_3_waits_for_a_second_goatnet(self):
        cp3 = self.s5[self.s5.find("**Checkpoint 3.**"):]
        self.assertRegex(cp3, r"(?i)second goatnet", "checkpoint 3 does not say it waits for a second goatnet")

    def test_section_1_downloads_and_checks_cosign(self):
        for needed in ("sigstore/cosign/releases/download/v", "cosign_checksums.txt",
                       "mkdir -p ~/.local/bin", "install -m 0755 cosign-<os>-<arch> ~/.local/bin/cosign", 'PATH="$HOME/.local/bin:$PATH"'):
            self.assertIn(needed, self.s1, f"section 1 does not download and check cosign ({needed})")

    def test_section_1_installs_with_flags_macos_install_has(self):
        self.assertNotIn("install -D", self.s1, "macOS's BSD install has no -D")

    def test_section_3_says_the_scaffold_exits_1_until_every_tbd_is_filled(self):
        self.assertIn("NOTHING HERE IS DEPLOYABLE YET", self.s3,
                      "section 3 does not say the scaffold's exit status 1 is expected")

    def test_section_3_writes_out_a_host_with_no_data_disk(self):
        for needed in ("luks_volumes_mgmt_host: []", 'docker_engine_data_root: "/var/lib/docker"',
                       'docker_engine_containerd_root: "/var/lib/containerd"',
                       "require_docker_data_separate_mount: false", "__group_class__",
                       "ops/ansible/group_vars/.groupvars-parity.yaml"):
            self.assertIn(needed, self.s3, f"section 3's host with no data disk does not write {needed}")

    def test_section_3_names_one_starting_file_for_the_cert_manifest(self):
        self.assertNotIn("TEMPLATE-certs.yaml", self.s3,
                         "section 3 names two starting files for the cert manifest")

    def test_section_3_runs_the_acl_matrix_generator(self):
        self.assertIn("python3 ops/warrant/generate.py", self.s3, "section 3 does not write the ACL matrix")

    def test_section_3_says_which_tools_a_release_reader_needs(self):
        for needed in ("rustup", "sshpass", "aws-vault", "go"):
            self.assertIn(needed, self.s3, f"section 3 does not say whether a release reader needs {needed}")
        self.assertIn("ops/enrollment", self.s3, "section 3 does not say why go is still needed")

    def test_section_3_says_the_observability_host_is_optional_and_where_adding_one_is(self):
        item1 = self.s3[self.s3.find("1. **Hardware.**"):self.s3.find("2. **The site's declaration.**")]
        self.assertRegex(item1, r"optional", "item 1 does not say the observability host is optional")
        self.assertIn("goatnet-standup.md#", item1, "item 1 does not link where adding an observability host is described")
        self.assertIn("Forgejo", item1, "item 1 does not say an observability host needs a Forgejo the goatnet runs")


if __name__ == "__main__":
    unittest.main()
