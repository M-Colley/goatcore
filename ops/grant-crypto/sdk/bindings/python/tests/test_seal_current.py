"""The current-generation seal guard through the binding: a held stream key
seals while its generation is the newest visible, and refuses with
SupersededError, sealing and counting nothing, once a newer generation of its
release set is visible or its own generation is not in the view."""

from __future__ import annotations

import json
import unittest

import grant_crypto as gc

from _support import base_fixture


def _at(bundle: dict, rs: str, gen: int) -> dict:
    """The committed base bundle with its release set and generation replaced.
    The signature no longer matches, which the guard does not read: it judges by
    release set and generation only (the C ABI tests use really signed
    generations with different audiences)."""
    return {**bundle, "rs": rs, "gen": gen}


def _arr(*bundles: dict) -> bytes:
    return json.dumps(list(bundles)).encode()


class SealCurrent(unittest.TestCase):
    def test_a_superseded_key_refuses_to_seal(self):
        member_id, scalar, bundle_json, keyexpr, rs = base_fixture()
        base = json.loads(bundle_json)
        gen = base["gen"]
        with gc.Identity(member_id, scalar) as ident:
            with gc.StreamKey.acquire(_arr(base), rs, ident) as sk:
                envelope = sk.seal_current(keyexpr, b"before", _arr(base))
                with gc.KeyStore() as ks:
                    self.assertTrue(ks.admit(ident, bundle_json))
                    self.assertEqual(ks.open(keyexpr, envelope), b"before")

                before = sk.remaining
                views = {
                    "a newer generation is visible": _arr(base, _at(base, rs, gen + 1)),
                    "an empty view": b"[]",
                    "only another release set": _arr(_at(base, "another-set", gen)),
                    "only an older generation": _arr(_at(base, rs, gen - 1)),
                }
                for name, view in views.items():
                    with self.subTest(name), self.assertRaises(gc.SupersededError) as ctx:
                        sk.seal_current(keyexpr, b"after", view)
                    self.assertEqual(ctx.exception.code, -8)
                with self.assertRaises(gc.MalformedError):
                    sk.seal_current(keyexpr, b"after", b"{not json")
                with self.assertRaises(TypeError):
                    sk.seal_current(keyexpr, b"after", None)
                self.assertEqual(sk.remaining, before, "a refused seal counts nothing")

                # Another release set's newer generation does not supersede this key.
                sk.seal_current(
                    keyexpr, b"after", _arr(base, _at(base, "another-set", gen + 5))
                )


if __name__ == "__main__":
    unittest.main()
