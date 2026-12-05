#!/usr/bin/env python3
"""generate-values.py asks no outside resolver on a run with no route out.

It finds a goatnet's public relay tier by asking the public resolver 1.1.1.1, then the
system resolver, for the enrollment apex's A records (`_relay_public_ips`). On a site
with no route out (GOAT_DEPLOY_OFFLINE=1, as goatbuilder --offline and the zero-SaaS lab
set it) the zero-SaaS lab's judge counts a question to 1.1.1.1 as outside traffic. So
offline it asks only the system resolver, which on such a site is the site's own DNS: the
apex still resolves to the box, and the rows that read relay_public_ips still run.

Run: python3 -m pytest tests/test_generate_values_asks_no_public_resolver_offline.py -v
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_values", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gv
spec.loader.exec_module(gv)


class RelayLookup(unittest.TestCase):
    def lookup(self, offline):
        env = dict(os.environ)
        env.pop("GOAT_DEPLOY_OFFLINE", None)
        if offline:
            env["GOAT_DEPLOY_OFFLINE"] = "1"
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch("subprocess.run") as run, \
             mock.patch("socket.getaddrinfo", return_value=[]) as gai, \
             mock.patch("shutil.which", return_value="/usr/bin/dig"):
            run.return_value = mock.Mock(stdout="192.0.2.7\n")
            gai.return_value = [(2, 1, 6, "", ("10.88.0.2", 443))]
            got = gv._relay_public_ips("zagros.example.org")
        return got, run, gai

    def test_offline_only_the_site_resolver_is_asked(self):
        got, run, gai = self.lookup(offline=True)
        self.assertEqual(got, ["10.88.0.2"])
        run.assert_not_called()
        gai.assert_called_once()

    def test_online_the_public_resolver_is_asked(self):
        got, run, _ = self.lookup(offline=False)
        self.assertEqual(got, ["192.0.2.7"])
        self.assertIn("@1.1.1.1", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
