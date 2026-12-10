# ADR 1306 — The tables NetBird 0.83 to 0.85 add stay out of the management repset; liveness is per site

| Field | Value |
|---|---|
| Status | Proposed. The `netbird-mgmt` build moves to upstream v0.85.0 in the same pull request; no fleet pin and no goatnet changes with it |
| Date | 2026-12-07 |
| Repo scope | goat core: `ops/ansible/roles/spock-mesh-peering/defaults/main.yml` (`spock_mesh_netbird_mgmt_tables`), goatcore's direct SQL readers of NetBird tables |
| Supersedes | — |
| Superseded by | — |
| Related | Amends [ADR 1084](1084-block-64r-mgmt-repset-and-two-node-federation.md) (management repset, two-node federation): adds the membership decision for the tables NetBird 0.83 to 0.85 add. [ADR 1303](1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md) (NetBird upgrade, then ML-KEM), [ADR 0301](0301-patched-netbird-management-image.md) (patched management image, per-site migration), [ADR 0801](0801-postgresql-spock-multi-master.md) (Spock) |

## TL;DR (for a layperson)

Each goatnet site keeps a copy of the mesh's control database, and the copies are kept in step by
replicating a chosen list of tables. Newer NetBird versions add tables. Twelve of them record
which server is talking to which device right now, or log usage of a feature goat does not use.
Copying that kind of moment-to-moment state between sites would make sites disconnect each
other's devices, so these tables stay local to each site. The cost is that each site's view of
"who is online" covers only the devices connected to that site.

## Context

ADR 1084 makes the `netbird_mgmt` repset an explicit table list (`spock_mesh_netbird_mgmt_tables`)
and requires a membership decision for every table a NetBird upgrade adds. The `netbird-mgmt`
build moves from upstream v0.71.4 to v0.85.0 (ADR 1303 decision 1).

NetBird 0.83.2 creates twelve tables 0.71.4 did not. 0.85.0 creates the same 43 tables as 0.83.2
and adds five nullable columns to existing tables (measured 2026-12-07: `netbirdio/management`
0.83.2 and 0.85.0, each migrating an empty Postgres 16 database; `pg_dump --schema-only` compared;
0.85.0 run over a copy of the 0.83.2 database gives the same schema, the new columns appended):

| Table | Column added in 0.85.0 |
|---|---|
| `accounts` | `settings_pq_mlkem_mode text DEFAULT 'off'` |
| `peers` | `meta_system_hardware_uuid text`, `auth_pub_key text` |
| `policy_rules` | `session_pub_key text`, `session_display_name text` |

From 0.83.0 (upstream #8426) management no longer writes `peers.peer_status_connected`,
`peer_status_last_seen` or `peer_status_session_started_at`. A peer's liveness is its
`peer_connections` row plus the heartbeat of the management instance holding it.

## Decision

1. **All twelve new tables stay out of `netbird_mgmt`.** The INCLUDE list stays at its twenty
   NetBird tables.

   | Table | Holds | Decision |
   |---|---|---|
   | `management_instances` | One row per running management process: a random id, the hostname, a heartbeat every minute stamped with the database clock | Exclude: instance-local runtime state, by the `bootstrap_idempotency` precedent |
   | `peer_connections` | One row per peer: the management instance holding its sync stream, a session fencing token, last seen | Exclude, together with `management_instances` (decision 2) |
   | `agent_network_providers`, `agent_network_policies`, `agent_network_guardrails`, `agent_network_settings`, `agent_network_budget_rules` | Agent Network configuration, keyed by string ids or account id | Exclude while the feature is unused (0 rows), by the reverseproxy precedent. A goatnet that turns Agent Network on adds these five to the list first: they are account configuration, like `policies` |
   | `agent_network_consumption`, `agent_network_access_log`, `agent_network_access_log_group`, `agent_network_request_usage`, `agent_network_request_usage_group` | Per-request logs and usage, and budget consumption counters per time window | Exclude: append-heavy logs and counters, per site by the `access_log_entries` precedent |

2. **`peer_connections` and `management_instances` share membership, and stay out.**
   `peer_connections.instance_id` names a `management_instances` row, and every management
   instance sweeps connections whose instance row is missing or has not heartbeated for five
   minutes (upstream `ListStaleInstances`, `SweepInstanceChunk`). Replicating connections without
   instances makes each site release the peers another site holds, and the release replicates back
   and disconnects them where they are held. Replicating both compares one site's heartbeat with
   another site's database clock: during a partition each site releases the other's peers after
   five minutes and deletes its instance row; on heal those writes cross, the other site finds its
   row gone and re-registers under a new id, and Spock applies the session-fenced upserts
   last-writer-wins regardless of their fence. Upstream built these tables for instances sharing
   one database.

3. **The five 0.85.0 columns travel with their tables.** `accounts`, `peers` and `policy_rules`
   are in the repset; their new columns reach every site through the coordinated upgrade's
   per-site migration (`ops/ansible/coordinated-upgrade.yml`, ADR 0301), like any column NetBird
   adds.

4. **Readers follow `peer_connections`.** goatcore's SQL readers (`mgmt-host-bootstrap
   list-peers`, `peer-dormancy-report.sh`, `rosenpass-remediate.sh`, `relay-peer-names.py`) read
   `peer_connections` and `management_instances` when the tables exist and the old `peers`
   columns otherwise, and say that liveness is the reading site's.

5. **Peer inactivity expiration stays off on a multi-site goatnet.**
   `settings_peer_inactivity_expiration_enabled` would let a site expire a peer held by another
   site. The account bootstrap sets it false.

## Alternatives considered

- **Replicate `peer_connections` and `management_instances`.** Rejected by decision 2: cross-site
  heartbeats against a different database clock, and fence-blind last-writer-wins, disconnect
  peers after a partition heals.
- **Replicate `peer_connections` alone.** Rejected: every site sweeps the rows whose instance it
  cannot see, so each site disconnects the peers the others hold.
- **Replicate the Agent Network configuration tables now.** Not needed while no goatnet uses the
  feature; decision 1 names the change for the goatnet that turns it on.

## Consequences

- Liveness is per site. A site's API, dashboard and SQL readers show a peer as connected only
  while that site's management holds the peer's sync stream; the goatnet-wide view is the union
  across sites. Before 0.83.0 liveness rode the replicated `peers` row, last-writer-wins.
- A peer created at one site has its connection row there only; another site creates its own on
  the peer's first connect (an upsert). A peer deleted at one site leaves its connection row at
  the others; every reader joins from `peers`, so it is never shown.
- Schema parity. A database upgraded from 0.71.4 keeps `peers.peer_status_connected`,
  `peer_status_last_seen` and `peer_status_session_started_at` (no longer written) and
  `setup_keys.user_id` (from the dropped `setupkey-user-id-stamp` patch); a database created at
  0.83 or later has none of them. The joiner's data-only seed (`site-seed-from-peer.yml`) and
  Spock apply both need the joiner to carry every column the founder replicates, so a joiner of
  an upgraded goatnet adds those four columns before its seed.
