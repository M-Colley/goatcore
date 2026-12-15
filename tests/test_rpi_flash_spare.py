"""flash-spare.sh checks its inputs before it touches a disk, takes the login user as an
input, and puts the Ethernet driver and dm-crypt in the initramfs before it rebuilds it
(dropbear listens before the root is open). The input checks run here with no disk:
every refusal comes before a build or a prompt."""
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "ops/rpi-base-image/spare/flash-spare.sh"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIC2bQ5pm5mWg7b0YcmJ4Q3q5bJ0m6cJm7b2n4n1x2y3z test\n"  # opsec-allow: synthetic key text, never a real key


def run(tmp_path, *args):
    keys = tmp_path / "keys"
    keys.write_text(KEY)
    argv = [a.replace("KEYS", str(keys)) for a in args]
    return subprocess.run(["bash", str(SCRIPT), *argv], capture_output=True, text=True, timeout=30,
                          cwd=tmp_path, stdin=subprocess.DEVNULL)


BASE = ["--keys", "KEYS", "--netbird-version", "0.85.0", "--mac", "02:00:00:aa:bb:cc"]  # opsec-allow: synthetic locally administered MAC


def test_the_login_user_is_required(tmp_path):
    r = run(tmp_path, *BASE, "/dev/loop-none")
    assert r.returncode != 0
    assert "--user NAME is required" in r.stderr


@pytest.mark.parametrize("name", ["Root", "1abc", "a b", "x" * 33, "a;b"])
def test_a_name_that_is_not_a_login_name_is_refused(tmp_path, name):
    r = run(tmp_path, "--user", name, *BASE, "/dev/loop-none")
    assert r.returncode != 0
    assert "is not a login name" in r.stderr


def test_a_good_name_passes_the_input_checks(tmp_path):
    # Without --yes the run asks before it erases; stdin is empty, so it stops at the question.
    r = run(tmp_path, "--user", "spare_admin", *BASE, "/dev/loop-none")
    assert r.returncode != 0
    assert "Type yes" in r.stderr
    assert "error:" not in r.stderr


def test_the_ssh_target_run_gets_the_user():
    src = SCRIPT.read_text()
    m = re.search(r'^\s*args=\((.*)\)$', src, re.M)
    assert m and '--user "$LOGIN_USER"' in m.group(1)


def test_the_build_names_no_login_user_of_its_own():
    src = SCRIPT.read_text()
    assert re.search(r'useradd [^\n]*"\$u"', src)
    for line in src.splitlines():
        if "useradd" in line or "sudoers.d" in line or "/home/" in line:
            assert "$u" in line or "$LOGIN_USER" in line, line


def test_macb_and_dm_crypt_go_in_the_initramfs_modules_before_the_rebuild():
    src = SCRIPT.read_text()
    modules = src.index("/etc/initramfs-tools/modules")
    assert re.search(r"for mod in macb dm-crypt;", src)
    assert modules < src.index("update-initramfs -u")


def test_the_initrd_is_unpacked_in_the_target_not_on_the_build_machine():
    src = SCRIPT.read_text()
    assert re.search(r"^\s*ch unmkinitramfs /boot/firmware/initrd\.img ", src, re.M)
    assert not re.search(r"^\s*unmkinitramfs ", src, re.M)


# set_boot_order_nvme_first runs on the Pi after the disk is written. It is cut out of the
# script and run with a stub rpi-eeprom-config, so the record lines can be read here.
STUB = """#!/bin/sh
if [ "$1" = "--apply" ]; then
    [ -n "$APPLY_FAILS" ] && { echo "apply refused" >&2; exit 1; }
    cp "$2" "$LOG/applied.conf"
    [ -n "$STAGES" ] && touch "$BOOTFS/pieeprom.upd"
    exit 0
fi
[ -n "$READ_FAILS" ] && exit 1
printf '[all]\\nBOOT_UART=1\\n%bPOWER_OFF_ON_HALT=0\\n' "$ORDER_LINE"
"""


