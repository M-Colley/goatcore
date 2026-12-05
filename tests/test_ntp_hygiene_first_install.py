#!/usr/bin/env python3
"""On a first install, chrony never runs on the Ubuntu package's own time sources.

Ubuntu's chrony package starts chronyd as soon as it is installed, on the sources it
ships (/etc/chrony/sources.d/ubuntu-ntp-pools.sources: ntp.ubuntu.com and
ubuntu.pool.ntp.org). A site keeps its own time sources (ntp_hygiene_nts_sources, a
goatlite's lite.time_sources), and a site with no route out must not ask the vendor's
names at all: the zero-SaaS lab's judge counted the box asking them between the package
install and the role's own chrony.conf. So ops/ansible/roles/ntp-hygiene masks
chrony.service before a first install, renders chrony.conf, and only then unmasks and
starts it.

Run: python3 -m pytest tests/test_ntp_hygiene_first_install.py -v
"""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/ntp-hygiene"


def tasks():
    return yaml.safe_load((ROLE / "tasks/main.yml").read_text())


def index(ts, pred, what):
    found = [i for i, t in enumerate(ts) if pred(t)]
    assert len(found) == 1, f"one task {what}, found {len(found)}"
    return found[0]


def module(t, *names):
    for n in names:
        if n in t:
            return t[n] or {}
    return None


def systemd(t):
    return module(t, "ansible.builtin.systemd", "systemd", "ansible.builtin.systemd_service", "systemd_service")


class ChronyNeverRunsOnTheVendorSources(unittest.TestCase):
    def test_a_first_install_is_masked_before_the_package_and_unmasked_after_the_site_config(self):
        ts = tasks()
        install = index(ts, lambda t: (module(t, "ansible.builtin.apt", "apt") or {}).get("name") == "{{ ntp_hygiene_packages }}", "installing chrony")
        mask = index(ts, lambda t: (systemd(t) or {}).get("name") == "chrony" and (systemd(t) or {}).get("masked") is True, "masking chrony")
        conf = index(ts, lambda t: (module(t, "ansible.builtin.template", "template") or {}).get("dest") == "/etc/chrony/chrony.conf", "rendering chrony.conf")
        start = index(ts, lambda t: (systemd(t) or {}).get("name") == "chrony" and (systemd(t) or {}).get("state") == "started", "starting chrony")
        self.assertLess(mask, install, "chrony.service is masked before the package is installed, so its postinst cannot start it")
        self.assertLess(conf, start, "chrony starts only after the site's chrony.conf is written")
        self.assertIs(systemd(ts[start]).get("masked"), False, "the start unmasks chrony.service")

    def test_the_mask_is_only_for_a_first_install(self):
        # A host that already runs chrony keeps running it: masking it would stop its
        # clock discipline for the length of the role.
        ts = tasks()
        mask = index(ts, lambda t: (systemd(t) or {}).get("name") == "chrony" and (systemd(t) or {}).get("masked") is True, "masking chrony")
        when = ts[mask].get("when")
        self.assertTrue(when, "the mask runs only when chrony is not installed yet")

    def test_the_site_config_reads_no_vendor_source_directory(self):
        conf = (ROLE / "templates/chrony.conf.j2").read_text()
        self.assertNotIn("sourcedir", conf, "chrony.conf does not read /etc/chrony/sources.d, where the package's pools are")
        self.assertNotIn("ubuntu.pool.ntp.org", conf)


if __name__ == "__main__":
    unittest.main()
