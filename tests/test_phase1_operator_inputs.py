#!/usr/bin/env python3
"""What standup's phase 1 needs from a new goatnet's operator, and where each comes from.

Phase 1 refuses a run without OWNER_EMAIL and PLATFORM_ADMIN_SSH_PUBKEYS, and a site's
leaves need the goatnet's CA. A new goatnet has none of these yet, so:

- .envrc.example lists both variables, each with a note saying where its value comes from;
- `goatbuilder secrets init` writes both into the env file and lists them as values the
  operator supplies (the operator's own SSH public key fills PLATFORM_ADMIN_SSH_PUBKEYS
  when there is one);
- GB-071's printed mint command adds --mint-ca-if-missing when the site's CA root is not
  there yet, so the command works on a goatnet with no CA;
- tutorial 1 says to create the goatnet's CA.
"""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class EnvrcExample(unittest.TestCase):
    def test_both_inputs_are_listed_with_where_their_value_comes_from(self):
        text = subprocess.run(["python3", str(ROOT / "ops/scripts/generate-envrc-example.py"), "--stdout"],
                              capture_output=True, text=True, check=True).stdout.splitlines()
        for name in ("OWNER_EMAIL", "PLATFORM_ADMIN_SSH_PUBKEYS"):
            at = next(i for i, l in enumerate(text) if l.startswith(f"export {name}="))
            notes = [l for l in text[at - 4:at] if l.startswith("# source: ")]
            self.assertTrue(notes, f"{name} has a source note: {text[at - 4:at + 1]}")
        owner = "\n".join(text)
        self.assertIn("deploy.owner", owner)


