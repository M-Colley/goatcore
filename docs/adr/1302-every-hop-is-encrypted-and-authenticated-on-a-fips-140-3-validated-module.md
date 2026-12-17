# ADR 1302 — Every hop is encrypted and authenticated on a FIPS 140-3 validated module, and WireGuard is not counted as validated encryption

| Field | Value |
|---|---|
| Status | Accepted (2026-12-07). Built in part and measured in part; the rest designed, not built. [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) holds the build, one pull request per component, and each row's state, including which goatnets run a built component. Validation and deployment of the rest follow goatbuilder 1.0, as the first rows of its fast-follow list |
| Date | 2026-12-07 |
| Repo scope | goat core: `ops/compose/`, `ops/ansible/roles/` (every role that starts a service), `ops/ansible/templates/traefik-acme/`, `ops/grant-crypto/`, `ops/simple-bn/`, `ops/zenoh/pqc-image/`, `ops/postgres/`; design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |
| Supersedes | — |
| Superseded by | [ADR 1323](1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md) (in part: same-machine hops, and the front door's hop to a backend that takes no identity from it) |
| Amends | [ADR 0103](0103-crypto-boundary-discipline.md) (validated cryptography is no longer confined to named boundaries: its rejected alternative "FIPS-validate every component" and its reviewer rule keeping TLS termination at Traefik give way to decisions 1 and 2 here), [ADR 0607](0607-wireguard-fips-waiver.md) (WireGuard stays the mesh layer and is no longer a compensating control for confidentiality between services), [ADR 0407](0407-internal-x509-ca-for-service-tls.md) (service-to-service mutual TLS, out of scope there, is in scope here; decision 4 says which authority issues hop certificates), [ADR 0814](0814-traefik-caddy-two-layer-proxy.md) (the hop behind the front door carries TLS) |
| Related | [ADR 0411](0411-ory-idp-mvp.md) (Ory), [ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) decision 8 (validated IPsec on the boundary host), [ADR 1094](1094-grant-keyed-payload-encryption.md) and [ADR 1106](1106-grant-crypto-sdk-and-endpoint-forward-secrecy.md) (grant-crypto), [ADR 1079](1079-zenoh-pqc-hybrid-tls.md) and [ADR 1086](1086-pqc-adoption-pattern.md) (post-quantum key exchange on TLS), [ADR 1140](1140-tls-issuer-of-record-public-ca-vs-sovereign-ca.md) (issuer of record), [ADR 1163](1163-per-visit-attribution-for-fenced-surfaces.md) (the doors) |

## TL;DR (for a layperson)

Every time one goat service talks to another, the conversation will be encrypted, and each side will prove who it is with a certificate. This holds even when both services sit on the same machine, and the encryption will run in cryptographic code that the US government has tested and certified (FIPS 140-3). Today most of these conversations inside a goatnet are not encrypted at all: the front door decrypts a visitor's request and hands it on as plain text, and every database connection is unencrypted. The private network that links goat's machines (WireGuard) stays, but its algorithms are not on the certified list, so it no longer counts as the protection. Had we kept the old rule (certified cryptography only at the edges), any program that got onto a machine could read the passwords, sessions and data passing between the services on it.

## Context

[ADR 0103](0103-crypto-boundary-discipline.md) placed validated cryptography at named boundaries (the partner edge, data at rest, key custody) and treated the WireGuard mesh as the protection inside a goatnet, under the waiver of [ADR 0607](0607-wireguard-fips-waiver.md). Inside a machine, nothing was required: Traefik ends TLS and passes plain HTTP to each service, and services reach Postgres without TLS. A goatnet that will be authorized for sensitive data cannot rest on that. Traffic on a Docker bridge is readable by any container on that bridge that holds `NET_RAW`, and by root on the host. WireGuard's algorithms (ChaCha20-Poly1305, Curve25519) are not FIPS-approved. Zero-trust guidance (NIST SP 800-207; the DoD Zero Trust Reference Architecture) expects every hop to be encrypted and both ends authenticated, wherever the hop runs.

Today exactly one component runs on a validated module: the data router's FIPS image (`ops/zenoh/pqc-image/Dockerfile.fips`, AWS-LC FIPS, CMVP certificates 5298 and 5314), which refuses to start outside FIPS mode. The sign-in service (Ory Kratos and Hydra, upstream images pinned in `ops/ansible/roles/ory/defaults/main.yml:3-4`), Traefik, oauth2-proxy, NetBird and SPIRE are stock Go builds, with no `GOFIPS140` anywhere in the tree. grant-crypto uses RustCrypto and `ring`. The boundary host serves no TLS and its strongSwan uses Ubuntu's OpenSSL, not a validated build. The inventory below lists all 96 hops a goatnet sets up and the protection each has today.

## Decision

1. **Every hop between two processes over a network socket is TLS, with both ends authenticated, on a FIPS 140-3 validated module.** "Every hop" includes hops on one machine and on one container network. A Unix socket inside one host (a SPIFFE helper to its SPIRE agent) is not a network hop. A hop counts as validated only when both ends run their TLS in a validated module in its approved mode, and the module's CMVP certificate number is recorded in the design doc. Only approved algorithms are offered: TLS 1.2 or 1.3, AES-GCM suites, ECDHE on P-256 or P-384 (or X25519MLKEM768 where the module's boundary covers it), and ECDSA P-256 or RSA signatures. ChaCha20-Poly1305 is removed from every TLS configuration, the front door's included.

