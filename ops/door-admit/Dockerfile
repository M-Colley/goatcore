# door-admit: the admission check behind an external service's sign-in door (ADR 1254).
#
# Cryptography (ADR 1302; docs/design/validated-encryption-every-hop.md, door-admit row):
#   GOFIPS140=v1.0.0-c2097c7c  links the frozen, validated module snapshot that ships
#                              with the Go toolchain (lib/fips140/): Go Cryptographic
#                              Module v1.0.0, CMVP certificate 5247.
#   GODEBUG=fips140=only       runs the module in approved mode and makes any
#                              non-approved algorithm fail.
# door-admit logs the module state at start ("goat FIPS"); tests/fips-probe.sh reads
# it from the running image.
#
# Standard library only: no go.sum.

ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:9616212efb30553fb3426d2ce6dc82ff0c0199b209052683a76401331b654b80

FROM golang:1.26.12-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS build
WORKDIR /src
COPY go.mod *.go ./
ENV CGO_ENABLED=0 \
    GOFIPS140=v1.0.0-c2097c7c
RUN test "$(cat "$(go env GOROOT)/lib/fips140/certified.txt")" = "$GOFIPS140"
RUN go build -trimpath -ldflags="-s -w" -o /door-admit . \
 && go version -m /door-admit | grep -qx "	build	GOFIPS140=$GOFIPS140"

FROM ${BASE_RUNTIME_STATIC}
LABEL io.goat.fips140.module="Go Cryptographic Module v1.0.0-c2097c7c" \
      io.goat.fips140.cmvp="5247"
ENV GODEBUG=fips140=only
USER 65532:65532
COPY --from=build /door-admit /usr/local/bin/door-admit
EXPOSE 8443
ENTRYPOINT ["/usr/local/bin/door-admit"]
