#!/usr/bin/env python3
"""Check what the installed OpenSSH server reads. Keep its full trace private."""

import base64
import hashlib
import ipaddress
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

DROP_IN = "/etc/ssh/sshd_config.d/00-goat-host.conf"
PENDING = Path("/etc/ssh/.goat-host-ssh.pending")
# Temporary names for the rollback record, so a retry can find one left behind.
PENDING_TMP = PENDING.name + "."
RECEIPT = Path("/run/goat-host-ssh.reloaded")
SETTINGS = ("x11forwarding", "permitemptypasswords", "permituserenvironment")


def preflight():
    """Only take over a root-owned fragment dedicated to these settings."""
    path = Path(DROP_IN)
    for parent in (path.parent.parent, path.parent):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            sys.exit(f"Unsafe SSH directory: {parent}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "absent"
    mode = stat.S_IMODE(info.st_mode)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid
        or info.st_gid
        or mode not in (0o600, 0o644)
    ):
        sys.exit(f"Unsafe SSH drop-in: {path}")
    for line in path.read_text().splitlines():
        words = line.partition("#")[0].split()
        if words and words[0].lower() not in SETTINGS:
            sys.exit(f"Unrelated SSH setting in {path}")
    return f"{mode:04o}"


def snapshot():
    mode = preflight()
    return {
        "mode": mode,
        "text": None if mode == "absent" else Path(DROP_IN).read_bytes().decode(),
    }


def temporary_names(info):
    """Names of the rollback record that only its publication created."""
    names = []
    for name in PENDING.parent.glob(PENDING_TMP + "*"):
        try:
            other = name.lstat()
        except FileNotFoundError:
            continue
        if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
            names.append(name)
    return names


def drop_temporary_names():
    """Remove what an interrupted publication left. Apply runs only."""
    for name in temporary_names(PENDING.lstat()):
        name.unlink(missing_ok=True)


def pending():
    """Only trust state that root saved outside the included directory."""
    try:
        info = PENDING.lstat()
    except FileNotFoundError:
        return None
    # Publication may have stopped between linking the record and removing
    # its temporary name. Accept that name, and no other, as a second link.
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid
        or info.st_nlink != 1 + len(temporary_names(info))
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        sys.exit("Unsafe SSH rollback record")
    state = json.loads(PENDING.read_bytes())
    prior = state["prior"]
    if prior["mode"] not in ("absent", "0600", "0644") or (
        (prior["mode"] == "absent") != (prior["text"] is None)
    ):
        sys.exit("Invalid SSH rollback record")
    mode = "0600" if prior["mode"] == "0600" else "0644"
    if state["target"]["mode"] != mode or not isinstance(state["target"]["text"], str):
        sys.exit("Invalid SSH rollback target")
    return state


def write_fragment(fragment):
    """Set ownership and permissions before exposing any new configuration."""
    if fragment["mode"] == "absent":
        Path(DROP_IN).unlink()
        return
    with tempfile.NamedTemporaryFile(dir=Path(DROP_IN).parent, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(fragment["text"].encode())
            tmp.flush()
            os.fchown(tmp.fileno(), 0, 0)
            os.fchmod(tmp.fileno(), int(fragment["mode"], 8))
            os.fsync(tmp.fileno())
            os.replace(path, DROP_IN)
        finally:
            path.unlink(missing_ok=True)


def install(text):
    current = snapshot()
    state = pending()
    if state is None:
        if current["text"] == text:
            return "unchanged"
        mode = "0600" if current["mode"] == "0600" else "0644"
        state = {"prior": current, "target": {"mode": mode, "text": text}}
        # Publish a complete record without clobbering another open update.
        # Another run may already have removed the temporary name.
        with tempfile.NamedTemporaryFile(
            dir=PENDING.parent, prefix=PENDING_TMP, delete=False
        ) as tmp:
            try:
                tmp.write(json.dumps(state).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
                os.link(tmp.name, PENDING)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    else:
        drop_temporary_names()
    if state["target"]["text"] != text or current not in (
        state["prior"],
        state["target"],
    ):
        sys.exit(
            "SSH drop-in changed during an interrupted update. Inspect it before retrying."
        )
    if current != state["target"]:
        write_fragment(state["target"])
    return "pending"


def restore():
    current = snapshot()
    state = pending()
    if state is None:
        sys.exit("Missing SSH rollback record")
    if current == state["target"]:
        write_fragment(state["prior"])
    elif current != state["prior"]:
        sys.exit("SSH drop-in changed during apply. Inspect it before rollback.")
    drop_temporary_names()
    PENDING.unlink()


def check(label, *args):
    result = subprocess.run(
        ["/usr/sbin/sshd", "-T", "-ddd", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        sys.exit(f"sshd rejected the {label} configuration")
    if f"including {DROP_IN}\n" not in result.stderr:
        sys.exit(f"sshd did not include {DROP_IN} for {label}")
    lines = result.stdout.splitlines()
    for key in SETTINGS:
        if f"{key} no" not in lines:
            sys.exit(
                f"Expected {key} no for {label}. Check Include order and Match rules."
            )


def operator_context():
    user = os.environ["GOAT_SSH_OPERATOR"]
    if not user or "," in user:
        sys.exit("Invalid operator name for sshd -C")
    context = f"user={user}"
    # Other transports supply the operator name only.
    connection = os.environ["GOAT_SSH_CONNECTION"]
    if connection:
        peer, _, local, port = connection.split()
        peer = ipaddress.ip_address(peer)
        local = ipaddress.ip_address(local)
        context += f",host={peer},addr={peer},laddr={local},lport={int(port)}"
    return context


def config_version():
    """Include the directory so even a temporary override leaves a trace."""
    directory = Path(DROP_IN).parent
    inputs = [
        Path("/etc/ssh/sshd_config"),
        directory,
        *sorted(directory.glob("*.conf")),
    ]
    digest = hashlib.sha256()
    for path in inputs:
        info = path.stat()
        digest.update(f"{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}\n".encode())
    return digest.hexdigest()


def pending_reload(version):
    """A previous run may have stopped between replacing the file and reloading."""
    try:
        receipt = RECEIPT.lstat()
    except FileNotFoundError:
        return True
    if not stat.S_ISREG(receipt.st_mode) or receipt.st_uid or receipt.st_mode & 0o022:
        sys.exit(f"Unsafe SSH reload receipt: {RECEIPT}")
    return RECEIPT.read_text() != version


if __name__ == "__main__":
    if sys.argv[1:] == ["preflight"]:
        prior = preflight()
        # An interrupted install must reach the rollback block even if
        # the pending configuration no longer parses.
        if pending() is None:
            subprocess.run(["/usr/sbin/sshd", "-t"], check=True)
        print(prior)
    elif len(sys.argv) == 3 and sys.argv[1] == "install":
        print(install(base64.b64decode(sys.argv[2], validate=True).decode()))
    elif sys.argv[1:] == ["restore"]:
        restore()
    elif sys.argv[1:] == ["effective"]:
        version = config_version()
        check("global")
        check("operator", "-C", operator_context())
        if config_version() != version:
            sys.exit("SSH configuration changed during validation")
        print(version if pending_reload(version) else "current")
    elif len(sys.argv) == 3 and sys.argv[1] == "confirm":
        if config_version() != sys.argv[2]:
            sys.exit("SSH configuration changed during reload. Inspect it and retry.")
    else:
        sys.exit("Expected preflight, install, restore, effective or confirm")
