#!/usr/bin/env python3
"""A deploy reads each pinned ghcr.io image from the target host before it changes the host.

ops/ansible/tasks/ghcr-pull-preflight.yml logs the host in with the docker-engine role's
ghcr-login tasks, which hold the registry read token in RAM for Docker's credential
helper, then runs `docker manifest inspect <pinned ref>` on the host for every image
pinned from ghcr.io/<ghcr_org>. A refusal fails in seconds with GB-683; a network error
is tried again and is never GB-683.

Two kinds of check:
  * the wiring, read from the YAML: mgmt-host.yml runs it in pre_tasks (before the
    mgmt-host-compose-watch pause) for every image its .env pins, coordinated-upgrade.yml
    runs it before its pause with any_errors_fatal, and the docker-engine role still runs
    the same ghcr-login tasks under its ghcr-login tag;
  * the behaviour: ansible-playbook runs the task file on localhost against a fake
    `docker`, followed by a stand-in for the pause (skipped, and saying so, when
    ansible-playbook is not on PATH).
"""
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
PREFLIGHT = ANSIBLE / "tasks/ghcr-pull-preflight.yml"
LOGIN = ANSIBLE / "roles/docker-engine/tasks/ghcr-login.yml"
ROLE_MAIN = ANSIBLE / "roles/docker-engine/tasks/main.yml"
MGMT_HOST = ANSIBLE / "mgmt-host.yml"
UPGRADE = ANSIBLE / "coordinated-upgrade.yml"
PAUSE_FILE = "/run/mgmt-host-compose-watch.paused"


def load(p):
    return yaml.safe_load(p.read_text())


def imports(task, path):
    return (task.get("ansible.builtin.import_tasks") or task.get("import_tasks")) == path


def pauses(task):
    return PAUSE_FILE in str(task.get("ansible.builtin.shell", ""))


def flat(tasks):
    """Tasks with each block's tasks after it, in run order."""
    for t in tasks:
        yield t
        for key in ("block", "rescue", "always"):
            yield from flat(t.get(key) or [])


