"""ops/rpi-base-image/01b-verify-image.sh reads a flashed card back, on a
regular file standing in for the card: a small Pi-shaped image (an MBR, a FAT
boot partition, a root partition of random bytes) made without root by sfdisk
and mtools, "flashed" by copying it and putting 01-flash.sh's copy list on its
boot partition. Each way a card can be wrong is made once and must fail its
own check. ops/ci/test-rpi-flash-linux.sh runs the script on a real block
device after a real flash."""
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
BUILDER = REPO / "ops/rpi-base-image"
TOOLS = ["sfdisk", "mformat", "mcopy", "mmd", "mdel", "xz"]

pytestmark = pytest.mark.skipif(any(shutil.which(t) is None for t in TOOLS), reason="needs " + ", ".join(TOOLS))

BOOT = 2048            # the boot partition's first sector
BOOT_SECTORS = 32768   # 16 MiB
ROOT = BOOT + BOOT_SECTORS
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5TestKeyOnly test"


def copy_list(text):
    """01-flash.sh's BOOT_COPY_LIST and BOOT_OPTIONAL_LIST, as (source, destination)."""
    out = []
    for name in ("BOOT_COPY_LIST", "BOOT_OPTIONAL_LIST"):
        body = re.search(r"^%s='\n(.*?)^'" % name, text, re.S | re.M).group(1)
        out += [tuple(l.split()) for l in body.splitlines() if l.strip()]
    return out


def mcopy(card, src, dst):
    subprocess.run(["mcopy", "-o", "-i", "%s@@%d" % (card, BOOT * 512), str(src), "::/" + dst], check=True,
                   env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))


def make_world(tmp_path, card_keys=None):
    """The builder, an image and a card flashed from it. With card_keys the
    checkout keeps its placeholder and the card's user-data carries those keys,
    as 01-flash.sh writes it from a key list; without, the checkout carries KEY."""
    builder = tmp_path / "rpi-base-image"
    shutil.copytree(BUILDER, builder)
    ud = builder / "cloud-init-configs/user-data"
    if card_keys is None:
        ud.write_text(ud.read_text().replace("REPLACE_WITH_YOUR_PUBLIC_KEY", KEY))
    raw = tmp_path / "ubuntu.img"
    with open(raw, "wb") as fh:
        fh.truncate(64 << 20)
    subprocess.run(["sfdisk", "-q", str(raw)], input="label: dos\nstart=%d, size=%d, type=c\nstart=%d, type=83\n" % (BOOT, BOOT_SECTORS, ROOT),
                   text=True, check=True)
    subprocess.run(["mformat", "-i", "%s@@%d" % (raw, BOOT * 512), "-T", str(BOOT_SECTORS), "-v", "system-boot", "::"], check=True,
                   env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))
    with open(raw, "r+b") as fh:
        fh.seek(ROOT * 512)
        fh.write(os.urandom(4 << 20))
    # The image's own boot files, as Ubuntu ships some of them.
    for name, text in [("cmdline.txt", "console=tty1 root=LABEL=writable rootwait\n"), ("config.txt", "[all]\narm_64bit=1\n"),
                       ("user-data", "#cloud-config\n"), ("network-config", "version: 2\n")]:
        (tmp_path / name).write_text(text)
        mcopy(raw, tmp_path / name, name)
    image = tmp_path / "ubuntu.img.xz"
    with open(image, "wb") as fh:
        subprocess.run(["xz", "-c", str(raw)], stdout=fh, check=True)
    card = tmp_path / "card"
    shutil.copy(raw, card)
    subprocess.run(["mmd", "-i", "%s@@%d" % (card, BOOT * 512), "::/helper-scripts"], check=True, env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))
    for src, dst in copy_list((builder / "01-flash.sh").read_text()):
        if (builder / src).exists():
            mcopy(card, builder / src, dst)
    if card_keys is not None:
        rendered = tmp_path / "card-user-data"
        rendered.write_text(render(ud.read_text(), card_keys))
        mcopy(card, rendered, "user-data")
    for f in sorted((builder / "helper-scripts").iterdir()):
        mcopy(card, f, "helper-scripts/" + f.name)
    return builder, card, image


@pytest.fixture
def world(tmp_path):
    return make_world(tmp_path)


