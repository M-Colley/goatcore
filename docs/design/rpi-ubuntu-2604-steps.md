# The Pi builder on Ubuntu 26.04: a second step set on dracut and systemd-cryptsetup

| Field | Value |
|---|---|
| Status | **Designed, not built**, except the 26.04 Tang step (`ops/rpi-base-image/dracut/04-bind-tang.sh`, built, with its CI tests). Part of J12, "Fast follow after 1.0" in [goatbuilder-v1-gate.md](goatbuilder-v1-gate.md) |
| Design | [goatbuilder-build-targets.md](goatbuilder-build-targets.md) §3.1 (the `rpi5` model; open question 4, "support both" 24.04 and 26.04, decided 23 Nov) · `ops/rpi-base-image/README.md` |
| Audience | whoever reviews or builds the 26.04 steps, and whoever runs `goatbuilder image rpi5 --ubuntu 26.04` once they are built |

## What changes on 26.04

Ubuntu 26.04's Raspberry Pi image builds its initramfs with dracut and opens an
encrypted root with systemd-cryptsetup. The 24.04 steps write initramfs-tools
hooks, crypttab keyscripts and a `cryptdevice=` word, and none of these is read
by the 26.04 boot. The 26.04 steps are therefore a second set, selected by the
model's Ubuntu release, and not a version bump of the first.

| | 24.04 (built) | 26.04 |
|---|---|---|
| Initramfs | initramfs-tools: hooks in `/etc/initramfs-tools/`, `update-initramfs -u`, read back with `lsinitramfs` | dracut: `/etc/dracut.conf.d/`, `dracut` per kernel, read back with `lsinitrd` |
| How the root is named for unlock | crypttab's `rootfs` line, read by cryptroot; `cryptdevice=<part>:rootfs` on the command line (`03-prepare-encryption.sh:121`) | `rd.luks.name=<LUKS UUID>=rootfs` on the command line, read by systemd-cryptsetup's generator in the initramfs |
| Boot files | `/boot/firmware/cmdline.txt` and `initrd.img` | piboot-try's two copies, `current/` (known-good) and `new/` (each rebuild), found by `dracut/lib/boot-files.sh` |
| YubiKey | challenge-response keyscript in crypttab (`04-enroll-yubikey.sh:146`) | systemd-cryptsetup takes no `keyscript=`. A YubiKey 5 unlocks as a FIDO2 token: `systemd-cryptenroll`, crypttab `fido2-device=auto`, and dracut's `fido2` module (`73fido2`, in `dracut-core` 110) |
| SSH into the initramfs | `dropbear-initramfs` (step 03b) | none packaged: in the 26.04 archive `dropbear-initramfs` depends on `initramfs-tools`, and no dracut SSH module (`dracut-sshd`, `dracut-crypt-ssh`) exists. Measured with `apt-cache` in `ubuntu:26.04`, 8 Dec 2026 |
| Tang | `04-bind-tang.sh` (built) | `dracut/04-bind-tang.sh` (built): the same binding, clevis-dracut's modules, `rd.neednet=1` and `ip=dhcp` |

## The gap between the built Tang step and the encryption

The built 26.04 Tang step cannot run on a Pi these steps build, because nothing
writes the `rd.luks.name` word it requires. `dracut/04-bind-tang.sh` refuses
unless the next boot's command line names the root as
`rd.luks.name=<UUID>=rootfs` and that UUID is the root's (`dracut/04-bind-tang.sh:90`).
Its message says `helper-scripts/encrypt-rootfs.sh` writes the word. That
script writes no boot file: after the encryption it opens, repairs, expands and
reboots (`encrypt-rootfs.sh` steps 4 to 6).

The UUID is the LUKS2 header's, and the header exists only once
`cryptsetup reencrypt --encrypt` has run. In the 24.04 order the boot files are
written first (step 03, from Ubuntu) and the encryption runs after (from the
initramfs), so the UUID is not known when the command line is written. The
26.04 set closes the gap by its order: it encrypts first and writes the boot
files with the UUID the header holds.

## The design: encrypt the NVMe root from the SD card

