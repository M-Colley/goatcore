#!/usr/bin/env python3
"""A LAN site serves its identity console at admin.auth.<site>.<zone> on the
site's internal-CA leaf (GBI-41).

lan-traefik-routes.yml renders templates/lan-traefik/lan-mgmt-dynamic.yml.j2.
With id_admin_console_enabled it declares the console's router, on the file
certificate the play delivers: the mgmt-identity leaf, whose SAN list
goatlite-render.py writes into the site's certificate manifest. Traefik answers
a name no file certificate covers with its default certificate, so the leaf
names admin.auth.<site>.<zone>, and a leaf minted from that manifest by the
site's CA verifies for that name against the site's root.

lan-traefik-routes.yml checks that the certificate Traefik answers with for that
name names it, and stops with GB-641 and the re-mint steps when it does not: a
site whose leaf predates the name would otherwise deploy green. That check
dials 127.0.0.1 with the name as SNI, so where the site runs its LAN DNS the play
also asks that DNS for the name, and stops with GB-641 when it has no answer.

Run: python3 -m pytest tests/test_lan_console_router.py
"""
import importlib.util
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import threading
import time
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops/ansible/templates/lan-traefik/lan-mgmt-dynamic.yml.j2"
spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
render = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = render
spec.loader.exec_module(render)

SITE, ZONE = "zagros", "zagros.lan"
CONSOLE = f"admin.auth.{SITE}.{ZONE}"


def mandatory(value, msg=None):
    if value is None or isinstance(value, jinja2.Undefined):
        raise AssertionError(msg or "mandatory value unset")
    return value


def rendered(**extra):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    env.filters["mandatory"] = mandatory
    env.filters["regex_replace"] = lambda v, pat, rep: __import__("re").sub(pat, rep, v)
    env.filters["urlsplit"] = lambda v, part: getattr(urlsplit(v), part)
    tvars = {"site_id": SITE, "site_dns_zone": ZONE, "tls_root": "/etc/goat/tls",
             "lan_allowlist_cidr": "192.0.2.0/24", "public_mgmt_fqdn": f"netbird.{ZONE}", **extra}
    return yaml.safe_load(env.from_string(TEMPLATE.read_text()).render(**tvars))


def lan_facts():
    key = tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False)
    key.write("placeholder: load_config only checks that the file exists\n")
    key.close()
    doc = {"schema": "goatbuilder/v1", "preset": "lite",
           "lite": {"name": SITE, "host": "192.0.2.50", "ssh_user": "ubuntu",
                    "admin": "admin@example.org", "ssh_pubkey": key.name}}
    cfg = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    yaml.safe_dump(doc, cfg)
    cfg.close()
    return render.facts(render.load_config(Path(cfg.name), SITE))


def mgmt_identity_sans():
    f = lan_facts()
    leaves = yaml.safe_load(render.manifest_yaml(f))
    leaf = next(x for x in leaves["leaves"] if x["name"] == "mgmt-identity")
    return f["zone"], [s for s in leaf["sans"] if not s.startswith("TBD_")]


class ConsoleRouter(unittest.TestCase):
    def test_the_console_router_is_declared_on_the_file_certificate(self):
        doc = rendered(id_admin_console_enabled=True)
        router = doc["http"]["routers"]["lan-id-admin-console"]
        self.assertEqual(router["rule"], f"Host(`{CONSOLE}`)")
        self.assertEqual(router["entryPoints"], ["websecure"])
        self.assertEqual(router["tls"], {}, "the router takes the file certificate, not a resolver")
        self.assertIn("lan-mesh-allowlist", router["middlewares"])
        servers = doc["http"]["services"][router["service"]]["loadBalancer"]["servers"]
        self.assertEqual(servers, [{"url": "http://oauth2-proxy-id-console:4180"}], "behind the admin fence")
        certs = doc["tls"]["certificates"]
        self.assertEqual(certs, [{"certFile": "/etc/goat/tls/mgmt-identity/cert.pem",
                                  "keyFile": "/etc/goat/tls/mgmt-identity/key.pem"}])

    def test_no_console_router_where_the_console_is_not_enabled(self):
        for extra in ({}, {"id_admin_console_enabled": False}):
            doc = rendered(**extra)
            self.assertNotIn("lan-id-admin-console", doc["http"]["routers"], extra)
            self.assertNotIn("lan-id-admin-console", doc["http"]["services"], extra)


