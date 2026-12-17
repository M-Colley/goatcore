#!/usr/bin/env bash
set -euo pipefail

# =============================================================
# 05-enable-fips.sh
# Run ON THE PI after 04-post-encryption-setup.sh, before
#
# What it does (no Ubuntu Pro needed):
#   1. Kernel fips=1 (the kernel crypto API restricted to approved algorithms;
#      the stock kernel's crypto has no CMVP certificate)
#   2. The OpenSSL FIPS Provider 3.1.2, CMVP certificate 4985, built from
#      OpenSSL's release by its security policy (held to its sha256)
#   3. Enforced: openssl.cnf loads only the fips and base providers (the default
#      provider is not loaded) with default_properties = fips=yes, so every
#      program on the system's libcrypto gets approved algorithms from the module
#      or none; the certificate is recorded in /etc/goat/fips-module
#   4. goat-fips-check installed: the runtime proof (run it after the reboot)
#   5. SSH restricted to FIPS-approved Ciphers/MACs/KEX/HostKeyAlgs
#   6. dropbear-initramfs kept or removed (its own crypto, not validated)
#   7. initramfs rebuilt
#
# Outside the module: the kernel's crypto (LUKS, fips=1), dropbear, and
# OpenSSH's own ed25519 code. CMVP 4985 lists x86-64 and Apple M1 platforms as
# its tested environments; on a Pi the unmodified module runs on a platform the
# certificate does not list.
#
# Usage: sudo bash 05-enable-fips.sh
# =============================================================

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'
BOLD='\033[1m'; NC='\033[0m'

info()  { printf "${CYAN}>${NC} %s\n" "$*"; }
step()  { printf "\n${BOLD}${BLUE}=== %s ===${NC}\n" "$*"; }
ok()    { printf "${GREEN}[ok]${NC} %s\n" "$*"; }
warn()  { printf "${YELLOW}[warn]${NC} %s\n" "$*" >&2; }
error() { printf "${RED}[error]${NC} %s\n" "$*" >&2; }

banner() {
    echo ""
    printf "${BOLD}%s${NC}\n\n" "$1"
}

cleanup() {
    if [ $? -ne 0 ]; then
        error "Script failed. Check the output above."
    fi
}
trap cleanup EXIT

if [ "$(id -u)" -ne 0 ]; then
    error "Run as root (sudo bash 05-enable-fips.sh)"
    exit 1
fi

banner "Enable FIPS Mode"

# Sanity: must run after encryption is set up
if ! cryptsetup status rootfs >/dev/null 2>&1; then
    error "rootfs mapper not active. Run 04-post-encryption-setup.sh first."
    exit 1
fi

# Read before step 2 installs build-essential (which brings dpkg-dev): without
# dpkg-architecture, the machine's own architecture (aarch64 on a Pi) names the
# directory OpenSSL loads its modules from.
ARCH_TRIPLET="$(dpkg-architecture -qDEB_HOST_MULTIARCH 2>/dev/null || echo "$(uname -m)-linux-gnu")"
OSSL_MOD_DIR="/usr/lib/${ARCH_TRIPLET}/ossl-modules"
FIPS_CNF="/usr/lib/ssl/fipsmodule.cnf"
OSSL_CNF="/usr/lib/ssl/openssl.cnf"
# What was installed, read back by goat-fips-check and by a rerun of this script.
FIPS_RECORD="/etc/goat/fips-module"
FIPS_CHECK="/usr/local/sbin/goat-fips-check"

# ---------------------------------------------------------------
# Step 1: kernel fips=1
# ---------------------------------------------------------------
step "Step 1/7: Setting kernel fips=1"

CMDLINE="/boot/firmware/cmdline.txt"
[ -f "$CMDLINE" ] || CMDLINE="/boot/cmdline.txt"

# A machine that boots by GRUB has no cmdline.txt: fips=1 goes on its command line
# through a file of its own in /etc/default/grub.d.
GRUB_FIPS="/etc/default/grub.d/90-goat-fips.cfg"
if [ -f "$CMDLINE" ]; then
    if grep -q 'fips=1' "$CMDLINE"; then
        ok "fips=1 already present in $CMDLINE"
    else
        sed -i 's|$| fips=1|' "$CMDLINE"
        ok "Added fips=1 to $CMDLINE"
    fi
elif [ -f /etc/default/grub ]; then
    if grep -q 'fips=1' "$GRUB_FIPS" 2>/dev/null; then
        ok "fips=1 already present in $GRUB_FIPS"
    else
        mkdir -p /etc/default/grub.d
        printf 'GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX fips=1"\n' > "$GRUB_FIPS"
        update-grub
        ok "Added fips=1 to the GRUB command line ($GRUB_FIPS)"
    fi
