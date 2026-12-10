#!/usr/bin/env python3
"""A joining site's goat context records that the site runs no portal, so `goat status` reads it N/A.

A joining site runs no portal until the goatnet opens a write class (the endstate
catalog's `gap` on `portal`, gate rows I1 and I4). Its context, installed with
ops/scripts/create-founder-identity.sh, still names a portal_endpoint (other goat
commands derive the site from it), and `goat status` probed it: /api/health 404,
a red portal row, exit 1, on a site that is as declared.

1. `endstate.py not-running <site> portal` prints why a site runs no portal, from
   the same model the endstate grades: the gap at a joining site, nothing at a
   founder.
2. create-founder-identity.sh writes that reason into the context as
   portal_absent; on a second run with the same leaf it brings only that line in
   line with the declarations and leaves every other line as it is.
   (`goat status` reading portal_absent as N/A is tested in
   crates/goat-cli/src/cmd/status.rs.)

Run: python3 -m pytest tests/test_goat_status_declared_absent_portal.py -v
"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDSTATE_DIR = ROOT / "ops/goatbuilder/endstate"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ENDSTATE = _load("endstate", ENDSTATE_DIR / "endstate.py")
GAP = "declared, not yet built at this site: "


def tree(tmp, joiner_vars='site_dns_zone: zagros.lan\nmesh_ip_a: "100.127.0.3"\n'):
    """A founder `zagros` and a joining site `zagros-b`, with the endstate model beside them."""
    root = Path(tempfile.mkdtemp(dir=tmp))
    for group in ("zagros_hosts", "zagros_b_hosts"):
        (root / "ops/ansible/group_vars" / group).mkdir(parents=True)
    (root / "ops/ansible/group_vars/zagros_hosts/vars.yml").write_text(
        "goatnet_founder: true\nsite_dns_zone: zagros.lan\ngoatlite_host: 192.0.2.2\n")
    (root / "ops/ansible/group_vars/zagros_b_hosts/vars.yml").write_text(
        "goatnet_founder: false\njoin_founder_site: zagros\n" + joiner_vars)
    (root / "ops/goatbuilder/endstate").mkdir(parents=True)
    for f in ENDSTATE_DIR.iterdir():
        if f.suffix in (".py", ".yaml"):
            shutil.copy(f, root / "ops/goatbuilder/endstate" / f.name)
    return root


class NotRunning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_joining_site_runs_no_portal_and_says_why(self):
        root = tree(self.tmp.name)
        why = ENDSTATE.not_running(ENDSTATE.model("zagros-b", root), "portal")
        self.assertTrue(why.startswith(GAP), why)
        self.assertIn("gate row I1, I4", why)

    def test_a_founder_runs_its_portal(self):
        root = tree(self.tmp.name)
        self.assertEqual(ENDSTATE.not_running(ENDSTATE.model("zagros", root), "portal"), "")

    def test_the_command_prints_the_reason_and_nothing_for_a_founder(self):
        root = tree(self.tmp.name)
        cmd = lambda site: subprocess.run(
            ["python3", str(root / "ops/goatbuilder/endstate/endstate.py"), "not-running", site, "portal", "--root", str(root)],
            capture_output=True, text=True)
        r = cmd("zagros-b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith(GAP), r.stdout)
        r = cmd("zagros")
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)


@unittest.skipUnless(shutil.which("yq") and shutil.which("openssl"), "needs yq and openssl")
class Context(unittest.TestCase):
    """create-founder-identity.sh --operator, with a stub mint and a real openssl CA."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, site, root=None):
        d = Path(self.tmp.name)
        repo = root or tree(self.tmp.name)
        (repo / "ops/scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "ops/scripts/create-founder-identity.sh", repo / "ops/scripts/create-founder-identity.sh")
        ca = repo / "ops/enrollment/ca" / site
        out = d / f"leaves-{site}"
        manifest = repo / f"ops/enrollment/manifests/{site}-certs.yaml"
        if not manifest.exists():
            ca.mkdir(parents=True)
            out.mkdir()
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                            "-keyout", str(ca / "root-key.pem"), "-out", str(ca / "root-cert.pem"), "-days", "2",
                            "-subj", "/CN=lab root"], check=True, capture_output=True)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(
                f"ca: {{root_cert: ops/enrollment/ca/{site}/root-cert.pem}}\nout_dir: {out}\n"
                "leaves:\n  - {name: operator, cn: operator-trial-peer}\n")
        mint = repo / "ops/scripts/mint-site-certs.sh"
        mint.write_text(f"""#!/bin/sh
[ -f {out}/$3-cert.pem ] && exit 0
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout {out}/$3-key.pem -out {out}/$3.csr -subj "/CN=operator-trial-peer" 2>/dev/null
openssl x509 -req -in {out}/$3.csr -CA {ca}/root-cert.pem -CAkey {ca}/root-key.pem -CAcreateserial -days 1 -out {out}/$3-cert.pem 2>/dev/null
""")
        mint.chmod(0o755)
        tools = os.pathsep.join(dict.fromkeys(os.path.dirname(shutil.which(t)) for t in ("yq", "openssl", "python3")))
        env = dict(os.environ, GOAT_PROFILE_DIR=str(d / "goat"), PATH=tools + ":/usr/bin:/bin")
        r = subprocess.run(["bash", str(repo / "ops/scripts/create-founder-identity.sh"), site, "--operator"],
                           cwd=repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return repo, d / f"goat/contexts/{site}-operator/profile.toml"

    def test_a_joining_sites_context_records_that_it_runs_no_portal(self):
        repo, prof = self.install("zagros-b")
        text = prof.read_text()
        self.assertIn('portal_endpoint = "https://portal.zagros-b.zagros.lan"', text)
        line = next(l for l in text.splitlines() if l.startswith("portal_absent = "))
        self.assertTrue(line.startswith(f'portal_absent = "{GAP}') and "gate row I1, I4" in line, line)

        # Run again with the same leaf: an older context without the line gets it,
        # and a router endpoint set by hand stays.
        edited = "\n".join(l for l in text.splitlines() if not l.startswith("portal_absent = "))
        edited = edited.replace("tls/100.127.0.3:7447", "tls/100.127.0.9:7447") + "\n"
        prof.write_text(edited)
        self.install("zagros-b", root=repo)
        again = prof.read_text()
        self.assertIn('router_endpoint = "tls/100.127.0.9:7447"', again)
        self.assertEqual([l for l in again.splitlines() if l.startswith("portal_absent = ")], [line])

    def test_a_founders_context_records_no_absent_portal(self):
        _, prof = self.install("zagros")
        self.assertNotIn("portal_absent", prof.read_text())


if __name__ == "__main__":
    unittest.main()
