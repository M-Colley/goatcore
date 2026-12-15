# Node topologies & replication mechanisms — the five patterns, kept distinct

**Why this doc exists:** these five patterns look similar and have been repeatedly
conflated — especially *which replication mechanism belongs to which* (Spock vs PG
streaming vs VRRP). Getting it wrong sows architectural incorrectness. This is the
single canonical reference. **Read this before designing or deploying any second
node.** Mechanism claims are cited to their source doc.

## The five patterns at a glance

| # | Pattern | Location / network | Node state | **DB replication** | **Failover / activation** | **Cross-node data** |
|---|---|---|---|---|---|---|
| **1** | Intra-site active-passive | **same** site, on its management LAN (see [Links between a site's machines](#links-between-a-sites-machines)) | B **stopped**, hot-standby | **PG streaming** (WAL ship, single-writer → standby) | **VRRP / floating VIP**, automatic | n/a (same LAN) |
| **2** | **Cross-site emergency STANDBY** | **different** site / network | **dormant**, promote-on-catastrophe | **Spock** multi-master (single-writer discipline) | **manual promotion** (relay-dispatch swap + writer flip + `pubsub-apply`), **not VRRP** | **passive async** (pubsub-state mirror + MinIO replication; Zenoh repopulates on promote) |
| **3** | Cross-site **ACTIVE** federated site (multi-site goatnet) | **different** site | **active**, serves its own peers | **Spock** (federation-plane state only) | n/a — both live | **Zenoh syncs**; **NO cross-site WG P2P** (site plane is local) — *data/app level not yet validated* |
| **4** | Moon pod | **dual-homed** (partner LAN + goatnet) | active edge bridge | **none** (not a goatnet) | n/a | goatnet + local Zenoh router; **release-bridge** conditions every crossing |
| **5** | Sovereign separate network | independent | independent | its **own** (or is another goatnet) | own | own |

## The anti-conflation rules (memorize these)

1. **Spock = cross-site only.** Multi-master logical replication over 50–200 ms WAN.
   Used by #2 and #3. *(ha-multi-site.md §2.1 table: "Spock multi-master inter-site".)*
2. **PG streaming = intra-site only.** WAL shipping, one primary → hot standby whose
   containers are **stopped until VIP failover**. Used by #1 only. *(ha-multi-site.md
   §2.1: "Postgres streaming replication intra-site (A primary → B hot standby)".)*
3. **VRRP / floating VIP = intra-site failover only.** The VIP is "the identity of the
   active router"; whichever node holds it is active. #1 only — **never** cross-site.
   *(ha-failover.md §VIP.)*
4. **Cross-site data = Zenoh, never cross-site WireGuard P2P.** The *site plane*
   (netbird P2P, local services) needs no cross-site coordination; only the small
   *federation plane* coordinates across sites. Peers do not P2P across sites; data
   crosses via Zenoh. #3 (and #2 replicates its fabric via Zenoh state-as-code, not
   P2P). *(ADR 0216 — federation plane vs site plane; boundary = coordination
   requirement, not location.)*
5. **Signal federation = cross-site signal matchmaking.** #2 (loose, standby) and #3
   (active). Distinct from intra-site, where a single signal + VIP failover suffices.
6. **Moon pod = minimal dual-homed bridge, not a full node.** One host, one bundle,
   two networks; release-bridge conditions data in/out. #4. *(goat-moon-pod.md.)*

## #2 vs #3 — same mechanisms, opposite activation

#2 and #3 **share** the cross-site toolkit (Spock + signal federation + Zenoh
cross-site data). The difference is **activation**:
- **#2 STANDBY** — the standby site is **dormant**: deployed, kept in parity by async passive
  reads, serving nothing, promoted only if the primary site suffers a catastrophic (network /
  site) failure the intra-site backup can't solve.
- **#3 ACTIVE site** — the remote site **serves its own peers** and provides
  cross-site functionality live; both sites are active.

Do not implement #2 as active-active (that re-creates the F-265 class of problem and
the double-side-effect hazards). Do not implement #3 as dormant.

## Replication mechanism per layer (for #2 and #3)

| Layer | Mechanism | Status |
|---|---|---|
| netbird mgmt + Ory (kratos/hydra) | **Spock** multi-master, single-writer discipline (ADR 1084) | **live/proven** |
| Signal (ephemeral) | **signal federation** (custom server); #2 = loose/standby, promote-on-failover | proven |
| Zenoh **structure** (slots/topics/schemas/ACL) | **pub/sub state-as-code** (Block 86): portal → per-site Forgejo `pubsub-state` git repo + MinIO snapshot; rebuild with `pubsub-apply` | built; use for standby rebuild |
| Zenoh **retained audit payloads** | **MinIO async replication** (ADR 0216: bulk audit bodies → per-site object store) | MinIO built-in |
| Zenoh **live fabric data** | **repopulates from peers on promotion** (Zenoh is mostly live pub/sub) | inherent |
| Apps (stateless) | deployed **dormant**; read replicated PG/Zenoh; started on promotion | standard |

