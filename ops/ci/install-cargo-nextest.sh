#!/usr/bin/env bash
# Install cargo-nextest from its GitHub release into ~/.cargo/bin, refusing a
# tarball whose SHA-256 is not the one the workflow pins.
#   NEXTEST_VERSION=0.9.152 NEXTEST_SHA256=<sha256> bash ops/ci/install-cargo-nextest.sh
set -euo pipefail
: "${NEXTEST_VERSION:?set NEXTEST_VERSION}"
: "${NEXTEST_SHA256:?set NEXTEST_SHA256}"
tarball="cargo-nextest-${NEXTEST_VERSION}-x86_64-unknown-linux-gnu.tar.gz"
dir="$(mktemp -d)"
curl -fsSL --retry 3 -o "$dir/$tarball" \
  "https://github.com/nextest-rs/nextest/releases/download/cargo-nextest-${NEXTEST_VERSION}/${tarball}"
echo "${NEXTEST_SHA256}  $dir/$tarball" | sha256sum -c -
mkdir -p "$HOME/.cargo/bin"
tar -xzf "$dir/$tarball" -C "$HOME/.cargo/bin" cargo-nextest
rm -r "$dir"
cargo nextest --version
