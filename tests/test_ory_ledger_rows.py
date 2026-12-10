"""Each Ory image the pins carry has its own rollback-ledger row.

goatbuilder status, diff and the converger read a component's newest row from
/var/lib/goat/<ledger_component>/deploy-history.jsonl, keyed by the component's
`ledger_component` in ops/pins/fleet-pins.yaml, and compare its ref with the
component's pin. The ory role (ory-deploy.yml) deploys three pinned images:
the Kratos server, the Hydra server and the consent UI. When Kratos and Hydra
named the consent UI's ledger, the newest row there was the consent UI's image,
so status read Kratos and Hydra as unconverged against a row that never named
them.

Checked, for every pinned component whose image variable the ory role uses
(outside its meta):
  - its ledger_component is its own (no two of them share one);
  - the ory role's meta declares a rollback-ledger dependency for that ledger
    whose rollback_ref is the component's pinned variable.

Run: python3 -m pytest tests/test_ory_ledger_rows.py
"""
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "ops/pins/fleet-pins.yaml"
ROLE = ROOT / "ops/ansible/roles/ory"
META = ROLE / "meta/main.yml"


def ory_components():
    """Pinned components whose image variable the ory role's files use (meta aside)."""
    text = "\n".join(f.read_text() for f in ROLE.rglob("*")
                     if f.is_file() and f != META and f.suffix in {".yml", ".yaml", ".j2"})
    comps = yaml.safe_load(PINS.read_text())["components"]
    items = comps.items() if isinstance(comps, dict) else ((c["name"], c) for c in comps)
    return {name: c for name, c in items if c.get("var") and c["var"] in text}


def ledger_refs():
    """ledger component -> rollback_refs the ory role's meta records in it."""
    out = {}
    for dep in yaml.safe_load(META.read_text()).get("dependencies") or []:
        if isinstance(dep, dict) and dep.get("role") == "rollback-ledger":
            v = dep.get("vars") or {}
            out.setdefault(v.get("rollback_component"), set()).add(v.get("rollback_ref"))
    return out


class OryLedgerRows(unittest.TestCase):
    def test_the_ory_role_deploys_kratos_hydra_and_the_consent_ui(self):
        self.assertEqual(set(ory_components()), {"ory-kratos", "ory-hydra", "kratos-selfservice-ui"})

    def test_no_two_ory_components_share_a_ledger(self):
        ledgers = [c.get("ledger_component") for c in ory_components().values()]
        self.assertNotIn(None, ledgers)
        self.assertEqual(len(ledgers), len(set(ledgers)), ledgers)

    def test_each_ledger_records_its_own_components_image(self):
        refs = ledger_refs()
        for name, c in ory_components().items():
            with self.subTest(component=name):
                self.assertEqual(refs.get(c["ledger_component"]), {"{{ %s }}" % c["var"]},
                                 f"{name}: ledger {c['ledger_component']} records {refs.get(c['ledger_component'])}")


if __name__ == "__main__":
    unittest.main()
