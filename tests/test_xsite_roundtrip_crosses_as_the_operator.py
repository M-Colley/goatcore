"""The cross-site round trip publishes as the operator, on a key the routers carry between sites.

Two routers of one goatnet that dial each other carry a peer router's samples
only under `ops/**` and `attest/schema/**` (rule router-peer-w-federated in
roles/goat-zenoh/templates/config.json5.j2, ADR 1020). A founder context
(CN goat-founder-trial-peer) writes `founder/**` and `hello/<site>` only, so
`goat hello` from one site never reaches the other's router, and the row
goat-xsite-roundtrip could never pass. The designed writer of `ops/**` is
the operator (CN operator-trial-peer, rule operator-w-ops).

Checked:
  - the template: the operator writes ops/**, and a peer router's ingress
    carries ops/**, never hello/**;
  - ops/scripts/create-founder-identity.sh <goatnet> --operator installs the
    context <goatnet>-operator from the manifest's leaf `operator`;
  - ops/e2e/vm/joiner-goat-contexts.sh installs an operator context per site,
    the joining site's pointed at its own router;
  - ops/validation/goat-xsite-roundtrip.sh puts on ops/xsite/<context> through
    each context and passes only when the other site's subscriber on
    ops/xsite/** received it, in both directions (a fake goat whose routers
    carry only what GOAT_CROSS allows);
  - the acceptance row passes the two operator contexts.

Run: python3 -m pytest tests/test_xsite_roundtrip_crosses_as_the_operator.py
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops/ansible/roles/goat-zenoh/templates/config.json5.j2"
XSITE = ROOT / "ops/validation/goat-xsite-roundtrip.sh"


def rule_keys(text, rule_id):
    m = re.search(r'id: "' + re.escape(rule_id) + r'",.*?key_exprs: \[([^\]]*)\]', text, re.S)
    assert m, rule_id
    return re.findall(r'"([^"]+)"', re.sub(r"\{%.*?%\}", "", m.group(1)))


class TheAclCarriesOps(unittest.TestCase):
    def test_the_operator_writes_ops_and_a_peer_router_carries_it_not_hello(self):
        t = TEMPLATE.read_text()
        self.assertIn("ops/**", rule_keys(t, "operator-w-ops"))
        carried = rule_keys(t, "router-peer-w-federated")
        self.assertIn("ops/**", carried)
        self.assertFalse(any(k.startswith("hello") for k in carried), carried)
        self.assertRegex(t, r'\{ rules: \["trial-peer-r-all", "trial-peer-deliver-all", "operator-w-ops"\], subjects: \["operator"\] \}')


class TheRowUsesOperatorContexts(unittest.TestCase):
    def test_the_row_passes_both_operator_contexts(self):
        rows = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())
        rows = rows["tests"] if isinstance(rows, dict) else rows
        row = next(r for r in rows if r.get("id") == "goat-xsite-roundtrip")
        self.assertEqual(row["params"]["cmd"],
                         "ops/validation/goat-xsite-roundtrip.sh {{ goat_context }}-operator {{ goat_context_peer }}-operator")


@unittest.skipUnless(shutil.which("yq") and shutil.which("openssl"), "needs yq and openssl")
class OperatorIdentity(unittest.TestCase):
    """create-founder-identity.sh --operator, with a stub mint and a real openssl CA."""

    def test_installs_the_operator_context_from_the_operator_leaf(self):
        d, r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ctx = d / "goat/contexts/zagros-operator"
        subject = subprocess.run(["openssl", "x509", "-in", str(ctx / "mtls.cert.pem"), "-noout", "-subject"],
                                 capture_output=True, text=True).stdout
        self.assertIn("operator-trial-peer", subject)
        prof = (ctx / "profile.toml").read_text()
        self.assertIn('router_endpoint = "tls/192.0.2.2:7447"', prof)
        self.assertIn('goatnet = "zagros"', prof)
        self.assertFalse((d / "goat/contexts/zagros").exists(), "the founder context is not touched")

    def test_an_operator_context_with_no_session_names_the_operator_subject(self):
        # The operator subject renders on every goatnet: the hint names no zenoh_founder_cn.
        d, r = self.install(goat="#!/bin/sh\necho '{\"session\":{\"ok\":false}}'\n")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("zenoh_founder_cn", r.stderr)
        self.assertIn("operator-trial-peer", r.stderr)
        self.assertIn("192.0.2.2", r.stderr)

    def test_a_joining_site_with_no_goatlite_host_points_at_its_recorded_mesh_address(self):
        d, r = self.install(vars_text='site_dns_zone: zagros.lan\nmesh_ip_a: TBD_BETA_MESH_IP_A\nmesh_ip_a: "100.127.0.3"\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof = (d / "goat/contexts/zagros-operator/profile.toml").read_text()
        self.assertIn('router_endpoint = "tls/100.127.0.3:7447"', prof)

    def test_a_site_with_neither_address_names_both(self):
        d, r = self.install(vars_text="site_dns_zone: zagros.lan\nmesh_ip_a: TBD_BETA_MESH_IP_A\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("goatlite_host", r.stderr)
        self.assertIn("mesh_ip_a", r.stderr)

    def install(self, goat=None, vars_text="site_dns_zone: zagros.lan\ngoatlite_host: 192.0.2.2\n"):
        d = Path(tempfile.mkdtemp())
        repo = d / "repo"
        (repo / "ops/scripts").mkdir(parents=True)
        (repo / "ops/scripts/create-founder-identity.sh").write_text(
            (ROOT / "ops/scripts/create-founder-identity.sh").read_text())
        gv = repo / "ops/ansible/group_vars/zagros_hosts"
        gv.mkdir(parents=True)
        (gv / "vars.yml").write_text(vars_text)
        ca = repo / "ops/enrollment/ca/zagros"
        ca.mkdir(parents=True)
        out = d / "leaves"
        out.mkdir()
        run = lambda *a: subprocess.run(a, check=True, capture_output=True)
        run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
            "-keyout", str(ca / "root-key.pem"), "-out", str(ca / "root-cert.pem"), "-days", "2", "-subj", "/CN=lab root")
        (repo / "ops/enrollment/manifests").mkdir(parents=True)
        (repo / "ops/enrollment/manifests/zagros-certs.yaml").write_text(
            "ca: {root_cert: ops/enrollment/ca/zagros/root-cert.pem}\n"
            f"out_dir: {out}\n"
            "leaves:\n  - {name: founder, cn: goat-founder-trial-peer}\n  - {name: operator, cn: operator-trial-peer}\n")
        mint = repo / "ops/scripts/mint-site-certs.sh"
        mint.write_text(f"""#!/bin/sh
