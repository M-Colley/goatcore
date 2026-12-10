#!/usr/bin/env bash
# The contrib cache's provenance check (build/rpm-header-sig.py) passes on the
# cache image's contrib header with pgEdge's pinned key, and refuses another
# key, another primary fingerprint, an absent package, and a header region or
# signature changed by one byte (so a gpg failure on content is propagated). Reads the cache image,
# the key's fingerprint and the package version from the Dockerfile.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
spock=$(cd "$here/../.." && pwd)
df="$spock/Dockerfile"
arg() { sed -n "s/^ARG $1=//p" "$df" | head -1; }
image=$(arg CONTRIB_CACHE_IMAGE)
fpr=$(arg PGEDGE_RPM_KEY_FPR)
pkg="pgedge-postgresql16-contrib-$(arg POSTGRES_CONTRIB_VERSION)-$(arg PGEDGE_CONTRIB_RELEASE)"
[ -n "$image" ] && [ -n "$fpr" ] || { echo "contrib-provenance: Dockerfile lacks CONTRIB_CACHE_IMAGE or PGEDGE_RPM_KEY_FPR"; exit 1; }
docker run --rm -u 0 -v "$spock/build:/b:ro" --entrypoint bash "$image" -c '
set -u
pkg=$1; fpr=$2; fails=0
check() { # <want: pass|refuse> <label> <args...>
  want=$1; label=$2; shift 2
  if python3 /b/rpm-header-sig.py "$@" >/tmp/out 2>&1; then got=pass; else got=refuse; fi
  if [ "$got" = "$want" ]; then echo "ok   $label: $got"; else echo "FAIL $label: $got, want $want"; sed "s/^/     /" /tmp/out; fails=$((fails+1)); fi
}
check pass   "pinned key"              "$pkg" /b/pgedge-rpm-packages.asc "$fpr"
check refuse "another key"             "$pkg" /etc/pki/rpm-gpg/RPM-GPG-KEY-Rocky-9 "$fpr"
check refuse "another primary"         "$pkg" /b/pgedge-rpm-packages.asc 0000000000000000000000000000000000000000
check refuse "a package not installed" not-installed-package /b/pgedge-rpm-packages.asc "$fpr"
# tampered: <region|signature>: flip one byte of a copy; the digest of the region is
# recomputed so the check reaches gpg.
tamper() {
  python3 - "$pkg" "$fpr" "$1" <<"PY"
import hashlib, importlib.util, sys, rpm
spec = importlib.util.spec_from_file_location("sig", "/b/rpm-header-sig.py")
sig = importlib.util.module_from_spec(spec); spec.loader.exec_module(sig)
pkg, fpr, what = sys.argv[1:]
h = [h for h in rpm.TransactionSet().dbMatch() if h.format("%{NAME}-%{VERSION}-%{RELEASE}") == pkg][0]
region, signature = bytearray(sig.signed_region(h.unload())), bytearray(h[rpm.RPMTAG_RSAHEADER])
target = region if what == "region" else signature
target[len(target) // 2] ^= 1
sig.verify(pkg, bytes(region), hashlib.sha256(region).hexdigest(), bytes(signature), "/b/pgedge-rpm-packages.asc", fpr)
PY
}
for what in region signature; do
  if tamper "$what" >/tmp/out 2>&1; then echo "FAIL tampered $what: pass, want refuse"; sed "s/^/     /" /tmp/out; fails=$((fails+1))
  else echo "ok   tampered $what: refuse"; fi
done
exit $fails' _ "$pkg" "$fpr"
