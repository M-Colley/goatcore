# Validated encryption on every hop

**Status:** designed, being built. Row 1 is built and measured: Kratos and Hydra images on the Go Cryptographic Module, with a probe that passes in CI; goatnets still run the upstream images until the deployment row moves their pins. The only component on a validated module in a running goatnet today is the data router's FIPS image (`ops/zenoh/pqc-image/Dockerfile.fips`). Decision record: [ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), which also holds the inventory of all 96 hops and their protection today.

Every hop between two goat services will be TLS, with both ends authenticated, on a FIPS 140-3 validated module. This applies on one machine as well as between machines. Each component lands in its own pull request, together with a probe that proves at runtime both the module and the TLS hop. Building runs alongside goatbuilder 1.0 and never takes a 1.0 slot. Validation and deployment are the first rows after 1.0 in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md).

## 1. Components, order and state

The components are built smallest first. Each row is one pull request. A row's state changes only in the pull request that makes its probe pass.

| # | Component | What changes | State |
|---|---|---|---|
| 1 | Sign-in: Ory Kratos and Hydra | `ops/ory-fips/Dockerfile` builds Kratos v1.3.1 and Hydra v2.3.0 from their upstream release commits with `GOFIPS140=v1.0.0-c2097c7c`, without cgo, published as `goat-ory-kratos-fips` and `goat-ory-hydra-fips` by `ory-fips-image.yml`. Kratos runs with `GODEBUG=fips140=only`, Hydra with `fips140=on` (§5). `ops/ory-fips/tests/probe.sh` proves the module, TLS on all four ports, and sign-in end to end on amd64 and arm64; run against the upstream images it fails 16 checks. Not yet deployed: the role default, `canonical-set.yaml` and the compose fallbacks still name the upstream images, and move with the deployment row (§6) | built, measured |
| 2 | Boundary host | Every TLS endpoint it serves runs on the same AWS-LC FIPS module as the data router. The boundary monitor serves TLS. strongSwan's `openssl` plugin runs against a validated OpenSSL FIPS provider ([ADR 1263](../adr/1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) decision 8). WireGuard stays and is listed as not approved (§4) | designed |
| 3 | grant-crypto | The Rust core, grant-keyd and the Go reference move to validated modules: Rust on `aws-lc-rs` with its `fips` feature, in place of RustCrypto and `ring`; Go built with `GOFIPS140`. ML-KEM for suite `v2-x25519-mlkem768` comes from the module only if ML-KEM is inside its validated boundary (§5) | designed |
| 4 | One `aws-lc-fips-sys` pin | The data router image (0.13.11, `ops/zenoh/pqc-image/Dockerfile.fips:50`), fips-probe (0.13.13, `ops/zenoh/pqc-image/fips-probe/Cargo.toml:34`, which in fact links 0.14.4 through `aws-lc-rs` 1.19.0) and grant-crypto share one pin. A build check refuses any second version | designed |
| 5 | Databases | `postgres-a` serves TLS on a validated OpenSSL FIPS provider; `pg_hba.conf` accepts only `hostssl ... clientcert=verify-full`. Every database client connects with `sslmode=verify-full` and a SPIFFE client certificate. Spock and streaming replication follow the same rule | designed |
| 6 | SPIRE on every site | The site playbooks deploy SPIRE, not only bring-up phases 9 and 13. It issues ec-p256 SPIFFE certificates to every workload with a hop, and gets a validated Go build (row 8) | designed |
| 7 | Front door to backends | Traefik verifies each backend's SPIFFE certificate through a `serversTransport`, and presents its own where the backend acts on identity. The same applies to every oauth2-proxy sidecar's upstream and to door-admit's upstream. ChaCha20-Poly1305 is removed from the front door's TLS options | designed |
| 8 | The other Go components | Traefik, oauth2-proxy, NetBird signal and management, SPIRE, and goat's own Go services (`signal-server/`, `ops/goat-id-console/`, `ops/goat-zenoh-portal/`) built with `GOFIPS140` | designed |
| 9 | Identity taken only from TLS or a signed token | Every backend that acts on identity handed to it by a front door accepts it only over mutual TLS from that front door, or verifies a signed token's signature against the issuer's keys before using any claim | designed |
| 10 | Application and monitoring hops | Application services to each other and to object storage, the data router's management interface, and every monitoring hop (scrapes, dashboard data sources, telemetry collection, alert delivery inside the goatnet): each becomes mutual TLS with SPIFFE certificates | designed |
| 11 | Defense in depth | Every compose service drops `NET_RAW`, and drops `ALL` where it can. Each service pair gets its own network, and the shared `mgmt` network is divided. blackbox and snitch are the named exceptions | designed |
| 12 | Pi base image (small computer) | [`ops/rpi-base-image/05-enable-fips.sh`](../../ops/rpi-base-image/05-enable-fips.sh) builds the OpenSSL FIPS Provider 3.1.2 from OpenSSL's release by its security policy and enforces it: the system's `openssl.cnf` loads only the `fips` and `base` providers, the default provider not at all, with `default_properties = fips=yes`; the module and its CMVP certificate (4985) are recorded in `/etc/goat/fips-module`. Probe: `goat-fips-check`, which the script installs and runs, and which the `small-computer` VM type runs again after the reboot (step `fips-enforced`): the module loaded, the default provider not, MD5 refused, a TLS 1.3 handshake through the module. CMVP 4985's tested environments are x86-64 and Apple M1; on a Pi the unmodified module runs on a platform the certificate does not list. Not on a validated module: the kernel's crypto (LUKS; `fips=1` on a stock kernel), dropbear in the initramfs, OpenSSH's own ed25519 code, and programs that carry their own crypto instead of calling the system's libcrypto | built |
| 13 | Partner IPsec edge (`goat-peering-edge`) | Today the role enables Ubuntu Pro `fips-updates`, which installs security fixes on top of the certified packages, so what runs is not the certified module: not validated. Ubuntu Pro's certified `fips` stream is not offered on 24.04 (certification pending; [`os-release-cadence.md`](os-release-cadence.md)). [ADR 1304](../adr/1304-the-partner-ipsec-edge-runs-strongswan-on-the-openssl-fips-provider-3-1-2-and-fips-updates-is-not-validated.md) (Proposed) puts strongSwan's key exchange and authentication on the OpenSSL FIPS Provider 3.1.2 (CMVP 4985), built from source and enforced, the module row 12 uses on the Pi; the kernel's ESP encryption is not validated until a certified kernel is offered for the release | designed |