class Wiring(unittest.TestCase):
    def test_the_role_runs_the_same_login_tasks_under_its_tag(self):
        main = load(ROLE_MAIN)
        imp = [t for t in main if imports(t, "ghcr-login.yml")]
        self.assertEqual(len(imp), 1, "docker-engine imports tasks/ghcr-login.yml once")
        self.assertIn("ghcr-login", imp[0].get("tags", []), "the role's import carries the ghcr-login tag")
        login = load(LOGIN)
        self.assertEqual(len(login), 2, "the credential block and the private-package probe")
        for t in login:
            self.assertNotIn("tags", t, f"{t['name']}: untagged, so --tags ghcr-login selects no preflight task")
        self.assertIn("GOAT_REGISTRY_READ_TOKEN", str(login[0]["when"]))
        self.assertIn("GHCR_READ_TOKEN", str(login[0]["when"]))
        for t in login[0]["block"]:
            if "token" in str(t.get("ansible.builtin.copy", {}).get("content", "")).lower() \
                    or "slurp" in str(t) or "_cfg" in str(t):
                self.assertTrue(t.get("no_log"), f"{t['name']}: hides the token and the host's other logins")
        tok = [t for t in login[0]["block"] if "READ_TOKEN" in str(t)]
        self.assertEqual(len(tok), 1, "one task handles the token")
        self.assertIn("ansible.builtin.command", tok[0], "the token goes on stdin, not as a copy's content")
        self.assertIn("READ_TOKEN", tok[0]["ansible.builtin.command"]["stdin"])
        self.assertNotIn("READ_TOKEN", str(tok[0]["ansible.builtin.command"]["argv"]), "never in argv")
        self.assertTrue(tok[0].get("no_log"))
        for t in flat(login[0]["block"]):
            self.assertNotIn("READ_TOKEN", str(t.get("ansible.builtin.copy", {})),
                             f"{t['name']}: a copy's content is staged in a temp file on disk")
        self.assertNotIn("docker login", LOGIN.read_text().replace("`docker login` cannot", ""),
                         "the host is never logged in with a stored credential")
        for t in main:
            self.assertNotIn("docker login ghcr.io", str(t), "the credential lives in ghcr-login.yml only")

    def test_mgmt_host_reads_every_pinned_image_before_the_pause(self):
        play = load(MGMT_HOST)[0]
        pre = [t for t in play["pre_tasks"] if imports(t, "tasks/ghcr-pull-preflight.yml")]
        self.assertEqual(len(pre), 1, "mgmt-host.yml runs the preflight in pre_tasks")
        self.assertIn("always", pre[0].get("tags", []), "it runs whatever tags the run selects, as the pause does")
        self.assertFalse(any(pauses(t) for t in flat(play["pre_tasks"])), "nothing in pre_tasks pauses the watcher")
        self.assertTrue(any(pauses(t) for t in flat(play["tasks"])), "the pause is in tasks, after pre_tasks")
        listed = " ".join(pre[0]["vars"]["ghcr_preflight_images"])
        pinned = set(re.findall(r"[A-Z0-9_]+_IMAGE=\{\{ ([a-z0-9_]+)", MGMT_HOST.read_text()))
        self.assertTrue(pinned, "the .env template pins images")
        for var in sorted(pinned):
            self.assertIn(var, listed, f"{var} is rendered into .env, so the preflight reads it")
        envkeys = set(re.findall(r"([A-Z0-9_]+_IMAGE)=\{\{", MGMT_HOST.read_text()))
        for key in sorted(envkeys):
            self.assertIn(f"_mgmt_env_images.get('{key}'", listed, f"{key} kept in .env by the merge is read too")

    def test_coordinated_upgrade_reads_target_image_before_any_site_pauses(self):
        phase1 = load(UPGRADE)[0]["tasks"]
        i_pre = next(i for i, t in enumerate(phase1)
                     if any(imports(s, "tasks/ghcr-pull-preflight.yml") for s in flat([t])))
        i_pause = next(i for i, t in enumerate(phase1) if pauses(t))
        i_stop = next(i for i, t in enumerate(phase1) if "stop management-a" in str(t))
        self.assertLess(i_pre, i_pause)
        self.assertLess(i_pre, i_stop)
        self.assertTrue(phase1[i_pre].get("any_errors_fatal"), "one host's refusal stops every site")
        inner = next(s for s in flat([phase1[i_pre]]) if imports(s, "tasks/ghcr-pull-preflight.yml"))
        self.assertEqual(inner["vars"]["ghcr_preflight_images"], ["{{ target_image }}"])
        self.assertIs(inner["vars"].get("ghcr_preflight_read_held"), True,
                      "phase 2's docker pull asks the registry even for a held digest")

    def test_the_env_read_returns_image_keys_and_profiles_unquoted_and_nothing_else(self):
        task = next(t for t in load(MGMT_HOST)[0]["pre_tasks"] if t.get("register") == "_mgmt_env_image_lines")
        argv = task["ansible.builtin.command"]["argv"]
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text("NETBIRD_MGMT_IMAGE=\"ghcr.io/zagros/a@sha256:1\"\n"
                           "TRAEFIK_IMAGE='ghcr.io/zagros/b:1'\n"
                           "SIGNAL_SERVER_IMAGE=ghcr.io/zagros/c:1\n"
                           "COMPOSE_PROFILES=federation-proxy\n"
                           "POSTGRES_PASSWORD=not-an-image\n"
                           "SOME_IMAGE_TOKEN=x\n")
            out = subprocess.run(argv[:-1] + [str(env)], capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.splitlines(), ["NETBIRD_MGMT_IMAGE ghcr.io/zagros/a@sha256:1",
                                            "TRAEFIK_IMAGE ghcr.io/zagros/b:1",
                                            "SIGNAL_SERVER_IMAGE ghcr.io/zagros/c:1",
                                            "COMPOSE_PROFILES federation-proxy"])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook not installed")
    def test_the_federation_proxy_image_is_read_only_under_its_profile(self):
        entries = next(t for t in load(MGMT_HOST)[0]["pre_tasks"]
                       if imports(t, "tasks/ghcr-pull-preflight.yml"))["vars"]["ghcr_preflight_images"]
        fed = next(e for e in entries if "federation_proxy_image" in e)
        cases = [({}, {}, ""),
                 ({"federation_proxy_image": "F"}, {}, ""),
                 ({"federation_proxy_image": "F", "signal_federation_proxy_enabled": True}, {}, "F"),
                 ({}, {"FEDERATION_PROXY_IMAGE": "E", "COMPOSE_PROFILES": "x, federation-proxy"}, "E"),
                 ({}, {"FEDERATION_PROXY_IMAGE": "E"}, "")]
        with tempfile.TemporaryDirectory() as d:
            tasks = [{"ansible.builtin.debug": {"msg": "R=[" + fed + "]"}, "vars": dict(v, _mgmt_env_images=e)}
                     for v, e, _ in cases]
            (Path(d) / "p.yml").write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local",
                                                             "gather_facts": False, "tasks": tasks}]))
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(Path(d) / "p.yml")], capture_output=True,
                               text=True, timeout=300, env=dict(os.environ, ANSIBLE_NOCOLOR="1",
                               ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_CACHE_PLUGIN_CONNECTION=str(Path(d) / "f")))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(re.findall(r'"R=\[(.*?)\]"', p.stdout), [want for _, _, want in cases])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook not installed")
    def test_the_postgres_a_spiffe_helper_image_is_read_only_when_postgres_tls_or_its_profile_is_on(self):
        entries = next(t for t in load(MGMT_HOST)[0]["pre_tasks"]
                       if imports(t, "tasks/ghcr-pull-preflight.yml"))["vars"]["ghcr_preflight_images"]
        helper = next(e for e in entries if "postgres_a_spiffe_helper_image" in e)
        cases = [({"postgres_a_spiffe_helper_image": "H"}, {}, ""),
                 ({"postgres_a_spiffe_helper_image": "H", "postgres_tls": "off"}, {}, ""),
                 ({"postgres_a_spiffe_helper_image": "H", "postgres_tls": "on"}, {}, "H"),
                 ({"fabric_health_spiffe_helper_image": "G", "postgres_tls": "required"}, {}, "G"),
                 ({"postgres_tls": "on"}, {"POSTGRES_A_SPIFFE_HELPER_IMAGE": "E"}, "E"),
                 ({"postgres_tls": "off"}, {"POSTGRES_A_SPIFFE_HELPER_IMAGE": "E", "COMPOSE_PROFILES": "postgres-tls"}, "E"),
                 ({}, {"POSTGRES_A_SPIFFE_HELPER_IMAGE": "E", "COMPOSE_PROFILES": "federation-proxy"}, "")]
        with tempfile.TemporaryDirectory() as d:
            tasks = [{"ansible.builtin.debug": {"msg": "R=[" + helper + "]"}, "vars": dict(v, _mgmt_env_images=e)}
                     for v, e, _ in cases]
            (Path(d) / "p.yml").write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local",
                                                             "gather_facts": False, "tasks": tasks}]))
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(Path(d) / "p.yml")], capture_output=True,
                               text=True, timeout=300, env=dict(os.environ, ANSIBLE_NOCOLOR="1",
                               ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_CACHE_PLUGIN_CONNECTION=str(Path(d) / "f")))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(re.findall(r'"R=\[(.*?)\]"', p.stdout), [want for _, _, want in cases])

    def test_the_standalone_play_reads_the_named_pin_on_each_host(self):
        play = load(ANSIBLE / "ghcr-pull-preflight.yml")[0]
        self.assertEqual(play["hosts"], "{{ target | mandatory }}")
        tasks = play["tasks"]
        self.assertEqual([imports(t, "tasks/ghcr-pull-preflight.yml") for t in tasks], [False, False, True])
        self.assertIn("ghcr_preflight_var", str(tasks[1]["ansible.builtin.assert"]), "each host must hold the pin")
        self.assertIn("ghcr_preflight_var", tasks[2]["vars"]["ghcr_preflight_images"][0])
        for t in flat(tasks):
            self.assertNotIn("ansible.builtin.copy", t, "the play writes nothing")

    def test_the_retry_list_is_mgmt_hosts(self):
        mine = re.search(r"default\(\s*'([^']+)'\)", PREFLIGHT.read_text()).group(1)
        theirs = load(MGMT_HOST)[0]["vars"]["mgmt_host_pull_network_errors"].strip()
        self.assertEqual(mine, theirs, "the task file's fallback is mgmt-host.yml's mgmt_host_pull_network_errors")


