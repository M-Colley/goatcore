#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a goatnet with a joining site names its hub.

With no goatnet_hub_site in the group_vars, the ory-narrow-repset role leaves
goat_hub_site empty, and the hub-authority guard in the Kratos store refuses every
PLATFORM-ADMIN grant at every site, the founder's own included
(ops/postgres/spock/hub-authority/kratos.sql, ADR 1205 D10): a lab two-site goatnet
could make no platform admin. Under --joiner-site the harness names the founder
site as the hub in both sites' group_vars, as every site names the same hub
(ops/ansible/group_vars/_examples/goatnet-hub.example.yml), before the joining
site's join-node steps: phase 13 runs spock-mesh-wire on the founder and the joiner,
and its ory-narrow-repset writes goat_hub_site from it. The step is run here as the
harness writes it."""
import re
import subprocess
import tempfile
import unittest
from graphlib import TopologicalSorter
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TUTORIAL = ROOT / "docs/tutorials/02-first-federated-node.md"


def lines():
    return SCRIPT.read_text().splitlines()


def hub_step(net="zagros", jsite="beta"):
    i, line = next((i, l) for i, l in enumerate(lines()) if "zz-vm-hub.yml" in l and "on_laptop" in l)
    cmd = re.search(r'on_laptop "cd ~/goatcore/ops/ansible/group_vars && (.*)"$', line).group(1)
    jg, hubn, jn = jsite.replace("-", "_") + "_hosts", net.replace("-", "_"), jsite.replace("-", "_")
    for k, v in (("$JG", jg), ("$HUBN", hubn), ("$JN", jn), ("${NET}", net), ("$NET", net)):
        cmd = cmd.replace(k, v)
    return i, cmd.replace("\\$", "$").replace('\\"', '"')


# The founder's portal pool, as the goatlite render writes it into the founder's vars.yml.
POOL_LINE = re.search(r"^portal_slot_pool_size: \d+$", (ROOT / "ops/scripts/goatlite-render.py").read_text(), re.M).group(0)


def run_step(d, net="zagros", jsite="beta"):
    """The harness step in a group_vars tree: the founder's rendered vars and the joining site's directory."""
    founder, joiner = net + "_hosts", jsite.replace("-", "_") + "_hosts"
    (Path(d) / founder).mkdir(exist_ok=True)
    (Path(d) / joiner).mkdir(exist_ok=True)
    (Path(d) / founder / "vars.yml").write_text(f"site_id: {net}\n{POOL_LINE}\n")
    _, cmd = hub_step(net, jsite)
    return subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)


class FounderDeclaresTheHub(unittest.TestCase):
    def test_both_sites_name_the_founder_as_the_hub(self):
        with tempfile.TemporaryDirectory() as d:
            p = run_step(d)
            self.assertEqual(p.returncode, 0, p.stderr)
            for g in ("zagros_hosts", "beta_hosts"):
                self.assertIn("goatnet_hub_site: zagros", (Path(d) / g / "zz-vm-hub.yml").read_text().splitlines(), g)
            run_step(d)
            for g in ("zagros_hosts", "beta_hosts"):
                text = (Path(d) / g / "zz-vm-hub.yml").read_text()
                for key in ("goatnet_hub_site:", "goatnet_site:", "goatnet_slot_ranges:"):
                    self.assertEqual(text.count(key), 1, f"{g}: a second run writes {key} once")

    def test_each_site_names_itself_beside_the_hub(self):
        # The portal store refuses a run that names a hub and no site
        # (roles/goat-zenoh-portal-store/tasks/hub-record.yml): each site names
        # its own Spock node name as goatnet_site.
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run_step(d).returncode, 0)
            for g, site in (("zagros_hosts", "zagros"), ("beta_hosts", "beta")):
                self.assertIn(f"goatnet_site: {site}", (Path(d) / g / "zz-vm-hub.yml").read_text().splitlines(), g)

    def test_both_sites_declare_the_same_slot_ranges_over_the_pool(self):
        # A site with a name needs the goatnet's slot ranges, the same list at
        # every site, keyed by the sites' names, inside the founder's pool.
        pool = int(POOL_LINE.split()[-1])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run_step(d, "zagros-x", "beta-y").returncode, 0)
            got = {g: (Path(d) / g / "zz-vm-hub.yml").read_text() for g in ("zagros-x_hosts", "beta_y_hosts")}
            want = f'goatnet_slot_ranges: "zagros_x:0-{pool // 2 - 1},beta_y:{pool // 2}-{pool - 1}"'
            for g, text in got.items():
                self.assertIn(want, text.splitlines(), g)
                self.assertIn("goatnet_hub_site: zagros_x", text.splitlines(), g)

    def test_without_the_founders_pool_the_step_stops(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "zagros_hosts").mkdir()
            (Path(d) / "beta_hosts").mkdir()
            (Path(d) / "zagros_hosts/vars.yml").write_text("site_id: zagros\n")
            _, cmd = hub_step()
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse((Path(d) / "zagros_hosts/zz-vm-hub.yml").exists())

    def test_it_is_declared_before_the_joining_site_runs_join_node(self):
        i, _ = hub_step()
        join = next(n for n, l in enumerate(lines()) if 'step "join-$n"' in l)
        self.assertLess(i, join, "the hub is named before join-node phase 13 writes goat_hub_site")
        spock = next(n for n, l in enumerate(lines()) if "participates_in_spock: true\\ninter_site_spock_topology" in l)
        self.assertGreater(i, spock, "it sits in the --joiner-site growth, after the replication declarations")

    def test_the_tutorial_tells_an_operator_to_name_the_hub(self):
        self.assertIn("goatnet_hub_site", TUTORIAL.read_text())


# The roles that read the facts the step writes, each with its task files: every assert
# that reads one of those facts runs here on what the step writes, with the role's
# defaults and the set_fact tasks before it, as the play would run it.
SITE_ROLES = ("goat-zenoh-portal", "goat-zenoh-portal-store", "id-admin-console", "onboard-runner")
STEP_KEYS = ("goatnet_hub_site", "goatnet_site", "goatnet_slot_ranges")


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
_Loader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))


def _load(path):
    return yaml.load(path.read_text(), Loader=_Loader) or {}


def _env():
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1", "on")
    return env


def _tasks(role):
    out = []

    def walk(ts):
        for task in ts or []:
            if isinstance(task, dict):
                for k in ("block", "rescue", "always"):
                    walk(task.get(k))
                out.append(task)
    for f in sorted((ROOT / "ops/ansible/roles" / role / "tasks").glob("*.yml")):
        walk(_load(f) if isinstance(_load(f), list) else [])
    return out


def resolved(site_dir):
    """The facts the roles read at a site: the roles' defaults, then group_vars/all.yml,
    then the site's group_vars in file order, every template resolved."""
    v = {}
    for role in SITE_ROLES:
        d = ROOT / "ops/ansible/roles" / role / "defaults/main.yml"
        if d.exists():
            v.update(_load(d))
    v.update(_load(ROOT / "ops/ansible/group_vars/all.yml"))
    for f in sorted(site_dir.glob("*.yml")):
        v.update(_load(f))
    env, deps = _env(), set(STEP_KEYS)
    # the facts that read the step's keys, directly or through another such fact
    changed = True
    while changed:
        changed = False
        for k, val in v.items():
            if k not in deps and isinstance(val, str) and any(re.search(rf"\b{d}\b", val) for d in deps):
                deps.add(k)
                changed = True
    out = {k: v.get(k, "") for k in STEP_KEYS}
    derived = sorted(deps - set(STEP_KEYS))
    # Resolve each site's aliases before evaluating templates that use them.
    dependencies = {
        key: [other for other in derived if re.search(rf"\b{other}\b", v[key])]
        for key in derived
    }
    for key in TopologicalSorter(dependencies).static_order():
        val = v[key]
        out[key] = env.from_string(val).render(**out) if "{{" in val else val
    return out, deps