2. **Traefik to each backend is TLS.** The backend presents a certificate, and Traefik verifies it against the issuing authority of decision 4 through a `serversTransport`. The hop is mutual (Traefik presents a client certificate and the backend verifies it) wherever the backend acts on identity it is handed. The same rule applies to every oauth2-proxy sidecar's upstream, to door-admit's upstream, and to every second-layer proxy.

3. **Every database connection is TLS with `sslmode=verify-full` and a client certificate, on the same machine or not.** The Postgres server enables TLS on a validated OpenSSL FIPS provider. `pg_hba.conf` accepts only `hostssl` with `clientcert=verify-full`, and rejects every `host` line that is not TLS. Logical (Spock) and streaming replication between servers follows the same rule. Each client connects as its own least-privileged database role.

4. **Certificates come from the site's SPIRE or the site CA, and every signature in a hop's chain uses an algorithm the verifying module approves.** Workload hops (service to service, service to database) use SPIFFE certificates from the site's SPIRE (ec-p256), so the identity on the hop is the workload's SPIFFE ID and rotation is automatic. The site CA ([ADR 0407](0407-internal-x509-ca-for-service-tls.md)) issues certificates only where SPIRE cannot run, and only once a probe has measured that each verifying module accepts its Ed25519 chain in approved mode. Until that probe passes, a hop that cannot take a SPIFFE certificate counts as not validated. SPIRE becomes a required service on every site that carries this line, deployed by the site playbooks rather than only by bring-up phases 9 and 13.

5. **A backend that acts on identity takes it from the TLS peer or a signed token, never from a header alone.** A backend that reads identity headers accepts them only on a mutual-TLS hop whose client certificate names the front door, or verifies a signed token itself, checking its signature against the issuer's keys before using any claim. A configuration that names no trusted front door trusts none.

6. **Defense in depth: every container drops `NET_RAW`, and each service pair has its own network.** Every compose service and template sets `cap_drop: [NET_RAW]` at least, and `ALL` where the service needs no capability. The two that need raw sockets (the blackbox prober and snitch) are named exceptions with their own network. Each front-door-to-backend pair and each service-to-database pair has its own Docker network, so a compromised container reaches only its declared peers. The shared management network is divided into these per-pair networks. Neither measure replaces TLS.