class ConsoleCertificate(unittest.TestCase):
    def test_the_leaf_manifest_names_the_console(self):
        zone, sans = mgmt_identity_sans()
        self.assertIn(f"admin.auth.{SITE}.{zone}", sans)

    def test_the_lan_zone_names_the_console(self):
        names = [n for line in render.zone_hosts(lan_facts()).splitlines()
                 if line and not line.startswith("#") for n in line.split()[1:]]
        self.assertIn(f"admin.auth.{SITE}.{ZONE}", names)

    @unittest.skipUnless(shutil.which("openssl"), "openssl not installed")
    def test_a_leaf_minted_from_the_manifest_verifies_for_the_console_against_the_site_root(self):
        zone, sans = mgmt_identity_sans()
        console = f"admin.auth.{SITE}.{zone}"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)

            def ossl(*args):
                r = subprocess.run(["openssl", *args], cwd=d, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                return r.stdout

            ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                 "-keyout", "root.key", "-out", "root.pem", "-days", "2", "-subj", f"/CN={SITE} root",
                 "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign")
            ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                 "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", f"/CN=netbird.{zone}")
            (p / "ext.cnf").write_text("subjectAltName=" + ",".join(f"DNS:{s}" for s in sans)
                                       + "\nextendedKeyUsage=serverAuth\n")
            ossl("x509", "-req", "-in", "leaf.csr", "-CA", "root.pem", "-CAkey", "root.key",
                 "-CAcreateserial", "-out", "leaf.pem", "-days", "1", "-extfile", "ext.cnf")
            out = ossl("verify", "-CAfile", "root.pem", "-verify_hostname", console, "leaf.pem")
            self.assertIn("leaf.pem: OK", out)
            # A name the leaf does not carry fails the same check: the check reads the SANs.
            r = subprocess.run(["openssl", "verify", "-CAfile", "root.pem", "-verify_hostname",
                                f"nothere.{SITE}.{zone}", "leaf.pem"], cwd=d, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, r.stdout)


PLAY = ROOT / "ops/ansible/lan-traefik-routes.yml"


def play_tasks():
    return {t["name"]: t for t in yaml.safe_load(PLAY.read_text())[0]["tasks"]}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(shutil.which("openssl"), "openssl not installed")
