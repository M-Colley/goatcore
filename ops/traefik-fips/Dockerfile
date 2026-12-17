# Traefik built on the Go Cryptographic Module, FIPS 140-3 validated (CMVP
# certificate 5247, module v1.0.0-c2097c7c), in place of the upstream traefik
# image.
#
# Design: docs/design/validated-encryption-every-hop.md, row 8.
# Decision: docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md
#
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that
#                              ships with the Go toolchain (lib/fips140/), not the
#                              toolchain's own crypto tree.
#   fips140=only               runs the module in approved mode and makes every
#                              non-approved call in the standard library's crypto
#                              fail instead of going ahead. TLS negotiates only
#                              approved versions, suites and key exchanges. It is
#                              the binary's built-in default (a godebug line in
#                              go.mod, so DefaultGODEBUG in its build info), not
#                              an image ENV: a GODEBUG in Compose replaces an ENV,
#                              but Go applies GODEBUG one key at a time, so
#                              GODEBUG=multipathtcp=0 keeps fips140=only. Only a
#                              GODEBUG that names fips140 changes it, so no
#                              compose file sets fips140.
#                              The probe (tests/probe.sh) proves it at runtime.
#
# Source is the upstream release's source archive, checked by its SHA-256:
# Traefik v3.7.16 (tag commit af6d927c51191ae1df104aaf907793386b816c28), the
# version ops/ansible/roles/traefik/defaults/main.yml runs. The archive carries
# the built dashboard (webui/static), which the binary embeds, so the build
# needs no Node stage. Traefik builds without cgo upstream, so the whole binary
# is the one Go toolchain build. Its go.mod declares go 1.26.0, so the
# compatibility settings default to Go 1.26's, with tlssecpmlkem on.
#
# The runtime keeps the upstream image's layout: the binary at
# /usr/local/bin/traefik, /entrypoint.sh in front of it, port 80, run as root
# (the entry points bind ports below 1024), CA certificates and tzdata.

# Runtime base through the runtime-shell role (ops/base-images/, ADR 1220).
ARG BASE_RUNTIME_SHELL=cgr.dev/chainguard/wolfi-base:latest@sha256:349d1adbd25aa286f696c7b98fecf82e61949dffb6bc10f408958125ef678464

# The Go build stage is the upstream golang image, not the go-build role: the
# Chainguard Go image carries no lib/fips140 snapshots, so GOFIPS140 cannot
# select the validated module there.
FROM golang:1.26.12-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS build
ENV CGO_ENABLED=0 \
    GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local \
    GOFLAGS=-trimpath
# Refuse a toolchain whose validated snapshot is missing or differs from the
# one the CMVP certificate covers.
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"

ARG TRAEFIK_VERSION=v3.7.16
ARG TRAEFIK_CODENAME=cheddar
ARG TRAEFIK_SRC_SHA256=3143af8f5e5e624477d6a5ea2dbaae656c6bd0ed700af1de671be32dab06c173
WORKDIR /src
RUN curl -fsSL -o /tmp/traefik-src.tar.gz \
      "https://github.com/traefik/traefik/releases/download/${TRAEFIK_VERSION}/traefik-${TRAEFIK_VERSION}.src.tar.gz" \
 && echo "${TRAEFIK_SRC_SHA256}  /tmp/traefik-src.tar.gz" | sha256sum -c - \
 && tar -xzf /tmp/traefik-src.tar.gz -C /src \
 && rm /tmp/traefik-src.tar.gz \
 && test -f webui/static/index.html
RUN go mod edit -godebug=fips140=only
RUN go build \
      -ldflags "-s -w -X github.com/traefik/traefik/v3/pkg/version.Version=${TRAEFIK_VERSION} -X github.com/traefik/traefik/v3/pkg/version.Codename=${TRAEFIK_CODENAME}" \
      -o /out/traefik ./cmd/traefik \
 && go version -m /out/traefik | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c' \
 && go version -m /out/traefik | grep -qE '^	build	DefaultGODEBUG=(.*,)?fips140=only(,.*)?$'

FROM ${BASE_RUNTIME_SHELL}
RUN apk add --no-cache ca-certificates tzdata
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
COPY --from=build /out/traefik /usr/local/bin/traefik
COPY --chmod=0755 entrypoint.sh /entrypoint.sh
EXPOSE 80
ENTRYPOINT ["/entrypoint.sh"]
CMD ["traefik"]
