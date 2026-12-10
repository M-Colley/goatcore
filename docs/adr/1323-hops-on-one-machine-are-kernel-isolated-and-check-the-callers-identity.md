# ADR 1323 — Same-machine hops between services are kernel-isolated and check the caller's identity; every hop that leaves the machine stays mutual TLS

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10). Built in part: spire-server's datastore login on postgres-a's socket (decision 2); the other hops designed. [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) carries each hop's category and the build rows, one pull request per change |
| Date | 2026-12-10 |
| Amended | 2026-12-10, before any hop moved: decisions 1 to 3 and 6 made exact (P-256 where the module has no ML-KEM; TCP for the replication role only; the streaming pair; the map's enclosures); Context narrowed to the same-machine layout |
| Repo scope | goat core: `ops/compose/mgmt-host/`, `ops/postgres/spock/`, `ops/ansible/tasks/postgres-a-hba.yml`, `ops/ansible/roles/` (every role whose service reaches `postgres-a` or sits behind the front door); design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |
| Supersedes | [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) **in part**: decision 1 for same-machine hops, decision 3 for same-machine database connections, and decision 2 for front-door backends that take no identity from the front door. Every other part of 1302 stands, including WireGuard not counting as validated encryption and every hop between machines on a validated module |
| Superseded by | — |
| Amends | [ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) (its key-exchange rule applies to every hop that leaves the machine; a same-machine hop of this decision has no key exchange) |
| Related | [ADR 0607](0607-wireguard-fips-waiver.md) (WireGuard waiver), [ADR 0407](0407-internal-x509-ca-for-service-tls.md) (site CA), [ADR 1296](1296-admin-stores-share-one-database-one-schema-each.md) (admin stores' shared database) |

## TL;DR (for a layperson)

When two goat services on the same machine talk, the operating system keeps everyone else out of the conversation and each service proves who it is, but the conversation is not wrapped in TLS. The database is reached through a file on the machine, not a network port, and each service logs in as its own database user that can touch only its own tables. The sign-in services and the other services that trust what the front door tells them about a person keep the mutual TLS already built. Every conversation that leaves the machine stays encrypted with mutual TLS, with a post-quantum key exchange wherever the certified cryptography offers one, exactly as before.

## Context

ADR 1302 put mutual TLS on every hop, including same-machine hops between two containers. On the core machine those hops run over one shared Docker bridge, `mgmt`, which about 35 services join, and every service reaches `postgres-a` over that bridge.

The threat on the same machine is a compromised neighbour: a container on the same bridge that can reach, read or impersonate another service. Root on the host is not in that set; it can read any process's keys and memory, so TLS between two processes on one kernel does not stop it. What stops a neighbour is (a) removing its path to the hop, which the kernel does with a Unix socket only the client can open or a container network only the two ends join, and (b) the server knowing which service is calling, so that a neighbour that does get a path cannot act as another service.

Kubernetes and service meshes draw the line at the same place. Containers in one pod talk over `localhost` in plain text; Istio and Linkerd put mutual TLS on traffic between pods and across nodes, and their sidecar reaches the application over `localhost` without TLS. NIST SP 800-207A (zero trust for cloud-native applications in multi-cloud environments) asks that each request be authenticated and authorized by the calling service's identity; on the same machine a per-service database role, a SPIFFE ID on a mutual-TLS hop, or membership of a network only the caller joins supplies that identity.

Post-quantum key exchange decides the database hop. `postgres-a` serves TLS on the OpenSSL FIPS Provider 3.1.2 (CMVP 4985), which has no ML-KEM (design §7.3), so a validated TLS hop to the database can only run ECDH on P-256, which is not post-quantum. A Unix socket carries no key exchange that traffic recorded today could be decrypted from later.

## Decision

1. **Hops are in one of two categories.**
   - **Same machine: kernel-isolated, caller identity checked.** Both ends run on the same machine (one host, VM or pod), only the two ends can reach the hop's path, and the server checks which service is calling. Such a hop needs no TLS and makes no cryptographic claim; it may still carry TLS, and the services of decision 4 keep theirs.
   - **Leaves the machine: mutual TLS on a validated module, with a post-quantum key exchange, or ECDH P-256 inside the module where it has no ML-KEM ([ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) decision 4).** Unchanged from ADR 1302 and ADR 1305. WireGuard stays the mesh layer and is never counted as the hop's encryption.

2. **A web service reaches the database on its machine through the Unix socket.** `postgres-a`'s socket directory is mounted into each client on the machine that needs it. Each service logs in as its own Postgres role, by SCRAM-SHA-256 or peer authentication, and that role owns or is granted only its own database or schema. `pg_hba.conf` names each `local` database and role pair; a service role has no `host` line, so no service reaches the database over the container network. No role but the replication role has a `host` or `hostssl` line; the superuser has none.

3. **Database replication between machines is unchanged.** Spock logical replication between sites and streaming replication between a site's two routers keep TCP with `sslmode=verify-full` and SPIFFE client certificates (design row 5; ECDH P-256 inside the validated OpenSSL module, which has no ML-KEM), inside WireGuard. `postgres-a` keeps its TCP listener for them and for nothing else: no client on another machine uses it.

4. **A service that takes a person's identity from the front door keeps mutual TLS to it.** Kratos, Hydra, goat-id-console and the admit door's sign-in and door-admit trust identity headers or front-door calls; their front-door hops stay the mutual TLS already built (design row 7) or move to a Unix socket only the front door can open. ADR 1302 decision 5 stands: identity comes from the TLS peer, a socket only the front door holds, or a signed token, never from a header alone.

5. **The front door reaches every other web service over a network of its own.** Each such service joins a Docker network with `internal: true` that only it and the front door join, and publishes no port. The network's membership is the caller's identity. Mutual TLS on these hops is optional. An `internal: true` network has no route off the machine, so a backend that needs egress also joins a network of its own that carries only that egress (its own bridge, not `mgmt`); Prometheus and any sidecar join the backend's internal network as further named members, each listed in the service's compose file, and the hop from each counts in this category only while every member is named there.

6. **A hop's category is shown where hops are shown.** The design doc's hop rows and the goatdocs security page show a same-machine hop as "same machine: kernel-isolated, caller identity checked", in place of "not yet". The security page's hop map draws three labeled enclosures: the machine (one host, VM, pod or container), the site LAN, and the WAN (between sites, to partners, over the internet), with the NetBird mesh as its own band. Each hop line sits inside, or crosses, the boundary it uses, and the same-machine hops sit inside the machine enclosure.

## Alternatives considered

- **Mutual TLS on every same-machine hop (ADR 1302 as written).** Rejected for same-machine hops: it protects against a neighbour that can read the hop, which decision 2's socket and decision 5's two-member network already remove, and not against host root. On the database hop it is TLS that cannot be post-quantum on the validated OpenSSL module, and it adds a SPIRE dependency to every database connection on the machine.
- **Socket with no per-service role (one shared login).** Rejected: removing the path does nothing about a neighbour that holds the shared password, and the superuser login gives every service every database.
- **Keep the shared `mgmt` bridge and rely on per-service roles alone.** Rejected: every container on the bridge could still reach every listener on it, and the front-door backends trust no caller identity of their own.

## Consequences

**Positive.**
- The superuser login leaves NetBird management, Kratos and Hydra, and every service holds only its own tables.
- No service reaches `postgres-a` over a container network, and its published port carries replication only.
- Same-machine database hops have no key exchange to record and decrypt later.
- No SPIRE certificate is needed for a service to reach its database on its own machine.

**Negative.**
- NetBird management, Kratos and Hydra gain their own roles. Spock does not replicate roles, so every member of a goatnet creates them before any site moves, and each database's tables change owner at every member. Migrations (`kratos-migrate`, `hydra-migrate`, NetBird's AutoMigrate behind `migrations.allow`) run as the owning role.
- Peer authentication across containers needs the client's uid in `postgres-a`'s `/etc/passwd`; SCRAM over the socket does not, and SCRAM still uses the password as an HMAC key, so the FIPS Ory images' 14-byte minimum applies.
- Dividing `mgmt` touches every front-door backend, Prometheus's scrape targets, and the mesh-only allowlist, which reads one subnet (`ops/ansible/tasks/mgmt-network-subnet.yml`).

## Assessor view (SCA-R)

SC-8 and SC-13 apply to every hop that leaves the machine, all of it mutual TLS on a validated module (ADR 1302, ADR 1305). A same-machine hop carries no cryptography: its protection is SC-7(21) and SC-39 (process isolation by the kernel: a socket with file permissions or a two-member network), AC-3 and AC-6 (a database role per service holding only its own tables) and IA-9 (the caller's identity checked by role, SPIFFE ID or network membership). Host root is outside this control on any design, TLS included; host hardening (USG STIG, LUKS) covers it.

## Trigger conditions for revisit

- Two ends of a same-machine hop move to separate machines, VMs or nodes: the hop then leaves the machine and takes mutual TLS.
- A same-machine service runs code from a party outside goat's supply chain (a partner plug-in) beside goat services on one network.
- The validated OpenSSL module gains ML-KEM and a TLS database hop could then be post-quantum.
