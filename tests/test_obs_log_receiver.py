"""Logs to the monitoring hosts over the site LAN, mutual TLS (ADR 1326, ADR 1331).

Renders roles/obs-log-receiver's Vector configuration and goat-logship's
templates/vector-obs-sink.yaml.j2 with Ansible, and runs them in the pinned
Vector image on a docker network: a sender (a demo source and the rendered
sink), the receiver (the rendered configuration), and a stand-in OpenObserve
(Vector's http_server source writing each request to a file). Certificates come
from a test CA, as SPIRE issues them: the receiver's names its DNS name.

Checked:
  - a sender with a site certificate reaches OpenObserve through the receiver,
    with basic authentication on the ingest request;
  - the receiver refuses a sender with a certificate from another CA and one
    with no certificate;
  - the sender refuses a receiver whose certificate does not name the DNS name
    it expects;
  - the role refuses incomplete inputs (no LAN address, an unpinned helper
    image), and the sink renders one sink per receiver;
  - goat-logship's sender tasks (tasks/obs-sink-check.yml, which the role
    runs before deploy.yml, then tasks/obs-sink.yml) refuse a receiver without an address,
    an unpinned helper image and a disk buffer under Vector's 268435488-byte
    floor, and with no receivers
    remove the sink file, the helper's configuration and the SVID;
  - Vector, in the pinned image, loads goat-logship's rendered vector.yaml
    and the sink file together, as the compose file passes them (`vector
    validate`);
  - vector-svid-restart.sh, both Vector containers' entrypoint, stops Vector
    when the SVID files change and passes a stop on to it (a stand-in vector,
    no docker); the two roles carry the same file;
  - after both sides' SVIDs are replaced by ones from a new CA, the receiver
    and a long-running sender restart under the script and the stream
    continues (docker).

Run: python3 -m pytest tests/test_obs_log_receiver.py (needs docker, openssl and
ansible-playbook; skipped without them unless GOAT_TEST_REQUIRE_DOCKER=1).
"""
import grp
import os
import pwd
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/obs-log-receiver"
LOGSHIP = ROOT / "ops/ansible/roles/goat-logship"
IMAGE = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["obs_log_receiver_vector_image"]
IMAGE = IMAGE.split("default('", 1)[1].split("')", 1)[0]
RECEIVER_NAME = "obs-log-receiver.obs-a"


def need(case, *tools):
    missing = [t for t in tools if not shutil.which(t)]
    if not missing:
        return
    if os.environ.get("GOAT_TEST_REQUIRE_DOCKER") == "1":
        case.fail(f"GOAT_TEST_REQUIRE_DOCKER=1 but {missing} not on PATH")
    case.skipTest(f"{missing} required")


def ansible(play, tmp):
    p = tmp / "play.yml"
    p.write_text(yaml.safe_dump(play, sort_keys=False))
    env = {**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "false"}
    return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(p)],
                          capture_output=True, text=True, env=env, timeout=120)


def openssl(*args):
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def leaf(d, name, ca, dns):
    d.mkdir(parents=True, exist_ok=True)
    openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(d / "key.pem"))
    openssl("req", "-new", "-key", str(d / "key.pem"), "-subj", f"/CN={dns}", "-out", str(d / "req.csr"))
    # The extensions a SPIRE X509-SVID carries.
    (d / "ext").write_text(f"subjectAltName=DNS:{dns}\nextendedKeyUsage=serverAuth,clientAuth\n"
                           "keyUsage=critical,digitalSignature,keyAgreement\nbasicConstraints=critical,CA:FALSE\n"
                           "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
    openssl("x509", "-req", "-in", str(d / "req.csr"), "-CA", str(ca / "ca.crt"), "-CAkey", str(ca / "ca.key"),
            "-CAcreateserial", "-days", "1", "-extfile", str(d / "ext"), "-out", str(d / "crt.pem"))
    shutil.copy(ca / "ca.crt", d / "bundle.crt")
    os.chmod(d / "key.pem", 0o644)  # read by the container's user


def make_ca(d):
    d.mkdir(parents=True)
    openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(d / "ca.key"))
    openssl("req", "-x509", "-new", "-key", str(d / "ca.key"), "-subj", f"/CN={d.name}", "-days", "1",
            "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-out", str(d / "ca.crt"))


