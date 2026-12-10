"""The four promises of goatbuilder 1.0 are tests (docs/design/goatbuilder-v1-gate.md, group A).

Each test below is a gate row's "Proven by" made executable, against the kept
baseline of the last release (baseline.yaml names it):

  A3  no command or flag of the last release is gone without a deprecation entry
  A4  every kept `-o json` / `-o yaml` document of the last release is still
      produced, as a superset: no field removed or retyped, the same version

The unit tests build a violation of each rule and show the check refuses it.
The whole check against a build runs when GOATBUILDER_BIN names one:

  GOATBUILDER_BIN=crates/target/debug/goatbuilder python3 ops/goatbuilder/compat/test_compat.py

Needs PyYAML (pip install pyyaml).
"""
from __future__ import annotations

import copy
import datetime
import importlib.util
import json
import re
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))

_spec = importlib.util.spec_from_file_location("compat", os.path.join(HERE, "compat.py"))
compat = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compat)

REFERENCE = """# goatbuilder — command reference

## `goatbuilder`

Build and ship

**Options**

| Flag | Description | Default |
|---|---|---|
| `--output, -o <OUTPUT>` | Output format | `table` |
| `--yes` | Confirm |  |

**Subcommands**

- [`goatbuilder deploy`](#goatbuilder-deploy) — Deploy

## `goatbuilder deploy`

Put the pin onto one environment

**Arguments**

| Argument | Description |
|---|---|
| `[COMPONENT]` | The component |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env, -e <ENV>` | The environment |  |
| `--dry-run` | Print, do nothing |  |

## `goatbuilder promote graduate`

Verify the hop gates

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` |  |
"""


def surface():
    return compat.parse_reference(REFERENCE)


class ReadsTheReference(unittest.TestCase):
    def test_commands_flags_aliases_and_arguments(self):
        s = surface()
        self.assertEqual(sorted(s), ["goatbuilder", "goatbuilder deploy", "goatbuilder promote graduate"])
        self.assertEqual(s["goatbuilder"]["flags"], {"--output": True, "-o": True, "--yes": False})
        self.assertEqual(s["goatbuilder deploy"]["flags"], {"--env": True, "-e": True, "--dry-run": False})
        self.assertEqual(s["goatbuilder deploy"]["args"], [{"name": "COMPONENT", "required": False}])
        self.assertEqual(s["goatbuilder promote graduate"]["args"], [{"name": "COMPONENT", "required": True}])


class A3CommandSurface(unittest.TestCase):
    def test_the_same_surface_passes(self):
        self.assertEqual(compat.surface_problems(surface(), surface(), []), [])

    def test_an_added_flag_or_command_passes(self):
        new = surface()
        new["goatbuilder deploy"]["flags"]["--wait"] = False
        new["goatbuilder federate"] = {"flags": {}, "args": []}
        self.assertEqual(compat.surface_problems(surface(), new, []), [])

    def test_a_removed_flag_is_refused(self):
        new = surface()
        del new["goatbuilder deploy"]["flags"]["--dry-run"]
        p = compat.surface_problems(surface(), new, [])
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --dry-run", p[0])

    def test_a_renamed_flag_is_refused(self):
        new = surface()
        del new["goatbuilder deploy"]["flags"]["--env"]
        new["goatbuilder deploy"]["flags"]["--environment"] = True
        p = compat.surface_problems(surface(), new, [])
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env", p[0])

    def test_a_removed_short_alias_is_refused(self):
        new = surface()
        del new["goatbuilder"]["flags"]["-o"]
        self.assertIn("goatbuilder -o", compat.surface_problems(surface(), new, [])[0])

    def test_a_removed_command_is_refused(self):
        new = surface()
        del new["goatbuilder promote graduate"]
        p = compat.surface_problems(surface(), new, [])
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder promote graduate", p[0])

    def test_a_flag_that_stops_taking_a_value_is_refused(self):
        new = surface()
        new["goatbuilder deploy"]["flags"]["--env"] = False
        self.assertIn("goatbuilder deploy --env", compat.surface_problems(surface(), new, [])[0])

    def test_an_optional_argument_made_required_is_refused(self):
        new = surface()
        new["goatbuilder deploy"]["args"][0]["required"] = True
        self.assertIn("goatbuilder deploy", compat.surface_problems(surface(), new, [])[0])

    def test_a_removed_argument_is_refused(self):
        new = surface()
        new["goatbuilder promote graduate"]["args"] = []
        self.assertIn("goatbuilder promote graduate", compat.surface_problems(surface(), new, [])[0])

    def test_a_deprecation_entry_names_the_removal_and_it_passes(self):
        new = surface()
        del new["goatbuilder deploy"]["flags"]["--env"]
        del new["goatbuilder promote graduate"]
        deps = [
            {"command": "goatbuilder deploy", "flag": "--env", "replacement": "--environment", "deprecated_in": "goatbuilder/v0.6.0"},
            {"command": "goatbuilder promote graduate", "replacement": "goatbuilder promote hop", "deprecated_in": "goatbuilder/v0.6.0"},
        ]
        self.assertEqual(compat.surface_problems(surface(), new, deps), [])

    def test_a_deprecation_entry_without_its_replacement_is_refused(self):
        deps = [{"command": "goatbuilder deploy", "flag": "--env", "deprecated_in": "goatbuilder/v0.6.0"}]
        self.assertTrue(compat.deprecation_problems(deps))


