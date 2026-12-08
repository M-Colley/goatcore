# Validated encryption on every hop

**Status:** designed, being built. Row 1 is built and measured: Kratos and Hydra images on the Go Cryptographic Module, with a probe that passes in CI; goatnets still run the upstream images until the deployment row moves their pins. Row 2 (the boundary host) is built, not yet deployed. The only component on a validated module in a running goatnet today is the data router's FIPS image (`ops/zenoh/pqc-image/Dockerfile.fips`). Decision record: [ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), which also holds the inventory of all 96 hops and their protection today.

Every hop between two goat services will be TLS, with both ends authenticated, on a FIPS 140-3 validated module. This applies on one machine as well as between machines. Each component lands in its own pull request, together with a probe that proves at runtime both the module and the TLS hop. Building runs alongside goatbuilder 1.0 and never takes a 1.0 slot. Validation and deployment are the first rows after 1.0 in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md).

## 1. Components, order and state

The components are built smallest first. Each row is one pull request. A row's state changes only in the pull request that makes its probe pass.

| # | Component | What changes | State |
|---|---|---|---|
| 1 | Sign-in: Ory Kratos and Hydra | `ops/ory-fips/Dockerfile` builds Kratos v1.3.1 and Hydra v2.3.0 from their upstream release commits with `GOFIPS140=v1.0.0-c2097c7c`, without cgo, published as `goat-ory-kratos-fips` and `goat-ory-hydra-fips` by `ory-fips-image.yml`. Kratos runs with `GODEBUG=fips140=only`, Hydra with `fips140=on` (§5). Key exchange ([ADR 1305](../adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) decision 5, step 1): both programs serve TLS through `github.com/ory/graceful`, which limits the server to P-256 and X25519, so P-256 alone under `fips140`; `ops/ory-fips/tls_groups.go`, compiled into each binary, adds SecP256r1MLKEM768 beside them on all four ports. `ops/ory-fips/tests/probe.sh` proves the module, TLS on all four ports, the key-exchange group, and sign-in end to end on amd64 and arm64: a client in FIPS mode (`ops/ory-fips/tests/tlsgroup/`, `GODEBUG=fips140=only`) ends on SecP256r1MLKEM768 when it offers it first, and also when it offers X25519MLKEM768 first and SecP256r1MLKEM768 second (the server's choice); offering P-256 only, it ends on P-256. Run against the upstream images it fails 24 checks, among them the group checks: there a FIPS client offering SecP256r1MLKEM768 ends on P-256. Not yet deployed: the role default, `canonical-set.yaml` and the compose fallbacks still name the upstream images, and move with the deployment row (§6) | built, measured |
| 2 | Boundary host | Every TLS endpoint it serves, and strongSwan, run on the host's OpenSSL FIPS provider; the host serves no Rust TLS, so AWS-LC does not apply here. Two role switches, both off until deployment: `simple_bn_monitor_tls` (both boundary monitors serve TLS 1.3 only and require a client certificate) and `simple_bn_fips` (the monitors start only on the FIPS provider; charon's `openssl` plugin runs in FIPS mode and supplies every algorithm charon registers, with the plugins that would supply ciphers, hashers, PRFs, DRBGs or the RNG outside it (`aesni`, `aes`, `sha1`, `sha2`, `md5`, `random` and others) not loaded, per [ADR 1263](../adr/1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) decision 8; proposals outside the FIPS Approved list are refused; the module's CMVP certificate is recorded). Probe: [`ops/simple-bn/fips-probe/probe.sh`](../../ops/simple-bn/fips-probe/probe.sh), job `fips` in `boundary-and-door.yml`, on OpenSSL 3.1.2's FIPS provider. Not on a validated module: the ESP data path, which the Linux kernel's XFRM crypto encrypts outside the OpenSSL module, not validated until a certified kernel is offered for the release; WireGuard (§4); and the Zenoh client in the fabric input mode (the PyPI `eclipse-zenoh` wheel), which no row covers yet | built |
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
| AWS-LC FIPS 3.1.0 (`aws-lc-fips-sys` 0.13.11; 0.13.13 carries AWS-LC FIPS 3.3.0 and 0.14.4 carries 4.2.0, versions no certificate names) | data router FIPS image | 5298 (dynamic), 5314 (static), as cited in `ops/zenoh/pqc-image/fips-probe/Cargo.toml:23-24` | in use |
| Go Cryptographic Module v1.0.0 (`GOFIPS140=v1.0.0-c2097c7c`, shipped with Go 1.24.8, 1.25.2 and 1.26) | rows 1, 3 (Go reference), 6, 8, 9 | 5247, active, validated 2026-04-27, sunset 2031-04-26 | in use by row 1's images (built, not deployed) |
| OpenSSL 3 FIPS provider at a validated version | rows 2 (strongSwan, boundary monitors), 5 (Postgres), nginx | 4985 for OpenSSL 3.1.2, the release row 2's probe builds; on a host, the certificate of the module installed there, recorded in the role (`simple_bn_fips_cmvp_certificate` for the boundary host) | built (row 2) |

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

## 7. Post-quantum key exchange on each hop

goat's position: every layer of goat moves to post-quantum cryptography, and goat keeps pace with industry by adopting open-source post-quantum capabilities as they ship. [ADR 1305](../adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) (Proposed) sets the rule for mutual-TLS hops: SecP256r1MLKEM768 negotiated inside the validated module, ML-KEM-1024 where CNSA 2.0 applies, X25519MLKEM768 only on a hop that makes no FIPS claim, and ECDH on P-256 inside the module, listed as not post-quantum, where the module has no ML-KEM.

### 7.1 Each layer

| Layer | Today | Next step | State |
|---|---|---|---|
| Data fabric links (Zenoh TLS) | X25519MLKEM768 offered first by the router images; a client without a hybrid group falls back to P-256 on the FIPS router image (X25519 is not offered in FIPS mode) and to X25519 on the non-FIPS image | SecP256r1MLKEM768 first on FIPS routers and goat's clients | X25519MLKEM768 in use; FIPS form designed |
| Grant-crypto envelopes | every goatnet writes suite `v1-ecdh-p256`; every reader (the Go reference, the Rust core, the C ABI and the Go, Python and TS bindings) opens suite `v2-x25519-mlkem768` (X-Wing); grant-keyd's writer wraps v2 for every member behind one setting, `grant_crypto_suite` (`v1-ecdh-p256` is the rollback value), and defaults to v2 when member hybrid key packages are on | publish members' hybrid key packages and run the v2 writer on each goatnet in turn | readers built; writer built, not yet deployed |
| Mesh tunnels (WireGuard) | X25519 key exchange; NetBird's ML-KEM pre-shared key not adopted | adopt at NetBird's first stable release with it ([ADR 1303](../adr/1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md)) | designed |
| Signatures and certificates | ECDSA P-256 (SPIRE, site CA) | ML-DSA (FIPS 204) on internal mutual-TLS hops once the validated module on both ends approves it, the TLS stack supports ML-DSA certificates and the issuer issues them | P-256 in use; ML-DSA designed |
| Symmetric encryption | AES-256-GCM in grant-crypto envelopes; AES-GCM suites in TLS 1.3 | none | in use |

### 7.2 Each hop on the security page map

Numbers follow the hop map on the goatdocs security page. "Measured" here means a handshake against the pinned image or package, not on a running goatnet.

| Hop | Key exchange today | Target | State |
|---|---|---|---|
| 1 Browser to front door | X25519MLKEM768 with current browsers: Traefik v3.7.16 (Go 1.26.10) with no group setting negotiates it by default, and also accepts SecP256r1MLKEM768 and SecP384r1MLKEM1024; X25519 for a client without a hybrid group (measured with an OpenSSL 3.5.5 client) | unchanged; the browser's end is not a validated module, so the hop makes no FIPS claim | in use, measured |
| 2 Front door to web services | none (plain HTTP) | TLS with SecP256r1MLKEM768 in Traefik's Go module; the backend's end depends on its library (rows 7 and 8) | designed |
| 3 Web services to database | none (no TLS) | TLS on the OpenSSL FIPS Provider 3.1.2, which has no ML-KEM: ECDH on P-256 in the module, not post-quantum, until a certified OpenSSL provider with ML-KEM is available (OpenSSL 3.5's is in CMVP review) | designed |
| 4 Program to data router | X25519MLKEM768 when the program offers it (`crates/panoscope-core/src/tls.rs` does); X25519 or P-256 otherwise | SecP256r1MLKEM768 on both ends, in the AWS-LC 3 Cryptographic Module (the FIPS image's rustls 0.23.43, `RUSTLS_FIPS_HOLD` in `ops/zenoh/pqc-image/Dockerfile.fips`, provides `SECP256R1MLKEM768`) | X25519MLKEM768 in use; target designed |
| 5 Router to router | X25519MLKEM768 (both ends run the router image) | SecP256r1MLKEM768 | X25519MLKEM768 in use; target designed |
| 6 Partner to edge router | X25519MLKEM768 when the partner offers it | SecP256r1MLKEM768 | X25519MLKEM768 in use; target designed |
| 7 Machine to machine, the mesh | WireGuard, X25519 | NetBird's ML-KEM pre-shared key (§7.1); not an approved key exchange, as WireGuard is not | designed |
| 8 Administrator to machine (SSH) | Ubuntu 24.04, OpenSSH 9.6p1: `sntrup761x25519-sha512@openssh.com` first by default. Ubuntu 26.04, OpenSSH 10.2p1: `mlkem768x25519-sha256` first by default. Both are hybrid post-quantum and neither is an approved key exchange (measured in the release images) | unchanged; SSH is outside ADR 1305 | in use, measured |
| Partner IPsec edge and boundary host (rows 2 and 13) | IKEv2 with classical groups | ECDH on P-256 in the OpenSSL FIPS Provider 3.1.2, not post-quantum, until a certified provider with ML-KEM | designed |

### 7.3 What each validated module provides

| Module | CMVP certificate | ML-KEM | ML-DSA | Hybrid TLS groups measured in FIPS mode |
|---|---|---|---|---|
| Go Cryptographic Module v1.0.0 | 5247 | yes | no | Go 1.26.11, `GODEBUG=fips140=only`: X25519MLKEM768 (the default), SecP256r1MLKEM768 and SecP384r1MLKEM1024 negotiate; X25519 alone is refused; P-256 negotiates |
| Go Cryptographic Module v1.26.0 | 5581 | yes | yes | as v1.0.0 |
| AWS-LC 3 Cryptographic Module (security policy version 3.1.0) | 5298 (dynamic), 5314 (static) | ML-KEM-512, 768, 1024 | no | rustls's FIPS provider offers X25519MLKEM768 first, marked `fips=true` (fips-probe) |
| AWS-LC 4 Cryptographic Module (security policy version 4.0.0) | 5595 (dynamic), 5596 (static) | yes | yes | not measured; no goat image uses it |
| OpenSSL FIPS Provider 3.1.2 | 4985 | no | no | none: no ML-KEM in the module |

A Go program in FIPS mode negotiates X25519MLKEM768 unless it sets its group list, so each Go hop under ADR 1305 sets SecP256r1MLKEM768 explicitly. In Go 1.26 the group list (`tls.Config.CurvePreferences`) chooses which groups are offered or accepted, not their order: Go puts X25519MLKEM768 ahead of SecP256r1MLKEM768 whenever both are in the list, and a server takes a post-quantum group ahead of a classical one whenever the client lists one. A Go end therefore prefers SecP256r1MLKEM768 only by leaving X25519MLKEM768 out of its list. The Ory images (row 1) never accepted X25519MLKEM768, so they prefer SecP256r1MLKEM768 at step 1; a Go server that accepts X25519MLKEM768 today keeps preferring it until step 3 removes it.
