"""Offline tests of the relay's certbot Azure DNS-01 hook.

Sign-in, failure and concurrency controls for Azure DNS publication: no
network, every HTTP call is patched.

Run: python3 -m unittest tests/test_azure_dns01_hook.py -v
"""
import importlib.util
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dns_hook", ROOT / "ops/ansible/templates/certbot-azure-dns01-hook.py")
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

CFG = {
    "tenant_id": "tenant-fixture", "client_id": "client-fixture", "client_secret": "secret-fixture",
    "subscription_id": "fixture", "resource_group": "fixture", "zone_name": "example.org",
    "environment": "public",
}


class Config(unittest.TestCase):
    def load(self, cfg):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(cfg, fh)
        self.addCleanup(Path(fh.name).unlink)
        return hook.load_config(fh.name)

    def test_complete_config_loads_and_defaults_to_the_public_cloud(self):
        cfg = self.load({k: v for k, v in CFG.items() if k != "environment"})
        self.assertEqual(cfg["environment"], "public")

    def test_missing_values_are_named_never_printed(self):
        with self.assertRaises(hook.HookError) as err:
            self.load({**CFG, "client_secret": "", "tenant_id": " "})
        self.assertIn("tenant_id, client_secret", str(err.exception))
        self.assertNotIn("secret-fixture", str(err.exception))

    def test_unknown_cloud_refused(self):
        with self.assertRaises(hook.HookError):
            self.load({**CFG, "environment": "mars"})


class SignIn(unittest.TestCase):
    def test_client_credentials_for_the_arm_scope_of_each_cloud(self):
        for env, login, arm in (("public", "https://login.microsoftonline.com", "https://management.azure.com"),
                                ("usgovernment", "https://login.microsoftonline.us", "https://management.usgovcloudapi.net"),
                                ("china", "https://login.chinacloudapi.cn", "https://management.chinacloudapi.cn")):
            with patch.object(hook, "_post_form", return_value={"access_token": "tok"}) as post:
                self.assertEqual(hook.token({**CFG, "environment": env}), "tok")
            url, form = post.call_args.args
            self.assertEqual(url, login + "/tenant-fixture/oauth2/v2.0/token")
            self.assertEqual(form, {"grant_type": "client_credentials", "client_id": "client-fixture",
                                    "client_secret": "secret-fixture", "scope": arm + "/.default"})
            self.assertTrue(hook._zone_url({**CFG, "environment": env}).startswith(arm + "/subscriptions/"))

    def test_rejected_sign_in_names_the_client_not_the_secret(self):
        err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
        with patch.object(hook, "_post_form", side_effect=err):
            with self.assertRaises(hook.HookError) as caught:
                hook.token(CFG)
        self.assertIn("client-fixture", str(caught.exception))
        self.assertNotIn("secret-fixture", str(caught.exception))


class Updates(unittest.TestCase):
    def test_put_not_found_is_failure(self):
        with patch.object(hook, "_arm", side_effect=[(404, {}), (404, {})]):
            with self.assertRaises(hook.HookError):
                hook._update(CFG, "fixture", "_acme-challenge", lambda r: hook.add_value(r, "token"))

    def test_conflict_reloads_and_preserves_other_challenge(self):
        current = {"etag": "etag-2", "properties": {"TXTRecords": [{"value": ["other"]}]}}
        with patch.object(hook, "_arm", side_effect=[(404, {}), (412, {}), (200, current), (200, {})]) as arm:
            hook._update(CFG, "fixture", "_acme-challenge", lambda r: hook.add_value(r, "token"))
        write = arm.call_args_list[-1].args
        self.assertEqual(write[3]["properties"]["TXTRecords"], [{"value": ["other"]}, {"value": ["token"]}])
        self.assertEqual(write[4], {"If-Match": "etag-2"})

    def test_cleanup_missing_record_does_not_write(self):
        with patch.object(hook, "_arm", return_value=(404, {})) as arm:
            hook._update(CFG, "fixture", "_acme-challenge", lambda r: hook.remove_value(r, "token"))
        self.assertEqual(arm.call_count, 1)

    def test_challenge_names_relative_to_the_zone(self):
        self.assertEqual(hook.relative_name("example.org", "example.org"), "_acme-challenge")
        self.assertEqual(hook.relative_name("relay-1.zagros.example.org.", "example.org"), "_acme-challenge.relay-1.zagros")

    def test_outside_zone_refused(self):
        with self.assertRaises(hook.HookError):
            hook.relative_name("other.example.net", "example.org")


class Main(unittest.TestCase):
    def test_usage_and_failure_exit_codes(self):
        self.assertEqual(hook.main(["hook"]), 64)
        with patch.object(hook, "CONFIG_PATH", "/nonexistent/azure-dns01.json"), patch("sys.stderr", io.StringIO()):
            self.assertEqual(hook.main(["hook", "check"]), 1)


if __name__ == "__main__":
    unittest.main()
