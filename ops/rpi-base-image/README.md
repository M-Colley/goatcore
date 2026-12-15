# Raspberry Pi 5 Base Image Builder

Builds an encrypted, NVMe-bootable, FIPS-mode-hardened Ubuntu Server 24.04 golden image for Raspberry Pi 5. This is a generic base platform reused across deployments — application-specific provisioning (binaries, VPN clients, service units) is layered on later via Ansible / per-app playbooks.

## What the Base Image Includes

- Ubuntu Server 24.04 LTS (ARM64)
- LUKS2 full-disk encryption with FIPS-approved primitives (AES-256-XTS, PBKDF2, SHA-256 — no argon2id)
- **YubiKey HMAC tap-to-boot** unlock (script `04-enroll-yubikey.sh`). Touch YubiKey at boot → Pi unlocks. Original passphrase remains in LUKS slot 0 as recovery.
- NVMe boot support (SD → NVMe clone)
- SSH hardened (key-only, no root login, FIPS-restricted ciphers)
- OpenSSL FIPS Provider 3.1.2 (CMVP certificate 4985), built from OpenSSL's release (held to the sha256 in `05-enable-fips.sh`) and enforced: the system's OpenSSL loads only it and the base provider, with `fips=yes` the default property; `goat-fips-check` proves it at runtime
- Cloud-init disabled after first boot (prevents re-run on clones, prevents netplan regeneration)
- Skip `04-enroll-yubikey.sh` if you'd rather just type the LUKS passphrase at every boot — the rest of the build still works.

## What the Base Image Does NOT Include

- Application binaries
- Application configs
- VPN clients (NetBird, WireGuard, Tailscale, etc.)
- Static IP / WiFi configuration
- Systemd services for applications

These are layered on per-deployment by application-specific Ansible playbooks.

---

## How this image uses a validated module

> **Compliance scope:** the system's OpenSSL runs on the **OpenSSL FIPS
> Provider 3.1.2, CMVP certificate 4985**, enforced: the default provider
> is not loaded and `fips=yes` is the default property, so a program on
> the system's libcrypto gets approved algorithms from the module or none.
> The certificate is recorded in `/etc/goat/fips-module`, and
> `sudo goat-fips-check` proves the module, the enforcement and a TLS
> handshake through it. CMVP 4985's tested environments are x86-64 and
> Apple M1 platforms; on a Pi the unmodified module runs on a platform
> the certificate does not list. Outside the module: the kernel's crypto
> (LUKS), dropbear in the initramfs, OpenSSH's own ed25519 code, and any
> program that carries its own crypto (Python's built-in hashes, Go
> binaries) rather than calling the system's libcrypto.
>
> **One caveat — kernel layer:** Ubuntu's `linux-raspi` kernel ships
> without `CONFIG_CRYPTO_FIPS=y`, so `fips=1` on the cmdline is silently
> ignored and `/proc/sys/crypto/fips_enabled` doesn't exist. The kernel
> crypto API still uses FIPS-approved algorithms (AES, SHA-2, HMAC) for
> the operations we care about (LUKS, IPsec) — there's just no boot-time
> POST self-test. The userspace FIPS provider in OpenSSL DOES run its
> POSTs and is fully active. If the kernel layer matters for your
> compliance posture, you'd need to either (a) rebuild the raspi kernel
> with `CONFIG_CRYPTO_FIPS=y`, or (b) switch to Ubuntu Pro on a Pi-
> compatible kernel that has FIPS module certification.

### The five layers

```mermaid
graph TB
    subgraph L0["Layer 0 — Hardware"]
        HW[Pi 5 · BCM2712 · ARM Cortex-A76 · NVMe]
    end

    subgraph L1["Layer 1 — Kernel · fips=1 (cosmetic on raspi)"]
        K[Linux 6.8.0-raspi · CONFIG_CRYPTO_FIPS NOT set]
        KC[Kernel Crypto API · still uses FIPS-approved algos for LUKS/IPsec · no boot-time POST]
    end

    subgraph L2["Layer 2 — OpenSSL 3 FIPS provider"]
        FIPS[fips.so · OpenSSL FIPS Provider 3.1.2 · CMVP 4985 · built by its security policy]
        CNF[fipsmodule.cnf · integrity HMAC · self-tests run at each load]
        OSSL[openssl.cnf · fips + base providers only · default_properties = fips=yes]
    end

    subgraph L3["Layer 3 — Disk encryption · LUKS2"]
        LUKS[Header · AES-256-XTS · PBKDF2 · SHA-256 · 600k iter]
        CIPHERTEXT[/dev/nvme0n1p2 ciphertext/]
    end

    subgraph L4["Layer 4 — SSH · FIPS-restricted suite"]
        SSHD[sshd_config.d/10-fips.conf]
        ALGS[Ciphers AES-GCM/CTR · MACs HMAC-SHA-2 · KEX ECDH-NIST]
    end

    subgraph L5["Layer 5 — dropbear policy"]
        DROPBEAR[dropbear-initramfs · default KEPT · purge with FIPS_PURGE_DROPBEAR=1]
    end

    subgraph L6["Layer 6 — Boot unlock"]
        UNLOCK[USB key auto-unlock OR YubiKey HMAC-CR tap-to-boot OR passphrase]
    end

    HW --> K
    K --> KC
    KC --> FIPS
    FIPS --> CNF
    CNF --> OSSL
    OSSL --> SSHD
    KC --> LUKS
    LUKS --> CIPHERTEXT
    SSHD --> ALGS
    UNLOCK --> LUKS
```

### Layer → mechanism → file mapping

