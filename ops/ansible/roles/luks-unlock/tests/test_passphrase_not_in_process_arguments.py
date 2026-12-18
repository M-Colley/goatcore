"""A LUKS passphrase reaches cryptsetup and clevis on standard input only. It is
never part of a command string or an argument: the arguments of a running
process (`/bin/sh -c "<the whole script>"` for a shell task) are readable by
every local account in /proc/<pid>/cmdline, and `no_log` hides only Ansible's
own output.

Two checks:

- Every task file of the role is read. A shell or command task whose command
  text templates a passphrase is refused. A task that formats, opens or binds a
  keyslot with a passphrase takes it as `stdin` with `stdin_add_newline: false`
  (cryptsetup's `--key-file -` and clevis's `-k -` take every byte up to end of
  input as the key) and sets `no_log: true`; so does any task that hands a
  passphrase to a command through `stdin` or `environment`.

- The five tasks that give a passphrase to cryptsetup or clevis (format, open,
  Clevis TPM2 bind on an installer partition, Tang bind on an installer
  partition and on a data volume) run on localhost only (connection local, no
  privilege) with cryptsetup and clevis as stand-ins on PATH. Each stand-in
  logs its own arguments, the bytes on its standard input, and the arguments of
  every process above it. The passphrase holds quotes, `$(...)`, a backslash
  and a trailing space: it arrives on standard input byte for byte, is in no
  process's arguments and not in Ansible's output, and nothing in it is run.
  The Tang bind skips a server the device is already bound to.

The second check needs /proc and ansible-playbook; it is skipped, saying so,
without them.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
TASKS = HERE.parent / "tasks"
DEFAULTS = HERE.parent / "defaults" / "main.yml"

COMMAND_MODULES = ("ansible.builtin.shell", "ansible.builtin.command", "shell", "command",
                   "ansible.builtin.raw", "raw", "ansible.builtin.script", "script")
PASSPHRASE_TEMPLATE = re.compile(r"\{\{[^}]*passphrase[^}]*\}\}")
# Commands that authenticate with an existing passphrase read from standard input.
READS_KEY_ON_STDIN = re.compile(r"cryptsetup\s+luks(Format|Open|AddKey)\b|cryptsetup\s+open\b|clevis\s+luks\s+bind\b")


def command_tasks():
    """(file, task name, command text, module arguments, task) for every shell or
    command task of the role."""
    out = []
    for f in sorted(TASKS.glob("*.yml")):
        for t in yaml.safe_load(f.read_text()) or []:
            for m in COMMAND_MODULES:
                if m not in t:
                    continue
                a = t[m]
                args = a if isinstance(a, dict) else {"cmd": a}
                text = " ".join(str(x) for x in args.get("argv", [])) if "argv" in args else str(args.get("cmd", ""))
                out.append((f.name, t.get("name", ""), text, args, t))
    return out


class PassphraseIsNeverInACommand(unittest.TestCase):
    def test_no_command_text_templates_a_passphrase(self):
        tasks = command_tasks()
        self.assertGreater(len(tasks), 20, "the role's shell and command tasks were not found")
        bad = [f"{f}: {n}" for f, n, text, _, _ in tasks if PASSPHRASE_TEMPLATE.search(text)]
        self.assertEqual(bad, [], "a passphrase is templated into a command, so it is in a process's arguments; "
                                  "give it as `stdin:` with `stdin_add_newline: false`")

    def test_a_key_read_from_standard_input_is_the_task_stdin(self):
        found = []
        for f, n, text, args, t in command_tasks():
            if not READS_KEY_ON_STDIN.search(text):
                continue
            where = f"{f}: {n}"
            found.append(where)
            self.assertIn("argv", args, f"{where}: runs through a shell; use ansible.builtin.command with argv")
            self.assertNotIn("shell", " ".join(k for k in t if k in COMMAND_MODULES), where)
            self.assertRegex(str(args.get("stdin", "")), PASSPHRASE_TEMPLATE, f"{where}: the passphrase is not its stdin")
            self.assertIs(args.get("stdin_add_newline"), False,
                          f"{where}: without stdin_add_newline: false the key gains a newline")
            self.assertIs(t.get("no_log"), True, f"{where}: no_log: true is missing")
        # format, open, and the three Clevis binds
        self.assertEqual(len(found), 5, found)

    def test_a_task_that_hands_over_a_passphrase_sets_no_log(self):
        for f, n, _, args, t in command_tasks():
            carried = str(args.get("stdin", "")) + json.dumps(t.get("environment", {}))
            if PASSPHRASE_TEMPLATE.search(carried):
                self.assertIs(t.get("no_log"), True, f"{f}: {n}: no_log: true is missing")


# Quotes, a command substitution, a backslash and a trailing space. MARKER is
# replaced by a path that must not exist afterwards.
PASS_DATA = 'zagros "data" $(touch MARKER) \'q\' \\ `touch MARKER` end '
PASS_ROOT = 'zagros-root "$(touch MARKER)" ; touch MARKER ; 1e5'

# Logs: ARGV <name> then one line per argument; STDIN <hex>; PROC <pid> <arguments>
# for itself and every process above it.
STUB = r'''#!/bin/bash
name="${0##*/}"
{
  echo "CALL $name $*"
  for a in "$@"; do printf 'ARG %s\n' "$a"; done
} >> "$STUB_LOG"
if [ "$name $1 $2" = "clevis luks list" ]; then
  # Already bound to the first Tang server only.
  echo "1: tang '{\"url\":\"http://198.51.100.5:7500\"}'"
  exit 0
fi
printf 'STDIN %s\n' "$(od -An -v -tx1 | tr -d ' \n')" >> "$STUB_LOG"
pid=$$
while [ "$pid" -gt 1 ]; do
  printf 'PROC %s %s\n' "$pid" "$(tr '\0' ' ' < "/proc/$pid/cmdline")" >> "$STUB_LOG"
  pid="$(awk '/^PPid:/ {print $2}' "/proc/$pid/status")"
done
echo "END" >> "$STUB_LOG"
'''

RUN = (
    ("main.yml", "Format LUKS2 volume (only if device has no LUKS header)"),
    ("main.yml", "Open LUKS volume (only if mapper device not yet present)"),
    ("main.yml", "List each tang_client volume's Clevis bindings (idempotency check for the Tang bind)"),
    ("main.yml", "Bind each Tang server as an additional LUKS keyslot (idempotent — skip if URL already bound)"),
    ("installer-luks.yml", "installer-luks | tpm2 | bind a Clevis TPM2 keyslot (idempotent, additive)"),
    ("installer-luks.yml", "installer-luks | tang_initramfs | list each partition's Clevis bindings (idempotency check for the Tang bind)"),
    ("installer-luks.yml", "installer-luks | tang_initramfs | bind each Tang server as an additional keyslot (idempotent, additive)"),
)


def run():
    """Returns (rc, output, calls, marker_exists, (data passphrase, root passphrase)).
    calls: one dict per stand-in call that read a key: argv, stdin (bytes), procs."""
    with tempfile.TemporaryDirectory() as tmp:
        marker = str(Path(tmp) / "ran")
        p_data, p_root = PASS_DATA.replace("MARKER", marker), PASS_ROOT.replace("MARKER", marker)
        servers = [{"name": "peer-a", "url": "http://198.51.100.5:7500"},
                   {"name": "peer-b", "url": "http://198.51.100.6:7500"}]
        vol = {"name": "data", "device": "/dev/zagros-data", "passphrase": p_data,
               "format_if_unformatted": True, "unlock_modes": ["passphrase", "tang_client"]}
        tpm_part = {"name": "root", "device": "/dev/zagros-root", "unlock_class": "tpm2", "passphrase": p_root}
        tang_part = {"name": "root2", "device": "/dev/zagros-root2", "unlock_class": "tang_initramfs",
                     "passphrase": p_root, "tang_servers": servers}
        lab = {
            "luks_volumes": [vol],
            "modes_requested": ["passphrase", "tang_client"],
            "luks_tang_servers": servers,
            "luks_installer_partitions": [tpm_part, tang_part],
            "vol_is_luks": {"results": [{"item": vol, "rc": 1}]},
            "vol_mapper_stat": {"results": [{"item": vol, "stat": {"exists": False}}]},
            "installer_clevis_tpm2": {"results": [{"part": tpm_part, "stdout": "absent"}]},
            "installer_tpm2_present": True,
        }
        tasks = []
        for name, want in RUN:
            tasks += [t for t in yaml.safe_load((TASKS / name).read_text()) if t.get("name") == want]
        play = [{"hosts": "localhost", "gather_facts": False,
                 "vars": {**yaml.safe_load(DEFAULTS.read_text()), **lab}, "tasks": tasks,
                 "handlers": [{"name": "regenerate initramfs", "ansible.builtin.debug": {"msg": "stand-in"}}]}]
        b = Path(tmp) / "bin"
        b.mkdir()
        log = Path(tmp) / "calls.log"
        for name in ("cryptsetup", "clevis"):
            (b / name).write_text(STUB)
            (b / name).chmod(0o755)
        (Path(tmp) / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False, allow_unicode=True))
        env = dict(os.environ, PATH=f"{b}:{os.environ['PATH']}", STUB_LOG=str(log), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="False")
        r = subprocess.run(["ansible-playbook", "-v", "-i", "localhost,", "-c", "local",
                            "-e", json.dumps({"ansible_python_interpreter": sys.executable}),
                            f"{tmp}/play.yml"], env=env, capture_output=True, text=True)
        calls, cur = [], None
        for line in (log.read_text() if log.exists() else "").split("\n"):
            if line.startswith("CALL "):
                cur = {"call": line[5:], "argv": [], "stdin": None, "procs": []}
            elif cur is None:
                continue
            elif line.startswith("ARG "):
                cur["argv"].append(line[4:])
            elif line.startswith("STDIN "):
                cur["stdin"] = bytes.fromhex(line[6:])
            elif line.startswith("PROC "):
                cur["procs"].append(line[5:])
            elif line == "END":
                calls.append(cur)
                cur = None
            elif cur["procs"]:
                cur["procs"][-1] += "\n" + line   # an argument that holds a newline
            else:
                cur["argv"][-1] += "\n" + line
        return r.returncode, r.stdout + r.stderr, calls, os.path.exists(marker), (p_data, p_root)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
@unittest.skipUnless(os.path.isdir("/proc/self"), "no /proc to read process arguments from")
class PassphraseArrivesOnStandardInputOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc, cls.out, cls.calls, cls.marker, (cls.p_data, cls.p_root) = run()

    def by(self, start):
        return [c for c in self.calls if c["call"].startswith(start)]

    def test_the_run_passes_and_every_key_reader_was_called(self):
        self.assertEqual(self.rc, 0, self.out)
        self.assertEqual(len(self.by("cryptsetup luksFormat")), 1, self.calls)
        self.assertEqual(len(self.by("cryptsetup luksOpen")), 1, self.calls)
        # one TPM2 bind, and one Tang bind each for the data volume and the installer partition
        self.assertEqual(len(self.by("clevis luks bind")), 3, self.calls)

    def test_the_passphrase_arrives_byte_for_byte_with_no_newline_added(self):
        self.assertEqual(len(self.calls), 5, self.calls)
        for c in self.calls:
            want = self.p_data if "/dev/zagros-data" in c["argv"] else self.p_root
            self.assertEqual(c["stdin"], want.encode(), c["call"])

    def test_the_passphrase_is_in_no_process_arguments_and_not_in_the_output(self):
        self.assertEqual(len(self.calls), 5, self.calls)
        for c in self.calls:
            self.assertGreaterEqual(len(c["procs"]), 3, c)   # the tool, the module, ansible-playbook
            for secret in (self.p_data, self.p_root):
                for proc in c["procs"]:
                    self.assertNotIn(secret, proc, f"{c['call'].split()[0:2]}: the passphrase is in a process's arguments")
                self.assertNotIn(secret, "\n".join(c["argv"]))
        for secret in (self.p_data, self.p_root):
            self.assertNotIn(secret, self.out)
            self.assertNotIn(json.dumps(secret)[1:-1], self.out)

    def test_nothing_in_the_passphrase_is_run(self):
        self.assertFalse(self.marker, "a command inside the passphrase ran")

    def test_the_arguments_are_the_same_command_as_before(self):
        self.assertEqual(self.by("cryptsetup luksFormat")[0]["argv"],
                         ["luksFormat", "--type", "luks2", "--batch-mode", "--key-file", "-", "/dev/zagros-data"])
        self.assertEqual(self.by("cryptsetup luksOpen")[0]["argv"],
                         ["luksOpen", "--key-file", "-", "/dev/zagros-data", "data"])
        tpm2 = [c for c in self.by("clevis luks bind") if "tpm2" in c["argv"]]
        self.assertEqual(len(tpm2), 1, self.calls)
        self.assertEqual(tpm2[0]["argv"][:8], ["luks", "bind", "-y", "-k", "-", "-d", "/dev/zagros-root", "tpm2"])
        self.assertEqual(json.loads(tpm2[0]["argv"][8]), {"pcr_bank": "sha256", "pcr_ids": "7"})
        self.assertEqual(len(tpm2[0]["argv"]), 9)

    def test_a_tang_server_already_bound_is_skipped(self):
        tang = [c for c in self.by("clevis luks bind") if "tang" in c["argv"]]
        self.assertEqual(sorted(c["argv"][6] for c in tang), ["/dev/zagros-data", "/dev/zagros-root2"])
        for c in tang:
            self.assertEqual(c["argv"][:6] + c["argv"][7:8], ["luks", "bind", "-y", "-k", "-", "-d", "tang"])
            self.assertEqual(json.loads(c["argv"][8]), {"url": "http://198.51.100.6:7500"})
            self.assertEqual(len(c["argv"]), 9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