class A1DeprecationPeriod(unittest.TestCase):
    """From 1.0, an entry excuses a removal only after its period (ADR 1228,
    "The deprecation period"): a major release, two later minor releases (of
    any major) and 90 days from the release that first warned. The release that
    first warned is the one whose shipped deprecations.yaml names the item: a
    binary of it printed the warning."""

    ENV = {"command": "goatbuilder deploy", "flag": "--env", "replacement": "--environment", "deprecated_in": "goatbuilder/v1.2.0"}
    TAGS = {
        "goatbuilder/v1.2.0": datetime.date(2027, 1, 10),
        "goatbuilder/v1.3.0": datetime.date(2027, 1, 20),
        "goatbuilder/v1.4.0": datetime.date(2027, 2, 1),
    }

    def removed(self):
        new = surface()
        del new["goatbuilder deploy"]["flags"]["--env"]
        return new

    SHIPPED = {"goatbuilder/v1.2.0": [ENV], "goatbuilder/v1.3.0": [ENV], "goatbuilder/v1.4.0": [ENV]}

    def problems(self, base_release="goatbuilder/v1.4.0", version="2.0.0", deps=None, tags=None, today=datetime.date(2027, 4, 10), shipped=None, base_version="1.4.0"):
        return compat.period_problems(
            surface(), self.removed(), [self.ENV] if deps is None else deps,
            base_release, version, self.TAGS if tags is None else tags, today,
            self.SHIPPED if shipped is None else shipped, base_version,
        )

    def test_a_removal_lands_only_in_the_pull_request_that_sets_the_major_version(self):
        """The base branch already at 2.0.0 means the version pull request has
        merged; its tag goes on that merge, so a removal merged after it ships
        in 2.1.0, a minor release. Only the pull request that moves the
        version from 1.x to 2.0.0 may carry it."""
        self.assertEqual(self.problems(base_version="1.4.0"), [])
        p = self.problems(base_version="2.0.0")
        self.assertEqual(len(p), 1, p)
        self.assertIn("the base branch is already at 2.0.0", p[0])
        self.assertIn("the pull request that sets the version to 2.0.0", p[0])

    def test_a_base_version_that_cannot_be_read_is_refused(self):
        p = self.problems(base_version="")
        self.assertEqual(len(p), 1, p)
        self.assertIn("cannot read the base branch's version", p[0])

    def test_a_backdated_entry_is_refused(self):
        """An entry that names a release whose shipped list did not carry it: no
        binary of that release warned, so its period has not begun."""
        p = self.problems(shipped={"goatbuilder/v1.2.0": [], "goatbuilder/v1.3.0": [], "goatbuilder/v1.4.0": []})
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env", p[0])
        self.assertIn("goatbuilder/v1.2.0", p[0])
        self.assertIn("did not name it", p[0])

    def test_an_entry_present_in_the_list_its_release_shipped_passes(self):
        other = {"command": "goatbuilder deploy", "flag": "--dry-run", "replacement": "--plan", "deprecated_in": "goatbuilder/v1.2.0"}
        self.assertEqual(self.problems(shipped={"goatbuilder/v1.2.0": [other, dict(self.ENV, replacement="--environment (reworded later)")]}), [])

    def test_a_release_whose_shipped_list_cannot_be_read_is_refused(self):
        p = self.problems(shipped={})
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder/v1.2.0:ops/goatbuilder/compat/deprecations.yaml", p[0])

    def test_later_minor_releases_of_a_later_major_count(self):
        """Deprecated in the last minor of a major: the minors of the next major
        count, and a x.0.0 release is not a minor release."""
        env = dict(self.ENV, deprecated_in="goatbuilder/v1.9.0")
        tags = {"goatbuilder/v1.9.0": datetime.date(2027, 1, 10), "goatbuilder/v2.0.0": datetime.date(2027, 2, 1),
                "goatbuilder/v2.1.0": datetime.date(2027, 3, 1), "goatbuilder/v2.2.0": datetime.date(2027, 4, 1)}
        shipped = {"goatbuilder/v1.9.0": [env]}
        args = dict(base_release="goatbuilder/v2.2.0", version="3.0.0", deps=[env], tags=tags, today=datetime.date(2027, 4, 10), shipped=shipped)
        self.assertEqual(self.problems(**args), [])
        tags_one = {k: v for k, v in tags.items() if k != "goatbuilder/v2.2.0"}
        p = self.problems(**dict(args, base_release="goatbuilder/v2.1.0", tags=tags_one))
        self.assertEqual(len(p), 1, p)
        self.assertIn("1 minor release(s)", p[0])
        self.assertIn("goatbuilder/v2.1.0", p[0])

    def test_a_minor_release_tagged_after_the_build_s_version_does_not_count(self):
        tags = dict(self.TAGS)
        del tags["goatbuilder/v1.4.0"]
        tags["goatbuilder/v2.1.0"] = datetime.date(2027, 3, 1)
        p = self.problems(base_release="goatbuilder/v1.3.0", tags=tags)
        self.assertEqual(len(p), 1, p)
        self.assertIn("1 minor release(s)", p[0])

    def test_a_build_whose_version_is_already_tagged_is_past_its_release(self):
        """The version comes from crates/goatbuilder/Cargo.toml, so main carries
        X.0.0 from its version pull request until the next one. Once X.0.0 is
        tagged, a removal on main would ship in a later minor: refused."""
        tags = dict(self.TAGS, **{"goatbuilder/v2.0.0": datetime.date(2027, 4, 9)})
        p = self.problems(tags=tags)
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder/v2.0.0 is already tagged", p[0])

    def test_a_removal_after_the_whole_period_passes(self):
        self.assertEqual(self.problems(), [])

    def test_on_a_0_x_baseline_an_entry_excuses_a_removal_at_once(self):
        self.assertEqual(self.problems(base_release="goatbuilder/v0.7.0", version="0.8.0", tags={}), [])

    def test_a_removal_before_the_next_major_is_refused(self):
        p = self.problems(version="1.5.0")
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env", p[0])
        self.assertIn("2.0.0", p[0])

    def test_an_unreadable_build_version_is_the_same_major(self):
        # One reading for both checks (goatbuilder_version, _major): a version that is
        # not <x.y.z>, or none at all, never counts as a later major.
        for version in ("", "x.y.z", "2", "2.0"):
            p = self.problems(version=version)
            self.assertEqual(len(p), 1, (version, p))
            self.assertIn("major release", p[0])

    def test_an_unreadable_build_version_is_named_as_such(self):
        p = self.problems(version="")
        self.assertIn("a build of an unreadable version", p[0])

    def test_one_helper_reads_the_build_version(self):
        self.assertFalse(hasattr(compat, "_build_version"))

    def test_a_checkout_without_the_crate_reads_as_no_version(self):
        import tempfile
        with tempfile.TemporaryDirectory() as repo:
            self.assertEqual(compat.goatbuilder_version(repo), "")

    def test_a_removal_with_fewer_than_two_later_minor_releases_is_refused(self):
        tags = {k: v for k, v in self.TAGS.items() if k != "goatbuilder/v1.4.0"}
        p = self.problems(tags=tags)
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env", p[0])
        self.assertIn("two minor releases", p[0])
        self.assertIn("goatbuilder/v1.3.0", p[0])

    def test_a_removal_inside_the_90_days_names_the_date_compared_and_the_end(self):
        p = self.problems(today=datetime.date(2027, 4, 9))
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env", p[0])
        self.assertIn("compared against 2027-04-09 (UTC)", p[0])
        self.assertIn("the 90 days from goatbuilder/v1.2.0 (tagged 2027-01-10) end on 2027-04-10", p[0])

    def test_an_entry_whose_release_is_not_tagged_is_refused(self):
        tags = {k: v for k, v in self.TAGS.items() if k != "goatbuilder/v1.2.0"}
        p = self.problems(tags=tags)
        self.assertEqual(len(p), 1, p)
        self.assertIn("no tag goatbuilder/v1.2.0", p[0])

    def test_an_entry_whose_item_is_still_there_is_not_held_to_the_period(self):
        new = surface()
        self.assertEqual(compat.period_problems(surface(), new, [self.ENV], "goatbuilder/v1.2.0", "1.3.0", {}, datetime.date(2027, 1, 11), {}, "1.2.0"), [])

    def test_a_removed_command_and_a_removed_value_are_held_to_it_too(self):
        new = surface()
        del new["goatbuilder promote graduate"]
        cmd = {"command": "goatbuilder promote graduate", "replacement": "goatbuilder promote hop", "deprecated_in": "goatbuilder/v1.2.0"}
        p = compat.period_problems(surface(), new, [cmd], "goatbuilder/v1.4.0", "1.5.0", self.TAGS, datetime.date(2027, 4, 10), {"goatbuilder/v1.2.0": [cmd]}, "1.4.0")
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder promote graduate", p[0])
        base = surface()
        base["goatbuilder deploy"]["values"] = {"--env": ["door", "hall"]}
        new = surface()
        new["goatbuilder deploy"]["values"] = {"--env": ["hall"]}
        val = {"command": "goatbuilder deploy", "flag": "--env", "value": "door", "replacement": "--env hall", "deprecated_in": "goatbuilder/v1.2.0"}
        p = compat.period_problems(base, new, [val], "goatbuilder/v1.4.0", "2.0.0", self.TAGS, datetime.date(2027, 4, 9), {"goatbuilder/v1.2.0": [val]}, "1.4.0")
        self.assertEqual(len(p), 1, p)
        self.assertIn("goatbuilder deploy --env door", p[0])

    def test_the_check_reads_the_build_version_and_the_tag_dates_from_the_checkout(self):
        import subprocess
        import tempfile

        class Base:
            release = "goatbuilder/v1.4.0"

            def surface(self):
                return surface()

        with tempfile.TemporaryDirectory() as repo:
            def git(*a, when="2027-01-10T12:00:00+00:00"):
                env = dict(os.environ, GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when,
                           GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
                subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.org",
                                "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *a],
                               check=True, capture_output=True, env=env)
            os.makedirs(os.path.join(repo, "crates", "goatbuilder"))
            with open(os.path.join(repo, "crates", "goatbuilder", "Cargo.toml"), "w") as f:
                f.write('[package]\nname = "goatbuilder"\nversion = "1.5.0"\n')
            git("init", "-q")
            git("add", ".")
            git("commit", "-q", "-m", "x")
            for tag, when in (("v1.2.0", "2027-01-10T23:30:00-05:00"), ("v1.3.0", "2027-01-20T12:00:00+00:00"), ("v1.4.0", "2027-02-01T12:00:00+00:00")):
                git("tag", "-a", "-m", tag, f"goatbuilder/{tag}", when=when)
            self.assertEqual(compat.release_tag_dates(repo)["goatbuilder/v1.2.0"], datetime.date(2027, 1, 11), "the date in UTC")
            p = compat.period_rows(repo, Base(), self.removed(), [self.ENV], today=datetime.date(2027, 5, 1))
            self.assertEqual(len(p), 1, p)
            self.assertIn("removed in 1.5.0", p[0])

    def _tagged_repo(self, repo, version, listed_at_v120, base="1.4.0"):
        """A checkout at `version` with the three releases tagged, and v1.2.0's
        deprecations.yaml naming ENV or not."""
        import subprocess

        def git(*a, when="2027-01-10T12:00:00+00:00"):
            env = dict(os.environ, GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when,
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.org",
                            "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *a],
                           check=True, capture_output=True, env=env)

        def write(rel, text):
            os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
            with open(os.path.join(repo, rel), "w") as f:
                f.write(text)

        listed = "deprecations:\n  - {command: goatbuilder deploy, flag: --env, replacement: --environment, deprecated_in: goatbuilder/v1.2.0}\n"
        git("init", "-q")
        write("ops/goatbuilder/compat/deprecations.yaml", listed if listed_at_v120 else "deprecations: []\n")
        write("crates/goatbuilder/Cargo.toml", '[package]\nname = "goatbuilder"\nversion = "1.2.0"\n')
        git("add", ".")
        git("commit", "-q", "-m", "1.2.0")
        git("tag", "-a", "-m", "v1.2.0", "goatbuilder/v1.2.0")
        write("ops/goatbuilder/compat/deprecations.yaml", listed)
        git("commit", "-q", "--allow-empty", "-am", "list", when="2027-01-15T12:00:00+00:00")
        for tag, when in (("v1.3.0", "2027-01-20T12:00:00+00:00"), ("v1.4.0", "2027-02-01T12:00:00+00:00")):
            git("tag", "-a", "-m", tag, f"goatbuilder/{tag}", when=when)
        # As CI checks a pull request out: the merge of the pull request's commit
        # into its base, so the base is the merge's first parent.
        write("crates/goatbuilder/Cargo.toml", f'[package]\nname = "goatbuilder"\nversion = "{base}"\n')
        git("commit", "-q", "--allow-empty", "-am", f"base {base}", when="2027-04-19T12:00:00+00:00")
        git("branch", "-q", "base")
        git("checkout", "-q", "-b", "pr")
        write("crates/goatbuilder/Cargo.toml", f'[package]\nname = "goatbuilder"\nversion = "{version}"\n')
        git("commit", "-q", "--allow-empty", "-am", version, when="2027-04-20T12:00:00+00:00")
        git("checkout", "-q", "base")
        git("merge", "-q", "--no-ff", "-m", "merge", "pr", when="2027-04-20T13:00:00+00:00")

    def test_the_check_reads_the_list_each_release_shipped_from_its_tag(self):
        import tempfile

        class Base:
            release = "goatbuilder/v1.4.0"

            def surface(self):
                return surface()

        with tempfile.TemporaryDirectory() as repo:
            self._tagged_repo(repo, "2.0.0", listed_at_v120=True)
            self.assertEqual(compat.shipped_deprecations(repo, "goatbuilder/v1.2.0"), [self.ENV])
            self.assertIsNone(compat.shipped_deprecations(repo, "goatbuilder/v9.9.9"))
            self.assertEqual(compat.period_rows(repo, Base(), self.removed(), [self.ENV], today=datetime.date(2027, 5, 1)), [])
        with tempfile.TemporaryDirectory() as repo:
            self._tagged_repo(repo, "2.0.0", listed_at_v120=False)
            p = compat.period_rows(repo, Base(), self.removed(), [self.ENV], today=datetime.date(2027, 5, 1))
            self.assertEqual(len(p), 1, p)
            self.assertIn("did not name it", p[0])
        with tempfile.TemporaryDirectory() as repo:
            self._tagged_repo(repo, "2.0.0", listed_at_v120=True, base="2.0.0")
            self.assertEqual(compat.base_branch_version(repo), "2.0.0")
            p = compat.period_rows(repo, Base(), self.removed(), [self.ENV], today=datetime.date(2027, 5, 1))
            self.assertEqual(len(p), 1, p)
            self.assertIn("the base branch is already at 2.0.0", p[0])

    def test_tag_dates_are_read_from_the_annotated_tags(self):
        tags = compat.release_tag_dates(REPO)
        if "goatbuilder/v0.7.0" not in tags:
            self.skipTest("this checkout has no goatbuilder release tags")
        self.assertEqual(tags["goatbuilder/v0.7.0"], datetime.date(2026, 11, 14))