def render(template, keys):
    """The checkout's user-data with its placeholder line replaced by one item a key."""
    line = "      - REPLACE_WITH_YOUR_PUBLIC_KEY\n"
    assert template.count(line) == 1
    return template.replace(line, "".join('      - "%s"\n' % k for k in keys))


def keygen(directory, name, comment):
    """A throwaway public key line, made here by ssh-keygen (never a real key)."""
    path = Path(directory) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(path)],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return (path.parent / (name + ".pub")).read_text().strip()


def verify(builder, card, image, keys_file=None):
    env = dict(os.environ)
    env.pop("AUTHORIZED_KEYS_FILE", None)
    if keys_file is not None:
        env["AUTHORIZED_KEYS_FILE"] = str(keys_file)
    r = subprocess.run(["bash", str(builder / "01b-verify-image.sh"), str(card), str(image)], capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)


def test_a_card_as_01_flash_leaves_it_holds(world):
    rc, out = verify(*world)
    assert rc == 0, out
    assert "[ok] partition table: the image's" in out
    assert "[ok] root partition: the image's" in out
    assert "[ok] boot partition: 02-clone-to-nvme.sh is this checkout's 02-clone-to-nvme.sh" in out
    assert "[ok] boot partition: helper-scripts/encrypt-rootfs.sh is this checkout's" in out
    assert "put it in the Pi" in out


def test_reading_the_card_back_changes_no_byte_of_it(world):
    """On macOS 01-flash.sh leaves the card attached, unmounted, for this read:
    the read writes nothing, whether the card holds or fails."""
    builder, card, image = world
    before = hashlib.sha256(card.read_bytes()).hexdigest()
    rc, out = verify(builder, card, image)
    assert rc == 0, out
    assert hashlib.sha256(card.read_bytes()).hexdigest() == before
    with open(card, "r+b") as fh:
        fh.seek(ROOT * 512 + 12345)
        b = fh.read(1)
        fh.seek(ROOT * 512 + 12345)
        fh.write(bytes([b[0] ^ 1]))
    changed = hashlib.sha256(card.read_bytes()).hexdigest()
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert hashlib.sha256(card.read_bytes()).hexdigest() == changed


def test_a_root_partition_byte_changed_fails_the_root_check_alone(world):
    builder, card, image = world
    with open(card, "r+b") as fh:
        fh.seek(ROOT * 512 + 12345)
        b = fh.read(1)
        fh.seek(ROOT * 512 + 12345)
        fh.write(bytes([b[0] ^ 1]))
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert [l for l in out.splitlines() if l.startswith("[FAIL]")] == [l for l in out.splitlines() if "[FAIL] root partition:" in l], out


def test_a_partition_table_unlike_the_images_fails(world):
    builder, card, image = world
    subprocess.run(["sfdisk", "-q", "--part-type", str(card), "2", "8e"], check=True, capture_output=True)
    rc, out = verify(builder, card, image)
    assert rc == 1 and "[FAIL] partition table:" in out, out


def test_a_missing_or_changed_boot_file_fails_naming_it(world):
    builder, card, image = world
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    subprocess.run(["mdel", "-i", "%s@@%d" % (card, BOOT * 512), "::/05-enable-fips.sh"], check=True, env=env)
    (builder / "02-clone-to-nvme.sh").write_text("#!/bin/sh\necho changed in the checkout after the flash\n")
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert "[FAIL] boot partition: 05-enable-fips.sh is missing" in out
    assert "[FAIL] boot partition: 02-clone-to-nvme.sh is not this checkout's 02-clone-to-nvme.sh" in out


def test_a_changed_or_added_file_of_the_boot_partition_fails(world):
    builder, card, image = world
    tmp = card.parent
    (tmp / "cmdline.txt").write_text("console=tty1 root=LABEL=writable rootwait init=/bin/sh\n")
    mcopy(card, tmp / "cmdline.txt", "cmdline.txt")
    (tmp / "evil.sh").write_text("#!/bin/sh\n")
    mcopy(card, tmp / "evil.sh", "helper-scripts/evil.sh")
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert "[FAIL] boot partition: cmdline.txt is not the image's (it was changed after the flash)" in out
    assert "[FAIL] boot partition: helper-scripts/evil.sh is in neither the image nor 01-flash.sh's copy list" in out
    assert "[ok] boot partition: 1 of the image's own files are the image's" in out


