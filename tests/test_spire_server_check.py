"""spire-server-check.yml passes only on the host that already runs a trust domain's
SPIRE server, with the CA a sibling site's server holds for it.

join-node runs this read-only play before it deploys a founder's SPIRE server again
for federation (ADR 1164 D2); that deploy passes spire_enabled=true, so the play is
what keeps it off an agent-only node or a host with no server of that trust domain
running. Afterwards it proves each server holds the other's bundle.

Each case runs the play with ansible-playbook on two local inventory hosts (the
server being checked, and the sibling whose held bundle it is compared with), with a
stand-in docker first on PATH that answers `inspect`, `bundle show` (this host's
CA) and `bundle list` (the bundle held), from files the test writes, and
certificates made with openssl.

Checked:
  - the server's config, running CA and the sibling's held bundle agree: passes;
  - an agent-only node: refused;
  - the container not running: refused;
  - server.conf names another trust domain: refused;
  - the running CA names another trust domain: refused;
  - the running CA is not one the sibling holds for that trust domain: refused;
  - the federated bundle expected is not held: refused;
  - run without spire_ca_as_held_by, as join-node's gate that each server holds the
    other's bundle runs it: passes, the CA comparison skipped (its task delegates
    to that host, and Ansible resolves delegate_to before when).

Run: python3 -m pytest tests/test_spire_server_check.py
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
PLAY = ROOT / "ops/ansible/spire-server-check.yml"
TD = "zagros.zagros.lan"

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    import os, sys
    args = sys.argv[1:]
    d = os.environ["FAKE_DIR"]
    def read(name):
        p = os.path.join(d, name)
        return open(p).read() if os.path.exists(p) else None
    if args[:1] == ["inspect"]:
        print(read("running") or "false")
    elif "show" in args:
        sys.stdout.write(read("own.pem"))
    elif "list" in args:
        pem = read("held-" + args[args.index("-id") + 1].replace("spiffe://", "") + ".pem")
        if pem is None:
            sys.exit("rpc error: code = NotFound desc = no such bundle")
        sys.stdout.write(pem)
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


class ServerCheck(unittest.TestCase):
    def setUp(self):
        require_tools(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        (self.tmp / "fake").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(STAND_IN)
        docker.chmod(0o755)

    def cert(self, uri):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-subj", "/CN=spire-ca", "-addext", f"subjectAltName=URI:{uri}",
                        "-addext", "basicConstraints=critical,CA:TRUE", "-days", "1",
                        "-keyout", str(d / "k.pem"), "-out", str(d / "c.pem")], check=True, capture_output=True)
        return (d / "c.pem").read_text()

    def run_with(self, own, held, conf_td=TD, running="true", agent_only=False, federated=None, held_by="zagros-b-core-1"):
        f = self.tmp / "fake"
        (f / "own.pem").write_text(own)
        (f / f"held-{TD}.pem").write_text(held)
        (f / "running").write_text(running + "\n")
        if federated:
            (f / f"held-{federated}.pem").write_text(self.cert(f"spiffe://{federated}"))
        (self.tmp / "server.conf").write_text(f'server {{\n    trust_domain       = "{conf_td}"\n}}\n')
        (self.tmp / "inventory.ini").write_text(
            f"[zagros_hosts]\nmgmt-zagros-01 ansible_connection=local spire_config_dir={self.tmp} "
            f"spire_agent_only={json.dumps(agent_only)}\n"
            "[zagros_b_hosts]\nzagros-b-core-1 ansible_connection=local\n")
        args = ["ansible-playbook", "-i", str(self.tmp / "inventory.ini"), str(PLAY),
                "-e", "target=zagros_hosts", "-l", "mgmt-zagros-01", "-e", f"spire_expected_trust_domain={TD}",
                "-e", "ansible_become=false"]
        if held_by is not None:
            args += ["-e", f"spire_ca_as_held_by={held_by}"]
        if federated is not None:
            args += ["-e", "spire_expected_federated_bundle=zagros-b.zagros.lan"]
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1", FAKE_DIR=str(f))
        return subprocess.run(args, env=env, capture_output=True, text=True)

    def test_the_founders_own_server_passes(self):
        ca = self.cert(f"spiffe://{TD}")
        r = self.run_with(ca, ca, federated="zagros-b.zagros.lan")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_an_agent_only_node_is_refused(self):
        ca = self.cert(f"spiffe://{TD}")
        r = self.run_with(ca, ca, agent_only=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("agent-only", r.stdout)

    def test_a_stopped_container_is_refused(self):
        ca = self.cert(f"spiffe://{TD}")
        self.assertNotEqual(self.run_with(ca, ca, running="false").returncode, 0)

    def test_a_config_for_another_trust_domain_is_refused(self):
        ca = self.cert(f"spiffe://{TD}")
        r = self.run_with(ca, ca, conf_td="elsewhere.example.org")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("is not configured for", r.stdout)

    def test_a_running_ca_of_another_trust_domain_is_refused(self):
        other = self.cert("spiffe://elsewhere.example.org")
        r = self.run_with(other, self.cert(f"spiffe://{TD}"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("running server's CA names", r.stdout)

    def test_a_second_ca_with_the_same_name_is_refused(self):
        r = self.run_with(self.cert(f"spiffe://{TD}"), self.cert(f"spiffe://{TD}"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("does not hold", r.stdout)

    def test_a_federated_bundle_not_held_is_refused(self):
        ca = self.cert(f"spiffe://{TD}")
        r = self.run_with(ca, ca, federated="")
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_without_a_named_host_the_ca_comparison_is_skipped(self):
        ca = self.cert(f"spiffe://{TD}")
        r = self.run_with(ca, self.cert(f"spiffe://{TD}"), federated="zagros-b.zagros.lan", held_by=None)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("is undefined", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