**Explicitly NOT used for #2 Zenoh replication:** rsync of a live rocksdb store dir
(torn/inconsistent snapshots) and cross-site Zenoh **router** peering (ADR 1020 is
*Proposed / designed-not-built*, and a dormant standby doesn't need it).

## Links between a site's machines

**Status:** designed. [ADR 1326](../adr/INDEX.md) sets the rule and its exceptions; the configuration in the tables below is not built.

Every connection between a goatnet's machines travels inside a NetBird tunnel. Data leaves the goatnet only through a federation boundary node ([ADR 1157](../adr/1157-cross-sovereign-federation-edge-terminated.md)) or a simple boundary node ([ADR 1253](../adr/1253-simple-boundary-node-pseudo-boundary-node-and-one-boundary-monitor.md), [ADR 1263](../adr/1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md)), each in its own tunnel. Three exceptions are named, and nothing else runs outside NetBird:

| Exception | What it covers | Status |
|---|---|---|
| Same-machine hops | Two services on one machine: a Unix socket, or a network only the two ends join; kernel-isolated, with the caller's identity checked ([ADR 1323](../adr/1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md)) | designed |
| LAN enrollment | Enrollment steps only, for a device that has not yet joined the mesh | designed |
| Site management links | The three links in the next table, on the site's management LAN | designed |

### The site management links

The three links run on the site's management LAN without NetBird, because they are what keeps the site running and repairable when NetBird does not work. NetBird management's database lives in `postgres-a` on Core A and streams to Core B; a stream that rode NetBird would make the copy NetBird needs to recover depend on NetBird. Each link stays inside the site, admits only its named peer by LAN address in the host firewall, and carries its own authentication and encryption. NetBird is never a fallback for these links.

| Link | Between | Admitted from | Configuration | Status |
|---|---|---|---|---|
| Streaming replication (pattern #1) | Core A and Core B | the other core's LAN address only | The standby dials with `sslmode=verify-full`, `sslcert`, `sslkey` and `sslrootcert`. Both cores: `hostssl replication replicator <peer LAN>/32 scram-sha-256 clientcert=verify-full`. `postgres_tls: 'required'` on every core pair; join-node refuses a pair without it. The TLS module is set by ADR 1325 | designed |
| Failover, VRRP (pattern #1) | Core A and Core B | the other core's LAN address only | Unicast to the peer: `unicast_src_ip` and `unicast_peer`; protocol 112 admitted from the peer only | designed |
| Metrics and logs | Obs A and Obs B, from every machine of the site | Obs A's and Obs B's LAN addresses only | Every exporter serves TLS and requires a client certificate (`RequireAndVerifyClientCert`); Prometheus presents a site-CA client certificate; goatbuilder writes `obs_scrape_targets` from the inventory's LAN addresses and adds a blackbox probe of each target's mesh address | `goatbuilder obs-targets --site <site>` writes `group_vars/<site>_obs_hosts/scrape-targets.yml` from the LAN `ansible_host` of each machine of the site's core group in `inventory/mgmt-hosts.ini` (node_exporter at its `node_exporter_port`, else 9100), refuses a mesh or placeholder address and a second file of the obs group setting the list (GB-684), and `--check` refuses a stale file: built, tested (`crates/goatbuilder/src/obs_targets.rs`). standup and join-node do not run it yet; they will once exporter TLS on the LAN is built. Exporter TLS, the client certificate and the blackbox probe of the mesh address: designed |
| Bad-day SSH | the break-glass node, into the site's machines | the break-glass node's LAN address only | Port 22 on the LAN interface; SSH keys: the administrator's key in the machine's `authorized_keys`, and the machine's host keys on the break-glass node under its LAN address (`breakglass_lan_ssh_targets`), checked strictly | the break-glass node's host keys and `ssh_config.d` drop-in (`roles/breakglass-node`, `tasks/lan-ssh-known-hosts.yml`): built, measured (`tests/test_breakglass_lan_ssh_known_hosts.py`); the admission on each machine: designed |
| Host firewall | each core and obs host | | One nftables table for the LAN interface, admitting exactly the rows above and the enrollment listener | designed |

Scrapes take mutual TLS on a validated module ([ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md)). The probe of each mesh address measures the NetBird path itself, so monitoring tells a dead machine from a dead mesh path ([network-health-monitoring.md](network-health-monitoring.md)).

### Administration

Administrators work over NetBird every day. The admin web pages are reached through the mesh only; there is no LAN HTTPS administration. On a bad day an administrator enters through the break-glass node's own transport ([ADR 1114](../adr/1114-breakglass-node-class-and-two-path-reach.md) §3, §4) and continues by SSH over the LAN; a web page is reached through an SSH port forward to the machine's own `127.0.0.1:443`. Status: designed.

### The management LAN

The management LAN is a VLAN that holds the core pair, the obs pair and the break-glass node, and nothing else. The network-gear jump box ([ADR 1131](../adr/1131-network-jump-class-and-herd-gear-scope.md)) manages the switch that carries it. The VLAN adds separation; each link's protection is its own mutual TLS or SSH keys, so a site without a managed switch runs the same links on a flat LAN. Status: designed.

### The data router

The data router (zenohd) listens on its mesh address only. Devices on a site LAN reach the fabric through the octopod or a tactical pod ([zenoh-data-fabric.md](zenoh-data-fabric.md)). Status: designed.

## Split-brain (relevant to #1 and #2 promotion)

Two-primary divergence is a known failure mode with existing tooling:
`site-split-brain-detect.yml` + `site-split-brain-recovery.yml`. Any
promotion (#1 VIP or #2 cross-site) needs a guarantee the old primary is truly out
before the new one goes active — a **manual operator gate** today; fencing/quorum
only if ever automated.

Related: ha-failover.md (#1), ha-multi-site.md
+ [ADR 0216](../adr/0216-goat-net-federation-and-site-planes.md) (#2/#3),
[ADR 1084](../adr/1084-block-64r-mgmt-repset-and-two-node-federation.md) (Spock
write-routing), ADR 1107
(ZAGROS loose federation), [pubsub-state-as-code.md](pubsub-state-as-code.md) (Zenoh
structure), [goat-moon-pod.md](https://github.com/usareur-af/goatstuff/blob/main/docs/design/goat-moon-pod.md) (#4),
partner-standalone-goatnet.md (#5),
zagros-two-node-signal-bringup-and-netbird-perf-learnings.md
(the zagros-b #2 build).
