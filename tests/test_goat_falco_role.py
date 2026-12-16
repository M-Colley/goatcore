#!/usr/bin/env python3
"""goat-falco's rules name every field goat-edr's Falco adapter reads, its apt
source is the one the site bundle mirrors, and its upstream rules are the
pinned ones.

goat-edr's Falco adapter (crates/goat-edr/src/falco.rs) translates a Falco JSON
line from its output_fields, and Falco puts a field there only when the rule's
output names it. So every field the adapter's table lists (the first of each
"else" chain), except a field that carries the command line, is in
goat_falco_output_fields, which every rule's output names
(roles/goat-falco/tests/render.yml checks the rendered rules). The role's
apt key pin and package list are the ones ops/goatbuilder/apt-sources.yaml
names for Falco. Falco loads goat's rule pack only: the unit's drop-in sets
rules_files on Falco's command line. Falco's own rules file and
the SigmaHQ rules, vendored as source material and loaded by no host, are the
files rules-build/sources.yaml pins, rules-build/out/ is what
rules-build/build.py writes from them, and every vendored Sigma rule is either
converted or listed in sigma/unmapped.yaml with its reason."""
import hashlib
import importlib.util
import re
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-falco"
BUILD = ROLE / "rules-build"
# Fields that carry a process's command line: no goat rule's output names one,
# so goat-edr's process.args stays empty for Falco events.
COMMAND_LINE = {"proc.cmdline", "proc.args", "proc.pcmdline", "proc.exeline"}


def load_build():
    spec = importlib.util.spec_from_file_location("goat_falco_rules_build", BUILD / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def adapter_fields():
    """The fields of falco.rs's table, without the fallbacks in "(else ...)"."""
    out = []
    for line in (ROOT / "crates/goat-edr/src/falco.rs").read_text().splitlines():
        m = re.match(r"//! \| (`.*?) \|", line)
        if not m or m.group(1).startswith("`Field"):
            continue
        cell = re.sub(r"\(else [^)]*\)", "", m.group(1))
        out += re.findall(r"`([a-z0-9_.]+)`", cell)
    return out


class GoatFalco(unittest.TestCase):
    def setUp(self):
        self.defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())

    def test_the_rules_name_every_field_the_adapter_reads(self):
        fields = adapter_fields()
        self.assertIn("evt.type", fields)
        named = set(self.defaults["goat_falco_output_fields"])
        missing = [f for f in fields if f not in named and f not in COMMAND_LINE]
        self.assertEqual(missing, [], "add them to goat_falco_output_fields")

    def test_no_output_field_carries_a_command_line(self):
        named = set(self.defaults["goat_falco_output_fields"])
        self.assertEqual(sorted(named & COMMAND_LINE), [])

    def test_the_bundle_mirrors_the_role_s_source_with_its_key_pin(self):
        src = yaml.safe_load((ROOT / "ops/goatbuilder/apt-sources.yaml").read_text())["sources"]["falco"]
        self.assertEqual(src["uri"], self.defaults["goat_falco_apt_uri"])
        self.assertEqual(src["key_url"], self.defaults["goat_falco_apt_key_url"])
        self.assertEqual(src["key_sha256"], "goat-falco:goat_falco_apt_key_sha256")
        self.assertEqual(src["packages"], "goat-falco:goat_falco_packages")
        self.assertRegex(self.defaults["goat_falco_apt_key_sha256"], r"^[0-9a-f]{64}$")

    def test_the_health_timer_writes_the_unit_state_series_edr_sensor_stopped_reads(self):
        sh = (ROLE / "templates/goat-falco-health.sh.j2").read_text()
        self.assertIn("goat_edr_sensor_falco.prom", sh)
        self.assertIn('goat_edr_sensor_unit_active{sensor="falco",unit="{{ goat_falco_service }}"} $up', sh)
        self.assertIn('mktemp "$out.XXXXXX"', sh)
        self.assertEqual(self.defaults["goat_falco_health_interval"], "60s")

    def test_falco_loads_goat_s_rule_pack_only(self):
        # The unit's arguments set rules_files to goat's pack, once; config.d,
        # which can only add to falco.yaml's list, names no rules file.
        args = self.defaults["goat_falco_args"]
        self.assertEqual([a for a in args if a.startswith("rules_files=")], ["rules_files={{ goat_falco_rules_path }}"])
        self.assertEqual(args[args.index("rules_files={{ goat_falco_rules_path }}") - 1], "-o")
        self.assertNotRegex((ROLE / "templates/goat-config.yaml.j2").read_text(), r"(?m)^rules_files:")
        dropin = (ROLE / "templates/goat-falco-dropin.conf.j2").read_text()
        self.assertEqual([l for l in dropin.splitlines() if l.startswith("ExecStart=")],
                         ["ExecStart=", "ExecStart=/usr/bin/falco {{ goat_falco_args | join(' ') }}"])
        self.assertEqual(sorted(p.name for p in (ROLE / "templates").glob("*rules*")), ["goat-rules.yaml.j2"])

    def test_it_is_off_until_a_goatnet_turns_it_on_and_rules_are_detect_only(self):
        self.assertIs(self.defaults["goat_falco_enabled"], False)
        self.assertEqual(self.defaults["goat_falco_rules_mode"], "detect-only")
        self.assertEqual(self.defaults["goat_falco_service"], "falco-modern-bpf.service")