| # | Layer | What's enabled | File / location |
|---|---|---|---|
| 1 | Kernel | `fips=1` boot param activates FIPS-mode crypto API + POST self-tests | `/boot/firmware/cmdline.txt` |
| 2a | OpenSSL provider | FIPS module binary (`fips.so`) | `/usr/lib/aarch64-linux-gnu/ossl-modules/fips.so` |
| 2b | OpenSSL self-tests | The module's integrity HMAC, written by the release's `make install_fips`; the provider runs its self-tests each time it loads | `/usr/lib/ssl/fipsmodule.cnf` |
| 2c | OpenSSL enforcement | `fips` and `base` providers loaded, the default provider not loaded, `default_properties = fips=yes`: a program that asks for no provider gets the module's approved algorithms or fails (`openssl dgst -md5` is refused) | `/usr/lib/ssl/openssl.cnf` |
| 2d | Record and runtime proof | The module, its version and CMVP certificate (4985); `goat-fips-check` reads it and proves the module is loaded, enforced and serves a TLS 1.3 handshake | `/etc/goat/fips-module`, `/usr/local/sbin/goat-fips-check` |
| 3 | Disk encryption | AES-256-XTS · PBKDF2 (NOT argon2id) · SHA-256 | LUKS2 header on `/dev/nvme0n1p2` |
| 4 | SSH | Ciphers / MACs / KEX / HostKeyAlgs / PubkeyAcceptedAlgs all restricted | `/etc/ssh/sshd_config.d/10-fips.conf` |
| 5 | dropbear-initramfs | Default: kept (uses FIPS-approved algos but bundles libtomcrypt instead of validated OpenSSL FIPS provider). For strict mode: `FIPS_PURGE_DROPBEAR=1 bash 05-enable-fips.sh` | `/etc/dropbear/initramfs/` |

### Why these specific algorithms

Every primitive baked into this image is on **NIST SP 800-140C** (the modern FIPS-approved list as of FIPS 140-3):

| Algorithm | Used for | Why approved |
|---|---|---|
| AES-256-XTS | LUKS rootfs encryption | FIPS 197 + SP 800-38E |
| AES-GCM / AES-CTR | SSH bulk cipher | FIPS 197 + SP 800-38D |
| SHA-2 (256/384/512) | LUKS hash, SSH MAC, signatures | FIPS 180-4 |
| HMAC-SHA-2 | SSH message integrity, FIPS module integrity | FIPS 198-1 |
| PBKDF2 | LUKS key derivation | SP 800-132 |
| ECDH-NIST P-256/384/521 | SSH key exchange | SP 800-56A |
| ECDSA-NIST P-256/384/521 | SSH host key, signatures | FIPS 186-5 |
| RSA-SHA2-256/512 | SSH host key, signatures | FIPS 186-5 |

Notably **excluded** (and would break if used): MD5, SHA-1 (signatures), 3DES, RC4, argon2id, bcrypt, yescrypt, ssh-rsa with SHA-1, DSA.

### Verifying FIPS mode is on

After `05-enable-fips.sh` finishes and you reboot:

```bash
# 1. OpenSSL runs on the FIPS module, enforced (THIS IS THE ONE THAT MATTERS)
sudo goat-fips-check                                     # → every line PASS, then
                                                         #   goat FIPS: OpenSSL FIPS Provider 3.1.2 enforced, CMVP certificate 4985

# 2. SSH is restricted to FIPS-approved suites
sshd -T | grep -E '^(ciphers|macs|kexalgorithms) '

# 3. LUKS slot uses pbkdf2 (not argon2id)
sudo cryptsetup luksDump /dev/nvme0n1p2 | grep -E 'Cipher|PBKDF|Hash'

# 4. Kernel-layer (will fail on linux-raspi — see caveat above)
cat /proc/sys/crypto/fips_enabled 2>/dev/null || echo "kernel FIPS not compiled (expected on raspi kernel)"
```

If checks 1, 2, and 3 come back with FIPS-approved values, the userspace chain is intact. Check 4 will say "kernel FIPS not compiled" — that's expected on the stock Ubuntu raspi kernel and is documented in the caveat above.

---

## Prerequisites

**On your workstation** (`00-prerequisites.sh` checks for these and offers to install them):

| macOS | Debian / Ubuntu | Fedora | Arch |
|---|---|---|---|
| `brew install nmap pv xz` | `sudo apt-get install -y nmap pv xz-utils curl` | `sudo dnf install -y nmap pv xz curl` | `sudo pacman -S --needed nmap pv xz curl` |

On Linux, `01-flash.sh` also uses `lsblk`, `findmnt` and `mount` (util-linux,
always present) and `partprobe` (package `parted`; it falls back to `blockdev`).

**Hardware per Pi:**

- Raspberry Pi 5 (8GB recommended)
- NVMe SSD + M.2 HAT
- USB-C power supply — **27W official PSU minimum**, 45W (e.g. CanaKit) gives more headroom
- **YubiKey 5 series** (optional — for tap-to-boot. Slot 2 will be programmed; slot 1 is untouched)
- USB keyboard + HDMI display (required during the encryption step — initramfs networking only does Ethernet)

---

## Build Steps

### 1. Check prerequisites and download Ubuntu image

```bash
./00-prerequisites.sh
```

On macOS it installs missing tools with Homebrew. On Linux it names the
missing tools and the `apt-get` / `dnf` / `pacman` command that installs them,
and runs that command only if you answer `y`.

### 2. Edit cloud-init configs

```bash
vim cloud-init-configs/network-config     # set WiFi SSID + password (optional)
```

The SSH keys the image lets in, as the `goatnet` user, come from a **key list**:
a file of OpenSSH public key lines, one key a line (`<type> <base64> <comment>`,
as `ssh-keygen` writes a `.pub` file), with blank lines and `#` comments
allowed. Keep it in your deployment's overlay, for example
`~/zagros-overlay/authorized_keys`, and name it for the flash:

```bash
AUTHORIZED_KEYS_FILE=~/zagros-overlay/authorized_keys ./01-flash.sh /dev/sdX <image>
```

`01-flash.sh` then writes every key of the list on the card's `user-data`, in
place of the `REPLACE_WITH_YOUR_PUBLIC_KEY` line, and leaves this checkout's
`user-data` as it is. A line that is not exactly one key (options before the
key, an unknown type, a key that does not decode, a comment with a quote, `#`,
`$` or other character outside letters, digits, spaces and `. _ - @ + = : , / ( )`)
stops the run, naming the file and line. Without `AUTHORIZED_KEYS_FILE`, a run
by hand works as before: `00-prerequisites.sh` offers to put your
`~/.ssh/id_ed25519.pub` in this checkout's `user-data`, and `01-flash.sh`
refuses a `user-data` that still has the placeholder.

**Note:** Don't add MAC address matching in `network-config` — it ties the image to a specific Pi.

### 3. Flash SD card

