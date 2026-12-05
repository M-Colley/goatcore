"""A local-side Spock subscription that cannot be created says why.

The task that creates it carries the replicator's password in its argv, so it
runs under no_log, and a failure printed only "censored due to no_log". A run
then had to read the founder's Postgres log to learn that its publisher host
did not resolve. The task now registers its result and does not fail itself; the
task after it, which does not loop over those results (each holds the
password), fails once, naming each subscription that was not created, its
peer's publisher host and psql's own error, with the password masked.
"""
import pathlib
import unittest

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spock-mesh-peering/tasks/per-database.yml"
CREATE = "local-side: ensure subscription pulling FROM each peer"


class SubscriptionErrorShown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = yaml.safe_load(TASKS.read_text())
        names = [t.get("name", "") for t in cls.tasks]
        cls.i = next(i for i, n in enumerate(names) if CREATE in n)

    def test_the_create_task_registers_and_leaves_the_failure_to_the_next(self):
        t = self.tasks[self.i]
        self.assertTrue(t.get("no_log"), "the argv carries the replicator password")
        self.assertEqual(t.get("register"), "spock_mesh_local_subs")
        self.assertIs(t.get("failed_when"), False)

    def test_the_next_task_does_not_loop_over_the_registered_results(self):
        # Each registered item holds the whole result of the no_log task: its argv,
        # cmd and stderr carry the DSN with the password. A loop over them prints
        # a failed item in full, whatever its label says.
        t = self.tasks[self.i + 1]
        self.assertNotIn("no_log", t)
        for key in t:
            self.assertFalse(key == "loop" or key.startswith("with_"), f"the task loops: {key}")
        self.assertNotIn("loop_control", t)

    def test_the_next_task_fails_with_the_error_and_no_password(self):
        t = self.tasks[self.i + 1]
        msg = t["ansible.builtin.fail"]["msg"]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["default"] = lambda v, d="", *_: d if v is None or isinstance(v, jinja2.Undefined) else v
        env.filters["trim"] = lambda v: str(v).strip()
        bad = {"rc": 1, "item": {"node_name": "alpha_netbird", "site_id": "alpha", "publisher_host": "netbird.alpha.lan"},
               "cmd": ["psql", "-c", "... password=s3cret-value"],
               "stderr": 'ERROR:  could not connect to the postgresql server: could not translate host name "netbird.alpha.lan" to address\n'
                         "DETAIL:  dsn was: host=netbird.alpha.lan password=s3cret-value"}
        good = {"rc": 0, "item": {"node_name": "gamma_netbird", "site_id": "gamma", "publisher_host": "netbird.gamma.lan"},
                "cmd": ["psql", "-c", "... password=s3cret-value"], "stderr": ""}
        skipped = {"skipped": True, "item": {"node_name": "delta_netbird", "site_id": "delta", "publisher_host": "x"}}
        when = t["when"] if isinstance(t["when"], str) else " and ".join(t["when"])
        ctx = {"spock_mesh_local_node_name": "beta_netbird", "spock_mesh_replicator_password": "s3cret-value", "spock_db": {"name": "netbird"}}
        for results, fails in [([bad, good, skipped], True), ([good, skipped], False), ([], False)]:
            ctx["spock_mesh_local_subs"] = {"results": results}
            self.assertIs(bool(env.compile_expression(when)(**ctx)), fails, results)
        ctx["spock_mesh_local_subs"] = {"results": [bad, good, skipped]}
        out = env.from_string(msg).render(**ctx)
        self.assertIn("could not translate host name", out)
        self.assertIn("netbird.alpha.lan", out)
        self.assertIn("sub_alpha_netbird_to_beta_netbird", out)
        self.assertNotIn("gamma", out, "a subscription that was created is not named")
        self.assertNotIn("s3cret-value", out)

if __name__ == "__main__":
    unittest.main()
