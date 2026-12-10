"""ops/scripts/small-computer-endstate.py, the collector `goatbuilder doctor
--target --live` runs on a small computer, run against the stand-in machine of
tests/fixtures/small-computer/machine.sh: real LUKS2 headers made by the real
cryptsetup, stand-in tools for the rest. Needs no root."""
import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "ops/scripts/small-computer-endstate.py"
MACHINE = REPO / "tests/fixtures/small-computer/machine.sh"

CRYPTSETUP = "/usr/sbin/cryptsetup"
needs_cryptsetup = pytest.mark.skipif(not Path(CRYPTSETUP).exists(), reason="needs cryptsetup at /usr/sbin/cryptsetup")


def machine(tmp_path, release="24.04"):
    subprocess.run(["bash", str(MACHINE), str(tmp_path), release], check=True, capture_output=True)
    return tmp_path


def facts(d):
    env = dict(os.environ, SMALL_COMPUTER_ROOT=str(d / "root"), SMALL_COMPUTER_HOME="/home/goatnet",
               SMALL_COMPUTER_PATH="%s:/usr/sbin:/usr/bin:/sbin:/bin" % (d / "bin"))
    out = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@needs_cryptsetup
def test_a_pi_as_the_builder_leaves_it(tmp_path):
    f = facts(machine(tmp_path))
    assert f["os"] == {"id": "ubuntu", "version_id": "24.04", "pretty_name": "Ubuntu 24.04.4 LTS"}
    assert f["board"] == "Raspberry Pi 5 Model B Rev 1.0"
    assert [d["type"] for d in f["root"]["chain"]] == ["crypt", "part", "disk"]
    luks = f["luks"]
    assert luks["version"] == 2 and luks["device"].endswith("luks.img")
    meta = luks["metadata"]
    assert sorted(meta["keyslots"]) == ["0", "1"]
    for slot in meta["keyslots"].values():
        assert slot["kdf"]["type"] == "pbkdf2" and slot["kdf"]["hash"] == "sha256"
        assert slot["area"]["encryption"] == "aes-xts-plain64" and slot["key_size"] == 64
    assert meta["segments"]["0"]["encryption"] == "aes-xts-plain64"
    assert meta["digests"]["0"] == {"type": "pbkdf2", "hash": "sha256"}
    assert meta["requirements"] == {}
    assert f["mapping"] == {"name": "/dev/mapper/rootfs", "type": "LUKS2", "cipher": "aes-xts-plain64", "keysize": "512 bits"}
    assert f["crypttab"] == [{"name": "rootfs", "device": "/dev/nvme0n1p2", "key": "-", "options": ["luks", "initramfs", "keyscript=yubikey_unlock", "noauto"]}]
    assert f["initramfs"]["ykchalresp"] and f["initramfs"]["yubikey_unlock"] and not f["initramfs"]["dropbear"]
    assert f["initramfs"]["builder"] == "initramfs-tools" and f["initramfs"]["file"] == "/boot/firmware/initrd.img"
    assert "modules" not in f["initramfs"] and "fido2" not in f["initramfs"]
    # No os_prefix in config.txt: both copies are the boot partition's top level.
    assert f["boot_files"] == {"next": "/boot/firmware/", "current": "/boot/firmware/"}
    assert f["cmdline"] == ["root=/dev/mapper/rootfs", "cryptdevice=/dev/nvme0n1p2:rootfs", "fips=1"]
    assert f["kernel_fips"] == "absent"
    assert f["openssl_providers"]["fips"]["status"] == "active"
    assert f["sshd"]["passwordauthentication"] == "no" and "port" not in f["sshd"]
    assert f["first_boot"] == {"finished": True, "status": "done"}
    assert f["boot_order"] == "0xf416"
    # As the builder leaves OpenSSL: no default properties, so MD5 computes.
    assert f["openssl_md5"] == "computes"


