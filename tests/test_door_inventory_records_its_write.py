"""A stand-up's phase 1 renders the door inventories (doors.ini,
doors-groupvars.ini) into the tree it runs from, and a joiner's phase 7 merges
its backend into the founder's relay alias inventory. Each write is recorded as
the stand-up's own (ops/scripts/lib/standup_written.py), so the source-of-record
check of the next play warns about it instead of refusing it (GB-064)."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gdi", ROOT / "ops/scripts/generate-door-inventory.py")
gdi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gdi)

REG = """doors:
  zagros:
    type: direct
    host: 192.0.2.10
    user: ops
    mgmt:
      - {name: mgmt-zagros-01, router_role: A, group: zagros_door_hosts, gv_group: zagros_hosts, landed: true}
"""


class DoorInventoryRecordsItsWrite(unittest.TestCase):
    def setUp(self):
        self.tree = pathlib.Path(tempfile.mkdtemp())
        inv = self.tree / "ops/ansible/inventory"
        inv.mkdir(parents=True)
        (inv / "doors.yaml").write_text(REG)
        (inv / "doors.ini").write_text("")
        (inv / "doors-groupvars.ini").write_text("")
        self.state = self.tree / "state"
        self.paths = mock.patch.multiple(gdi, REPO=self.tree, REG=inv / "doors.yaml",
                                         DOORS_INI=inv / "doors.ini", GROUPVARS_INI=inv / "doors-groupvars.ini",
                                         _PATHS={"doors_ini": inv / "doors.ini", "groupvars_ini": inv / "doors-groupvars.ini"})

    def recorded(self):
        try:
            return json.loads((self.state / "standup-written.json").read_text())
        except OSError:
            return {}

    def test_the_rendered_inventories_are_recorded_with_their_bytes(self):
        with self.paths, mock.patch.dict(os.environ, {"GOAT_STANDUP_STATE_DIR": str(self.state)}):
            self.assertEqual(gdi.run(["zagros"], False), 0)
        rec = self.recorded()
        for rel in ("ops/ansible/inventory/doors.ini", "ops/ansible/inventory/doors-groupvars.ini"):
            self.assertIn(rel, rec)
            self.assertIn("[zagros", (self.tree / rel).read_text())

    def test_check_mode_writes_and_records_nothing(self):
        with self.paths, mock.patch.dict(os.environ, {"GOAT_STANDUP_STATE_DIR": str(self.state)}):
            self.assertEqual(gdi.run(["zagros"], True), 1)
        self.assertEqual(self.recorded(), {})
        self.assertEqual((self.tree / "ops/ansible/inventory/doors.ini").read_text(), "")


class RecordFromTheCommandLine(unittest.TestCase):
    def test_a_play_records_a_file_it_wrote(self):
        tree = pathlib.Path(tempfile.mkdtemp())
        f = tree / "ops/ansible/inventory/zagros-goat-relay-alias.ini"
        f.parent.mkdir(parents=True)
        f.write_text("[x]\n")
        state = tree / "state"
        r = subprocess.run([sys.executable, str(ROOT / "ops/scripts/lib/standup_written.py"), "record", str(tree), str(f)],
                           env={**os.environ, "GOAT_STANDUP_STATE_DIR": str(state)}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = json.loads((state / "standup-written.json").read_text())
        self.assertIn("ops/ansible/inventory/zagros-goat-relay-alias.ini", rec)

    def test_the_relay_merge_play_records_the_alias_file_it_changed(self):
        play = (ROOT / "ops/ansible/relay-ingress-add-site.yml").read_text()
        self.assertIn("standup_written.py", play)
        self.assertIn("_alias_file", play.split("standup_written.py", 1)[1].split("- name:", 1)[0])


if __name__ == "__main__":
    unittest.main()