class PlayChecksTheConsoleName(unittest.TestCase):
    """The play's own check, run against a TLS server holding a leaf with and
    without the console's name."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.p = Path(self.d.name)
        self.ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                  "-keyout", "root.key", "-out", "root.pem", "-days", "2", "-subj", f"/CN={SITE} root",
                  "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign")

    def ossl(self, *args):
        r = subprocess.run(["openssl", *args], cwd=self.d.name, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def leaf(self, name, sans):
        self.ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                  "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN=netbird.{ZONE}")
        (self.p / f"{name}.cnf").write_text("subjectAltName=" + ",".join(f"DNS:{s}" for s in sans) + "\n")
        self.ossl("x509", "-req", "-in", f"{name}.csr", "-CA", "root.pem", "-CAkey", "root.key",
                  "-CAcreateserial", "-out", f"{name}.pem", "-days", "1", "-extfile", f"{name}.cnf")

    def check_against(self, name):
        task = play_tasks()["lan-routes | verify the identity console's name is on the leaf Traefik serves for it"]
        port = free_port()
        server = subprocess.Popen(["openssl", "s_server", "-quiet", "-accept", str(port), "-cert", f"{name}.pem",
                                   "-key", f"{name}.key"], cwd=self.d.name, stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        cmd = jinja2.Template(task["ansible.builtin.shell"]).render(lan_console_name=CONSOLE)
        cmd = cmd.replace("127.0.0.1:443", f"127.0.0.1:{port}")
        out = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True).stdout
        return out, eval_until(task["until"], out)

    def test_a_leaf_naming_the_console_passes(self):
        self.leaf("new", [f"netbird.{ZONE}", f"auth.{SITE}.{ZONE}", CONSOLE])
        out, ok = self.check_against("new")
        self.assertTrue(ok, out)

    def test_a_leaf_minted_before_the_console_was_named_is_refused_with_the_steps(self):
        self.leaf("old", [f"netbird.{ZONE}", f"auth.{SITE}.{ZONE}"])
        out, ok = self.check_against("old")
        self.assertFalse(ok, out)
        refuse = play_tasks()["lan-routes | refuse when the leaf does not name the identity console"]
        self.assertIn("'does match certificate' not in lan_console_tls.stdout", refuse["when"])
        msg = refuse["ansible.builtin.fail"]["msg"]
        for want in ("GB-641", "--only mgmt-identity", "aside", "sans", "host-site-node-credentialing.md"):
            self.assertIn(want, msg)
        self.assertTrue((ROOT / "ops/errors/catalog.d/GB-641.yaml").is_file())


def dns_server(names):
    """A UDP DNS responder on 127.0.0.1: an A answer for each of `names`,
    NXDOMAIN otherwise. Returns (port, stop)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.2)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                q, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            i, labels = 12, []
            while q[i]:
                labels.append(q[i + 1:i + 1 + q[i]].decode())
                i += 1 + q[i]
            question = q[12:i + 5]
            name = ".".join(labels).lower()
            if name in names:
                head = q[:2] + b"\x81\x80" + struct.pack(">HHHH", 1, 1, 0, 0)
                answer = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + socket.inet_aton(names[name])
                sock.sendto(head + question + answer, addr)
            else:
                sock.sendto(q[:2] + b"\x81\x83" + struct.pack(">HHHH", 1, 0, 0, 0) + question, addr)
        sock.close()

    threading.Thread(target=serve, daemon=True).start()
    return sock.getsockname()[1], stop.set


@unittest.skipUnless(shutil.which("dig"), "dig not installed")
class PlayAsksTheSiteDnsForTheConsole(unittest.TestCase):
    """The play's DNS query, run against a responder whose zone has, and lacks,
    the console's name."""

    def run_check(self, names):
        task = play_tasks()["lan-routes | the site's LAN DNS answers the identity console's name"]
        self.assertEqual(task["when"], ["id_admin_console_enabled | default(false) | bool",
                                        "lan_coredns_enabled | default(false) | bool",
                                        "lan_routes_check_console_dns | bool"])
        port, stop = dns_server(names)
        self.addCleanup(stop)
        cmd = jinja2.Template(task["ansible.builtin.command"]["cmd"]).render(
            lan_console_name=CONSOLE, lan_dns_server="127.0.0.1", lan_coredns_port=port)
        r = subprocess.run(cmd.split(), capture_output=True, text=True, timeout=20)
        refuse = play_tasks()["lan-routes | refuse when the site's LAN DNS does not answer the identity console's name"]
        self.assertIn("lan_console_dns.rc != 0 or (lan_console_dns.stdout | trim) == ''", refuse["when"])
        return r, r.returncode != 0 or r.stdout.strip() == ""

    def test_a_zone_with_the_console_answers(self):
        r, refused = self.run_check({CONSOLE: "192.0.2.50", f"auth.{SITE}.{ZONE}": "192.0.2.50"})
        self.assertFalse(refused, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "192.0.2.50")

    def test_a_zone_rendered_before_the_console_was_named_is_refused_with_the_steps(self):
        r, refused = self.run_check({f"auth.{SITE}.{ZONE}": "192.0.2.50"})
        self.assertTrue(refused, r.stdout)
        msg = play_tasks()["lan-routes | refuse when the site's LAN DNS does not answer the identity console's name"]["ansible.builtin.fail"]["msg"]
        for want in ("GB-641", ".hosts", "lan-coredns-deploy.yml", "host-site-node-credentialing.md"):
            self.assertIn(want, msg)


