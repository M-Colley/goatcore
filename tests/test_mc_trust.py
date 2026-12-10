#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The scheduled mc clients (the audit FIFO evictor and the pub/sub state
snapshot mirror) follow minio_tls_enabled: an HTTPS endpoint when it is on, and
then every mc run sets MC_CONFIG_DIR (a dedicated directory), SSL_CERT_FILE (the
site CA) and SSL_CERT_DIR (an empty directory), so the site CA is its only
trust root. While TLS is off the evictor is unchanged (loopback HTTP, no CA),
and the mirror changes only where mc keeps its config.

The live check against a TLS server is tests/mc_trust_rig.sh.

Run: python3 tests/test_mc_trust.py
"""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
EVICT = ROLES / "audit-fifo-evict"
MIRROR = ROLES / "pubsub-state-repo"
LINT = ROOT / "ops/ci/check-mc-trust.py"
THREE = ("MC_CONFIG_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR")


def render(path: Path, **values) -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True,
                             autoescape=jinja2.select_autoescape(default_for_string=False))
    return env.from_string(path.read_text()).render(ansible_managed="test", **values)


def load_evict():
    spec = importlib.util.spec_from_file_location("evict", EVICT / "files/evict.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def evictor_argv(ca_path: str) -> list:
    mod = load_evict()
    seen = {}

    class Done(Exception):
        pass

    def popen(argv, **_):
        seen["argv"] = argv
        raise Done

    mc = mod.MC({"env_file": "/opt/e/evictor.env", "mc_image": "img@sha256:" + "0" * 64, "ca_path": ca_path})
    real = mod.subprocess.Popen
    mod.subprocess.Popen = popen
    try:
        mc.command("ls", "alias/bucket")
    except (Done, mod.Failure):
        pass  # the argv is captured before the command would run; its outcome is not under test
    finally:
        mod.subprocess.Popen = real
    return seen["argv"]


def env_flags(argv: list) -> dict:
    out = {}
    for i, a in enumerate(argv):
        if a == "-e" and i + 1 < len(argv) and "=" in argv[i + 1]:
            k, v = argv[i + 1].split("=", 1)
            out[k] = v
    return out


class Evictor(unittest.TestCase):
    CA = "/etc/goat/storage-ca/ca.crt"

    def test_with_tls_every_run_sets_the_three_settings(self):
        flags = env_flags(evictor_argv(self.CA))
        for name in THREE:
            self.assertIn(name, flags, f"{name} missing with storage TLS")
        self.assertTrue(flags["SSL_CERT_FILE"].startswith(flags["MC_CONFIG_DIR"] + "/certs/CAs/"))
        self.assertNotEqual(flags["SSL_CERT_DIR"], "", "an empty value makes Go read /etc/ssl/certs")
        self.assertNotIn(flags["SSL_CERT_DIR"], ("/etc/ssl/certs", "/etc/pki/tls/certs"))

    def test_with_tls_config_dir_is_mc_config_dir(self):
        argv = evictor_argv(self.CA)
        flags = env_flags(argv)
        self.assertEqual(argv[argv.index("--config-dir") + 1], flags["MC_CONFIG_DIR"])

    def test_with_tls_config_and_empty_cert_dirs_are_fresh_tmpfs(self):
        argv = evictor_argv(self.CA)
        flags = env_flags(argv)
        tmpfs = [argv[i + 1].split(":")[0] for i, a in enumerate(argv) if a == "--tmpfs"]
        self.assertIn(flags["MC_CONFIG_DIR"], tmpfs)
        self.assertIn(flags["SSL_CERT_DIR"], tmpfs)

    def test_the_site_ca_is_mounted_read_only_at_ssl_cert_file(self):
        argv = evictor_argv(self.CA)
        flags = env_flags(argv)
        vols = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        self.assertIn(f"{self.CA}:{flags['SSL_CERT_FILE']}:ro", vols)

    def test_without_tls_no_ca_and_no_trust_settings(self):
        argv = evictor_argv("")
        self.assertFalse(any(v.endswith(":ro") and "/certs/CAs/" in v for v in argv))
        self.assertEqual({k for k in env_flags(argv) if k in THREE}, set())

    def test_settings_precede_the_image(self):
        argv = evictor_argv(self.CA)
        image = argv.index("img@sha256:" + "0" * 64)
        last_flag = max(i for i, a in enumerate(argv) if a in ("-e", "--tmpfs", "-v"))
        self.assertLess(last_flag, image)

    def test_env_file_keeps_the_endpoint_scheme(self):
        for ep, want in (("http://127.0.0.1:9000", "http://k:s@127.0.0.1:9000"),
                         ("https://minio.site.example:9000", "https://k:s@minio.site.example:9000")):
            text = render(EVICT / "templates/evictor.env.j2", audit_fifo_evict_alias="a",
                          audit_fifo_evict_endpoint=ep, audit_fifo_evict_access_key="k",
                          audit_fifo_evict_secret="s")
            self.assertIn("MC_HOST_a=" + want + "\n", text)

    def test_endpoint_follows_minio_tls_enabled(self):
        d = yaml.safe_load((EVICT / "defaults/main.yml").read_text())
        expr = d["audit_fifo_evict_endpoint"]
        env = jinja2.Environment(undefined=jinja2.ChainableUndefined,
                                 autoescape=jinja2.select_autoescape(default_for_string=False))
        env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "yes", "1")
        off = env.from_string(expr).render()
        on = env.from_string(expr).render(minio_tls_enabled=True, minio_s3_endpoint="https://minio.s.example:9000")
        self.assertEqual(off, "http://127.0.0.1:9000")
        self.assertEqual(on, "https://minio.s.example:9000")


class Mirror(unittest.TestCase):
    def script(self) -> str:
        values = {k: "v" for k in (
            "pubsub_state_portal_url pubsub_state_portal_api_key pubsub_state_forgejo_url "
            "pubsub_state_forgejo_token pubsub_state_forgejo_user pubsub_state_org pubsub_state_repo "
            "pubsub_state_workdir pubsub_state_minio_alias pubsub_state_minio_bucket "
            "pubsub_state_git_author_name pubsub_state_git_author_email pubsub_state_portal_container "
            "pubsub_state_portal_port pubsub_state_portal_network").split()}
        values["pubsub_state_mc_config_dir"] = "/etc/goat/pubsub-state-mirror/mc"
        values["pubsub_state_mc_no_system_certs_dir"] = "/etc/goat/pubsub-state-mirror/no-system-certs"
        return render(MIRROR / "templates/pubsub-state-mirror.sh.j2", **values)

    def test_script_calls_mc_only_through_the_site_wrapper(self):
        text = self.script()
        self.assertIn("mc_site()", text)
        calls = [l for l in text.splitlines() if " mc_site " in f" {l} " and "mc_site()" not in l]
        self.assertGreaterEqual(len(calls), 2)

    def test_the_wrapper_sets_the_three(self):
        line = next(l for l in self.script().splitlines() if "mc_site()" in l)
        for name in THREE:
            self.assertIn(name + "=", line)
        self.assertIn("SSL_CERT_DIR=/etc/goat/pubsub-state-mirror/no-system-certs", line)
        self.assertIn("/etc/goat/pubsub-state-mirror/mc/certs/CAs/site-root.crt", line)

    def test_the_unit_does_not_set_them_for_curl_and_git(self):
        unit = (MIRROR / "templates/pubsub-state-mirror.service.j2").read_text()
        for name in THREE:
            self.assertNotIn(name, unit)

    def test_deploy_play_uses_the_dedicated_dir(self):
        play = (ROOT / "ops/ansible/pubsub-state-mirror-deploy.yml").read_text()
        self.assertNotIn("/root/.mc", play)
        self.assertIn("pubsub_state_mc_config_dir", play)


class Lint(unittest.TestCase):
    def run_lint(self, *paths):
        return subprocess.run([sys.executable, str(LINT), *map(str, paths)], capture_output=True, text=True)

    def test_the_tree_passes(self):
        r = self.run_lint()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_bare_shell_mc_call_fails(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "x.sh")
            f.write_text('#!/bin/sh\nMC_CONFIG_DIR=/a SSL_CERT_FILE=/b mc ls x\n')
            r = self.run_lint(f)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("SSL_CERT_DIR", r.stdout + r.stderr)

    def test_a_complete_shell_mc_call_passes(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "x.sh")
            f.write_text('#!/bin/sh\n# mc ls in a comment\ncommand -v mc >/dev/null\n'
                         'MC_CONFIG_DIR=/a SSL_CERT_FILE=/b SSL_CERT_DIR=/c mc ls x\n')
            r = self.run_lint(f)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_an_ansible_mc_task_without_environment_fails(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "t.yml")
            f.write_text(yaml.safe_dump([{"name": "n", "ansible.builtin.command": {"cmd": "/usr/local/bin/mc ls a"},
                                          "environment": {"MC_CONFIG_DIR": "/a"}}]))
            r = self.run_lint(f)
            self.assertEqual(r.returncode, 1, r.stdout)

    def test_an_ansible_mc_task_with_the_three_passes(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "t.yml")
            f.write_text(yaml.safe_dump([{"name": "n", "block": [{"ansible.builtin.command": {"cmd": "mc mb a/b"},
                                          "environment": {k: "/x" for k in THREE}}]}]))
            r = self.run_lint(f)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_docker_entrypoint_mc_without_the_three_fails(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "e.py")
            f.write_text('argv = ["docker", "run", "--entrypoint", "mc", image]\n')
            r = self.run_lint(f)
            self.assertEqual(r.returncode, 1, r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