| | macOS | Linux |
|---|---|---|
| Find the SD card | `diskutil list` → `/dev/diskN` | `lsblk -d -o NAME,SIZE,RM,TRAN,MODEL` → `/dev/sdX` (USB reader) or `/dev/mmcblkN` (built-in reader) |
| Check the target, write nothing | `./01-flash.sh --dry-run /dev/diskN <image>` | `./01-flash.sh --dry-run /dev/sdX <image>` |
| Flash | `./01-flash.sh /dev/diskN ~/Downloads/ubuntu-*-preinstalled-server-arm64+raspi.img.xz` | `./01-flash.sh /dev/sdX ~/Downloads/ubuntu-*-preinstalled-server-arm64+raspi.img.xz` |

Pass the whole disk, not a partition (`/dev/sdX`, not `/dev/sdX1`).
`01-flash.sh` refuses before writing when the target is not removable, USB or
an SD card, or holds the running system's `/`. On Linux it also refuses a disk
with any mounted partition, so unmount a desktop automount first:
`udisksctl unmount -b /dev/sdX1` (or `sudo umount /dev/sdX1`). For a fixed disk
that really is the target, such as an NVMe in a second slot (`/dev/nvmeXnY`),
add `--allow-non-removable`; the `/` check still applies.

Before it writes, `01-flash.sh` asks you to press Enter at the terminal. With no
terminal it erases only the disk it is told to: goatbuilder's `--yes` names that
disk (`FLASH_ERASE_CONFIRMED`); otherwise it refuses before writing.

On Linux the script writes with `dd bs=4M conv=fsync status=progress iflag=fullblock`,
re-reads the partition table, mounts the boot partition (`/dev/sdX1`, or
`/dev/mmcblkNp1` / `/dev/nvmeXnYp1`) at a temporary directory, copies, and
unmounts. On macOS it uses `diskutil`, writes `/dev/rdiskN`, and finds the boot partition at
`/Volumes/system-boot`; it turns Spotlight off on it at once (`mdutil -i off`), copies
without `._` files, and unmounts it before the read-back. The write, the copy, the
read-back and the unmount run as one root process, so sudo asks once per card.
On macOS the card is unmounted at the end, not ejected: `/dev/diskN` stays, so
`goatbuilder image rpi5 --step verify-image --device /dev/diskN` reads it again
without it being put back, and the card can be removed.

These land on the boot partition: `user-data`, `network-config` (if present),
`02-clone-to-nvme.sh`, `03-prepare-encryption.sh`,
`03b-headless-dropbear-unlock.sh`, `04-enroll-yubikey.sh`, `05-enable-fips.sh`,
`encrypt-rootfs.sh` and `encrypt-rootfs-unlock.sh` at the top level, and the
whole `helper-scripts/` directory. A file missing from the checkout stops the run.

Then read the card back before it goes into the Pi:

```bash
./01b-verify-image.sh /dev/sdX ~/Downloads/ubuntu-*-preinstalled-server-arm64+raspi.img.xz
```

It writes nothing. It proves that the card's partition table and root partition
are the image's, byte for byte, and that every file above is on the boot
partition and is this checkout's, byte for byte, with a real key in `user-data`.
With `AUTHORIZED_KEYS_FILE` set, `user-data` is held to this checkout's with the
list in place of the placeholder, and its `ssh_authorized_keys` to exactly the
listed keys: a listed key missing or a key not on the list fails, named by its
type and comment (or fingerprint), never printed whole.
It asks sudo once for the reads when you cannot read the disk yourself. On macOS
it reads `/dev/rdiskN` in 4 MiB blocks, and sets aside what a Mac writes on a FAT
volume it mounts (`.Spotlight-V100`, `.fseventsd`, `.Trashes`, `.TemporaryItems`,
`.metadata_never_index`, `.DS_Store`, `._` files); any
other extra file fails. Exit 0: put
it in the Pi; 1: a check failed (it says which); 2: it could not run.

### 4. Boot from SD and clone to NVMe

Insert SD card + NVMe in HAT. Power on. SSH in:

```bash
sudo nmap -sn 192.168.0.0/24
ssh -i ~/.ssh/id_ed25519 goatnet@<PI_IP>
sudo bash /boot/firmware/02-clone-to-nvme.sh
```

Shutdown, remove SD card, power on from NVMe.

### 5. Encrypt root filesystem

> **Important:** initramfs only knows how to use Ethernet, not WiFi.
> The encryption step needs the HDMI console + USB keyboard.

```bash
ssh goatnet@<PI_IP>
sudo bash /boot/firmware/03-prepare-encryption.sh
sudo reboot
```

Pi drops to busybox. **At the HDMI console:**

```sh
mkdir -p /mnt/boot && mount -t vfat /dev/nvme0n1p1 /mnt/boot
sh /mnt/boot/encrypt-rootfs.sh
```