class SecretsInit(unittest.TestCase):
    def setUp(self):
        self.p = load("posture_under_test", "ops/secrets/posture.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        (self.home / ".ssh").mkdir(parents=True)
        self.out = Path(self.tmp.name) / "zagros.env"

    def tearDown(self):
        self.tmp.cleanup()

    def init(self, if_env_file=False, config=""):
        buf = io.StringIO()
        cfg = Path(self.tmp.name) / "goatbuilder.yaml"
        cfg.write_text(config)
        with mock.patch.object(self.p, "bindings_for", return_value={"ZAGROS_PG_PASS": "pg_password"}), \
                mock.patch.object(self.p, "store", return_value="env-file"), \
                mock.patch.dict(os.environ, {"HOME": str(self.home), "GOAT_BUILDER_CONFIG": str(cfg)}), \
                contextlib.redirect_stdout(buf):
            self.p.init("zagros", str(self.out), force=True, if_env_file=if_env_file)
        return buf.getvalue(), self.p.parse_dotenv(self.out.read_text())

    def test_the_operators_values_are_written_and_listed(self):
        # A value init does not have is a commented placeholder, never an empty
        # assignment: an empty line would replace the operator's exported value.
        out, values = self.init()
        self.assertNotIn("OWNER_EMAIL", values)
        self.assertNotIn("PLATFORM_ADMIN_SSH_PUBKEYS", values)
        text = self.out.read_text()
        self.assertIn("# OWNER_EMAIL=\n", text)
        self.assertIn("# PLATFORM_ADMIN_SSH_PUBKEYS=\n", text)
        self.assertIn("OPERATOR  OWNER_EMAIL", out)
        self.assertIn("OPERATOR  PLATFORM_ADMIN_SSH_PUBKEYS", out)
        self.assertIn("2 need your value", out)
        self.assertTrue(values["ZAGROS_PG_PASS"])

    def test_the_operators_own_public_key_fills_the_admin_keys(self):
        # Built at run time: a key-shaped literal trips the identity-spillage gate.
        key = " ".join(["ssh-ed25519", "AAAA" + "x" * 64, "admin@example.org"])
        (self.home / ".ssh/id_ed25519.pub").write_text(key + "\n")
        out, values = self.init()
        self.assertEqual(values["PLATFORM_ADMIN_SSH_PUBKEYS"], key)
        self.assertIn("1 need your value", out)
        self.assertNotIn(key, out, "the key is written, not printed")

    def test_a_pub_file_that_is_not_a_public_key_is_not_written(self):
        # A private key pasted into the .pub, or any other text: nothing is written.
        body = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n"
        (self.home / ".ssh/id_ed25519.pub").write_text(body)
        out, values = self.init()
        self.assertNotIn("PLATFORM_ADMIN_SSH_PUBKEYS", values)
        self.assertNotIn("b3BlbnNzaC1rZXktdjEAAAAA", self.out.read_text())
        self.assertIn("id_ed25519.pub", out)
        self.assertIn("not an SSH public key", out)

    def test_with_several_public_keys_none_is_chosen(self):
        for kind, typ in (("id_ed25519", "ssh-ed25519"), ("id_rsa", "ssh-rsa")):
            (self.home / f".ssh/{kind}.pub").write_text(" ".join([typ, "AAAA" + "x" * 64, "admin@example.org"]) + "\n")
        out, values = self.init()
        self.assertNotIn("PLATFORM_ADMIN_SSH_PUBKEYS", values)
        self.assertIn("id_ed25519.pub", out)
        self.assertIn("id_rsa.pub", out)
        self.assertIn("2 need your value", out)

    def test_a_value_the_operator_set_is_kept(self):
        self.out.write_text("OWNER_EMAIL=admin@example.org\n")
        _, values = self.init()
        self.assertEqual(values["OWNER_EMAIL"], "admin@example.org")
        _, again = self.init()
        self.assertEqual(again, values)


    def test_a_declared_deploy_owner_writes_no_owner_line(self):
        # A grown goatnet declares its owner (deploy.owner); standup reads it there.
        out, values = self.init(config='deploy:\n  owner: "admin@example.org"\n')
        self.assertNotIn("OWNER_EMAIL", self.out.read_text())
        self.assertNotIn("OPERATOR  OWNER_EMAIL", out)
        self.assertIn("1 need your value", out)

    def test_a_goatlites_phase_1_adds_neither(self):
        # A goatlite supplies both: lite.admin is its owner, and the render stores the key.
        out, values = self.init(if_env_file=True)
        self.assertNotIn("OWNER_EMAIL", values)
        self.assertNotIn("PLATFORM_ADMIN_SSH_PUBKEYS", values)
        self.assertNotIn("OPERATOR", out)


class ExecKeepsTheOperatorsValues(unittest.TestCase):
    """posture.py exec: an empty value in the file never replaces a value the
    environment sets. Files written by goatbuilder 0.14.0 carry `OWNER_EMAIL=`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env_file = Path(self.tmp.name) / "s.env"
        self.cfg = Path(self.tmp.name) / "goatbuilder.yaml"
        self.cfg.write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    def run_exec(self, body, **env):
        self.env_file.write_text(body)
        base = {k: v for k, v in os.environ.items()
                if k not in ("OWNER_EMAIL", "PLATFORM_ADMIN_SSH_PUBKEYS") and not k.startswith("GOAT_SECRET")}
        base.update(GOAT_SECRET_STORE="env-file", GOAT_SECRET_ENV_FILE=str(self.env_file),
                    GOAT_BUILDER_CONFIG=str(self.cfg), **env)
        r = subprocess.run(["python3", str(ROOT / "ops/secrets/posture.py"), "exec", "--", "python3", "-c",
                            "import os; print(os.environ.get('OWNER_EMAIL', '')); "
                            "print(os.environ.get('PLATFORM_ADMIN_SSH_PUBKEYS', ''))"],
                           env=base, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_an_exported_value_survives_a_file_from_0_14_0(self):
        got = self.run_exec("OWNER_EMAIL=\nPLATFORM_ADMIN_SSH_PUBKEYS=\n",
                            OWNER_EMAIL="admin@example.org", PLATFORM_ADMIN_SSH_PUBKEYS="ssh-ed25519 AAAA admin")
        self.assertEqual(got, ["admin@example.org", "ssh-ed25519 AAAA admin"])

    def test_an_exported_value_survives_a_file_init_writes_now(self):
        got = self.run_exec("# OPERATOR: x\n# OWNER_EMAIL=\n", OWNER_EMAIL="admin@example.org")
        self.assertEqual(got[0], "admin@example.org")

    def test_a_value_in_the_file_still_reaches_the_run(self):
        got = self.run_exec("OWNER_EMAIL=owner@example.org\n", OWNER_EMAIL="")
        self.assertEqual(got[0], "owner@example.org")

    def test_set_in_neither_place_the_run_still_has_none(self):
        # Phase 1 (standup-required-inputs.py) then refuses the run with GB-060.
        self.assertEqual(self.run_exec("OWNER_EMAIL=\nPLATFORM_ADMIN_SSH_PUBKEYS=\n"), ["", ""])


class Gb071Fix(unittest.TestCase):
    def setUp(self):
        self.gl = load("goat_leaf_under_test", "ops/ansible/filter_plugins/goat_leaf.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / "ops/enrollment/manifests").mkdir(parents=True)
        (self.repo / "ops/enrollment/manifests/zagros-certs.yaml").write_text(
            "ca:\n  ca_id: dev-zagros-ca\n  root_cert: ops/enrollment/ca/zagros/root-cert.pem\n"
            "  root_key: ~/.goat/zagros-root.key.age\n")

    def tearDown(self):
        self.tmp.cleanup()

    def mint(self):
        with mock.patch.object(self.gl, "OPS", self.repo / "ops"), mock.patch.object(self.gl, "REPO", self.repo):
            return self.gl.goat_leaf_mint("zagros/router-cert.pem")

    def test_with_no_ca_the_fix_mints_the_ca_first(self):
        self.assertEqual(self.mint(), "ops/scripts/mint-site-certs.sh zagros --only router --mint-ca-if-missing")

    def test_with_a_ca_the_fix_is_unchanged(self):
        cert = self.repo / "ops/enrollment/ca/zagros/root-cert.pem"
        cert.parent.mkdir(parents=True)
        cert.write_text("-----BEGIN CERTIFICATE-----\n")
        self.assertEqual(self.mint(), "ops/scripts/mint-site-certs.sh zagros --only router")


class Tutorial(unittest.TestCase):
    def test_tutorial_1_creates_the_goatnets_ca(self):
        text = (ROOT / "docs/tutorials/01-new-goatnet.md").read_text()
        self.assertIn("--mint-ca-only", text)


if __name__ == "__main__":
    unittest.main()