HELP = """Print a shell completion script

Usage: goatbuilder completion [OPTIONS] <SHELL>

Arguments:
  <SHELL>  The shell to generate for [possible values: bash, elvish, fish, powershell,
           zsh]

Options:
  -o, --output <OUTPUT>  Output format: a table for a person; JSON or YAML for a program [default:
                         table] [possible values: table, json, yaml]
      --yes              Confirm a declarative verb without prompting (for automation)
      --color <COLOR>    Color the table's ok/FAIL glyph and verdict [default: auto] [possible
                         values: auto, always, never]
  -h, --help             Print help
"""


class A3FlagValues(unittest.TestCase):
    """A value a flag or argument accepted in the last release is still accepted."""

    def test_the_help_s_possible_values_are_read_even_when_wrapped(self):
        self.assertEqual(compat.parse_values(HELP), {
            "<SHELL>": ["bash", "elvish", "fish", "powershell", "zsh"],
            "--output": ["table", "json", "yaml"],
            "--color": ["auto", "always", "never"],
        })

    def test_the_long_help_form_is_read_too(self):
        long_form = """Options:
  -o, --output <OUTPUT>
          Output format: a table for a person; JSON or YAML for a program
          
          [default: table]
          [possible values: table, json, yaml]

  -C, --repo <DIR>
          The repository root
"""
        self.assertEqual(compat.parse_values(long_form), {"--output": ["table", "json", "yaml"]})

    def surfaces(self):
        base = {"goatbuilder completion": {"flags": {"--output": True}, "args": [{"name": "SHELL", "required": True}],
                                           "values": {"--output": ["table", "json", "yaml"], "<SHELL>": ["bash", "zsh"]}}}
        return base, copy.deepcopy(base)

    def test_the_same_values_pass_and_an_added_value_passes(self):
        base, new = self.surfaces()
        new["goatbuilder completion"]["values"]["--output"].append("csv")
        self.assertEqual(compat.surface_problems(base, new, []), [])

    def test_a_removed_value_is_refused(self):
        base, new = self.surfaces()
        new["goatbuilder completion"]["values"]["--output"].remove("yaml")
        p = compat.surface_problems(base, new, [])
        self.assertEqual(len(p), 1, p)
        self.assertIn("--output", p[0])
        self.assertIn("yaml", p[0])

    def test_a_removed_argument_value_is_refused(self):
        base, new = self.surfaces()
        new["goatbuilder completion"]["values"]["<SHELL>"] = ["bash"]
        self.assertIn("zsh", compat.surface_problems(base, new, [])[0])

    def test_a_flag_that_stops_listing_values_is_refused(self):
        base, new = self.surfaces()
        del new["goatbuilder completion"]["values"]["--output"]
        self.assertTrue(compat.surface_problems(base, new, []))

    def test_a_deprecation_entry_names_the_value_and_it_passes(self):
        base, new = self.surfaces()
        new["goatbuilder completion"]["values"]["--output"].remove("yaml")
        deps = [{"command": "goatbuilder completion", "flag": "--output", "value": "yaml", "replacement": "json", "deprecated_in": "goatbuilder/v0.6.0"}]
        self.assertEqual(compat.surface_problems(base, new, deps), [])

    def test_a_value_entry_without_its_flag_is_refused(self):
        self.assertTrue(compat.deprecation_problems([{"command": "goatbuilder join-node", "value": "door", "replacement": "mesh", "deprecated_in": "goatbuilder/v0.6.0"}]))

    def test_the_kept_surface_holds_the_release_s_values(self):
        s = compat.Baseline(HERE).surface()
        self.assertEqual(s["goatbuilder"]["values"]["--output"], ["table", "json", "yaml"])
        self.assertIn("zsh", s["goatbuilder completion"]["values"]["<SHELL>"])


