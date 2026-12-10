"""The account seed runs the mgmt-host-bootstrap image its goatnet pins, or stops.

Phase 6 seeds the NetBird account with `docker compose run mgmt-host-bootstrap`.
The compose file used to fall back to ghcr.io/usareur-af/mgmt-host-bootstrap:latest
when no pin was set: whatever build was newest at that moment, never the same
twice, and on a site with no route out an image nothing had carried there.
The service now takes its image only from MGMT_HOST_BOOTSTRAP_IMAGE, which the
mgmt_host_bootstrap_image pin writes to .env, and compose stops naming that
variable when it is unset. The CI allowlists that excused the floating fallback
carry no entry for it.
"""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "ops/compose/mgmt-host/docker-compose.yml"


class BootstrapPinned(unittest.TestCase):
    def test_the_service_has_no_fallback_and_names_the_variable(self):
        svc = yaml.safe_load(COMPOSE.read_text())["services"]["mgmt-host-bootstrap"]
        self.assertRegex(svc["image"], r"^\$\{MGMT_HOST_BOOTSTRAP_IMAGE:\?[^}]*MGMT_HOST_BOOTSTRAP_IMAGE[^}]*\}$")

    def test_no_allowlist_excuses_a_floating_bootstrap_image(self):
        for gate in ("ops/ci/check-pin-compat.sh", "ops/ci/check-no-floating-image-pins.sh"):
            text = (ROOT / gate).read_text()
            entries = [line for line in text.splitlines()
                       if not line.lstrip().startswith("#") and re.search(r"mgmt.host.bootstrap", line)]
            self.assertEqual(entries, [], gate)

    def test_the_pin_reaches_the_env_file(self):
        pins = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())
        self.assertEqual(pins["components"]["mgmt-host-bootstrap"]["var"], "mgmt_host_bootstrap_image")
        env = (ROOT / "ops/ansible/tasks/mgmt-host-ceilings-env.yml").read_text()
        self.assertIn("{ key: MGMT_HOST_BOOTSTRAP_IMAGE, var: mgmt_host_bootstrap_image }", env)

    def test_the_run_on_demand_cli_claims_no_ledger_row(self):
        # The bootstrap CLI runs on demand (compose run --rm); no play deploys it or writes
        # its deploy-ledger row, so a ledger_component would leave goatbuilder status and the
        # deploy-ledgers-match-main acceptance row calling it pending on every stand-up.
        pins = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())
        self.assertIsNone(pins["components"]["mgmt-host-bootstrap"]["ledger_component"])


if __name__ == "__main__":
    unittest.main()
