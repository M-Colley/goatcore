"""A compose file's GODEBUG is a literal value, never supplied by configuration.

A compose file's GODEBUG replaces the image's, and Go applies it one key at a
time, so it decides whether a Go FIPS service keeps fips140=only
(docs/design/validated-encryption-every-hop.md row 8). The value must be
readable where it is written: an interpolated value (`GODEBUG=${X}`), a Jinja
expression or block in a `.yml.j2` template, or a name with no value (list form
`- GODEBUG`, or map form `GODEBUG:` with nothing after it, which compose takes
from the shell's environment) lets a deployment's configuration set
`fips140=on` or drop `fips140` without any file in the tree saying so. An empty
value (`GODEBUG=`, `GODEBUG: ''`) also replaces the image's GODEBUG and drops its
`fips140=only`, so it is refused too.

The rule covers every service in every compose file under ops/ (YAML, Jinja and
.tmpl templates). A compose file names most images by interpolation
(`image: ${SIGNAL_SERVER_IMAGE:?}`), so it cannot show which services run a Go
FIPS image; no service in the tree needs a GODEBUG from configuration.

A line that mentions GODEBUG and is not a comment must be a list entry
`- GODEBUG=<value>` or a map entry `GODEBUG: <value>`, quoted or not, whose value
holds no `$`, `{{` or `{%`, is not empty and is not a block scalar (`|`, `>`).

A compose `env_file` is read when the stack starts, so a GODEBUG there escapes
the rule above. No env file source in the tree sets GODEBUG, so none may: the
test refuses a GODEBUG line in any file under ops/ named `.env`, `env.*` or
`*.env*` (an Ansible `*.env.j2` template, `.env.example`), and a non-comment
GODEBUG setting in any Ansible YAML file under ops/ansible that is not a compose
file, which could write an env file or a container's environment.

CI runs this test only on a change to one of its inputs: the globs
ops/ci/python-inputs.py names for it in ops/ci/python-job-inputs.txt. The test
checks that every file it reads, and every name form its file rules accept,
matches one of those globs, so the two cannot drift apart.

Run: python3 tests/test_compose_godebug_is_literal.py
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SUFFIXES = (".yml", ".yaml", ".yml.j2", ".yml.tmpl")
LIST_FORM = re.compile(r"""^\s*-\s*(["']?)GODEBUG(?:=(?P<v>.*?))?\1\s*(?:\s#.*)?$""")
MAP_FORM = re.compile(r"""^\s*(["']?)GODEBUG\1\s*:(?P<v>.*?)\s*(?:\s#.*)?$""")
NOT_LITERAL = ("$", "{{", "{%")
ENV_NAME = re.compile(r"(^|.*\.)env(\..*)?$")
INPUTS = ROOT / "ops/ci/python-job-inputs.txt"
# A list-form GODEBUG value in the tree, whole: group 1 is `- GODEBUG=`, group 2 the value.
LIST_VALUE = re.compile(r"""(^\s*-\s*GODEBUG=)([^\s#"']+)""", re.M)
SETS_GODEBUG = re.compile(r"(?<![A-Za-z0-9_])GODEBUG[\"']?\s*[=:]")


def compose_files():
    for p in sorted((ROOT / "ops").rglob("*compose*")):
        if p.is_file() and p.name.endswith(SUFFIXES):
            yield p


def glob_rx(glob):
    """A GitHub `paths` glob as ops/ci/goatbuilder-pr-inputs.py reads it."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", glob):
        out += ("(?:.*/)?" if part == "**/" else ".*" if part == "**"
                else "[^/]*" if part == "*" else re.escape(part))
    return re.compile(out + "$")


def input_globs():
    return [glob_rx(s) for s in (l.strip() for l in INPUTS.read_text().splitlines())
            if s and not s.startswith("#")]


def is_compose(p):
    return "compose" in p.name and p.name.endswith(SUFFIXES)


def env_sources():
    for p in sorted((ROOT / "ops").rglob("*")):
        if p.is_file() and ENV_NAME.match(p.name):
            yield p


def ansible_yaml():
    for p in sorted((ROOT / "ops/ansible").rglob("*")):
        if p.is_file() and p.name.endswith((".yml", ".yaml")) and not is_compose(p):
            yield p


def godebug_settings(text):
    """(line number, line) for each non-comment line that sets GODEBUG."""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("#") or (s.startswith("{#") and s.endswith("#}")):
            continue
        if SETS_GODEBUG.search(line):
            out.append((no, s))
    return out


def refusals(text):
    """(line number, line, reason) for each GODEBUG that is not a literal value."""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        if "GODEBUG" not in line:
            continue
        s = line.strip()
        if s.startswith("#") or (s.startswith("{#") and s.endswith("#}")):
            continue
        m = LIST_FORM.match(line)
        if m:
            v = m.group("v")
            if v is None:
                out.append((no, s, "no value: compose takes it from the shell's environment"))
                continue
        else:
            m = MAP_FORM.match(line)
            if not m:
                out.append((no, s, "not a `- GODEBUG=<value>` or `GODEBUG: <value>` entry"))
                continue
            v = m.group("v").strip()
            if v in ("", "~", "null"):
                out.append((no, s, "no value: compose takes it from the shell's environment"))
                continue
            if v[0] in "|>":
                out.append((no, s, "a block scalar, not a value on its line"))
                continue
        if v.strip().strip("'\"").strip() == "":
            out.append((no, s, "empty: it replaces the image's GODEBUG and drops its fips140=only"))
            continue
        if any(t in v for t in NOT_LITERAL):
            out.append((no, s, "supplied by interpolation or a template expression"))
    return out


class ComposeGodebugIsLiteral(unittest.TestCase):
    def test_every_compose_godebug_is_a_literal(self):
        files = list(compose_files())
        self.assertGreater(len(files), 0)
        found = ["%s:%d %s (%s)" % (p.relative_to(ROOT), no, s, why)
                 for p in files for no, s, why in refusals(p.read_text())]
        self.assertEqual(found, [], "a compose GODEBUG must be written as a literal value")

    def test_no_env_file_source_sets_godebug(self):
        files = list(env_sources())
        names = [p.relative_to(ROOT).as_posix() for p in files]
        for rel in ("ops/compose/mgmt-host/.env.example",
                    "ops/ansible/roles/oauth2-proxy-surface/templates/oauth2-proxy-surface.env.j2",
                    "ops/ansible/roles/audit-subscriber/templates/env.j2",
                    "ops/ansible/roles/spire/templates/env.spire.j2"):
            self.assertIn(rel, names)
        self.assertFalse(any(n.endswith(".envrc") for n in names))
        found = ["%s:%d %s" % (p.relative_to(ROOT), no, s)
                 for p in files for no, s in godebug_settings(p.read_text(errors="replace"))]
        self.assertEqual(found, [], "an env file a compose env_file reads must not set GODEBUG")

    def test_no_ansible_yaml_sets_godebug(self):
        files = list(ansible_yaml())
        self.assertGreater(len(files), 0)
        found = ["%s:%d %s" % (p.relative_to(ROOT), no, s)
                 for p in files for no, s in godebug_settings(p.read_text(errors="replace"))]
        self.assertEqual(found, [], "an Ansible task or variable must not set GODEBUG outside a compose file")

    def test_a_godebug_setting_is_seen(self):
        for line in ("GODEBUG=fips140=on", "export GODEBUG=multipathtcp=0", "GODEBUG=",
                     "      GODEBUG: fips140=on", "      content: \"GODEBUG={{ x }}\\n\"",
                     "    env: {GODEBUG: fips140=on}", "      'GODEBUG': ''"):
            self.assertEqual(len(godebug_settings(line)), 1, line)
        for line in ("# GODEBUG=fips140=on", "{# GODEBUG=x #}", "DefaultGODEBUG=(.*,)?fips140=only",
                     "      and fips140=only in its default GODEBUG. go version -m reports:"):
            self.assertEqual(godebug_settings(line), [], line)

    def test_every_file_read_is_a_ci_input(self):
        globs = input_globs()
        read = sorted({p.relative_to(ROOT).as_posix()
                       for p in (*compose_files(), *env_sources(), *ansible_yaml())})
        self.assertGreater(len(read), 100)
        missed = [f for f in read if not any(g.match(f) for g in globs)]
        self.assertEqual(missed, [], "a file this test reads is not in %s" % INPUTS.relative_to(ROOT))

    def test_every_name_form_read_is_a_ci_input(self):
        # A new file of any form the rules read starts the test in CI.
        # The names are built from parts: none is a file in the tree.
        globs = input_globs()
        new, ansible_new = "/".join(("ops", "new")), "/".join(("ops", "ansible", "new"))
        names = ["%s/%scompose%s" % (new, a, s) for a in ("", "docker-", "x.") for s in SUFFIXES]
        names += ["%s/%s" % (new, n) for n in (".env", "env", "env.sh", "env.conf.j2", "a.env", "a.env.j2",
                                               ".env.example", "a.env.tmpl")]
        names += ["%s/%s" % (ansible_new, n) for n in ("tasks/main.yml", "defaults/main.yaml")]
        for n in names:
            p = pathlib.PurePosixPath(n)
            self.assertTrue(is_compose(p) or ENV_NAME.match(p.name) or n.startswith(ansible_new), n)
        self.assertEqual([n for n in names if not any(g.match(n) for g in globs)], [],
                         "a name this test reads is not in %s" % INPUTS.relative_to(ROOT))

    def test_the_godebug_lines_in_the_tree_are_read(self):
        # Each compose file that sets GODEBUG today is scanned, and its value,
        # whole, replaced by an interpolation or by nothing is refused. The
        # value is taken whole: a file may carry more than multipathtcp=0
        # (`GODEBUG=multipathtcp=0,fips140=only`).
        for rel in ("ops/compose/mgmt-host/docker-compose.yml",
                    "ops/compose/relay-health-standalone/docker-compose.public.yml",
                    "ops/netbird-loadtest/stack/compose.yml"):
            p = ROOT / rel
            self.assertIn(p, list(compose_files()), rel)
            text = p.read_text()
            self.assertIn("GODEBUG=multipathtcp=0", text, rel)
            self.assertEqual(refusals(text), [], rel)
            bad = LIST_VALUE.sub(r"\1${SIGNAL_GODEBUG:-\2}", text)
            self.assertNotEqual(bad, text, rel)
            self.assertTrue(refusals(bad), rel)
            self.assertTrue(refusals(LIST_VALUE.sub(r"\1", text)), rel)

    def test_a_whole_value_is_replaced(self):
        line = "      - GODEBUG=multipathtcp=0,fips140=only  # off\n"
        self.assertEqual(LIST_VALUE.sub(r"\1", line), "      - GODEBUG=  # off\n")
        self.assertEqual(len(refusals(LIST_VALUE.sub(r"\1", line))), 1)

    def test_each_form(self):
        literal = (
            "services:\n"
            "  a:\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0\n"
            "      - \"GODEBUG=multipathtcp=0,fips140=only\"\n"
            "      - GODEBUG=multipathtcp=0  # MPTCP off\n"
            "  b:\n"
            "    environment:\n"
            "      GODEBUG: multipathtcp=0\n"
            "      'GODEBUG': \"multipathtcp=0\"\n"
            "      # GODEBUG=${COMMENTED_OUT}\n"
            "{# GODEBUG: {{ commented_out }} #}\n"
        )
        self.assertEqual(refusals(literal), [])
        for line in (
            "      - GODEBUG=${TRAEFIK_GODEBUG}",
            "      - GODEBUG=$TRAEFIK_GODEBUG",
            "      - \"GODEBUG=multipathtcp=0,${EXTRA}\"",
            "      - GODEBUG={{ traefik_godebug }}",
            "      - GODEBUG={% if fips %}fips140=only{% endif %}",
            "      - GODEBUG",
            "      - \"GODEBUG\"",
            "      GODEBUG: ${TRAEFIK_GODEBUG:-multipathtcp=0}",
            "      GODEBUG: \"multipathtcp=0, {{ extra }}\"",
            "      GODEBUG:",
            "      GODEBUG: ~",
            "      GODEBUG: >-",
            "      - GODEBUG=",
            "      - \"GODEBUG=\"",
            "      - GODEBUG=  # nothing",
            "      GODEBUG: ''",
            "      GODEBUG: \"\"",
            "    environment: {GODEBUG: fips140=on}",
        ):
            self.assertEqual(len(refusals("services:\n  a:\n    environment:\n" + line + "\n")), 1, line)


if __name__ == "__main__":
    unittest.main()