else
    error "cmdline.txt not found, and no /etc/default/grub"
    exit 1
fi

# Kernel needs /boot/<kernel>.img.hmac for fips integrity check on some distros;
# Ubuntu generic arm64 kernel doesn't ship one and fips=1 still enables the
# kernel crypto FIPS self-tests + algorithm restrictions.

# ---------------------------------------------------------------
# Step 2: install build deps
# ---------------------------------------------------------------
step "Step 2/7: Installing build deps"

apt-get update -qq
apt-get install -y -qq build-essential perl curl ca-certificates

# ---------------------------------------------------------------
# Step 3: build the OpenSSL FIPS provider
# ---------------------------------------------------------------
# From the upstream release whose FIPS provider holds a CMVP certificate (OpenSSL FIPS
# Provider 3.1.2, certificate 4985), built by its security policy: enable-fips, make,
# make install_fips. The system's own OpenSSL (3.5 on Ubuntu 26.04) loads it. Not from
# the distribution's source package: Ubuntu 26.04's openssl source carries patches that
# do not build a FIPS module. A newer release is not used until its provider is certified.
OSSL_FIPS_VERSION="3.1.2"
OSSL_FIPS_SHA256="a0ce69b8b97ea6a35b96875235aa453b966ba3cba8af2de23657d8b6767d6539"
OSSL_FIPS_CMVP_CERTIFICATE="4985"
# A machine with no route to github.com takes the tarball from beside this script.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# fips_provider_source DIR: the release tarball into DIR (copied from beside this
# script when it is there, else downloaded), held to OSSL_FIPS_SHA256, unpacked
# there; prints the source tree's path.
fips_provider_source() {
    local name="openssl-${OSSL_FIPS_VERSION}.tar.gz"
    local tgz="$1/$name"
    if [ -f "$SCRIPT_DIR/$name" ]; then
        info "Using $SCRIPT_DIR/$name" >&2
        cp "$SCRIPT_DIR/$name" "$tgz" || return 1
    else
        curl -fsSL --retry 3 -o "$tgz" "https://github.com/openssl/openssl/releases/download/openssl-${OSSL_FIPS_VERSION}/$name" || {
            error "could not download $name (or place it beside this script)"; return 1; }
    fi
    echo "${OSSL_FIPS_SHA256}  $tgz" | sha256sum -c --quiet - >/dev/null 2>&1 || {
        error "openssl-${OSSL_FIPS_VERSION}.tar.gz does not match its sha256 ${OSSL_FIPS_SHA256}"; rm -f "$tgz"; return 1; }
    tar -xzf "$tgz" -C "$1" || return 1
    echo "$1/openssl-${OSSL_FIPS_VERSION}"
}

step "Step 3/7: Building OpenSSL FIPS provider (the whole release: the longest step on a Pi 5)"

# Skipped only when this script installed this release before: a fips.so of another
# release (an earlier run of this script built 3.5.9, which has no certificate) is rebuilt.
if [ -f "$OSSL_MOD_DIR/fips.so" ] && [ -f "$FIPS_CNF" ] \
    && grep -qx "version=${OSSL_FIPS_VERSION}" "$FIPS_RECORD" 2>/dev/null; then
    ok "fips.so ${OSSL_FIPS_VERSION} + fipsmodule.cnf already installed — skipping build"
else
    # A new directory only root can write: nothing another account placed in
    # /var/tmp is downloaded into, unpacked or built.
    BUILD_DIR="$(mktemp -d /var/tmp/openssl-fips-build.XXXXXX)"
    cd "$BUILD_DIR"

    info "Fetching openssl-${OSSL_FIPS_VERSION}..."
    OSSL_SRC="$(fips_provider_source "$BUILD_DIR")"
    cd "$OSSL_SRC"

    info "Configuring with enable-fips..."
    ./Configure enable-fips \
        --prefix=/usr \
        --openssldir=/usr/lib/ssl \
        --libdir=lib/${ARCH_TRIPLET}

    info "Building (this is the long part)..."
    # NOTE: -j2, not $(nproc). On Pi 5 with NVMe + LUKS, full parallelism can
    # saturate the NVMe write queue (especially with DRAM-less drives like
    # WD SN770M), trigger NVMe controller resets, and cascade into ext4 I/O
    # errors that brick the rootfs. j2 is gentle enough to be safe.
    make -j2

    # install_fips installs only fips.so (into $OSSL_MOD_DIR) and fipsmodule.cnf (the
    # module's integrity HMAC); the system's libcrypto is untouched. The provider runs
    # its self-tests each time it loads, first in step 4.
    info "Installing the FIPS module..."
    make -j2 install_fips
    [ -f "$OSSL_MOD_DIR/fips.so" ] && [ -f "$FIPS_CNF" ] || {
        error "make install_fips left no $OSSL_MOD_DIR/fips.so or $FIPS_CNF"; exit 1; }
    cd /
    rm -rf "$BUILD_DIR"

    ok "FIPS provider installed at $OSSL_MOD_DIR/fips.so"
