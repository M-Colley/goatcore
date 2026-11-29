#!/usr/bin/env python3
"""The portal's audit reader counts as provisioned only where the site runs MinIO.

newsite-secrets.sh mints <SITE>_PORTAL_AUDIT_S3_SECRET_KEY for every site. The
storage-TLS gate and portal.env.j2 used to treat that secret alone as "the audit
reader is provisioned", so a site without MinIO (a goatlite, or one declaring
minio_enabled: false) met the gate for a reader it never uses (issue #1555).
Both now also need minio_enabled (the minio role's default, true).

The gate's expression and the template's reader block are taken from the role
files and evaluated with ansible-playbook, so the test reads what runs."""
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

class _Loader(yaml.SafeLoader):
    """SafeLoader that reads ansible's !unsafe tag as the plain string it wraps."""


_Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-zenoh-portal"
GATE = yaml.load((ROLE / "tasks/storage-tls-gate.yml").read_text(), Loader=_Loader)
ENV_TEMPLATE = (ROLE / "templates/portal.env.j2").read_text()
SECRET_ENV = "TSITE_PORTAL_AUDIT_S3_SECRET_KEY"


def gate_reader_expr():
    task = next(t for t in GATE if "needs the storage TLS variables" in t.get("name", ""))
    return task["vars"]["_reader_provisioned"].strip()


def env_reader_block():
    start = ENV_TEMPLATE.index("{% set _s3_secret")
    end = ENV_TEMPLATE.index("{% endif %}", start) + len("{% endif %}")
    return ENV_TEMPLATE[start:end]


def run_play(tasks, extra_vars, secret):
    play = [{"hosts": "localhost", "gather_facts": False, "connection": "local",
             "vars": extra_vars, "tasks": tasks}]
    env = dict(os.environ)
    env.pop(SECRET_ENV, None)
    if secret is not None:
        env[SECRET_ENV] = secret
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "play.yml"
        p.write_text(yaml.safe_dump(play, sort_keys=False))
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(p)],
                              capture_output=True, text=True, check=True, env=env, cwd=d).stdout


BASE_VARS = {
    "portal_audit_s3_secret_key_envvar": SECRET_ENV,
    "site_id": "tsite",
}


class GateReadsMinio(unittest.TestCase):
    def provisioned(self, minio, secret):
        v = dict(BASE_VARS, _secret_envvar=SECRET_ENV, _reader_provisioned=gate_reader_expr())
        if minio is not None:
            v["minio_enabled"] = minio
        out = run_play([{"ansible.builtin.debug": {"msg": "PROVISIONED={{ _reader_provisioned | bool }}"}}], v, secret)
        m = re.search(r"PROVISIONED=(True|False)", out)
        self.assertIsNotNone(m, out)
        return m.group(1) == "True"

    def test_minio_on_and_secret_set_is_provisioned(self):
        self.assertTrue(self.provisioned(True, "x" * 40))

    def test_minio_by_default_and_secret_set_is_provisioned(self):
        self.assertTrue(self.provisioned(None, "x" * 40))

    def test_no_minio_is_never_provisioned_even_with_the_secret(self):
        self.assertFalse(self.provisioned(False, "x" * 40))

    def test_no_secret_is_not_provisioned(self):
        self.assertFalse(self.provisioned(True, None))


class TemplateReadsMinio(unittest.TestCase):
    def render(self, minio, secret):
        v = dict(BASE_VARS, portal_audit_s3_endpoint="http://127.0.0.1:9000", portal_prometheus_url="",
                 portal_audit_s3_bucket="b", portal_audit_s3_region="r", portal_audit_s3_access_key="k",
                 portal_audit_subscriber_id="s", portal_audit_tail_interval="1s")
        if minio is not None:
            v["minio_enabled"] = minio
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "block.j2"
            src.write_text(env_reader_block())
            out = Path(d) / "out.env"
            run_play([{"ansible.builtin.template": {"src": str(src), "dest": str(out)}}], v, secret)
            return out.read_text()

    def test_reader_rendered_where_minio_runs(self):
        self.assertIn("PORTAL_AUDIT_S3_SECRET_KEY=", self.render(True, "y" * 40))

    def test_reader_not_rendered_without_minio(self):
        self.assertNotIn("PORTAL_AUDIT_S3_", self.render(False, "y" * 40))


if __name__ == "__main__":
    unittest.main()
