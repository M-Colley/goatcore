#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Tests ops/ory-fips/selfservice-ui/goat-upstream-mtls.js, the selfservice-ui
# preload (docs/design/validated-encryption-every-hop.md §1.2), against Node
# HTTPS servers on certificates made here.
#
#   run.sh               the node on PATH
#   run.sh <image>       the node inside <image>, e.g. the selfservice-ui image
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PRELOAD="$(cd "$HERE/../../selfservice-ui" && pwd)/goat-upstream-mtls.js"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"

mkca() { # <name>
    openssl ecparam -name prime256v1 -genkey -noout -out "$1.key" 2>/dev/null
    openssl req -x509 -new -key "$1.key" -sha256 -days 1 -subj "/CN=$1" -out "$1.pem" 2>/dev/null
}
mkleaf() { # <ca> <name> <subjectAltName>
    openssl ecparam -name prime256v1 -genkey -noout -out "$2.key" 2>/dev/null
    openssl req -new -key "$2.key" -subj "/CN=$2" -out "$2.csr" 2>/dev/null
    printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth,clientAuth\n' "$3" > "$2.cnf"
    openssl x509 -req -in "$2.csr" -CA "$1.pem" -CAkey "$1.key" -CAcreateserial -days 1 -sha256 \
        -extfile "$2.cnf" -out "$2.crt" 2>/dev/null
}
mkca bundle; mkca other
mkleaf bundle kratos "DNS:kratos,URI:spiffe://example.org/kratos"
mkleaf bundle wrongid "DNS:kratos,URI:spiffe://example.org/other"
mkleaf bundle twouri "URI:spiffe://example.org/kratos,URI:spiffe://example.org/other"
mkleaf other otherca "URI:spiffe://example.org/kratos"
mkleaf bundle ui "URI:spiffe://example.org/selfservice-ui"
mkleaf bundle ui2 "URI:spiffe://example.org/selfservice-ui-rotated"
cp "$PRELOAD" preload.js
cp "$HERE/test.js" test.js
chmod -R a+rX "$WORK"

if [ $# -eq 0 ]; then
    node -v
    node test.js
else
    # As the caller, so the files the tests write can be removed here.
    D=(docker run --rm --network none --user "$(id -u):$(id -g)" -v "$WORK:/t" -w /t --entrypoint node "$1")
    "${D[@]}" -v
    "${D[@]}" test.js
fi