The script detects there's no USB keyfile and switches to **passphrase mode** automatically. It'll prompt twice for a passphrase — pick a strong one (you'll keep it as the recovery slot even after enrolling a YubiKey).

The time scales with the partition's size: about 5 h for a 1.8 TB NVMe at PCIe Gen 3 (see *Time* below). Do not power off. While the script runs it resumes an interrupted reencryption itself (its verification loop catches the case where a portion of the disk would silently stay plaintext). The script runs in your SSH session: if that session drops, the script stops with it, and you resume the reencryption as *The reencrypt is resumable* below says.

After auto-reboot, the initramfs asks for the passphrase, because `03-prepare-encryption.sh` wrote the root's line to `/etc/crypttab` (`rootfs /dev/nvme0n1p2 none luks,discard,initramfs`). Type it at the console, or answer it over the dropbear SSH session of step 03b:

```sh
cryptroot-unlock
# enter the passphrase you set
```

Pi continues into Ubuntu. `cryptroot-unlock` can print `Timeout reached while waiting for PID` and exit 1 even when the unlock worked: the boot continuing, and the SSH session closing as the initramfs ends, is the success.
A `cryptsetup luksOpen` typed into the busybox shell over SSH does not continue the boot: the boot is waiting in the console's shell, not in the SSH session.

### 6. Enroll YubiKey for tap-to-boot (optional — skip if passphrase-only)

```bash
# YubiKey plugged into the Pi
ssh goatnet@<PI_IP>
sudo bash /boot/firmware/04-enroll-yubikey.sh
```

The script:
1. Programs YubiKey slot 2 with HMAC-SHA1 + button-trigger
2. Generates an HMAC response from a fixed challenge — **touch the YubiKey when it blinks**
3. Adds the response as a LUKS slot using `--pbkdf pbkdf2` (FIPS-friendly)
4. Installs `/lib/cryptsetup/scripts/yubikey_unlock` keyscript + initramfs hook (copies `ykchalresp` + libs into the initrd)
5. Updates `/etc/crypttab` and rebuilds initramfs

At every subsequent boot: YubiKey blinks → touch it → Pi unlocks. The passphrase set in step 5 remains as recovery in LUKS slot 0.

> **Why not FIDO2?** `systemd-cryptenroll --fido2-device=auto` enrolls fine but Ubuntu 24.04's `cryptsetup-initramfs` doesn't speak the `fido2-device=auto` crypttab option, so the unlock silently skips at boot. HMAC challenge-response is the YubiKey path that actually works in this initramfs.

### 7. Enable FIPS mode (free, self-imposed hardening)

```bash
sudo bash /boot/firmware/05-enable-fips.sh
sudo reboot
```

Sets kernel `fips=1`, builds + activates the OpenSSL 3 FIPS provider from
apt source, restricts SSH to FIPS-approved Ciphers/MACs/KEX/HostKeyAlgorithms.
The OpenSSL build runs on the Pi and takes ~20–25 minutes.

LUKS2 is already formatted with AES-256-XTS + PBKDF2 by `encrypt-rootfs.sh`
and any keys added by 04 / 04b are added with `--pbkdf pbkdf2` (argon2id is
not FIPS-approved).

> **DRAM-less NVMe caveat:** the OpenSSL build uses `make -j2` (NOT `-j$(nproc)`)
> intentionally. On Pi 5 + DRAM-less NVMe drives (WD SN770M and similar that use
> Host Memory Buffer instead of on-drive DRAM), full parallelism saturates the
> NVMe write queue and triggers controller resets, which cascade into ext4
> errors and can brick the rootfs mid-build. `make -j2` is gentle enough to
> stay safe. We also bake `nvme_core.io_timeout=255` into cmdline.txt (via
> `02-clone-to-nvme.sh`) so transient NVMe stalls during heavy load don't
> trigger the kernel's reset cascade.

> **dropbear policy:** default is to KEEP `dropbear-initramfs` (its algos are
> FIPS-approved but it bundles libtomcrypt rather than the validated OpenSSL
> FIPS provider — you keep remote-unlock convenience, lose strict-validation
> posture). For strict mode: `sudo FIPS_PURGE_DROPBEAR=1 bash 05-enable-fips.sh`

After reboot, verify:

```bash
openssl list -providers                                # → fips ... status: active
sshd -T | grep -E '^(ciphers|macs|kexalgorithms) '
sudo cryptsetup luksDump /dev/nvme0n1p2 | grep -E 'Cipher|PBKDF|Hash'
# All slots should show pbkdf2, no argon2id
```

The `cat /proc/sys/crypto/fips_enabled` check **will fail on Pi raspi kernels**
(no `CONFIG_CRYPTO_FIPS=y`) — see the kernel-layer caveat in the FIPS section.

**Important:** this produces a system that *uses* FIPS-approved algorithms.
It is **not** NIST CMVP-validated — no certificate number exists for this
build. For a validated image you need Ubuntu Pro (`pro enable fips-updates`).

---

## A spare Pi 5: one NVMe per board (`spare/flash-spare.sh`)

`spare/flash-spare.sh` writes one spare Raspberry Pi 5 NVMe that any small-computer
role can take over later. Each run makes one board, with nothing shared between boards
through an image file:

| Part | What the board gets |
|---|---|
| Disk | p1: the Ubuntu 24.04.5 raspi image's boot partition, mounted at `/boot/firmware` by its own PARTUUID (an SD card left in also carries the `system-boot` label). p2: LUKS2 (PBKDF2-SHA256, AES-XTS) holding the image's root, with a passphrase made for this board |
| Unlock | cryptsetup and dropbear in the initramfs, on port 22; `ssh root@<pi>` then `cryptroot-unlock`. `/etc/crypttab` names the root (`rootfs /dev/nvme0n1p2 none luks,discard,initramfs`) |
| Login | the `--user` login with the `--keys` keys, no password login; DHCP on Ethernet, an optional Wi-Fi link |
| Agents | Tailscale installed (logged in at first boot when a tagged auth key is given), NetBird installed and not joined |
| Identity | hostname `rpi5-spare-<last 6 of the MAC>`; its own SSH and dropbear host keys |
| Boot order | EEPROM `BOOT_ORDER=0xf416` (NVMe first), set on the board in the SSH-target run |

The build runs on the board's chip: on the Pi itself over SSH (Ubuntu from an SD
card, the NVMe as `--remote-device`), or on an arm64 Linux machine with the NVMe
attached (`/dev/<disk>` and `--mac`). Before it writes the record it unpacks the
boot partition's `initrd.img` and checks it holds the crypttab root line, dropbear,
the keys, the `macb` Ethernet driver and this board's dropbear host key.

```bash
spare/flash-spare.sh --user <login> --keys keys.pub --netbird-version <version> \
  --op-vault <vault> goatnet@<pi on SD>
```

The SD card for the SSH-target run is a card `01-flash.sh` makes (steps 1 to 3
above): flash-spare.sh uses only its Ubuntu and its `goatnet` SSH login, not the
step scripts on its boot partition. Those scripts are the ones of the checkout that
made the card; `01b-verify-image.sh` run from the current checkout names any that
differ, and a card used for steps 4 and 5 is re-made with `01-flash.sh` when one does.

After the disk is written the run sets the EEPROM boot order. When
`rpi-eeprom-update` stages it on the SD card (`pieeprom.upd`), the run says so:
reboot the Pi once with the SD card in, and the bootloader writes it and boots the
NVMe. A run on an attached disk cannot reach the board's EEPROM; set
`BOOT_ORDER=0xf416` there as step 4 does.

