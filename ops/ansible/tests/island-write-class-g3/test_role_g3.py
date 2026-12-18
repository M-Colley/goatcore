#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tasks/assert-island-write-class-g3.yml: gate G3 per write class (GB-475),
checked inside the three surface roles that render a write-class list, so a
play that runs one of them without the admin-write guard (site-refresh.yml)
or with --tags that skip the guard still refuses a class G3 has not passed.

Each case runs a stand-in role, whose first task is the one the real roles
start with, from a git checkout whose ops/ansible is laid out as the real one
(roles/, tasks/, files/) and whose record is measured at its commit
(g3_checkout.py), on localhost (connection local, no privilege).

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from g3_checkout import CHANGED, CHANGES, measured_checkout  # noqa: E402
ANSIBLE = HERE.parents[1]
TASKS = "tasks/assert-island-write-class-g3.yml"
ROLES = ["id-admin-console", "goat-zenoh-portal", "onboard-runner"]
NONE = {c: False for c in "12345"}


def first_task(role):
    return yaml.safe_load((ANSIBLE / "roles" / role / "tasks/main.yml").read_text())[0]


def run(variables, g3=NONE, extra=(), change=None, measured=True):
    """Returns (returncode, whether the role's own tasks ran, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = measured_checkout(tmp, g3, change, measured)
        (root / "tasks").mkdir()
        shutil.copy(ANSIBLE / TASKS, root / TASKS)
        role = root / "roles/surface/tasks"
        role.mkdir(parents=True)
        (role / "main.yml").write_text(yaml.safe_dump([
            first_task("id-admin-console"),
            {"name": "the role's own work", "ansible.builtin.debug": {"msg": "ROLE RAN"}, "tags": ["deploy"]},
        ]))
        (root / "play.yml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": variables, "roles": ["surface"]}]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "play.yml", *extra],
                           capture_output=True, text=True, env=env, cwd=root)
    out = p.stdout + p.stderr
    return p.returncode, '"msg": "ROLE RAN"' in out, out


class EveryRoleStartsWithIt(unittest.TestCase):
    def test_each_surface_role_imports_the_check_first_for_every_tag(self):
        for role in ROLES:
            task = first_task(role)
            self.assertEqual(task.get("ansible.builtin.import_tasks"), "../../../" + TASKS, role)
            self.assertIn("always", task.get("tags", []), role)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class RoleG3(unittest.TestCase):
    def test_an_empty_list_needs_no_record(self):
        rc, ran, out = run({"island_write_classes": []}, g3=None)
        self.assertEqual(rc, 0, out)
        self.assertTrue(ran, out)

    def test_a_class_whose_g3_has_not_passed_stops_the_role(self):
        rc, ran, out = run({"island_write_classes": [1, 2]}, g3=dict(NONE, **{"1": True}))
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(ran, out)
        self.assertIn("GB-475", out)
        self.assertIn("class 2", out)
        self.assertNotIn("class 1", out)

    def test_no_record_stops_the_role(self):
        rc, ran, out = run({"island_write_classes": [1]}, g3=None)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(ran, out)
        self.assertIn("GB-475", out)

    def test_a_passed_class_lets_the_role_run(self):
        rc, ran, out = run({"island_write_classes": [1]}, g3=dict(NONE, **{"1": True}))
        self.assertEqual(rc, 0, out)
        self.assertTrue(ran, out)

    def test_a_passed_class_opens_only_on_the_files_it_was_measured_on(self):
        # The same checkout, with a file that decides a harness run changed
        # since the record's measured_at (committed, not committed, a new
        # untracked file, or under a path the checkout's filter no longer
        # names), is refused, and the refusal names the file.
        for change in CHANGES:
            rc, ran, out = run({"island_write_classes": [1]}, g3=dict(NONE, **{"1": True}), change=change)
            self.assertNotEqual(rc, 0, f"{change}: {out}")
            self.assertFalse(ran, change)
            self.assertIn("GB-475", out, change)
            self.assertIn("deciding files changed since the measured commit", out, change)
            self.assertIn(CHANGED[change], out, change)

    def test_a_record_with_no_measured_commit_or_no_git_history_stops_the_role(self):
        rc, ran, out = run({"island_write_classes": [1]}, g3=dict(NONE, **{"1": True}), measured=False)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(ran, out)
        self.assertIn("names no measured commit", out)

    def test_a_surface_list_is_checked_too(self):
        for var in ("id_admin_console_island_write_classes", "portal_island_write_classes",
                    "onboard_runner_island_write_classes"):
            rc, ran, out = run({"island_write_classes": [], var: [2]})
            self.assertNotEqual(rc, 0, f"{var}: {out}")
            self.assertFalse(ran, var)
            self.assertIn("GB-475", out, var)

    def test_tags_and_extra_vars_do_not_skip_it(self):
        for extra in (("--tags", "deploy"), ("--skip-tags", "phase0"),
                      ("-e", '{"_admin_write_island_open": [], "_island_g3_open": []}')):
            rc, ran, out = run({"island_write_classes": [2]}, extra=extra)
            self.assertNotEqual(rc, 0, f"{extra}: {out}")
            self.assertFalse(ran, extra)
            self.assertIn("GB-475", out, extra)

    def test_a_list_that_is_not_classes_1_to_5_is_refused(self):
        for bad in ("1,2", [6], {"1": True}):
            rc, ran, out = run({"island_write_classes": bad}, g3=dict.fromkeys("12345", True))
            self.assertNotEqual(rc, 0, f"{bad!r}: {out}")
            self.assertFalse(ran, repr(bad))

    def test_site_refresh_runs_the_check_with_the_console(self):
        p = subprocess.run(["ansible-playbook", "--list-tasks", "-i", "localhost,", "-e", "site_id=zagros_a",
                            str(ANSIBLE / "site-refresh.yml")], capture_output=True, text=True,
                           env=dict(os.environ, ANSIBLE_NOCOLOR="1"), cwd=ANSIBLE)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("id-admin-console : island write classes | a class opens only once its gate G3 "
                      "has passed (GB-475)", p.stdout)


TEMPLATES = {
    "id-admin-console/templates/id-admin-console.env.j2": "id_admin_console_island_write_classes",
    "goat-zenoh-portal/templates/portal.env.j2": "portal_island_write_classes",
    "onboard-runner/templates/onboard-runner.env.j2": "onboard_runner_island_write_classes",
}


def g3_block(template):
    """The gate G3 block of a surface's env template and the line after it."""
    text = (ANSIBLE / "roles" / template).read_text()
    start = text.index("{# gate G3 begin")
    end = text.index("{# gate G3 end #}\n") + len("{# gate G3 end #}\n")
    return text[start:end], text[end:].split("\n", 1)[0]


