#!/usr/bin/env python3
"""job-reads.py: a CI job's input list covers every tracked file the job opens.

ci.yml's changes job runs federation-standup-python, peering-forwarder and
peering-host-firewall on a pull request only when the change touches a path in
the job's input list (ops/ci/*-inputs.txt, one bash case pattern per line). A
file the job reads that its list misses would let a change to that file skip
the job that tests it. So each of those jobs records what it reads, and checks
its list against the record:

  python3 ops/ci/job-reads.py start
      right after checkout: starts a recorder in the background (the kernel's
      inotify, one watch on each directory that holds a tracked file) and
      waits until its watches are set. Every open of a tracked file from then
      on is recorded, by any process: pytest, ansible, a shell script, docker
      build reading its context, a container reading a bind mount.
  python3 ops/ci/job-reads.py check LIST [LIST...]
      the job's last step: stops the recorder, and fails when a tracked file
      the job opened matches no line of the lists, printing the lines to add,
      or when a line matches no tracked file, or when the kernel dropped
      events. A directory listing is not a
      read; a file only tested for existence is not either.
  python3 ops/ci/job-reads.py --self-test

The record and the recorder's pid live in $RUNNER_TEMP (or $TMPDIR).
"""
from __future__ import annotations

import ctypes
import fnmatch
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time

TMP = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
RECORD = os.path.join(TMP, "job-reads.log")
PID = os.path.join(TMP, "job-reads.pid")
IN_OPEN, IN_Q_OVERFLOW, IN_ISDIR = 0x20, 0x4000, 0x40000000
# A list line: path characters and *, nothing bash or fnmatch would read
# differently (no ?, [, ], |, space or backslash).
LINE = re.compile(r"^[A-Za-z0-9_.@/*+-]+$")


def read_list(path: str) -> tuple[list[str], list[str]]:
    """The patterns of one list file, and the lines it refuses."""
    pats, bad = [], []
    with open(path, encoding="utf-8") as fh:
        for raw in fh.read().splitlines():
            if raw == "" or raw.startswith("#"):
                continue
            (pats if LINE.match(raw) else bad).append(raw)
    return pats, bad


def opened(record: str) -> set[str]:
    """Each file path in an inotifywait record ('EVENTS PATH'), repository-relative."""
    out = set()
    for line in record.splitlines():
        events, _, path = line.partition(" ")
        if events != "OPEN" or not path:
            continue
        out.add(os.path.normpath(path))
    return out


def suggest(path: str) -> str:
    """The line to add for one missed file: its directory under a role or a
    test tree, else the path itself."""
    parts = path.split("/")
    if len(parts) > 4 and parts[:3] == ["ops", "ansible", "roles"]:
        return "/".join(parts[:4]) + "/*"
    return path