class A4Documents(unittest.TestCase):
    BASE = {
        "schema": "goatbuilder.output/v1",
        "verb": "status",
        "ok": False,
        "exit": 3,
        "checks": [{"name": "dev/a/portal", "ok": False, "detail": "pending"}],
    }

    def test_the_same_document_passes(self):
        self.assertEqual(compat.document_problems(self.BASE, copy.deepcopy(self.BASE)), [])

    def test_other_values_of_the_same_shape_pass(self):
        new = copy.deepcopy(self.BASE)
        new["ok"], new["exit"] = True, 0
        new["checks"] = [{"name": "x", "ok": True, "detail": "converged"}] * 3
        self.assertEqual(compat.document_problems(self.BASE, new), [])

    def test_an_added_field_passes(self):
        new = copy.deepcopy(self.BASE)
        new["inputs"] = []
        new["checks"][0]["log"] = "/var/log/x"
        self.assertEqual(compat.document_problems(self.BASE, new), [])

    def test_a_removed_field_is_refused(self):
        new = copy.deepcopy(self.BASE)
        del new["verb"]
        p = compat.document_problems(self.BASE, new)
        self.assertEqual(len(p), 1, p)
        self.assertIn("verb", p[0])

    def test_a_field_removed_inside_a_list_is_refused(self):
        new = copy.deepcopy(self.BASE)
        del new["checks"][0]["detail"]
        self.assertIn("checks[].detail", compat.document_problems(self.BASE, new)[0])

    def test_a_retyped_field_is_refused(self):
        new = copy.deepcopy(self.BASE)
        new["exit"] = "3"
        self.assertIn("exit", compat.document_problems(self.BASE, new)[0])

    def test_a_list_that_comes_back_empty_is_refused(self):
        new = copy.deepcopy(self.BASE)
        new["checks"] = []
        self.assertIn("checks", compat.document_problems(self.BASE, new)[0])

    def test_a_version_added_to_a_document_that_had_none_passes(self):
        base = {"code": "GB-008", "title": "t"}
        self.assertEqual(compat.document_problems(base, {"schema": "goat-errors.entry/v1", "code": "GB-009", "title": "u"}), [])

    def test_a_version_removed_is_refused(self):
        new = copy.deepcopy(self.BASE)
        del new["schema"]
        self.assertTrue(compat.document_problems(self.BASE, new))

    def test_a_changed_version_is_refused(self):
        new = copy.deepcopy(self.BASE)
        new["schema"] = "goatbuilder.output/v2"
        self.assertIn("schema", compat.document_problems(self.BASE, new)[0])


