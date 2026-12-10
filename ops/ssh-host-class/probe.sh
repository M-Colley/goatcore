#!/usr/bin/env bash
# Probe for operator SSH per host class (docs/design/validated-encryption-every-hop.md
# section 4.1, ADR 1302): which module OpenSSH's sshd uses and what an OpenSSH client
# negotiates with it, on each Ubuntu release a host class runs, stock and with the
# Pi's FIPS recipe (row 12, ops/rpi-base-image/05-enable-fips.sh).
#
# Usage: ops/ssh-host-class/probe.sh            run every cell in a container (docker)
#        ops/ssh-host-class/probe.sh --cell stock|row12
#                                               one cell, as root inside a fresh Ubuntu
#                                               container with this repository at /gc
#
# Cells: Ubuntu 24.04 and 26.04 (the images pinned below), each "stock" (the release's
# OpenSSH and OpenSSL as installed) and "row12" (05-enable-fips.sh run with stubs for
# what a container lacks: the LUKS mapper, systemd, the initramfs and a boot command
# line). In each cell it starts sshd and proves, from the session process an SSH login
# runs in:
#   1. The module. Whether /usr/lib/<triplet>/ossl-modules/fips.so is mapped into the
#      session process (/proc/<pid>/maps), and which OpenSSL providers are active.
#   2. What a default OpenSSH client negotiates: key exchange, host key, cipher, MAC.
#   3. What the server accepts or refuses when the client offers one algorithm only:
#      ecdh-sha2-nistp256 with aes256-gcm and an ECDSA host key; chacha20-poly1305;
#      curve25519-sha256; sntrup761x25519; mlkem768x25519; an Ed25519 host key.
# It prints one PASS or FAIL line per expected result in the record, and exits non-zero
# on any FAIL, so a changed release or recipe shows up as a failed probe.
set -uo pipefail

U2404=ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
U2604=ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd

fails=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; fails=$((fails + 1)); }

if [ "${1:-}" != "--cell" ]; then
    repo=$(cd "$(dirname "$0")/../.." && pwd)
    rc=0
    for img in "$U2404" "$U2604"; do
        for mode in stock row12; do
            echo "=== ${img%%@*} $mode"
            docker run --rm -v "$repo:/gc:ro" "$img" bash /gc/ops/ssh-host-class/probe.sh --cell "$mode" || rc=1
        done
    done
    exit $rc
fi

MODE=${2:?usage: probe.sh --cell stock|row12}
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null && apt-get install -y -qq openssh-server openssh-client openssl >/dev/null 2>&1 \
    || { echo "FAIL apt-get install openssh-server openssh-client openssl"; exit 2; }
. /etc/os-release
echo "os: $PRETTY_NAME ($(uname -m)); openssh-server $(dpkg-query -W -f='${Version}' openssh-server); $(openssl version)"

