"""vendor-bridge-deploy.yml refuses before it installs anything.

A vendor bridge's play (gate J19; ADR 1255) unpacks a release archive as root and runs
the archive's install.sh, from a file the release-file role put in place. The holds
before that run here for real on localhost, with become off, against the test's own
directories (nothing outside them is written, nothing is installed):

  - a goatnet that supplies no configuration for the bridge, one missing a field, keys
    that are not plain key expressions, or an env that could add a line or a variable
    to the service's environment file or set a dynamic-loader (LD_) variable, is
    refused at its first tasks with GB-469, and the release-file role never runs;
  - a file that `current` names is unpacked only when it is a verified archive of this
    bridge, in the directory named for its own SHA-256, and neither it nor a directory
    above it can be changed by anyone but its owner.

Run: python3 -m pytest tests/test_vendor_bridge_play.py
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/vendor-bridge-deploy.yml"
GROUP = "zagros_hosts"
PIN = "example-org/example-bridges@picogrid-ecn-v0.1.0@sha256:" + "a" * 64
BRIDGE = {"gateway": {"destinations": [{"name": "example", "url": "https://vendor.example.org"}], "mappings": "/opt/vendor-bridges/picogrid-ecn/current/share/mappings"},
          "fabric": "{mode: 'client', connect: {endpoints: ['tcp/192.0.2.10:7447']}}",
          "keys": ["tracks/**", "zagros/site-a/tracks/*"]}
GOOD = "vendor-bridges-picogrid-ecn_0.1.0_linux_amd64.tar.gz"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class BridgePlay(unittest.TestCase):

    def run_play(self, group_vars, file_name=None, mode="0644"):
        """Run the play on localhost in GROUP. With `file_name`, a stand-in
        package of that name is handed to the role as the verified file."""
        require_ansible_playbook(self)
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        inv = d / "inventory"
        (inv / "group_vars" / GROUP).mkdir(parents=True)
        (inv / "hosts.ini").write_text(f"[{GROUP}]\nlocalhost ansible_connection=local\n")
        (inv / "group_vars" / GROUP / "vars.yml").write_text(yaml.safe_dump(group_vars))
        extra = {
            "target": GROUP, "ansible_become": False,
            "ansible_python_interpreter": "{{ ansible_playbook_python }}",
            "release_file_component": "vendor-bridge-picogrid-ecn",
            "release_file_root": str(d / "root"),
            "release_file_owner": subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
            "release_file_group": subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip(),
            "rollback_ledger_dir": str(d / "ledger"),
            "rollback_assembled_marker": str(d / "no-marker"),
            "release_file_mode": mode,
        }
        extra["rollback_ledger_owner"], extra["rollback_ledger_group"] = extra["release_file_owner"], extra["release_file_group"]
        if file_name:
            src = d / "src" / file_name
            src.parent.mkdir()
            src.write_bytes(b"not a package\n")
            sha = hashlib.sha256(src.read_bytes()).hexdigest()
            extra["release_file_ref"] = PIN
            extra["release_file_files"] = {a: {"src": str(src), "name": file_name, "sha256": sha} for a in ("amd64", "arm64")}
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_BECOME="False", ANSIBLE_RETRY_FILES_ENABLED="False", ANSIBLE_CACHE_PLUGIN="memory")
        env.pop("ANSIBLE_CONFIG", None)
        r = subprocess.run(["ansible-playbook", "-i", str(inv / "hosts.ini"), str(PLAY), "-e", json.dumps(extra)],
                           cwd=d, env=env, capture_output=True, text=True, timeout=300)
        return r, d

    def test_no_configuration_is_refused_before_anything_is_installed(self):
        for gv in ({}, {"vendor_bridges": {}}, {"vendor_bridges": "x"}, {"vendor_bridges": {"other": BRIDGE}},
                   {"vendor_bridges": {"picogrid-ecn": {k: v for k, v in BRIDGE.items() if k != "fabric"}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "gateway": {}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "keys": []}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "keys": "tracks/**"}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "keys": ["tracks/** --config /tmp/x"]}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"lower": "x"}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"VENDOR_BRIDGES_KEYS": "--key a"}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"LD_PRELOAD": "/tmp/x.so"}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"LD_LIBRARY_PATH": "/tmp"}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"TOKEN": "a\nExecStartPre=/bin/true"}}}},
                   {"vendor_bridges": {"picogrid-ecn": {**BRIDGE, "env": {"TOKEN": 'a" B="c'}}}}):
            with self.subTest(gv):
                r, d = self.run_play(gv, file_name=GOOD)
                self.assertEqual(r.returncode, 2, r.stdout[-3000:])
                self.assertIn("GB-469 the vendor bridge picogrid-ecn's configuration is not supplied", r.stdout)
                self.assertNotIn("release-file |", r.stdout, "the role ran before the refusal")
                self.assertFalse((d / "root").exists() or (d / "ledger").exists())

    def test_an_archive_of_another_name_or_bridge_is_not_unpacked(self):
        for name in ["tool.tar.gz", "vendor-bridges-other_0.1.0_linux_amd64.tar.gz"]:
            with self.subTest(name):
                r, d = self.run_play({"vendor_bridges": {"picogrid-ecn": BRIDGE}}, file_name=name)
                self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
                self.assertIn("is not a verified archive of the vendor bridge picogrid-ecn", r.stdout, r.stdout[-3000:])
                self.assertNotIn("vendor bridge | 2 the archive and where it is unpacked", r.stdout.split("is not a verified")[1])
                self.assertTrue((d / "root" / "vendor-bridge-picogrid-ecn" / "current").is_symlink())

    def test_the_verified_archive_passes_the_hold_and_goes_on_to_be_unpacked(self):
        r, d = self.run_play({"vendor_bridges": {"picogrid-ecn": BRIDGE}}, file_name=GOOD)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("is not a verified archive", r.stdout, r.stdout[-3000:])
        self.assertIn("TASK [vendor bridge | 2 the archive and where it is unpacked] ", r.stdout)

    def test_an_archive_someone_else_can_change_is_not_unpacked(self):
        r, d = self.run_play({"vendor_bridges": {"picogrid-ecn": BRIDGE}}, file_name=GOOD, mode="0664")
        self.assertIn("or someone other than", r.stdout, r.stdout[-3000:])
        self.assertNotIn("vendor bridge | 2 the archive and where it is unpacked", r.stdout.split("or someone other than")[1])


class EnvFile(unittest.TestCase):
    """The service's environment file, rendered from the task's own template."""

    def test_keys_become_one_variable_and_env_one_line_each(self):
        from jinja2 import Environment, select_autoescape
        tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
        t = next(t for t in tasks if t.get("name") == "vendor bridge | 4 its configuration")
        tpl = next(i for i in t["loop"] if i["file"].endswith(".env"))["content"]
        # An environment file, not markup: escaping only what is HTML or XML by name, as
        # Ansible renders it (a quote stays a quote).
        env = Environment(trim_blocks=True, keep_trailing_newline=True,
                          autoescape=select_autoescape(enabled_extensions=("html", "htm", "xml"), default_for_string=False))
        got = env.from_string(tpl).render(
            vendor_bridges={"picogrid-ecn": {**BRIDGE, "env": {"SDK_TOKEN": "s3"}}}, _vb_bridge="picogrid-ecn")
        self.assertEqual(got, 'VENDOR_BRIDGES_KEYS="--key tracks/** --key zagros/site-a/tracks/*"\nSDK_TOKEN="s3"\n')


class UnpackProgram(unittest.TestCase):
    """files/xf-pipe-unpack.py requires the program it is told to, under the archive's top."""

    def test_the_program_named_must_be_there(self):
        import io
        import tarfile
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        a = d / "a.tar.gz"
        with tarfile.open(a, "w:gz") as t:
            for name in ["b-1/BRIDGE", "b-1/install.sh"]:
                i = tarfile.TarInfo(name)
                i.size, i.mode = 1, 0o755
                t.addfile(i, io.BytesIO(b"x"))
        import grp
        group = grp.getgrgid(os.getgid()).gr_name
        r = subprocess.run([sys.executable, "-I", str(ROOT / "ops/ansible/files/xf-pipe-unpack.py"), str(a), "b-1",
                            str(d / "u" / "sha"), group, "bin/open-entity-gateway"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no program bin/open-entity-gateway in b-1", r.stderr)


if __name__ == "__main__":
    unittest.main()
