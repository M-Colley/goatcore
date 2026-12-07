#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a single-host joining site declares its obs zone.

A joining site with no obs host of its own runs its Prometheus, Alertmanager and
obs exporters on its core node; join-node builds them there only when the site's
group_vars map its site_id to its DNS zone in obs_colocated_site_zones, which
obs.yml reads. The joining site's vars.yml, as the harness writes it, carries
that map."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


class JoinerObsZone(unittest.TestCase):
    def joiner_vars(self, write_classes):
        """The heredoc as the shell expands it: ${GOAT_ADMIN_REPL} is empty
        without --write-classes and founder.sh's goat_admin entry with it."""
        text = SCRIPT.read_text()
        m = re.search(r'cat > /tmp/joiner\.yml" <<EOF\n(.*?)\nEOF\n', text, re.S)
        self.assertIsNotNone(m, "the joining site's vars.yml heredoc")
        repl = re.search(r"\|\| GOAT_ADMIN_REPL='(.*?)'", text, re.S)
        self.assertIsNotNone(repl, "founder.sh's GOAT_ADMIN_REPL with --write-classes")
        body = m.group(1).replace("${GOAT_ADMIN_REPL}", repl.group(1) if write_classes else "")
        for k, v in (("$JSITE", "beta"), ("$JUP", "BETA"), ("$UPN", "ZAGROS"), ("$NET", "zagros"),
                     ("$NODE_ADDR", "192.0.2.3"), ("$zone", "zagros.example.org")):
            body = body.replace(k, v)
        return yaml.safe_load(body)

    def test_the_joiner_maps_its_site_id_to_its_zone(self):
        for write_classes in (False, True):
            with self.subTest(write_classes=write_classes):
                v = self.joiner_vars(write_classes)
                self.assertEqual(v.get("obs_colocated_site_zones"), {"beta": "zagros.example.org"}, v)
                self.assertEqual(v["obs_colocated_site_zones"][v["site_id"]], v["site_dns_zone"])
                names = [d["name"] for d in v["spock_mesh_databases"]]
                self.assertEqual(names, ["netbird", "goat_admin"] if write_classes else ["netbird"], names)


if __name__ == "__main__":
    unittest.main()
