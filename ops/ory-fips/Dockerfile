# Ory Kratos and Hydra built on the Go Cryptographic Module, FIPS 140-3
# validated (CMVP certificate 5247, module v1.0.0-c2097c7c), in place of the
# upstream oryd/kratos and oryd/hydra images.
#
# Design: docs/design/validated-encryption-every-hop.md, row 1.
# Decision: docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md
#
# Targets: `kratos` and `hydra` (docker build --target kratos ...).
#
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that
#                              ships with the Go toolchain (lib/fips140/), not the
#                              toolchain's own crypto tree.
#   GODEBUG=fips140=on         runs the module in approved mode; TLS negotiates
#                              only approved versions, suites and key exchanges.
#                              `only` would also make every non-approved call in
#                              the standard library's crypto fail, and neither
#                              program works under it. Kratos v1.3.1 serves but
#                              cannot check an authenticator-app code, which
#                              RFC 6238 computes with HMAC-SHA-1; `only` panics
#                              on SHA-1.
#                              Hydra v2.3.0 encrypts its stored signing keys with
#                              AES-GCM under a nonce it chooses itself
#                              (aead/aesgcm.go), which `only` refuses. The design
#                              document's section 5 records both.
#                              The probe (tests/probe.sh) proves each at runtime.
#
# Source is the upstream release tag, checked against its commit: Kratos v1.3.1
# and Hydra v2.3.0, the versions ops/ansible/roles/ory/defaults/main.yml runs.
# The sqlite build tag is left out: goat runs both on Postgres, and without it
# the binary needs no cgo, so the whole binary is the one Go toolchain build.
# `go mod edit -godebug default=go1.26` drops the compatibility settings an old
# go.mod would otherwise default to (TLS SHA-1 signatures, 3DES, RSA keys under
# 1024 bits), and keeps tlssecpmlkem at its Go 1.26 default, on.
#
# Key exchange (ADR 1305 decision 5, step 1): tls_groups.go is compiled into
# each main package. Both programs serve TLS through github.com/ory/graceful,
# which limits the server to P-256 and X25519 (P-256 alone under fips140);
# the file adds SecP256r1MLKEM768 beside them. Go's server takes a
# post-quantum group first whenever the client lists one, so a FIPS client
# offering SecP256r1MLKEM768 ends on it on all four ports, and a P-256-only
# client still connects. The probe asserts both.

# Database password (dsn_password.go, compiled into each main package): in
# FIPS mode both programs refuse to start when the Postgres password in DSN is
# shorter than 14 bytes. SCRAM-SHA-256 uses it as an HMAC key, and the module
# approves HMAC keys of 112 bits or more; without the check both programs go
# ahead outside approved use (under fips140=only crypto/hmac would panic at the
# first connection).

# Client certificates (row 7; client_auth.go and client_auth_hook.go, compiled
# into each main package): with GOAT_TLS_CLIENT_CA_FILE and
# GOAT_TLS_CLIENT_SPIFFE_IDS both set, every TLS listener requires a client
# certificate that chains to the bundle and carries exactly one URI SAN, a
# listed SPIFFE ID; with neither set nothing changes; one without the other
# refuses start. Neither program has a hook for it, so graceful-patch.sh gives
# github.com/ory/graceful's WithDefaults, which builds every server of both, a
# call to graceful.AfterDefaults: a patched copy of the module the program
# requires, named by go mod edit -replace (and so in the binary's build
# information), without changing either program's source.

# Runtime base through the runtime-shell role (ops/base-images/, ADR 1220).
ARG BASE_RUNTIME_SHELL=cgr.dev/chainguard/wolfi-base:latest@sha256:349d1adbd25aa286f696c7b98fecf82e61949dffb6bc10f408958125ef678464

# The Go build stage is the upstream golang image, not the go-build role: the
# Chainguard Go image carries no lib/fips140 snapshots, so GOFIPS140 cannot
# select the validated module there.
FROM golang:1.26.12-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS gobuild
ENV CGO_ENABLED=0 \
    GOFIPS140=v1.0.0-c2097c7c \
    GOTOOLCHAIN=local \
    GOFLAGS=-trimpath
# Refuse a toolchain whose validated snapshot is missing or differs from the
# one the CMVP certificate covers.
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "v1.0.0-c2097c7c"

# dsn_password.go, compiled into both binaries, is unit-tested first; each
# build stage takes the file from here, so no image builds without the test.
FROM gobuild AS dsn-test
WORKDIR /t
COPY dsn_password.go tests/dsnpassword/main_test.go ./
RUN go mod init goat.example/dsntest \
 && go vet . \
 && go test -count=1 .

