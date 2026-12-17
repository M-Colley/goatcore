"""oauth2-proxy-surface: a door refuses an upstream it could not reach.

roles/oauth2-proxy-surface/tasks/upstream-network.yml runs before the role
writes anything. Each case puts a stand-in `docker` on PATH that answers
`docker container inspect` as a host would, runs the task file in a play on
localhost (connection local; ansible_become=false, so the stand-in on PATH
answers in place of root's docker) and checks whether the play was refused.
Also checks that the role includes the file before its first write and that
the inspect runs as root.

Run: python3 ops/ansible/tests/door-upstream-network/test_door_upstream_network.py
Skipped, and saying so, when ansible-playbook is not on PATH;
GOAT_TEST_REQUIRE_ANSIBLE=1 turns a missing ansible-playbook into a failure.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[2] / "roles/oauth2-proxy-surface"


PERMISSION_DENIED = ("permission denied while trying to connect to the Docker daemon socket "
                     "at unix:///var/run/docker.sock")


def run(networks, upstream="goat-docs", door_network="mgmt", error=None):
    """networks: the Networks map `docker container inspect` prints, the string
    "null", or None for a name that is no container on this host (exit 1).
    error: any other message docker prints before exiting 1."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bindir = root / "bin"
        bindir.mkdir()
        if error is not None:
            body = f'echo "{error}" >&2; exit 1'
        elif networks is None:
            body = 'echo "Error: No such container: $3" >&2; exit 1'
        else:
            out = networks if isinstance(networks, str) else json.dumps(networks)
            body = f"echo '{out}'"
        fake = bindir / "docker"
        fake.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            [ "$1 $2" = "container inspect" ] || {{ echo "unexpected: $*" >&2; exit 2; }}
            {body}
            """))
        fake.chmod(0o755)
        shutil.copy(ROLE / "tasks/upstream-network.yml", root / "upstream-network.yml")
        play = root / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"oauth2_proxy_surface_name": "docs", "oauth2_proxy_surface_upstream_host": upstream,
                     "oauth2_proxy_surface_traefik_network": door_network},
            "tasks": [{"ansible.builtin.include_tasks": "upstream-network.yml"},
                      {"ansible.builtin.debug": {"msg": "PAST THE CHECK"}}],
        }]))
        env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "ansible_become=false", str(play)],
                           capture_output=True, text=True, env=env, cwd=root)
    out = p.stdout + p.stderr
    return p.returncode, "PAST THE CHECK" in out, out


class DoorUpstreamNetwork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                raise AssertionError("ansible-playbook not found")
            raise unittest.SkipTest("ansible-playbook is not on PATH")

    def test_upstream_on_the_doors_network_passes(self):
        rc, past, out = run({"mgmt": {}, "fd-goat-docs": {}})
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)

    def test_upstream_on_networks_of_its_own_is_refused(self):
        rc, past, out = run({"fd-goat-docs": {}})
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)
        self.assertIn("names the upstream goat-docs", out)
        self.assertIn("it is on: fd-goat-docs", out)

    def test_a_name_that_is_no_container_here_is_not_checked(self):
        rc, past, out = run(None, upstream="100.127.0.10")
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)

    def test_a_container_on_no_network_is_refused(self):
        rc, past, out = run({})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("it is on: no network", out)

    def test_null_networks_are_refused(self):
        rc, past, out = run("null")
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)

    def test_no_such_object_is_not_checked(self):
        rc, past, out = run(None, error="Error: No such object: 100.127.0.10")
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)

    def test_a_docker_error_refuses_the_door(self):
        rc, past, out = run({"mgmt": {}}, error=PERMISSION_DENIED)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)
        self.assertIn("could not read the networks of its upstream goat-docs", out)
        self.assertIn("permission denied", out)

    def test_another_door_network_is_honoured(self):
        rc, past, out = run({"fd-goat-docs": {}}, door_network="fd-goat-docs")
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)


class DoorChecksBeforeItWrites(unittest.TestCase):
    def test_the_inspect_runs_as_root(self):
        tasks = yaml.safe_load((ROLE / "tasks/upstream-network.yml").read_text())
        inspect = next(t for t in tasks if "inspect" in t.get("ansible.builtin.command", {}).get("argv", []))
        self.assertIs(inspect.get("become"), True, inspect)

    def test_the_role_includes_the_check_before_its_first_write(self):
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        names = [t.get("name", "") for t in tasks]
        check = next(i for i, t in enumerate(tasks) if t.get("ansible.builtin.include_tasks") == "upstream-network.yml")
        first_write = min(i for i, n in enumerate(names)
                          if n in ("oauth2-proxy-surface | compose directory",
                                   "oauth2-proxy-surface | provision the Hydra OAuth2 client"))
        self.assertLess(check, first_write, names)
        for i, t in enumerate(tasks[:check]):
            mods = [k for k in t if k.startswith("ansible.builtin.")]
            self.assertTrue(all(m in ("ansible.builtin.assert", "ansible.builtin.set_fact") for m in mods),
                            f"task {i} {names[i]!r} runs before the check and is not a read: {mods}")


if __name__ == "__main__":
    unittest.main()