def boot_order(tmp_path, order_line, **env):
    src = SCRIPT.read_text()
    m = re.search(r"^set_boot_order_nvme_first\(\) \{\n.*?^\}\n", src, re.M | re.S)
    assert m, "set_boot_order_nvme_first not found"
    bootfs = tmp_path / "firmware"
    bootfs.mkdir()
    fn = m.group(0).replace("/boot/firmware/", str(bootfs) + "/")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "rpi-eeprom-config"
    stub.write_text(STUB)
    stub.chmod(0o755)
    prog = "set -euo pipefail\nsay() { echo \"$*\" >&2; }\n" + fn + "set_boot_order_nvme_first\n"
    prefix = env.pop("PATH_PREFIX", "")
    e = {"PATH": f"{prefix + ':' if prefix else ''}{bindir}:/usr/bin:/bin", "LOG": str(tmp_path),
         "BOOTFS": str(bootfs), "ORDER_LINE": order_line, **env}
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=e)
    rec = dict(line.split()[1:3] for line in r.stdout.splitlines() if line.startswith("RECORD "))
    applied = tmp_path / "applied.conf"
    return r, rec, (applied.read_text() if applied.exists() else None)


def test_an_sd_first_board_gets_nvme_first_and_keeps_its_other_settings(tmp_path):
    r, rec, applied = boot_order(tmp_path, "BOOT_ORDER=0xf461\\n", STAGES="1")
    assert r.returncode == 0, r.stderr
    assert rec == {"boot_order_before": "0xf461", "boot_order_set": "at-next-boot-from-sd"}
    assert "BOOT_ORDER=0xf416" in applied and "0xf461" not in applied
    assert "BOOT_UART=1" in applied and "POWER_OFF_ON_HALT=0" in applied


def test_a_write_with_no_pending_file_is_recorded_as_written(tmp_path):
    r, rec, _ = boot_order(tmp_path, "BOOT_ORDER=0xf461\\n")
    assert r.returncode == 0, r.stderr
    assert rec["boot_order_set"] == "written"


def test_a_config_with_no_boot_order_line_is_recorded_unknown_and_left_alone(tmp_path):
    r, rec, applied = boot_order(tmp_path, "")
    assert r.returncode == 0, r.stderr
    assert rec == {"boot_order_before": "unknown", "boot_order_set": "no"}
    assert applied is None


def test_a_board_already_nvme_first_is_left_alone(tmp_path):
    r, rec, applied = boot_order(tmp_path, "BOOT_ORDER=0xf416\\n")
    assert r.returncode == 0, r.stderr
    assert rec == {"boot_order_before": "0xf416", "boot_order_set": "already"}
    assert applied is None


@pytest.mark.parametrize("env", [{"READ_FAILS": "1"}, {"APPLY_FAILS": "1"}])
def test_a_failure_is_recorded_and_never_stops_the_run(tmp_path, env):
    # The disk is written by then: stopping would lose the record and its passphrase.
    r, rec, _ = boot_order(tmp_path, "BOOT_ORDER=0xf461\\n", **env)
    assert r.returncode == 0, r.stderr
    assert rec["boot_order_set"] == "no"
    assert "warning:" in r.stderr


def test_the_boot_order_runs_after_the_build_on_the_ssh_target_only():
    src = SCRIPT.read_text()
    block = src[src.index('if [ -n "$PAYLOAD_DIR" ]; then'):]
    block = block[:block.index("\nfi\n")]
    assert block.index("build_on_this_machine") < block.index("set_boot_order_nvme_first")
    assert "RECORD boot_order_set not-on-this-machine" in src


def test_the_ssh_target_run_records_the_board_serial_and_nvme_model():
    src = SCRIPT.read_text()
    block = src[src.index('if [ -n "$PAYLOAD_DIR" ]; then'):]
    block = block[:block.index("\nfi\n")]
    assert "/proc/device-tree/serial-number" in block
    assert 'echo "RECORD serial ${sn:-UNKNOWN}"' in block
    assert 'echo "RECORD nvme_model ${nm:-UNKNOWN}"' in block
    assert '"serial[text]=$(field serial)"' in src