class A4ConditionalFields(unittest.TestCase):
    """A field a format carries only on some entries (conditional.yaml) may be absent
    from the others, and must stay on every entry its condition names."""

    @staticmethod
    def _lexical(code: str, at: int, score: float) -> dict:
        entry = {"code": code, "tool": "goatbuilder", "title": "t", "what": "w", "causes": ["c"], "fixes": ["f"], "read": "r", "exit": 1, "matches": ["m"]}
        return {"code": code, "layer": "lexical", "evidence": f"3 shared words, score {score:.2f}", "at": at, "score": score, "entry": entry}

    def setUp(self):
        # A refusal with no code of its own, as an earlier release printed it: its
        # interpretation holds lexical guesses, each with its score. The tests own
        # this sample, so a refresh of a kept document cannot change what they test.
        self.base = {
            "schema": "goatbuilder.error/v1",
            "error": "the peering is not declared",
            "interpretation": {
                "schema": "goat-errors.interpretation/v1",
                "summary": "the peering is not declared",
                "hits": [self._lexical("GB-066", 0, 0.56), self._lexical("GB-025", 1, 0.50)],
                "unrecognised": True,
            },
        }
        self.cond = compat.Baseline(HERE).conditional()

    def _coded(self, doc):
        """The same refusal once it has its own code: one hit of layer `code`, no score."""
        new = copy.deepcopy(doc)
        hit = copy.deepcopy(new["interpretation"]["hits"][0])
        hit.update({"code": "GB-999", "layer": "code", "evidence": "goatbuilder: GB-999 the peering is not declared", "at": 0})
        hit.pop("score")
        new["interpretation"]["hits"] = [hit]
        new["interpretation"]["unrecognised"] = False
        return new

    def test_a_refusal_that_gains_its_own_code_keeps_the_promise(self):
        self.assertEqual(compat.document_problems(self.base, self._coded(self.base), self.cond), [])

    def test_a_lexical_hit_that_loses_its_score_is_refused(self):
        new = copy.deepcopy(self.base)
        new["interpretation"]["hits"][1].pop("score")
        p = compat.document_problems(self.base, new, self.cond)
        self.assertEqual(len(p), 1, p)
        self.assertIn("interpretation.hits[1].score", p[0])
        self.assertIn("lexical", p[0])

    def test_a_field_the_list_does_not_name_is_still_refused(self):
        new = self._coded(self.base)
        new["interpretation"]["hits"][0].pop("evidence")
        p = compat.document_problems(self.base, new, self.cond)
        self.assertEqual(p, ["interpretation.hits[].evidence: the field is gone"])

    def test_a_score_that_changes_type_is_refused(self):
        new = copy.deepcopy(self.base)
        new["interpretation"]["hits"][0]["score"] = "high"
        p = compat.document_problems(self.base, new, self.cond)
        self.assertTrue(any("interpretation.hits[0].score" in x and "number" in x for x in p), p)

    def test_the_list_is_well_formed_and_names_its_reason(self):
        self.assertEqual(compat.conditional_problems(self.cond), [])
        self.assertTrue(compat.conditional_problems([{"format": "x/v1", "items": "hits[]", "field": "score", "present_when": {"layer": "lexical"}}]))
        self.assertTrue(compat.conditional_problems([{"format": "x/v1", "items": "hits", "field": "score", "present_when": {"layer": "lexical"}, "reason": "r"}]))


class A4ExitCodes(unittest.TestCase):
    """A kept exit code moves only with its reason (README, "Changing a surface on purpose")."""

    def test_the_release_s_exit_passes(self):
        self.assertEqual(compat.exit_problems({"name": "d", "exit": 2, "release_exit": 2}), [])

    def test_an_edited_exit_with_no_reason_is_refused(self):
        p = compat.exit_problems({"name": "validate-not-yaml", "exit": 1, "release_exit": 2})
        self.assertEqual(len(p), 1, p)
        self.assertIn("validate-not-yaml", p[0])
        self.assertIn("exit_changed", p[0])

    def test_an_edited_exit_with_its_reason_passes(self):
        d = {"name": "d", "exit": 1, "release_exit": 2, "exit_changed": "a config that is not YAML is GB-025"}
        self.assertEqual(compat.exit_problems(d), [])

    def test_an_empty_reason_is_no_reason(self):
        self.assertTrue(compat.exit_problems({"name": "d", "exit": 1, "release_exit": 2, "exit_changed": " "}))

    def test_a_kept_document_without_the_release_s_exit_is_refused(self):
        self.assertTrue(compat.exit_problems({"name": "d", "exit": 1}))

    def test_a_reason_must_be_words(self):
        for reason in (True, [""], ["x"], 1, {"why": "x"}):
            self.assertTrue(compat.exit_problems({"name": "d", "exit": 1, "release_exit": 2, "exit_changed": reason}), reason)

    def test_a_hand_edited_release_exit_is_refused(self):
        b = compat.Baseline(HERE)
        docs = copy.deepcopy(b.documents())
        d = next(x for x in docs if x["name"] == "validate-not-yaml")
        d["exit"], d["release_exit"] = 1, 1
        p = compat.release_values_problems(b.release, docs, b.meta)
        self.assertEqual(len(p), 1, p)
        self.assertIn("release_exit", p[0])

    def test_the_kept_release_values_match_their_digest(self):
        b = compat.Baseline(HERE)
        self.assertEqual(compat.release_values_problems(b.release, b.documents(), b.meta), [])

    def test_editing_exit_alone_does_not_touch_the_digest(self):
        b = compat.Baseline(HERE)
        docs = copy.deepcopy(b.documents())
        d = next(x for x in docs if x["name"] == "validate-not-yaml")
        d["exit"], d["exit_changed"] = 1, "a config that is not YAML is GB-025"
        self.assertEqual(compat.release_values_problems(b.release, docs, b.meta), [])

    def test_every_kept_document_records_the_release_s_exit(self):
        for d in compat.Baseline(HERE).documents():
            self.assertEqual(compat.exit_problems(d), [], d)


