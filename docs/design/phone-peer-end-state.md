# A phone peer in a goatnet's end state

| Field | Value |
|---|---|
| Status | **Designed, not built.** Proposed for review |
| Decides | how `ops/goatbuilder/endstate/catalog.yaml` and `endstate.py` model a phone-peer node: the catalog's fields, what is checked, and how the model reads `ops/goatbuilder/targets/phone-peer.yaml` |
| Builds on | [goatnet-end-state.md](goatnet-end-state.md) ([ADR 1206](../adr/1206-goatnet-declared-end-state.md)) · [phone-peer-profile.md](phone-peer-profile.md) · [ADR 1257](../adr/1257-every-machine-kind-is-a-goatbuilder-build-target-type-declared-as-data.md) (target types as data) · ADR 1310, proposed (a phone peer joins `PHONE-PEER` alone) |
| Audience | whoever builds the phone peer's end-state rows, and reviewers of the phone-peer type |

## Recommendation

**Plain:** the end-state catalog gains a list of node types it models. Its one entry, `phone-peer`, points at the type file. The model takes the phone peers' machines and the plays that build them from that file, takes what each play's service is from the catalog, and grades each phone peer on its own: what the site must hold for it is checked every time, and what runs on the phone is checked when the phone answers. A phone that does not answer is printed with when the mesh last saw it, and does not by itself turn the site red.

**Detail.** Today `endstate.py model <site>` reads two machine sets: the site's core group (`<site>_hosts`, class `mgmt`) and its obs group (`<site>_obs_hosts`, class `obs`, collapsed onto mgmt when `has_obs_host: false`). `endstate.py check` refuses any catalog `class` other than those two (`check`, around line 1333). A phone peer sits in a third group, `<site>_phone_peer_hosts`, which `model`, `observe` and `grade` never read, so `goatbuilder endstate <site>` passes with a phone peer that is down, in the wrong NetBird group, or still holding a replication slot. The design below adds the phone peer without changing any existing row's meaning.

## The catalog

Two additions, both optional, so the schema stays `goatnet-endstate-catalog/v1` and every existing row reads as before.

**A service row of class `node`.** A row whose `class` is `node` describes a service that runs on a machine of a node type, not at a site. It takes the row fields it already has (`containers`, `oneshot`, `mesh`, `assay`), `play`, which some rows already carry and which this class requires (the play in `ops/ansible` that installs it), and one new field, `listen: mesh`, for a service that must be bound to the node's mesh address only. It takes no `present`: whether a node runs it comes from the type file, not from the site's group_vars. It takes no `surfaces` or `oidc_clients`: a node has no served name of its own. The phone peer needs two:

```yaml
services:
  node-zenoh-router:
    class: node
    play: zenoh-deploy.yml
    containers: ["{zenoh_stack}-router"]
    mesh: {internal: [tcp/7447]}   # no peer reaches it; it dials the core router
    assay: [node-zenoh-router]
  node-exporter:
    class: node
    play: node-exporter-deploy.yml
    containers: [node-exporter]
    mesh: {reach: [tcp/9100], from: [INFRA]}
    listen: mesh                   # bound to the node's mesh address only
```

The existing `zenoh-router` row (class `mgmt`) is unchanged. A separate row is used because the site's router has a served name, every-site presence and inbound reach from `PLATFORM-ADMIN` and `OBSERVER`, and the phone's router has none of them: it only dials out to the site's core router (ADR 1310 decision 2).

**A `node_types` map.** Each key is a target type the end state models; the value names its type file and what must be true of every machine of that type.

```yaml
node_types:
  phone-peer:
    type_file: ops/goatbuilder/targets/phone-peer.yaml
    never: [postgres-spock, netbird-mgmt, signal-server, ory, admit-audit]
    site_holds_none: [spock-node, replication-slot]
    reachable: when-on               # off is its normal state
```

| Field | Meaning |
|---|---|
| `type_file` | the type file to read; `endstate.py check` refuses a path that does not exist |
| `never` | catalog services whose containers must not run on the node. One that does is a FAIL with the service's name, beside the ordinary orphan list |
| `site_holds_none` | what the site's core must not hold for the node: `spock-node` (a row in `spock.node` named for it) and `replication-slot` (a row in `pg_replication_slots` named for it), read on the site's first mgmt host by two queries added to `observe`'s remote script |
| `reachable` | `when-on`: a machine that does not answer is graded `UNREACHABLE` (below), not `UNKNOWN`. `always` (the default) keeps today's rule |

## How the model reads phone-peer.yaml

`endstate.py model <site>` reads, for each key of `node_types`:

| From the type file | Becomes in the model |
|---|---|
| `group` (default `{site_us}_<type>_hosts`, so `<site>_phone_peer_hosts`) and `inventory` if declared | the node's machines, through `inventory_hosts`, as for the core and obs groups |
| every `plays[].play` of every `phases` entry, after `when: founder`/`when: joiner` is applied for the site | the node's services: each play maps to the one `class: node` row whose `play` names it |
| `mesh_groups`, when the file declares it | the NetBird groups each machine must be in, exactly (`PHONE-PEER`, which the type declares once ADR 1310 is accepted). The model never assumes a group the file does not name |
| `services` and `may_run` (fleet-pins components) | the local services the node may run beside its plays' services: each component's catalog row, and its declared version as `declared_want` reads it for the type's group |

