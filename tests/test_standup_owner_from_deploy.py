#!/usr/bin/env python3
"""A grown goatnet's bootstrap owner is deploy.owner when OWNER_EMAIL is not exported.

`goatbuilder grow` writes the goatlite's administrator as deploy.owner in
ops/goatbuilder/goatbuilder.yaml. goat-standup.sh plans the bootstrap phases (5
and 6) with that address when OWNER_EMAIL is unset, as it plans a goatlite's
lite.admin, so phase 1's input scan (standup-required-inputs.py, which reads
goat-standup.sh --plan) finds nothing missing. An exported OWNER_EMAIL still
wins. With neither, the scan refuses OWNER_EMAIL (GB-060) and names both places
to supply it."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/goat-standup.sh"
SCAN = ROOT / "ops/scripts/standup-required-inputs.py"
OWNER = "admin@example.org"


def owner_block():
    text = SCRIPT.read_text()
    block = text[text.index('OWNER_EMAIL_STANDUP="\\$OWNER_EMAIL"'):]
    end = 'OWNER_EMAIL_PH11="$OWNER_EMAIL_ARG"; fi\n'
    return block[:block.index(end) + len(end)]


class OwnerFromDeploy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / "ops/goatbuilder").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def declare(self, owner):
        deploy = f"deploy:\n  owner: {owner}\n" if owner else "deploy:\n  cloud: none\n"
        (self.repo / "ops/goatbuilder/goatbuilder.yaml").write_text(
            "schema: goatbuilder/v1\npreset: full\n" + deploy)

    def planned(self, env_owner=None):
        """The owner word goat-standup.sh puts on the bootstrap phases of a full
        (not lite) plan, and the address it exports for printenv to read."""
        prog = "\n".join(["set -eu", f"REPO='{self.repo}'; LITE=0", owner_block(),
                          'printf "%s\\n%s\\n" "$OWNER_EMAIL_ARG" "${GOAT_BOOTSTRAP_OWNER_EMAIL:-}"'])
        env = {k: v for k, v in os.environ.items() if k not in ("OWNER_EMAIL", "GOAT_BOOTSTRAP_OWNER_EMAIL")}
        if env_owner:
            env["OWNER_EMAIL"] = env_owner
        out = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, env=env, check=True).stdout
        return out.splitlines()

    def scan(self, word):
        """Phase 1's input scan on a phase 5 line carrying that owner word, with no
        OWNER_EMAIL in the environment."""
        plan = self.repo / "plan.txt"
        plan.write_text("=== Phase 5 [A] mgmt-stack ===\n"
                        f"    cd ops/ansible && ansible-playbook site-bootstrap.yml -e bootstrap_owner_email={word}\n")
        empty = self.repo / "ansible"
        empty.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k != "OWNER_EMAIL"}
        return subprocess.run(["python3", str(SCAN), "zagros", "--plan-file", str(plan), "--ansible-dir", str(empty),
                               "--no-secrets", "--to", "11"], capture_output=True, text=True, env=env)

    def test_a_declared_deploy_owner_is_the_owner_without_owner_email(self):
        self.declare(OWNER)
        word, exported = self.planned()
        self.assertEqual(word, '"$(printenv GOAT_BOOTSTRAP_OWNER_EMAIL)"')
        self.assertEqual(exported, OWNER)

    def test_an_exported_owner_email_wins_over_deploy_owner(self):
        self.declare(OWNER)
        word, exported = self.planned(env_owner="someone.else@example.org")
        self.assertEqual(word, '"$OWNER_EMAIL"')
        self.assertEqual(exported, "")

    def test_a_grown_config_with_deploy_owner_passes_phase_1s_input_scan(self):
        self.declare(OWNER)
        word, _ = self.planned()
        p = self.scan(word)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("OWNER_EMAIL", p.stdout)

    def test_with_neither_the_scan_refuses_owner_email_and_names_both_places(self):
        self.declare(None)
        word, exported = self.planned()
        self.assertEqual((word, exported), ('"$OWNER_EMAIL"', ""))
        p = self.scan(word)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        line = next(l for l in p.stdout.splitlines() if "OWNER_EMAIL is required and not set" in l)
        self.assertIn("export OWNER_EMAIL", line)
        self.assertIn("deploy.owner in ops/goatbuilder/goatbuilder.yaml", line)


if __name__ == "__main__":
    unittest.main()