fi

# ---------------------------------------------------------------
# Step 4: enforce the FIPS provider in openssl.cnf, record it, install the check
# ---------------------------------------------------------------
step "Step 4/7: Enforcing the FIPS provider in $OSSL_CNF"

# Backup once; every run starts from the shipped file, so a rerun is the same edit.
[ -f "${OSSL_CNF}.pre-fips" ] || cp "$OSSL_CNF" "${OSSL_CNF}.pre-fips"
cp "${OSSL_CNF}.pre-fips" "$OSSL_CNF"

# Ubuntu's file loads the default provider ([provider_sect] default = default_sect) and
# carries commented scaffolding for the fips one. Enforced: the module's configuration
# included, the fips and base providers (base holds no algorithms, only encoders and
# decoders) loaded and the default one not, and fips=yes the default property, so a
# fetch that names no provider gets the module's approved algorithms or fails.
sed -i \
    -e "s|^# \\.include fipsmodule\\.cnf|.include $FIPS_CNF|" \
    -e "s|^default = default_sect\$|# default = default_sect (not loaded: 05-enable-fips.sh)|" \
    -e "s|^# fips = fips_sect\$|fips = fips_sect\\nbase = base_sect|" \
    -e "s|^providers = provider_sect\$|providers = provider_sect\\nalg_section = algorithm_sect|" \
    "$OSSL_CNF"
cat >> "$OSSL_CNF" <<'EOF'

# ----- FIPS enforcement (05-enable-fips.sh) -----
[base_sect]
activate = 1

[algorithm_sect]
default_properties = fips=yes
EOF
for want in ".include $FIPS_CNF" "fips = fips_sect" "base = base_sect" "alg_section = algorithm_sect"; do
    grep -qxF "$want" "$OSSL_CNF" || { error "$OSSL_CNF has no line '$want' after the edit (has Ubuntu's file changed?)"; exit 1; }
done
if grep -qx 'default = default_sect' "$OSSL_CNF"; then
    error "$OSSL_CNF still loads the default provider"; exit 1
fi

mkdir -p "$(dirname "$FIPS_RECORD")"
cat > "$FIPS_RECORD" <<EOF
module=OpenSSL FIPS Provider
version=${OSSL_FIPS_VERSION}
cmvp_certificate=${OSSL_FIPS_CMVP_CERTIFICATE}
module_file=${OSSL_MOD_DIR}/fips.so
config=${OSSL_CNF}
EOF
chmod 0644 "$FIPS_RECORD"
ok "Recorded the module and its CMVP certificate in $FIPS_RECORD"

# The runtime proof: the module is the one loaded, it is enforced, and a TLS handshake
# runs through it. Run by this script now and by anyone after the reboot.
install -d /usr/local/sbin
cat > "$FIPS_CHECK" <<'CHECK'
#!/usr/bin/env bash
# goat-fips-check (installed by ops/rpi-base-image/05-enable-fips.sh): proves at runtime
# that the system's OpenSSL runs on the recorded FIPS module, enforced. One line per
# check, PASS or FAIL; exits non-zero on any FAIL. No pipefail: each check's pipeline
# takes the status of its last grep, which may stop reading early.
set -u
record=/etc/goat/fips-module
fails=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1"; fails=$((fails + 1)); }
# The process $1 itself holds the listening socket on 127.0.0.1:$2.
server_listens() {
    local inode
    inode="$(awk -v a="0100007F:$(printf '%04X' "$2")" '$2 == a && $4 == "0A" {print $10}' /proc/net/tcp)"
    [ -n "$inode" ] && [ -n "$(find "/proc/$1/fd" -lname "socket:\\[$inode\\]" 2>/dev/null)" ]
}
val() { sed -n "s/^$1=//p" "$record" 2>/dev/null | head -1; }
version="$(val version)"; cert="$(val cmvp_certificate)"; module_file="$(val module_file)"
[ -n "$version" ] && [ -n "$cert" ] && pass "$record names the module ($version) and its CMVP certificate ($cert)" \
    || fail "$record names the module and its CMVP certificate"
