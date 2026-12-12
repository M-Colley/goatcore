"""settings-authz-rejection.sh renders the current identity schema template.

The live Kratos test (ops/ansible/roles/ory/tests/settings-authz-rejection.sh)
boots Kratos on the schema it renders. These checks run its renderer alone
(--render-only, no Docker) on the template as it is in the tree, so a new
conditional in the template fails here and not only inside the Docker step.
"""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ansible/roles/ory/tests/settings-authz-rejection.sh"


def render(authz: str) -> dict:
    out = subprocess.run(["bash", str(SCRIPT), "--render-only", authz],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def traits(schema: dict) -> dict:
    return schema["properties"]["traits"]["properties"]


class SettingsAuthzRender(unittest.TestCase):
    def test_authz_in_metadata_leaves_no_self_editable_authorization_trait(self):
        t = traits(render("true"))
        self.assertIn("email", t)
        for name in ("groups", "org", "aff", "vendor"):
            self.assertNotIn(name, t)

    def test_without_it_the_groups_trait_is_self_editable(self):
        t = traits(render("false"))
        self.assertIn("groups", t)
        self.assertNotIn("vendor", t)  # ory_site_vendor_trait_compat is off in this test

    def test_the_template_defaults_apply_to_what_the_test_does_not_set(self):
        # ory_self_service_recovery defaults to true and ory_kratos_passwordless
        # to false, so the email trait keeps its recovery block.
        email = traits(render("true"))["email"]
        self.assertEqual(email["ory.sh/kratos"]["recovery"], {"via": "email"})

    def test_an_unknown_flag_value_is_refused(self):
        r = subprocess.run(["bash", str(SCRIPT), "--render-only", "maybe"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
