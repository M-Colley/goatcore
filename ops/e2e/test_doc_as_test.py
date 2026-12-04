#!/usr/bin/env python3
"""Self-test of doc-as-test.py, on a stand-in binary and page.

    python3 ops/e2e/test_doc_as_test.py

The stand-in binary records every command line it is given and exits 3 on
the call STANDIN_FAIL_ON names, so the tests see what the page ran and in
what order.
"""

import os
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(HERE, "doc-as-test.py")

PAGE = """# Tutorial 9

## Rehearse it on the fixture

```bash
goatbuilder standup zagros --site <joiner-site> --mock fixture
```

## Run it on your hardware

```text
goatbuilder doctor --env <env> --credentials
goatbuilder standup <env> --site <joiner-site> --dry-run
```

Prose with `goatbuilder status <env>` inline is not a step.

```text
ops/scripts/with-secrets \\
  goatbuilder standup <env> --site <joiner-site> --ack "<your name>" --yes
```

### A subsection

```text
goatbuilder join-node <env> --site <joiner-site> --node <node-name> --class core --dry-run
```

```bash
goatbuilder status <env>
```

## Undo

```text
goatbuilder teardown <env> --site <joiner-site>
```
"""

STANDIN = """#!/bin/sh
printf '%s\\n' "$*" >> "$STANDIN_LOG"
n=$(wc -l < "$STANDIN_LOG")
echo "stand-in ran: $*"
if [ "$n" = "${STANDIN_FAIL_ON:-0}" ]; then echo "stand-in refused" >&2; exit 3; fi
exit 0
"""

MAPS = ("<env>=zagros", "<joiner-site>=beta", "<node-name>=beta-core-2")


class DocAsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.d])
        self.page = os.path.join(self.d, "09-tutorial.md")
        with open(self.page, "w") as f:
            f.write(PAGE)
        self.binary = os.path.join(self.d, "goatbuilder-under-test")
        with open(self.binary, "w") as f:
            f.write(STANDIN)
        os.chmod(self.binary, os.stat(self.binary).st_mode | stat.S_IEXEC)
        self.log = os.path.join(self.d, "standin.log")
        self.record = os.path.join(self.d, "record")

    def run_page(self, *extra, maps=MAPS, fail_on=0, page=None):
        argv = [sys.executable, SCRIPT, page or self.page, "--section", "Run it on your hardware",
                "--map", "goatbuilder=" + self.binary, "--cwd", self.d]
        for m in maps:
            argv += ["--map", m]
        env = dict(os.environ, STANDIN_LOG=self.log, STANDIN_FAIL_ON=str(fail_on))
        return subprocess.run(argv + list(extra), capture_output=True, text=True, env=env, timeout=60)

    def ran(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return f.read().splitlines()

    def test_by_default_only_shell_blocks_run(self):
        r = self.run_page()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ran(), ["status zagros"])

    def test_a_text_fence_runs_when_named_in_text_order_with_subsections(self):
        r = self.run_page("--fence", "text")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ran(), [
            "doctor --env zagros --credentials",
            "standup zagros --site beta --dry-run",
            "standup zagros --site beta --ack e2e harness --yes",
            "join-node zagros --site beta --node beta-core-2 --class core --dry-run",
            "status zagros",
        ])

    def test_a_placeholder_left_unfilled_is_refused_before_anything_runs(self):
        r = self.run_page("--fence", "text", maps=("<env>=zagros", "<joiner-site>=beta"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(self.ran(), [])
        self.assertIn("<node-name>", r.stdout + r.stderr)

    def test_record_keeps_each_command_its_output_and_exit(self):
        r = self.run_page("--fence", "text", "--record", self.record)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = sorted(os.listdir(self.record))
        self.assertEqual(len(names), 15)
        self.assertEqual(names[:3], ["01-doctor.cmd", "01-doctor.exit", "01-doctor.out"])
        with open(os.path.join(self.record, "03-standup.cmd")) as f:
            self.assertIn('--ack "e2e harness" --yes', f.read())
        with open(os.path.join(self.record, "03-standup.out")) as f:
            self.assertIn("stand-in ran: standup zagros --site beta --ack e2e harness --yes", f.read())
        with open(os.path.join(self.record, "03-standup.exit")) as f:
            self.assertEqual(f.read().strip(), "0")

    def test_an_existing_record_directory_is_refused(self):
        os.makedirs(self.record)
        r = self.run_page("--fence", "text", "--record", self.record)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(self.ran(), [])

    def test_stop_at_first_failure_runs_nothing_after_it(self):
        r = self.run_page("--fence", "text", "--record", self.record, "--stop-at-first-failure", fail_on=2)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(len(self.ran()), 2)
        with open(os.path.join(self.record, "02-standup.exit")) as f:
            self.assertEqual(f.read().strip(), "3")
        with open(os.path.join(self.record, "02-standup.out")) as f:
            self.assertIn("stand-in refused", f.read())
        self.assertFalse(os.path.exists(os.path.join(self.record, "03-standup.cmd")))

    def test_without_stop_every_command_runs_and_the_failure_counts(self):
        r = self.run_page("--fence", "text", fail_on=2)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(len(self.ran()), 5)
        self.assertIn("5 command(s), 1 failed", r.stdout)

    def test_tutorial_2_hardware_section_reads_as_its_five_commands(self):
        r = self.run_page("--fence", "text", "--only-dry-run",
                          page=os.path.join(ROOT, "docs", "tutorials", "02-first-federated-node.md"),
                          maps=MAPS + ("<its LAN address>=192.0.2.10",))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c.split()[0] for c in self.ran()], ["doctor", "standup", "join-node"])


if __name__ == "__main__":
    unittest.main()
