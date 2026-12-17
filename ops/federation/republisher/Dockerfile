# syntax=docker/dockerfile:1.7
# SPDX-License-Identifier: Apache-2.0
#
# goat-fed-republisher container image.
#
# Same two-stage shape as ops/zenoh-trial-peers/audit-subscriber/Dockerfile:
#   1. rust-builder: cargo build --release --locked
#   2. Runtime: the runtime-cc base (ops/base-images/, ADR 1220).
#
# No embedded identity material. The deployment (roles/goat-fed-republisher)
# bind-mounts one directory: the composed agreement, which is the configuration,
# one leaf cert + key (CN fed.<us>.<them>.republisher.01) and our CA. Both
# sessions dial OUR core router with that leaf; the core's fed-rp-<them> subject
# lets it read the offered release sets and write from/<us>/** and nothing wider.
# The binary still takes the two sessions' endpoints and identities separately.

# Base images are build arguments named for their role; the defaults are
# the public images in ops/base-images/ (docs/design/base-images.md).
ARG BASE_RUST_BUILD=cgr.dev/chainguard/rust:latest-dev@sha256:8cf1eaaf47b69b860f7497252b0446551375cdb850d3dd8b75708a10af457081
ARG BASE_RUNTIME_CC=cgr.dev/chainguard/glibc-dynamic:latest@sha256:a6de5304f0918018c49bb04bc21f39e6ca8495b5dca2db3a4afe2ae85b466763

FROM ${BASE_RUST_BUILD} AS rust-builder
USER root
# The crate sits at its repository path so the [patch.crates-io] path
# (../../../vendor/zenoh-link-tls) means the same thing here as in the tree.
WORKDIR /build/ops/federation/republisher
COPY Cargo.toml Cargo.lock* ./
# Patched zenoh-link-tls (finding F-614): the repository's one copy, passed in
# as the named build context `vendor` (--build-context vendor=vendor).
COPY --from=vendor zenoh-link-tls /build/vendor/zenoh-link-tls
RUN mkdir -p src && echo "fn main() {}" > src/main.rs && cargo fetch && rm -rf src
COPY src/ ./src/
RUN cargo build --release --locked

FROM ${BASE_RUNTIME_CC}
WORKDIR /
COPY --from=rust-builder /build/ops/federation/republisher/target/release/goat-fed-republisher /usr/local/bin/goat-fed-republisher
EXPOSE 9310
ENTRYPOINT ["/usr/local/bin/goat-fed-republisher"]
