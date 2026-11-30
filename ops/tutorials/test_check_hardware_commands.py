#!/usr/bin/env python3
"""Self-test of check-hardware-commands.py, on a stand-in binary and page.

    python3 ops/tutorials/test_check_hardware_commands.py

The stand-in binary refuses `--no-such-flag` with exit 2, as clap does, and
records every command line it is given, so the tests see what the check ran.
"""

import importlib.util
import io
import os
import stat
import tempfile
import unittest
import unittest.mock as mock
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "check_hardware_commands", os.path.join(HERE, "check-hardware-commands.py")
)
chc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chc)

PAGE = """# Tutorial 9

## Rehearse it on the fixture

```bash
goatbuilder rehearsal-only --not-checked-here
```

## Before the real run

Run `goatbuilder doctor --env <env> --credentials` and
`ops/scripts/with-secrets` first.

## Run it on your hardware

```text
goatbuilder standup <env> --site <joiner-site> --dry-run
ops/scripts/with-secrets \\
  goatbuilder standup <env> --site <joiner-site> --ack "<your name>" --yes
goatbuilder federate deploy <peering> --approve-plan <hash> --from <phase>
```

### A subsection is read too

```text
goatbuilder join-node <env> --node <node-name> --address <its LAN address>
```

Its own inventory, `ops/ansible/inventory/peering-<peering>_edge.ini`, and
`ops/goatbuilder/goatbuilder.yaml` are the deployment's, not goatcore's.

## Undo

```text
goatbuilder teardown --never-checked
```
"""


class CheckHardwareCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.log = os.path.join(d, "calls")
        self.bin = os.path.join(d, "goatbuilder")
        with open(self.bin, "w") as f:
            f.write(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{self.log}"\n'
                'for a in "$@"; do\n'
                '  [ "$a" = --no-such-flag ] && { echo "error: unexpected argument" >&2; exit 2; }\n'
                "done\n"
                "exit 0\n"
            )
        os.chmod(self.bin, os.stat(self.bin).st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.tmp.cleanup()

    def page(self, text):
        p = os.path.join(self.tmp.name, "page.md")
        with open(p, "w") as f:
            f.write(text)
        return p

    def run_check(self, text):
        out = io.StringIO()
        with redirect_stdout(out):
            n, bad = chc.check(self.bin, self.page(text))
        calls = []
        if os.path.exists(self.log):
            with open(self.log) as f:
                calls = f.read().splitlines()
        return n, bad, out.getvalue(), calls

    def test_reads_only_the_hardware_sections_with_their_subsections(self):
        n, bad, out, calls = self.run_check(PAGE)
        self.assertEqual(bad, 0, out)
        self.assertEqual(n, 5, calls)
        joined = "\n".join(calls)
        self.assertNotIn("rehearsal-only", joined)
        self.assertNotIn("teardown", joined)
        self.assertIn("join-node", joined)

    def test_every_command_ends_in_help_and_placeholders_are_filled(self):
        _, _, _, calls = self.run_check(PAGE)
        for c in calls:
            self.assertTrue(c.endswith("--help"), c)
            self.assertNotIn("<", c)
        self.assertIn(
            "standup zagros-env --site zagros-joiner-site --ack zagros-your-name --yes --help",
            calls,
        )
        self.assertIn(
            "federate deploy zagros-peering --approve-plan " + "0" * 64 + " --from 1 --help",
            calls,
        )
        self.assertIn("join-node zagros-env --node zagros-node-name --address 192.0.2.10 --help", calls)

    def test_a_flag_the_binary_refuses_fails_the_check(self):
        text = PAGE.replace("--dry-run", "--dry-run --no-such-flag")
        _, bad, out, _ = self.run_check(text)
        self.assertEqual(bad, 1, out)
        self.assertIn("FAIL", out)
        self.assertIn("--no-such-flag", out)

    def test_a_named_script_that_does_not_exist_fails_and_deployment_files_are_not_checked(self):
        _, bad, out, _ = self.run_check(PAGE)
        self.assertEqual(bad, 0, out)
        self.assertNotIn("goatbuilder.yaml", out)
        text = PAGE.replace("`ops/scripts/with-secrets`", "`ops/scripts/no-such-script.sh`")
        _, bad, out, _ = self.run_check(text)
        self.assertEqual(bad, 1, out)
        self.assertIn("ops/scripts/no-such-script.sh is named and does not exist", out)

    def test_a_known_command_is_reported_not_counted_until_it_parses(self):
        page = "# T\n\n## Before the real run\n\n```text\ngoatbuilder secrets init --env <env> --no-such-flag\n```\n"
        known = mock.patch.dict(chc.KNOWN, {"goatbuilder secrets init": "#1609, a stand-in entry"})
        known.start()
        self.addCleanup(known.stop)
        _, bad, out, _ = self.run_check(page)
        self.assertEqual(bad, 0, out)
        self.assertIn("known ", out)
        self.assertIn("#1609", out)
        _, bad, out, _ = self.run_check(page.replace(" --no-such-flag", ""))
        self.assertEqual(bad, 1, out)
        self.assertIn("now parses", out)

    def test_a_page_with_no_hardware_section_reads_nothing(self):
        n, bad, _, calls = self.run_check("# T\n\n## Undo\n\n```text\ngoatbuilder x\n```\n")
        self.assertEqual((n, bad, calls), (0, 0, []))

    def test_main_fails_when_no_command_is_found(self):
        p = self.page("# T\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(chc.main(["x", self.bin, p]), 1)
        self.assertEqual(chc.main(["x"]), 2)


if __name__ == "__main__":
    unittest.main()
