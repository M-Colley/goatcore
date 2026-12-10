# syntax=docker/dockerfile:1.7
#
# Multi-arch Docker build for signal-server.
# Built by .github/workflows/signal-server.yml for linux/amd64 + linux/arm64.
# Buildx sets BUILDPLATFORM (native builder arch) and TARGETPLATFORM/OS/ARCH
# (the arch we're producing). We run Go on the native builder and
# cross-compile — much faster than emulating the whole build under QEMU.

FROM --platform=$BUILDPLATFORM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends protobuf-compiler \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

# Cache go modules before copying source.
COPY go.mod go.sum ./
RUN go mod download

# Protoc plugins (pinned).
RUN go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.34.2 \
    && go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.5.1
ENV PATH="/go/bin:${PATH}"

COPY proto ./proto
COPY cmd ./cmd
COPY internal ./internal

# Generate Go bindings from the proto contracts.
RUN protoc -I proto \
        --go_out=. --go_opt=module=github.com/usareur-af/goatcore/signal-server \
        --go-grpc_out=. --go-grpc_opt=module=github.com/usareur-af/goatcore/signal-server \
        proto/signalexchange.proto proto/federation.proto

# The Go Cryptographic Module, FIPS 140-3 validated (CMVP certificate 5247,
# module v1.0.0-c2097c7c): GOFIPS140 links the frozen module snapshot that
# ships with the toolchain (lib/fips140/) in place of the toolchain's own
# crypto tree. The snapshot is checked against the one the certificate covers,
# and the binary against the build setting. Row 8 of
# docs/design/validated-encryption-every-hop.md (ADR 1302).
ENV GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"

ARG TARGETOS
ARG TARGETARCH
RUN CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH \
    go build -trimpath -ldflags='-s -w' -o /out/signal-server ./cmd/signal-server \
 && go version -m /out/signal-server | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

FROM gcr.io/distroless/static-debian12:nonroot
# fips140=only: every cryptographic call goes through the module in approved
# mode, and a call outside it fails. signal-server uses SHA-256 and a
# constant-time compare; it serves no TLS itself (Traefik terminates it).
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
ENV GODEBUG=fips140=only
COPY --from=builder /out/signal-server /signal-server
USER nonroot:nonroot
EXPOSE 10000 9090
ENTRYPOINT ["/signal-server"]