class PlaySaysWhenItCannotCheckDns(unittest.TestCase):
    def test_a_site_without_lan_coredns_is_told_the_name_was_not_checked(self):
        tasks = play_tasks()
        note = tasks["lan-routes | the identity console's name was not checked in DNS (no lan-coredns at this site)"]
        self.assertEqual(note["when"], ["id_admin_console_enabled | default(false) | bool",
                                        "not (lan_coredns_enabled | default(false) | bool)"])
        msg = jinja2.Template(note["ansible.builtin.debug"]["msg"]).render(site_id=SITE, site_dns_zone=ZONE)
        self.assertTrue(msg.startswith(f"goatbuilder-owed: NOT CHECKED: {CONSOLE} in DNS."), msg)
        self.assertIn("The site's own DNS must answer that name", msg)
        # Exactly one of the two notes and the DNS query runs for a console-enabled
        # site; the refusal runs exactly where the query does.
        query = tasks["lan-routes | the site's LAN DNS answers the identity console's name"]
        later = tasks[LATER]
        refuse = tasks["lan-routes | refuse when the site's LAN DNS does not answer the identity console's name"]
        for coredns in (True, False):
            for check in (True, False):
                ctx = {"id_admin_console_enabled": True, "lan_coredns_enabled": coredns, "lan_routes_check_console_dns": check}
                ran = [runs(t, ctx) for t in (note, later, query)]
                self.assertEqual(sum(ran), 1, (coredns, check, ran))
                self.assertEqual(runs(refuse, ctx, skip_result=True), ran[2], (coredns, check))

    def test_the_front_door_run_says_a_later_run_checks_the_name(self):
        """join-node's front door runs before lan-coredns is deployed and passes
        lan_routes_check_console_dns=false: the play says the name is checked by
        the run after the console's play, and neither queries nor refuses."""
        tasks = play_tasks()
        later = tasks[LATER]
        ctx = {"id_admin_console_enabled": True, "lan_coredns_enabled": True, "lan_routes_check_console_dns": False}
        self.assertTrue(runs(later, ctx))
        self.assertFalse(runs(tasks["lan-routes | the site's LAN DNS answers the identity console's name"], ctx))
        self.assertFalse(runs(tasks["lan-routes | refuse when the site's LAN DNS does not answer the identity console's name"], ctx, skip_result=True))
        msg = jinja2.Template(later["ansible.builtin.debug"]["msg"]).render(site_id=SITE, site_dns_zone=ZONE, lan_bind_ip="192.0.2.50")
        self.assertTrue(msg.startswith(f"goatbuilder-warning: NOT CHECKED in this run: {CONSOLE} in DNS."), msg)
        self.assertIn("refuses with GB-641", msg)
        # The play's own value is true: only a caller's -e turns it off.
        self.assertIs(yaml.safe_load(PLAY.read_text())[0]["vars"]["lan_routes_check_console_dns"], True)


