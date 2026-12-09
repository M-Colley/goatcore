# oauth2-proxy built on the Go Cryptographic Module, FIPS 140-3 validated
# (CMVP certificate 5247, module v1.0.0-c2097c7c), in place of the upstream
# quay.io/oauth2-proxy/oauth2-proxy image.
#
# Design: docs/design/validated-encryption-every-hop.md, row 8 and §7.2.
# Decisions: docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md,
# docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md
#
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that
#                              ships with the Go toolchain (lib/fips140/), not the
#                              toolchain's own crypto tree.
#   GODEBUG=fips140=only       runs the module in approved mode and makes every
#                              non-approved call in the standard library's
#                              crypto fail instead of going ahead. Upstream
#                              v7.6.0 cannot run so; fips140-only.patch changes
#                              the two things that stop it:
#                              - go-redis v9.4.0 computes the SHA-1 of each Lua
#                                script at package initialisation (script.go,
#                                NewScript, called by bsm/redislock), the
#                                identifier Redis's EVALSHA takes. The patch
#                                computes it inside
#                                crypto/fips140.WithoutEnforcement, and nothing
#                                else.
#                              - the CSRF cookie and the session cookie are
#                                encrypted with AES in CFB mode
#                                (pkg/encryption/cipher.go, NewCFBCipher). The
#                                patch encrypts both with AES-GCM, and the GCM
#                                cipher draws its nonce through
#                                cipher.NewGCMWithRandomNonce, since `only`
#                                refuses cipher.NewGCM; the ciphertext layout
#                                (nonce, then ciphertext and tag) is unchanged.
#                              A cookie written by an image without the patch
#                              no longer decodes: its holder is asked to sign
#                              in again, once. The probe (tests/probe.sh) shows
#                              sign-in end to end under `only`, and that
#                              transition.
#
# Source is the upstream release tag v7.6.0, checked against its commit, the
# version every goatnet runs (ops/pins/fleet-pins.yaml), with four patches
# (server-tls-groups.patch, fips140-only.patch, upstream-mtls.patch,
# listener-mtls.patch). The dependencies are vendored
# so that the go-redis source the second patches is the source that is built. Upstream builds v7.6.0 with Go 1.21; this builds
# it with Go 1.26.11, the first Go whose crypto/tls has SecP256r1MLKEM768.
# Upstream builds without cgo too. `go mod edit -godebug default=go1.26` drops
# the compatibility settings the go 1.21 go.mod would otherwise default to
# (among them tlsmlkem=0), and keeps tlssecpmlkem at its Go 1.26 default, on.
#
# Key exchange (ADR 1305 decision 5, step 1): oauth2-proxy's HTTPS listener
# (pkg/http/server.go, setupTLSListener) sets no group list, so a Go 1.26
# build would accept Go's whole list, X25519MLKEM768 included, and a FIPS-mode
# client offering X25519MLKEM768 first would end on it.
# server-tls-groups.patch limits the listener to SecP256r1MLKEM768, P-256,
# P-384, P-521 and X25519 (X25519 drops out under fips140). Its connection to
# the OIDC issuer keeps Go's own list.
#
# Mutual TLS to the upstream (ADR 1302 decisions 2 and 4, ADR 1305 decision 1):
# v7.6.0 has no client certificate, CA file or group list for an https
# upstream; it verifies the upstream's host name against the system roots.
# upstream-mtls.patch adds four options, set together or not at all:
#   --upstream-tls-cert-file / OAUTH2_PROXY_UPSTREAM_TLS_CERT_FILE  client X.509-SVID
#   --upstream-tls-key-file  / OAUTH2_PROXY_UPSTREAM_TLS_KEY_FILE   its key
#   --upstream-ca-file       / OAUTH2_PROXY_UPSTREAM_CA_FILE        SPIRE trust bundle
#   --upstream-spiffe-id     / OAUTH2_PROXY_UPSTREAM_SPIFFE_ID      the upstream's SPIFFE ID
# With them, the connection to the upstream (HTTP and WebSocket) is TLS 1.3,
# presents the SVID, accepts the upstream only if its certificate chains to
# the bundle and carries exactly that SPIFFE ID, and offers SecP256r1MLKEM768,
# P-256 and P-384, in that order. The SVID, key and bundle are read again when
# a file changes, so a rotated SVID needs no restart. Without them, the
# upstream connection is as upstream's.
#
# Mutual TLS on the listener (row 7, ADR 1305 decision 1): v7.6.0's HTTPS
# listener loads its certificate once and asks for no client certificate, and
# setting a certificate turns its HTTP listener off. listener-mtls.patch adds
# two options, set together or not at all:
#   --tls-client-ca-file   / OAUTH2_PROXY_TLS_CLIENT_CA_FILE     SPIRE trust bundle
#   --tls-client-spiffe-id / OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS  admitted client SPIFFE IDs, comma-separated
# They need --https-address, --tls-cert-file and --tls-key-file (the
# listener's X.509-SVID). With them, the HTTPS listener is TLS 1.3 only,
# accepts SecP256r1MLKEM768, P-256 and P-384, requires a client certificate
# that chains to the bundle and carries one of the IDs as its only URI SAN,
# and reads the SVID, key and bundle again when a file changes. The HTTP
# listener keeps running beside it until --http-address=- turns it off, so a
# front door moves to the mutual listener without a gap. Without them, the
# listener is as upstream's.
#
# Layout and entrypoint are the upstream image's (/bin/oauth2-proxy, the empty
# /etc/ssl/private/jwt_signing_key.pem, user 65532, no shell), so the compose
# files, which pass flags to the entrypoint and run no exec healthcheck, run
# unchanged on this image.

