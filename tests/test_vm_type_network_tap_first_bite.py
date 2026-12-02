"""ops/e2e/vm/types/network-tap.sh: first-bite on the listening tap (gate J20).

While the machine listens, goatbuilder deploy installs first-bite's release on the tap's
group, a heartbeat sent on the link from a far end is decoded, and the tap still sends
nothing and holds to its declaration.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/network-tap.sh"


class FirstBiteOnTheTap(unittest.TestCase):
    src = TYPE.read_text()

    def order(self):
        return [m.group(1) for m in re.finditer(r"^\s*step ([a-z0-9-]+) ", self.src, re.M)]

    def test_first_bite_is_deployed_to_the_tap_group_after_the_intent_is_signed(self):
        o = self.order()
        self.assertLess(o.index("declared-listen"), o.index("intent-signed"))
        self.assertLess(o.index("intent-signed"), o.index("first-bite-deployed"))
        self.assertIn('-- "$GB" --yes deploy --env "$ENV" --component first-bite --group "$GROUP" --node "$NODE"', self.src)

    def test_the_heartbeat_comes_from_the_link_and_is_decoded(self):
        self.assertIn("--from 1a --port 40100 --payload 01000c4b5837000001518060", self.src)
        line = next(l for l in self.src.splitlines() if l.strip().startswith("step first-bite-decodes-the-link "))
        self.assertIn('\'"message_type":"Heartbeat"\'', line)

    def test_the_tap_is_as_it_was_with_first_bite_on_it(self):
        o = self.order()
        for after in ("listen-with-first-bite-sends-nothing", "goatrope-check-with-first-bite", "doctor-live-listen-with-first-bite"):
            self.assertLess(o.index("first-bite-decodes-the-link"), o.index(after))
            self.assertLess(o.index(after), o.index("listen-tap-stopped"))

    def test_first_bite_captures_on_a_tap_port_only_while_listening(self):
        listen = self.src.split('TAP_LISTEN="', 1)[1].split('"\n', 1)[0]
        inline = self.src.split('TAP_INLINE="', 1)[1].split('"\n', 1)[0]
        self.assertIn("first_bite_interface: tap0", listen)
        self.assertNotIn("first_bite", inline)


if __name__ == "__main__":
    unittest.main()
