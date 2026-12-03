"""The Billie node's two deploy plays (gate J17): they call open-billie's own
commands and reimplement none. Each command line is rendered by ansible from the
play's own task with the variables a machine declares, so what is checked is
what the play would run. All values are synthetic."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "ops/ansible/billie-platform-deploy.yml"
KID = ROOT / "ops/ansible/billie-kid-deploy.yml"
SENSOR = {"kid": "weather-station-bite", "listener": "wx-udp", "transport": "udp", "port": 40100,
          "bind_address": "192.0.2.20", "source_cidr": "192.0.2.0/24", "interface": "eth1", "address": "192.0.2.20/24"}


def play(path):
    return yaml.safe_load(path.read_text())[0]


def task(path, name, where="tasks"):
    p = play(path)
    for t in p.get("pre_tasks", []) + p.get("tasks", []):
        if t.get("name") == name:
            return t
        for b in t.get("block", []):
            if b.get("name") == name:
                return b
    raise KeyError(name)


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class Rendered(unittest.TestCase):
    def render(self, path, name, extra):
        """The argv of one command task, rendered by ansible with the play's
        own vars and the given ones."""
        argv = task(path, name)["ansible.builtin.command"]["argv"]
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "argv.json"
            vars_ = dict(play(path).get("vars", {}), **extra, _argv=argv)
            pb = [{"hosts": "all", "gather_facts": False, "become": False, "vars": vars_,
                   "tasks": [{"ansible.builtin.copy": {"dest": str(out), "content": "{{ _argv | to_json }}"}}]}]
            (pathlib.Path(d) / "p.yml").write_text(yaml.safe_dump(pb, sort_keys=False))
            r = subprocess.run(["ansible-playbook", "-i", "b-1,", "-c", "local", str(pathlib.Path(d) / "p.yml"),
                                "-e", "ansible_python_interpreter={{ ansible_playbook_python }}"],
                               capture_output=True, text=True, cwd=d, env=dict(os.environ, ANSIBLE_NOCOLOR="1"), timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return json.loads(out.read_text())

    def condition(self, path, name, extra):
        """A task's `when`, evaluated by ansible with the given vars."""
        when = task(path, name)["when"]
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "when.json"
            pb = [{"hosts": "all", "gather_facts": False, "become": False, "vars": dict(extra),
                   "tasks": [{"ansible.builtin.copy": {"dest": str(out), "content": "{{ (%s) | bool | to_json }}" % when}}]}]
            (pathlib.Path(d) / "p.yml").write_text(yaml.safe_dump(pb, sort_keys=False))
            r = subprocess.run(["ansible-playbook", "-i", "b-1,", "-c", "local", str(pathlib.Path(d) / "p.yml"),
                                "-e", "ansible_python_interpreter={{ ansible_playbook_python }}"],
                               capture_output=True, text=True, cwd=d, env=dict(os.environ, ANSIBLE_NOCOLOR="1"), timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return json.loads(out.read_text())

    def test_the_package_is_installed_only_when_its_version_is_not(self):
        """A reinstall runs the package's postinst, which restarts the translator,
        and every kid is PartOf it: a second phase 13 must leave running kids alone."""
        name = "billie-platform | install exactly the verified package and what it depends on"
        fields = {"stdout_lines": ["Package: billie-platform", "Version: 0.3.0-5d88a39"]}
        def installed(stdout):
            return self.condition(PLATFORM, name, {"_bp_fields": fields, "_bp_before": {"stdout": stdout, "rc": 0}})
        self.assertFalse(installed("install ok installed 0.3.0-5d88a39"))
        self.assertTrue(installed("install ok installed 0.2.0-1"))
        self.assertTrue(installed("deinstall ok config-files 0.3.0-5d88a39"))
        self.assertTrue(self.condition(PLATFORM, name, {"_bp_fields": fields, "_bp_before": {"stdout": "", "rc": 1}}))

    def kid_vars(self, sensor):
        return {"release_file_component": "billie-kid-weather-station-bite", "billie_sensors": [sensor],
                "_bk_s": sensor, "_bk_parts": ["weather-station-bite", "0.1.0"]}

    def test_the_declared_listener_is_what_billie_kid_configure_is_given(self):
        argv = self.render(KID, "billie-kid | configure the declared listener", self.kid_vars(SENSOR))
        self.assertEqual(argv, ["/usr/local/bin/billie", "kid", "configure", "weather-station-bite", "--transport", "udp",
                                "--bind-address", "192.0.2.20", "--port", "40100", "--source-cidr", "192.0.2.0/24",
                                "--version", "0.1.0", "--listener", "wx-udp"])
        without = {k: v for k, v in SENSOR.items() if k != "listener"}
        argv = self.render(KID, "billie-kid | configure the declared listener", self.kid_vars(without))
        self.assertNotIn("--listener", argv)

    def test_the_bundle_is_installed_with_the_checksum_written_from_it(self):
        argv = self.render(KID, "billie-kid | install the bundle", {**self.kid_vars(SENSOR), "_bk_bundle": {"stdout": "/opt/goat/releases/b/x.tar.gz"}})
        self.assertEqual(argv, ["/usr/local/bin/billie", "kid", "install", "/opt/goat/releases/b/x.tar.gz", "--checksum", "/opt/goat/releases/b/x.tar.gz.sha256"])

    def test_the_sensor_link_is_addressed_by_billie_network(self):
        argv = self.render(KID, "billie-kid | the sensor link's address", self.kid_vars(SENSOR))
        self.assertEqual(argv, ["/usr/local/bin/billie", "network", "configure", "--interface", "eth1", "--address", "192.0.2.20/24", "--yes"])

    def test_a_node_with_no_identity_is_named_for_the_machine(self):
        argv = self.render(PLATFORM, "billie-platform | an identity for a node that has none", {})
        self.assertEqual(argv, ["/usr/local/bin/billie", "init", "b-1", "--supply", "connected"])

    def test_only_the_kid_a_sensor_names_is_selected(self):
        p = play(KID)
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "sel.json"
            other = dict(SENSOR, kid="radar-x")
            for sensors, want in (([SENSOR, other], 1), ([other], 0), ([], 0), (None, 0)):
                pb = [{"hosts": "localhost", "gather_facts": False, "vars": dict(p["vars"], release_file_component="billie-kid-weather-station-bite", billie_sensors=sensors),
                       "tasks": [{"ansible.builtin.copy": {"dest": str(out), "content": "{{ _bk_sensors | to_json }}"}}]}]
                (pathlib.Path(d) / "p.yml").write_text(yaml.safe_dump(pb, sort_keys=False))
                r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(pathlib.Path(d) / "p.yml"),
                                    "-e", "ansible_python_interpreter={{ ansible_playbook_python }}"],
                                   capture_output=True, text=True, cwd=d, env=dict(os.environ, ANSIBLE_NOCOLOR="1"), timeout=120)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(len(json.loads(out.read_text())), want, sensors)


