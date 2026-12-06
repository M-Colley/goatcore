#!/usr/bin/env python3
"""`goatbuilder explain` names why the NetBird dashboard answers "Token invalid".

After a sign-in at the identity service, every NetBird management call can answer
401 `Token invalid` while the identity service publishes its keys correctly.
management-a validates each token against the keys at the issuer's jwks URL. It
logs one failed fetch at start, and after that it logs only that no key matched,
because NetBird logs a failed key refresh at debug level. On a LAN goatnet the
usual cause is that management-a has no SSL_CERT_FILE, so it cannot trust the
goatnet's own certificate on that fetch. Without a catalog entry, explain answers
"not recognised" for each of these lines.

Run: python3 -m pytest tests/test_explain_names_a_dashboard_token_invalid.py
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops/errors"))
import catalog_files  # noqa: E402

# What a person sees, in the browser and in `docker logs management-a`.
SEEN = [
    "Request failed with status code 401 Error: Token invalid",
    "getPublicKey error: unable to find appropriate key",
    'could not get keys from location: Get "https://oauth2.zagros.zagros.lan/.well-known/jwks.json": '
    "read tcp 172.18.0.2:40520->172.17.0.1:443: read: connection reset by peer, "
    "it will try again on the next http request",
]


def entries():
    doc = catalog_files.load(str(ROOT))
    return doc["entries"] if isinstance(doc, dict) else doc


class Explain(unittest.TestCase):
    def matching(self, text):
        return [e for e in entries() if any(re.search(m, text) for m in e.get("matches") or [])]

    def test_each_line_is_recognised_by_one_entry(self):
        for text in SEEN:
            with self.subTest(text=text[:40]):
                found = self.matching(text)
                self.assertEqual(len(found), 1, f"{text!r} matched {[e['code'] for e in found]}")
                self.assertEqual(found[0]["code"], "X-NETBIRD-004")

    def test_the_fix_reads_the_trust_and_reruns_the_routes_phase(self):
        entry = self.matching(SEEN[1])[0]
        fixes = " ".join(entry["fixes"])
        self.assertIn("SSL_CERT_FILE", fixes)
        self.assertIn("--from 10 --to 10", fixes)
        self.assertNotIn("printenv", fixes)


if __name__ == "__main__":
    unittest.main()
