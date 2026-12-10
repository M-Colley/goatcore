#!/usr/bin/env bash
# The certificate-signing ceremony of docs/design/internal-tls-ca.md section 7:
# create the CA key and its root certificate, check them, issue one leaf
# certificate, and check the leaf. The runbook shows this file verbatim
# (ops/ci/check-ceremony-runbooks.py refuses a difference), and CI runs it
# every night and on every change to the commands it calls (ADR 1320).
#
# Usage: bash ops/ceremonies/ca-cert-signing.sh <empty-directory>
# Needs on PATH: ca-init, cert-sign, age-keygen, openssl.
# Every key it makes is synthetic, for the example goatnet zagros.
set -euo pipefail

work="${1:?usage: ca-cert-signing.sh <empty-directory>}"
if [ ! -d "$work" ] || [ -n "$(ls -A "$work")" ]; then
  echo "ca-cert-signing: $work must be an existing empty directory" >&2
  exit 2
fi
cd "$work"
mkdir -p ca public-keys state

echo "step 1: two age identities, the operator's and the break-glass holder's"
age-keygen -o operator.key 2>/dev/null
age-keygen -o break-glass.key 2>/dev/null
operator_pub="$(age-keygen -y operator.key)"
break_glass_pub="$(age-keygen -y break-glass.key)"

echo "step 2: the CA key, encrypted to both identities, and its root certificate"
ca-init --mode dev \
  --id zagros-ca \
  --out ca/ca.key.age \
  --recipients "$operator_pub,$break_glass_pub" \
  --age-identity operator.key \
  --gen-root-cert ca/root-cert.pem \
  --root-cn "zagros Root CA" \
  --public-key-dir public-keys

echo "step 3: check the CA: recipients, root subject, public key"
ca-init --verify \
  --out ca/ca.key.age \
  --root-cert ca/root-cert.pem \
  --public-key public-keys/dev-zagros-ca.pem

echo "step 4: issue a leaf certificate for the management host of site-a"
cert-sign \
  --root-cert ca/root-cert.pem \
  --root-key ca/ca.key.age \
  --age-identity operator.key \
  --ca-id dev-zagros-ca \
  --site-id site-a \
  --cn mgmt.site-a.zagros.example.org \
  --san 192.0.2.10 \
  --san 127.0.0.1 \
  --san mgmt.site-a.zagros.example.org \
  --validity 8760h \
  --eku serverAuth \
  --out-cert state/mgmt-a-cert.pem \
  --out-key state/mgmt-a-key.pem \
  --audit-log state/ca-audit.jsonl

echo "step 5: check the leaf: it chains to the root and carries its names"
openssl verify -CAfile ca/root-cert.pem state/mgmt-a-cert.pem
openssl x509 -in state/mgmt-a-cert.pem -noout -text \
  | grep -E "Subject:|DNS:|IP Address:|Not After|TLS Web Server Authentication"
openssl x509 -in state/mgmt-a-cert.pem -noout -ext subjectAltName \
  | grep -q "DNS:mgmt.site-a.zagros.example.org"
openssl x509 -in state/mgmt-a-cert.pem -noout -ext subjectAltName \
  | grep -q "IP Address:192.0.2.10"
test "$(stat -c %a state/mgmt-a-key.pem)" = 400
test "$(wc -l < state/ca-audit.jsonl)" -eq 1

echo "step 6: a second run over the same CA key is refused and changes nothing"
before="$(openssl dgst -sha256 ca/ca.key.age)"
if ca-init --mode dev \
  --id zagros-ca \
  --out ca/ca.key.age \
  --recipients "$operator_pub,$break_glass_pub" 2>/dev/null; then
  echo "ca-cert-signing: ca-init overwrote an existing CA key" >&2
  exit 1
fi
test "$before" = "$(openssl dgst -sha256 ca/ca.key.age)"

echo "ceremony complete: root ca/root-cert.pem, leaf state/mgmt-a-cert.pem"
