#!/usr/bin/env bash
# tokens-smoke.sh: prove the image's two software tokens work, with synthetic
# material made here and thrown away. SoftHSM2: make a token, generate an EC
# P-256 key in it, sign with it. swtpm: start a TPM 2.0, start it up, take
# random bytes and make a primary key. Exit non-zero on any failure.
set -euo pipefail

work="$(mktemp -d)"
tpm_pid=""
cleanup() {
  if [ -n "$tpm_pid" ]; then kill "$tpm_pid" 2>/dev/null || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

# SoftHSM2
mkdir -p "$work/softhsm"
printf 'directories.tokendir = %s\nobjectstore.backend = file\n' "$work/softhsm" > "$work/softhsm2.conf"
export SOFTHSM2_CONF="$work/softhsm2.conf"
module=/usr/lib/softhsm/libsofthsm2.so
softhsm2-util --init-token --free --label ceremony-smoke --pin 123456 --so-pin 12345678 >/dev/null
pkcs11-tool --module "$module" --token-label ceremony-smoke --login --pin 123456 \
  --keypairgen --key-type EC:prime256v1 --label smoke-key --id 01 >/dev/null
# SoftHSM2 signs a digest (CKM_ECDSA), not a message, so hash first.
printf 'ceremony smoke\n' | openssl dgst -sha256 -binary > "$work/digest"
pkcs11-tool --module "$module" --token-label ceremony-smoke --login --pin 123456 \
  --sign --mechanism ECDSA --id 01 --input-file "$work/digest" --output-file "$work/sig" >/dev/null
test -s "$work/sig"
echo "softhsm2: token made, P-256 key generated, signature of $(wc -c < "$work/sig") bytes"

# swtpm
mkdir -p "$work/tpm"
swtpm socket --tpm2 --tpmstate dir="$work/tpm" \
  --server type=tcp,port=2321 --ctrl type=tcp,port=2322 \
  --flags not-need-init,startup-clear >/dev/null 2>&1 &
tpm_pid=$!
export TPM2TOOLS_TCTI="swtpm:host=127.0.0.1,port=2321"
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if tpm2_getrandom 8 >/dev/null 2>&1; then break; fi
  sleep 0.5
done
test "$(tpm2_getrandom 16 | wc -c)" -eq 16
tpm2_createprimary -C o -g sha256 -G ecc256 -c "$work/primary.ctx" >/dev/null
test -s "$work/primary.ctx"
echo "swtpm: TPM 2.0 started, 16 random bytes, ECC P-256 primary key made"
