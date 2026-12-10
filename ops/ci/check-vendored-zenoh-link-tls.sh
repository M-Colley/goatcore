#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Finding F-614. The repository keeps one copy of the patched zenoh-link-tls, at
# vendor/zenoh-link-tls. This fails when:
#   - that copy keeps the TLS stream in an UnsafeCell shared by the read and
#     write tasks;
#   - another tracked vendor/zenoh-link-tls exists (an image whose build context
#     is a subdirectory takes the root copy as the named build context `vendor`,
#     --build-context vendor=vendor, instead of keeping its own);
#   - a Cargo.toml path dependency on zenoh-link-tls points anywhere else.
# Usage: check-vendored-zenoh-link-tls.sh [repo root]
set -euo pipefail
root=$(cd "${1:-.}" && pwd)
canon="$root/vendor/zenoh-link-tls"
rc=0
if [ ! -f "$canon/Cargo.toml" ]; then
  echo "missing canonical copy: vendor/zenoh-link-tls"
  exit 1
fi
if grep -q 'UnsafeCell<TlsStream' "$canon/src/unicast.rs"; then
  echo "FAIL vendor/zenoh-link-tls: TLS stream still in an UnsafeCell (apply the change described in vendor/zenoh-link-tls/README.md)"
  rc=1
else
  echo "ok   vendor/zenoh-link-tls carries the stream change"
fi
while IFS= read -r toml; do
  rel=$(dirname "$toml")
  [ "$rel" = "vendor/zenoh-link-tls" ] && continue
  echo "FAIL $rel: a second copy; point [patch.crates-io] at vendor/zenoh-link-tls and pass it to an image build with --build-context vendor=vendor"
  rc=1
done < <(git -C "$root" ls-files '*vendor/zenoh-link-tls/Cargo.toml' 'vendor/zenoh-link-tls/Cargo.toml' | sort -u)
while IFS= read -r hit; do
  manifest=${hit%%:*}
  path=$(printf '%s\n' "$hit" | sed -n 's/.*zenoh-link-tls *= *{[^}]*path *= *"\([^"]*\)".*/\1/p')
  [ -n "$path" ] || continue
  target=$(cd "$root/$(dirname "$manifest")" && cd "$path" 2>/dev/null && pwd || true)
  if [ "$target" = "$canon" ]; then
    echo "ok   $manifest -> vendor/zenoh-link-tls"
  else
    echo "FAIL $manifest: zenoh-link-tls path \"$path\" is not vendor/zenoh-link-tls"
    rc=1
  fi
done < <(git -C "$root" grep -n -E '^zenoh-link-tls *= *\{.*path *=' -- '*Cargo.toml' ':!vendor/zenoh-link-tls' | sed 's/:[0-9]*:/:/')
exit $rc