## 2. The probe every row carries

Each pull request adds a probe under the component's `ops/` directory and runs it in that component's CI workflow. The probe has three parts, and all three must pass.

1. **The module is in FIPS mode inside the running process.** For a Go program, the process reports `crypto/fips140.Enabled()` as true. For upstream programs goat does not patch (Kratos, Hydra, Traefik), the probe reads the build setting `GOFIPS140` with `go version -m` and runs the binary with `GODEBUG=fips140=only`, so a non-approved call fails loudly. For Rust, `aws_lc_rs::try_fips_mode()` succeeds and the process prints a startup marker, as the data router prints `goat FIPS: AWS-LC FIPS module active`. For OpenSSL, the FIPS provider is listed as active and `default_properties = fips=yes` is in effect.
2. **The hop accepts an approved handshake.** A client offering TLS 1.3 with `TLS_AES_256_GCM_SHA384`, ECDHE P-256 and a valid SPIFFE client certificate connects, and the server certificate verifies against the site's SPIRE bundle.
3. **The hop refuses what it must refuse.** A client offering only `TLS_CHACHA20_POLY1305_SHA256` is refused, and on a mutual hop a client with no certificate is refused. For Postgres, a connection with `sslmode=disable` is refused, and `pg_stat_ssl` shows every connection with `ssl = t` and a client DN.

A component counts as validated only when its probe passes and the CMVP certificate of its module is recorded in §3.

## 3. Validated modules and their certificates

| Module | Used by | CMVP certificate | State |
|---|---|---|---|
| OpenSSL FIPS Provider 3.1.2 (built from OpenSSL's release, loaded by the system's OpenSSL 3.0 on Ubuntu 24.04 and 3.5 on 26.04) | row 12 (Pi base image) | 4985, active, sunset 2030-03-10; recorded on the machine in `/etc/goat/fips-module` | built (row 12) |
| AWS-LC FIPS 3.1.0 (`aws-lc-fips-sys` 0.13.x) | data router FIPS image | 5298 (dynamic), 5314 (static), as cited in `ops/zenoh/pqc-image/fips-probe/Cargo.toml:23-24` | in use |
| Go Cryptographic Module v1.0.0 (`GOFIPS140=v1.0.0-c2097c7c`, shipped with Go 1.24.8, 1.25.2 and 1.26) | rows 1, 3 (Go reference), 6, 8, 9 | 5247, active, validated 2026-04-27, sunset 2031-04-26 | in use by row 1's images (built, not deployed) |
| OpenSSL 3 FIPS provider at a validated version | rows 2 (strongSwan), 5 (Postgres), nginx | recorded by row 5's pull request | designed |