def failing_asserts(site_dir):
    """Every assert in SITE_ROLES that reads a fact the step writes, evaluated at the site:
    the ones that do not hold, as role: task name."""
    facts, deps = resolved(site_dir)
    env, bad, ran = _env(), [], 0
    for role in SITE_ROLES:
        for task in _tasks(role):
            sf = task.get("ansible.builtin.set_fact") or task.get("set_fact")
            if isinstance(sf, dict):
                for k, val in sf.items():
                    if isinstance(val, str) and any(re.search(rf"\b{d}\b", val) for d in deps):
                        facts[k] = env.from_string(val).render(**facts)
                        deps.add(k)
            a = task.get("ansible.builtin.assert") or task.get("assert")
            if not isinstance(a, dict):
                continue
            that = a.get("that")
            that = that if isinstance(that, list) else [that]
            if not any(re.search(rf"\b{d}\b", str(x)) for x in that for d in deps):
                continue
            ran += 1
            if not all(env.compile_expression(str(x))(**facts) for x in that):
                bad.append(f"{role}: {task.get('name')}")
    return bad, ran


class TheRolesAcceptWhatTheStepWrites(unittest.TestCase):
    def test_every_assert_on_the_site_facts_holds_at_both_sites(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run_step(d).returncode, 0)
            for g in ("zagros_hosts", "beta_hosts"):
                bad, ran = failing_asserts(Path(d) / g)
                self.assertGreaterEqual(ran, 3, f"{g}: the portal's two site asserts and the store's hub one run")
                self.assertEqual(bad, [], g)

    def test_the_check_says_no_to_a_site_without_ranges(self):
        # A hub with no site name is not refused: the store records no hub, as a
        # goatnet not in island mode needs. A site named without slot ranges is.
        with tempfile.TemporaryDirectory() as d:
            g = Path(d) / "zagros_hosts"
            g.mkdir()
            (g / "zz-vm-hub.yml").write_text("goatnet_hub_site: zagros\n")
            self.assertEqual([b for b in failing_asserts(g)[0] if b.startswith("goat-zenoh-portal-store:")], [])
            (g / "zz-vm-hub.yml").write_text("goatnet_hub_site: zagros\ngoatnet_site: zagros\n")
            self.assertIn("goat-zenoh-portal: Require the goatnet's slot ranges when this host declares its site", failing_asserts(g)[0])


if __name__ == "__main__":
    unittest.main()
