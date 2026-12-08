"""The script side of parity-deploy.sh reads each line shape deploy-component.sh --dry-run prints.

Fed through `parity-deploy.sh --parse-script-dry-run`, which runs the same parser the gate runs.
"""
import os
import subprocess
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parity-deploy.sh")
PREFLIGHT = "(cd ops/ansible && ../scripts/with-aws goat-deploy -- ../scripts/ansible-preflight.sh -i inventory/mgmt-hosts.ini"


def facts(*lines):
    r = subprocess.run([SCRIPT, "--parse-script-dry-run"], input="".join(f"    {l}\n" for l in lines),
                       capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


class ThenPlayTarget(unittest.TestCase):
    # deploy-component.sh: note "DRY: then $THEN_PLAY: (... -e target=$G${LIMIT[*]:+ ${LIMIT[*]}}) > $THEN_LOG"

    def test_group_target_stops_at_the_closing_paren(self):
        line = f"DRY: then traefik-acme.yml: {PREFLIGHT} traefik-acme.yml -e target=zagros_hosts) > /tmp/goat-deploy-then.log"
        self.assertEqual(facts(line), ["then zagros_hosts traefik-acme.yml"])

    def test_node_limit_after_the_target(self):
        line = (f"DRY: then lan-traefik-routes.yml: {PREFLIGHT} lan-traefik-routes.yml -e target=zagros_hosts "
                f"-l zagros-01-core) > /tmp/goat-deploy-then.log")
        self.assertEqual(facts(line), ["then zagros_hosts lan-traefik-routes.yml"])


if __name__ == "__main__":
    unittest.main()