@needs_cryptsetup
def test_a_pi_as_the_2604_steps_leave_it(tmp_path):
    # docs/design/rpi-ubuntu-2604-steps.md: dracut, piboot-try's copies,
    # rd.luks.name and a FIDO2 token in place of challenge-response.
    d = machine(tmp_path, "26.04")
    f = facts(d)
    uuid = f["luks"]["uuid"]
    assert f["os"]["version_id"] == "26.04"
    assert f["boot_files"] == {"next": "/boot/firmware/new/", "current": "/boot/firmware/current/", "next_state": "unknown"}
    i = f["initramfs"]
    assert i["builder"] == "dracut" and i["file"] == "/boot/firmware/new/initrd.img"
    assert {"crypt", "systemd-cryptsetup", "fido2"} <= set(i["modules"])
    assert i["systemd_cryptsetup"] and i["fido2"] and not i["ykchalresp"] and not i["dropbear"]
    assert f["crypttab"] == [{"name": "rootfs", "device": "UUID=" + uuid, "key": "none", "options": ["luks", "fido2-device=auto"]}]
    assert f["cmdline"] == ["root=/dev/mapper/rootfs", "rd.luks.name=%s=rootfs" % uuid, "fips=1"]
    assert f["cmdline_next"] == f["cmdline"]
    assert f["luks"]["metadata"]["tokens"] == {"0": {"type": "systemd-fido2", "keyslots": ["1"]}}
    # The token's credential and salt are not printed.
    assert "fido2-credential" not in json.dumps(f) and "fido2-salt" not in json.dumps(f)


@needs_cryptsetup
def test_the_next_boots_copy_is_read_by_piboot_trys_rule(tmp_path):
    d = machine(tmp_path, "26.04")
    fw = d / "root/boot/firmware"
    # A step changed new/ only: the next boot's command line is new/'s.
    (fw / "current/cmdline.txt").write_text("root=/dev/mapper/rootfs\n")
    (fw / "new/cmdline.txt").write_text("root=/dev/mapper/rootfs fips=1\n")
    assert facts(d)["cmdline_next"] == ["root=/dev/mapper/rootfs", "fips=1"]
    # The try is not pending: new/ is still the copy a try boots, and its state says so.
    (fw / "new/state").write_text("bad\n")
    f = facts(d)
    assert f["boot_files"]["next_state"] == "bad" and f["cmdline_next"] == ["root=/dev/mapper/rootfs", "fips=1"]
    # A [tryboot] prefix that is the [all] prefix is no second copy.
    (fw / "config.txt").write_text("[all]\nos_prefix=current/\n[tryboot]\nos_prefix=current/\n")
    f = facts(d)
    assert f["boot_files"] == {"next": "/boot/firmware/current/", "current": "/boot/firmware/current/"}
    assert f["cmdline_next"] == ["root=/dev/mapper/rootfs"] and f["initramfs"]["file"] == "/boot/firmware/current/initrd.img"
    # A commented-out prefix does not count.
    (fw / "config.txt").write_text("[all]\nos_prefix=current/\n[tryboot]\n# os_prefix=new/\n")
    assert facts(d)["boot_files"]["next"] == "/boot/firmware/current/"


@needs_cryptsetup
def test_a_dracut_listing_that_cannot_be_read_or_lacks_the_fido2_plugin(tmp_path):
    d = machine(tmp_path, "26.04")
    tool = d / "bin/lsinitrd"
    text = tool.read_text()
    # lsinitrd exits 0 when it cannot read the image: no modules listed is an error.
    tool.write_text("#!/bin/sh\nprintf 'Image: x\\n=====\\nVersion: \\n\\ndracut modules:\\n=====\\n=====\\n'\necho 'Permission denied' >&2\n")
    assert facts(d)["initramfs"] == {"error": "lsinitrd: no dracut modules or files listed for /boot/firmware/new/initrd.img"}
    # libfido2 without libcryptsetup's FIDO2 token plugin opens no token.
    tool.write_text("\n".join(l for l in text.splitlines() if "libcryptsetup-token-systemd-fido2" not in l) + "\n")
    assert facts(d)["initramfs"]["fido2"] is False


@needs_cryptsetup
def test_md5_is_refused_only_on_openssls_own_refusal(tmp_path):
    d = machine(tmp_path)
    tool = d / "bin/openssl"
    text = tool.read_text()
    tool.write_text(text.replace('echo "MD5(/dev/null)= d41d8cd98f00b204e9800998ecf8427e"; exit 0', 'echo "Error setting digest: unsupported" >&2; exit 1'))
    assert facts(d)["openssl_md5"] == "refused"
    tool.write_text(text.replace('echo "MD5(/dev/null)= d41d8cd98f00b204e9800998ecf8427e"; exit 0', 'echo "openssl: cannot load config" >&2; exit 1'))
    assert facts(d)["openssl_md5"] == {"error": "openssl: openssl: cannot load config"}