def verdict(reads: set[str], tracked: set[str], lists: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """(tracked files read that no line matches, lines that match no tracked file)."""
    pats = [p for ps in lists.values() for p in ps]
    missed = sorted(f for f in reads & tracked if not any(fnmatch.fnmatchcase(f, p) for p in pats))
    stale = [f"{name}: {p}" for name, ps in lists.items() for p in ps
             if not any(fnmatch.fnmatchcase(f, p) for f in tracked)]
    return missed, stale


def record() -> int:
    """The recorder: watch every directory holding a tracked file, and append
    'OPEN path' to the record for each file first opened, until SIGTERM."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(0)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "inotify_init1")
    tracked = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
    dirs = sorted({os.path.dirname(f) or "." for f in tracked})
    wds = {}
    for d in dirs:
        wd = libc.inotify_add_watch(fd, d.encode(), IN_OPEN)
        if wd < 0:
            raise OSError(ctypes.get_errno(), f"inotify_add_watch {d}")
        wds[wd] = d
    # Each batch of events is appended and closed before the next read, so a
    # SIGTERM between batches loses nothing.
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    with open(PID, "w") as fh:
        fh.write(f"{os.getpid()} {len(wds)}")
    seen = set()
    while True:
        buf = os.read(fd, 1 << 16)
        lines = []
        i = 0
        while i < len(buf):
            wd, mask, _cookie, n = struct.unpack_from("iIII", buf, i)
            name = buf[i + 16:i + 16 + n].rstrip(b"\0").decode(errors="replace")
            i += 16 + n
            if mask & IN_Q_OVERFLOW:
                lines.append("OVERFLOW -\n")
            elif not mask & IN_ISDIR and wd in wds and (wd, name) not in seen:
                seen.add((wd, name))
                lines.append(f"OPEN {os.path.join(wds[wd], name)}\n")
        if lines:
            with open(RECORD, "a", encoding="utf-8") as out:
                out.write("".join(lines))

def start() -> int:
    for f in (RECORD, PID):
        if os.path.exists(f):
            os.remove(f)
    # Files checked out in the same second as the index are "racily clean":
    # git status or diff would open each to compare it, and so would read the
    # whole tree. A refresh a second later, before the recorder starts,
    # records them as clean.
    time.sleep(1)
    # A deep kernel queue, so a burst of opens is not dropped (an overflow
    # fails the check). A runner has passwordless sudo; elsewhere this is skipped.
    if shutil.which("sudo"):
        subprocess.run(["sudo", "-n", "sysctl", "-q", "fs.inotify.max_queued_events=1048576"],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "update-index", "-q", "--really-refresh", "--force-write-index"], check=False)
    proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "record"], start_new_session=True)
    for _ in range(600):
        if os.path.exists(PID) and os.path.getsize(PID):
            with open(PID, encoding="utf-8") as fh:
                pid, n = fh.read().split()
            print(f"job-reads: recording opens in {n} directories under {os.getcwd()} (pid {pid})")
            return 0
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    print("job-reads: the recorder did not start", file=sys.stderr)
    return 1


def check(names: list[str]) -> int:
    with open(PID, encoding="utf-8") as fh:
        pid = int(fh.read().split()[0])
    # A moment for the last events to reach the record, then stop.
    time.sleep(1)
    os.kill(pid, signal.SIGTERM)
    time.sleep(0.5)
    lists, refused = {}, []
    for name in names:
        lists[name], bad = read_list(name)
        refused += [f"{name}: {b}" for b in bad]
    tracked = set(subprocess.check_output(["git", "ls-files"], text=True).splitlines())
    with open(RECORD, encoding="utf-8", errors="replace") as fh:
        record_text = fh.read()
    reads = opened(record_text)
    missed, stale = verdict(reads, tracked, lists)
    bad = 0
    if "OVERFLOW -" in record_text:
        print("REFUSED: the kernel dropped open events (inotify queue overflow), so this record can miss reads.")
        print("Rerun the job; fs.inotify.max_queued_events was raised at start where sudo allows it.")
        bad = 1
    if refused:
        print("REFUSED: list lines with a character other than path characters and *:")
        print("\n".join("  " + r for r in refused))
        bad = 1
    if missed:
        print(f"REFUSED: this job opened {len(missed)} tracked file(s) that no line of {' '.join(names)} matches:")
        print("\n".join("  " + m for m in missed))
        print(f"Add these lines to {names[-1]}:")
        print("\n".join("  " + s for s in sorted({suggest(m) for m in missed})))
        bad = 1
    if stale:
        print("REFUSED: list lines that match no tracked file (remove or correct them):")
        print("\n".join("  " + s for s in stale))
        bad = 1
    if not bad:
        n = len(reads & tracked)
        print(f"ok: every one of the {n} tracked files this job opened is in {' '.join(names)}")
    return bad


def self_test() -> int:
    tracked = {"ops/a/x.py", "ops/a/y.yml", "ops/b.sh", "ops/ansible/roles/r/tasks/main.yml"}
    rec = "OPEN ./ops/a/x.py\nOPEN,ISDIR ./ops/c\nOPEN ./ops/b.sh\nOPEN ./untracked.pyc\n"
    cases = [
        (rec, {"l": ["ops/a/*", "ops/b.sh"]}, (0, 0), "every read matched passes"),
        (rec, {"l": ["ops/a/*"]}, (1, 0), "an unmatched read fails"),
        (rec, {"l": ["ops/a/*", "ops/b.sh", "ops/gone/*"]}, (0, 1), "a line matching nothing fails"),
        (rec, {"l": ["ops/*"]}, (0, 0), "* matches / as a bash case pattern does"),
        ("OPEN,ISDIR ./ops/ansible\n", {"l": ["ops/a/*", "ops/b.sh"]}, (0, 0), "a directory listing is not a read"),
    ]
    fails = 0
    for record, lists, want, name in cases:
        missed, stale = verdict(opened(record), tracked, lists)
        ok = (len(missed), len(stale)) == want
        print(("ok    " if ok else "FAIL  ") + name)
        fails += not ok
    for path, want in [("ops/ansible/roles/r/tasks/main.yml", "ops/ansible/roles/r/*"), ("ops/b.sh", "ops/b.sh")]:
        ok = suggest(path) == want
        print(("ok    " if ok else "FAIL  ") + f"suggest {path} -> {want}")
        fails += not ok
    for line, good in [("ops/a/*", True), ("ops/a b", False), ("ops/[ab]", False), ("ops/a|b", False)]:
        ok = bool(LINE.match(line)) == good
        print(("ok    " if ok else "FAIL  ") + f"line {line!r} {'accepted' if good else 'refused'}")
        fails += not ok
    print(f"{'failed' if fails else 'passed'}: {fails} failure(s)")
    return 1 if fails else 0


def main() -> int:
    args = sys.argv[1:]
    if args == ["--self-test"]:
        return self_test()
    if args == ["start"]:
        return start()
    if args == ["record"]:
        return record()
    if len(args) >= 2 and args[0] == "check":
        return check(args[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
