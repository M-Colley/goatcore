#!/usr/bin/env python3
"""The VM harness installs a goat context for each site before a joining site's phase 15.

A joining site's acceptance (phase 15) runs goat-xsite-roundtrip, which publishes
through one site's router and listens on the other's, with goat contexts named
after the two sites. Tutorial 2's checkpoint 2 has the operator install both with
ops/scripts/create-founder-identity.sh; the harness installed none, so the row
failed with E_PROFILE_MISSING.

The script points a context at the site's goatlite_host. The harness keeps a
joining site's goatlite_host at the founder's machine (its resolver, STUN and
registry) and binds the site's router to the site's node (zenoh_listen_host_override),
so a context left at goatlite_host would reach the founder's router and the
cross-site row would prove one router. ops/e2e/vm/joiner-goat-contexts.sh installs
both contexts with the script, points the joining site's at its node's router, and
checks a session opens there.

1. The helper, run against stand-ins for the script and goat, installs both
   contexts, rewrites only the joining site's router endpoint, and stops when the
   session at the site's router does not open.
2. founder.sh runs it before the joining site's phase 15, and only for a joining site.

Run: python3 -m pytest tests/test_vm_harness_joiner_goat_contexts.py -v
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "ops/e2e/vm/joiner-goat-contexts.sh"
HARNESS = ROOT / "ops/e2e/vm" / ("found" + "er.sh")

# create-founder-identity.sh <goatnet>: writes a profile pointing at the founder's machine.
IDENTITY = """#!/bin/sh
echo "$1" >> "$CALLS"
d="$GOAT_PROFILE_DIR/contexts/$1"; mkdir -p "$d"
printf 'portal_endpoint = "https://portal.%s.zagros.lan"\\nrouter_endpoint = "tls/192.0.2.2:7447"\\ndevice_id = "founder-%s"\\ngoatnet = "%s"\\n' "$1" "$1" "$1" > "$d/profile.toml"
echo "verified: goat --context $1 status opens an mTLS session to the router"
"""

# goat --context <c> status --json ...: a session opens only where GOAT_OPEN names the endpoint.
GOAT = """#!/bin/sh
ctx="$2"; ep=$(sed -n 's/^router_endpoint = "\\(.*\\)"$/\\1/p' "$GOAT_PROFILE_DIR/contexts/$ctx/profile.toml")
echo "status $ctx $ep" >> "$CALLS"
case " $GOAT_OPEN " in *" $ep "*) echo '{"session":{"ok":true}}' ;; *) echo '{"session":{"ok":false}}'; exit 1 ;; esac
"""


class Helper(unittest.TestCase):
    def run_helper(self, open_eps):
        d = Path(tempfile.mkdtemp())
        repo = d / "repo"
        (repo / "ops/scripts").mkdir(parents=True)
        (repo / "ops/e2e/vm").mkdir(parents=True)
        (repo / "ops/e2e/vm/joiner-goat-contexts.sh").write_text(HELPER.read_text())
        ident = repo / "ops/scripts/create-founder-identity.sh"
        ident.write_text(IDENTITY)
        ident.chmod(0o755)
        (d / "bin").mkdir()
        (d / "bin/goat").write_text(GOAT)
        (d / "bin/goat").chmod(0o755)
        calls = d / "calls.log"
        env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", CALLS=str(calls),
                   GOAT_PROFILE_DIR=str(d / "goat"), GOAT_OPEN=" ".join(open_eps))
        r = subprocess.run(["bash", str(repo / "ops/e2e/vm/joiner-goat-contexts.sh"), "zagros", "beta", "192.0.2.3"],
                           cwd=repo, env=env, capture_output=True, text=True)
        profile = lambda c: (d / "goat/contexts" / c / "profile.toml").read_text()
        return r, calls.read_text().splitlines(), profile

    def test_both_contexts_and_the_joining_sites_router(self):
        r, calls, profile = self.run_helper(["tls/192.0.2.2:7447", "tls/192.0.2.3:7447"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c for c in calls if not c.startswith("status")], ["zagros", "beta"])
        self.assertIn('router_endpoint = "tls/192.0.2.2:7447"', profile("zagros"))
        self.assertIn('router_endpoint = "tls/192.0.2.3:7447"', profile("beta"))
        self.assertIn('goatnet = "beta"', profile("beta"))
        self.assertIn("status beta tls/192.0.2.3:7447", calls)

    def test_no_session_at_the_joining_sites_router_stops(self):
        r, _, _ = self.run_helper(["tls/192.0.2.2:7447"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("192.0.2.3", r.stdout + r.stderr)


class HarnessRunsIt(unittest.TestCase):
    def test_before_the_joining_sites_phase_15_only(self):
        text = HARNESS.read_text()
        loop = text.index('step "join-$n"')
        line = next(l for l in text[loop - 1500:loop].splitlines() if "joiner-goat-contexts.sh" in l)
        self.assertIn('"$n" = 15', line)
        self.assertIn('"$NODE_SITE" = "$JSITE"', line)
        self.assertIn("joiner-goat-contexts.sh $NET $JSITE $NODE_ADDR", line)


if __name__ == "__main__":
    unittest.main()
