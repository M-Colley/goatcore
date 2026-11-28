"""The obs hosts' dead-man URL may name a variable of their own group that a
stand-up's phase 8 records as a literal (relay_health_mesh_ip). The placement
is judged from that address, not called same-site because the URL holds a
variable."""
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gv", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gv)


class Placement(unittest.TestCase):
    def tree(self, obs_vars, off_site=True):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "gv/x_obs_hosts").mkdir(parents=True)
        (d / "gv/x_relay_health").mkdir(parents=True)
        (d / "inv").mkdir()
        (d / "gv/x_obs_hosts/vars.yml").write_text(obs_vars)
        (d / "gv/x_relay_health/vars.yml").write_text(
            "deadman_watch_enabled: true\n" + ("deadman_watch_off_site: true\n" if off_site else ""))
        (d / "inv/x-relay-health.ini").write_text("[x_relay_health]\nbox ansible_host=i-0abc mesh_ip_a=100.127.0.9\n")
        return gv._deadman_placement(d / "gv/x_obs_hosts", d / "gv", d / "inv")

    URL = 'deadman_webhook_url: "http://{{ relay_health_mesh_ip }}:9099/{{ inventory_hostname }}"\n'

    def test_the_groups_own_recorded_address_is_read(self):
        self.assertEqual(self.tree(self.URL + 'relay_health_mesh_ip: "100.127.0.9"\n'), "off-site")

    def test_a_watcher_group_not_declared_off_site_is_same_site(self):
        self.assertEqual(self.tree(self.URL + 'relay_health_mesh_ip: "100.127.0.9"\n', off_site=False), "same-site")

    def test_an_unrecorded_variable_is_still_same_site(self):
        self.assertEqual(self.tree(self.URL), "same-site")
        self.assertEqual(self.tree(self.URL + "relay_health_mesh_ip: TBD_RELAY_HEALTH_MESH_IP\n"), "same-site")

    def test_a_literal_url_is_unchanged(self):
        self.assertEqual(self.tree('deadman_webhook_url: "http://100.127.0.9:9099/x"\n'), "off-site")


if __name__ == "__main__":
    unittest.main()
