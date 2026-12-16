# syntax=docker/dockerfile:1.7
#
# Patched Netbird management server build for multi-master Spock deployments.
#
# Matches upstream's management/Dockerfile.multistage pattern exactly. The
# key thing this buys us is building with CGO=1, which is required: the
# netbirdio/dex fork (pulled in via go.mod `replace` directive) has
# CGO-gated paths in its SQLite storage that won't resolve with CGO=0 —
# that's why every CGO=0 buildx attempt before this failed with
# "unknown field File in struct literal of type
#  github.com/dexidp/dex/storage/sql.SQLite3".
#
# Architecture:
#   - Native per-arch build (no buildx cross-compile). The workflow runs
#     this Dockerfile twice — on ubuntu-24.04 (amd64) and ubuntu-24.04-arm
#     (arm64) — and manifest-combines the resulting images into a single
#     multi-arch tag. See .github/workflows/netbird-mgmt.yml.
#   - Final stage is ubuntu:26.04 (glibc) rather than alpine (musl),
#     because CGO=1 produces a glibc-linked binary.
#
# See ops/netbird/README.md for the patches and ADR 0301 for skip-migrations.
#
# Targets. The final stage, `runtime`, is the fleet image netbird-mgmt.yml
# publishes as netbird-mgmt. `fips` is the same patched tree built on the Go
# Cryptographic Module, FIPS 140-3 validated (CMVP certificate 5247, module
# v1.0.0-c2097c7c), published as netbird-mgmt-fips by
# netbird-mgmt-fips-image.yml (row 8 of docs/design/validated-encryption-every-hop.md,
# ADR 1302). Its probe is tests/fips-probe.sh.

ARG NETBIRD_REF=1cbd780bbed539a0e8bd2f62b201110f9f81ba8c  # upstream v0.85.0

# --- Stage 1: build the patched binary natively ---
FROM golang:1.26.12-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS source
ARG NETBIRD_REF

RUN apt-get update \
    && apt-get install -y --no-install-recommends git gcc libc6-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# git init + fetch works for tags, branches, and SHAs alike
# (git clone --branch rejects commit SHAs).
WORKDIR /build/netbird
RUN git init -q . \
    && git fetch --depth 1 https://github.com/netbirdio/netbird.git ${NETBIRD_REF} \
    && git checkout -q FETCH_HEAD

COPY patches/ /build/patches/
# Management-server patches only (ops/netbird/README.md). The ADR 1081 client
# patches live in ops/netbird/client-patches/ and are not applied here: this
# build compiles ./management, which contains no client code.
RUN git apply --verbose /build/patches/skip-migrations.patch \
    && git apply --verbose /build/patches/auto-peer-name.patch \
    && git apply --verbose /build/patches/service-user-token-bootstrap.patch

# Resolve module dependencies (including the netbirdio/dex replace
# directive) before compilation. Upstream's Dockerfile.multistage does the
# same.
RUN go mod download

FROM source AS builder
# The service-user command's own tests (goat ADR 1274), on this patched tree:
# an image whose bootstrap command breaks its rules is never built.
RUN CGO_ENABLED=1 go test -count=1 -run '^TestServiceUser' ./management/cmd/

# CGO=1 is mandatory — see header comment.
RUN CGO_ENABLED=1 GOOS=linux \
    go build -trimpath -ldflags "-s -w" -o /build/netbird-mgmt ./management

# --- Stage 1b: the same tree on the Go Cryptographic Module ------------------
# GOFIPS140 links the frozen, validated module snapshot that ships with the Go
# toolchain (lib/fips140/), not the toolchain's own crypto tree; cgo is
# unchanged (the dex fork's SQLite bindings; the module is pure Go). The
# snapshot is checked against the one the CMVP certificate covers, and the
# binary against the build setting.
FROM source AS builder-fips
ENV GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"
# fips-listener-tls.patch (this target only) changes the TLS listener management
# serves from HttpConfig.CertFile and CertKey (loadTLSConfig,
# management/internals/server/boot.go: the HTTP and gRPC listener and the
# legacy gRPC port 33073). Key exchange (ADR 1305 decision 1): SecP256r1MLKEM768,
# P-256, P-384. The certificate and key are read again when a file changes.
# With GOAT_TLS_CLIENT_CA_FILE and GOAT_TLS_CLIENT_SPIFFE_IDS both set: TLS 1.3,
# a client certificate chaining to that bundle (read again when it changes) and
# carrying one listed SPIFFE ID as its only URI SAN; one without the other
# refuses start, and so do both with no CertFile and CertKey listener (checked
# when the management command starts, management/cmd/management.go). Unset, no
# client certificate is asked for, as upstream.
# tests/fips-probe.sh checks each part on the image.
RUN git apply --verbose /build/patches/fips-listener-tls.patch
RUN CGO_ENABLED=1 go test -count=1 -run '^TestServiceUser' ./management/cmd/ \
 && CGO_ENABLED=1 go test -count=1 -run '^TestGoatTLS' ./management/internals/server/
RUN CGO_ENABLED=1 GOOS=linux \
    go build -trimpath -ldflags "-s -w" -o /build/netbird-mgmt ./management \
 && go version -m /build/netbird-mgmt | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

# --- Stage 2: minimal runtime (matches upstream management/Dockerfile) ---
FROM ubuntu:26.04@sha256:6a06111c3b0a8600feadb270aec771dc239bf407b25625f93f44ab00e11f4d3c AS runtime-base
# Same-release security fixes; preserve the application and its module graph.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       ca-certificates \
       apt=3.2.1ubuntu0.1 \
       libapt-pkg7.0=3.2.1ubuntu0.1 \
       libpcre2-8-0=10.46-1ubuntu0.1 \
    && rm -rf /var/lib/apt/lists/*

# No deployment CA is baked into this image: each goatnet supplies its own
# internal CA at run time. ops/compose/mgmt-host mounts the files listed in
# netbird_mgmt_trust_certs at /etc/netbird/trust and adds it to SSL_CERT_DIR.
RUN update-ca-certificates

COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint.sh

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["management", "--log-file", "console"]

# --- Target fips: netbird-mgmt-fips ------------------------------------------
# GODEBUG=fips140=on runs the module in approved mode: TLS negotiates only
# approved versions, suites and key exchanges (tests/fips-probe.sh proves it).
# Management cannot run under `only`: github.com/rs/xid v1.3.0 hashes the
# machine ID with MD5 when the package loads (id.go:126, request IDs), and
# `only` stops the process there. Under `on` two more uses stay outside
# approved mode: store fields are sealed with AES-GCM under a nonce the caller
# draws (util/crypt/crypt.go), and messages to peers are sealed with NaCl box
# from golang.org/x/crypto (encryption/encryption.go), keyed by the peers'
# WireGuard keys inside the TLS hop. The design document's section 5 records this.
FROM runtime-base AS fips
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
ENV GODEBUG=fips140=on
COPY --from=builder-fips /build/netbird-mgmt /usr/local/bin/netbird-mgmt

# --- Final stage: netbird-mgmt, the fleet image (the default target) ---------
FROM runtime-base AS runtime
COPY --from=builder /build/netbird-mgmt /usr/local/bin/netbird-mgmt
