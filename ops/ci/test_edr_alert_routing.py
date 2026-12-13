"""Endpoint detection pages reach a person through the rendered Alertmanager config.

The alerts (ops/compose/goat-obs/prometheus/rules/endpoint-detection.yml, ADR
1338) page on an active rule's high or critical finding and on a host whose
goat-edr has stopped writing its metrics. This test renders the obs-host
role's alertmanager.yml.j2, and its copy in the observability role, under every
PagerDuty/ntfy setting and follows each alert, with the labels its rule sets,
through the routing tree and the inhibit rules as Alertmanager would.
"""
from itertools import product
from pathlib import Path
import unittest

import yaml

from test_spock_ceiling_refused_routing import matches, render, route_for

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "ops/compose/goat-obs/prometheus/rules/endpoint-detection.yml"
ROLE_DEFAULTS = ROOT / "ops/ansible/roles/obs-host/defaults/main.yml"
SERIES = {
    "EdrFindingPage": {"instance": "core-a", "peer": "zagros-core-a", "rule": "spire-socket-open",
                       "finding_severity": "high", "site": "zagros-a"},
    "EdrAdapterStalled": {"instance": "core-a", "file": "/textfile/goat_edr.prom", "site": "zagros-a"},
    "EdrSensorStopped": {"instance": "core-a", "sensor": "falco", "unit": "falco-modern-bpf.service",
                         "site": "zagros-a"},
    "EdrSensorCheckStalled": {"instance": "core-a", "sensor": "falco",
                              "file": "/textfile/goat_edr_sensor_falco.prom", "site": "zagros-a"},
}
ROLES = ["obs-host", "observability"]


def alert_labels(name):
    """The labels the rule puts on the alert, and the ones its series carries."""
    for group in yaml.safe_load(RULES.read_text())["groups"]:
        for rule in group["rules"]:
            if rule.get("alert") == name:
                labels = dict(SERIES[name])
                labels.update(rule.get("labels", {}))
                labels["alertname"] = name
                return labels
    raise AssertionError(f"{name} is not in {RULES}")


def matching_route(route, labels):
    """The first child route that takes labels, as Alertmanager picks it."""
    for child in route.get("routes", []):
        if matches(child.get("matchers", []), labels):
            return child
    return None


class EdrAlertRoutingTests(unittest.TestCase):
    def test_the_rules_mark_every_alert_critical_for_edr(self):
        for name in SERIES:
            with self.subTest(alert=name):
                labels = alert_labels(name)
                self.assertEqual(labels.get("severity"), "critical")
                self.assertEqual(labels.get("component"), "edr")

    def test_the_obs_host_loads_the_rules(self):
        files = yaml.safe_load(ROLE_DEFAULTS.read_text())["obs_rule_files"]
        self.assertIn(RULES.name, files)

    def test_every_alert_reaches_the_critical_receivers(self):
        for name in SERIES:
            labels = alert_labels(name)
            for role, (pd, ntfy) in product(ROLES, [(False, False), (True, False),
                                                    (False, True), (True, True)]):
                with self.subTest(alert=name, role=role, pagerduty=pd, ntfy=ntfy):
                    doc = render(role, pd, ntfy)
                    receivers = route_for(doc["route"], labels) or [doc["route"]["receiver"]]
                    expected = "critical-fanout" if pd or ntfy else "webhook-noop"
                    self.assertEqual(receivers, [expected])
                    if pd or ntfy:
                        receiver = {r["name"]: r for r in doc["receivers"]}[expected]
                        self.assertEqual(len(receiver.get("pagerduty_configs", [])), int(pd))
                        self.assertEqual(len(receiver.get("webhook_configs", [])), int(ntfy))

    def test_a_finding_is_delivered_at_once_one_page_per_peer_and_host(self):
        for role, name in product(ROLES, SERIES):
            doc = render(role, True, True)
            with self.subTest(alert=name, role=role):
                route = matching_route(doc["route"], alert_labels(name))
                self.assertIsNotNone(route)
                self.assertIn('component = "edr"', route["matchers"])
                self.assertEqual(route.get("group_by"), ["site", "peer", "instance"])
                self.assertEqual(route.get("group_wait"), "0s")

    def test_nothing_silences_them(self):
        for role, name in product(ROLES, SERIES):
            doc = render(role, True, True)
            with self.subTest(alert=name, role=role):
                silencing = [r for r in doc.get("inhibit_rules", [])
                             if matches(r.get("target_matchers", []), alert_labels(name))]
                self.assertEqual(silencing, [])


if __name__ == "__main__":
    unittest.main()