The record goes to 1Password with `--op-vault` (item `rpi5-spare-<mac6>`: `mac`,
`state`, `hostname`, `luks_passphrase`, the SSH and dropbear host key fingerprints,
`luks_uuid`, the board's `serial` and `nvme_model` (read on the Pi; `UNKNOWN` from an
attached disk), `boot_order_set`, `flashed`), and always to `--out` as a 0600 file. The file
is written first, with the passphrase; `op` reads the passphrase from a 0600 template, never
its command line, and only after `op` succeeds is the passphrase taken out of the file. If
`op` fails, the file keeps it and the script exits 3. The last line printed is the label text,
`<MAC>  spare  <date>`.

Status: built; measured in qemu-system-aarch64 on an arm64 host (a generic kernel, the board's own
crypttab, dropbear unlock and login), not measured on a Pi 5. The boot-order step is built, not measured.

---

## Adopt an already-installed Pi headlessly (no SD, no clone)

The build steps above start from a blank SD card. This path is the other way in:
a Pi 5 that is **already running Ubuntu on its NVMe** and reachable **only over
SSH** — no SD slot free, no HDMI, no keyboard — gets full-disk LUKS encryption in
place, driven entirely over the network. The encryption engine is the same
`helper-scripts/encrypt-rootfs.sh` (passphrase mode); what makes it headless is a
`dropbear`-in-initramfs unlock path baked in **before** the reboot that first
drops the box into the initramfs.

> **Status (2026-09-11):** this path is being validated on a real node
> (an obs machine with a 1.8 TB Pi NVMe) — the reencrypt is running as of this writing.
> Steps 1–3 and the fail-closed verify are proven on that box; the full
> end-to-end cycle is **not yet certified**. Treat it as a procedure to confirm
> on your own hardware, not a stamped path.

### Why the extra layer

`03-prepare-encryption.sh` rewrites `cmdline.txt` to
`cryptdevice=/dev/nvme0n1p2:rootfs`. From that point every boot halts in the
initramfs waiting for the LUKS key. On a box with a console that is a prompt you
type at; on a **headless** node it is a brick — nothing brings the NIC up and
nothing is listening. `03b-headless-dropbear-unlock.sh` installs
`dropbear-initramfs`, seeds your operator key, and gives the initramfs a static
IP and the onboard NIC driver so you can SSH into it and run the encryption from
your workstation.

### Run order

```bash
ssh goatnet@<PI_IP>

# 1. The preparation: cryptsetup + fstab -> /dev/mapper/rootfs + cmdline cryptdevice=
sudo bash /boot/firmware/03-prepare-encryption.sh

# 2. Bake the headless unlock layer (dropbear + static initramfs IP + NIC driver)
sudo CIP=<PI_IP> GW=<GATEWAY> MASK=255.255.255.0 \
     NIC=eth0 \
     PUBKEY="$(cat ~/.ssh/id_ed25519.pub)" \
     bash /boot/firmware/03b-headless-dropbear-unlock.sh
```

`03b` finishes with a **fail-closed verify**: before it declares success it runs
`lsinitramfs` against the initramfs the bootloader actually loads
(`/boot/firmware/initrd.img`, per `initramfs initrd.img followkernel` in
`config.txt`) and confirms it contains `dropbear`, your `authorized_keys`, the
NIC driver module (`macb` on the Pi 5 onboard NIC), and `cryptsetup`. If any
piece is missing it **refuses and exits non-zero** — because `03` has already
set `cryptdevice=`, a reboot with a broken dropbear strands the box in an
unreachable initramfs. Do not reboot until `03b` prints "Safe to reboot".

```bash
# 3. Reboot into the initramfs, then unlock the encryption from your workstation
sudo reboot
# ... wait for the box to drop to the initramfs ...
ssh root@<PI_IP>
mount -t vfat /dev/nvme0n1p1 /mnt/boot
sh /mnt/boot/helper-scripts/encrypt-rootfs.sh      # passphrase mode
```

### The reencrypt is resumable

`cryptsetup reencrypt` writes its progress into the LUKS header, so a stopped
reencrypt loses nothing. `encrypt-rootfs.sh` runs in your SSH session and loops
on `--resume-only` until the `online-reencrypt` flag clears; when the session
drops, the script and its loop stop with it, and the flag stays set. Only a
**power-off** mid-reencrypt is dangerous.

Resume it so that a second dropped session cannot stop it. The initramfs shell
is busybox, which has no `setsid` or `nohup`: ignore the hangup signal instead,
and pass the passphrase on standard input with no trailing newline. A command
started in the background with `&` gets its standard input from `/dev/null`, so
keep the pipe on file descriptor 3:

```bash
# on your workstation; check the passphrase first (read-only, rc 0)
printf '%s' "$PASSPHRASE" | ssh root@<PI_IP> 'cryptsetup open --test-passphrase --key-file=- /dev/nvme0n1p2'
# then resume, detached from the session; progress goes to /run/reencrypt.log
printf '%s' "$PASSPHRASE" | ssh root@<PI_IP> "exec 3<&0; trap '' HUP; cryptsetup reencrypt --resume-only --batch-mode --progress-frequency 60 --key-file=- /dev/nvme0n1p2 <&3 >/run/reencrypt.log 2>&1 &"
# read progress from a new session
ssh root@<PI_IP> 'tail -2 /run/reencrypt.log'
```

### Time: it scales with partition size