class A4ExitCodesFrozenFrom10(unittest.TestCase):
    """From a 1.0 baseline a kept exit code is promised (ADR 1228): `exit_changed:`
    moves it only in a later major release. Before 1.0 the reason is enough."""

    MOVED = {"name": "validate-not-yaml", "exit": 1, "release_exit": 2, "exit_changed": "a config that is not YAML is GB-025"}

    def problems(self, d, base="goatbuilder/v1.0.0", version="1.1.0"):
        return compat.exit_problems(d, base, version)

    def test_a_0x_baseline_still_takes_a_reason(self):
        self.assertEqual(self.problems(self.MOVED, "goatbuilder/v0.7.0", "0.7.1"), [])

    def test_a_1x_baseline_refuses_a_moved_exit_with_its_reason(self):
        p = self.problems(self.MOVED)
        self.assertEqual(len(p), 1, p)
        self.assertIn("validate-not-yaml", p[0])
        self.assertIn("ADR 1228", p[0])
        self.assertIn("major release", p[0])
        self.assertIn("restore 2", p[0])

    def test_a_1x_baseline_refuses_a_reason_left_on_an_unmoved_exit(self):
        d = {"name": "d", "exit": 2, "release_exit": 2, "exit_changed": "left over"}
        p = self.problems(d)
        self.assertEqual(len(p), 1, p)
        self.assertIn("exit_changed", p[0])

    def test_a_1x_baseline_passes_the_release_s_exit(self):
        self.assertEqual(self.problems({"name": "d", "exit": 2, "release_exit": 2}), [])

    def test_a_later_major_build_moves_an_exit_with_its_reason(self):
        self.assertEqual(self.problems(self.MOVED, "goatbuilder/v1.4.0", "2.0.0"), [])

    def test_a_later_major_build_still_needs_the_reason(self):
        d = {"name": "d", "exit": 1, "release_exit": 2}
        self.assertTrue(self.problems(d, "goatbuilder/v1.4.0", "2.0.0"))

    def test_an_unreadable_build_version_is_the_same_major(self):
        for version in ("", "x.y.z", None):
            self.assertTrue(self.problems(self.MOVED, "goatbuilder/v1.0.0", version), version)

    def test_an_unreadable_baseline_release_is_refused(self):
        self.assertTrue(self.problems(self.MOVED, "goatbuilder/latest", "1.0.0"))

    def test_the_message_names_no_date(self):
        p = self.problems(self.MOVED)
        self.assertNotRegex(p[0], r"\d{4}-\d{2}-\d{2}")

    def test_the_build_version_is_the_crate_s(self):
        v = compat.goatbuilder_version(os.path.join(HERE, "..", "..", ".."))
        self.assertRegex(v, r"^\d+\.\d+\.\d+")


class A4MachineDependent(unittest.TestCase):
    """A document whose rows depend on the machine that runs it (`doctor`: this
    machine's tools, credentials and network) is kept with `machine_dependent:`
    and its reason. Its exit code is not compared, and in each list only the
    fields every entry of the release's document carried are held, so a row that
    passes here and fails there (and so lacks or gains `fix`) is no break. The
    envelope and its version are held as for any document (README, "A document
    that depends on the machine")."""

    BASE = {
        "schema": "goatbuilder.output/v1",
        "verb": "doctor",
        "ok": False,
        "exit": 1,
        "checks": [
            {"name": "tool:git", "ok": True, "detail": "the source of record"},
            {"name": "tool:crane", "ok": False, "detail": "crane is not on PATH", "fix": "install crane"},
        ],
    }

    def test_an_entry_without_a_field_only_some_release_entries_had_passes(self):
        new = copy.deepcopy(self.BASE)
        new["checks"] = [{"name": "tool:crane", "ok": True, "detail": "the digest resolver"}]
        new["ok"], new["exit"] = True, 0
        self.assertEqual(compat.document_problems(self.BASE, new, machine_dependent=True), [])
        self.assertTrue(compat.document_problems(self.BASE, new), "an ordinary kept document holds every field it carried")

    def test_a_field_every_release_entry_had_is_still_held(self):
        new = copy.deepcopy(self.BASE)
        for c in new["checks"]:
            del c["detail"]
        p = compat.document_problems(self.BASE, new, machine_dependent=True)
        self.assertEqual(p, ["checks[].detail: the field is gone"])

    def test_the_envelope_and_its_version_are_held(self):
        new = copy.deepcopy(self.BASE)
        del new["checks"]
        self.assertEqual(compat.document_problems(self.BASE, new, machine_dependent=True), ["checks: the field is gone"])
        new = copy.deepcopy(self.BASE)
        new["schema"] = "goatbuilder.output/v2"
        self.assertTrue(compat.document_problems(self.BASE, new, machine_dependent=True))
        new = copy.deepcopy(self.BASE)
        new["checks"] = []
        self.assertTrue(compat.document_problems(self.BASE, new, machine_dependent=True), "a list with entries must keep entries")

    def test_its_exit_is_not_compared(self):
        self.assertFalse(compat.exit_compared({"name": "doctor", "machine_dependent": "this machine's tools"}))
        self.assertTrue(compat.exit_compared({"name": "status-dev"}))

    def test_the_reason_must_be_words(self):
        for reason in (" ", True, ["x"], 1):
            self.assertTrue(compat.machine_dependent_problems({"name": "d", "machine_dependent": reason}), reason)
        self.assertEqual(compat.machine_dependent_problems({"name": "d", "machine_dependent": "its rows are this machine's tools"}), [])
        self.assertEqual(compat.machine_dependent_problems({"name": "d"}), [])

    def test_every_kept_machine_dependent_document_names_its_reason(self):
        for d in compat.Baseline(HERE).documents():
            self.assertEqual(compat.machine_dependent_problems(d), [], d)


class A4EveryVerbIsKept(unittest.TestCase):
    """Every verb of the last release has a kept -o json document, or says why not.

    The kept set is the promise made checkable: a verb with no kept document
    could drop or retype a field unseen. `not_kept:` in documents/manifest.yaml
    names each verb without one and the reason; it only shrinks.
    """

    def verbs(self):
        return sorted(k.split()[1] for k in compat.Baseline(HERE).surface() if len(k.split()) == 2)

    def test_every_verb_has_a_kept_document_or_a_reason(self):
        b = compat.Baseline(HERE)
        kept = {compat.invocation_verb(d["args"], self.verbs()) for d in b.documents()}
        not_kept = b.not_kept()
        missing = [v for v in self.verbs() if v not in kept and v not in not_kept]
        self.assertEqual(missing, [], "verbs with no kept document and no reason in not_kept")
        for v, why in not_kept.items():
            self.assertTrue(str(why).strip(), v)
            self.assertNotIn(v, kept, f"{v} is kept; remove it from not_kept")

    def test_the_verbs_that_change_state_are_kept(self):
        kept = {compat.invocation_verb(d["args"], self.verbs()) for d in compat.Baseline(HERE).documents()}
        for v in ("deploy", "rollback", "plan", "standup", "teardown"):
            self.assertIn(v, kept)

    def test_doctor_is_kept_as_machine_dependent(self):
        """doctor's document is held as machine-dependent: its rows are this
        machine's, so only the fields every row carries are held."""
        docs = compat.Baseline(HERE).documents()
        by = {compat.invocation_verb(d["args"], self.verbs()): d for d in docs}
        self.assertIn("doctor", by)
        self.assertTrue(by["doctor"].get("machine_dependent"))

    def test_an_invocation_on_a_scratch_copy_names_only_kept_fixtures(self):
        for d in compat.Baseline(HERE).documents():
            for f in d.get("scratch") or []:
                self.assertTrue(os.path.isdir(os.path.join(HERE, "documents", "fixtures", f)), (d["name"], f))


