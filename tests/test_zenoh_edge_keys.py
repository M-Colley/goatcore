"""The edge makes its own two peering leaf keys (gate row B10, slice (b)).

goat-zenoh-edge's tasks/edge-keys.yml, run on localhost with real OpenSSL behind a
stand-in on PATH that records, for every key it makes, the umask it ran under and
the key file's mode the moment OpenSSL returns:

- each key is made under umask 077 into a 0700 directory, so it is never readable
  by anyone else, not even for a moment, and is 0600 as made;
- an existing key is kept, and its request is the same key's;
- each request's subject is exactly CN = the name it is given, with no extension;
- the role refuses to make keys while goat_zenoh_edge_install_certs is off.
"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "ops/ansible/roles/goat-zenoh-edge/tasks/edge-keys.yml"
DEFAULTS = ROOT / "ops/ansible/roles/goat-zenoh-edge/defaults/main.yml"
OUT_CN, IN_CN = "fed.xaa.xab.01", "fed.xab.xaa.01"


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook") and shutil.which("openssl"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook or openssl is not on PATH")
    case.skipTest("ansible-playbook and openssl are required")


class EdgeKeys(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.d = Path(tempfile.mkdtemp(prefix="edge-keys-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.tls = self.d / "etc" / "tls"
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.log = self.d / "openssl.log"
        real = shutil.which("openssl")
        # The stand-in: for `openssl ecparam ... -genkey ... -out <file>`, record the
        # umask it was started with and the file's mode right after the real
        # OpenSSL wrote it, with nothing in between.
        stand_in = self.bin / "openssl"
        stand_in.write_text(
            "#!/bin/sh\n"
            "out=; prev=; for a; do [ \"$prev\" = -out ] && out=$a; prev=$a; done\n"
            f"case \" $* \" in *\" -genkey \"*) echo \"umask $(umask)\" >> '{self.log}';; esac\n"
            f"'{real}' \"$@\"; rc=$?\n"
            f"case \" $* \" in *\" -genkey \"*) [ -n \"$out\" ] && echo \"mode $(stat -c %a \"$out\" 2>/dev/null || stat -f %Lp \"$out\") $out\" >> '{self.log}';; esac\n"
            "exit $rc\n"
        )
        stand_in.chmod(0o755)

    def play(self, install_certs=True, new_keys=False, cns=None, check=False, certs=None, partner="xab"):
        pb = self.d / "play.yml"
        result = self.d / "requests.json"
        if result.exists():
            result.unlink()  # each run's result is its own
        pb.write_text(
            "- hosts: localhost\n"
            "  connection: local\n"
            "  gather_facts: false\n"
            "  tasks:\n"
            "    - ansible.builtin.include_tasks: " + str(TASK) + "\n"
            "    - ansible.builtin.copy:\n"
            "        content: \"{{ goat_zenoh_edge_key_requests | to_json }}\"\n"
            f"        dest: '{result}'\n"
            "        mode: '0600'\n"
        )
        extra = {
            "_ze_keys_partner": partner,
            "_ze_keys_install": install_certs,
            "_ze_keys_new": new_keys,
            "_ze_keys_certs": certs or {},
            "_ze_keys_dir": str(self.tls),
            "_ze_keys_owner": os.getuid(),
            "_ze_keys_group": os.getgid(),
            "goat_zenoh_edge_key_cns": cns or {"peering-outward": OUT_CN, "peering-inward": IN_CN},
            "ansible_python_interpreter": shutil.which("python3"),
        }
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="0",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(pb), "-e", json.dumps(extra)] + (["--check"] if check else []),
                           env=env, capture_output=True, text=True, timeout=180)
        return r, (json.loads(result.read_text()) if result.exists() else None)

    def key(self, leaf):
        return self.tls / f"{leaf}-key.pem"

    def test_each_key_is_made_under_umask_077_and_is_0600_as_made(self):
        r, requests = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.log.read_text().splitlines()
        umasks = [line.split()[1] for line in log if line.startswith("umask ")]
        modes = [line.split()[1] for line in log if line.startswith("mode ")]
        self.assertEqual(len(umasks), 2, log)
        self.assertTrue(all(u in ("0077", "077") for u in umasks), log)
        self.assertEqual(modes, ["600", "600"], log)
        self.assertEqual(stat.S_IMODE(self.tls.stat().st_mode), 0o700)
        self.assertEqual((self.tls / ".peering").read_text().strip(), "xab")
        for leaf in ("peering-outward", "peering-inward"):
            self.assertEqual(stat.S_IMODE(self.key(leaf).stat().st_mode), 0o600, leaf)

    def test_each_request_is_its_keys_with_exactly_the_given_cn_and_no_extension(self):
        r, requests = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(requests), ["peering-inward", "peering-outward"])
        for leaf, cn in (("peering-outward", OUT_CN), ("peering-inward", IN_CN)):
            csr = self.d / f"{leaf}.csr"
            csr.write_text(requests[leaf])
            self.assertNotIn("PRIVATE KEY", requests[leaf])
            subject = subprocess.run(["openssl", "req", "-in", str(csr), "-noout", "-subject", "-nameopt", "RFC2253"],
                                     capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(subject, "subject=CN=" + cn)
            text = subprocess.run(["openssl", "req", "-in", str(csr), "-noout", "-text"],
                                  capture_output=True, text=True, check=True).stdout
            self.assertNotIn("X509v3", text)
            self.assertIn("ecdsa-with-SHA256", text)
            pub_req = subprocess.run(["openssl", "req", "-in", str(csr), "-noout", "-pubkey"],
                                     capture_output=True, text=True, check=True).stdout
            pub_key = subprocess.run(["openssl", "pkey", "-in", str(self.key(leaf)), "-pubout"],
                                     capture_output=True, text=True, check=True).stdout
            self.assertEqual(pub_req, pub_key, leaf)

    def test_an_existing_key_is_kept(self):
        r, first = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = self.key("peering-outward").read_bytes()
        self.log.unlink()
        r, again = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.key("peering-outward").read_bytes(), before)
        self.assertFalse(self.log.exists() and "umask" in self.log.read_text(), "a key was made again")

    def test_no_key_is_made_while_the_role_does_not_install_the_certificates(self):
        r, _ = self.play(install_certs=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("goat_zenoh_edge_install_certs", r.stdout + r.stderr)
        self.assertFalse(self.key("peering-outward").exists())
        self.assertFalse(self.log.exists() and "umask" in self.log.read_text())

    def test_no_key_is_made_for_an_unnamed_partner(self):
        # The directory and its .peering file name the partner; an empty one would put the
        # keys where phase 12 never reads them.
        r, _ = self.play(partner="")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("goat_zenoh_edge_partner_id", r.stdout + r.stderr)
        self.assertFalse(self.key("peering-outward").exists())

    def place_key(self, leaf):
        self.tls.mkdir(parents=True, exist_ok=True)
        self.tls.chmod(0o700)
        subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(self.key(leaf))],
                       check=True, capture_output=True)
        self.key(leaf).chmod(0o600)
        return self.key(leaf).read_bytes()

    def test_a_key_phase_2_did_not_make_is_refused(self):
        # A key another path put here (a one-driver peering's phase 12 installs the
        # controller's key at this same path) is never sent for signing as the edge's.
        before = self.place_key("peering-outward")
        r, requests = self.play()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_prepare_new_edge_keys", r.stdout + r.stderr)
        self.assertIsNone(requests)
        self.assertEqual(self.key("peering-outward").read_bytes(), before)

    def test_a_key_its_marker_does_not_name_is_refused(self):
        r, _ = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.key("peering-outward").unlink()
        self.place_key("peering-outward")
        r, requests = self.play()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("peering_prepare_new_edge_keys", r.stdout + r.stderr)
        self.assertIsNone(requests)

    def test_new_edge_keys_replaces_both_keys_and_their_requests(self):
        r, first = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        old = {leaf: self.key(leaf).read_bytes() for leaf in ("peering-outward", "peering-inward")}
        r, second = self.play(new_keys=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for leaf in ("peering-outward", "peering-inward"):
            self.assertNotEqual(self.key(leaf).read_bytes(), old[leaf], leaf)
            self.assertNotEqual(second[leaf], first[leaf], leaf)
            self.assertEqual(stat.S_IMODE(self.key(leaf).stat().st_mode), 0o600, leaf)
        self.assertEqual(sorted(p.name for p in self.tls.iterdir() if p.name.endswith("-key.pem")),
                         ["peering-inward-key.pem", "peering-outward-key.pem"], "no old key is kept")
        new = {leaf: self.key(leaf).read_bytes() for leaf in ("peering-outward", "peering-inward")}
        r, _ = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for leaf in ("peering-outward", "peering-inward"):
            self.assertEqual(self.key(leaf).read_bytes(), new[leaf], "a plain run after it keeps the new keys")

    def test_a_name_with_a_line_break_is_refused(self):
        r, requests = self.play(cns={"peering-outward": OUT_CN + "\n", "peering-inward": IN_CN})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIsNone(requests)

    def test_new_edge_keys_is_refused_while_a_certificate_for_a_key_is_installed(self):
        # Once phase 12 has installed a certificate for the edge's key, the peering runs on it:
        # the switch left set never deletes a live key.
        r, _ = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = self.key("peering-outward").read_bytes()
        subprocess.run(["openssl", "req", "-new", "-x509", "-key", str(self.key("peering-outward")), "-subj", "/CN=" + OUT_CN,
                        "-days", "1", "-out", str(self.tls / "peering-outward.pem")], check=True, capture_output=True)
        r, requests = self.play(new_keys=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("installed", r.stdout + r.stderr)
        self.assertEqual(self.key("peering-outward").read_bytes(), before)

    def test_a_check_mode_run_on_keys_already_made_changes_nothing_and_passes(self):
        r, _ = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = {p.name: p.read_bytes() for p in self.tls.iterdir()}
        r, _ = self.play(check=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in self.tls.iterdir()}, before)

    def test_new_edge_keys_reads_the_certificate_where_the_deployment_puts_it(self):
        r, _ = self.play()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        elsewhere = self.d / "certs" / "outward.pem"
        elsewhere.parent.mkdir()
        subprocess.run(["openssl", "req", "-new", "-x509", "-key", str(self.key("peering-outward")), "-subj", "/CN=" + OUT_CN,
                        "-days", "1", "-out", str(elsewhere)], check=True, capture_output=True)
        r, _ = self.play(new_keys=True, certs={"peering-outward": str(elsewhere)})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("installed", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
