"""luks-unlock starts each service that requires a LUKS volume's mount
(`systemd_requires`) once the volume is mounted. A reboot leaves a volume with no
boot-time unlock (passphrase) locked, so Docker and containerd fail their
RequiresMountsFor dependency at boot. When the LUKS play runs again after the
baseline's reboot, it reopens and mounts the volume, and must then start them, so
the phase ends with them active.

Each service is judged by its LoadState (`systemctl show -p LoadState`):
- loaded and not active: started (a change); a start that fails fails the run.
- loaded and active: left alone (no change).
- not-found, which is what a unit with only the role's RequiresMountsFor
  drop-in and no unit file reports (the LUKS run before the baseline installs
  Docker): skipped, saying so (no change).

The stand-in answers as systemd 255 (Ubuntu 24.04) and 257 (Debian 13) were
measured to answer in a VM: with /etc/systemd/system/docker.service.d/x.conf
holding only `[Unit] RequiresMountsFor=/mnt` and no docker installed, after a
daemon-reload, `systemctl show -p LoadState --value docker.service` prints
not-found (FragmentPath and DropInPaths empty), the same as a name with no
files; a unit linked to /dev/null prints masked; an installed unit, loaded.
- masked, or any other state: refused, naming the unit and its state; it is
  not started.

The test runs the role's tasks/start-mount-consumers.yml on localhost only
(connection local, no privilege) with systemctl as a stand-in on PATH that
answers LoadState, is-active and start, and logs every call. It also checks that main.yml runs those tasks after it
mounts each volume, with systemd's units reloaded first.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
TASKS = HERE.parent / "tasks"
START = TASKS / "start-mount-consumers.yml"


LOAD = {"active": "loaded", "inactive": "loaded", "fails": "loaded", "absent": "not-found", "masked": "masked"}


def run(units):
    """units: {unit: 'active' | 'inactive' | 'fails' | 'absent' | 'masked'}, all
    required by one volume mounted at a temporary directory. 'fails' is loaded,
    not active, and its start fails. Returns (rc, output, calls)."""
    with tempfile.TemporaryDirectory() as tmp:
        mp = Path(tmp) / "docker-data"
        mp.mkdir()
        vols = [{"name": "docker-data", "mount_point": str(mp), "systemd_requires": list(units)}]
        b = Path(tmp) / "bin"
        b.mkdir()
        log = Path(tmp) / "calls.log"
        cases = "".join(f'  *" {u}") state={s}; load={LOAD[s]};;\n' for u, s in units.items())
        # Only what the tasks may ask: LoadState, is-active, start. Anything
        # else fails, so the tasks cannot lean on another subcommand's answer.
        (b / "systemctl").write_text(
            '#!/bin/bash\necho "systemctl $*" >> "$STUB_LOG"\n'
            f'case " $*" in\n{cases}esac\n'
            'case "$*" in\n'
            '  "show -p LoadState --value "*) echo "$load";;\n'
            '  "is-active -q "*) [ "$state" = active ];;\n'
            '  "start "*) [ "$state" != fails ];;\n'
            '  *) echo "unexpected: systemctl $*" >&2; exit 64;;\n'
            'esac\n')
        (b / "systemctl").chmod(0o755)
        play = [{"hosts": "localhost", "gather_facts": False, "vars": {"luks_volumes": vols},
                 "tasks": yaml.safe_load(START.read_text())}]
        (Path(tmp) / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        env = dict(os.environ, PATH=f"{b}:{os.environ['PATH']}", STUB_LOG=str(log), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="False")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local",
                            "-e", json.dumps({"ansible_python_interpreter": sys.executable}),
                            f"{tmp}/play.yml"], env=env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr, log.read_text() if log.exists() else ""


def recap_changed(out):
    line = [ln for ln in out.splitlines() if ln.startswith("localhost") and "changed=" in ln][-1]
    return int(line.split("changed=")[1].split()[0])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class StartsMountConsumers(unittest.TestCase):
    def test_main_starts_them_after_mounting_with_units_reloaded(self):
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        names = [t.get("name", "") for t in main]
        mount = next(i for i, n in enumerate(names) if n.startswith("Mount each LUKS volume now"))
        start = next(i for i, t in enumerate(main) if t.get("ansible.builtin.include_tasks") == "start-mount-consumers.yml")
        self.assertGreater(start, mount)
        between = main[mount + 1:start]
        self.assertTrue(any(t.get("ansible.builtin.meta") == "flush_handlers" for t in between),
                        "the RequiresMountsFor drop-ins are loaded (reload systemd) before a service starts")
        # flush_handlers also fires the handlers of any role before this one in
        # its play: the caller says luks-unlock stays first.
        play = yaml.safe_load((HERE.parents[2] / "mgmt-host-luks.yml").read_text())
        roles = [[r["role"] if isinstance(r, dict) else r for r in p.get("roles", [])] for p in play if p.get("roles")]
        self.assertTrue(roles and all(r[0] == "luks-unlock" for r in roles if "luks-unlock" in r), roles)
        self.assertIn("stays first", (HERE.parents[2] / "mgmt-host-luks.yml").read_text())

    def test_an_inactive_installed_service_is_started(self):
        rc, out, calls = run({"docker.service": "inactive", "containerd.service": "inactive"})
        self.assertEqual(rc, 0, out)
        self.assertIn("systemctl start docker.service", calls)
        self.assertIn("systemctl start containerd.service", calls)
        # The recap counts a changed task once, whatever its loop started.
        self.assertEqual(recap_changed(out), 1, out)

    def test_an_active_service_is_left_alone(self):
        rc, out, calls = run({"docker.service": "active"})
        self.assertEqual(rc, 0, out)
        self.assertIn("systemctl is-active -q docker.service", calls)
        self.assertNotIn("systemctl start", calls)
        self.assertEqual(recap_changed(out), 0, out)

    def test_a_masked_service_is_refused_and_not_started(self):
        rc, out, calls = run({"docker.service": "masked"})
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("systemctl start", calls)
        self.assertIn("docker.service", out)
        self.assertIn("masked", out)

    def test_a_start_that_fails_fails_the_run(self):
        rc, out, calls = run({"docker.service": "fails"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("systemctl start docker.service", calls)

    def test_a_service_not_installed_yet_is_skipped_saying_so(self):
        rc, out, calls = run({"docker.service": "absent"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("systemctl start", calls)
        self.assertIn("docker.service is not installed", out)
        self.assertIn("systemctl show -p LoadState --value docker.service", calls)
        self.assertEqual(recap_changed(out), 0, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