FAKE_DOCKER = textwrap.dedent("""\
    #!/bin/bash
    echo "$*" >> "$FAKE_LOG"
    case "$1 $2" in
      "login ghcr.io") cat > "$FAKE_LOG.stdin"; case "${FAKE_LOGIN:-ok}" in ok) exit 0 ;; untrusted) echo 'Error response from daemon: Get "https://ghcr.io/v2/": tls: failed to verify certificate: x509: certificate signed by unknown authority' >&2; exit 1 ;; esac; echo "Error response from daemon: denied" >&2; exit 1 ;;
      "image inspect") for h in ${FAKE_HELD:-}; do [ "$h" = "${!#}" ] && { echo sha256:held; exit 0; }; done; echo "Error: No such image" >&2; exit 1 ;;
      "manifest inspect")
        case "$FAKE_MODE" in
          ok) echo '{"schemaVersion":2}'; exit 0 ;;
          refused) echo "unauthorized: authentication required" >&2; exit 1 ;;
          network) echo "Get https://ghcr.io/v2/: net/http: TLS handshake timeout" >&2; exit 1 ;;
          untrusted) echo 'error pinging v2 registry: Get "https://ghcr.io/v2/": tls: failed to verify certificate: x509: certificate signed by unknown authority' >&2; exit 1 ;;
        esac ;;
    esac
    echo "fake docker: unexpected $*" >&2; exit 2
""")


