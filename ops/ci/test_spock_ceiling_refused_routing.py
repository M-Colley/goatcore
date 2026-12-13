"""SpockCeilingRefused reaches a person through the rendered Alertmanager config.

The alert (ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml, which the
observability role copies into the mgmt host's rules and a site's obs machine
installs) says a peer's
platform-admin guard refused a grant not made at the hub (ADR 1205 D10). This
test renders each role's alertmanager.yml.j2 under every PagerDuty/ntfy setting
and follows the alert, with the labels its rule sets, through the routing tree
and the inhibit rules as Alertmanager would.
"""
from pathlib import Path
import re
import unittest

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml"
ALERT = "SpockCeilingRefused"


def matches(matchers, labels):
    for matcher in matchers:
        key, value = matcher.split("=", 1)
        if labels.get(key.strip()) != value.strip().strip('"'):
            return False
    return True


def alert_labels():
    """The labels the rule puts on the alert, and the ones its series carries."""
    doc = yaml.safe_load(RULES.read_text())
    for group in doc["groups"]:
        for rule in group["rules"]:
            if rule.get("alert") == ALERT:
                labels = dict(rule.get("labels", {}))
                labels.update({"alertname": ALERT, "peer": "site_b", "db": "kratos", "site": "zagros-a"})
                return labels
    raise AssertionError(f"{ALERT} is not in {RULES}")


def render(role, pd, ntfy):
    env = Environment(loader=FileSystemLoader(str(ROOT / "ops/ansible/roles" / role / "templates")),
                      autoescape=select_autoescape(), trim_blocks=True, lstrip_blocks=False)
    env.filters["bool"] = lambda v: str(v).lower() in ("true", "yes", "1", "on")
    env.filters["regex_escape"] = re.escape
    return yaml.safe_load(env.get_template("alertmanager.yml.j2").render(
        pagerduty_integration_key="fixture" if pd else "",
        ntfy_alertmanager_webhook_url="https://example.invalid/notify" if ntfy else "",
        deadman_webhook_url="https://example.invalid/heartbeat",
        deadman_webhook_token="fixture", site_id="fixture", obs_site="fixture"))


def route_for(route, labels):
    """The receivers Alertmanager notifies for labels: the deepest matching routes, honouring continue."""
    found = []
    for child in route.get("routes", []):
        if matches(child.get("matchers", []), labels):
            found.extend(route_for(child, labels) or [child["receiver"]])
            if not child.get("continue", False):
                return found
    return found


class SpockCeilingRefusedRoutingTests(unittest.TestCase):
    def test_the_rule_marks_it_critical_for_spock(self):
        labels = alert_labels()
        self.assertEqual(labels.get("severity"), "critical")
        self.assertEqual(labels.get("component"), "spock")

    def test_it_reaches_the_critical_receivers_in_both_roles(self):
        labels = alert_labels()
        for role in ["obs-host", "observability"]:
            for pd, ntfy in [(False, False), (True, False), (False, True), (True, True)]:
                with self.subTest(role=role, pagerduty=pd, ntfy=ntfy):
                    doc = render(role, pd, ntfy)
                    receivers = route_for(doc["route"], labels) or [doc["route"]["receiver"]]
                    expected = "critical-fanout" if pd or ntfy else "webhook-noop"
                    self.assertEqual(receivers, [expected])
                    if pd or ntfy:
                        receiver = {r["name"]: r for r in doc["receivers"]}[expected]
                        self.assertEqual(len(receiver.get("pagerduty_configs", [])), int(pd))
                        self.assertEqual(len(receiver.get("webhook_configs", [])), int(ntfy))

    def test_only_postgres_down_on_the_same_site_silences_it(self):
        labels = alert_labels()
        for role in ["obs-host", "observability"]:
            with self.subTest(role=role):
                doc = render(role, True, True)
                silencing = [r for r in doc.get("inhibit_rules", [])
                             if matches(r.get("target_matchers", []), labels)]
                self.assertEqual([(r["source_matchers"], r.get("equal")) for r in silencing],
                                 [(["alertname = \"PostgresDown\""], ["site"])])


class DriftWatchTextfileIsReadTests(unittest.TestCase):
    """The mgmt host's own node-exporter reads the directory drift-watch writes.

    spock-drift-watch writes spock_ceiling_refused_rows, the alert's series, to
    node-exporter's textfile directory. A mgmt host whose observability runs on
    the host itself (the observability role, docker-compose.obs.yml) serves
    only what that service's node-exporter reads.
    """

    def test_the_mgmt_obs_node_exporter_reads_drift_watch_textfile_dir(self):
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/spock-drift-watch/defaults/main.yml").read_text())
        host_dir = defaults["spock_drift_watch_textfile_dir"]
        # drift-watch defaults to node-exporter's shared variable; on a mgmt host that sets
        # nothing it is the node-exporter role's default.
        if "node_exporter_textfile_host_dir" in host_dir:
            ne = yaml.safe_load((ROOT / "ops/ansible/roles/node-exporter/defaults/main.yml").read_text())
            host_dir = ne["node_exporter_textfile_host_dir"]
            self.assertIn(f"default('{host_dir}')", defaults["spock_drift_watch_textfile_dir"])
        svc = yaml.safe_load((ROOT / "ops/compose/mgmt-host/docker-compose.obs.yml").read_text())["services"]["node-exporter"]
        # The overlay is copied, not rendered: the source directory is compose's
        # ${NODE_EXPORTER_TEXTFILE_HOST_DIR:-<default>}, which the observability
        # role writes to .env from node_exporter_textfile_host_dir, the variable
        # drift-watch writes to. Unset, both fall back to the same default.
        interp = re.compile(r"^\$\{NODE_EXPORTER_TEXTFILE_HOST_DIR:-([^}]*)\}(:.*)$")
        mounts = {}
        for v in svc.get("volumes", []):
            hit = interp.match(v)
            if hit:
                v = hit.group(1) + hit.group(2)
            mounts[v.split(":")[0]] = v.split(":")[1]
        self.assertIn(host_dir, mounts, "node-exporter does not mount drift-watch's textfile directory")
        self.assertTrue(any(interp.match(v) for v in svc.get("volumes", [])),
                        "the textfile mount does not follow NODE_EXPORTER_TEXTFILE_HOST_DIR")
        tasks = (ROOT / "ops/ansible/roles/observability/tasks/main.yml").read_text()
        self.assertIn("NODE_EXPORTER_TEXTFILE_HOST_DIR={{ node_exporter_textfile_host_dir | default('"
                      + host_dir + "') }}", tasks,
                      "the observability role does not write node_exporter_textfile_host_dir to .env")
        # mgmt-host-compose-watch sources that .env as shell: the unquoted path is
        # refused unless every character reads as data.
        self.assertIn("is match('^/[A-Za-z0-9._/-]+$')", tasks,
                      "the observability role writes the textfile directory to .env unchecked")
        flags = [c for c in svc.get("command", []) if c.startswith("--collector.textfile.directory=")]
        self.assertEqual(flags, ["--collector.textfile.directory=" + mounts[host_dir]])


if __name__ == "__main__":
    unittest.main()