providers="$(openssl list -providers 2>&1)"
echo "$providers" | grep -A2 'name: OpenSSL FIPS Provider' | grep -q "version: $version" \
    && echo "$providers" | grep -A3 'name: OpenSSL FIPS Provider' | grep -q 'status: active' \
    && pass "the OpenSSL FIPS Provider $version is loaded and active" \
    || fail "the OpenSSL FIPS Provider $version is loaded and active"
echo "$providers" | grep -q 'OpenSSL Default Provider' \
    && fail "the default provider is not loaded" || pass "the default provider is not loaded"
echo -n goat | openssl dgst -sha256 >/dev/null 2>&1 \
    && pass "SHA-256 computes" || fail "SHA-256 computes"
echo -n goat | openssl dgst -md5 >/dev/null 2>&1 \
    && fail "MD5 is refused (fips=yes is the default property)" || pass "MD5 is refused (fips=yes is the default property)"
work="$(mktemp -d)"; trap 'kill "${srv:-}" 2>/dev/null; rm -rf "$work"' EXIT
if openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=goat-fips-check \
       -keyout "$work/k" -out "$work/c" >/dev/null 2>&1; then
    # Wait until this server listens. A test connection would use up its one accept.
    # A random port that is already taken says nothing about the module: try another.
    listening=0; tries=0
    while [ "$tries" -lt 5 ]; do
        tries=$((tries + 1)); port=$(( 20000 + RANDOM % 20000 ))
        LC_ALL=C openssl s_server -accept "127.0.0.1:$port" -cert "$work/c" -key "$work/k" -tls1_3 -naccept 1 -quiet \
            >"$work/srv.log" 2>&1 & srv=$!
        i=0
        while [ $i -lt 300 ] && kill -0 "$srv" 2>/dev/null; do
            server_listens "$srv" "$port" && { listening=1; break; }
            sleep 0.1; i=$((i + 1))
        done
        [ "$listening" -eq 0 ] && ! kill -0 "$srv" 2>/dev/null && grep -q 'Address already in use' "$work/srv.log" || break
    done
    awk '{print $6}' "/proc/$srv/maps" 2>/dev/null | grep -qxF -e "$module_file" -e "$(readlink -f "$module_file")" \
        && pass "the module file ($module_file) is mapped into a TLS server's process" \
        || fail "the module file ($module_file) is mapped into a TLS server's process"
    if [ "$listening" -eq 1 ]; then
        out="$(echo | timeout 10 openssl s_client -connect "127.0.0.1:$port" -tls1_3 -CAfile "$work/c" -verify_return_error 2>&1)"
        echo "$out" | grep -q 'TLS_AES_256_GCM_SHA384\|TLS_AES_128_GCM_SHA256' && echo "$out" | grep -q 'Verify return code: 0' \
            && pass "a TLS 1.3 handshake with a P-256 certificate completes against that server" \
            || fail "a TLS 1.3 handshake with a P-256 certificate completes against that server"
    else
        fail "a TLS 1.3 handshake with a P-256 certificate completes against that server"
        echo "the server never listened on 127.0.0.1:$port ($tries port(s) tried); its output:"
        sed 's/^/  /' "$work/srv.log"
    fi
else
    fail "a P-256 key and certificate can be made through the module"
fi
if [ "$fails" -eq 0 ]; then
    echo "goat FIPS: OpenSSL FIPS Provider $version enforced, CMVP certificate $cert"
else
    echo "goat FIPS: $fails check(s) failed"; exit 1
fi
CHECK
chmod 0755 "$FIPS_CHECK"

if "$FIPS_CHECK"; then
    ok "goat-fips-check passes: the FIPS provider is enforced"
else
    error "FIPS provider still not active and enforced after the openssl.cnf edit. Inspect $OSSL_CNF"
    exit 1
fi

# ---------------------------------------------------------------
# Step 5: SSH hardening (FIPS-approved algorithms only)
# ---------------------------------------------------------------
step "Step 5/7: Restricting SSHD to FIPS-approved algorithms"

mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/10-fips.conf <<'EOF'
# FIPS-approved SSH crypto suite. Ed25519 retained for usability
# (FIPS 186-5 lists EdDSA; OpenSSH ed25519 does not depend on libcrypto).
Ciphers aes256-gcm@openssh.com,aes128-gcm@openssh.com,aes256-ctr,aes192-ctr,aes128-ctr
MACs hmac-sha2-512,hmac-sha2-256,hmac-sha2-512-etm@openssh.com,hmac-sha2-256-etm@openssh.com
KexAlgorithms ecdh-sha2-nistp521,ecdh-sha2-nistp384,ecdh-sha2-nistp256,diffie-hellman-group16-sha512,diffie-hellman-group14-sha256
HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256,ecdsa-sha2-nistp521,ecdsa-sha2-nistp384,ecdsa-sha2-nistp256,ssh-ed25519
PubkeyAcceptedAlgorithms rsa-sha2-512,rsa-sha2-256,ecdsa-sha2-nistp521,ecdsa-sha2-nistp384,ecdsa-sha2-nistp256,ssh-ed25519
EOF