On 26.04 the NVMe's root is encrypted while the Pi still runs from the SD
card, before the card comes out. The NVMe root is not mounted then, so the
encryption is an ordinary command over SSH; the LUKS UUID exists before any
boot file is written; and no SSH server is needed in the initramfs. This is
also the "SD-card seed that installs itself to NVMe" that §3.1 of the build
targets folds into the Pi builder.

| Step | 26.04 | Change from 24.04 | Proof (`doctor --target --live` rows) |
|---|---|---|---|
| `prerequisites` (00) | `00-prerequisites.sh` | none: the 26.04 golden image is pinned (`ops/goatbuilder/families/small-computer.yaml:24`) | as 24.04 |
| `flash`, `verify-image` (01, 01b) | `01-flash.sh`, `01b-verify-image.sh` | none in the scripts; not measured with the 26.04 image | as 24.04 |
| `boot` | a person | none | as 24.04 |
| `clone` (02) | `02-clone-to-nvme.sh` | writes the NVMe's command line through `boot-files.sh` (both copies), not `/boot/firmware/cmdline.txt` (`02-clone-to-nvme.sh:203`); leaves the boot order to step 03, so a reboot before the encryption still boots the SD card | the NVMe holds the clone; the SD card is the root |
| `encrypt` (03) | `dracut/03-encrypt-from-sd.sh`, new, run as root on the SD-booted Pi | replaces 03, 03b and the console step. Below | root and primitives: LUKS2 on NVMe, AES-XTS, PBKDF2 on every keyslot, no unfinished reencryption |
| take the card out | a person | the card comes out after the encryption, not before it | the root's disk is the NVMe, opened as `rootfs`; the boot order is `0xf416` |
| `yubikey` (04) | `dracut/04-enroll-fido2.sh`, new | FIDO2 in place of challenge-response. Below | unlock: a `systemd-fido2` token, `fido2-device=` on the crypttab line, `fido2` in the initramfs |
| `tang` (04) | `dracut/04-bind-tang.sh` (built) | none; it runs once step 03 has written `rd.luks.name` | as 24.04 |
| `fips` (05) | `05-enable-fips.sh` | `fips=1` written to `new/`'s command line through `boot-files.sh`; the initramfs rebuilt by dracut, not `update-initramfs -u` (`05-enable-fips.sh:369`); its dropbear step (`:334` to `:364`) has nothing to do | fips and ssh |
| `verify-box` (06) | goatbuilder reads | none | every row of the model's end state |

**Step 03 on 26.04, `dracut/03-encrypt-from-sd.sh`.** Run as root on the
SD-booted Pi, after `clone`:

1. Check and shrink the NVMe root's ext4 by 16 MiB (`e2fsck -f`, `resize2fs`),
   as `encrypt-rootfs.sh` does.
2. `cryptsetup reencrypt --encrypt --type luks2 --cipher aes-xts-plain64
   --key-size 512 --pbkdf pbkdf2 --reduce-device-size 16M` on
   `/dev/nvme0n1p2`, the passphrase into keyslot 0. An interrupted run is
   resumed from the SD system with `cryptsetup reencrypt --resume-only`, as
   today.
3. Open it as `rootfs`, then `e2fsck -fy` and `resize2fs` to fill it.
4. Mount the NVMe's root and boot partitions and write, in that root:
   `/etc/crypttab` (`rootfs UUID=<luks> none luks`), `/etc/fstab`
   (`/dev/mapper/rootfs /`), `/etc/dracut.conf.d/90-luks.conf` (modules
   `crypt dm rootfs-block systemd-cryptsetup`, as
   `ops/ci/test-rpi-dracut-tang-linux.sh` writes them), and the command line
   `root=/dev/mapper/rootfs rd.luks.name=<UUID>=rootfs`, the UUID read back
   with `cryptsetup luksUUID`.
5. Rebuild the initramfs in a chroot of the NVMe root (dracut for each
   installed kernel) and check with `lsinitrd` that it holds
   systemd-cryptsetup and cryptsetup.
