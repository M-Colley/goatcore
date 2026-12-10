"""The one rule for which CA key phase 8 signs with (ca_key_source.py), read
by phase 8 (mint-peering-leaves.sh) and by both of plan's checks
(preflight.py's inputs, preflight_live.check_signing_ca). No key is opened."""
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ca_key_source  # noqa: E402


class Phase8CaKey(unittest.TestCase):
    def test_a_key_file_wins(self):
        self.assertEqual(ca_key_source.phase8_ca_key("/k.pem", "/k.age", ""), ("file", "/k.pem"))
        self.assertEqual(ca_key_source.phase8_ca_key("/k.pem", "/k.age", "1"), ("file", "/k.pem"))

    def test_the_age_key_only_with_the_opt_in(self):
        self.assertEqual(ca_key_source.phase8_ca_key("", "/k.age", "1"), ("age", "/k.age"))
        for not_in in ("", "0", "true", "yes", None):
            self.assertEqual(ca_key_source.phase8_ca_key("", "/k.age", not_in), ("age-not-opted-in", "/k.age"),
                             not_in)

    def test_no_key(self):
        self.assertEqual(ca_key_source.phase8_ca_key("", "", "1"), ("none", ""))
        self.assertEqual(ca_key_source.phase8_ca_key(None, None, None), ("none", ""))

    def test_from_the_environment(self):
        env = {"FED_CA_KEY_AGE": "/k.age", "FED_CA_KEY_FROM_AGE": "1"}
        self.assertEqual(ca_key_source.from_env(env), ("age", "/k.age"))
        self.assertEqual(ca_key_source.from_env({"FED_CA_KEY_AGE": "/k.age"}), ("age-not-opted-in", "/k.age"))

    def test_the_command_phase_8_calls(self):
        def kind(*argv):
            r = subprocess.run([sys.executable, str(HERE / "ca_key_source.py"), *argv],
                               capture_output=True, text=True, check=True)
            return r.stdout.strip()
        self.assertEqual(kind("", "/k.age", "1"), "age")
        self.assertEqual(kind("", "/k.age", "0"), "age-not-opted-in")
        self.assertEqual(kind("/k.pem", "/k.age", "0"), "file")
        self.assertEqual(kind("", "", ""), "none")

    def test_the_opt_in_is_named_both_ways(self):
        self.assertIn("goat_federation_ca_key_from_age: true", ca_key_source.OPT_IN)
        self.assertIn("FED_CA_KEY_FROM_AGE=1", ca_key_source.OPT_IN)


class PhaseEightCallsTheRule(unittest.TestCase):
    def test_mint_peering_leaves_reads_the_rule_not_its_own(self):
        text = (HERE / "mint-peering-leaves.sh").read_text()
        self.assertIn("ca_key_source.py", text)
        self.assertNotIn('[ "$FROM_AGE" = 1 ]', text)
        self.assertNotIn('[ "$FROM_AGE" != 1 ]', text)


if __name__ == "__main__":
    unittest.main()