class UpstreamRules(unittest.TestCase):
    def setUp(self):
        self.sources = yaml.safe_load((BUILD / "sources.yaml").read_text())

    def test_falco_s_own_rules_are_the_pinned_files(self):
        u = self.sources["falco_rules"]
        self.assertRegex(u["commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(u["license"], "Apache-2.0")
        for f in u["files"]:
            got = hashlib.sha256((ROLE / f["to"]).read_bytes()).hexdigest()
            self.assertEqual(got, f["sha256"], f"{f['to']} is not {f['from']} at {u['tag']}")
        self.assertIn("Apache License", (ROLE / "files/upstream/LICENSE").read_text()[:200])

    def test_the_sigma_rules_are_the_pinned_tree(self):
        s = self.sources["sigma"]
        self.assertRegex(s["commit"], r"^[0-9a-f]{40}$")
        root = ROLE / s["to"]
        lines = "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(root).as_posix()}\n"
            for p in sorted(root.rglob("*.yml"), key=lambda p: p.relative_to(root).as_posix().encode())
            if p.name != "unmapped.yaml"
        )
        self.assertEqual(hashlib.sha256(lines.encode()).hexdigest(), s["digest"])
        for rel in s["omitted"]:
            self.assertFalse((root / rel).exists(), f"{rel} is listed as omitted but vendored")
        self.assertIn("Detection Rule License (DRL) 1.1", (ROLE / s["license_text"]).read_text())

    def test_the_build_outputs_are_what_build_py_writes(self):
        r = subprocess.run([sys.executable, str(BUILD / "build.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_sigma_rule_is_converted_or_listed_with_its_reason(self):
        build = load_build()
        _, rules, unmapped = build.outputs()
        total = [p for p in (BUILD / "sigma").rglob("*.yml") if p.name != "unmapped.yaml"]
        self.assertEqual(len(rules) + len(unmapped), len(total))
        self.assertTrue(all(u["reason"] for u in unmapped))
        self.assertGreaterEqual(len(rules), 100)

    def test_third_party_licenses_names_both_rule_sets(self):
        text = (ROOT / "THIRD_PARTY_LICENSES.md").read_text()
        self.assertIn("https://github.com/falcosecurity/rules", text)
        self.assertIn("https://github.com/SigmaHQ/sigma", text)


class SigmaConversion(unittest.TestCase):
    def setUp(self):
        self.b = load_build()

    def rule(self, detection, category="process_creation"):
        return self.b.convert({"detection": detection}, category)

    def test_text_matches_ignore_case_and_keep_their_modifier(self):
        c = self.rule({"selection": {"Image|endswith": "/nc", "CommandLine|contains|all": ["-e", "sh"]},
                       "condition": "selection"})
        self.assertEqual(c, 'sigma_spawned_process and ((proc.exepath iglob "*/nc" and '
                            '(proc.exeline iglob "*-e*" and proc.exeline iglob "*sh*")))')

    def test_a_list_of_values_is_any_of_them(self):
        c = self.b.item_condition("process_creation", "Image|startswith", ["/tmp/", "/dev/shm/"])
        self.assertEqual(c, '(proc.exepath iglob "/tmp/*" or proc.exepath iglob "/dev/shm/*")')

    def test_a_glob_bracket_is_literal_and_a_backslash_does_not_map(self):
        self.assertEqual(self.b.glob_of("a[1]", None), "a[[]1]")
        with self.assertRaisesRegex(self.b.Unmapped, "backslash"):
            self.b.glob_of("a\\b", "contains")

    def test_network_fields_ports_and_networks(self):
        c = self.rule({"selection": {"Initiated": "true", "DestinationPort": [4444, 8080]},
                       "filter_main_local": {"DestinationIp|cidr": ["10.0.0.0/8"]},
                       "condition": "selection and not 1 of filter_main_*"}, "network_connection")
        self.assertEqual(c, "sigma_inet_connection and ((evt.type=connect and fd.sport in (4444, 8080))"
                            " and not fd.snet=10.0.0.0/8)")

    def test_a_parent_command_line_value_matches_the_parent_s_name_line_or_argv0(self):
        # proc.pcmdline starts with the parent's name, not its path, so a
        # value naming the parent's path is found through proc.pexe.
        c = self.b.item_condition("process_creation", "ParentCommandLine|contains|all", ["/bin/java", "tomcat"])
        self.assertEqual(c, '((proc.pcmdline iglob "*/bin/java*" or proc.pexe iglob "*/bin/java*")'
                            ' and (proc.pcmdline iglob "*tomcat*" or proc.pexe iglob "*tomcat*"))')
        c = self.b.item_condition("process_creation", "ParentCommandLine|exists", True)
        self.assertEqual(c, "proc.pcmdline exists")

    def test_condition_grammar(self):
        c = self.rule({"a": {"User": "root"}, "b": {"Image": "/x"}, "c": {"Image": "/y"},
                       "condition": "(a and not b) or c"})
        self.assertEqual(c, 'sigma_spawned_process and (((user.name iglob "root" and not proc.exepath iglob "/x")'
                            ' or proc.exepath iglob "/y"))')
        c = self.rule({"a": {"User": "root"}, "b": {"Image": "/x"}, "condition": "not (a and b)"})
        self.assertEqual(c, 'sigma_spawned_process and (not (user.name iglob "root" and proc.exepath iglob "/x"))')
        c = self.rule({"selection_a": {"User": "a"}, "selection_b": {"User": "b"}, "condition": "all of selection_*"})
        self.assertEqual(c, 'sigma_spawned_process and ((user.name iglob "a" and user.name iglob "b"))')

    def test_what_does_not_map_says_why(self):
        cases = [
            ({"selection": {"CommandLine|re": "x.*"}, "condition": "selection"}, "modifier re"),
            ({"selection": {"LogonId": 0}, "condition": "selection"}, "field LogonId"),
            ({"keywords": ["evil"], "condition": "keywords"}, "keyword"),
            ({"selection": {"User": "a"}, "condition": "selection | count() > 3"}, "aggregation"),
            ({"selection": {"User": "a"}, "condition": "1 of filter_*"}, "no selection matches"),
            ({"selection": {"CommandLine|contains": "{{ x }}"}, "condition": "selection"}, "template markup"),
        ]
        for det, why in cases:
            with self.assertRaisesRegex(self.b.Unmapped, why):
                self.rule(det)


if __name__ == "__main__":
    unittest.main()