The model adds a `nodes` key beside `services`:

```json
"nodes": {
  "phone-peer": {
    "hosts": ["alpha-phone-1"],
    "services": ["node-zenoh-router", "node-exporter"],
    "mesh_groups": ["PHONE-PEER"],
    "never": ["postgres-spock", "netbird-mgmt", "signal-server", "ory", "admit-audit"],
    "site_holds_none": ["spock-node", "replication-slot"],
    "reachable": "when-on"
  }
}
```

A site with no phone peers gets an empty host list and no rows. `endstate.py check` refuses a type file play that no `class: node` row names, and a `class: node` row that no modelled type's plays reach, so the catalog and the type file cannot drift apart. A type file with no `mesh_groups` (phone-peer as #2873 adds it) reads as an UNDECLARED NetBird group, counted with the other declaration gaps in `baseline.txt`.

**Placeholders are expanded with the node's own variables.** A phone peer takes none of the site's core group_vars (phone-peer-profile.md), so `{zenoh_stack}` in a `class: node` row is rendered from what Ansible gives the node's group: `group_vars/<site>_phone_peer_hosts/` and its parent groups, then the role default (`zenoh_stack: "{{ site_id }}-zenoh"` in `ops/ansible/roles/goat-zenoh/defaults/main.yml`). It is never taken from the site's core group, whose value can differ. A placeholder the node's variables cannot render makes that container name UNDECLARED, not a guess.

**No row yet for the phone's health publishers.** They are designed, not built (phone-peer-profile.md), so the catalog gets no row for them until they are built.

## What is checked

**Plain:** the site-side checks need nothing from the phone and always run. The phone-side checks run on a phone that answers.

| Check | Where it is read | Grade |
|---|---|---|
| The machine is a NetBird peer of the site's account, in exactly the type's `mesh_groups` | the live NetBird account (`observe_netbird`, with the site's API token) | PASS or FAIL; UNKNOWN without the token, as today |
| The site's declared rules for `PHONE-PEER` give it ADR 1310's reach and no more: out to the core router on tcp 7447, out to mesh DNS on udp 5353, in from `INFRA` on tcp 9100, in from `PLATFORM-ADMIN` on tcp 22 | `netbird_acl_matrix.yml` through `edges.netbird_admitting`, plus the paired negatives (another class reaching it, lateral reach) | PASS or FAIL per edge |
| The site's core holds no Spock node and no replication slot named for the machine | the site's first mgmt host | FAIL names the node or slot |
| Each of the node's services runs: its containers up | the phone, by `observe`'s remote script over Ansible | the five grades, as for a site service |
| The node exporter listens on the mesh address only | the phone | FAIL if bound to any other address |
| The phone's router has a session to the site's core router | the phone router's admin space (`@/router/local`) | PASS or FAIL |
| Nothing in `never` runs, and every running container belongs to one of the node's services: its plays' rows, or the catalog row of a component its type file names in `services` or `may_run` (a local service that keeps its own state on the node) | the phone | FAIL for a `never` service; an orphan for any other |
| The phone answers | `observe` | `UNREACHABLE` with NetBird's last-seen time for the peer |

`UNREACHABLE` is a new grade, used only for a node type marked `reachable: when-on`. It is counted and printed, as `GAP` is, and it does not by itself make the site red; the site-side rows still grade. Today `grade` turns the site red for any host that does not answer (`not unreachable` in its green rule, `endstate.py` line 1220); that set leaves out the hosts of a `reachable: when-on` node type, which are counted as `UNREACHABLE` instead. `grade --strict` turns it into a FAIL, for a run that has just built the phone and expects it on.

## Alternatives not chosen

- **`phone-peer` as a third `class` value on the existing site rows.** A site row's presence (`every_site`, a pin, a flag), served names and inbound reach describe a site. The phone's router has none of them, so the same `zenoh-router` row would mean two different things depending on the host it is graded on.
- **No catalog entry; `goatbuilder doctor --target phone-peer --live` alone.** `doctor --target` reads a machine's own configuration. It cannot see what the site holds for the phone (its Spock node, its slot, its NetBird group in the live account), and `goatbuilder endstate <site>` would still pass with those wrong.

## To build

1. `catalog.yaml`: the two `class: node` rows and the `node_types` entry; the schema comment block documents both.
2. `endstate.py`: `model` reads `node_types` and the type file; `check` accepts `class: node` and refuses the drift cases above; `observe` reads each node's hosts with the same remote script, plus the site-side Spock and slot facts on the first mgmt host; `grade` adds the node rows and `UNREACHABLE`.
3. Fixtures under `ops/goatbuilder/fixtures/endstate/`: a site with one phone peer that answers and passes, one that is off, one in the wrong NetBird group, and one whose site still holds its slot.
4. [goatnet-end-state.md](goatnet-end-state.md) gains a row for node types in "Where the end state comes from", and [phone-peer-profile.md](phone-peer-profile.md) drops its "not built" line for the catalog when this is built.