def render(template, classes, g3=NONE, change=None):
    """Renders the block and its line in a stand-in role with no check task in
    front of it, as a run with --skip-tags always would. (rc, output)."""
    block, line = g3_block(template)
    with tempfile.TemporaryDirectory() as tmp:
        root = measured_checkout(tmp, g3, change)
        (root / "roles/surface/templates").mkdir(parents=True)
        (root / "roles/surface/tasks").mkdir()
        (root / "roles/surface/templates/env.j2").write_text(block + line + "\n")
        (root / "roles/surface/tasks/main.yml").write_text(yaml.safe_dump([{
            "name": "render", "ansible.builtin.template": {"src": "env.j2", "dest": str(root / "out.env")}}]))
        (root / "play.yml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {TEMPLATES[template]: classes}, "roles": ["surface"]}]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "play.yml", "--skip-tags", "always"],
                           capture_output=True, text=True, env=env, cwd=root)
        out = p.stdout + p.stderr
        rendered = (root / "out.env").read_text() if (root / "out.env").exists() else ""
    return p.returncode, out, rendered


class EveryTemplateRefusesToo(unittest.TestCase):
    # Re-check note F: a run that skips the check task (--skip-tags always)
    # still cannot render a class whose G3 has not passed.
    def test_each_template_checks_the_list_it_renders(self):
        for template, var in TEMPLATES.items():
            block, line = g3_block(template)
            self.assertTrue(line.startswith("GOAT_ISLAND_WRITE_CLASSES={{ " + var + " "), template)
            self.assertIn(f"{{% set _g3_held = {var} ", block, template)

    @unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
    def test_a_class_not_passed_is_never_rendered(self):
        for template in TEMPLATES:
            rc, out, rendered = render(template, [1, 2], g3=dict(NONE, **{"1": True}))
            self.assertNotEqual(rc, 0, f"{template}: {out}")
            self.assertIn("REFUSING (GB-475): gate G3 has not passed for class 2 ", out, template)
            self.assertEqual(rendered, "", template)
            rc, out, rendered = render(template, [1], g3=None)
            self.assertNotEqual(rc, 0, f"{template}: {out}")
            self.assertIn("no record in this checkout", out, template)
            rc, out, rendered = render(template, [3, 1], g3=dict(NONE, **{"1": True, "3": True}))
            self.assertEqual(rc, 0, f"{template}: {out}")
            self.assertEqual(rendered, "GOAT_ISLAND_WRITE_CLASSES=3,1\n", template)
            rc, out, rendered = render(template, [], g3=None)
            self.assertEqual(rc, 0, f"{template}: {out}")
            self.assertEqual(rendered, "GOAT_ISLAND_WRITE_CLASSES=\n", template)
            for change in CHANGES:
                rc, out, rendered = render(template, [1], g3=dict(NONE, **{"1": True}), change=change)
                self.assertNotEqual(rc, 0, f"{template} {change}: {out}")
                self.assertIn("deciding files changed since the measured commit", out, (template, change))
                self.assertIn(CHANGED[change], out, (template, change))
                self.assertEqual(rendered, "", (template, change))


if __name__ == "__main__":
    unittest.main()
