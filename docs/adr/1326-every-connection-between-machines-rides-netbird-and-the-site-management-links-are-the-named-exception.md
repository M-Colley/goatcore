# ADR 1326 — Every connection between the goatnet's machines travels inside a NetBird tunnel; three site management links on the LAN are the named exception

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10). Designed |
| Date | 2026-12-10 |
| Repo scope | goat core: `ops/ansible/roles/postgres-streaming-replication/`, `ops/postgres/spock/conf/pg_hba.conf`, `ops/ansible/roles/keepalived-mgmt/`, `ops/ansible/roles/obs-host/`, `ops/ansible/roles/goat-zenoh/`, `ops/compose/mgmt-host/docker-compose.yml`, `crates/goatbuilder/` (join-node, obs leg) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1323](1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md) decision 3, for the streaming pair only: it runs on the site management LAN |
| Related | [ADR 0303](0303-wireguard-data-plane.md) (WireGuard data plane), [ADR 0206](0206-island-mode-by-construction.md) (island mode), [ADR 1114](1114-breakglass-node-class-and-two-path-reach.md) (break-glass node, two-path reach), [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (network-gear jump box), [ADR 1157](1157-cross-sovereign-federation-edge-terminated.md) (federation edge), [ADR 1253](1253-simple-boundary-node-pseudo-boundary-node-and-one-boundary-monitor.md) and [ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) (simple boundary node), [ADR 1273](1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) (mesh survives management loss), [ADR 1323](1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md) (same-machine hops) |

## TL;DR (for a layperson)

Machines in a goatnet talk to each other through NetBird's encrypted tunnels, and data leaves a goatnet only through a boundary node. Three links inside one site are the exception, because they are what keeps the site running and repairable when NetBird itself is broken: the two core machines copying their database to each other and taking over from each other, the monitoring machines collecting from the site, and an administrator's last-resort way in through the break-glass node. Those three run on the site's own management network, each locked to its one partner machine and protected by its own encryption. If they rode NetBird, a NetBird fault could stop the very things that repair NetBird.

## Context

ADR 0303 puts all traffic between peers inside WireGuard, set up by NetBird. The site's core pair cannot follow it for every link: NetBird management's database lives in `postgres-a` on Core A and streams to Core B. A stream that rode NetBird would make the copy NetBird needs to recover depend on NetBird working. Island mode (ADR 0206) asks a site to keep deciding for itself, and ADR 1114 defines bad-day reach as a path that shares no control plane with the goatnet. Monitoring has the same need: it is most useful when the mesh is the fault, and `docs/design/network-health-monitoring.md` already relies on a LAN probe to tell a dead node from a dead mesh path.

## Decision

1. **The rule.** Every connection between the goatnet's machines travels inside a NetBird tunnel. Data leaves the goatnet only through a federation boundary node (ADR 1157) or a simple boundary node (ADR 1253, ADR 1263), in its own tunnel.

2. **Exception 1: the site management links.** Three links run on the site's management LAN without NetBird, because they must work when NetBird does not:
   - replication and failover between a site's two core machines (Postgres streaming replication, VRRP);
   - the monitoring hosts' collection from the site's machines (Prometheus scrapes, logs shipped to obs);
   - SSH from the site's break-glass node into the site's machines.

   Each link stays inside the site, admits only its named peer by LAN address in the host firewall, and is authenticated and encrypted on its own: mutual TLS for replication and scrapes, SSH keys for SSH. ADR 1325 governs the database hop's TLS: OpenSSL 3.5's default provider until a validated module with ML-KEM covers Postgres. Scrapes take mutual TLS on a validated module (ADR 1302, ADR 1305). VRRP is unicast to the peer and admitted from the peer's address only. NetBird is never a fallback for these links.

3. **Exception 2: LAN enrollment** serves enrollment only, to a device that has not yet joined the mesh.

4. **Exception 3: same-machine hops** follow ADR 1323: kernel-isolated, with the caller's identity checked.

5. **Administration** runs over NetBird every day. The admin web pages are reached through the mesh only; there is no LAN HTTPS administration. On a bad day an administrator enters through the break-glass node's own transport (ADR 1114 §3, §4) and continues by SSH over the LAN; a web page is reached through a port forward to the machine's own `127.0.0.1:443`.

6. **The data router listens on its mesh address only.** Devices on a site LAN reach the fabric through the octopod or a tactical pod.

7. **The management LAN** is a VLAN holding the core pair, the obs pair and the break-glass node and nothing else; the network-gear jump box (ADR 1131) manages the switch that carries it. The VLAN adds separation; each link's protection is its own mutual TLS or SSH keys, so the decision holds on a flat LAN.

8. **What this means for each link's configuration** (designed, not built):

   | Link | Configuration |
   |---|---|
   | Streaming replication | Standby: `sslmode=verify-full` with `sslcert`, `sslkey`, `sslrootcert`. Both cores: `hostssl replication replicator <peer LAN>/32 scram-sha-256 clientcert=verify-full`. `postgres_tls: 'required'` on every core pair; join-node refuses a pair without it |
   | VRRP | `unicast_src_ip` and `unicast_peer`; protocol 112 admitted from the peer only |
   | Scrapes and logs | Every exporter serves TLS with `RequireAndVerifyClientCert`; Prometheus presents a site-CA client certificate; goatbuilder writes `obs_scrape_targets` from inventory LAN addresses and adds a blackbox probe to each target's mesh address |
   | SSH | Port 22 on the LAN interface admitted from the break-glass node's LAN address only |
   | Host firewall | One nftables table per core and obs host for the LAN interface, admitting exactly the rows above and the enrollment listener |

## Alternatives considered

- **Everything inside NetBird, no exception.** Rejected: replication of NetBird management's own database, failover and monitoring would then depend on the mesh they exist to keep and diagnose. ADR 1273 keeps established tunnels through a management outage, but not through a broken client, a bad policy push or a mesh interface that does not come up after a reboot.
- **NetBird first, LAN as fallback.** Rejected: two paths per link doubles the configuration and the firewall rules, and the switch-over is the moment both are least understood. The LAN path alone has no dependency on NetBird and is the same machine pair on the same switch.
- **A second, static WireGuard network on the LAN (the paused wg-cp0 pattern).** Rejected for these links: WireGuard is not counted as the hop's encryption (ADR 1302, ADR 1323), so the mutual TLS is needed regardless, and a second key set adds rotation work without adding protection.
- **LAN HTTPS administration.** Rejected: it would be a second door onto the admin pages beside the mesh, with identity carried only by a LAN address. The break-glass SSH session gives the same reach on a bad day.

## Consequences

**Positive.**
- The core pair fails over, and monitoring sees the site, with NetBird stopped.
- Replication is mutual TLS admitted from one address.
- The exceptions are written down, so a reviewer can tell a permitted LAN link from a leak.

**Negative.**
- Every exporter needs a certificate and a renewal path; the replication certificates' lifetime must exceed the longest SPIRE outage the pair must ride through.
- A host firewall table on core and obs hosts is new configuration that a site's own LAN addressing must feed.
- Sites without a managed switch run the management links on a flat LAN, protected by the links' own encryption only.

## Assessor view (SCA-R)

SC-7 and SC-7(21) are met by the rule and the named exceptions: every exception is confined to the site, to named peers, by host firewall. SC-8 and SC-13 are met on each exception by mutual TLS on a validated module (ADR 1302, ADR 1305), or by SSH for administrator access, except the database hop: there SC-8 is met by mutual TLS on OpenSSL 3.5's default provider, and SC-13 is a recorded exception until a validated module with ML-KEM covers Postgres (ADR 1325). SC-37 and AC-17 are met by the break-glass node's out-of-band path (ADR 1114). NIST SP 800-207 §3.4.1 asks for a control plane logically separate from the data plane; SP 800-207A asks for identity checks on top of network location, which each exception carries. Residual risk is a compromised machine on the management VLAN, which still faces mutual TLS or SSH keys on every listener.

## Trigger conditions for revisit

- A link not named in decision 2 is found to need to work with NetBird down.
- The core pair or obs pair moves to different sites, so the link leaves the site.
- NetBird's client gains a mode that keeps tunnels through a client restart and a policy fault without management, proven on a live goatnet.