@needs_cryptsetup
def test_no_salt_digest_or_token_content_is_printed(tmp_path):
    d = machine(tmp_path)
    f = facts(d)

    def keys(v):
        if isinstance(v, dict):
            for k, x in v.items():
                yield k
                yield from keys(x)
        elif isinstance(v, list):
            for x in v:
                yield from keys(x)
    assert not {"salt", "digest"} & set(keys(f["luks"]))
    # A Clevis token holds its server's address: only its type is printed.
    tok = d / "token.json"
    tok.write_text(json.dumps({"type": "clevis", "keyslots": ["1"], "jwe": {"ciphertext": "x"}, "url": "http://192.0.2.5"}))
    subprocess.run([CRYPTSETUP, "token", "import", "--json-file", str(tok), str(d / "luks.img")], check=True, capture_output=True)
    f = facts(d)
    assert f["luks"]["metadata"]["tokens"] == {"0": {"type": "clevis", "keyslots": ["1"]}}
    # Nothing of the command line but the words judged: no address.
    assert "192.0.2" not in json.dumps(f)
    # A Clevis token whose JWE header names its pin, as clevis luks bind writes it:
    # the pin is printed, the address in the same header is not.
    prot = base64.urlsafe_b64encode(json.dumps({"alg": "ECDH-ES", "enc": "A256GCM", "clevis": {"pin": "tang", "tang": {"url": "http://192.0.2.5"}}}).encode()).decode().rstrip("=")
    tok.write_text(json.dumps({"type": "clevis", "keyslots": [], "jwe": {"protected": prot, "ciphertext": "", "iv": "", "tag": "", "encrypted_key": ""}}))
    subprocess.run([CRYPTSETUP, "token", "import", "--json-file", str(tok), str(d / "luks.img")], check=True, capture_output=True)
    f = facts(d)
    assert f["luks"]["metadata"]["tokens"]["1"] == {"type": "clevis", "keyslots": [], "pin": "tang"}
    assert "192.0.2" not in json.dumps(f)


@needs_cryptsetup
def test_an_unfinished_reencryption_and_argon2_are_read_as_they_are(tmp_path):
    d = machine(tmp_path)
    # A reencryption begun and not finished, as a power cut mid-encryption leaves it.
    part = tmp_path / "half.img"
    with open(part, "wb") as fh:
        fh.truncate(40 << 20)
    subprocess.run([CRYPTSETUP, "reencrypt", "--encrypt", "--init-only", "-q", "--type", "luks2", "-c", "aes-xts-plain64", "-s", "512",
                    "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000", "--reduce-device-size", "16M",
                    "--key-file", str(d / "pass"), str(part)], check=True, capture_output=True)
    lsblk = (d / "bin/lsblk").read_text().replace(str(d / "luks.img"), str(part))
    (d / "bin/lsblk").write_text(lsblk)
    meta = facts(d)["luks"]["metadata"]
    assert meta["requirements"] == {"mandatory": ["online-reencrypt-v2"]}
    assert "linear" in [g["type"] for g in meta["segments"].values()]
    d = machine(tmp_path / "argon")
    subprocess.run([CRYPTSETUP, "luksAddKey", "-q", "--pbkdf", "argon2id", "--pbkdf-memory", "32",
                    "--pbkdf-force-iterations", "4", "--key-file", str(d / "pass"), str(d / "luks.img"), str(d / "yk")],
                   check=True, capture_output=True)
    slots = facts(d)["luks"]["metadata"]["keyslots"]
    assert sorted(k["kdf"]["type"] for k in slots.values()) == ["argon2id", "pbkdf2", "pbkdf2"]


@needs_cryptsetup
def test_a_root_that_is_not_encrypted_names_no_luks_device(tmp_path):
    d = machine(tmp_path)
    (d / "bin/lsblk").write_text('#!/bin/sh\necho \'{"blockdevices": [{"name": "/dev/nvme0n1p2", "type": "part", "fstype": "ext4", "children": [{"name": "/dev/nvme0n1", "type": "disk", "fstype": null}]}]}\'\n')
    f = facts(d)
    assert f["luks"] == {"error": "the root is on no LUKS device"}
    assert f["mapping"] == {"error": "the root is on no crypt device"}