class Structure(unittest.TestCase):
    def test_a_host_with_no_sensor_for_the_kid_is_left_before_any_change(self):
        pre = play(KID)["pre_tasks"]
        end = [i for i, t in enumerate(pre) if t.get("ansible.builtin.meta") == "end_host"]
        self.assertEqual(len(end), 1)
        self.assertEqual(pre[end[0]]["when"], "_bk_sensors | length == 0")
        # before the release-file role, which writes the ledger and the file
        self.assertIn("roles", play(KID))

    def test_neither_play_deactivates_an_undeclared_kid_or_enrols_the_node(self):
        # The billie subcommands each play runs, and no other.
        allowed = {PLATFORM: {"init", "apply", "verify"}, KID: {"network", "kid"}}
        kid_verbs = {"install", "configure", "activate", "deactivate", "status"}
        for path, want in allowed.items():
            p = play(path)
            seen = set()
            for t in p.get("pre_tasks", []) + [b for t in p.get("tasks", []) for b in t.get("block", [t])]:
                cmd = t.get("ansible.builtin.command")
                argv = cmd if isinstance(cmd, str) else (cmd or {}).get("argv")
                if not argv:
                    continue
                text = argv if isinstance(argv, str) else " ".join(map(str, argv))
                if "billie_cli" not in text:
                    continue
                words = [w.strip("'\"[],") for w in text.replace("{{", " ").replace("}}", " ").split()]
                verb = words[words.index("billie_cli") + 1]
                seen.add(verb)
                if verb == "kid":
                    self.assertIn(words[words.index("billie_cli") + 2], kid_verbs, text)
            self.assertEqual(seen, want, path.name)
        # the kid play stops only the declared kid, before its listener changes
        stop = task(KID, "billie-kid | stop it before its listener changes")
        self.assertEqual(stop["ansible.builtin.command"]["argv"][-1], "{{ _bk_kid }}")
        self.assertIn("not (_bk_same | bool)", stop["when"])

    def test_the_platform_refuses_any_ubuntu_but_24_04_before_installing(self):
        p = play(PLATFORM)
        first = p["pre_tasks"][0]
        self.assertIn("ansible_distribution_version == '24.04'", first["ansible.builtin.assert"]["that"])
        self.assertIn("nothing was installed", first["ansible.builtin.assert"]["fail_msg"])

    def test_each_kid_component_runs_the_kid_play(self):
        """A kid's release component is found by no play of its own name, so
        without its deploy_playbook goatbuilder runs release-file-deploy.yml,
        which puts the bundle in place and starts nothing."""
        components = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
        kids = {n: c for n, c in components.items() if n.startswith("billie-kid-")}
        self.assertTrue(kids)
        for name, c in kids.items():
            self.assertEqual(c.get("deploy_playbook"), KID.name, name)
        owed = yaml.safe_load((ROOT / "ops/goatbuilder/deploy-plays.yaml").read_text()).get("owed") or {}
        self.assertNotIn(KID.name, owed)


if __name__ == "__main__":
    unittest.main()
