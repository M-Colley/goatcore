"""The wait for the public certificate ends at once on a rate-limit refusal.

A certificate authority that refuses an order with a rate limit refuses every
later order until the time it names. The wait reads Traefik's log for such a
refusal of the name it waits for, and then stops with catalog code GB-446 and
the server's retry-after time, instead of polling to its limit.
"""
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / "ops/ansible/traefik-acme.yml"
WAIT = "Wait for acme.json to have a cert for the public mgmt FQDN"
FAIL = "Fail when the certificate authority refused the order with a rate limit"
NAME = "netbird.zagros.example.org"
SINCE = "2030-01-01T00:00:00Z"
RETRY = "retry after 2030-01-02 02:27:30 UTC"


def refusal(name):
    return (
        '2030-01-01T00:00:10Z ERR Unable to obtain ACME certificate for domains '
        'error="unable to generate a certificate for the domains [%s]: acme: error: 429 :: '
        "POST :: https://acme.example.org/acme/new-order :: "
        "urn:ietf:params:acme:error:rateLimited :: too many certificates (5) already issued "
        "for this exact set of identifiers in the last 168h0m0s, %s: "
        'see https://acme.example.org/docs/rate-limits/" providerName=le.acme\n' % (name, RETRY)
    )


def tasks():
    return yaml.safe_load(PLAYBOOK.read_text())[0]["tasks"]


def task(name):
    found = [t for t in tasks() if t.get("name") == name]
    assert len(found) == 1, name
    return found[0]


def run_wait(log, store=None):
    """Run one attempt of the wait with a stand-in docker; return (result, docker calls)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        le_dir = tmp / "letsencrypt"
        le_dir.mkdir()
        if store is not None:
            (le_dir / "acme.json").write_text(json.dumps(store))
        (tmp / "log").write_text(log)
        bindir = tmp / "bin"
        bindir.mkdir()
        docker = bindir / "docker"
        docker.write_text(
            "#!/bin/bash\n"
            'echo "$*" >> "%s"\n'
            'if [ "$1" = logs ]; then cat "%s" >&2; exit 0; fi\n'
            "exit 64\n" % (tmp / "calls", tmp / "log")
        )
        docker.chmod(0o755)
        cmd = task(WAIT)["ansible.builtin.shell"]["cmd"]
        for expr, value in (
            (r"\{\{\s*le_dir\s*\}\}", str(le_dir)),
            (r"\{\{\s*public_mgmt_fqdn\s*\|\s*quote\s*\}\}", NAME),
            (r"\{\{\s*_traefik_recreate_at\.stdout\s*\|\s*quote\s*\}\}", SINCE),
        ):
            cmd, count = re.subn(expr, lambda _m: value, cmd)
            assert count >= 1, expr
        assert "{{" not in cmd, "a Jinja variable the test does not replace"
        env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]))
        result = subprocess.run(
            ["/bin/bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=20
        )
        calls = (tmp / "calls").read_text().splitlines() if (tmp / "calls").exists() else []
        return result, calls


class WaitNamesARateLimit(unittest.TestCase):
    def test_a_refusal_for_the_waited_name_ends_the_attempt_with_the_code_and_the_time(self):
        result, calls = run_wait(refusal(NAME))
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("GB-446: ", result.stderr)
        self.assertIn(NAME, result.stderr)
        self.assertIn(RETRY, result.stderr)
        self.assertIn("do not run it in a loop", result.stderr)
        self.assertEqual(calls, ["logs --since %s traefik" % SINCE])

    def test_the_latest_refusal_gives_the_time(self):
        earlier = refusal(NAME).replace(RETRY, "retry after 2030-01-01 12:00:00 UTC")
        result, _ = run_wait(earlier + refusal(NAME))
        self.assertIn(RETRY, result.stderr)
        self.assertNotIn("12:00:00", result.stderr)

    def test_a_refusal_for_another_name_does_not_end_the_wait(self):
        for other in ("signal.zagros.example.org", "old." + NAME, NAME + ".example.net",
                      NAME.replace(".", "x", 1)):
            result, _ = run_wait(refusal(other))
            self.assertEqual(result.returncode, 1, other)
            self.assertNotIn("GB-446", result.stderr + result.stdout)

    def test_no_refusal_and_no_certificate_is_not_yet(self):
        result, _ = run_wait("2030-01-01T00:00:05Z INF Testing certificate renew...\n")
        self.assertEqual(result.returncode, 1)

    def test_a_certificate_in_the_store_passes_without_reading_the_log(self):
        store = {"le": {"Certificates": [{"domain": {"main": NAME}, "certificate": "Y2VydA=="}]}}
        result, calls = run_wait(refusal(NAME), store=store)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])

    def test_a_store_without_the_name_still_reads_the_refusal(self):
        store = {"le": {"Certificates": [{"domain": {"main": "other.example.org"}, "certificate": "Y2VydA=="}]}}
        result, _ = run_wait(refusal(NAME), store=store)
        self.assertEqual(result.returncode, 3, result.stderr)


class ThePlayStopsOnTheRefusal(unittest.TestCase):
    def test_the_wait_keeps_its_limit_and_stops_trying_on_a_refusal(self):
        wait = task(WAIT)
        self.assertEqual((wait["retries"], wait["delay"]), (30, 10))
        self.assertEqual(wait["until"], "_acme_ready.rc in [0, 3]")
        self.assertEqual(wait["args"]["executable"], "/bin/bash")

    def test_the_next_task_fails_the_play_with_the_coded_line(self):
        names = [t.get("name") for t in tasks()]
        self.assertEqual(names.index(FAIL), names.index(WAIT) + 1)
        fail = task(FAIL)
        self.assertEqual(fail["when"], "_acme_ready.rc | default(0) == 3")
        self.assertIn("GB-446: ", fail["ansible.builtin.fail"]["msg"])

    def test_the_log_is_read_from_a_time_noted_before_traefik_is_recreated(self):
        names = [t.get("name") for t in tasks()]
        self.assertLess(names.index("Note the time before Traefik is recreated"),
                        names.index("Recreate Traefik with the ACME overlay"))


if __name__ == "__main__":
    unittest.main()
