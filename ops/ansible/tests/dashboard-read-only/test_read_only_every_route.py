"""A read-only site's management API takes no write on any route
(netbird_dashboard_read_only; docs/design/mesh-change-control.md §2).

Renders both Traefik file-provider templates, the internet one and the LAN
one, and routes requests through the rendered routers the way Traefik picks a
router: of the routers on the request's entry point whose rule matches, the
one with the highest priority. With the flag on, a write to /api on every name
that reaches management is answered by a refusal, while reads and gRPC still
reach it; with the flag off, routing is as before.

Also renders the netbird-dashboard role's dashboard.env and checks that the
address the dashboard calls is the name the read route serves; and runs
dashboard-deploy.yml's read-only store gate against a stand-in docker.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import grp
import os
import pwd
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from urllib.parse import urlsplit

import yaml

from test_dashboard_read_only import ANSIBLE, SITE_VARS, render

WRITES = ("POST", "PUT", "PATCH", "DELETE")
SECRET = "c" * 32


def matches(rule, host, method, path):
    """Evaluate a Traefik v3 rule using Host, Path, PathPrefix, Method,
    &&, ||, ! and parentheses."""
    expr = re.sub(r"Host\(`([^`]*)`\)", lambda m: repr(m.group(1) == host), rule)
    expr = re.sub(r"PathPrefix\(`([^`]*)`\)", lambda m: repr(path.startswith(m.group(1))), expr)
    expr = re.sub(r"Path\(`([^`]*)`\)", lambda m: repr(path == m.group(1)), expr)
    expr = re.sub(r"Method\(`([^`]*)`\)", lambda m: repr(method == m.group(1)), expr)
    expr = expr.replace("&&", " and ").replace("||", " or ").replace("!", " not ")
    if re.search(r"[A-Za-z]+\(", expr):
        raise AssertionError(f"rule matcher not understood: {rule}")
    return eval(expr, {"__builtins__": {}})  # only True/False/and/or/not remain


def route(routers, entry, host, method, path):
    hits = [(r.get("priority", 0), name) for name, r in routers.items()
            if entry in r.get("entryPoints", []) and matches(r["rule"], host, method, path)]
    return max(hits)[1] if hits else None


def refuses(doc, name):
    r = doc["http"]["routers"][name]
    if r["service"] != "noop@internal":
        return False
    for mw in r.get("middlewares", []):
        allow = doc["http"]["middlewares"][mw].get("ipAllowList", {})
        if allow.get("sourceRange") == ["255.255.255.255/32"]:
            return True
    return False


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class EveryRouteToManagement(unittest.TestCase):
    MGMT = {"acme": "mgmt", "lan": "lan-mgmt"}

    def doors(self, kind, doc):
        """Every (entry point, host) on which a router forwards to management."""
        out = set()
        for r in doc["http"]["routers"].values():
            if r["service"] == self.MGMT[kind]:
                for host in re.findall(r"Host\(`([^`]*)`\)", r["rule"]):
                    for e in r["entryPoints"]:
                        out.add((e, host))
        return sorted(out)

    def test_no_write_reaches_management_on_any_route_at_a_read_only_site(self):
        for kind in ("acme", "lan"):
            doc = render(kind, {"netbird_dashboard_read_only": True})
            routers = doc["http"]["routers"]
            doors = self.doors(kind, doc)
            # The apex, the mesh name and mgmt-read at least, on each entry point.
            self.assertGreaterEqual(len(doors), 3, (kind, doors))
            for entry, host in doors:
                for method in WRITES:
                    for path in ("/api", "/api/groups", "/api/policies/p1", "/api/users/u1"):
                        with self.subTest(kind=kind, entry=entry, host=host, method=method, path=path):
                            name = route(routers, entry, host, method, path)
                            self.assertIsNotNone(name)
                            self.assertTrue(refuses(doc, name), name)
                with self.subTest(kind=kind, entry=entry, host=host, read=True):
                    name = route(routers, entry, host, "GET", "/api/peers")
                    self.assertEqual(routers[name]["service"], self.MGMT[kind], name)

    def test_grpc_still_reaches_management_off_the_read_name(self):
        for kind in ("acme", "lan"):
            doc = render(kind, {"netbird_dashboard_read_only": True})
            routers = doc["http"]["routers"]
            for entry, host in self.doors(kind, doc):
                if host.startswith("mgmt-read."):
                    continue
                with self.subTest(kind=kind, entry=entry, host=host):
                    name = route(routers, entry, host, "POST", "/management.ManagementService/Login")
                    self.assertEqual(routers[name]["service"], self.MGMT[kind], name)

    def test_without_the_flag_writes_route_as_before(self):
        for kind in ("acme", "lan"):
            doc = render(kind, {"netbird_dashboard_read_only": False})
            routers = doc["http"]["routers"]
            self.assertFalse([n for n in routers if n.endswith("-api-write-refuse")], kind)
            for entry, host in self.doors(kind, doc):
                with self.subTest(kind=kind, entry=entry, host=host):
                    name = route(routers, entry, host, "POST", "/api/groups")
                    self.assertEqual(routers[name]["service"], self.MGMT[kind], name)

    def test_the_dashboard_calls_the_name_the_read_route_serves(self):
        # site_dns_zone and public_mgmt_fqdn differ in SITE_VARS on purpose.
        for override in (None, "https://mgmt-read.elsewhere.example.org"):
            env = dashboard_env(override)
            want = urlsplit(env["NETBIRD_MGMT_API_ENDPOINT"]).hostname
            for kind in ("acme", "lan"):
                with self.subTest(kind=kind, override=override):
                    extra = {"netbird_dashboard_read_only": True}
                    if override:
                        extra["netbird_dashboard_mgmt_read_url"] = override
                    doc = render(kind, extra)
                    served = {h for r in doc["http"]["routers"].values()
                              if r["service"] == self.MGMT[kind] and "Method(" in r["rule"]
                              and "!(" not in r["rule"]
                              for h in re.findall(r"Host\(`([^`]*)`\)", r["rule"])}
                    self.assertEqual(served, {want}, kind)
                    if kind == "acme":
                        domains = [d["main"] for r in doc["http"]["routers"].values()
                                   for d in (r.get("tls") or {}).get("domains", [])]
                        sans = [s for r in doc["http"]["routers"].values()
                                for d in (r.get("tls") or {}).get("domains", []) for s in d.get("sans", [])]
                        self.assertIn(want, domains + sans, "the read name is on the certificate")


def dashboard_env(read_url=None):
    role = ANSIBLE / "roles" / "netbird-dashboard"
    extra = dict(SITE_VARS, netbird_dashboard_read_only=True, netbird_dashboard_oidc_client_secret=SECRET,
                 router_role="A")
    if read_url:
        extra["netbird_dashboard_mgmt_read_url"] = read_url
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "dashboard.env"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars_files": [str(role / "defaults" / "main.yml")],
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % (role / "templates" / "dashboard.env.j2"),
                "dest": str(out), "mode": "0644"}}],
        }]))
        # Extra vars, so they outrank the role defaults loaded as vars_files.
        extra_file = Path(tmp) / "extra.yml"
        extra_file.write_text(yaml.safe_dump(extra))
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play), "-e", f"@{extra_file}"],
                           capture_output=True, text=True,
                           env=dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False"), cwd=ANSIBLE)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line and not line.startswith("#"))


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ReadOnlyStoreGate(unittest.TestCase):
    """dashboard-deploy.yml's read-only gate tasks, run as they stand in the
    play, with a stand-in docker that answers the SELECT."""

    def run_gate(self, answer, read_only=True, client_at_hub=True):
        tasks = yaml.safe_load((ANSIBLE / "dashboard-deploy.yml").read_text())[0]["pre_tasks"]
        gate = [t for t in tasks if str(t.get("name", "")).startswith("read-only | ")]
        self.assertEqual(len(gate), 3, [t.get("name") for t in tasks])
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            calls = Path(tmp) / "calls"
            docker = bin_dir / "docker"
            docker.write_text(f'#!/bin/sh\necho "$*" >> "{calls}"\necho "{answer}"\n')
            docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
            play = Path(tmp) / "gate.yml"
            play.write_text(yaml.safe_dump([{
                "hosts": "localhost", "gather_facts": False, "connection": "local",
                # The stand-in docker answers; the real one is never reached.
                "environment": {"PATH": f"{bin_dir}{os.pathsep}/usr/bin:/bin"},
                "vars": {"netbird_dashboard_read_only": read_only,
                         "netbird_dashboard_oidc_client_at_hub": client_at_hub}, "tasks": gate}]))
            env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False")
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                               capture_output=True, text=True, env=env, cwd=ANSIBLE)
            return p.returncode, p.stdout + p.stderr, (calls.read_text() if calls.exists() else "")

    def test_a_site_holding_the_account_and_owner_with_group_sync_off_passes(self):
        rc, out, calls = self.run_gate("1,1,0")
        self.assertEqual(rc, 0, out)
        self.assertIn("SELECT", calls)
        self.assertNotRegex(calls, r"(?i)\b(update|insert|delete)\b", "the gate only reads")

    def test_no_account_no_owner_or_group_sync_on_is_refused(self):
        # No account; no owner; group sync on; two accounts; no answer.
        for answer in ("0,0,0", "1,0,0", "1,1,1", "2,1,0", ""):
            with self.subTest(answer=answer):
                rc, out, _ = self.run_gate(answer)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("The read-only dashboard is not deployed", out)

    def test_a_read_only_site_whose_client_is_not_written_at_the_hub_is_refused_first(self):
        rc, out, calls = self.run_gate("1,1,0", client_at_hub=False)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("read_only needs netbird_dashboard_oidc_client_at_hub", out)
        self.assertEqual(calls, "", "refused before the store is read")

    def test_a_site_that_is_not_read_only_is_not_asked(self):
        rc, out, calls = self.run_gate("0,0,0", read_only=False)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, "")



@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ReadOnlyDashboardIsAPublicClient(unittest.TestCase):
    def test_the_env_carries_no_secret_and_no_offline_access(self):
        env = dashboard_env()
        self.assertEqual(env["AUTH_CLIENT_SECRET"], "")
        self.assertNotIn("offline_access", env["AUTH_SUPPORTED_SCOPES"].split())
        self.assertNotIn(SECRET, "\n".join(env.values()))


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ReadOnlyRoleWritesNoClientHere(unittest.TestCase):
    """The netbird-dashboard role itself, whatever play includes it: a
    read-only dashboard's client is written at the hub, under the site's id."""

    def run_role(self, **overrides):
        extra = dict(SITE_VARS, netbird_dashboard_read_only=True, router_role="A")
        extra.update(overrides)
        with tempfile.TemporaryDirectory() as tmp:
            # The role's rollback-ledger dependency runs before any task of the
            # role and records a pending row: keep it in the temp dir, owned by
            # this user, and run without privilege escalation.
            extra.update(ansible_become=False,
                         rollback_ledger_dir=str(Path(tmp) / "ledger"),
                         rollback_ledger_owner=pwd.getpwuid(os.getuid()).pw_name,
                         rollback_ledger_group=grp.getgrgid(os.getgid()).gr_name)
            play = Path(tmp) / "role.yml"
            play.write_text(yaml.safe_dump([{
                "hosts": "localhost", "gather_facts": False, "connection": "local",
                "tasks": [{"ansible.builtin.include_role": {"name": "netbird-dashboard"}}]}]))
            extra_file = Path(tmp) / "extra.yml"
            extra_file.write_text(yaml.safe_dump(extra))
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play), "-e", f"@{extra_file}"],
                               capture_output=True, text=True, cwd=ANSIBLE,
                               env=dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                                        ANSIBLE_ROLES_PATH=str(ANSIBLE / "roles")))
            return p.returncode, p.stdout + p.stderr

    def test_read_only_without_the_hub_writing_the_client_stops_first(self):
        for overrides in ({}, {"netbird_dashboard_oidc_client_at_hub": False},
                          {"netbird_dashboard_oidc_client_at_hub": True}):
            with self.subTest(overrides=overrides):
                rc, out = self.run_role(**overrides)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("read-only dashboard's client is written at the hub", out)
                self.assertIn("No client and no dashboard was written", out)
                # The guard is the role's first task after its prerequisites:
                # no task of the role that writes ran before it.
                role_tasks = [line for line in out.splitlines()
                              if line.startswith("TASK [netbird-dashboard :")]
                self.assertEqual(len(role_tasks), 2, out)
                self.assertIn("Require site_id", role_tasks[0])
                self.assertIn("read-only dashboard's client is written at the hub", role_tasks[1])


class LabPlaysPastTraefik(unittest.TestCase):
    """Plays that expose management straight on a host port, past Traefik,
    refuse a read-only site before they start the sidecar."""
    PLAYS = {"cgnat-validation.yml": "cgnat-validation: expose mgmt API via socat",
             "goat-relay-tier4b.yml": "tier-4b: expose mgmt API via socat sidecar"}

    def test_each_sidecar_play_refuses_a_read_only_site_first(self):
        for f, name in self.PLAYS.items():
            with self.subTest(play=f):
                play, = [p for p in yaml.safe_load((ANSIBLE / f).read_text()) if p.get("name") == name]
                first = play["tasks"][0]
                self.assertIn("ansible.builtin.assert", first)
                self.assertEqual(first["ansible.builtin.assert"]["that"],
                                 ["not (netbird_dashboard_read_only | default(false) | bool)"])
                self.assertIn("socat", yaml.safe_dump(play["tasks"][1:]))

    def test_no_other_play_runs_a_socat_sidecar_to_management(self):
        found = sorted(p.name for p in ANSIBLE.glob("*.yml")
                       if "socat" in p.read_text() and "management-a" in p.read_text())
        self.assertEqual(found, sorted(self.PLAYS), "a new play forwards to management past Traefik")


if __name__ == "__main__":
    unittest.main()