# Drop DSA host key — not FIPS-approved at any size
[ -f /etc/ssh/ssh_host_dsa_key ] && rm -f /etc/ssh/ssh_host_dsa_key /etc/ssh/ssh_host_dsa_key.pub
ok "SSHD hardened (drop-in: /etc/ssh/sshd_config.d/10-fips.conf)"

# Sanity-check config before restart
if sshd -t; then
    systemctl restart ssh || systemctl restart sshd || true
    ok "sshd restarted with FIPS-approved suite"
else
    error "sshd config check failed — not restarting. Fix before reboot."
    exit 1
fi

# ---------------------------------------------------------------
# Step 6: remove dropbear-initramfs + rebuild initramfs
# ---------------------------------------------------------------
step "Step 6/7: dropbear (its own crypto, not validated)"

# Dropbear policy: dropbear's algos are FIPS-approved (AES-GCM/CTR, HMAC-SHA2,
# ECDH-NIST), but it bundles its own crypto (libtomcrypt) instead of going
# through the validated OpenSSL FIPS provider. Strict FIPS posture purges it;
# pragmatic posture keeps it for remote LUKS unlock over Ethernet.
#
# Default: KEEP dropbear (more useful in the field). Set FIPS_PURGE_DROPBEAR=1
# to remove it for strict-mode builds.
FIPS_PURGE_DROPBEAR="${FIPS_PURGE_DROPBEAR:-0}"

if [ "$FIPS_PURGE_DROPBEAR" = "1" ]; then
    if dpkg -l dropbear-initramfs 2>/dev/null | grep -q '^ii'; then
        apt-get purge -y -qq dropbear-initramfs dropbear-bin || true
        ok "dropbear-initramfs removed (FIPS_PURGE_DROPBEAR=1)"
    else
        ok "dropbear-initramfs already absent"
    fi

    # With dropbear gone, the IP= line in initramfs.conf is dead AND harmful:
    # netplan inherits it on hand-off and writes /run/netplan/eth0.yaml,
    # causing both interfaces to claim the same IP on WiFi-only setups.
    if grep -q '^IP=' /etc/initramfs-tools/initramfs.conf; then
        sed -i '/^IP=/d' /etc/initramfs-tools/initramfs.conf
        ok "Removed dead IP= line from initramfs.conf"
    fi
else
    ok "Keeping dropbear-initramfs (set FIPS_PURGE_DROPBEAR=1 to remove)"
    warn "Note: dropbear's libtomcrypt is not a NIST-validated module."
    warn "      Algorithms used are FIPS-approved; implementation is not certified."
fi

step "Step 7/7: Rebuilding the initramfs"
update-initramfs -u
ok "initramfs rebuilt"

# ---------------------------------------------------------------
# Verification summary
# ---------------------------------------------------------------
step "Verification (post-reboot checks listed below)"

printf "\n${GREEN}${BOLD}=========================================${NC}\n"
printf "${GREEN}${BOLD}  FIPS-mode setup complete.${NC}\n"
echo ""
echo "  Reboot now, then verify on the running system:"
echo ""
printf "    ${CYAN}cat /proc/sys/crypto/fips_enabled${NC}      # must print 1\n"
printf "    ${CYAN}sudo goat-fips-check${NC}                    # every line PASS\n"
printf "    ${CYAN}sshd -T | egrep '^(ciphers|macs|kexalgorithms)'${NC}\n"
printf "    ${CYAN}cryptsetup luksDump /dev/nvme0n1p2 | grep -i pbkdf${NC}  # pbkdf2 (not argon2id)\n"
echo ""
echo "  This image is FIPS-ENFORCED: OpenSSL FIPS Provider ${OSSL_FIPS_VERSION},"
echo "  CMVP certificate ${OSSL_FIPS_CMVP_CERTIFICATE}, the only provider of algorithms."
echo "  Outside the module: kernel crypto (LUKS), dropbear, OpenSSH's ed25519."
echo ""
echo "  After reboot + verification, run:"
printf "${GREEN}${BOLD}=========================================${NC}\n"