class RunsAreIsolated(unittest.TestCase):
    """A kept invocation runs with its own HOME and XDG directories, and its
    scratch path is written back as {scratch} in every form it can take."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="compat-iso-")
        # The test's own stand-in for the developer's HOME, so that a run that is
        # not isolated writes here and never into a real one.
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.saved = {k: os.environ.get(k) for k in ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")}
        os.environ["HOME"] = self.home
        for k in list(self.saved)[1:]:
            os.environ.pop(k, None)
        self.bin = os.path.join(self.tmp, "fake-goatbuilder")
        # Writes into $HOME as `tutor` does, and prints a document naming its
        # scratch argument raw, through realpath, and JSON-escaped.
        with open(self.bin, "w") as f:
            f.write("""#!/bin/sh
mkdir -p "$HOME/.goatbuilder/tutor" && echo x > "$HOME/.goatbuilder/tutor/progress.json"
last=""; for a in "$@"; do last="$a"; done
real=$(cd "$last" && pwd -P)
printf '{"schema":"t/v1","home":"%s","xdg":"%s","raw":"%s","real":"%s"}\\n' "$HOME" "$XDG_STATE_HOME" "$last" "$real"
""")
        os.chmod(self.bin, 0o700)

    def tearDown(self):
        import shutil
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_run_writes_nothing_into_the_callers_home(self):
        rc, doc, err = compat.run_document(self.bin, REPO, {"name": "t", "format": "json", "args": ["{scratch}/basic"], "scratch": ["basic"]})
        self.assertIsNone(err)
        self.assertNotEqual(doc["home"], self.home)
        self.assertTrue(doc["xdg"] and not doc["xdg"].startswith(self.home), doc)
        self.assertEqual(os.listdir(self.home), [], "the run wrote into the caller's HOME")

    def test_every_form_of_the_scratch_path_is_written_back(self):
        rc, doc, err = compat.run_document(self.bin, REPO, {"name": "t", "format": "json", "args": ["{scratch}/basic"], "scratch": ["basic"]})
        self.assertIsNone(err)
        self.assertEqual(doc["raw"], "{scratch}/basic")
        self.assertEqual(doc["real"], "{scratch}/basic")
        self.assertNotIn(self.tmp, json.dumps(doc))

    def test_a_json_escaped_scratch_path_is_written_back(self):
        out = compat.unscratch('{"p": "C:\\\\x\\\\y/basic"}', "C:\\x\\y")
        self.assertEqual(json.loads(out)["p"], "{scratch}/basic")


class TheKeptBaseline(unittest.TestCase):
    """The baseline in this directory is whole and names one release."""

    def setUp(self):
        self.b = compat.Baseline(HERE)

    def test_it_names_the_last_release(self):
        self.assertRegex(self.b.release, r"^goatbuilder/v\d+\.\d+\.\d+$")

    def test_it_is_the_newest_release_the_pin_list_pins(self):
        """A release pinned for the upgrade tests is published, so the check
        holds the build to it: a baseline older than the newest pin holds the
        build to a release that is no longer the last one."""
        pinned = {tag for (tag, _asset) in compat.load_pins(REPO)}
        self.assertTrue(pinned, compat.PINS)
        newest = max(pinned, key=compat._version_key)
        self.assertEqual(self.b.release, newest,
                         f"{compat.PINS} pins {newest}; move the baseline to it with compat.py refresh (README.md, \"When a release is published\")")

    def test_the_surface_is_the_release_s_whole_command_tree(self):
        s = self.b.surface()
        self.assertGreaterEqual(len(s), 30)
        self.assertIn("--output", s["goatbuilder"]["flags"])

    def test_every_kept_document_has_its_invocation(self):
        docs = self.b.documents()
        self.assertGreaterEqual(len(docs), 5)
        for d in docs:
            self.assertTrue(os.path.isfile(os.path.join(HERE, "documents", d["name"] + "." + d["format"])), d)

    def test_the_deprecation_list_is_well_formed(self):
        self.assertEqual(compat.deprecation_problems(self.b.deprecations()), [])


class RefreshRecordsOnlyThePublishedBinary(unittest.TestCase):
    """`refresh` takes a binary only when its SHA-256 is the release's SHA256SUMS entry.

    `--version` alone proves nothing: a local build of main says the same version,
    and a wrapper around the published binary can print anything it likes.
    """

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="compat-refresh-", dir=os.environ.get("TMPDIR"))
        self.bin = os.path.join(self.tmp, "goatbuilder-linux-amd64")
        with open(self.bin, "w") as f:
            f.write("#!/bin/sh\necho 'goatbuilder 0.5.1'\n")
        os.chmod(self.bin, 0o700)
        import hashlib
        with open(self.bin, "rb") as f:
            self.digest = hashlib.sha256(f.read()).hexdigest()
        self.root = os.path.join(self.tmp, "compat")
        os.makedirs(self.root)
        with open(os.path.join(self.root, "baseline.yaml"), "w") as f:
            f.write("release: goatbuilder/v0.5.0\n")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sums(self, digest, name="goatbuilder-linux-amd64"):
        p = os.path.join(self.tmp, "SHA256SUMS")
        with open(p, "w") as f:
            f.write(f"{'0' * 64}  goatbuilder-docs.tar.gz\n{digest}  {name}\n")
        return p

    def test_the_right_version_with_the_wrong_hash_is_refused(self):
        rc = compat.refresh(REPO, self.root, "goatbuilder/v0.5.1", self.bin, sums=self.sums("f" * 64))
        self.assertEqual(rc, 2)
        with open(os.path.join(self.root, "baseline.yaml")) as f:
            self.assertEqual(f.read(), "release: goatbuilder/v0.5.0\n")

    def test_a_hash_the_sums_give_to_another_file_is_refused(self):
        self.assertIsNotNone(compat.release_binary_problem(self.bin, self.sums(self.digest, "goatbuilder-docs.tar.gz"), "goatbuilder/v0.5.1"))

    def test_refresh_without_the_release_s_sums_is_refused(self):
        rc = compat.refresh(REPO, self.root, "goatbuilder/v0.5.1", self.bin, sums=None)
        self.assertEqual(rc, 2)

    def test_a_binary_the_sums_name_with_its_version_passes_the_gate(self):
        self.assertIsNone(compat.release_binary_problem(self.bin, self.sums(self.digest), "goatbuilder/v0.5.1"))

    def test_a_pinned_release_refuses_sums_that_disagree_with_the_pin(self):
        pins = {("goatbuilder/v0.5.1", "goatbuilder-linux-amd64"): "e" * 64}
        self.assertIsNotNone(compat.release_binary_problem(self.bin, self.sums(self.digest), "goatbuilder/v0.5.1", pins))

    def test_the_kept_baseline_is_the_pinned_published_binary(self):
        b = compat.Baseline(HERE)
        pins = compat.load_pins(REPO)
        self.assertEqual(pins[(b.release, b.meta["binary"])], b.meta["binary_sha256"])

    def test_refresh_never_writes_the_pin_list(self):
        with open(os.path.join(REPO, compat.PINS), "rb") as f:
            before = f.read()
        compat.refresh(REPO, self.root, "goatbuilder/v0.5.1", self.bin, sums=self.sums("f" * 64))
        with open(os.path.join(REPO, compat.PINS), "rb") as f:
            self.assertEqual(f.read(), before)


class RefreshRecordsAtTheTag(unittest.TestCase):
    """`refresh` runs the released binary in a tree at the tag, not in the checkout
    it is run from: main ahead of the tag holds files the release never read."""

    def setUp(self):
        import subprocess
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="compat-tag-", dir=os.environ.get("TMPDIR"))
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)

        def git(*a):
            return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.org",
                                   "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *a],
                                  capture_output=True, text=True, check=True).stdout.strip()
        self.git = git
        git("init", "-q")
        self.write("what.txt", "at the tag\n")
        git("add", "what.txt")
        git("commit", "-q", "-m", "release")
        git("tag", "goatbuilder/v0.5.1")
        self.tagged = git("rev-parse", "HEAD")
        self.write("what.txt", "after the tag\n")
        git("commit", "-q", "-am", "later")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)

    def test_the_release_tree_holds_the_tag_s_files_and_is_removed_after(self):
        with compat.release_tree(self.repo, self.tagged) as tree:
            with open(os.path.join(tree, "what.txt")) as f:
                self.assertEqual(f.read(), "at the tag\n")
            self.assertEqual(compat._git(tree, "rev-parse", "HEAD").strip(), self.tagged)
        self.assertFalse(os.path.exists(tree))
        self.assertNotIn(tree, self.git("worktree", "list"))

    def test_refresh_runs_the_release_in_the_tag_s_tree(self):
        seen = {}

        def record(repo, root, tag, binary, b):
            with open(os.path.join(repo, "what.txt")) as f:
                seen["what"] = f.read()

        root = os.path.join(self.tmp, "compat")
        os.makedirs(root)
        with open(os.path.join(root, "baseline.yaml"), "w") as f:
            f.write("release: goatbuilder/v0.5.0\n")
        os.makedirs(os.path.join(root, "documents"))
        with open(os.path.join(root, "documents", "manifest.yaml"), "w") as f:
            f.write("documents: []\nnot_kept: []\n")
        binary = os.path.join(self.tmp, "goatbuilder-linux-amd64")
        with open(binary, "w") as f:
            f.write("#!/bin/sh\necho 'goatbuilder 0.5.1'\n")
        os.chmod(binary, 0o700)
        sums = os.path.join(self.tmp, "SHA256SUMS")
        with open(sums, "w") as f:
            f.write(f"{compat._sha256(binary)}  goatbuilder-linux-amd64\n")
        saved = compat._refresh_last_release
        compat._refresh_last_release = record
        try:
            rc = compat.refresh(self.repo, root, "goatbuilder/v0.5.1", binary, sums=sums)
        finally:
            compat._refresh_last_release = saved
        self.assertEqual(rc, 0)
        self.assertEqual(seen["what"], "at the tag\n")


class OnePinList(unittest.TestCase):
    """compat and the upgrade tests (gate E1 to E3) read one list of published checksums.

    crates/goatbuilder/tests/upgrade/releases.sha256 is that list. fetch.sh reads
    it with `read -r want path` (any whitespace), released.rs with
    `split_once("  ")` (exactly two spaces), compat with load_pins: all three
    must read the same thing, so every line has exactly the shape SHA256SUMS writes.
    """

    LINE = re.compile(r"^[0-9a-f]{64}  v\d+\.\d+\.\d+/goatbuilder-(linux|darwin)-(amd64|arm64)$")

    def lines(self):
        with open(os.path.join(REPO, compat.PINS)) as f:
            return [l.rstrip("\n") for l in f if l.strip() and not l.startswith("#")]

    def test_the_list_is_the_upgrade_tests_and_compat_keeps_none_of_its_own(self):
        self.assertEqual(compat.PINS, "crates/goatbuilder/tests/upgrade/releases.sha256")
        self.assertFalse(os.path.exists(os.path.join(HERE, "releases.sha256")))

    def test_every_line_has_the_shape_both_readers_accept(self):
        lines = self.lines()
        self.assertTrue(lines)
        for l in lines:
            self.assertRegex(l, self.LINE)
        paths = [l.split("  ", 1)[1] for l in lines]
        self.assertEqual(len(paths), len(set(paths)), "a path is pinned twice")

    def test_fetch_sh_released_rs_and_compat_read_the_same_pins(self):
        lines = self.lines()
        as_fetch = {}
        as_released = {}
        for l in lines:
            want, path = l.split(None, 1)  # read -r want path
            as_fetch[path.strip()] = want
            sha, p = l.split("  ", 1)  # split_once("  ")
            as_released[p] = sha
        as_compat = {f"{tag.split('/', 1)[1]}/{asset}": sha for (tag, asset), sha in compat.load_pins(REPO).items()}
        self.assertEqual(as_fetch, as_released)
        self.assertEqual(as_compat, as_released)


@unittest.skipUnless(os.environ.get("GOATBUILDER_BIN"), "set GOATBUILDER_BIN to a built goatbuilder")
class TheBuildKeepsThePromise(unittest.TestCase):
    def test_every_surface_against_the_last_release(self):
        rows = compat.check_all(REPO, HERE, os.environ["GOATBUILDER_BIN"])
        failed = [r for r in rows if not r[0]]
        self.assertEqual(failed, [], json.dumps(failed, indent=1))

    def test_a_whole_check_leaves_the_callers_home_as_it_was(self):
        import shutil
        import tempfile
        home = tempfile.mkdtemp(prefix="compat-caller-home-")
        saved = os.environ.get("HOME")
        os.environ["HOME"] = home
        try:
            compat.check_all(REPO, HERE, os.environ["GOATBUILDER_BIN"])
            self.assertEqual(os.listdir(home), [], "a check wrote into the caller's HOME")
        finally:
            os.environ["HOME"] = saved
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