# Answers the token directory's filesystem question; any other use is the real stat.
FAKE_STAT = textwrap.dedent("""\
    #!/bin/sh
    if [ "$1 $2 $3" = "--file-system --format %T" ]; then echo "${FAKE_FS:-tmpfs}"; exit 0; fi
    exec /usr/bin/stat "$@"
""")


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook not installed")
class Behaviour(unittest.TestCase):
    IMAGES = [
        "ghcr.io/zagros/netbird-mgmt@sha256:" + "a" * 64,
        "ghcr.io/Zagros/signal-server@sha256:" + "b" * 64,
        "docker.io/library/traefik@sha256:" + "c" * 64,
        "ghcr.io/someone-else/tool@sha256:" + "d" * 64,
        "",
    ]

    def run_play(self, mode, token=None, held=(), fs="tmpfs", check=False, read_held=False,
                 minted=None, docker_config=None, probe="", expires="1797433200"):
        d = Path(tempfile.mkdtemp(prefix="ghcr-preflight-"))
        self.addCleanup(shutil.rmtree, d)
        self.d = d
        (d / "bin").mkdir()
        (d / "bin/docker").write_text(FAKE_DOCKER)
        (d / "bin/docker").chmod(0o755)
        (d / "bin/stat").write_text(FAKE_STAT)
        (d / "bin/stat").chmod(0o755)
        (d / "docker").mkdir()
        (d / "helper").mkdir()  # /usr/local/bin on a host
        if docker_config is not None:
            (d / "docker/config.json").write_text(docker_config)
        marker = d / "paused"
        (d / "play.yml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"ghcr_org": "zagros", "ghcr_preflight_retry_delay": 0, "ghcr_preflight_images": self.IMAGES,
                     "ghcr_preflight_read_held": read_held,
                     "ghcr_private_probe_image": probe,
                     "docker_registry_token_dir": str(d / "run/registry"),
                     "docker_registry_token_owner": getpass.getuser(),
                     "docker_credential_helper_path": str(d / "helper/docker-credential-goat"),
                     "docker_client_config": str(d / "docker/config.json")},
            "tasks": [
                {"name": "preflight", "ansible.builtin.import_tasks": str(PREFLIGHT)},
                {"name": "stand-in for the watcher pause",
                 "ansible.builtin.copy": {"dest": str(marker), "content": "paused\n"}},
            ],
        }]))
        env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", FAKE_MODE=mode,
                   FAKE_LOG=str(d / "calls"), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false",
                   ANSIBLE_CACHE_PLUGIN_CONNECTION=str(d / "facts"))
        env.pop("GHCR_READ_TOKEN", None)
        env.pop("GOAT_REGISTRY_READ_TOKEN", None)
        env.pop("GOAT_REGISTRY_READ_TOKEN_EXPIRES", None)
        if token:
            env["GHCR_READ_TOKEN"] = token
        if minted:
            env["GOAT_REGISTRY_READ_TOKEN"] = minted
            env["GOAT_REGISTRY_READ_TOKEN_EXPIRES"] = expires
        env["FAKE_HELD"] = " ".join(held)
        env["FAKE_FS"] = fs
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(d / "play.yml")] + (["--check"] if check else []),
                           capture_output=True, text=True, env=env, cwd=d, timeout=300)
        calls = (d / "calls").read_text().splitlines() if (d / "calls").exists() else []
        return p, calls, marker.exists()

    def held_token(self):
        f = self.d / "run/registry/ghcr.io"
        return f.read_text() if f.exists() else None

    def docker_config(self):
        return json.loads((self.d / "docker/config.json").read_text())

    def run_standalone(self, mode, extra):
        d = Path(tempfile.mkdtemp(prefix="ghcr-preflight-play-"))
        self.addCleanup(shutil.rmtree, d)
        (d / "bin").mkdir()
        (d / "bin/docker").write_text(FAKE_DOCKER)
        (d / "bin/docker").chmod(0o755)
        env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", FAKE_MODE=mode,
                   FAKE_LOG=str(d / "calls"), ANSIBLE_NOCOLOR="1", ANSIBLE_BECOME="false",
                   ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_CACHE_PLUGIN_CONNECTION=str(d / "facts"))
        env.pop("GHCR_READ_TOKEN", None)
        env.pop("GOAT_REGISTRY_READ_TOKEN", None)
        args = ["ansible-playbook", "-i", "localhost,", str(ANSIBLE / "ghcr-pull-preflight.yml"),
                "-e", "ansible_connection=local", "-e", "ansible_become=false", "-e", "target=localhost",
                "-e", "ghcr_org=zagros", "-e", "ghcr_preflight_retry_delay=0"]
        for e in extra:
            args += ["-e", e]
        p = subprocess.run(args, capture_output=True, text=True, env=env, cwd=d, timeout=300)
        calls = (d / "calls").read_text().splitlines() if (d / "calls").exists() else []
        return p, calls

    def test_the_standalone_play_refuses_with_gb683_for_the_named_pin(self):
        ref = self.IMAGES[0]
        p, calls = self.run_standalone("refused", ["ghcr_preflight_var=netbird_mgmt_image", f"netbird_mgmt_image={ref}"])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-683: localhost cannot read " + ref, p.stdout + p.stderr)
        self.assertEqual(self.inspected(calls), [ref])

    def test_a_host_without_the_named_pin_fails_and_reads_nothing(self):
        p, calls = self.run_standalone("ok", ["ghcr_preflight_var=netbird_mgmt_image"])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("netbird_mgmt_image is not set to an image for localhost", p.stdout + p.stderr)
        self.assertEqual(calls, [], "nothing ran on the host")

    def test_a_null_pin_fails_and_reads_nothing(self):
        p, calls = self.run_standalone("ok", ["ghcr_preflight_var=netbird_mgmt_image", '{"netbird_mgmt_image": null}'])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("netbird_mgmt_image is not set to an image for localhost", p.stdout + p.stderr)
        self.assertEqual(calls, [])

    def test_the_standalone_play_needs_the_pin_variable(self):
        p, calls = self.run_standalone("ok", [])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("pass -e ghcr_preflight_var=", p.stdout + p.stderr)
        self.assertEqual(calls, [], "nothing ran on the host")

    def inspected(self, calls):
        return [c.split()[-1] for c in calls if c.startswith("manifest inspect")]

    def test_a_readable_image_passes_and_the_deploy_goes_on(self):
        p, calls, paused = self.run_play("ok", token="t0ken")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(paused, "the step after the preflight ran")
        self.assertEqual(self.inspected(calls), self.IMAGES[:2], "only refs under ghcr.io/<ghcr_org>, any case")
        self.assertFalse(any(c.startswith("login") for c in calls), "no docker login: nothing stored")
        self.assertEqual(self.held_token(), "goat-deploy\nt0ken\n\n", "user name, the token, and no expiry for GHCR_READ_TOKEN")
        self.assertEqual(stat.S_IMODE((self.d / "run/registry/ghcr.io").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.d / "run/registry").stat().st_mode), 0o700)
        self.assertEqual(self.docker_config(), {"credHelpers": {"ghcr.io": "goat"}, "auths": {}})
        self.assertTrue(os.access(self.d / "helper/docker-credential-goat", os.X_OK))
        self.assertNotIn("t0ken", "\n".join(calls), "the token is in no command line")
        self.assertNotIn("t0ken", p.stdout + p.stderr, "the token is never printed")

    def test_the_minted_token_is_used_before_the_operators(self):
        p, calls, paused = self.run_play("ok", token="pat0", minted="ghs_minted0")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.held_token(), "goat-deploy\nghs_minted0\n1797433200\n", "with when it expires")
        p, calls, paused = self.run_play("ok", minted="ghs_minted0")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.held_token(), "goat-deploy\nghs_minted0\n1797433200\n", "the minted token alone suffices")

    def test_a_stored_ghcr_login_is_removed_and_other_logins_kept(self):
        before = {"auths": {"ghcr.io": {"auth": "b2xk"}, "https://ghcr.io": {"auth": "b2xk"},
                            "http://ghcr.io/": {"auth": "b2xk"},
                            "ghcr.io.example.org": {"auth": "eDp5"},
                            "registry.example.org": {"auth": "eDp5"}},
                  "credHelpers": {"registry.example.org": "pass"}, "credsStore": "secretservice"}
        p, calls, paused = self.run_play("ok", minted="ghs_minted0", docker_config=json.dumps(before))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.docker_config(), {
            "auths": {"ghcr.io.example.org": {"auth": "eDp5"}, "registry.example.org": {"auth": "eDp5"}},
            "credHelpers": {"registry.example.org": "pass", "ghcr.io": "goat"},
            "credsStore": "secretservice"})
        self.assertNotIn("b2xk", p.stdout + p.stderr, "the host's stored logins are never printed")

    def test_a_token_directory_on_disk_is_gb683_and_holds_no_token(self):
        p, calls, paused = self.run_play("ok", token="t0ken", fs="ext4")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-683: ", out)
        self.assertIn("token directory is not on tmpfs", out)
        self.assertIsNone(self.held_token(), "nothing was written to disk")
        self.assertNotIn("t0ken", out)
        self.assertEqual(self.inspected(calls), [])
        self.assertFalse(paused)

    def test_an_untrusted_certificate_is_gb683_naming_the_trust_not_the_token(self):
        p, calls, paused = self.run_play("untrusted", token="t0ken")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("does not trust the certificate ghcr.io presented", out)
        self.assertIn("/etc/docker/certs.d/ghcr.io", out)
        self.assertNotIn("does not reach this package", out, "a certificate is not blamed on the token")
        self.assertEqual(len(self.inspected(calls)), 2, "a certificate error is not retried")
        self.assertFalse(paused)

    def test_an_image_the_host_holds_by_digest_is_not_read(self):
        p, calls, paused = self.run_play("refused", held=self.IMAGES[:2])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(paused, "the deploy goes on: it pulls nothing it holds")
        self.assertEqual(self.inspected(calls), [], "nothing held is read, so no registry is needed")
        self.assertIsNone(self.held_token(), "nothing to read, no credential given to the host")

    def test_a_caller_that_pulls_held_images_has_them_read(self):
        p, calls, paused = self.run_play("refused", held=self.IMAGES[:2], read_held=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-683: ", p.stdout + p.stderr)
        self.assertEqual(self.inspected(calls), self.IMAGES[:2], "held ghcr.io images are read; others never")
        self.assertFalse(paused)

    def test_tagged_login_runs_select_no_preflight_task(self):
        for play, extra in (("ghcr-pull-preflight.yml", ["-e", "target=localhost"]),
                            ("coordinated-upgrade.yml", ["-e", "migrator_host=localhost"])):
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", "--list-tasks", "--tags", "ghcr-login",
                                str(ANSIBLE / play)] + extra, capture_output=True, text=True, timeout=300,
                               env=dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="false"))
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertNotIn("ghcr-pull-preflight |", p.stdout, play)
            self.assertNotIn("Hold the registry read token", p.stdout, play)

    def test_only_the_images_not_held_are_read(self):
        p, calls, paused = self.run_play("refused", held=self.IMAGES[:1])
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.inspected(calls), [self.IMAGES[1]])
        self.assertFalse(paused)

    def test_a_private_probe_the_credential_cannot_read_is_gb683_and_reads_nothing(self):
        p, calls, paused = self.run_play("refused", token="t0ken", probe="private-probe:1")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("registry credential for ghcr.io could not be put in place, or", out)
        self.assertIn("GB-683: ", out)
        self.assertNotIn("t0ken", out)
        self.assertEqual(self.inspected(calls), ["ghcr.io/zagros/private-probe:1"], "only the probe")
        self.assertFalse(paused)

    def test_a_probe_refused_on_an_untrusted_certificate_names_the_trust_not_the_token(self):
        p, calls, paused = self.run_play("untrusted", token="t0ken", probe="private-probe:1")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("failed because the host does not trust the certificate ghcr.io presented", out)
        self.assertNotIn("read access to packages", out)
        self.assertNotIn("t0ken", out)
        self.assertEqual(self.inspected(calls), ["ghcr.io/zagros/private-probe:1"], "only the probe")
        self.assertFalse(paused)

    def test_check_mode_logs_in_to_nothing_and_reads_nothing(self):
        p, calls, paused = self.run_play("refused", token="t0ken", check=True)
        out = p.stdout + p.stderr
        self.assertEqual(p.returncode, 0, out)
        self.assertIn("check mode: 2 pinned image(s) not read from ghcr.io", out)
        self.assertEqual([c for c in calls if not c.startswith("image inspect")], [])

    def test_no_token_and_a_private_image_fails_with_gb683_before_the_pause(self):
        p, calls, paused = self.run_play("refused")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-683: localhost cannot read", out)
        self.assertIn("GHCR_READ_TOKEN is not set on the controller", out)
        self.assertFalse(paused, "the watcher pause never ran")
        self.assertIsNone(self.held_token(), "no token, no credential")
        self.assertEqual(len(self.inspected(calls)), 2, "a refusal is not tried again")

    def test_a_token_that_does_not_reach_the_package_says_so(self):
        p, calls, paused = self.run_play("refused", token="t0ken")
        out = p.stdout + p.stderr
        self.assertIn("GB-683: ", out)
        self.assertIn("A registry read token was given to the host", out)
        self.assertNotIn("t0ken", out, "the token is never printed")
        self.assertFalse(paused)

    def test_a_network_error_is_tried_again_and_is_not_gb683(self):
        p, calls, paused = self.run_play("network")
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("GB-683: ", out, "the failure is never reported as GB-683")
        self.assertIn("could not reach ghcr.io", out)
        self.assertEqual(len(self.inspected(calls)), 8, "each of the 2 refs: 1 try and 3 retries")
        self.assertFalse(paused)


if __name__ == "__main__":
    unittest.main()
