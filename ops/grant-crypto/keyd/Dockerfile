# syntax=docker/dockerfile:1.7
#
# grant-keyd container image — the E1 key-distribution daemon (data-access M2.1).
# Build context = `ops/grant-crypto` (the parent), because grant-keyd is its own
# standalone workspace at `keyd/` that path-depends on the SDK core at `sdk/core`,
# so both subtrees must be in the context. The daemon opens a native Zenoh session
# (mTLS to the router) and publishes signed key bundles on keys/<rs>/<gen>.
#
# The patched zenoh-link-tls (finding F-614) is the repository's one copy at
# vendor/, passed in as the named build context `vendor`; the tree is laid out
# under /build as in the repository, so the [patch.crates-io] path
# (../../../vendor/zenoh-link-tls) resolves the same way. From the repository root:
#
#   docker buildx build --platform linux/arm64 --build-context vendor=vendor \
#     -f ops/grant-crypto/keyd/Dockerfile -t grant-keyd:dev ops/grant-crypto
#
# Builder: rust:bookworm (gcc/glibc for zenoh's C-linking transitive crates).
# Runtime: the runtime-cc base, nonroot 65532 (ADR 1220) — the same UID the
# spiffe-helper sidecar runs as, so the SVID key it writes 0600 is readable here.
#
# FIPS: the binary is built with `--features fips`, so grant-crypto's cryptography
# runs in the AWS-LC FIPS 140-3 validated module (aws-lc-fips-sys =0.13.11 =
# AWS-LC FIPS 3.1.0; the version of record is ops/upstream/deps/aws-lc-fips.yaml).
# The module is linked statically (CMVP certificate 5314), so the runtime image
# needs no extra library. Building it needs cmake, Perl, clang and Go (bookworm's
# packaged Go is too old, so Go comes from the golang image). The builder runs
# `grant-keyd --fips-status`, which exits non-zero unless the module enters FIPS
# mode, so the image cannot exist without a working module; the daemon makes the
# same check at every start and refuses to run without it.

ARG RUST_VERSION=1.92

# Base images are build arguments named for their role; the defaults are
# the public images in ops/base-images/ (docs/design/base-images.md).
ARG BASE_RUNTIME_CC=cgr.dev/chainguard/glibc-dynamic:latest@sha256:a6de5304f0918018c49bb04bc21f39e6ca8495b5dca2db3a4afe2ae85b466763
# Go toolchain for the AWS-LC FIPS module build, the one the data router FIPS
# image builds the same module with.
ARG GO_FIPS_BUILD=golang:1.24-bookworm@sha256:1a6d4452c65dea36aac2e2d606b01b4a029ec90cc1ae53890540ce6173ea77ac

FROM ${GO_FIPS_BUILD} AS gosrc

FROM rust:${RUST_VERSION}-bookworm@sha256:e90e846de4124376164ddfbaab4b0774c7bdeef5e738866295e5a90a34a307a2 AS builder
RUN apt-get update && apt-get install -y --no-install-recommends \
      cmake perl clang libclang-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=gosrc /usr/local/go /usr/local/go
ENV PATH=/usr/local/go/bin:$PATH
WORKDIR /build/ops/grant-crypto
COPY . .
COPY --from=vendor zenoh-link-tls /build/vendor/zenoh-link-tls
COPY --from=vendor rustls /build/vendor/rustls
COPY --from=vendor rustls-webpki /build/vendor/rustls-webpki
RUN cargo build --release -p grant-keyd --locked --features fips --manifest-path keyd/Cargo.toml \
    && keyd/target/release/grant-keyd --fips-status

# keyd/ is its own workspace root, so its target dir is keyd/target.
FROM ${BASE_RUNTIME_CC} AS runtime
COPY --from=builder /build/ops/grant-crypto/keyd/target/release/grant-keyd /usr/local/bin/grant-keyd
ENTRYPOINT ["/usr/local/bin/grant-keyd"]