`cryptsetup reencrypt` XTS-encrypts the **entire** partition. Measured on the
1.8 TB NVMe above at PCIe **Gen 3**: 1139 GiB in 184 minutes, **105.6 MiB/s** on
average; at that rate the partition takes about **5 h**. The first minute runs
faster (the drive's write cache takes it), so budget by the average, not by the
opening rate.

### Gen-3 lever

The Pi 5 defaults its NVMe slot to PCIe **Gen 2** (5.0 GT/s). Adding

```
dtparam=pciex1_gen=3
```

to `/boot/firmware/config.txt` and rebooting brings the link to **Gen 3** (8.0
GT/s). The 105.6 MiB/s above was measured at Gen 3.

> **Caveat — not guaranteed stable.** Gen 3 is not reliable on every
> Pi-5 / NVMe / HAT combination. The cmdline already carries NVMe stability
> params (`nvme_core.default_ps_max_latency_us=0 pcie_aspm=off
> nvme_core.io_timeout=255`) from `02-clone-to-nvme.sh`, but watch `dmesg` for
> NVMe errors/resets after enabling Gen 3. If you see repeated resets, drop back
> to Gen 2 (remove the line and reboot).

---

## goatbuilder runs these steps: `goatbuilder image rpi5`

`goatbuilder image rpi5` runs the numbered steps above one at a time, and proves
each one's result before the next one runs. It runs this directory's scripts and
does not replace them; where a step needs a person (the card, the console during
encryption, the YubiKey) it prints that step's directions from this README and
then reads the result. The machine's proofs are what
`goatbuilder doctor --target <type> --site <site> --live` reads on a small
computer: the same collector (`ops/scripts/small-computer-endstate.py`, run as
root, read-only) and the same rows.

**It needs a key list.** `goatbuilder image rpi5` refuses its `prerequisites`,
`flash`, `verify-image` and `boot` steps with **GB-515** when it has no list of
the SSH public keys the image lets in. Name the list once for your shell:

```bash
export GOATBUILDER_AUTHORIZED_KEYS=~/zagros-overlay/authorized_keys
```

The file holds OpenSSH public key lines, one key a line. Or give it on the
command line with `--authorized-key FILE`, repeated to merge several files
(the flags win over the variable; a key in two files is written once). The
workstation's own `~/.ssh/id_ed25519.pub` is not added: put it in the list if
it is to log in. goatbuilder checks every line (GB-516 names the file and line
of one that is not exactly one key), writes the merged list to a private
temporary file and hands it to `00-prerequisites.sh`, `01-flash.sh` and
`01b-verify-image.sh` as `AUTHORIZED_KEYS_FILE`; the file is removed when the
run ends. A read of every proof (no `--step`) and `--dry-run` need no list:
the proofs that need one say so.

| Step | Where | What runs | What proves it |
|---|---|---|---|
| `prerequisites` (00) | workstation | `00-prerequisites.sh`, with the key list | the golden image (`os.golden_image` of `rpi5` in `ops/goatbuilder/families/small-computer.yaml`) has its pinned SHA-256; the key list holds at least one key |
| `flash` (01) | workstation | `01-flash.sh`, with `--device` and the key list; `--yes` confirms erasing that device | `01b-verify-image.sh` holds, with the key list (01-flash.sh reads the card back itself, then leaves it attached, unmounted) |
| `verify-image` (01b) | workstation | nothing but the read: `01b-verify-image.sh`, with `--device` and the key list | `01b-verify-image.sh` holds: the card's `user-data` authorizes exactly the listed keys |
| `boot` | a person | put the card in, power on, find the address | SSH answers with the key, sudo works, first boot finished, and the keys row: the login user's `~/.ssh/authorized_keys` holds every listed key (a key beside the list is reported, not failed) |
| `clone` (02) | the Pi | `02-clone-to-nvme.sh` (its first pass applies the NVMe power fix and reboots: run the step again); then a person takes the SD card out | the root's disk is the NVMe, and the boot order is `0xf416`, which 02 sets once it has cloned. Whether the NVMe held an install before is not read: start from a blank one |
| `prepare-encryption` (03) | the Pi | `03-prepare-encryption.sh` | the next boot's `cmdline.txt` boots `root=/dev/mapper/...` with `cryptdevice=`; cryptsetup in the initramfs |
| `headless-unlock` (03b, with `--headless`) | a person | the `03b` command, printed with its values to fill | the initramfs runs dropbear |
| `encrypt` (03) | a person | `encrypt-rootfs.sh` at the console, or over SSH into the initramfs | the root and primitives rows: LUKS2 on NVMe, AES-XTS, PBKDF2 on every keyslot, no unfinished reencryption |
| `yubikey` (04, not with `--unlock passphrase`) | the Pi, and a person's touch | `04-enroll-yubikey.sh`; then a reboot | the unlock row, with the YubiKey's keyscript and tools in the initramfs and a second keyslot for the passphrase. Whether the YubiKey unlocked a boot is not read: the person sees it at the reboot |
| `tang` (04, with `--unlock tang`) | a person | the `04-bind-tang.sh` command, printed with its values to fill: the site's Tang server and its key thumbprint, read on the server (the binding never trusts a key on first sight); then a reboot on the network that reaches the server | the unlock row with a Clevis binding to Tang and clevis in the initramfs, and the primitives row: the binding's keyslot converted to PBKDF2. Whether Tang unlocked a boot is not read: the reboot shows it |
| `fips` (05) | the Pi | `05-enable-fips.sh`; then a reboot | the fips and ssh rows |
| `verify-box` (06) | goatbuilder reads | nothing | every row of the model's end state |

- `goatbuilder image rpi5 --dry-run` prints the table above for your choices.
- `goatbuilder image rpi5 --host <user@address> [--device <disk>]` reads every
  proof it can and names the next step. It changes nothing. Exit 0 once
  `verify-box` holds, 3 before.
- `--step <name>` first reads the step's own proof: if it holds already,
  nothing runs. Otherwise it checks that the step before it holds (GB-412 if
  not, naming it; a person's step too, before its directions are printed),
  checks that the Pi's copy of each script the step runs is this checkout's,
  runs the step, then reads its proof (GB-413 if it does not hold). A step that
  ends in a reboot says what to do, and `--step <name> --check` reads its proof
  after. So a step run again through goatbuilder runs nothing once it holds.
- `--host` and `--device` may not start with `-`, and hold no space or shell
  character.
- Each script is the same one you would run by hand.

What each part supports today: the steps download and are written for
**Ubuntu 24.04**. `doctor --target` accepts a Pi on 26.04, built some other way,
and its `os` row says the steps install 24.04 only. 26.04 through these steps is
not built, except its Tang step, `dracut/04-bind-tang.sh`, which `goatbuilder
image` does not run yet. The 26.04 steps are designed in
`docs/design/rpi-ubuntu-2604-steps.md`.

## Bench procedure: a Pi 5 from blank media to a verified machine

This is the hardware tier of gate row J12 (`docs/design/goatbuilder-v1-gate.md`).
Run it as written on the bench Pi and keep what step 12 says.

**Equipment:** a Raspberry Pi 5, an NVMe drive in an M.2 HAT, a blank SD card
(8 GB or larger), the 27 W power supply, wired Ethernet, an HDMI display and USB
keyboard, and a YubiKey 5 (for the YubiKey unlock). A Linux or macOS
workstation with `sudo`, `xz`, `mtools`, `ssh`, and goatbuilder built from this
checkout (`cd crates && cargo build --release -p goatbuilder`).

```bash
GB=crates/target/release/goatbuilder        # from the checkout's root
REC=~/pi-bench-$(date -u +%Y%m%dT%H%MZ); mkdir -p "$REC"
```

1. The plan, kept: `$GB -o json image rpi5 --dry-run > "$REC/00-plan.json"`
2. Prerequisites, with the key list named first
   (`export GOATBUILDER_AUTHORIZED_KEYS=<your overlay>/authorized_keys`):
   `$GB image rpi5 --step prerequisites`, then
   `$GB -o json image rpi5 --step prerequisites --check > "$REC/01-prerequisites.json"`
3. Find the card: `lsblk -d -o NAME,SIZE,RM,TRAN,MODEL` (Linux) or
   `diskutil list` (macOS). Below it is `/dev/sdX`.
4. Flash it: `$GB image rpi5 --step flash --device /dev/sdX` (01-flash.sh asks
   before it writes, then sudo asks once), then reads the card back in the same
   root process; a flash that held names boot as the next step. To keep a
   separate record of the card, read it again, which asks for root once more
   (the card stays attached, unmounted, after the flash):
   `$GB -o json image rpi5 --step verify-image --device /dev/sdX > "$REC/02-card.json"`
5. Boot: card in the Pi, NVMe in its HAT, Ethernet, power. After 3 to 5
   minutes find its address; below it is `<addr>`.
   `$GB -o json image rpi5 --step boot --check --host goatnet@<addr> > "$REC/03-boot.json"`
6. Clone: `$GB image rpi5 --step clone --host goatnet@<addr>`. Shut the Pi down
   (`ssh goatnet@<addr> sudo poweroff`), take the SD card out, power it on.
   `$GB -o json image rpi5 --step clone --check --host goatnet@<addr> > "$REC/04-clone.json"`
7. Prepare the encryption: `$GB image rpi5 --step prepare-encryption --host goatnet@<addr>`, then
   `$GB -o json image rpi5 --step prepare-encryption --check --host goatnet@<addr> > "$REC/05-prepare.json"`
8. Encrypt, at the console: `$GB image rpi5 --step encrypt` prints the
   directions (section 5 above). Note the start and end times. Back in Ubuntu:
   `$GB -o json image rpi5 --step encrypt --check --host goatnet@<addr> > "$REC/06-encrypt.json"`
9. YubiKey: plug it into the Pi, `$GB image rpi5 --step yubikey --host goatnet@<addr>`,
   touch it when it blinks; reboot and touch it again at boot.
   `$GB -o json image rpi5 --step yubikey --check --host goatnet@<addr> > "$REC/07-yubikey.json"`
10. FIPS mode: `$GB image rpi5 --step fips --host goatnet@<addr>` (about 25
    minutes on the Pi); reboot and unlock.
    `$GB -o json image rpi5 --step fips --check --host goatnet@<addr> > "$REC/08-fips.json"`
11. The box: `$GB -o json image rpi5 --host goatnet@<addr> > "$REC/09-status.json"`;
    it must exit 0. The workstation's rows read "not checked" now, since the card
    is in the Pi: steps 2 and 4's records are their proofs.
12. Keep `$REC` with the run's record: the checkout's commit
    (`git rev-parse HEAD`), `goatbuilder --version`, the Pi's board line
    (`ssh goatnet@<addr> cat /proc/device-tree/model`), the NVMe's size, and the
    encryption's start and end times. It holds no secret: the collector prints
    no salt, digest, key or address. Do not add the passphrase or a key to it.

A step that fails says which row and why. Correct it on the machine, or with the
script's own troubleshooting below, and run the same step again; nothing earlier
is repeated.

## After Base Image: Application Provisioning

Once the base image is running (encrypted, NVMe, FIPS-mode, SSH accessible), apply your application-specific Ansible playbook against the `operator` user — for example:

```bash
ansible-playbook -i inventory.yml --user operator <your-app>.yml
```

Each application repo lives separately and only adds its own binaries / configs / systemd units on top of this base.

---

## Scripts

| Script | Runs On | Purpose |
|--------|---------|---------|
| `00-prerequisites.sh` | Workstation (macOS or Linux) | Checks for or installs tools, downloads Ubuntu image; run by hand without a key list, injects your SSH key into user-data |
| `01-flash.sh` | Workstation (macOS or Linux) | Refuses unsafe targets, flashes image to SD card, copies all deployment scripts and `helper-scripts/` to boot partition; with `AUTHORIZED_KEYS_FILE`, writes the key list into the card's user-data |
| `01b-verify-image.sh` | Workstation (macOS or Linux) | Reads the flashed card back: the image's partition table and root partition, this checkout's boot files, a key in user-data (with `AUTHORIZED_KEYS_FILE`, exactly the listed keys). Writes nothing |
| `02-clone-to-nvme.sh` | Pi | Clones SD to NVMe, applies NVMe power-saving fix + IO timeout, sets boot order |
| `03-prepare-encryption.sh` | Pi | Configures fstab, cmdline.txt, and initramfs hooks for LUKS unlock |
| `03b-headless-dropbear-unlock.sh` | Pi | Adopt-in-place companion to `03`: bakes `dropbear-initramfs` + static initramfs IP + NIC driver so a headless SSH-only Pi can be encrypted over the network; fail-closed verify of the loaded initramfs before you reboot |
| `04-enroll-yubikey.sh` | Pi | Programs YubiKey slot 2 (HMAC), enrolls response into LUKS w/ pbkdf2, installs initramfs keyscript + hook |
| `04-bind-tang.sh` | Pi | Binds the root to a Tang server (`http://<host>[:<port>]`) with Clevis, trusted by its key thumbprint alone (a binding to that URL with another key is refused, by its keyslot); converts that keyslot to PBKDF2-SHA256 with 600000 iterations through a pipe; checks the binding opens the root; writes the root's crypttab line with no keyscript (`rootfs <part> none luks,initramfs`, so cryptroot prompts and Clevis answers; a keyscript line, the YubiKey's, is refused: they are alternatives); adds `ip=:::::eth0:dhcp` to the kernel command line unless it or `initramfs.conf` already configures the network (03b's static `IP=`); checks the loaded initramfs holds clevis, its Tang pin and curl. The running system's netplan takes eth0 over from the initramfs at hand-off. The passphrase stays as the recovery. Tested against a real LUKS2 device and tangd in `ops/ci/test-rpi-tang-linux.sh` |
| `dracut/04-bind-tang.sh` | Pi (Ubuntu 26.04) | The Tang step for 26.04, whose initramfs is dracut's: binds the root as `04-bind-tang.sh` does (the same code), then writes `/etc/dracut.conf.d/91-goat-tang.conf` (the `clevis` and `clevis-pin-tang` modules), rebuilds every installed kernel's initramfs with dracut, copies the newest with `flash-kernel`, reads clevis, its Tang pin, curl and `clevis-luks-askpass` back from the initramfs the next boot loads, and last adds `rd.neednet=1` and `ip=dhcp` (unless an `ip=` is there) to that boot's command line. On 26.04 the Pi 5's `flash-kernel` (piboot-try) keeps two copies under `/boot/firmware`: `current/`, the known-good one, and `new/`, where each rebuild goes. The step changes and requires `new/`, leaves `current/` as it is and says whether it holds the unlock, and ends with the command that boots `new/`: `sudo piboot-try --reboot`. A plain reboot boots `current/` first, which before the new copy has booted once means unlocking at the console; so does a failed or interrupted boot of `new/`. Run it before any other package change: a `flash-kernel` run copies `current/cmdline.txt` over `new/`'s. Without `os_prefix` in `config.txt`, the step uses the top-level `initrd.img` and `cmdline.txt`. Needs the root named on the command line (`rd.luks.name=<UUID>=rootfs`) by the 26.04 encryption |
| `05-enable-fips.sh` | Pi | OpenSSL FIPS provider build + activate, sshd algorithm restriction, optional dropbear purge |
| `spare/flash-spare.sh` | Workstation, against a Pi booted from SD over SSH (or an arm64 Linux machine with the NVMe attached) | Writes one spare board's NVMe: LUKS2 root with its own passphrase, dropbear unlock, its own host keys, the `--user` login; checks the initramfs; sets `BOOT_ORDER=0xf416` on the board; records it in 1Password or a file |
| `helper-scripts/encrypt-rootfs.sh` | Pi (initramfs) | Reencrypts rootfs in-place. Auto-detects USB keyfile (`.lek`) vs passphrase mode. Auto-resumes if the LUKS reencryption flag is left set. |
| `helper-scripts/encrypt-rootfs-unlock.sh` | Pi (initramfs) | Manual unlock helper for first boot after encryption |

## Troubleshooting

**NVMe disconnects during clone**: NVMe power saving fix not applied. The clone script handles this automatically — it reboots after applying the fix. Manually: add `nvme_core.default_ps_max_latency_us=0 pcie_aspm=off pcie_port_pm=off nvme_core.io_timeout=255` to `/boot/firmware/cmdline.txt`.

**ext4 errors / I/O errors during `05-enable-fips.sh`**: DRAM-less NVMe drives (WD SN770M etc.) saturate under `make -j$(nproc)` and trigger NVMe controller resets that cascade into filesystem errors. The script defaults to `make -j2` to avoid this. If you still see errors, drop further to `make -j1` or move the build to tmpfs (`WORK_DIR=/dev/shm`).

**`Unable to find a source package for openssl`**: apt's source index files are 0 bytes (cache glitch). Fix: `sudo rm -rf /var/lib/apt/lists/* && sudo apt-get update`. Then re-run 06.

**`dpkg was interrupted`** (after a force power-cycle during a build): `sudo dpkg --configure -a && sudo apt-get -f install`. Then re-run whichever script aborted.

**`/run/netplan/eth0.yaml` keeps regenerating + dual IP conflict**: `03-prepare-encryption.sh` adds `IP=...:::eth0:off` to `initramfs.conf` for dropbear. When initramfs hands off to userspace, netplan inherits this and writes a static eth0 config that fights with WiFi for the same IP. Fix: cloud-init network regen is now disabled by default in user-data (writes `/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg`). For an existing build, also strip the IP= line: `sudo sed -i '/^IP=/d' /etc/initramfs-tools/initramfs.conf && sudo update-initramfs -u`.

**LUKS slot rejects passphrase you "definitely set"**: caps lock was on when you typed it during `cryptsetup reencrypt`. Initramfs busybox doesn't show a caps-lock indicator. Try the caps-inverted version of what you intended — that's almost certainly what's actually in slot 0.

**`cryptsetup: WARNING: rootfs: ignoring unknown option 'fido2-device'`**: you tried `systemd-cryptenroll --fido2-device=auto`. Ubuntu's initramfs-tools cryptroot script doesn't speak that option. Use the HMAC challenge-response path instead (`04-enroll-yubikey.sh`).

**Pi can ping peer:30300 but TCP times out**: NetBird ACL filtering specific ports (the mesh routes packets fine; the policy denies the port). Add a TCP/30300 rule between the relevant peer groups in NetBird admin. Hostname duplication in the NetBird UI doesn't affect this — peers are tracked by WireGuard public key, not display name.

**NVMe not detected**: No hot-plug support. Shut down, reseat NVMe, boot again.

**Pi doesn't boot from NVMe**: Check `sudo rpi-eeprom-config` — must be `BOOT_ORDER=0xf416`.

**Pi boots to initramfs but doesn't continue after unlock**: fstab still references UUID instead of `/dev/mapper/rootfs`. Fix from busybox: `mount /dev/mapper/rootfs /root && sed -i 's|UUID=.*|/dev/mapper/rootfs / ext4 defaults 0 1|' /root/etc/fstab && umount /root && exit`.

**WiFi password with special characters**: Use single quotes in YAML: `password: 'P@$$w0rd'`. Or use PSK hash from `wpa_passphrase`.

**SSH hangs after connecting**: Cloud-init still running. Wait 3-5 minutes.