# Runtime base through the runtime-static role (ops/base-images/, ADR 1220):
# no shell, as in the upstream image, which is distroless static.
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

FROM gobuild AS oauth2-proxy-build
ARG OAUTH2_PROXY_TAG=v7.6.0
ARG OAUTH2_PROXY_COMMIT=7af1e42788e599c2e05f0e66211c33c33287c0dc
WORKDIR /src
COPY server-tls-groups.patch fips140-only.patch upstream-mtls.patch listener-mtls.patch /tmp/
# git apply stops the build when a patch does not apply cleanly; the greps
# prove the group list, the GCM cookie cipher, the go-redis change and the
# upstream mutual-TLS hook on both transports and the listener's mutual-TLS
# hook are in the source that is built, and that the vendored go-redis is the version the
# patch was written against.
RUN git clone --quiet --depth 1 --branch "${OAUTH2_PROXY_TAG}" https://github.com/oauth2-proxy/oauth2-proxy.git . \
 && test "$(git rev-parse 'HEAD^{commit}')" = "${OAUTH2_PROXY_COMMIT}" \
 && go mod edit -godebug default=go1.26 \
 && go mod vendor \
 && grep -qx '# github.com/redis/go-redis/v9 v9.4.0' vendor/modules.txt \
 && git apply /tmp/server-tls-groups.patch /tmp/fips140-only.patch /tmp/upstream-mtls.patch /tmp/listener-mtls.patch \
 && grep -q 'CurvePreferences: \[\]tls.CurveID{' pkg/http/server.go \
 && grep -q 'cipher.NewGCMWithRandomNonce' pkg/encryption/cipher.go \
 && ! grep -rq 'NewCFBCipher(' pkg/sessions pkg/cookies \
 && grep -q 'fips140.WithoutEnforcement' vendor/github.com/redis/go-redis/v9/script.go \
 && test "$(grep -c 'configureSPIFFETLS(transport, upstream)' pkg/upstream/http.go)" = 2 \
 && grep -q 'tls.SecP256r1MLKEM768, tls.CurveP256, tls.CurveP384}' pkg/upstream/spiffe_tls.go \
 && grep -q 'files.configure(config)' pkg/http/server.go \
 && grep -q 'var listenerCurves = \[\]tls.CurveID{tls.SecP256r1MLKEM768, tls.CurveP256, tls.CurveP384}' pkg/http/spiffe_listener.go \
 && grep -q 'c.ClientAuth = tls.RequireAnyClientCert' pkg/http/spiffe_listener.go
# The patches' own tests, in approved mode. Upstream: the SVID presented, the
# group and the client's offer, another SPIFFE ID and another bundle refused,
# a rotated SVID used. Listener: listed clients admitted on SecP256r1MLKEM768;
# no certificate, another SPIFFE ID, another CA, X25519MLKEM768 alone and
# TLS 1.2 refused; rotated SVID and bundle used; partial options refused at
# start; the HTTP listener kept beside it.
RUN GODEBUG=fips140=only go test -mod=vendor -count=1 -run '^TestSPIFFETLS' ./pkg/upstream/ \
 && GODEBUG=fips140=only go test -mod=vendor -count=1 -run '^TestListenerSPIFFE' ./pkg/http/ ./pkg/apis/options/
RUN go build -mod=vendor \
      -ldflags "-s -w -X main.VERSION=${OAUTH2_PROXY_TAG}" \
      -o /out/oauth2-proxy github.com/oauth2-proxy/oauth2-proxy/v7 \
 && go version -m /out/oauth2-proxy | grep -qx '	build	GOFIPS140=v1.0.0-c2097c7c' \
 && touch /out/jwt_signing_key.pem

FROM ${BASE_RUNTIME_STATIC} AS oauth2-proxy
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
ENV GODEBUG=fips140=only
COPY --from=oauth2-proxy-build --chmod=755 /out/oauth2-proxy /bin/oauth2-proxy
COPY --from=oauth2-proxy-build /out/jwt_signing_key.pem /etc/ssl/private/jwt_signing_key.pem
USER 65532:65532
ENTRYPOINT ["/bin/oauth2-proxy"]
