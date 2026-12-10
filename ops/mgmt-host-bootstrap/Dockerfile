# Multi-stage build for the mgmt-host-bootstrap CLI.
# Per ADR 0410. Bases are the go-build and runtime-static roles (ADR 1220).
#
# Multi-arch via docker buildx: TARGETARCH/TARGETOS are populated by the
# buildx driver per `--platform=linux/amd64` or `--platform=linux/arm64`.
# Default to amd64 when neither is set (plain `docker build` on host arch).

# The runtime base is a build argument named for its role; the default is
# the public image in ops/base-images/ (docs/design/base-images.md). The
# build stage is golang 1.26.11, the toolchain that carries the Go
# Cryptographic Module snapshot GOFIPS140 names.
ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:fc42af33e643f20d08baf03cddcc1c02ba57052dfb02edb0d79f3fc47bcea8d9

FROM --platform=$BUILDPLATFORM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS build
ARG TARGETARCH
ARG TARGETOS=linux
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
# The Go Cryptographic Module v1.0.0 (CMVP certificate 5247); fips.go sets fips140=only.
ENV GOFIPS140=v1.0.0-c2097c7c
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH:-amd64} \
    go build -trimpath -ldflags="-s -w" \
    -o /out/mgmt-host-bootstrap .

FROM ${BASE_RUNTIME_STATIC}
COPY --from=build /out/mgmt-host-bootstrap /usr/local/bin/mgmt-host-bootstrap
ENTRYPOINT ["/usr/local/bin/mgmt-host-bootstrap"]