if [ "$MODE" = row12 ]; then
    # /run/sshd: systemd creates it on a host (RuntimeDirectory); step 5 runs sshd -t.
    mkdir -p /stub /boot/firmware /etc/initramfs-tools /run/sshd
    echo "console=tty1" > /boot/firmware/cmdline.txt
    touch /etc/initramfs-tools/initramfs.conf
    printf '#!/bin/sh\nexit 0\n' > /stub/cryptsetup
    cp /stub/cryptsetup /stub/systemctl; cp /stub/cryptsetup /stub/update-initramfs; chmod +x /stub/*
    if PATH=/stub:$PATH bash /gc/ops/rpi-base-image/05-enable-fips.sh > /tmp/enable-fips.log 2>&1; then
        pass "05-enable-fips.sh completes"
    else
        fail "05-enable-fips.sh exited non-zero:"; grep -E '\[error\]|=== Step' /tmp/enable-fips.log | tail -4
    fi
    goat-fips-check | sed 's/^/  goat-fips-check: /'
    [ "${PIPESTATUS[0]}" = 0 ] && pass "goat-fips-check" || fail "goat-fips-check"
fi

mkdir -p /run/sshd /root/.ssh
ssh-keygen -A >/dev/null
/usr/sbin/sshd -p 2222 -o PermitRootLogin=prohibit-password || { echo "FAIL sshd starts"; exit 3; }
ssh-keygen -q -t ecdsa -b 256 -N '' -f /root/.ssh/id_ecdsa
cat /root/.ssh/id_ecdsa.pub >> /root/.ssh/authorized_keys

# try <option>...: prints "accepted <kex> <hostkey> <cipher> <mac> <fips.so mapped 0|1>"
# or "refused".
try() {
    local out
    out=$(ssh -vv -p 2222 -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
          -i /root/.ssh/id_ecdsa "$@" root@127.0.0.1 \
          'echo "MAPPED $(grep -c fips.so /proc/$PPID/maps)"' 2>&1) || { echo refused; return; }
    out=${out//$'\r'/}   # ssh writes its debug lines with CRLF
    local kex hk cipher mac mapped
    kex=$(echo "$out" | sed -n 's/.*kex: algorithm: //p' | head -1)
    hk=$(echo "$out" | sed -n 's/.*kex: host key algorithm: //p' | head -1)
    cipher=$(echo "$out" | sed -n 's/.*kex: server->client cipher: \([^ ]*\) MAC: \([^ ]*\).*/\1/p' | head -1)
    mac=$(echo "$out" | sed -n 's/.*kex: server->client cipher: \([^ ]*\) MAC: \([^ ]*\).*/\2/p' | head -1)
    mapped=$(echo "$out" | sed -n 's/^MAPPED //p' | head -1)
    [ "${mapped:-0}" -gt 0 ] && mapped=1 || mapped=0
    echo "accepted $kex $hk $cipher $mac $mapped"
}

expect() { # expect <label> <pattern> <result>
    if [[ $3 =~ $2 ]]; then pass "$1 ($3)"; else fail "$1: got '$3', want /$2/"; fi
}

default=$(try)
echo "default client: $default"
approved=$(try -o KexAlgorithms=ecdh-sha2-nistp256 -o Ciphers=aes256-gcm@openssh.com -o HostKeyAlgorithms=ecdsa-sha2-nistp256)
expect "approved-only offer accepted" '^accepted ecdh-sha2-nistp256 ecdsa-sha2-nistp256 aes256-gcm@openssh.com ' "$approved"
expect "Ed25519 host key accepted" '^accepted [^ ]+ ssh-ed25519 ' "$(try -o HostKeyAlgorithms=ssh-ed25519)"

if [ "$MODE" = stock ]; then
    expect "the FIPS module is not in the session process" ' 0$' "$default"
    case "$VERSION_ID" in
        24.04) expect "default key exchange is sntrup761x25519" '^accepted sntrup761x25519-sha512@openssh.com ssh-ed25519 chacha20-poly1305@openssh.com ' "$default" ;;
        26.04) expect "default key exchange is mlkem768x25519" '^accepted mlkem768x25519-sha256 ssh-ed25519 chacha20-poly1305@openssh.com ' "$default" ;;
    esac
    expect "chacha20-poly1305 accepted" '^accepted ' "$(try -o Ciphers=chacha20-poly1305@openssh.com)"
    expect "curve25519-sha256 accepted" '^accepted curve25519-sha256 ' "$(try -o KexAlgorithms=curve25519-sha256)"
else
    expect "the FIPS module is in the session process" ' 1$' "$default"
    expect "default session: ecdh-sha2-nistp256, AES, Ed25519 host key" '^accepted ecdh-sha2-nistp256 ssh-ed25519 aes' "$default"
    expect "chacha20-poly1305 refused" '^refused$' "$(try -o Ciphers=chacha20-poly1305@openssh.com)"
    expect "curve25519-sha256 refused" '^refused$' "$(try -o KexAlgorithms=curve25519-sha256)"
    expect "sntrup761x25519 refused" '^refused$' "$(try -o KexAlgorithms=sntrup761x25519-sha512@openssh.com)"
    [ "$VERSION_ID" = 26.04 ] && expect "mlkem768x25519 refused" '^refused$' "$(try -o KexAlgorithms=mlkem768x25519-sha256)"
fi

echo "cell $VERSION_ID $MODE: $fails failed"
[ "$fails" = 0 ]
