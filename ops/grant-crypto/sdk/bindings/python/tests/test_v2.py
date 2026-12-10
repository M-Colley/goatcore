"""Suite v2 (v2-x25519-mlkem768, X-Wing): a member given its hybrid key opens its
v2 slot, against the bundle the Go reference writes."""

from __future__ import annotations

import base64
import json
import unittest

import grant_crypto as gc

from _support import load_v2_fixture


def _parts():
    f = load_v2_fixture()
    return (
        f,
        base64.b64decode(f["hybrid_seed"]),
        base64.b64decode(f["classic_p256_scalar"]),
        json.dumps(f["bundle"]).encode(),
    )


class SuiteV2(unittest.TestCase):
    def test_both_members_of_a_mixed_bundle_open_both_envelopes(self):
        f, seed, scalar, bundle = _parts()
        for member, hybrid in (("classic", False), ("hybrid", True)):
            # The hybrid member has no P-256 key of its own in the fixture; the
            # classic scalar stands in (a v2 slot never uses it).
            with gc.Identity(member, scalar) as ident, gc.KeyStore() as ks:
                if hybrid:
                    ident.set_hybrid(seed)
                self.assertTrue(ks.admit(ident, bundle))
                for env in ("envelope_v1", "envelope_v2"):
                    pt = ks.open(f["keyexpr"], json.dumps(f[env]).encode())
                    self.assertEqual(pt, f["plaintext"].encode(), f"{member} {env}")

    def test_a_v2_slot_without_the_hybrid_key_does_not_open(self):
        _f, _seed, scalar, bundle = _parts()
        with gc.Identity("hybrid", scalar) as ident, gc.KeyStore() as ks:
            with self.assertRaises(gc.UnwrapError):
                ks.admit(ident, bundle)

    def test_the_hybrid_member_acquires_and_seals(self):
        f, seed, scalar, bundle = _parts()
        with gc.Identity("hybrid", scalar) as ident:
            ident.set_hybrid(seed)
            sk = gc.StreamKey.acquire(b"[" + bundle + b"]", "fixture-rs", ident)
            try:
                env = sk.seal(f["keyexpr"], b"sealed by a hybrid member")
            finally:
                sk.close()
        with gc.Identity("classic", scalar) as classic, gc.KeyStore() as ks:
            self.assertTrue(ks.admit(classic, bundle))
            self.assertEqual(ks.open(f["keyexpr"], env), b"sealed by a hybrid member")

    def test_set_hybrid_checks_the_seed_length(self):
        _f, _seed, scalar, _bundle = _parts()
        with gc.Identity("hybrid", scalar) as ident:
            with self.assertRaises(gc.MalformedError):
                ident.set_hybrid(b"\x00" * 31)


if __name__ == "__main__":
    unittest.main()
