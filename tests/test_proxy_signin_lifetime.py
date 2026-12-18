"""A group removed from a person stops admitting at a web surface within an hour.

Each web surface sits behind an oauth2-proxy sidecar that reads the groups once,
at sign-in, into its own signed cookie and decides every later request from the
cookie. Ending the person's Kratos sessions does not end that cookie, so its
lifetime (OAUTH2_PROXY_COOKIE_EXPIRE) is how long a removed group keeps
admitting. Every role that renders a sidecar takes the lifetime from a
variable in whole minutes and refuses a value over 60 with X-ANSIBLE-031; the
identity console's sidecar is the one exception, because the console reads the
signed-in identity from Kratos on every request.

The static tests need PyYAML; the refusal tests run the roles' own tasks with
ansible-playbook and are skipped where it is not installed.
"""

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
CODE = "X-ANSIBLE-031"
LIMIT_MINUTES = 60

# Sidecars whose upstream reads the signed-in identity as it is now, with why.
# The test checks the reason still holds.
LIVE_UPSTREAM = {
    "oauth2-proxy-id-console/templates/oauth2-proxy-id-console.env.j2":
        "goat-id-console reads the identity from Kratos on every request",
}

EXPIRE_LINE = re.compile(r"^OAUTH2_PROXY_COOKIE_EXPIRE=(.*)$", re.M)
FROM_VARIABLE = re.compile(r"^\{\{ ([a-z0-9_]+) \}\}$")
WHOLE_MINUTES = re.compile(r"^([1-9][0-9]*)m$")


def proxy_templates():
    """Every file under the roles that configures an oauth2-proxy session."""
    found = []
    for path in sorted(ROLES.glob("*/templates/**/*")):
        if path.is_file() and re.search(r"^OAUTH2_PROXY_COOKIE_SECRET=", path.read_text(errors="replace"), re.M):
            found.append(path)
    return found


def bounded():
    """(template, role, variable) for every sidecar held to the limit."""
    out = []
    for path in proxy_templates():
        rel = str(path.relative_to(ROLES))
        if rel in LIVE_UPSTREAM:
            continue
        lines = EXPIRE_LINE.findall(path.read_text())
        var = FROM_VARIABLE.match(lines[0].strip()) if len(lines) == 1 else None
        out.append((rel, rel.split("/")[0], var.group(1) if var else None, lines))
    return out


def role_tasks(role):
    tasks = []
    for path in sorted((ROLES / role / "tasks").glob("*.yml")):
        tasks += [(path, t) for t in (yaml.safe_load(path.read_text()) or []) if isinstance(t, dict)]
    return tasks


def refusal(role, var):
    """The role's task that refuses an over-long lifetime for var."""
    for path, task in role_tasks(role):
        body = task.get("ansible.builtin.assert")
        if body and CODE in str(body.get("fail_msg", "")) and any(var in str(c) for c in body.get("that", [])):
            return path, task
    return None, None


