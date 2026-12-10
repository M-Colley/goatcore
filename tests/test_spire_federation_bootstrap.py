"""A site's SPIRE server takes a sibling site's bundle from the sibling's own server,
once, and only when every certificate in it names the sibling's trust domain.

ADR 1164 D2: the sites of one goatnet recognise each other by SPIRE federation. A
`spire_federates_with` entry with `bootstrap_from` names the inventory host of the
sibling's server, which must be an inventory host whose own server.conf names that
trust domain. The role reads `bundle show` there over Ansible's own connection and
sets it with `bundle set`, but only while this server answers NotFound for that
trust domain (afterwards the bundle endpoint refreshes it, and a bootstrap on every
deploy would replace a refreshed bundle with an older one); any other answer stops
the run. Only certificates that are CAs whose URI SANs are exactly the sibling's
trust domain reach `bundle set`; anything else in the read is refused.

Each case runs the role's tasks/federation-bootstrap.yml with ansible-playbook on
two local inventory hosts (this site's server and the sibling's), with a stand-in
docker first on PATH that keeps the server's bundles in a file, answers `bundle
show` with the sibling's PEM, and records each `bundle set`. The certificates are
made with openssl, with the URI SANs SPIRE's CA certificates carry.

Checked:
  - no bundle held: the sibling's bundle is read on the sibling and set here;
  - a bundle held: nothing is read or set;
  - the held check answers neither a bundle nor NotFound: refused, nothing set;
  - bootstrap_from is not an inventory host: refused, nothing read;
  - the sibling's server.conf names another trust domain: refused, nothing read;
  - the sibling's bundle names another trust domain: refused, nothing set;
  - one of two certificates names another trust domain: refused, nothing set;
  - a certificate that is not a CA, one with a second name, or a PEM block that is
    not a certificate: refused;
  - federation off: nothing is read or set;
  - a sibling named in spire_federation_rebuilt_siblings whose bundle shares no
    certificate with the one held (ADR 1319 decision 3): read and the held bundle
    replaced, so the old CA is no longer held;
  - a named sibling whose bundle shares a certificate with the held one: read,
    nothing set;
  - a named sibling whose bundle fails the certificate checks: refused, the held
    bundle kept;
  - a named trust domain this server does not federate with: ignored.

Run: python3 -m pytest tests/test_spire_federation_bootstrap.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks/federation-bootstrap.yml"
SIBLING_TD = "zagros.zagros.lan"

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in for `docker exec [-i] spire-server .../spire-server bundle list|show|set ...`.
    import json, os, sys
    args = sys.argv[1:]
    state = os.environ["FAKE_SPIRE_STATE"]
    held = json.load(open(state))
    def flag(name):
        return args[args.index(name) + 1] if name in args else None
    with open(os.environ["FAKE_SPIRE_LOG"], "a") as log:
        log.write(" ".join(a for a in args if a.startswith(("list", "show", "set"))) + "\\n")
    if "list" in args:
        if os.environ.get("FAKE_LIST_ERROR"):
            sys.exit("rpc error: code = Unavailable desc = connection refused")
        pem = held.get(flag("-id"))
        if pem is None:
            sys.exit("rpc error: code = NotFound desc = no such bundle")
        sys.stdout.write(pem)
    elif "show" in args:
        sys.stdout.write(open(os.environ["FAKE_SIBLING_PEM"]).read())
    elif "set" in args:
        held[flag("-id")] = sys.stdin.read()
        json.dump(held, open(state, "w"))
    else:
        sys.exit("stand-in docker: unexpected call " + " ".join(args))
    """)


def require_tools(case):
    for tool in ("ansible-playbook", "openssl"):
        if shutil.which(tool):
            continue
        if tool == "ansible-playbook" and os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
            case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
        case.skipTest(f"{tool} is required")


