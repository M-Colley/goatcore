"""ops/scripts/create-assay-probe-identity.sh: the goat binary it installs on the host.

The probe identity's context is installed on the goatnet's first management
machine, where the assay runs its goat rows. When that machine has no goat, the
script installs the goat-cli release of the version on this machine, which it
reads from `goat --version`. When this machine has no goat either, the script
must say so and stop, not exit with no message: otherwise the stand-up's
phase 12 stops with nothing to explain.

The script runs in a copy of its own tree with a stub mint and a stub ssh: no
network, no host, no real goatnet.
"""
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "scripts" / "create-assay-probe-identity.sh"
CN = "goat-assay-probe-trial-peer"
# Everything the script runs before the goat step, and nothing named goat.
TOOLS = ["bash", "sh", "env", "yq", "openssl", "awk", "grep", "mktemp", "dirname", "cat", "rm", "mkdir", "head", "printf", "sed", "tr"]


def write(p, text, mode=0o644):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text))
    p.chmod(mode)


class GoatOnPath(unittest.TestCase):
    def run_script(self, goat_here, offline=False, seen=None):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            repo = d / "repo"
            (repo / "ops" / "scripts").mkdir(parents=True)
            shutil.copy(SCRIPT, repo / "ops" / "scripts" / SCRIPT.name)
            out = d / "certs"
            write(repo / "ops" / "enrollment" / "manifests" / "zagros-certs.yaml", f"""\
                ca:
                  root_cert: ca/root.pem
                out_dir: {out}
                leaves:
                  - name: assay-probe
                    cn: {CN}
                """)
            # The mint: a root and a leaf under it, as mint-site-certs.sh leaves them.
            write(repo / "ops" / "scripts" / "mint-site-certs.sh", f"""\
                #!/bin/sh
                set -e
                mkdir -p {repo}/ca {out}
                openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=root \\
                    -keyout {d}/root.key -out {repo}/ca/root.pem 2>/dev/null
                openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN={CN} \\
                    -keyout {out}/assay-probe-key.pem -out {d}/leaf.csr 2>/dev/null
                openssl x509 -req -in {d}/leaf.csr -CA {repo}/ca/root.pem -CAkey {d}/root.key -CAcreateserial \\
                    -days 1 -out {out}/assay-probe-cert.pem 2>/dev/null
                """, 0o755)
            values = d / "values.yaml"
            write(values, "assay_probe_enabled: true\nprobe_via: 100.127.0.10\nsite_dns_zone: example.org\nmesh_ip_a: 100.127.0.10\n")
            bin_ = d / "bin"
            bin_.mkdir()
            for t in TOOLS:
                w = shutil.which(t)
                if w:
                    (bin_ / t).symlink_to(w)
            # The host answers every command, and has no goat.
            # Each command the host is sent, and what came on its stdin, are recorded.
            log = d / "ssh.log"
            write(bin_ / "ssh", f"""\
                #!/bin/sh
                case "$*" in *"command -v goat"*) exit 1 ;; esac
                printf '%s\\n' "$*" >> {log}
                case "$*" in *"install"*) cat > {d}/stdin.bin ;; esac
                exit 0
                """, 0o755)
            if goat_here:
                write(bin_ / "goat", "#!/bin/sh\necho 'goat 0.12.0'\n", 0o755)
            env = {"PATH": str(bin_), "HOME": str(d), "ASSAY_VALUES": str(values),
                   "MGMT_HOST": "100.127.0.10", "GOAT_RELEASES": "http://192.0.2.1/none"}
            if offline:
                env["GOAT_DEPLOY_OFFLINE"] = "1"
            r = subprocess.run(["bash", str(repo / "ops" / "scripts" / SCRIPT.name), "zagros"],
                               capture_output=True, text=True, timeout=60, env=env)
            if seen is not None:
                seen["ssh"] = log.read_text() if log.exists() else ""
                seen["stdin"] = (d / "stdin.bin").read_bytes() if (d / "stdin.bin").exists() else b""
                seen["goat"] = (bin_ / "goat").read_bytes() if (bin_ / "goat").exists() else b""
            return r

    def test_no_goat_here_or_on_the_host_says_so(self):
        r = self.run_script(goat_here=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("goat is not on PATH", r.stderr)
        self.assertIn("docs/tutorials/00-goatlite.md", r.stderr)

    def test_goat_here_is_the_version_installed_on_the_host(self):
        r = self.run_script(goat_here=True)
        self.assertIn("installing goat 0.12.0 on 100.127.0.10", r.stdout, r.stderr)

    def test_offline_the_host_gets_this_machine_s_goat_and_fetches_nothing(self):
        # A site with no route out (GOAT_DEPLOY_OFFLINE=1, as goatbuilder --offline
        # sets it) cannot reach the release; its host gets the goat this machine runs,
        # over the ssh connection the script already uses.
        seen = {}
        r = self.run_script(goat_here=True, offline=True, seen=seen)
        self.assertIn("installing goat 0.12.0 on 100.127.0.10 from this machine", r.stdout, r.stderr)
        self.assertNotIn("curl", seen["ssh"], "the host fetches nothing")
        self.assertNotIn("192.0.2.1", seen["ssh"])
        self.assertEqual(seen["stdin"], seen["goat"], "the host is sent this machine's goat binary")

    def test_online_the_host_fetches_the_release(self):
        seen = {}
        self.run_script(goat_here=True, seen=seen)
        self.assertIn("curl", seen["ssh"])
        self.assertIn("http://192.0.2.1/none/goat-cli-v0.12.0/", seen["ssh"])


if __name__ == "__main__":
    unittest.main()
