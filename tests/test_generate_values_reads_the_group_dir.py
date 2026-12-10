#!/usr/bin/env python3
"""ops/validation/generate-values.py reads a site's group_vars directory the way
Ansible does: every vars file, in lexical order, a later value winning.

It read vars.yml alone, so a value set in a sibling file was honoured by the plays
and ignored by the checks: a goatlite whose vars.yml says has_breakglass_node: false
and a later file says true had its break-glass mesh row read not applicable."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_values", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gv
spec.loader.exec_module(gv)


class ReadsTheGroupDirectory(unittest.TestCase):
    def values(self, files):
        d = Path(tempfile.mkdtemp())
        g = d / "group_vars/zagros_hosts"
        g.mkdir(parents=True)
        for name, text in files.items():
            (g / name).write_text(text)
        inv = d / "inventory/mgmt-hosts.ini"
        inv.parent.mkdir(parents=True)
        inv.write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=192.0.2.10\n")
        return gv.generate("zagros", gv_dir=g, inv_path=inv)

    def test_a_later_file_wins_over_vars_yml(self):
        v = self.values({"vars.yml": "site_id: zagros\nhas_breakglass_node: false\n",
                         "zz-site.yml": "has_breakglass_node: true\n"})
        self.assertIs(v["has_breakglass_node"], True)

    def test_a_value_only_in_a_sibling_file_is_read(self):
        v = self.values({"vars.yml": "site_id: zagros\nsite_dns_zone: zagros.lan\n",
                         "lan.yml": "dashboard_cert_delivery_mode: file\n"})
        self.assertEqual(v["curl_ca_opt"], "--cacert /etc/zagros-ca/root-cert.pem")

    def test_files_load_in_lexical_order(self):
        v = self.values({"vars.yml": "site_id: zagros\n", "a.yml": "has_obs_host: true\n", "b.yml": "has_obs_host: false\n"})
        self.assertIs(v["has_obs_host"], False)

    def test_a_repeated_key_takes_its_last_value(self):
        v = self.values({"vars.yml": "site_id: zagros\nhas_obs_host: false\nhas_obs_host: true\n"})
        self.assertIs(v["has_obs_host"], True)

    def test_a_break_glass_groups_file_does_not_replace_the_sites_values(self):
        # The break-glass block read each of the break-glass group's vars files into
        # the same name as the site's text, so every value read after it came from
        # that file: a goatlite with a break-glass machine read goatlite false and no
        # CA option, and two founder rows failed at its join's phase 15 (measured).
        d = Path(tempfile.mkdtemp())
        g = d / "group_vars/zagros_hosts"
        g.mkdir(parents=True)
        (g / "vars.yml").write_text('site_id: zagros\nsite_dns_zone: zagros.lan\ngoatlite_host: "192.0.2.10"\n'
                                    "dashboard_cert_delivery_mode: file\nhas_breakglass_node: true\n")
        bg = d / "group_vars/zagros_breakglass_hosts"
        bg.mkdir(parents=True)
        (bg / "vars.yml").write_text("breakglass_oob_interface: oob0\nnetbird_version: \"0.75.1\"\n")
        inv = d / "inventory/mgmt-hosts.ini"
        inv.parent.mkdir(parents=True)
        inv.write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=192.0.2.10\n")
        (d / "inventory/zagros-breakglass-nodes.ini").write_text("[zagros_breakglass_hosts]\nzagros-bg-1 ansible_host=192.0.2.15\n")
        saved = gv.INV
        gv.INV = inv
        try:
            v = gv.generate("zagros", gv_dir=g, inv_path=inv)
        finally:
            gv.INV = saved
        self.assertEqual(v.get("breakglass_oob_interface"), "oob0", "the break-glass group's own value is read")
        self.assertIs(v["goatlite"], True)
        self.assertTrue(v["curl_ca_opt"].startswith("--cacert /etc/zagros-ca/root-cert.pem"), v["curl_ca_opt"])

    def test_a_file_that_is_not_vars_is_not_read(self):
        v = self.values({"vars.yml": "site_id: zagros\nhas_obs_host: false\n", "notes.txt": "has_obs_host: true\n"})
        self.assertIs(v["has_obs_host"], False)


if __name__ == "__main__":
    unittest.main()