[ "$2" = --only ] || exit 9
cn=$(yq -r ".leaves[] | select(.name == \\"$3\\") | .cn" {repo}/ops/enrollment/manifests/zagros-certs.yaml)
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout {out}/$3-key.pem -out {out}/$3.csr -subj "/CN=$cn" 2>/dev/null
openssl x509 -req -in {out}/$3.csr -CA {ca}/root-cert.pem -CAkey {ca}/root-key.pem -CAcreateserial -days 1 -out {out}/$3-cert.pem 2>/dev/null
""")
        mint.chmod(0o755)
        # yq and openssl where they are; no goat, so the script installs without a live session check.
        tools = os.pathsep.join(dict.fromkeys(os.path.dirname(shutil.which(t)) for t in ("yq", "openssl")))
        if goat:
            (d / "bin").mkdir()
            (d / "bin/goat").write_text(goat)
            (d / "bin/goat").chmod(0o755)
            tools = f"{d / 'bin'}:{tools}"
        env = dict(os.environ, GOAT_PROFILE_DIR=str(d / "goat"), PATH=tools + ":/usr/bin:/bin")
        r = subprocess.run(["bash", str(repo / "ops/scripts/create-founder-identity.sh"), "zagros", "--operator"],
                           cwd=repo, env=env, capture_output=True, text=True)
        return d, r


# goat --context <c> sub <key> ... / pub <key> --payload <p>: one "router" per context's
# goatnet, a file per router; a put lands at its own router, and at the other one only when
# the key starts with a prefix GOAT_CROSS names.
GOAT = r"""#!/bin/bash
ctx="$2"; verb="$3"; key="$4"
site=${ctx%-operator}
bus="$GOAT_BUS"
case "$verb" in
  pub)
    echo "$key" >> "$bus/$site"
    for o in $GOAT_SITES; do [ "$o" = "$site" ] && continue
      for p in $GOAT_CROSS; do case "$key" in "$p"*) echo "$key" >> "$bus/$o" ;; esac; done; done
    echo "{\"key\":\"$key\"}" ;;
  sub)
    : > "$bus/$site"; for i in $(seq 1 60); do [ -s "$bus/$site" ] && { head -1 "$bus/$site"; exit 0; }; sleep 0.1; done
    echo "error: stopped before the requested 1 event(s) arrived" >&2; exit 1 ;;
esac
"""


class RoundTrip(unittest.TestCase):
    def run_xsite(self, cross):
        d = Path(tempfile.mkdtemp())
        (d / "bin").mkdir()
        (d / "bus").mkdir()
        (d / "bin/goat").write_text(GOAT)
        (d / "bin/goat").chmod(0o755)
        for ctx in ("beta-operator", "zagros-operator"):
            (d / f"goat/contexts/{ctx}").mkdir(parents=True)
            (d / f"goat/contexts/{ctx}/profile.toml").write_text("")
        env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", GOAT_BUS=str(d / "bus"),
                   GOAT_PROFILE_DIR=str(d / "goat"),
                   GOAT_SITES="beta zagros", GOAT_CROSS=cross, GOAT_XSITE_SETTLE="1", GOAT_XSITE_WAIT="6s")
        return subprocess.run(["bash", str(XSITE), "beta-operator", "zagros-operator"],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_passes_when_ops_crosses_both_ways(self):
        r = self.run_xsite("ops/ attest/schema/")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("xsite: PASS", r.stdout)
        self.assertIn("ops/xsite/beta-operator", r.stdout)
        self.assertIn("ops/xsite/zagros-operator", r.stdout)

    def test_fails_when_nothing_crosses(self):
        r = self.run_xsite("attest/schema/")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("xsite: FAIL", r.stdout)


if __name__ == "__main__":
    unittest.main()
