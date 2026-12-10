#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The OpenSSL FIPS provider from OpenSSL's FIPS 140-3 validated release, held to its sha256
# (docs/design/validated-encryption-every-hop.md, row 2 and section 3).
#
#   provider.sh version          prints the release, its sha256 and its CMVP certificate
#   provider.sh build <dir>      builds fips.so and fipsmodule.cnf into <dir> (needs cc, make, perl, curl)
#   provider.sh install <dir>    installs them beside the system OpenSSL (root): fips.so in OpenSSL's
#                                modules directory, fipsmodule.cnf at /usr/lib/ssl/fipsmodule.cnf
#
# The CI job `fips` (boundary-and-door.yml) and the VM harness's simple-boundary type both use it,
# so the release and its sha256 are named here only.
set -euo pipefail

OSSL_FIPS_VERSION=3.1.2
OSSL_FIPS_SHA256=a0ce69b8b97ea6a35b96875235aa453b966ba3cba8af2de23657d8b6767d6539
OSSL_FIPS_CMVP=4985

usage() {
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

case "${1:-}" in
version)
    echo "$OSSL_FIPS_VERSION $OSSL_FIPS_SHA256 $OSSL_FIPS_CMVP"
    ;;
build)
    [ $# -eq 2 ] || usage
    out=$2
    for t in cc make perl curl; do
        command -v "$t" >/dev/null || { echo "provider.sh: $t is needed to build the provider" >&2; exit 1; }
    done
    src=$(mktemp -d)
    trap 'rm -rf "$src"' EXIT
    curl -fsSL --retry 3 -o "$src/o.tgz" \
        "https://github.com/openssl/openssl/releases/download/openssl-$OSSL_FIPS_VERSION/openssl-$OSSL_FIPS_VERSION.tar.gz"
    echo "$OSSL_FIPS_SHA256  $src/o.tgz" | sha256sum -c - >/dev/null
    tar -xzf "$src/o.tgz" -C "$src"
    (
        cd "$src/openssl-$OSSL_FIPS_VERSION"
        ./Configure enable-fips --libdir=lib --prefix="$src/install" >/dev/null
        make -j"$(nproc)" >/dev/null
        make install_fips >/dev/null
    )
    mkdir -p "$out"
    cp "$src/install/lib/ossl-modules/fips.so" "$src/install/ssl/fipsmodule.cnf" "$out/"
    echo "provider.sh: OpenSSL FIPS provider $OSSL_FIPS_VERSION built into $out"
    ;;
install)
    [ $# -eq 2 ] || usage
    dir=$2
    [ -f "$dir/fips.so" ] && [ -f "$dir/fipsmodule.cnf" ] || { echo "provider.sh: $dir holds no fips.so and fipsmodule.cnf" >&2; exit 1; }
    mods=$(openssl version -m | sed -E 's/^MODULESDIR: "(.*)"$/\1/')
    install -m 0644 "$dir/fips.so" "$mods/fips.so"
    install -m 0644 "$dir/fipsmodule.cnf" /usr/lib/ssl/fipsmodule.cnf
    echo "provider.sh: installed $mods/fips.so and /usr/lib/ssl/fipsmodule.cnf"
    ;;
*)
    usage
    ;;
esac
