# advisory-watch: ADR 1340 decision 4. Run once per timer tick by the advisory-watch role.

# The static runtime base, pinned by digest as the other Go images pin it.
ARG BASE_RUNTIME_STATIC=cgr.dev/chainguard/static:latest@sha256:fc42af33e643f20d08baf03cddcc1c02ba57052dfb02edb0d79f3fc47bcea8d9

FROM golang:1.27.4-alpine@sha256:0a5f7fe796599ff487605987432e7619ae45beeb2fba4c2ce0b907879932aebf AS builder
ARG GOPROXY=https://proxy.golang.org,direct
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
# The Go Cryptographic Module v1.0.0 (CMVP certificate 5247); fips.go sets fips140=only.
ENV GOFIPS140=v1.0.0-c2097c7c
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/advisory-watch .

FROM ${BASE_RUNTIME_STATIC}
COPY --from=builder /out/advisory-watch /advisory-watch
USER 65532:65532
ENTRYPOINT ["/advisory-watch"]
