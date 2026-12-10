"""netbird-client-pin holds the package only after its reinstall has finished.

The role reinstalls the pinned client in the background (async, poll 0), because
the package's restart of the daemon drops the mesh path the play arrives over.
It then checks that `netbird version` reports the pin and holds the package with
dpkg. The new binary is on disk as soon as dpkg has unpacked it, while apt-get is
still configuring the package and holding dpkg's lock, so the version check could
pass and the hold could run against a busy dpkg: a founder's standup stopped in
phase 2 on `dpkg --set-selections` (rc 32, broken pipe) with the package itself
installed. A reinstall that failed after unpacking was not seen at all.

Each case runs the role's task file on localhost with stand-ins first on PATH
for netbird, dpkg-query, apt-get, apt-cache, apt-mark, systemctl and dpkg. The
stand-in apt-get unpacks the new binary at once and holds a lock file for a few
seconds; the stand-in dpkg refuses --set-selections while that lock is held, as
the real dpkg does. Become is off; nothing outside the test's directory is
touched.

Checked:
  - a reinstall still running when the binary already reports the pin: the
    hold waits for it and lands;
  - a reinstall that fails after unpacking: the play fails, naming the job,
    and the package is not held;
  - a host already at the pin: no reinstall, the hold lands;
  - the reinstall may run for netbird_client_pin_install_seconds and the play
    waits that long: an install slower than the budget is ended ("Timeout
    exceeded") and fails the play, one inside it lands. The default budget is
    minutes, for a first install over a slow archive;
  - a host whose apt repository lacks the pin installs the release .deb only
    when its bytes match the digest the role declares for the version and
    architecture; other bytes, or a version with no declared digest, fail the
    play before the reinstall. The release is served from a local directory.

Run: python3 -m pytest tests/test_netbird_client_pin.py
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/netbird-client-pin/tasks/main.yml"
PIN = "0.75.1"

STUBS = {
    "netbird": """\
        [ "$1" = version ] && cat "$NB_STATE/binary"
        """,
    "dpkg-query": """\
        cat "$NB_STATE/dpkg"
        """,
    # The apt repository's candidate: the pin unless the case names another
    # (none: the host has no netbird apt source, and the role takes the release .deb).
    "apt-cache": """\
        v="$(cat "$NB_STATE/apt_candidate" 2>/dev/null || cat "$NB_STATE/candidate")"
        [ -n "$v" ] || exit 0
        case "$1" in
          madison) printf '   netbird | %s | https://pkgs.example.org/debian stable/main amd64 Packages\\n' "$v" ;;
          policy) printf 'netbird:\\n  Candidate: %s\\n  Version table:\\n     %s 500\\n' "$v" "$v" ;;
        esac
        exit 0
        """,
    "apt-mark": """\
        exit 0
        """,
    "systemctl": """\
        exit 0
        """,
    # update: nothing. install: the binary is unpacked at once; configuring the
    # package then holds dpkg's lock for NB_APT_SECONDS; NB_APT_RC is the result.
    "apt-get": """\
        echo "$*" >> "$NB_STATE/apt-args"
        case " $* " in *" install "*) ;; *) exit 0 ;; esac
        touch "$NB_STATE/lock"
        cat "$NB_STATE/candidate" > "$NB_STATE/binary"
        sleep "${NB_APT_SECONDS:-0}"
        if [ "${NB_APT_RC:-0}" = 0 ]; then cat "$NB_STATE/candidate" > "$NB_STATE/dpkg"; fi
        rm -f "$NB_STATE/lock"
        exit "${NB_APT_RC:-0}"
        """,
    "dpkg": """\
        case "$1" in
          --get-selections) printf '%s\\t%s\\n' "$2" "$(cat "$NB_STATE/selection")" ;;
          --set-selections)
            if [ -e "$NB_STATE/lock" ]; then
              echo "dpkg: error: dpkg frontend lock was locked by another process" >&2
              exit 2
            fi
            read -r name sel; printf '%s' "$sel" > "$NB_STATE/selection" ;;
          --print-architecture) echo amd64 ;;
          *) exit 0 ;;
        esac
        """,
}


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class NetbirdClientPin(unittest.TestCase):

    def run_role(self, binary, dpkg, apt_seconds=0, apt_rc=0, budget=None, apt_candidate=None,
                 release_body=b"a netbird package", declared_body=b"a netbird package", declared=None):
        """Run the role's tasks with the host's client at `binary` (running) and
        `dpkg` (registered). Returns (result, state directory)."""
        require_ansible_playbook(self)
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        state, stubs = d / "state", d / "bin"
        state.mkdir()
        stubs.mkdir()
        for name, body in STUBS.items():
            p = stubs / name
            p.write_text("#!/bin/sh\n" + textwrap.dedent(body))
            p.chmod(0o755)
        (state / "binary").write_text(binary)
        (state / "dpkg").write_text(dpkg)
        (state / "candidate").write_text(PIN)
        (state / "selection").write_text("install")
        if apt_candidate is not None:
            (state / "apt_candidate").write_text(apt_candidate)
        play = d / "play.yml"
        # The task file is included without its role, so the role's defaults are
        # passed as the role would give them; a case may name its own budget.
        import yaml
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/netbird-client-pin/defaults/main.yml").read_text())
        if budget is None:
            budget = defaults["netbird_client_pin_install_seconds"]
        # The digest the role declares for the pin's amd64 .deb; none: no version declared.
        if declared is None:
            declared = ("{}" if declared_body is None
                        else f"{{'{PIN}': {{amd64: '{hashlib.sha256(declared_body).hexdigest()}'}}}}")
        budget_line = (f"\n                netbird_client_pin_install_seconds: {budget}"
                       f"\n                netbird_client_pin_fetch_seconds: {defaults['netbird_client_pin_fetch_seconds']}"
                       f"\n                netbird_client_pin_install_log: {d}/install.log"
                       f"\n                netbird_client_pin_deb_dir: {d}/debs"
                       f"\n                netbird_client_pin_release_base: {self.release(d, release_body)}"
                       f"\n                netbird_client_pin_deb_sha256: {declared}")
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                netbird_version: "{PIN}"
                netbird_log_rotate_enabled: false{budget_line}
              tasks:
                - ansible.builtin.include_tasks: {TASKS}
            """))
        env = dict(os.environ)
        env.update({
            "PATH": f"{stubs}:{env.get('PATH', '')}",
            "NB_STATE": str(state),
            "NB_APT_SECONDS": str(apt_seconds),
            "NB_APT_RC": str(apt_rc),
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            "ANSIBLE_ASYNC_DIR": str(d / "async"),
            "ANSIBLE_LOCAL_TEMP": str(d / "tmp"),
            "ANSIBLE_REMOTE_TEMP": str(d / "tmp"),
        })
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           cwd=d, env=env, capture_output=True, text=True, timeout=300)
        return r, state

    def release(self, d, body):
        """A release directory with the pin's amd64 .deb holding `body`, as a file:// base."""
        rel = d / "release" / f"v{PIN}"
        rel.mkdir(parents=True)
        (rel / f"netbird_{PIN}_linux_amd64.deb").write_bytes(body)
        return f"file://{d / 'release'}"

    def test_the_hold_waits_for_a_reinstall_still_configuring(self):
        # The binary reports the pin the moment it is unpacked; dpkg stays busy
        # for longer than the play's wait for the connection (10 s).
        r, state = self.run_role(binary="0.70.0", dpkg="0.70.0", apt_seconds=20)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertEqual((state / "selection").read_text(), "hold")
        self.assertEqual((state / "dpkg").read_text(), PIN)

    def test_a_reinstall_that_fails_after_unpacking_fails_the_play(self):
        r, state = self.run_role(binary="0.70.0", dpkg="0.70.0", apt_seconds=12, apt_rc=100)
        self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertIn("Wait for the reinstall to finish", r.stdout)
        self.assertEqual((state / "selection").read_text(), "install")

    def test_a_host_at_the_pin_is_held_without_a_reinstall(self):
        r, state = self.run_role(binary=PIN, dpkg=PIN)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertNotIn("changed: [localhost]", r.stdout.split("Reinstall pinned")[1].split("TASK")[0])
        self.assertEqual((state / "selection").read_text(), "hold")

    def test_an_install_slower_than_its_budget_is_ended_and_fails_the_play(self):
        r, state = self.run_role(binary="", dpkg="", apt_seconds=9, budget=3)
        self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertIn("Timeout exceeded", r.stdout)
        # The failure carries the job's own log of its steps, with their times.
        msg = r.stdout[r.stdout.index("the reinstall of netbird " + PIN + " did not finish: Timeout exceeded"):]
        self.assertIn("netbird-client-pin: apt-get install netbird=" + PIN + " from the apt repository", msg)
        self.assertIn("The job's result file: ", msg)
        self.assertEqual((state / "selection").read_text(), "install")

    def test_a_host_with_no_apt_source_takes_the_checked_release_deb(self):
        r, state = self.run_role(binary="", dpkg="", budget=60, apt_candidate="")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        install = [c for c in (state / "apt-args").read_text().splitlines() if " install " in f" {c} "]
        self.assertEqual(len(install), 1, install)
        self.assertIn(f"/debs/netbird_{PIN}_linux_amd64.deb", install[0])
        self.assertEqual((state / "dpkg").read_text(), PIN)
        self.assertEqual((state / "selection").read_text(), "hold")

    def test_a_repository_with_only_a_longer_version_is_not_taken_for_the_pin(self):
        # The pin is 0.75.1; the repository offers 0.75.10, which contains it.
        r, state = self.run_role(binary="", dpkg="", budget=60, apt_candidate=PIN + "0")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        install = [c for c in (state / "apt-args").read_text().splitlines() if " install " in f" {c} "]
        self.assertEqual(len(install), 1, install)
        self.assertIn(f"/debs/netbird_{PIN}_linux_amd64.deb", install[0])

    def test_a_release_deb_whose_bytes_differ_from_the_declared_digest_is_refused(self):
        r, state = self.run_role(binary="", dpkg="", budget=60, apt_candidate="",
                                 release_body=b"other bytes")
        self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertIn("Download the release .deb of the pin", r.stdout)
        self.assertNotIn(" install ", " ".join((state / "apt-args").read_text().splitlines()))
        self.assertEqual((state / "dpkg").read_text(), "")

    def test_an_architecture_with_no_declared_digest_is_refused_before_any_download(self):
        r, state = self.run_role(binary="", dpkg="", budget=60, apt_candidate="",
                                 declared=f"{{'{PIN}': {{arm64: '{'0' * 64}'}}}}")
        self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertIn("declares no digest for netbird_" + PIN + "_linux_amd64.deb", r.stdout)
        self.assertNotIn("Download the release .deb of the pin", r.stdout)

    def test_the_role_declares_a_digest_per_architecture_for_each_version(self):
        import yaml
        d = yaml.safe_load((ROOT / "ops/ansible/roles/netbird-client-pin/defaults/main.yml").read_text())
        self.assertTrue(d["netbird_client_pin_deb_sha256"])
        for version, by_arch in d["netbird_client_pin_deb_sha256"].items():
            self.assertEqual(set(by_arch), {"amd64", "arm64"}, version)
            for digest in by_arch.values():
                self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_a_version_with_no_declared_digest_is_refused_before_any_download(self):
        r, state = self.run_role(binary="", dpkg="", budget=60, apt_candidate="",
                                 declared_body=None)
        self.assertNotEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertIn("declares no digest for netbird_" + PIN + "_linux_amd64.deb", r.stdout)
        self.assertNotIn("Download the release .deb of the pin", r.stdout)

    def test_an_install_inside_its_budget_lands_and_is_held(self):
        # A first install (no client yet) that takes longer than the play's
        # wait for the connection, inside the budget.
        r, state = self.run_role(binary="", dpkg="", apt_seconds=9, budget=30)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertEqual((state / "dpkg").read_text(), PIN)
        self.assertEqual((state / "selection").read_text(), "hold")

    def test_apt_requests_are_bounded_and_retried(self):
        r, state = self.run_role(binary="", dpkg="", budget=60)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        calls = (state / "apt-args").read_text().splitlines()
        update = [c for c in calls if c.rstrip().endswith("update -qq")]
        install = [c for c in calls if " install " in f" {c} "]
        self.assertEqual((len(update), len(install)), (1, 1), calls)
        # The repository carries the pin: nothing is downloaded from the release.
        self.assertIn(f"netbird={PIN}", install[0])
        self.assertFalse(any(state.parent.glob("debs/*")))
        for c in update + install:
            for opt in ("Acquire::http::Timeout=30", "Acquire::https::Timeout=30", "Acquire::Retries=3"):
                self.assertIn(opt, c)

    def test_the_default_budget_is_minutes_and_the_wait_covers_it(self):
        import yaml
        d = yaml.safe_load((ROOT / "ops/ansible/roles/netbird-client-pin/defaults/main.yml").read_text())
        self.assertGreaterEqual(d["netbird_client_pin_install_seconds"], 600)
        tasks = TASKS.read_text()
        self.assertIn('async: "{{ netbird_client_pin_install_seconds | int }}"', tasks)
        self.assertIn("retries: \"{{ ((netbird_client_pin_install_seconds | int) / 5) | round(0, 'ceil') | int + 1 }}\"", tasks)


if __name__ == "__main__":
    unittest.main()
