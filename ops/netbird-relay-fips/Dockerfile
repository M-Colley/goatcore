# NetBird relay built on the Go Cryptographic Module, FIPS 140-3 validated
# (CMVP certificate 5247, module v1.0.0-c2097c7c), in place of the upstream
# netbirdio/relay image.
#
# Design: docs/design/validated-encryption-every-hop.md, row 8.
# Decisions: docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md,
# docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md
#
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that
#                              ships with the Go toolchain (lib/fips140/), not the
#                              toolchain's own crypto tree.
#   GODEBUG=fips140=on         runs the module in approved mode: TLS negotiates
#                              only approved versions, suites and key exchanges.
#                              The relay cannot run under `only`: its WebSocket
#                              listener answers each handshake with
#                              Sec-WebSocket-Accept, the SHA-1 hash RFC 6455
#                              section 4.2.2 requires (github.com/coder/websocket
#                              v1.8.15, accept.go), and `only` refuses SHA-1, so
#                              no peer connects over WebSocket. The hash proves
#                              the server read the handshake; it is not a key or
#                              a signature. The design document's section 5
#                              records this.
#
# Target `test` runs upstream's relay and relay-client tests on the module under
# fips140=on: peers through an in-process relay over WebSocket and QUIC, with
# HMAC authentication. netbird-relay-fips-image.yml builds it before the image.
#
# Source is the upstream release tag v0.85.0, checked against its commit, the
# tree ops/netbird/Dockerfile builds management from. Built as upstream's
# .goreleaser.yaml builds netbird-relay: without cgo, from ./relay, with the
# version stamped. The relay terminates its peers' TLS itself, WebSocket over
# TCP and QUIC on one port, from the certificate and key it is given.
#
# Key exchange (ADR 1305 decision 1): upstream v0.85.0 sets no group list, so
# under fips140 Go 1.26 would accept X25519MLKEM768 and a FIPS client offering
# it first would end on it. listener-tls-groups.patch limits the listener to
# SecP256r1MLKEM768, P-256 and P-384; the QUIC listener clones the same config.
# A client listing SecP256r1MLKEM768 ends on it (after a HelloRetryRequest when
# its first key share is another group); a client without it ends on P-256 or
# P-384; a client offering only X25519MLKEM768 or X25519 is refused.
# tests/probe.sh checks each case on the TCP listener and on QUIC.
#
# Entrypoint, user (root, to read the host's Let's Encrypt key) and NB_LOG_FILE
# are the upstream image's, so ops/ansible/relay-server.yml runs this image
# with the same arguments.

ARG NETBIRD_TAG=v0.85.0
ARG NETBIRD_COMMIT=1cbd780bbed539a0e8bd2f62b201110f9f81ba8c

# Runtime base through the runtime-static role (ops/base-images/, ADR 1220).
ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:fc42af33e643f20d08baf03cddcc1c02ba57052dfb02edb0d79f3fc47bcea8d9

# The Go build stage is the upstream golang image, not the go-build role: the
# Chainguard Go image carries no lib/fips140 snapshots, so GOFIPS140 cannot
# select the validated module there.
FROM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS build
ARG NETBIRD_TAG
ARG NETBIRD_COMMIT
ENV CGO_ENABLED=0 \
    GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local \
    GOFLAGS=-trimpath
# Refuse a toolchain whose validated snapshot is missing or differs from the
# one the CMVP certificate covers.
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"
WORKDIR /src
COPY listener-tls-groups.patch /tmp/
# git apply stops the build when the patch does not apply cleanly.
RUN git clone --quiet --depth 1 --branch "${NETBIRD_TAG}" https://github.com/netbirdio/netbird.git . \
 && test "$(git rev-parse 'HEAD^{commit}')" = "${NETBIRD_COMMIT}" \
 && git apply /tmp/listener-tls-groups.patch \
 && grep -q 'tls.SecP256r1MLKEM768,' relay/cmd/root.go \
 && go mod download

FROM build AS test
RUN GODEBUG=fips140=on go test -count=1 -timeout 8m ./relay/... ./shared/relay/... \
 && touch /tests-passed

# Target `probe-client` is tests/probe.sh's TLS client (tests/relaygroup), built
# in this source tree so its quic-go and ALPN are the relay's own. Not shipped.
FROM build AS probe-client
COPY tests/relaygroup/main.go /src/goatprobe/relaygroup/main.go
RUN go build -o /usr/local/bin/relaygroup ./goatprobe/relaygroup \
 && go version -m /usr/local/bin/relaygroup | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

FROM build AS relay-build
ARG NETBIRD_TAG
ARG NETBIRD_COMMIT
RUN test -n "${NETBIRD_TAG}" && test -n "${NETBIRD_COMMIT}" \
 && go build \
      -ldflags "-s -w -X github.com/netbirdio/netbird/version.version=${NETBIRD_TAG#v} -X main.commit=${NETBIRD_COMMIT}" \
      -o /out/netbird-relay ./relay \
 && go version -m /out/netbird-relay | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

FROM ${BASE_RUNTIME_STATIC} AS relay
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
ENV GODEBUG=fips140=on \
    NB_LOG_FILE=console
COPY --from=relay-build --chmod=755 /out/netbird-relay /go/bin/netbird-relay
USER 0:0
ENTRYPOINT ["/go/bin/netbird-relay"]