def record_tail(tmp_path, op_exit, out=None, words="Abc123XYZabc123XYZabc123XYZabc12\n"):
    """Run the script's record and 1Password tail (from `field()` to the end) with a stub `op`."""
    src = SCRIPT.read_text()
    (tmp_path / "tail.sh").write_text(src[src.index("field() {"):])
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    op = bin_dir / "op"
    op.write_text(
        "#!/bin/sh\n"
        f'echo "$@" > "{tmp_path}/argv"\n'
        f'while [ $# -gt 0 ]; do [ "$1" = --template ] && cp "$2" "{tmp_path}/tpl"; shift; done\n'
        f"exit {op_exit}\n")
    op.chmod(0o755)
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "words").write_text(words)
    (tmp_path / "rec").write_text(
        "RECORD mac 02:00:00:aa:bb:cc\n"  # opsec-allow: synthetic locally administered MAC
        "RECORD hostname rpi5-spare-aabbcc\nRECORD boot_order_set already\n")
    driver = (
        "set -euo pipefail\n"
        'say() { echo "$*" >&2; }; die() { echo "DIE $*" >&2; exit 9; }\n'
        f'REC="{tmp_path}/rec"; STAGE="{stage}"; OUT="{out or tmp_path / 'out'}"; OP_VAULT=v; BASE_SHA256=x\n'
        f"trap 'rm -rf \"{stage}\"' EXIT\n"
        f'source "{tmp_path}/tail.sh"\n')
    (tmp_path / "out").mkdir(exist_ok=True)
    r = subprocess.run(["bash", "-c", driver], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    record = (tmp_path / "out" / "rpi5-spare-aabbcc.env")
    return r, record


def test_a_failed_vault_write_keeps_the_passphrase_in_the_record(tmp_path):
    # The disk is encrypted by then: losing the passphrase loses the board.
    r, record = record_tail(tmp_path, 1)
    assert r.returncode == 3, r.stderr
    assert "luks_passphrase=Abc123XYZabc123XYZabc123XYZabc12" in record.read_text()
    assert oct(record.stat().st_mode & 0o777) == "0o600"
    assert "1Password write to vault v failed" in r.stderr
    assert "Abc123XYZabc123XYZabc123XYZabc12" not in (tmp_path / "argv").read_text()


def test_a_vault_write_takes_the_passphrase_from_a_template_never_argv(tmp_path):
    r, record = record_tail(tmp_path, 0)
    assert r.returncode == 0, r.stderr
    assert "luks_passphrase" not in record.read_text()
    assert "Abc123XYZabc123XYZabc123XYZabc12" not in (tmp_path / "argv").read_text()
    assert '"value":"Abc123XYZabc123XYZabc123XYZabc12"' in (tmp_path / "tpl").read_text()
    assert [p.name for p in record.parent.iterdir()] == [record.name]


def test_wifi_values_are_escaped_in_the_netplan_yaml():
    src = SCRIPT.read_text()
    assert 'printf \'          password: %s\\n\' "$(yq "$(cat "$P/wifi-psk")")"' in src
    fn = src[src.index("yq() {"):].split("\n", 1)[0]
    r = subprocess.run(["bash", "-c", fn + '\nyq \'a"b\\c\''], capture_output=True, text=True, timeout=10)
    assert r.stdout == '"a\\"b\\\\c"'


def test_a_key_file_ssh_keygen_cannot_read_is_refused(tmp_path):
    bad = tmp_path / "bad.pub"
    bad.write_text("ssh-ed25519 not-a-key test\n")
    args = [a if a != "KEYS" else str(bad) for a in BASE]
    r = run(tmp_path, "--user", "spare_admin", *args, "/dev/loop-none")
    assert r.returncode != 0
    assert "is not a public key ssh-keygen can read" in r.stderr


@pytest.mark.parametrize("ssid,psk", [("lab\nwifi", "goodpass1"), ("lab", "good\tpass")])
def test_a_control_character_in_the_wifi_values_is_refused(tmp_path, ssid, psk):
    pskf = tmp_path / "psk"
    pskf.write_text(psk + "\n")
    r = run(tmp_path, "--user", "spare_admin", *BASE, "--wifi-ssid", ssid, "--wifi-psk-file", str(pskf),
            "/dev/loop-none")
    assert r.returncode != 0
    assert "holds a control character" in r.stderr


def test_an_unwritable_record_directory_is_refused_before_the_build(tmp_path):
    (tmp_path / "afile").write_text("")
    r = run(tmp_path, "--user", "spare_admin", *BASE, "--yes", "--out", str(tmp_path / "afile" / "sub"),
            "/dev/loop-none")
    assert r.returncode != 0
    assert "cannot write the record directory" in r.stderr


def test_a_failed_record_write_keeps_the_stage_with_the_passphrase(tmp_path):
    (tmp_path / "notadir").write_text("")
    r, _ = record_tail(tmp_path, 0, out=tmp_path / "notadir")
    assert r.returncode != 0
    assert "the passphrase is kept in" in r.stderr
    assert (tmp_path / "stage" / "words").read_text() == "Abc123XYZabc123XYZabc123XYZabc12\n"


def test_a_failed_eeprom_config_edit_is_recorded_and_applies_nothing(tmp_path):
    bindir = tmp_path / "bin2"
    bindir.mkdir()
    (bindir / "mktemp").write_text("#!/bin/sh\nexit 1\n")
    (bindir / "mktemp").chmod(0o755)
    r, rec, applied = boot_order(tmp_path, "BOOT_ORDER=0xf461\\n", PATH_PREFIX=str(bindir))
    assert r.returncode == 0, r.stderr
    assert rec["boot_order_set"] == "no"
    assert applied is None


def test_the_boot_partition_is_mounted_by_its_partuuid_never_the_shared_label():
    src = SCRIPT.read_text()
    assert 'blkid -p -s PART_ENTRY_UUID -o value "$p1"' in src
    assert "s|^LABEL=system-boot[[:space:]]\\+/boot/firmware[[:space:]]|PARTUUID=$boot_uuid /boot/firmware |" in src


def test_a_bad_key_line_is_refused_even_beside_a_good_one(tmp_path):
    mixed = tmp_path / "mixed.pub"
    mixed.write_text("ssh-ed25519 not-a-key test\n" + KEY)
    args = [a if a != "KEYS" else str(mixed) for a in BASE]
    r = run(tmp_path, "--user", "spare_admin", *args, "/dev/loop-none")
    assert r.returncode != 0
    assert "is not a public key ssh-keygen can read" in r.stderr


def test_an_unsupported_key_type_line_is_refused(tmp_path):
    f = tmp_path / "cert.pub"
    f.write_text(KEY + "ssh-ed25519-cert-v01@openssh.com AAAA test\n")
    args = [a if a != "KEYS" else str(f) for a in BASE]
    r = run(tmp_path, "--user", "spare_admin", *args, "/dev/loop-none")
    assert r.returncode != 0
    assert "is not a supported public key type" in r.stderr


def test_an_unreadable_passphrase_is_never_recorded_empty(tmp_path):
    r, record = record_tail(tmp_path, 0, words="")
    assert r.returncode != 0
    assert "the passphrase is kept in" in r.stderr
    assert not record.exists()
    assert (tmp_path / "stage").is_dir()


def test_a_link_planted_at_the_old_fixed_temp_names_is_never_followed(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("untouched\n")
    out = tmp_path / "out"
    out.mkdir()
    for name in (".rpi5-spare-aabbcc.env.tmp", ".write-test"):
        (out / name).symlink_to(victim)
    r, record = record_tail(tmp_path, 0)
    assert r.returncode == 0, r.stderr
    assert victim.read_text() == "untouched\n"
    assert record.is_file() and not record.is_symlink()


def test_a_bad_passphrase_stops_before_op_and_stays_in_the_record(tmp_path):
    r, record = record_tail(tmp_path, 0, words="short\n")
    assert r.returncode != 0
    assert "is not 32 characters" in r.stderr
    assert not (tmp_path / "argv").exists()
    assert "luks_passphrase=short" in record.read_text()


def test_the_record_and_write_probe_use_mktemp_names():
    src = SCRIPT.read_text()
    assert 'mktemp "$OUT/.write-test.XXXXXX"' in src
    assert 'mktemp "$OUT/.$TITLE.env.XXXXXX"' in src
    assert '.env.tmp"' not in src


def test_the_preflight_never_follows_a_planted_write_test_link(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("untouched\n")
    out = tmp_path / "records"
    out.mkdir()
    (out / ".write-test").symlink_to(victim)
    r = run(tmp_path, "--user", "spare_admin", *BASE, "--out", str(out), "/dev/loop-none")
    assert "Type yes" in r.stderr, r.stderr      # the preflight passed and the run reached the question
    assert victim.read_text() == "untouched\n"


def test_a_record_directory_that_is_a_link_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "records").symlink_to(real)
    r = run(tmp_path, "--user", "spare_admin", *BASE, "--out", str(tmp_path / "records"), "/dev/loop-none")
    assert r.returncode != 0
    assert "is a symbolic link" in r.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to give the directory another owner")
def test_a_record_directory_another_user_owns_is_refused(tmp_path):
    out = tmp_path / "records"
    out.mkdir()
    os.chown(out, 65534, 65534)
    r = run(tmp_path, "--user", "spare_admin", *BASE, "--out", str(out), "/dev/loop-none")
    assert r.returncode != 0
    assert "does not own it" in r.stderr