## 4. Hops not put on TLS, and what protects each

These hops are named so that no document counts them as validated encryption. Each row states what the hop carries, what protects it, and whether that protection is validated.

| Hop | Carries | Protection | Validated |
|---|---|---|---|
| The WireGuard mesh between machines; simple-bn stage 1 | every packet between machines | ChaCha20-Poly1305 and Curve25519, under [ADR 0607](../adr/0607-wireguard-fips-waiver.md)'s waiver. Every service hop inside it carries its own validated TLS | no |
| STUN on coturn | network addresses for connection setup; no service data | none | no |
| Mesh DNS and the relay's DNS | names and addresses; no service data | none | no |
| clevis to tang in the initramfs | the blinded key-recovery exchange that unlocks a disk | the tang protocol keeps the disk key off the wire; inside WireGuard | no |
| rathole carrier | the client's own TLS to the front door, untouched | Noise on the carrier; the TLS inside it | the payload, once row 7 lands; the carrier, no |
| Operator SSH | administrative sessions, service data in the fullest sense | OpenSSH | only on a host whose OpenSSH uses a validated OpenSSL FIPS provider; recorded per host class, and a host class without it is residual risk |

## 5. Questions a probe settles

- **Does each module accept the site CA's Ed25519 chain in approved mode?** ADR 0407's root and many of its leaves are Ed25519 (`docs/design/internal-tls-ca.md:30-38`). Until a probe shows each verifying module accepts that chain in approved mode, hops use SPIFFE certificates (ec-p256) and the site CA issues none for them.
- **Is ML-KEM inside the validated boundary of the AWS-LC module grant-crypto pins?** fips-probe asserts the key-exchange group `X25519MLKEM768(fips=true)` (`ops/zenoh/pqc-image/fips-probe/src/main.rs:99-103`), which covers the TLS key exchange. grant-crypto uses ML-KEM-768 as a standalone KEM inside X-Wing, combined with SHA3-256 (`ops/grant-crypto/WIRE-FORMAT.md:12-14`). Row 3 records whether the module's validated boundary includes that use, and if it does not, suite v2 is listed as not validated.
- **Which upstream Go programs run under `fips140=only`?** Each Go row records `only` or `on`, and the reason when it is `on`.
  - Kratos v1.3.1: `only`. Measured by row 1's probe: migrations, TLS, password login and session lookup all run.
  - Hydra v2.3.0: `on`. Under `only` Hydra cannot create its signing keys: it encrypts stored keys with AES-GCM under a nonce it picks itself (`aead/aesgcm.go`), and `only` refuses GCM with a caller-chosen nonce. With `on`, TLS still negotiates only approved versions, suites and key exchanges, which the probe shows. Two parts of Hydra are outside approved use: that AES-GCM construction, and XChaCha20-Poly1305 from `golang.org/x/crypto` for login and consent flow state, which is outside the module. A patch to `NewGCMWithRandomNonce`, whose output has the same layout, and AES-GCM for flow state would let Hydra run under `only`; it is designed, not built.
- **What computes the password hashes?** Kratos v1.3.1 hashes passwords with bcrypt (or Argon2), from `golang.org/x/crypto`. Neither is an approved algorithm, and both run outside the module; Kratos v1.3.1 offers no approved password hash (PBKDF2 it only verifies, for imported hashes). Moving password hashing into the module needs a Kratos release or patch that writes PBKDF2 hashes: designed, not built.
- **What does TLS on every same-machine hop cost on a small host?** Row 11's pull request measures CPU and latency on the smallest supported host class.

## 6. Sequencing against goatbuilder 1.0

Building rows 1 to 11 starts now. None of them is a 1.0 gate row, none takes a 1.0 critical-path slot, and none blocks a 1.0 merge. Two rows head the fast-follow list in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md):

- **Validation.** Every probe of §2 passes on the VM harness and on one standing goatnet.
- **Deployment.** Every goatnet in the pin table runs the validated builds and the TLS hops.
