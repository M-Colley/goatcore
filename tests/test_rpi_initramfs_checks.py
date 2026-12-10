"""The Pi builder's checks of a built initramfs read lsinitramfs's listing, about
2,600 lines on a Pi 5. Under `set -euo pipefail`, a `... | grep -q` pipeline
fails when grep exits at an early match and the writer then dies of SIGPIPE, so a
component that is present was reported missing. Here each check runs as its
script runs it, under the script's own `set` line, against a listing of that size
with the component early in it, then late in it, then absent."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILDER = REPO / "ops/rpi-base-image"

FILLER = ["usr/lib/modules/6.8.0-1047-raspi/kernel/drivers/misc/filler-%04d.ko.zst" % i for i in range(2600)]


def listing(entry, at):
    lines = list(FILLER)
    if entry is not None:
        lines.insert(at, entry)
    return "\n".join(lines) + "\n"


def run(script, tmp_path, text):
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    (tmp_path / "listing").write_text(text)
    lsi = stub / "lsinitramfs"
    # One write a line, as a listing tool writes: once grep has exited, the next
    # write meets a closed pipe.
    lsi.write_text("#!/usr/bin/env bash\nwhile IFS= read -r l; do printf '%%s\\n' \"$l\"; done < %s\n"
                   % (tmp_path / "listing"))
    lsi.chmod(0o755)
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                          env={"PATH": "%s:/usr/bin:/bin" % stub})


def set_line(src):
    return re.search(r"^set -[a-z]+(?: -o)?(?: pipefail)?$", src, re.M).group(0)


def headless_check(name, pattern):
    src = (BUILDER / "03b-headless-dropbear-unlock.sh").read_text()
    start = src.index("LIST=\"$(lsinitramfs")
    body = src[start:src.index("\nfail=0\n", start)]
    return ("%s\nok() { echo \"ok $*\"; }\nerror() { echo \"error $*\"; }\nLOADED_INITRD=initrd.img\n%s\n"
            "check_component %s '%s' && echo PRESENT || echo ABSENT\n" % (set_line(src), body, name, pattern))


def yubikey_check():
    src = (BUILDER / "04-enroll-yubikey.sh").read_text()
    start = src.index("KERNEL_VERSION=$(uname -r)")
    body = src[start:src.index("\nfi\n", start) + 4]
    return ("%s\nok() { echo \"ok $*\"; }\nerror() { echo \"error $*\"; }\nuname() { echo 6.8.0-1047-raspi; }\n%s\n"
            "echo PRESENT\n" % (set_line(src), body))


def test_the_headless_check_finds_an_early_nic_driver(tmp_path):
    entry = "usr/lib/modules/6.8.0-1047-raspi/kernel/drivers/net/ethernet/cadence/macb.ko.zst"
    for at in (10, 1000, 2590):
        p = run(headless_check("NIC", r"/macb\.ko"), tmp_path, listing(entry, at))
        assert "PRESENT" in p.stdout, (at, p.stdout, p.stderr)


def test_the_headless_check_still_refuses_a_missing_driver(tmp_path):
    p = run(headless_check("NIC", r"/macb\.ko"), tmp_path, listing(None, 0))
    assert "ABSENT" in p.stdout and "error MISSING" in p.stdout, p.stdout


def test_the_yubikey_check_finds_an_early_ykchalresp(tmp_path):
    for at in (10, 1000, 2590):
        p = run(yubikey_check(), tmp_path, listing("usr/bin/ykchalresp", at))
        assert p.returncode == 0 and "PRESENT" in p.stdout, (at, p.stdout, p.stderr)


def test_the_yubikey_check_still_refuses_a_missing_ykchalresp(tmp_path):
    p = run(yubikey_check(), tmp_path, listing(None, 0))
    assert p.returncode == 1 and "error ykchalresp NOT in initramfs" in p.stdout, p.stdout