7. **The remaining components move onto validated modules, each by the mechanism its language provides.**
   - Go (Ory Kratos and Hydra, Traefik, oauth2-proxy, NetBird signal and management, SPIRE, goat's own Go services): built with Go's FIPS 140-3 module (`GOFIPS140`), and run with `GODEBUG=fips140=on`. `fips140=only` is used wherever the component's probe shows it still works.
   - Rust (grant-crypto, grant-keyd, goat's Rust services): `aws-lc-rs` with its `fips` feature. All of them, and the data router image, share one `aws-lc-fips-sys` pin, recorded once and checked by the build.
   - C on OpenSSL (Postgres, nginx, strongSwan on the boundary host): OpenSSL 3 with a validated FIPS provider loaded and enforced (`default_properties = fips=yes`).
   - grant-crypto's ML-KEM (wire suite `v2-x25519-mlkem768`) comes from the validated module only if ML-KEM is inside that module's validated boundary. If it is not, the design doc says so, and the suite does not count as validated encryption.

8. **The boundary host serves every TLS endpoint on the same validated module as the data router, and states what cannot be.** WireGuard (the mesh and simple-bn stage 1) is not FIPS-approved and is named as such in the design doc. NetBird's hybrid X25519 + ML-KEM-1024 pre-shared key for the mesh (adoption: [goatcore #2699](https://github.com/USAREUR-AF/goatcore/issues/2699)) does not change that: ML-KEM is in the Go FIPS module, X25519 is not FIPS-approved, and neither are WireGuard's own primitives, so the mesh hop stays under [ADR 0607](0607-wireguard-fips-waiver.md)'s waiver. Real data across an organizational boundary uses stage 2 on validated IPsec ([ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) decision 8). The boundary monitor serves TLS.

9. **WireGuard stays the mesh layer and is never counted as validated encryption.** It still carries reachability, peer identity at the network layer and a second layer of encryption. No document, panel or assessment cites it as the encryption of a hop.

10. **Each component is proved at runtime, not by what it links.** Each build pull request carries a probe with three parts. First, the component reports its module in FIPS mode from inside the running process: an in-process self-test result or a startup marker, as the data router's `goat FIPS: AWS-LC FIPS module active` does. Second, the hop accepts a handshake with approved algorithms and a valid client certificate. Third, the hop refuses a handshake offering only non-approved algorithms (ChaCha20-Poly1305) and, where it is mutual, one with no client certificate.

11. **Hops this decision does not put on TLS are listed by name as exceptions, never omitted, each with what it carries and what protects it.**
    - STUN on coturn carries network addresses for connection setup, no service data. Nothing encrypts it.
    - Mesh DNS and the relay's DNS carry names and addresses, no service data. Nothing encrypts them.
    - The clevis-to-tang exchange in the initramfs carries the blinded key-recovery exchange that unlocks a disk. The tang protocol's own design keeps the disk key off the wire, and it runs inside WireGuard. Neither is validated.
    - The rathole carrier carries the client's own TLS through to the front door untouched. The payload is validated once the front door is; the carrier's Noise encryption is not.
    - Operator SSH carries administrative sessions, which are service data in the fullest sense. OpenSSH protects it, and it is validated only on a host whose OpenSSH uses a validated OpenSSL FIPS provider. The design doc records that per host class.

12. **Sequencing.** Building starts now and runs in parallel with goatbuilder 1.0. It never takes a 1.0 critical-path slot and never blocks a 1.0 merge. Validation (every probe of decision 10 passing on the VM harness and on one standing goatnet) and deployment (every goatnet in the pin table running the validated builds and TLS hops) are the first rows of the fast-follow list after 1.0 in [`goatbuilder-v1-gate.md`](../design/goatbuilder-v1-gate.md). The goatdocs security page shows each hop's current protection plainly and this line's rows as designed, being built, until a probe moves them.

## Inventory of hops and their state today

Read from goatcore main on 2026-12-07. A goatnet sets up 96 hops between services. The table gives each group's protection today at status level; the design doc's build rows name what changes.

| Group of hops | Protection today |
|---|---|
| Browser to the front door | TLS, only the server authenticated |
| Front door to each web service, sidecar and second-layer proxy | not encrypted; on one machine |
| Front door to services on other machines | not encrypted; inside the WireGuard mesh only |
| Sign-in sidecars to the sign-in issuer, and other calls to it through the front door | TLS, only the server authenticated |
| Sign-in services to each other and to their admin interfaces | not encrypted; on one machine |
| Every service to the database | not encrypted; on one machine |
| Database replication between machines | not encrypted; inside the WireGuard mesh, or on the site network |
| Mesh control (NetBird signal and management) to peers and between sites | partly not encrypted (inside the WireGuard mesh), partly TLS with only the server authenticated |
| Peers to the relays | TLS, only the server authenticated; the internet entry passes the client's own TLS through |
| Every program to the data router; router to router; partner to edge router | mutual TLS; the router's end is validated, the programs' ends are not |
| Programs to the data router's management interface | not encrypted; on one machine |
| Application services to each other (key service, portal, consoles) | mostly not encrypted, on one machine; one mutual-TLS path, off by default |
| Services to object storage | not encrypted inside the mesh, or TLS with only the server authenticated |
| SPIRE agent to SPIRE server | mutual TLS |
| Monitoring: scrapes, dashboards' data sources, telemetry collection | not encrypted; on one machine or inside the mesh |
| Monitoring to outside paging, mail and log services | TLS, only the server authenticated |
| Boundary host to its receiver | by stage: none, WireGuard, or IPsec on a module that is not validated |
| Boundary host to the data router | mutual TLS |

Taken together: 11 hops are mutual TLS, 18 are TLS with only the server authenticated, and 49 are not encrypted, 14 of those relying on the WireGuard mesh alone. No database connection uses TLS. No backend hop carries a client certificate outside the data fabric and SPIRE. Most containers keep the `NET_RAW` capability, and no service pair has a network of its own.

## Alternatives considered

- **Keep ADR 0103's boundary-only rule, with WireGuard as the protection inside a goatnet.** This is the least work, and WireGuard is fast and simple. Rejected: its algorithms are not FIPS-approved, and it does nothing for hops on one machine, where any container with `NET_RAW` or host root reads the traffic.
- **Segment instead of encrypting: one network per service pair, `NET_RAW` dropped, plain HTTP behind it.** This removes most bridge sniffing at low cost. Rejected as the control, kept as defense in depth (decision 6): host root still reads every hop, the segments are configuration that drifts, and zero-trust guidance expects encryption and authentication on each hop, not a trusted network segment.
- **A service mesh with sidecar proxies (Envoy or Linkerd) that add mutual TLS to every hop.** This gives uniform TLS without changing each service. Rejected for now: a sidecar per container on single-board and small hosts is a large footprint, the sidecars would themselves need validated builds, and the plain hop from sidecar to service inside the shared network namespace remains. Revisited if the per-component work stalls (see the revisit triggers).
- **Encrypt every hop, but on stock crypto libraries, and seek validated modules later.** This is faster to build. Rejected: the authorization this line serves needs validated encryption in transit, and doing the TLS work twice costs more than choosing the module once per language.
- **Certificates from the site CA alone, without SPIRE.** One authority to run. Rejected as the default: the site CA signs by hand on the operator's laptop with one-year leaves and no revocation ([ADR 0407](0407-internal-x509-ca-for-service-tls.md)), and its Ed25519 chain is not yet measured as accepted in each module's approved mode. SPIRE issues short-lived ec-p256 workload certificates automatically.

## Consequences

**Positive.**
- Every hop is encrypted and both ends authenticated on certified cryptography. Reading a service's traffic then requires its private key, not a foothold on the same bridge.
- Identity headers stop being trusted on the strength of a network position.
- One mechanism per language (Go's module, `aws-lc-rs` FIPS, the OpenSSL FIPS provider) covers every component, and one `aws-lc-fips-sys` pin replaces the two versions in the tree today (0.13.11 in `ops/zenoh/pqc-image/Dockerfile.fips:50`, 0.13.13 in `ops/zenoh/pqc-image/fips-probe/Cargo.toml:34`).
- Each claim rests on a runtime probe, so the security page and an assessor read measured state.

**Negative.**
- Large build scope: about 60 hops change transport, most services gain a capability drop, the shared management network is divided, and six upstream Go programs are rebuilt rather than pulled.
- Validated modules lag new algorithms. A component whose upstream needs an algorithm outside the approved set (ChaCha20 for mobile clients, Ed25519 chains) needs a configuration change or a named exception.
- SPIRE becomes a dependency of every service start. A SPIRE outage past certificate lifetime stops hops, so the design doc owns the lifetime and the agent's cache behaviour in island mode.
- `GODEBUG=fips140=only` may break upstream code paths that call non-approved algorithms. Each such component runs with `fips140=on` and says so.
- CPU cost of TLS on every same-machine hop, which is unmeasured on the small hosts.

## Assessor view (SCA-R)

This decision implements SC-8 and SC-8(1) (transmission confidentiality and integrity, by cryptographic protection) and SC-13 (cryptographic protection, FIPS-validated) for every internal hop, not only the system boundary, and IA-3 and IA-9 (device and service identification and authentication) through mutual TLS with SPIFFE identities. It also implements SC-23 (session authenticity), AC-4 (information flow, through per-pair networks) and SC-7(21) (isolation of system components). The WireGuard waiver ([ADR 0607](0607-wireguard-fips-waiver.md), `../compliance/waivers/wireguard-fips-validation.md`) narrows: WireGuard is no longer offered as a compensating control for confidentiality between services, only as a network-layer control. The pathway is consistent with a cATO that cites NIST SP 800-207 and the DoD Zero Trust Reference Architecture's data-in-transit and micro-segmentation capabilities. The residual risk until each component's probe passes is the current state in the inventory above, and the goatdocs security page states it hop by hop. The exceptions of decision 11 are stated one by one. STUN and DNS carry no service data. The rathole carrier holds validated TLS once the front door is validated. Tang's exchange keeps the disk key off the wire, but on no validated module. Operator SSH carries administrative sessions and is validated only where OpenSSH uses a validated provider; the design doc records that per host class, and a host class without it is residual risk.

## Trigger conditions for revisit

- A component cannot run with its validated module in approved mode after its probe has been attempted, and no configuration change fixes it. Its hop then needs a named exception or a replacement component.
- The per-component work cannot keep pace with goatbuilder's release cadence. A sidecar service mesh with validated proxies is then reconsidered.
- A validated module's certificate moves to the CMVP historical list, or the module that a pin names is no longer the validated version.
- ML-KEM enters, or leaves, the validated boundary of the module grant-crypto uses.
- The measured TLS cost on a small host exceeds what its workload can absorb.