class Render(unittest.TestCase):
    def setUp(self):
        need(self, "ansible-playbook")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_one_sink_per_receiver(self):
        out = self.tmp / "sink.yaml"
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars": {"logship_normalized_inputs": ["journald_ocsf", "auditd_ocsf"],
                               "logship_obs_receivers": [
                                   {"addr": "192.0.2.20", "dns_name": "obs-log-receiver.obs-a"},
                                   {"addr": "192.0.2.21", "dns_name": "obs-log-receiver.obs-b", "port": 6001}],
                               "logship_obs_svid_mount": "/svid", "logship_obs_buffer_max_bytes": 536870912},
                      "tasks": [{"ansible.builtin.template": {
                          "src": str(LOGSHIP / "templates/vector-obs-sink.yaml.j2"), "dest": str(out)}}]}],
                    self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        sinks = yaml.safe_load(out.read_text())["sinks"]
        self.assertEqual(sorted(sinks), ["obs_lan_1", "obs_lan_2"])
        self.assertEqual(sinks["obs_lan_2"]["address"], "obs-log-receiver.obs-b:6001")
        tls = sinks["obs_lan_1"]["tls"]
        self.assertTrue(tls["verify_certificate"] and tls["verify_hostname"])
        self.assertEqual(sinks["obs_lan_1"]["inputs"], ["journald_ocsf", "auditd_ocsf"])

    def refused(self, extra, words):
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars": {"obs_log_receiver_enabled": True,
                               "obs_log_receiver_listen_addr": "192.0.2.20",
                               "fabric_health_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper@sha256:" + "1" * 64,
                               "obs_log_receiver_openobserve_user": "u",
                               "obs_log_receiver_openobserve_password": "p",
                               # The role's rollback-ledger entry, written where the test may.
                               "rollback_ledger_dir": str(self.tmp / "ledger"),
                               "rollback_ledger_owner": pwd.getpwuid(os.getuid()).pw_name,
                               "rollback_ledger_group": grp.getgrgid(os.getgid()).gr_name, **extra},
                      "roles": [{"role": str(ROLE)}]}], self.tmp)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(words, r.stdout)
        self.assertIn("Nothing was changed", r.stdout)

    def test_no_lan_address_is_refused(self):
        self.refused({"obs_log_receiver_listen_addr": ""}, "needs obs_log_receiver_listen_addr")

    def test_an_unpinned_helper_image_is_refused(self):
        self.refused({"fabric_health_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper:0.10.1"},
                     "pinned by digest")

    def test_off_by_default(self):
        d = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        self.assertFalse(d["obs_log_receiver_enabled"])

    def test_the_receiver_runs_vector_under_the_restart_script(self):
        out = self.tmp / "compose.yml"
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars_files": [str(ROLE / "defaults/main.yml")],
                      "tasks": [{"ansible.builtin.template": {
                          "src": str(ROLE / "templates/docker-compose.yml.j2"), "dest": str(out)}}]}], self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        svc = yaml.safe_load(out.read_text())["services"]["obs-log-receiver"]
        self.assertEqual(svc["entrypoint"], ["/bin/sh", "/etc/vector/vector-svid-restart.sh"])
        self.assertEqual(svc["command"], ["--config", "/etc/vector/vector.yaml"])
        self.assertEqual(svc["restart"], "unless-stopped")
        self.assertIn("/opt/obs-log-receiver/vector-svid-restart.sh:/etc/vector/vector-svid-restart.sh:ro",
                      svc["volumes"])

    def sender(self, extra):
        # The role's defaults, then this case's values over them (a later
        # vars file wins).
        case = self.tmp / "case.yml"
        case.write_text(yaml.safe_dump({
            "site_id": "test-site",
            "logship_compose_dir": str(self.tmp / "logship"),
            "logship_obs_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper@sha256:" + "1" * 64,
            "logship_obs_receivers": [{"addr": "192.0.2.20", "dns_name": "obs-log-receiver.obs-a"}],
            **extra}))
        return ansible([{"hosts": "localhost", "gather_facts": False,
                         "vars_files": [str(LOGSHIP / "defaults/main.yml"), str(case)],
                         # The role's order: the check before deploy.yml,
                         # the provisioning inside it.
                         "tasks": [{"ansible.builtin.include_tasks": str(LOGSHIP / "tasks/obs-sink-check.yml")},
                                   {"ansible.builtin.include_tasks": str(LOGSHIP / "tasks/obs-sink.yml")}]}],
                       self.tmp)

    def test_the_sender_refuses_a_receiver_without_an_address(self):
        r = self.sender({"logship_obs_receivers": [{"dns_name": "obs-log-receiver.obs-a"}]})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("addr (the obs host's site LAN IPv4", r.stdout)
        self.assertIn("Nothing was changed", r.stdout)

    def test_the_sender_refuses_an_unpinned_helper_image(self):
        r = self.sender({"logship_obs_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper:0.10.1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pinned by digest", r.stdout)
        self.assertIn("Nothing was changed", r.stdout)

    def test_the_sender_refuses_a_buffer_under_vectors_floor(self):
        # Vector refuses a disk buffer under 268435488 bytes and exits on start.
        r = self.sender({"logship_obs_buffer_max_bytes": 268435456})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("floor of 268435488 bytes", r.stdout)
        self.assertIn("Nothing was changed", r.stdout)

    def test_the_default_buffer_is_at_or_above_vectors_floor(self):
        d = yaml.safe_load((LOGSHIP / "defaults/main.yml").read_text())
        self.assertGreaterEqual(int(d["logship_obs_buffer_max_bytes"]), 268435488)

    def test_the_sender_checks_run_before_the_role_changes_the_host(self):
        # A refusal must leave the running collector as it was: the check runs
        # before deploy.yml, which writes the Compose file, pulls and stops a
        # collector still running as root.
        entry = [t.get("ansible.builtin.import_tasks")
                 for t in yaml.safe_load((LOGSHIP / "tasks/main.yml").read_text())]
        self.assertEqual(entry, ["obs-sink-check.yml", "deploy.yml"])
        self.assertNotIn("refuse incomplete inputs", (LOGSHIP / "tasks/obs-sink.yml").read_text())
        self.assertNotIn("obs-sink-check.yml", (LOGSHIP / "tasks/deploy.yml").read_text())

    def test_the_sender_with_no_receivers_removes_its_files(self):
        d = self.tmp / "logship"
        (d / "svid").mkdir(parents=True)
        for f in ("obs-sink.yaml", "spiffe-helper.conf", "svid/logship.key"):
            (d / f).write_text("x")
        r = self.sender({"logship_obs_receivers": []})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(p.name for p in d.iterdir()), [])