def mmd(card, path):
    subprocess.run(["mmd", "-i", "%s@@%d" % (card, BOOT * 512), "::/" + path], check=True, env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))


def test_macos_metadata_on_the_boot_partition_is_ignored_and_any_other_extra_file_fails(world):
    """A Mac writes Spotlight, file-event and trash folders and ._ files on a
    FAT volume it mounts: they are not the card's content. Anything else extra
    still fails."""
    builder, card, image = world
    tmp = card.parent
    (tmp / "meta").write_text("x\n")
    for d in (".Spotlight-V100", ".Spotlight-V100/Store-V2", ".fseventsd", ".Trashes", ".Trashes/501", ".TemporaryItems"):
        mmd(card, d)
    for f in (".Spotlight-V100/Store-V2/store.db", ".fseventsd/fseventsd-uuid", ".Trashes/501/x", ".TemporaryItems/folders.501",
              ".metadata_never_index", ".DS_Store", "helper-scripts/.DS_Store", "._cmdline.txt", "helper-scripts/._x"):
        mcopy(card, tmp / "meta", f)
    rc, out = verify(builder, card, image)
    assert rc == 0, out
    assert "[ok] boot partition: 9 macOS metadata files ignored (.Spotlight-V100, .fseventsd, .Trashes, .TemporaryItems, .metadata_never_index, .DS_Store, ._*)" in out
    (tmp / "notes.txt").write_text("x\n")
    mcopy(card, tmp / "notes.txt", "notes.txt")
    mcopy(card, tmp / "notes.txt", ".Spotlight-notes.txt")
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert "[FAIL] boot partition: notes.txt is in neither the image nor 01-flash.sh's copy list" in out
    assert "[FAIL] boot partition: .Spotlight-notes.txt is in neither the image nor 01-flash.sh's copy list" in out
    assert ".fseventsd/fseventsd-uuid is in neither" not in out
    # .metadata_never_index and .TemporaryItems are set aside at the top of the
    # partition only; elsewhere they are extra files like any other.
    mcopy(card, tmp / "notes.txt", "helper-scripts/.metadata_never_index")
    rc, out = verify(builder, card, image)
    assert "[FAIL] boot partition: helper-scripts/.metadata_never_index is in neither the image nor 01-flash.sh's copy list" in out


def test_a_hidden_extra_file_on_the_boot_partition_fails(world):
    """FAT's hidden attribute keeps a file out of a plain mdir listing: the
    check lists hidden files too, so one is still an extra file."""
    builder, card, image = world
    tmp = card.parent
    (tmp / "payload.sh").write_text("#!/bin/sh\n")
    mcopy(card, tmp / "payload.sh", "payload.sh")
    subprocess.run(["mattrib", "-i", "%s@@%d" % (card, BOOT * 512), "+h", "::/payload.sh"], check=True,
                   env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))
    rc, out = verify(builder, card, image)
    assert rc == 1, out
    assert "[FAIL] boot partition: payload.sh is in neither the image nor 01-flash.sh's copy list" in out


def test_a_user_data_with_no_key_fails(world):
    builder, card, image = world
    ud = builder / "cloud-init-configs/user-data"
    ud.write_text(ud.read_text().replace(KEY, "ssh_import_id: []"))
    mcopy(card, ud, "user-data")
    rc, out = verify(builder, card, image)
    assert rc == 1 and "user-data names no SSH public key" in out, out


needs_keygen = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen")


@needs_keygen
def test_with_a_key_list_the_cards_keys_are_exactly_the_list(tmp_path):
    k1, k2 = keygen(tmp_path, "k1", "zagros-operator-one"), keygen(tmp_path, "k2", "zagros-operator-two")
    builder, card, image = make_world(tmp_path, [k1, k2])
    keys = tmp_path / "authorized_keys"
    keys.write_text("# zagros\n%s\n%s\n" % (k1, k2))
    rc, out = verify(builder, card, image, keys)
    assert rc == 0, out
    assert "[ok] boot partition: user-data authorizes exactly the 2 listed SSH public keys" in out
    assert k1.split()[1] not in out, "no whole key is printed"


