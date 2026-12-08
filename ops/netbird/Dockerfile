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

ARG NETBIRD_REF=1cbd780bbed539a0e8bd2f62b201110f9f81ba8c  # upstream v0.85.0

# --- Stage 1: build the patched binary natively ---
FROM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS builder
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

# The service-user command's own tests (goat ADR 1274), on this patched tree:
# an image whose bootstrap command breaks its rules is never built.
RUN CGO_ENABLED=1 go test -count=1 -run '^TestServiceUser' ./management/cmd/

# CGO=1 is mandatory — see header comment.
RUN CGO_ENABLED=1 GOOS=linux \
    go build -trimpath -ldflags "-s -w" -o /build/netbird-mgmt ./management

# --- Stage 2: minimal runtime (matches upstream management/Dockerfile) ---
FROM ubuntu:26.04@sha256:6a06111c3b0a8600feadb270aec771dc239bf407b25625f93f44ab00e11f4d3c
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

COPY --from=builder /build/netbird-mgmt /usr/local/bin/netbird-mgmt
COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint.sh

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["management", "--log-file", "console"]