GUARD = ["lan-routes | read whether the inventory sets lan_routes_check_console_dns",
         "lan-routes | refuse when the inventory's own values cannot be read",
         "lan-routes | refuse lan_routes_check_console_dns from the inventory"]


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook not installed")
class ASiteFileCannotTurnTheCheckOff(unittest.TestCase):
    """The play's guard, run by ansible-playbook on a local inventory: a site's
    group_vars or host_vars that set the switch are refused (GB-642), a caller's
    -e turns it off, and with neither the check is on."""

    def run_guard(self, site_file=None, host_file=None, extra=None, more=(), path=None):
        play = yaml.safe_load(PLAY.read_text())[0]
        tasks = [t for t in play["tasks"] if t["name"] in GUARD]
        self.assertEqual([t["name"] for t in tasks], GUARD)
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        (d / "inventory").mkdir()
        (d / "inventory/hosts.ini").write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_connection=local\n")
        if site_file is not None:
            (d / "group_vars/zagros_hosts").mkdir(parents=True)
            (d / "group_vars/zagros_hosts/lan.yml").write_text(f"lan_routes_check_console_dns: {site_file}\n")
        if host_file is not None:
            (d / "inventory/host_vars").mkdir()
            (d / "inventory/host_vars/mgmt-zagros-01.yml").write_text(f"lan_routes_check_console_dns: {host_file}\n")
        guard = [{"hosts": "zagros_hosts", "gather_facts": False,
                  "vars": {"lan_routes_check_console_dns": play["vars"]["lan_routes_check_console_dns"], "site_id": SITE,
                           "site_dns_zone": ZONE, "id_admin_console_enabled": True, "lan_coredns_enabled": True},
                  "tasks": tasks + [{"name": "effective", "ansible.builtin.debug": {"msg": "effective={{ lan_routes_check_console_dns | bool }}"}}]}]
        (d / "guard.yml").write_text(yaml.safe_dump(guard, sort_keys=False))
        playbook = str(Path(shutil.which("ansible-playbook")).resolve())
        cmd = [playbook, "-i", str(d / "inventory/hosts.ini"), str(d / "guard.yml")] + (["-e", f"lan_routes_check_console_dns={extra}"] if extra else []) + list(more)
        env = dict(__import__("os").environ, **({"PATH": path} if path is not None else {}))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=d, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_a_site_file_that_sets_it_false_is_refused(self):
        rc, out = self.run_guard(site_file="false")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-642 mgmt-zagros-01's inventory sets lan_routes_check_console_dns", out)

    def test_a_host_file_beside_the_inventory_is_refused_too(self):
        rc, out = self.run_guard(host_file="false")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-642", out)

    def test_a_site_file_is_refused_even_beside_a_callers_extra_var(self):
        rc, out = self.run_guard(site_file="false", extra="true")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-642", out)

    def test_a_callers_extra_var_turns_it_off(self):
        rc, out = self.run_guard(extra="false")
        self.assertEqual(rc, 0, out)
        self.assertIn("effective=False", out)

    def test_with_neither_the_check_is_on(self):
        rc, out = self.run_guard()
        self.assertEqual(rc, 0, out)
        self.assertIn("effective=True", out)

    def test_without_ansible_inventory_beside_the_interpreter_it_is_found_on_path(self):
        # A pip --user install: the entry points are on PATH, not beside the
        # interpreter (simulated by pointing the task's own lookup at nothing).
        rc, out = self.run_guard(site_file="false", more=["-e", "lan_routes_inventory_beside=/nonexistent/ansible-inventory"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-642", out)
        rc, out = self.run_guard(more=["-e", "lan_routes_inventory_beside=/nonexistent/ansible-inventory"])
        self.assertEqual(rc, 0, out)

    @unittest.skipIf(shutil.which("ansible-inventory", path="/usr/bin:/bin"), "a system ansible-inventory is on the bare PATH")
    def test_with_ansible_inventory_in_neither_place_the_play_says_so(self):
        rc, out = self.run_guard(more=["-e", "lan_routes_inventory_beside=/nonexistent/ansible-inventory"], path="/usr/bin:/bin")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-643", out)
        self.assertIn("then on PATH", out)


class TheConsoleDnsTasksRunAlone(unittest.TestCase):
    """join-node's strict DNS step after lan-coredns runs the play with
    --tags console-dns: the guard and the DNS tasks carry the tag, and no task
    that changes the host does."""

    def test_the_dns_tasks_and_only_they_carry_the_tag(self):
        tagged = [t["name"] for t in yaml.safe_load(PLAY.read_text())[0]["tasks"] if "console-dns" in t.get("tags", [])]
        self.assertEqual(tagged, GUARD + [
            "lan-routes | the site's LAN DNS answers the identity console's name",
            "lan-routes | the identity console's name was not checked in DNS (no lan-coredns at this site)",
            "lan-routes | the identity console's name is checked in DNS by a later run (its LAN DNS is not deployed yet)",
            "lan-routes | refuse when the site's LAN DNS does not answer the identity console's name",
        ])


LATER = "lan-routes | the identity console's name is checked in DNS by a later run (its LAN DNS is not deployed yet)"


def runs(task, ctx, skip_result=False):
    """Whether a task's when: list holds for these variables (Ansible's default
    filter and bool test as Jinja2 evaluates them). With skip_result, a condition
    on the registered query result is taken as true."""
    env = jinja2.Environment()
    conds = [w for w in task["when"] if not (skip_result and "lan_console_dns." in w)]
    return all(env.compile_expression(w.replace("| bool", ""))(**ctx) for w in conds)


def eval_until(expr, stdout):
    """The task's until: expression, on this stdout."""
    m = __import__("re").fullmatch(r"'([^']+)' in lan_console_tls\.stdout", expr)
    assert m, expr
    return m.group(1) in stdout


if __name__ == "__main__":
    unittest.main()