# client_auth.go likewise, in FIPS mode as the images run it.
FROM gobuild AS client-auth-test
WORKDIR /t
COPY client_auth.go tests/clientauth/main_test.go ./
RUN go mod init goat.example/clientauthtest \
 && go vet . \
 && go test -count=1 . \
 && GODEBUG=fips140=only go test -count=1 .

FROM gobuild AS kratos-build
ARG KRATOS_TAG=v1.3.1
ARG KRATOS_COMMIT=36e624c716e45ab405599c71b42c384dd45bdfbb
WORKDIR /src
RUN git clone --quiet --depth 1 --branch "${KRATOS_TAG}" https://github.com/ory/kratos.git . \
 && test "$(git rev-parse 'HEAD^{commit}')" = "${KRATOS_COMMIT}" \
 && go mod edit -godebug default=go1.26
COPY passwordpolicy /src/internal/passwordpolicy
COPY passwordpolicy.patch /tmp/passwordpolicy.patch
# Verify both patched files byte for byte, including the insertion sites.
RUN git apply --unidiff-zero /tmp/passwordpolicy.patch \
 && test "$(sha256sum identity/handler_import.go)" = "ae914386cb2e5074291579451d3a432a1522922a178835b9897c0cebebb38109  identity/handler_import.go" \
 && test "$(sha256sum selfservice/strategy/password/validator.go)" = "b3d82cffbb4a19b906828edbbbeee8844a9a6e09d0c3c142a24200e461e42cf6  selfservice/strategy/password/validator.go" \
 && GODEBUG=fips140=only go test ./internal/passwordpolicy
COPY tls_groups.go /src/goat_tls_groups.go
COPY --from=dsn-test /t/dsn_password.go /src/goat_dsn_password.go
COPY --from=client-auth-test /t/client_auth.go /src/goat_client_auth.go
COPY client_auth_hook.go /src/goat_client_auth_hook.go
COPY graceful_after_defaults.go graceful-patch.sh /goat-graceful-patch/
RUN sh /goat-graceful-patch/graceful-patch.sh /goat-graceful \
 && go build \
      -ldflags "-s -w -X github.com/ory/kratos/driver/config.Version=${KRATOS_TAG} -X github.com/ory/kratos/driver/config.Commit=${KRATOS_COMMIT}" \
      -o /out/kratos . \
 && go version -m /out/kratos | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

FROM gobuild AS hydra-build
ARG HYDRA_TAG=v2.3.0
ARG HYDRA_COMMIT=ee8c339ddada3a42529c0416897abc32bad03bbb
WORKDIR /src
RUN git clone --quiet --depth 1 --branch "${HYDRA_TAG}" https://github.com/ory/hydra.git . \
 && test "$(git rev-parse 'HEAD^{commit}')" = "${HYDRA_COMMIT}" \
 && go mod edit -godebug default=go1.26
COPY tls_groups.go /src/goat_tls_groups.go
COPY --from=dsn-test /t/dsn_password.go /src/goat_dsn_password.go
COPY --from=client-auth-test /t/client_auth.go /src/goat_client_auth.go
COPY client_auth_hook.go /src/goat_client_auth_hook.go
COPY graceful_after_defaults.go graceful-patch.sh /goat-graceful-patch/
RUN sh /goat-graceful-patch/graceful-patch.sh /goat-graceful \
 && go build \
      -ldflags "-s -w -X github.com/ory/hydra/v2/driver/config.Version=${HYDRA_TAG} -X github.com/ory/hydra/v2/driver/config.Commit=${HYDRA_COMMIT}" \
      -o /out/hydra . \
 && go version -m /out/hydra | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c'

# The runtime carries a shell and wget because the compose healthchecks
# (ops/compose/mgmt-host/docker-compose.ory.yml) run wget inside the
# container, as they do against the upstream Alpine images. The base has no
# busybox wget applet, so this is GNU wget: its --spider sends HEAD, which
# /health/ready refuses, so the healthchecks send a GET (`-O /dev/null`).
FROM ${BASE_RUNTIME_SHELL} AS runtime
RUN apk add --no-cache wget
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
USER 65532:65532

FROM runtime AS kratos
ENV GODEBUG=fips140=on
COPY --from=kratos-build /out/kratos /usr/bin/kratos
EXPOSE 4433 4434
ENTRYPOINT ["kratos"]
CMD ["serve"]

FROM runtime AS hydra
ENV GODEBUG=fips140=on
COPY --from=hydra-build /out/hydra /usr/bin/hydra
EXPOSE 4444 4445
ENTRYPOINT ["hydra"]
CMD ["serve", "all"]