class EverySidecarTakesABoundedLifetime(unittest.TestCase):
    def test_the_sidecars_are_found(self):
        # Nine at the time of writing; a search that finds none proves nothing.
        self.assertGreaterEqual(len(proxy_templates()), 9)

    def test_the_lifetime_comes_from_one_role_variable(self):
        for rel, _role, var, lines in bounded():
            with self.subTest(template=rel):
                self.assertEqual(len(lines), 1,
                                 f"{rel} must set OAUTH2_PROXY_COOKIE_EXPIRE once; unset, the proxy keeps a sign-in 168 hours")
                self.assertIsNotNone(var, f"{rel} sets a fixed lifetime ({lines[0]!r}); it must come from a role variable")

    def test_the_default_is_whole_minutes_within_the_limit(self):
        for rel, role, var, _ in bounded():
            if var is None:
                continue
            with self.subTest(template=rel):
                defaults = yaml.safe_load((ROLES / role / "defaults/main.yml").read_text())
                self.assertIn(var, defaults, f"{role} has no default for {var}")
                m = WHOLE_MINUTES.match(str(defaults[var]))
                self.assertIsNotNone(m, f"{var} default {defaults[var]!r} is not whole minutes")
                self.assertLessEqual(int(m.group(1)), LIMIT_MINUTES)

    def test_the_role_refuses_before_it_renders(self):
        for rel, role, var, _ in bounded():
            if var is None:
                continue
            with self.subTest(template=rel):
                path, task = refusal(role, var)
                self.assertIsNotNone(task, f"{role} has no {CODE} refusal for {var}")
                self.assertNotIn("when", task, "the refusal is unconditional")
                self.assertFalse(task.get("ignore_errors", False))
                # Where the file's tasks carry tags, a run limited to one tag
                # skips an untagged task, so the refusal runs with any tag.
                if any("tags" in t for p, t in role_tasks(role) if p == path and t is not task):
                    self.assertIn("always", task.get("tags") or [],
                                  f"{path.name} has tagged tasks; the refusal needs tags: [always]")
                # It is the first thing its tasks file does that is not itself
                # a refusal, so nothing is rendered or restarted before it.
                for _p, earlier in [pt for pt in role_tasks(role) if pt[0] == path]:
                    if earlier.get("name") == task.get("name"):
                        break
                    self.assertIn("ansible.builtin.assert", earlier,
                                  "a task runs before the lifetime refusal: %s: %s" % (path.name, earlier.get("name")))

    def test_the_exception_still_has_its_reason(self):
        # The identity console checks the signed-in identity against Kratos
        # unless ADMIN_LIVE_IDENTITY_CHECK turns that off; nothing deployed may.
        config = (ROOT / "ops/goat-id-console/internal/config/config.go").read_text()
        self.assertIn('envBoolDefault("ADMIN_LIVE_IDENTITY_CHECK", true)', config)
        for base in (ROOT / "ops/ansible", ROOT / "ops/compose"):
            for path in base.rglob("*"):
                if path.is_file() and path.suffix in (".yml", ".yaml", ".j2", ".env"):
                    for line in path.read_text(errors="replace").splitlines():
                        if "ADMIN_LIVE_IDENTITY_CHECK" in line and not line.lstrip().startswith("#"):
                            self.fail(f"{path.relative_to(ROOT)} sets ADMIN_LIVE_IDENTITY_CHECK: {line.strip()}")


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
class TheRefusalRuns(unittest.TestCase):
    """Runs each role's own refusal task against values a goatnet could set."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="proxy-signin-lifetime-"))
        cls.vars = [var for _rel, _role, var, _ in bounded() if var]
        picked = []
        for _rel, role, var, _ in bounded():
            if var is None:
                continue
            _path, task = refusal(role, var)
            if task is None:
                continue
            # Every refusal runs, so one play reports all of them.
            picked.append(dict(task, ignore_errors=True))
        (cls.tmp / "tasks.yml").write_text(yaml.safe_dump(picked, sort_keys=False))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def refused(self, value):
        """The variables refused when every lifetime is set to value."""
        play = self.tmp / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {v: value for v in self.vars},
            "tasks": [{"ansible.builtin.import_tasks": str(self.tmp / "tasks.yml")}],
        }], sort_keys=False))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           capture_output=True, text=True, env=dict(os.environ, ANSIBLE_NOCOLOR="1"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = " ".join((r.stdout + r.stderr).split())
        return sorted(v for v in self.vars if re.search(rf"{CODE} localhost: {v} is", text))

    def test_there_is_a_refusal_for_every_sidecar(self):
        self.assertGreaterEqual(len(self.vars), 8)

    def test_eight_hours_is_refused_everywhere(self):
        self.assertEqual(self.refused("8h"), sorted(self.vars))

    def test_values_over_the_limit_or_in_another_form_are_refused(self):
        for value in ("61m", "1h", "90m", "3600s", "0m", "1h30m", "15m ", "", "168h"):
            with self.subTest(value=value):
                self.assertEqual(self.refused(value), sorted(self.vars))

    def test_values_within_the_limit_pass(self):
        for value in ("1m", "15m", "60m"):
            with self.subTest(value=value):
                self.assertEqual(self.refused(value), [])


if __name__ == "__main__":
    unittest.main()
