# The phone peer: a phone node that is not a replication member

| Field | Value |
|---|---|
| Status | **Built in part, not measured.** The type file `ops/goatbuilder/targets/phone-peer.yaml` and its `join-node` plan are built and covered by unit tests; its NetBird group, its health publishers and every H row run for it are designed, not built. Decided 2026-11-15 (gate group D, D2): goatbuilder 1.0 keeps a phone a full `core` joiner, and the peer is among the first work after 1.0 |
| Design | [phone-node.md](phone-node.md) · [goatbuilder-hardware-measurement.md](goatbuilder-hardware-measurement.md), "How long a phone may be off" · [node-topologies-and-replication-mechanisms.md](node-topologies-and-replication-mechanisms.md) · [island-mode-multi-writer.md](island-mode-multi-writer.md) · [ADR 1257](../adr/1257-every-machine-kind-is-a-goatbuilder-build-target-type-declared-as-data.md) · [ADR 1275](../adr/1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) |
| Audience | whoever decides what a phone node carries, and whoever builds the peer type |

## Why a second kind of phone node

A phone node today is a full `core` joiner (`converges_as: core` in
`ops/ansible/group_vars/class_phone.yml` and `ops/goatbuilder/targets/phone.yaml`).
It holds a copy of the goatnet's control-plane databases, and every
replicating site keeps a slot for it. A phone that is often off pays for that:

- every site that keeps a slot for it holds up to a cap of WAL for it;
- after an absence longer than the cap covers, it must be seeded again
  ([goatbuilder-hardware-measurement.md](goatbuilder-hardware-measurement.md), "How long a phone may be off"), and until
  then it silently receives nothing;
- under island mode it is a writer that rejoins late, the case the partition
  drill (gate row I5) and the write-path table (I6) must prove safe.

A phone peer removes the phone from replication. It is for phones whose
normal state is to be off or out of reach for long stretches.

## How it is asked for

```
goatbuilder join-node <environment> --site <site> --node <node> --class phone-peer --via usb
```

The peer is its own type file, `phone-peer.yaml`, because a new kind of
machine is a new type file (ADR 1257). It has no `converges_as`: it runs its
own phases, not core's. `--class phone` is unchanged and still means the full
member, so the 1.x compatibility promise holds. `--profile` keeps the one
meaning it has on `standup` and `teardown` (the topology, `lan` or
`internet`); `join-node` takes no `--profile`.

A phone peer is a node at a site, as an obs machine is, not a site of its
own. It sits in its own Ansible group, `<site>_phone_peer_hosts`, and takes
none of the site's core group variables. The config preflight judges the site
from its core group (`standup-config-preflight.py <site>_hosts`), without the
phone class's declarations, which are the full member's.

## What `join-node` plans for it

| Phase | Full member (`--class phone`) | Phone peer (`--class phone-peer`) |
|---|---|---|
| 1 | the phone answers over USB | the same. Also refused here while the type declares no NetBird group (GB-430, below) |
| 2 | prepare the phone's Linux VM, then its integrity checks | the same |
| 3 to 12 | the core joiner's preparation, enrolment and mesh record, with its site secrets and Spock checks | the node's own preparation, enrolment and mesh record; no site secrets, no Spock peer check |
| 13 | the core joiner set | its own Zenoh router (`zenoh-deploy.yml`) and node exporter bound to its mesh address (`node-exporter-deploy.yml -e node_exporter_listen_on_mesh=true`), both limited to `<site>_phone_peer_hosts` |
| Joining a founder site | refused (GB-301): a phone node joins a goatnet | not refused: the peer is a node at the site, not the site's core |

Status: built, as a plan. `crates/goatbuilder/src/joinnode.rs` tests
`a_phone_peer_is_prepared_over_usb_and_converges_no_replication_member` and
`a_phone_peer_is_refused_without_usb_or_with_an_address_and_not_at_a_founder`,
and `crates/goatbuilder/tests/target_type_plans_unchanged.rs` records its
plans at a founder and a joining site. No run on a phone.

## What it runs, and what it does not

| Service | Full member (today) | Phone peer | Status for the peer |
|---|---|---|---|
| NetBird client (the node's mesh address) | yes | yes | designed: enrolment is refused until its group is declared |
| Zenoh router | yes | yes: the fabric needs no local database, and data crosses sites by Zenoh | built in the plan, not measured |
| Node exporter, on the mesh address | yes | yes | built in the plan, not measured |
| Node-scoped health publishers | yes | yes | designed. join-node's `health-publishers` step runs against the site's core group and reads the site's services, so it is not reused |
| Local services that keep their own state on the node | as deployed | as deployed | as deployed |
| Postgres with Spock, and a slot for it on every replicating site | yes | **no** | built: no Spock step in its plan |
| NetBird management and signal | yes | **no**: the node is a NetBird peer of a site's management, like any client | built: none in its plan |
| Kratos and Hydra | yes | **no**: sign-in goes to a site's identity service over the mesh | built: none in its plan |
| The admission audit | yes | **no**: it audits the admissions the node no longer makes | built: none in its plan |
| Traefik | yes | only when a local service needs it | designed |

## Its NetBird group

A phone peer runs no management service, so it does not take the groups of
the founder's own peer (INFRA and the management hosts' tier), as `core` and
`phone` do. It gets its own node-class group, `PHONE-PEER`, declared in its
type file (`mesh_groups: [PHONE-PEER]`, ADR 1275), with the least reach it
needs:

- its Zenoh router to the site's routers;
- its node exporter, scraped from the site's obs machine;
- SSH from PLATFORM-ADMIN.

Status: designed. A new node-class group is a decision of its own, proposed
as an ADR, as ADR 1275, ADR 1284 and ADR 1300 were for theirs. Until that ADR
is accepted and the type file declares the group, `join-node` refuses the
peer's enrolment (GB-430) at the run's first phase, before the node changes.

## What it costs, and what it rules out

| | |
|---|---|
| What the founder saves | the slot and its WAL, the re-seed after a long absence, and a late-rejoining writer under island mode |
| What the founder still carries | one NetBird peer, the phone's management and signal sessions, and its sign-ins: small and stateless on the founder's side |
| What the phone cannot do while cut off | admit people, enrol machines, issue setup keys or sign anyone in. It is a node, not a site. Mesh tunnels it already has, and local Zenoh traffic, are expected to keep working; that is not measured |
| What the phone still does while cut off | run its own router and local services, and carry fabric data again when it returns. Zenoh has no slot to lose |

## Not built

- The `PHONE-PEER` group: its ADR, its taxonomy entry and rule intents, and
  `mesh_groups` in the type file.
- The peer's node-scoped health publishers in phase 13.
- The end-state catalog (`ops/goatbuilder/endstate/catalog.yaml`) knows a
  site's `mgmt` and `obs` machines only; it has no row for a phone peer.
- The H rows that are built on the full member (H3 to H5, H7), run again for
  the peer on a lab phone.