@needs_cryptsetup
def test_what_cannot_be_read_is_an_error_never_a_guess(tmp_path):
    d = machine(tmp_path)
    for gone in ["etc/os-release", "etc/crypttab", "proc/cmdline", "boot/firmware/initrd.img"]:
        os.remove(d / "root" / gone)
    for gone in ["openssl", "sshd", "cloud-init"]:
        (d / "bin" / gone).write_text("#!/bin/sh\necho 'cannot' >&2\nexit 1\n")
    f = facts(d)
    for key in ["os", "crypttab", "cmdline", "openssl_providers", "sshd"]:
        assert "error" in f[key], key
    assert "error" in f["first_boot"]["status"]
    assert "error" in f["initramfs"]



@needs_cryptsetup
def test_a_first_boot_done_with_recoverable_errors_is_done(tmp_path):
    # cloud-init status exits 2 when the boot finished with recoverable errors (a
    # warning such as an interface it could not rename); the status line still says
    # done. Exit 1 (a critical error) stays an error, as above.
    d = machine(tmp_path)
    (d / "bin" / "cloud-init").write_text("#!/bin/sh\nprintf 'status: done\\nextended_status: degraded done\\n'\nexit 2\n")
    assert facts(d)["first_boot"] == {"finished": True, "status": "done", "recoverable_errors": True}


@pytest.mark.skipif(subprocess.run(["unshare", "-r", "true"], capture_output=True).returncode != 0, reason="needs an unprivileged user namespace (unshare -r)")
@needs_cryptsetup
def test_as_root_the_test_variables_are_ignored(tmp_path):
    # Root in a user namespace of its own: the collector reads this machine,
    # not the stand-in tree and tools the variables name.
    d = machine(tmp_path)
    env = dict(os.environ, SMALL_COMPUTER_ROOT=str(d / "root"), SMALL_COMPUTER_PATH="%s:/usr/sbin:/usr/bin:/sbin:/bin" % (d / "bin"))
    out = subprocess.run(["unshare", "-r", sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, check=True, timeout=180)
    f = json.loads(out.stdout)
    assert f["root_user"] is True
    assert f["board"] != "Raspberry Pi 5 Model B Rev 1.0" or Path("/proc/device-tree/model").exists()
    assert f["os"] != facts(d)["os"] or Path("/etc/os-release").read_text().find("24.04.4") >= 0
    assert f.get("boot_order") != "0xf416"


@needs_cryptsetup
@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen")
def test_the_login_users_authorized_keys_are_reported_by_type_key_and_comment(tmp_path):
    d = machine(tmp_path / "m")
    assert facts(d)["authorized_keys"] == {"user": "goatnet", "file": "/home/goatnet/.ssh/authorized_keys", "keys": []}
    lines = []
    for name, comment in (("k1", "zagros-operator-one"), ("k2", "")):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(tmp_path / name)], check=True, capture_output=True)
        lines.append((tmp_path / (name + ".pub")).read_text().strip())
    # Options before a key, a comment line and a blank line.
    (d / "root/home/goatnet/.ssh/authorized_keys").write_text('# keys\n\nno-pty,from="192.0.2.0/24" %s\n%s\n' % (lines[0], lines[1]))
    got = facts(d)["authorized_keys"]["keys"]
    assert got == [{"type": "ssh-ed25519", "key": lines[0].split()[1], "comment": "zagros-operator-one"},
                   {"type": "ssh-ed25519", "key": lines[1].split()[1], "comment": ""}], got
    # A login user the user database does not hold.
    env = {"SUDO_USER": "zagros-nobody"}
    out = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True,
                         env={k: v for k, v in dict(os.environ, SMALL_COMPUTER_ROOT=str(d / "root"), **env).items() if k != "SMALL_COMPUTER_HOME"})
    assert json.loads(out.stdout)["authorized_keys"] == {"error": "no user zagros-nobody on this machine"}


def test_it_runs_on_this_machine_and_prints_json():
    # Unprivileged, on whatever this is: every fact is a value or an error.
    out = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True, timeout=180)
    f = json.loads(out.stdout)
    assert f["root_user"] is (os.geteuid() == 0)
    assert set(f) >= {"os", "arch", "root", "luks", "mapping", "crypttab", "initramfs", "sshd", "first_boot"}


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="needs shellcheck")
def test_the_fixture_script_is_shellcheck_clean():
    subprocess.run(["shellcheck", str(MACHINE)], check=True)