RESTART = ROLE / "files/vector-svid-restart.sh"


class Restart(unittest.TestCase):
    """vector-svid-restart.sh with a stand-in `vector` that records its signals."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        (self.tmp / "svid").mkdir()
        (self.tmp / "svid/receiver.crt").write_text("one")
        stand_in = self.tmp / "bin/vector"
        stand_in.write_text("#!/bin/sh\n"
                            f"echo \"$VECTOR_GRACEFUL_SHUTDOWN_LIMIT_SECS\" > {self.tmp}/limit\n"
                            f"echo \"$*\" > {self.tmp}/args\n"
                            f"trap 'echo term > {self.tmp}/signal; exit 7' TERM\n"
                            "while :; do sleep 0.1; done\n")
        stand_in.chmod(0o755)
        env = {**os.environ, "PATH": f"{self.tmp}/bin:{os.environ['PATH']}",
               "SVID_DIR": str(self.tmp / "svid"), "SVID_POLL_SECONDS": "0.2"}
        self.p = subprocess.Popen(["/bin/sh", str(RESTART), "--config", "/etc/vector/vector.yaml"], env=env)
        self.addCleanup(self.p.kill)
        for _ in range(50):
            if (self.tmp / "args").exists():
                break
            time.sleep(0.1)

    def test_vector_gets_the_arguments_and_runs_while_the_svid_is_unchanged(self):
        time.sleep(1)
        self.assertIsNone(self.p.poll())
        self.assertEqual((self.tmp / "args").read_text().strip(), "--config /etc/vector/vector.yaml")

    def test_a_new_svid_stops_vector_and_exits_zero_for_the_restart_policy(self):
        (self.tmp / "svid/receiver.crt").write_text("two")
        self.assertEqual(self.p.wait(timeout=10), 0)
        self.assertEqual((self.tmp / "signal").read_text().strip(), "term")

    def test_vector_gets_a_10_s_shutdown_limit_in_place_of_its_60_s_default(self):
        # A sink that cannot drain to a peer already on the new bundle would
        # otherwise hold the restart for 60 s.
        self.assertEqual((self.tmp / "limit").read_text().strip(), "10")

    def test_a_stop_reaches_vector_and_its_status_is_the_scripts(self):
        self.p.terminate()
        self.assertEqual(self.p.wait(timeout=10), 7)
        self.assertEqual((self.tmp / "signal").read_text().strip(), "term")

    def test_both_roles_carry_the_same_script(self):
        self.assertEqual(RESTART.read_bytes(), (LOGSHIP / "files/vector-svid-restart.sh").read_bytes())


class Stream(unittest.TestCase):
    """The rendered configurations in the pinned Vector image."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.id = "goat-olr-" + uuid.uuid4().hex[:8]
        cls.net = cls.id + "-net"
        cls.ready = False

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["docker", "rm", "-f", cls.id + "-recv", cls.id + "-oo"], capture_output=True)
        subprocess.run(["docker", "network", "rm", cls.net], capture_output=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        need(self, "docker", "openssl", "ansible-playbook")
        if not Stream.ready:
            self.start()
            Stream.ready = True

    def start(self):
        t = self.tmp
        make_ca(t / "site-ca")
        make_ca(t / "other-ca")
        leaf(t / "recv", "recv", t / "site-ca", RECEIVER_NAME)
        leaf(t / "send", "send", t / "site-ca", "goat-logship.core-a")
        leaf(t / "rogue", "rogue", t / "other-ca", "goat-logship.core-a")
        leaf(t / "wrong", "wrong", t / "site-ca", "obs-log-receiver.obs-x")
        for d in ("recv", "send", "rogue", "wrong"):
            # The file names each side's helper writes.
            names = {"recv": ("receiver.crt", "receiver.key"), "wrong": ("receiver.crt", "receiver.key")}
            crt, key = names.get(d, ("logship.crt", "logship.key"))
            shutil.copy(t / d / "crt.pem", t / d / crt)
            shutil.copy(t / d / "key.pem", t / d / key)
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars": {"obs_log_receiver_port": 6000, "obs_log_receiver_dns_name": RECEIVER_NAME,
                               "obs_log_receiver_openobserve_url": "http://oo:5080",
                               "obs_log_receiver_openobserve_org": "default",
                               "obs_log_receiver_openobserve_stream": "site_logs",
                               "obs_log_receiver_buffer_max_bytes": 268435488},
                      "tasks": [{"ansible.builtin.template": {
                          "src": str(ROLE / "templates/vector.yaml.j2"), "dest": str(t / "recv.yaml")}}]}], t)
        assert r.returncode == 0, r.stdout
        (t / "oo.yaml").write_text(yaml.safe_dump({
            "sources": {"ingest": {"type": "http_server", "address": "0.0.0.0:5080",
                                   "headers": ["Authorization"], "path": "/api/default/site_logs/_multi",
                                   "decoding": {"codec": "json"}, "framing": {"method": "newline_delimited"}}},
            "sinks": {"out": {"type": "file", "inputs": ["ingest"], "path": "/out/received.json",
                              "encoding": {"codec": "json"}}}}))
        (t / "out").mkdir()
        os.chmod(t / "out", 0o777)
        subprocess.run(["docker", "network", "create", self.net], check=True, capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", self.id + "-oo", "--network", self.net,
                        "--network-alias", "oo", "-v", f"{t}/oo.yaml:/etc/vector/vector.yaml:ro",
                        "-v", f"{t}/out:/out", IMAGE, "--config", "/etc/vector/vector.yaml"],
                       check=True, capture_output=True)
        self.run_receiver("recv")

    def run_receiver(self, svid):
        t = self.tmp
        subprocess.run(["docker", "rm", "-f", self.id + "-recv"], capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", self.id + "-recv", "--network", self.net,
                        "--network-alias", RECEIVER_NAME,
                        "-e", "OBS_LOG_OPENOBSERVE_USER=ingest", "-e", "OBS_LOG_OPENOBSERVE_PASSWORD=probe-pass",
                        "-v", f"{t}/recv.yaml:/etc/vector/vector.yaml:ro", "-v", f"{t}/{svid}:/svid:ro",
                        IMAGE, "--config", "/etc/vector/vector.yaml"], check=True, capture_output=True)
        time.sleep(3)

    def send(self, svid, marker, tls_overrides=None):
        t = self.tmp
        out = t / f"sink-{marker}.yaml"
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars": {"logship_normalized_inputs": ["demo"],
                               "logship_obs_receivers": [{"addr": "192.0.2.20", "dns_name": RECEIVER_NAME}],
                               "logship_obs_svid_mount": "/svid", "logship_obs_buffer_max_bytes": 268435488},
                      "tasks": [{"ansible.builtin.template": {
                          "src": str(LOGSHIP / "templates/vector-obs-sink.yaml.j2"), "dest": str(out)}}]}], t)
        assert r.returncode == 0, r.stdout
        conf = yaml.safe_load(out.read_text())
        sink = conf["sinks"]["obs_lan_1"]
        sink.pop("buffer")
        if tls_overrides is not None:
            sink["tls"] = {k: v for k, v in {**sink["tls"], **tls_overrides}.items() if v is not None}
        conf["sources"] = {"demo": {"type": "demo_logs", "format": "shuffle", "lines": [marker],
                                    "interval": 0.2, "count": 10}}
        (t / f"send-{marker}.yaml").write_text(yaml.safe_dump(conf))
        # The sender exits once its ten lines are delivered; one that cannot
        # deliver retries, so it is stopped after a bound.
        name = f"{self.id}-send-{marker[-8:]}"
        subprocess.run(["docker", "run", "-d", "--name", name, "--network", self.net,
                        "-v", f"{t}/send-{marker}.yaml:/etc/vector/vector.yaml:ro",
                        "-v", f"{t}/{svid}:/svid:ro", IMAGE, "--config", "/etc/vector/vector.yaml"],
                       check=True, capture_output=True)
        for _ in range(20):
            if subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                              capture_output=True, text=True).stdout.strip() != "true":
                break
            time.sleep(1)
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        return logs.stdout + logs.stderr

    def received(self, marker, wait=15):
        f = self.tmp / "out/received.json"
        for _ in range(wait):
            if f.exists() and marker in f.read_text():
                return f.read_text()
            time.sleep(1)
        return f.read_text() if f.exists() else ""

    def test_a_site_sender_reaches_openobserve_through_the_receiver(self):
        m = "olr-" + uuid.uuid4().hex
        sender = self.send("send", m)
        got = self.received(m)
        logs = lambda n: subprocess.run(["docker", "logs", "--tail", "15", f"{self.id}-{n}"],
                                        capture_output=True, text=True).stderr
        self.assertIn(m, got, f"sender:\n{sender[-2500:]}\nreceiver:\n{logs('recv')}\nopenobserve:\n{logs('oo')}")
        self.assertIn("Basic ", got)  # the Authorization header on the ingest request

    def test_another_cas_certificate_is_refused(self):
        m = "olr-" + uuid.uuid4().hex
        self.send("rogue", m)
        self.assertNotIn(m, self.received(m, wait=8))

    def test_no_client_certificate_is_refused(self):
        m = "olr-" + uuid.uuid4().hex
        self.send("send", m, {"crt_file": None, "key_file": None})
        self.assertNotIn(m, self.received(m, wait=8))

    def test_vector_loads_logship_config_with_the_sink_file(self):
        t = self.tmp / "logship-render"
        t.mkdir()
        recv = [{"addr": "192.0.2.20", "dns_name": "obs-log-receiver.obs-a"},
                {"addr": "192.0.2.21", "dns_name": "obs-log-receiver.obs-b"}]
        env = {**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "false"}
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local",
                            str(LOGSHIP / "tests/render.yml"), "-e", f"out_dir={t}",
                            "-e", yaml.safe_dump({"logship_obs_receivers": recv,
                                                  "logship_obs_spiffe_helper_image":
                                                      "ghcr.io/spiffe/spiffe-helper@sha256:" + "1" * 64},
                                                 default_flow_style=True).strip()],
                           capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout)
        compose = yaml.safe_load((t / "docker-compose.yml").read_text())
        args = compose["services"]["goat-logship"]["command"]
        files = [args[i + 1] for i, a in enumerate(args) if a == "--config"]
        self.assertEqual(files, ["/etc/vector/vector.yaml", "/etc/vector/obs-sink.yaml"])
        # The exporter serves no timestamps: Prometheus stamps each sample at
        # scrape time, so a counter that has not moved still gets one per scrape.
        rendered = yaml.safe_load((t / "vector.yaml").read_text())
        self.assertIs(rendered["sinks"]["metrics"].get("suppress_timestamp"), True)
        # Environment checks off: the sources' host paths and the receivers
        # are not here; the configuration, its inputs and TLS files are.
        v = subprocess.run(["docker", "run", "--rm",
                            "-v", f"{t}/vector.yaml:/etc/vector/vector.yaml:ro",
                            "-v", f"{t}/obs-sink.yaml:/etc/vector/obs-sink.yaml:ro",
                            "-v", f"{self.tmp}/send:/svid:ro",
                            IMAGE, "validate", "--no-environment", *files],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)

    def test_the_stream_continues_after_both_svids_rotate_to_a_new_ca(self):
        t = self.tmp
        make_ca(t / "next-ca")
        leaf(t / "next-recv", "next-recv", t / "next-ca", RECEIVER_NAME)
        leaf(t / "next-send", "next-send", t / "next-ca", "goat-logship.core-a")
        for side, crt, key in (("rot-recv", "receiver.crt", "receiver.key"), ("rot-send", "logship.crt", "logship.key")):
            shutil.copytree(t / side.replace("rot-", ""), t / side)
            os.chmod(t / side, 0o755)
        shutil.copy(RESTART, t / "restart.sh")
        recv = self.id + "-rot-recv"
        send = self.id + "-rot-send"
        m = "olr-rot-" + uuid.uuid4().hex
        sink = yaml.safe_load(self.render_sink(m))
        sink.pop("buffer", None)
        conf = {"sources": {"demo": {"type": "demo_logs", "format": "shuffle", "lines": [m], "interval": 0.5}},
                "sinks": {"obs_lan_1": sink}}
        (t / "send-rot.yaml").write_text(yaml.safe_dump(conf))
        common = ["--restart", "unless-stopped", "-e", "SVID_POLL_SECONDS=1",
                  "-v", f"{t}/restart.sh:/etc/vector/vector-svid-restart.sh:ro",
                  "--entrypoint", "/bin/sh"]
        try:
            subprocess.run(["docker", "rm", "-f", self.id + "-recv"], capture_output=True)
            subprocess.run(["docker", "run", "-d", "--name", recv, "--network", self.net,
                            "--network-alias", RECEIVER_NAME, *common,
                            "-e", "OBS_LOG_OPENOBSERVE_USER=ingest", "-e", "OBS_LOG_OPENOBSERVE_PASSWORD=probe-pass",
                            "-v", f"{t}/recv.yaml:/etc/vector/vector.yaml:ro", "-v", f"{t}/rot-recv:/svid:ro",
                            IMAGE, "/etc/vector/vector-svid-restart.sh", "--config", "/etc/vector/vector.yaml"],
                           check=True, capture_output=True)
            subprocess.run(["docker", "run", "-d", "--name", send, "--network", self.net, *common,
                            "-v", f"{t}/send-rot.yaml:/etc/vector/vector.yaml:ro", "-v", f"{t}/rot-send:/svid:ro",
                            IMAGE, "/etc/vector/vector-svid-restart.sh", "--config", "/etc/vector/vector.yaml"],
                           check=True, capture_output=True)
            self.assertIn(m, self.received(m, wait=20))
            # Both helpers write the next SVIDs, from a new CA, in place.
            for side, src, crt, key in (("rot-recv", "next-recv", "receiver.crt", "receiver.key"),
                                        ("rot-send", "next-send", "logship.crt", "logship.key")):
                shutil.copy(t / src / "crt.pem", t / side / crt)
                shutil.copy(t / src / "key.pem", t / side / key)
                shutil.copy(t / src / "bundle.crt", t / side / "bundle.crt")
            restarts = lambda n: int(subprocess.run(["docker", "inspect", "-f", "{{.RestartCount}}", n],
                                                    capture_output=True, text=True).stdout.strip() or 0)
            # One poll (1 s here) and Vector's shutdown, at most 10 s.
            for _ in range(30):
                if restarts(recv) >= 1 and restarts(send) >= 1:
                    break
                time.sleep(1)
            tail = lambda n: subprocess.run(["docker", "logs", "--tail", "20", n],
                                            capture_output=True, text=True).stderr[-2500:]
            self.assertGreaterEqual(restarts(recv), 1, "the receiver did not restart on its new SVID:\n" + tail(recv))
            self.assertGreaterEqual(restarts(send), 1, "the sender did not restart on its new SVID:\n" + tail(send))
            before = self.received(m).count(m)
            for _ in range(20):
                if self.received(m).count(m) > before:
                    break
                time.sleep(1)
            self.assertGreater(self.received(m).count(m), before,
                               "no line reached OpenObserve after both SVIDs rotated to a new CA")
        finally:
            subprocess.run(["docker", "rm", "-f", recv, send], capture_output=True)
            self.run_receiver("recv")

    def render_sink(self, marker):
        t = self.tmp
        out = t / f"sink-{marker}.yaml"
        r = ansible([{"hosts": "localhost", "gather_facts": False,
                      "vars": {"logship_normalized_inputs": ["demo"],
                               "logship_obs_receivers": [{"addr": "192.0.2.20", "dns_name": RECEIVER_NAME}],
                               "logship_obs_svid_mount": "/svid", "logship_obs_buffer_max_bytes": 268435488},
                      "tasks": [{"ansible.builtin.template": {
                          "src": str(LOGSHIP / "templates/vector-obs-sink.yaml.j2"), "dest": str(out)}}]}], t)
        assert r.returncode == 0, r.stdout
        return yaml.safe_dump(yaml.safe_load(out.read_text())["sinks"]["obs_lan_1"])

    def test_the_sender_refuses_a_receiver_with_another_name(self):
        self.run_receiver("wrong")
        try:
            m = "olr-" + uuid.uuid4().hex
            self.send("send", m)
            self.assertNotIn(m, self.received(m, wait=8))
        finally:
            self.run_receiver("recv")


if __name__ == "__main__":
    unittest.main()