@needs_keygen
def test_with_a_key_list_a_listed_key_missing_from_the_card_fails_naming_it(tmp_path):
    k1, k2 = keygen(tmp_path, "k1", "zagros-operator-one"), keygen(tmp_path, "k2", "zagros-operator-two")
    builder, card, image = make_world(tmp_path, [k1])
    keys = tmp_path / "authorized_keys"
    keys.write_text("%s\n%s\n" % (k1, k2))
    rc, out = verify(builder, card, image, keys)
    assert rc == 1, out
    assert "[FAIL] boot partition: user-data does not authorize the listed key ssh-ed25519 zagros-operator-two (flash again" in out, out
    assert k2.split()[1] not in out


@needs_keygen
def test_with_a_key_list_an_extra_key_on_the_card_fails(tmp_path):
    k1, k2 = keygen(tmp_path, "k1", "zagros-operator-one"), keygen(tmp_path, "k2", "zagros-intruder")
    builder, card, image = make_world(tmp_path, [k1, k2])
    keys = tmp_path / "authorized_keys"
    keys.write_text("%s\n" % k1)
    rc, out = verify(builder, card, image, keys)
    assert rc == 1, out
    assert "[FAIL] boot partition: user-data authorizes a key that is not on the list: ssh-ed25519 zagros-intruder (flash again" in out, out


@needs_keygen
def test_with_a_key_list_that_is_not_one_key_a_line_it_cannot_run(tmp_path):
    k1 = keygen(tmp_path, "k1", "zagros-operator-one")
    builder, card, image = make_world(tmp_path, [k1])
    keys = tmp_path / "authorized_keys"
    keys.write_text('%s\nfrom="*" %s\n' % (k1, k1))
    rc, out = verify(builder, card, image, keys)
    assert rc == 2 and "%s:2" % keys in out, out


def test_a_partition_is_not_a_card(world, tmp_path):
    builder, card, image = world
    rc, out = verify(builder, tmp_path, image)
    assert rc == 2 and "neither a disk nor a file" in out, out


def test_a_user_data_with_the_key_placeholder_fails(world):
    builder, card, image = world
    ud = builder / "cloud-init-configs/user-data"
    ud.write_text(ud.read_text().replace(KEY, "REPLACE_WITH_YOUR_PUBLIC_KEY"))
    mcopy(card, ud, "user-data")
    rc, out = verify(builder, card, image)
    assert rc == 1 and "user-data still has the SSH key placeholder" in out, out


