# Build + run image for signal-federation-probe.
# Multi-arch via the runtime-static base (ADR 1220): no shell, no package
# manager in the runtime image. The build stage is the Go 1.26.12 toolchain
# image, which ships the Go Cryptographic Module v1.0.0 snapshot that
# GOFIPS140 names (lib/fips140/), as ops/goat-id-console/Dockerfile.
#
# The runtime base is a build argument named for its role; the default is
# the public image in ops/base-images/ (docs/design/base-images.md).
ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:9616212efb30553fb3426d2ce6dc82ff0c0199b209052683a76401331b654b80

FROM golang:1.26.12-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY main.go fips.go ./
# The Go Cryptographic Module v1.0.0 (CMVP certificate 5247); fips.go sets fips140=only.
ENV GOFIPS140=v1.0.0-c2097c7c
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /signal-federation-probe .

FROM ${BASE_RUNTIME_STATIC}
COPY --from=build /signal-federation-probe /signal-federation-probe
EXPOSE 9091
ENTRYPOINT ["/signal-federation-probe"]