class SiblingBundleBootstrap(unittest.TestCase):
    def setUp(self):
        require_tools(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(STAND_IN)
        docker.chmod(0o755)
        (self.tmp / "sibling").mkdir()
        (self.tmp / "inventory.ini").write_text(
            "[zagros_b_hosts]\nzagros-b-core-1 ansible_connection=local\n"
            f"[zagros_hosts]\nzagros-core-1 ansible_connection=local spire_config_dir={self.tmp / 'sibling'}\n")

    def cert(self, uri, ca=True):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-subj", "/CN=spire-ca", "-addext", f"subjectAltName=URI:{uri}",
                        "-addext", "basicConstraints=critical,CA:" + ("TRUE" if ca else "FALSE"), "-days", "1",
                        "-keyout", str(d / "k.pem"), "-out", str(d / "c.pem")],
                       check=True, capture_output=True)
        return (d / "c.pem").read_text()

    def run_with(self, held, sibling_pem, enabled=True, source="zagros-core-1", sibling_td=SIBLING_TD, list_error=False,
                 rebuilt=()):
        (self.tmp / "sibling/server.conf").write_text(f'server {{\n    trust_domain       = "{sibling_td}"\n}}\n')
        state, log, pem = self.tmp / "state.json", self.tmp / "calls.log", self.tmp / "sibling.pem"
        state.write_text(json.dumps(held))
        log.write_text("")
        pem.write_text(sibling_pem)
        play = self.tmp / "play.yml"
        play.write_text(textwrap.dedent(f"""\
            - hosts: zagros-b-core-1
              gather_facts: false
              vars:
                spire_bin_dir: /opt/spire/bin
                spire_federation_enabled: {json.dumps(enabled)}
                spire_federation_rebuilt_siblings: {json.dumps(list(rebuilt))}
                spire_federates_with:
                  - trust_domain: {SIBLING_TD}
                    bundle_endpoint_url: "https://100.127.0.1:8443"
                    endpoint_spiffe_id: "spiffe://{SIBLING_TD}/spire/server"
                    bootstrap_from: {source}
              tasks:
                - ansible.builtin.import_tasks: {TASKS}
            """))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   FAKE_SPIRE_STATE=str(state), FAKE_SPIRE_LOG=str(log), FAKE_SIBLING_PEM=str(pem),
                   FAKE_LIST_ERROR="1" if list_error else "")
        r = subprocess.run(["ansible-playbook", "-i", str(self.tmp / "inventory.ini"), str(play)],
                           env=env, capture_output=True, text=True)
        return r, json.loads(state.read_text()), log.read_text().split()

    def test_a_missing_sibling_bundle_is_read_on_the_sibling_and_set(self):
        pem = self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({}, pem)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{SIBLING_TD}": pem})
        self.assertEqual(calls, ["list", "show", "set"])

    def test_a_held_bundle_is_left_alone(self):
        old = self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({f"spiffe://{SIBLING_TD}": old}, self.cert(f"spiffe://{SIBLING_TD}"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{SIBLING_TD}": old}, "a refreshed bundle is never replaced")
        self.assertEqual(calls, ["list"])

    def test_a_bundle_naming_another_trust_domain_is_refused(self):
        r, held, calls = self.run_with({}, self.cert("spiffe://elsewhere.example.org"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("not spiffe://" + SIBLING_TD, r.stdout)
        self.assertEqual(held, {})
        self.assertNotIn("set", calls)

    def test_one_certificate_of_two_naming_another_domain_is_refused(self):
        pem = self.cert(f"spiffe://{SIBLING_TD}") + self.cert("spiffe://elsewhere.example.org")
        r, held, calls = self.run_with({}, pem)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(held, {})
        self.assertNotIn("set", calls)

    def test_federation_off_reads_and_sets_nothing(self):
        r, held, calls = self.run_with({}, self.cert(f"spiffe://{SIBLING_TD}"), enabled=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((held, calls), ({}, []))

    def test_a_held_check_that_answers_neither_is_refused(self):
        r, held, calls = self.run_with({}, self.cert(f"spiffe://{SIBLING_TD}"), list_error=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual((held, calls), ({}, ["list"]))

    def test_a_source_outside_the_inventory_is_refused(self):
        r, held, calls = self.run_with({}, self.cert(f"spiffe://{SIBLING_TD}"), source="spire.elsewhere.example.org")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("not another host of", r.stdout)
        self.assertEqual((held, calls), ({}, []))

    def test_a_source_whose_server_runs_another_trust_domain_is_refused(self):
        r, held, calls = self.run_with({}, self.cert(f"spiffe://{SIBLING_TD}"), sibling_td="elsewhere.example.org")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("does not run that site's server", r.stdout)
        self.assertEqual((held, calls), ({}, ["list"]))

    def test_a_certificate_that_is_not_a_ca_is_refused(self):
        r, held, calls = self.run_with({}, self.cert(f"spiffe://{SIBLING_TD}", ca=False))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(held, {})
        self.assertNotIn("set", calls)

    def test_a_certificate_with_a_second_name_is_refused(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-subj", "/CN=spire-ca", "-addext", f"subjectAltName=URI:spiffe://{SIBLING_TD},DNS:spire.example.org",
                        "-addext", "basicConstraints=critical,CA:TRUE", "-days", "1",
                        "-keyout", str(d / "k.pem"), "-out", str(d / "c.pem")], check=True, capture_output=True)
        r, held, calls = self.run_with({}, (d / "c.pem").read_text())
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(held, {})
        self.assertNotIn("set", calls)

    def test_a_pem_block_that_is_not_a_certificate_is_refused(self):
        pem = self.cert(f"spiffe://{SIBLING_TD}") + "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n"
        r, held, calls = self.run_with({}, pem)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(held, {})
        self.assertNotIn("set", calls)

    def test_a_rebuilt_sibling_s_bundle_replaces_the_held_one(self):
        old, new = self.cert(f"spiffe://{SIBLING_TD}"), self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({f"spiffe://{SIBLING_TD}": old}, new, rebuilt=[f"spiffe://{SIBLING_TD}"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{SIBLING_TD}": new}, "the old CA is no longer held")
        self.assertEqual(calls, ["list", "show", "set"])

    def test_a_rebuilt_sibling_that_shares_a_certificate_is_left_to_the_refresh(self):
        old, added = self.cert(f"spiffe://{SIBLING_TD}"), self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({f"spiffe://{SIBLING_TD}": old}, old + added, rebuilt=[SIBLING_TD])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(held, {f"spiffe://{SIBLING_TD}": old})
        self.assertEqual(calls, ["list", "show"])

    def test_a_rebuilt_sibling_s_bundle_that_fails_the_checks_is_refused(self):
        old = self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({f"spiffe://{SIBLING_TD}": old}, self.cert("spiffe://elsewhere.example.org"),
                                       rebuilt=[SIBLING_TD])
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(held, {f"spiffe://{SIBLING_TD}": old})
        self.assertNotIn("set", calls)

    def test_a_rebuilt_trust_domain_this_server_does_not_federate_with_is_ignored(self):
        old = self.cert(f"spiffe://{SIBLING_TD}")
        r, held, calls = self.run_with({f"spiffe://{SIBLING_TD}": old}, self.cert(f"spiffe://{SIBLING_TD}"),
                                       rebuilt=["zagros-c.zagros.lan"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((held, calls), ({f"spiffe://{SIBLING_TD}": old}, ["list"]))


if __name__ == "__main__":
    unittest.main()