6. Write the initramfs and the command line to both `current/` and `new/`.
   The NVMe has never booted encrypted, so there is no known-good copy to
   keep, and a plain boot boots `current/`, which must open the root.
7. Set the boot order to `0xf416` (NVMe first), last, once the NVMe holds an
   encrypted root that its boot files open.

The first boot from the NVMe asks for the passphrase at the console, or, once
step 04 has run, unlocks by FIDO2 or Tang. Later boots without a person use
Tang.

**Step 04 on 26.04, `dracut/04-enroll-fido2.sh`.** `systemd-cryptenroll
--fido2-device=auto` on the root (a touch), `fido2-device=auto` added to the
crypttab line, dracut's `fido2` module added, the initramfs rebuilt into `new/`,
and `sudo piboot-try --reboot`. The passphrase stays in keyslot 0. Every keyslot
must be PBKDF2 (`crates/goatbuilder/src/small_computer.rs:30`); the KDF of the
keyslot `systemd-cryptenroll` writes for a FIDO2 token is unmeasured, and is
measured on the bench Pi before this step is built.

**Not in the 26.04 set:** step 03b. The encryption runs over ordinary SSH from
the SD system, so nothing needs SSH in the initramfs. An SSH unlock at boot on
26.04 is not built and not designed here; Tang is the unlock without a person.

## What goatbuilder and doctor change

| Part | Change |
|---|---|
| `crates/goatbuilder/src/image.rs` | `--ubuntu 26.04` selects the 26.04 step list above. Until it is built, GB-536 refuses 26.04 for `rpi5`, as now |
| `ops/goatbuilder/families/small-computer.yaml` | `rpi5`'s `"26.04": not built` becomes `built` with the steps |
| `ops/scripts/small-computer-endstate.py` | reads the initramfs with `lsinitrd` when it is dracut's (it calls `lsinitramfs`, `:221`); reads it, and the command line, from the copy the next boot loads, by `boot-files.sh`'s rule (the next command line is read from `/boot/firmware/cmdline.txt`, `:398`); `CMDLINE_KEYS` (`:267`) gains `rd.luks.name` |
| `crates/goatbuilder/src/small_computer.rs` | the unlock row counts a `systemd-fido2` token with `fido2-device=` on the crypttab line as a way in; on 26.04 a `keyscript=` on the root's line is a fault, since systemd-cryptsetup ignores it |

## The route not taken: encrypting in place from dracut's shell

The other route keeps the 24.04 order. Step 03 writes `rd.luks.name` with a
UUID it chooses, and `encrypt-rootfs.sh` passes the same UUID to
`cryptsetup reencrypt --encrypt --uuid` (measured: cryptsetup 2.8.4 on Ubuntu
26.04, a loop device, 8 Dec 2026: the header's UUID read back with `luksUUID`
equals the one passed). It is not the design because the encryption then runs
in dracut's emergency shell, which is reachable only at the console: 26.04
packages no SSH server for a dracut initramfs, so a headless build would need a
dropbear dracut module written and kept in this repository. This route is the
one for adopting a 26.04 Pi with no SD card (the README's "Adopt an
already-installed Pi headlessly", 24.04 only today), which this document does
not design.

## Order of work

Each item is its own draft pull request; none needs the bench Pi.

1. This document.
2. The collector and doctor read a dracut Pi: `lsinitrd`, piboot-try's copies,
   `rd.luks.name`, the `systemd-fido2` token, each with a fixture.
3. `dracut/03-encrypt-from-sd.sh`, with a CI test: a loop device stands in for
   the NVMe root, a 26.04 root tree in a container is encrypted and its boot
   files written, and the test reads back the UUID on the command line and in
   crypttab and the modules in the initramfs.
4. `goatbuilder image rpi5 --ubuntu 26.04`: the step list, GB-536 lifted for
   26.04, the family entry.
5. `05-enable-fips.sh` on 26.04.
6. `dracut/04-enroll-fido2.sh`, after the bench measures the FIDO2 keyslot's KDF.

The bench run on 26.04 is a row of issue #2849 and follows item 4.