def test_what_cannot_be_read_is_exit_2(world, tmp_path):
    builder, card, image = world
    rc, out = verify(builder, tmp_path / "no-such-card", image)
    assert rc == 2 and "does not exist" in out, out
    half = tmp_path / "half.img.xz"
    half.write_bytes(image.read_bytes()[:200])
    rc, out = verify(builder, card, half)
    assert rc == 2 and "not a whole xz file" in out, out


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file of mode 000, so nothing would ask")
def test_a_card_only_root_can_read_asks_sudo_once_for_every_read(world, tmp_path):
    """With no terminal sudo caches nothing between calls, so each sudo was a
    fresh prompt: the check runs itself again as root, once."""
    builder, card, image = world
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    (bin_ / "sudo").write_text("""#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_CALLS"
chmod 644 "$STUB_CARD"
while [ $# -gt 0 ]; do case "$1" in -A) shift ;; --) shift; break ;; *) break ;; esac; done
exec "$@"
""")
    (bin_ / "sudo").chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), STUB_CALLS=str(calls), STUB_CARD=str(card))
    card.chmod(0)
    r = subprocess.run(["bash", str(builder / "01b-verify-image.sh"), str(card), str(image)], capture_output=True, text=True,
                       timeout=120, env=env, stdin=subprocess.DEVNULL)
    out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
    assert r.returncode == 0, out
    assert calls.read_text().count("sudo ") == 1, calls.read_text()
    # A card that is not there is refused before anything asks.
    calls.unlink()
    r = subprocess.run(["bash", str(builder / "01b-verify-image.sh"), str(tmp_path / "gone"), str(image)], capture_output=True, text=True,
                       timeout=60, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode == 2 and not calls.exists(), r.stderr


def test_on_macos_the_card_is_read_from_its_raw_device_in_large_blocks(world, tmp_path):
    """/dev/diskN is buffered and reads in 16 KB transfers; /dev/rdiskN with dd
    in blocks of up to 4 MiB at the partition offsets does not. Here dd is a stand-in that reads the card file for /dev/rdisk4."""
    builder, card, image = world
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    real_dd = shutil.which("dd")
    (bin_ / "uname").write_text("#!/usr/bin/env bash\necho Darwin\n")
    (bin_ / "dd").write_text("""#!/usr/bin/env bash
echo "dd $*" >> "$STUB_CALLS"
[ -z "${STUB_DD_FAIL:-}" ] || { echo "dd: /dev/rdisk4: Input/output error" >&2; exit 1; }
args=()
for a in "$@"; do case "$a" in if=/dev/rdisk4) args+=("if=$STUB_RAW") ;; *) args+=("$a") ;; esac; done
exec %s "${args[@]}"
""" % real_dd)
    for f in ("uname", "dd"):
        (bin_ / f).chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), STUB_CALLS=str(calls), STUB_RAW=str(card))
    data = card.read_bytes()
    out = tmp_path / "out"

    def read(disk, off, n):
        if calls.exists():
            calls.unlink()
        r = subprocess.run(["bash", "-c", 'source "$1"; disk_range "$2" "$3" "$4" > "$5"', "_", str(builder / "01b-verify-image.sh"),
                            disk, str(off), str(n), str(out)], capture_output=True, text=True, timeout=60, env=env)
        assert r.returncode == 0, r.stderr
        return out.read_bytes(), (calls.read_text().splitlines() if calls.exists() else [])

    # The root partition starts at 17 MiB: up to the 20 MiB boundary in 1 MiB
    # blocks, then the rest of it (44 MiB) in 4 MiB blocks.
    n = (64 << 20) - ROOT * 512
    got, dd = read("/dev/disk4", ROOT * 512, n)
    assert got == data[ROOT * 512:ROOT * 512 + n]
    assert dd == ["dd if=/dev/rdisk4 bs=1048576 skip=17 count=3", "dd if=/dev/rdisk4 bs=4194304 skip=5 count=11"], dd
    # Past a 4 MiB boundary, with a tail that is not a whole 4 MiB block.
    got, dd = read("/dev/disk4", 4 << 20, (8 << 20) + 1024)
    assert got == data[4 << 20:(12 << 20) + 1024]
    assert dd == ["dd if=/dev/rdisk4 bs=4194304 skip=1 count=2", "dd if=/dev/rdisk4 bs=1024 skip=12288 count=1"], dd
    got, dd = read("/dev/disk4", 0, 512)
    assert got == data[:512] and dd == ["dd if=/dev/rdisk4 bs=512 skip=0 count=1"], dd
    # Shorter than the way to the next boundary: sectors, never past the length.
    got, dd = read("/dev/disk4", BOOT * 512, 3 * 512)
    assert got == data[BOOT * 512:BOOT * 512 + 1536] and dd == ["dd if=/dev/rdisk4 bs=512 skip=2048 count=3"], dd
    # A file (a test's card) and Linux's devices are read as they are, without dd.
    got, dd = read(str(card), ROOT * 512, 1000)
    assert got == data[ROOT * 512:ROOT * 512 + 1000] and dd == [], dd
    # A raw read that fails (a card pulled, an I/O error) is a failure of the
    # read, not a short stream that the check would call a different card.
    r = subprocess.run(["bash", "-c", 'source "$1"; disk_range /dev/disk4 0 512 > /dev/null', "_", str(builder / "01b-verify-image.sh")],
                       capture_output=True, text=True, timeout=60, env=dict(env, STUB_DD_FAIL="1"))
    assert r.returncode != 0, r.stderr


def test_the_card_is_read_only_through_disk_range():
    text = (BUILDER / "01b-verify-image.sh").read_text()
    for what in ("disk.mbr", "card-boot.img", "sha256)\""):
        line = [l for l in text.splitlines() if "disk_range" in l and what in l]
        assert line and all("|| die" in l for l in line), (what, line)
    reads = [l for l in text.splitlines() if '"$DISK"' in l and re.search(r"\b(head|tail|cat|dd|mcopy|mdir)\b", l)]
    assert reads == [], reads
    assert '$DISK@@' not in text, "mtools reads a copy of the boot partition, not the card"


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="needs shellcheck")
def test_the_script_is_shellcheck_clean():
    subprocess.run(["shellcheck", "-x", "ops/rpi-base-image/01b-verify-image.sh"], cwd=REPO, check=True)
