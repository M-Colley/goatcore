"""`netbird-service-identities.py <goatnet> --forget-stored <goatnet>` empties
each identity's stored token and proves it is empty before it says done. A
goatnet taken back to its baseline otherwise leaves the old account's tokens
where the next stand-up reads them as present."""
import importlib.util
import json
import pathlib
import subprocess
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("si", ROOT / "ops/scripts/netbird-service-identities.py")
si = importlib.util.module_from_spec(spec)
spec.loader.exec_module(si)

SPEC = {si.ITEM_STORE: {"vault": "v", "account": "a"}}
IDENT = {si.ITEM_STORE: {"item": "{site}-thing", "field": "token"}}


class Store:
    """A stand-in `op`: one item with one field; records each call's verb."""
    def __init__(self, value, edit_rc=0, sticky=False, exists=True):
        self.value, self.edit_rc, self.sticky, self.exists, self.calls = value, edit_rc, sticky, exists, []

    def __call__(self, argv, **kw):
        assert "timeout" in kw and kw.get("stdin") == subprocess.DEVNULL, "every call is bounded and reads nothing"
        verb = argv[argv.index("item") + 1]
        self.calls.append(verb)
        if verb == "get":
            if not self.exists:
                return subprocess.CompletedProcess(argv, 1, "", "isn't an item")
            return subprocess.CompletedProcess(argv, 0, json.dumps({"fields": [{"label": "token", "value": self.value}]}), "")
        assert argv[-1] == "token[delete]", argv
        if self.edit_rc == 0 and not self.sticky:
            self.value = ""
        return subprocess.CompletedProcess(argv, self.edit_rc, "", "")


def forget(store):
    with patch.object(si.subprocess, "run", side_effect=store):
        return si.empty_stored_field(SPEC, IDENT, "zagros")


class Forget(unittest.TestCase):
    def test_a_held_value_is_cleared_and_read_back_empty(self):
        s = Store("old-token")
        self.assertEqual(forget(s), (True, "cleared"))
        self.assertEqual(s.calls, ["get", "edit", "get"], "the second read is the proof")

    def test_an_empty_field_and_a_missing_item_change_nothing(self):
        s = Store("")
        self.assertEqual(forget(s), (True, "already empty"))
        self.assertEqual(s.calls, ["get"])
        self.assertEqual(forget(Store("x", exists=False)), (True, "no item"))

    def test_a_refused_edit_is_not_done(self):
        ok, state = forget(Store("old-token", edit_rc=1))
        self.assertFalse(ok)
        self.assertIn("NOT cleared", state)

    def test_a_value_still_there_after_the_edit_is_not_done(self):
        ok, state = forget(Store("old-token", sticky=True))
        self.assertFalse(ok)
        self.assertIn("still holds a value", state)

    def test_a_store_that_does_not_answer_is_not_done_and_no_value_is_printed(self):
        def hang(argv, **kw):
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        with patch.object(si.subprocess, "run", side_effect=hang):
            ok, state = si.empty_stored_field(SPEC, IDENT, "zagros")
        self.assertFalse(ok)
        self.assertIn("did not answer", state)

    def test_no_state_text_ever_carries_the_value(self):
        for s in (Store("old-token"), Store("old-token", edit_rc=1), Store("old-token", sticky=True)):
            self.assertNotIn("old-token", forget(s)[1])

    def test_the_goatnets_name_must_be_repeated(self):
        src = (ROOT / "ops/scripts/netbird-service-identities.py").read_text()
        self.assertIn("if a.forget_stored != a.goatnet:", src)
        self.assertIn('print("done: every stored token of this goatnet is empty.")', src)


if __name__ == "__main__":
    unittest.main()
