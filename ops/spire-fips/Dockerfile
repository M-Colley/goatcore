# SPIRE server and agent built on the Go Cryptographic Module, FIPS 140-3
# validated (CMVP certificate 5247, module v1.0.0-c2097c7c), in place of the
# upstream ghcr.io/spiffe/spire-server and spire-agent images.
#
# Design: docs/design/validated-encryption-every-hop.md, rows 6 and 8 and §7.2.
# Decisions: docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md,
# docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md
#
# Targets: `spire-server` and `spire-agent` (docker build --target spire-server ...).
#
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that
#                              ships with the Go toolchain (lib/fips140/), not the
#                              toolchain's own crypto tree.
#   GODEBUG=fips140=on         (server) runs the module in approved mode; TLS
#                              negotiates only approved versions, suites and key
#                              exchanges. The server cannot run under `only`: it
#                              computes each certificate's Subject Key Identifier
#                              as the SHA-1 hash of the public key (RFC 5280
#                              section 4.2.1.2, pkg/common/x509util/keyid.go),
#                              and `only` stops the process at its first CA
#                              signing. The design document's section 5 records
#                              this.
#   GODEBUG=fips140=only       (agent) runs the module in approved mode and makes
#                              every non-approved call in the standard library's
#                              crypto fail instead of going ahead.
#                              The probe (tests/probe.sh) proves each at runtime,
#                              through node attestation and SVID issuance.
#
# Source is the upstream release tag v1.11.2, checked against its commit, the
# version ops/pins/fleet-pins.yaml runs, with one patch (server-tls-groups.patch).
# Upstream builds v1.11.2 with Go 1.23.6; this builds it with Go 1.26.11, the first Go whose crypto/tls has
# SecP256r1MLKEM768. Upstream links with cgo only for the sqlite datastore
# (github.com/mattn/go-sqlite3). goat runs SPIRE on Postgres, so this builds
# without cgo: the whole binary is the one Go toolchain build, and the sqlite
# datastore is not available in these images.
# `go mod edit -godebug default=go1.26` drops the compatibility settings the
# go 1.23.6 go.mod would otherwise default to (among them tlsmlkem=0), and
# keeps tlssecpmlkem at its Go 1.26 default, on.
#
# Key exchange (ADR 1305 decision 5, step 1): SPIRE's server sets no group
# list on either of its TLS listeners, the agent API port
# (pkg/server/endpoints/endpoints.go, getTLSConfig) and the federation bundle
# endpoint (pkg/server/endpoints/bundle/server.go), nor does go-spiffe
# v2.5.0's tlsconfig, so a Go 1.26 build would accept Go's whole list,
# X25519MLKEM768 included, which the upstream build never accepted.
# server-tls-groups.patch sets the list on both listeners to
# SecP256r1MLKEM768, P-256, P-384, P-521 and X25519 (X25519 drops out under
# fips140). Go's server takes a post-quantum group first whenever the client
# lists one, so a client that lists SecP256r1MLKEM768, as Go's default FIPS
# list does, ends on it, and a classical-only client still connects. The
# agent keeps Go's own list; leaving X25519MLKEM768 out of it is step 2. An
# agent from the upstream image has no hybrid group in common with this
# server and ends on P-256, so server and agents move to these images
# together. The experimental `require_pq_kem` setting must stay off: it
# replaces the agent API list with x25519Kyber768Draft00, a draft group Go
# 1.26 does not have.
#
# Layout, users and entrypoints are the upstream images' (/opt/spire/bin,
# server as 1000:1000, agent as root), so the compose files and their
# healthchecks (ops/compose/mgmt-host/docker-compose.spire.yml), which call
# the binaries directly, run unchanged on these images.

# Runtime base through the runtime-static role (ops/base-images/, ADR 1220):
# no shell, as in the upstream images, which build FROM scratch.
ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:fc42af33e643f20d08baf03cddcc1c02ba57052dfb02edb0d79f3fc47bcea8d9

# The Go build stage is the upstream golang image, not the go-build role: the
# Chainguard Go image carries no lib/fips140 snapshots, so GOFIPS140 cannot
# select the validated module there.
FROM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS gobuild
ENV CGO_ENABLED=0 \
    GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local \
    GOFLAGS=-trimpath
# Refuse a toolchain whose validated snapshot is missing or differs from the
# one the CMVP certificate covers.
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"

FROM gobuild AS spire-build
ARG SPIRE_TAG=v1.11.2
ARG SPIRE_COMMIT=eaffdfae909c9508f77a54d42100c678140478fe
WORKDIR /src
COPY server-tls-groups.patch /tmp/server-tls-groups.patch
# git apply stops the build when the patch does not apply cleanly; the greps
# prove the group list is in both listeners' source that is built.
RUN git clone --quiet --depth 1 --branch "${SPIRE_TAG}" https://github.com/spiffe/spire.git . \
 && test "$(git rev-parse 'HEAD^{commit}')" = "${SPIRE_COMMIT}" \
 && git apply /tmp/server-tls-groups.patch \
 && grep -q 'spiffeTLSConfig.CurvePreferences = \[\]tls.CurveID{' pkg/server/endpoints/endpoints.go \
 && grep -q 'tlsConfig.CurvePreferences = \[\]tls.CurveID{' pkg/server/endpoints/bundle/server.go \
 && go mod edit -godebug default=go1.26
RUN go build \
      -ldflags "-s -w -X github.com/spiffe/spire/pkg/common/version.gittag=${SPIRE_TAG#v} -X github.com/spiffe/spire/pkg/common/version.githash=${SPIRE_COMMIT}" \
      -o /out/ ./cmd/spire-server ./cmd/spire-agent \
 && for b in spire-server spire-agent; do \
      go version -m "/out/$b" | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c' || exit 1; \
    done \
 && mkdir -p /layout/etc/spire/server /layout/run/spire/server/private \
      /layout/tmp/spire-server/private /layout/var/lib/spire/server \
      /layout/etc/spire/agent /layout/run/spire/agent/public \
      /layout/tmp/spire-agent/public /layout/var/lib/spire/agent

FROM ${BASE_RUNTIME_STATIC} AS runtime
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
WORKDIR /opt/spire

FROM runtime AS spire-server
ENV GODEBUG=fips140=on
COPY --from=spire-build --chown=1000:1000 --chmod=755 /out/spire-server /opt/spire/bin/spire-server
COPY --from=spire-build --chown=1000:1000 --chmod=755 /layout/etc/spire/server /etc/spire/server
COPY --from=spire-build --chown=1000:1000 --chmod=755 /layout/run/spire/server /run/spire/server
COPY --from=spire-build --chown=1000:1000 --chmod=755 /layout/tmp/spire-server /tmp/spire-server
COPY --from=spire-build --chown=1000:1000 --chmod=755 /layout/var/lib/spire/server /var/lib/spire/server
USER 1000:1000
EXPOSE 8081
ENTRYPOINT ["/opt/spire/bin/spire-server", "run"]

FROM runtime AS spire-agent
ENV GODEBUG=fips140=only
COPY --from=spire-build --chmod=755 /out/spire-agent /opt/spire/bin/spire-agent
COPY --from=spire-build --chmod=755 /layout/etc/spire/agent /etc/spire/agent
COPY --from=spire-build --chmod=755 /layout/run/spire/agent /run/spire/agent
COPY --from=spire-build --chmod=755 /layout/tmp/spire-agent /tmp/spire-agent
COPY --from=spire-build --chmod=755 /layout/var/lib/spire/agent /var/lib/spire/agent
USER 0:0
ENTRYPOINT ["/opt/spire/bin/spire-agent", "run"]
