# Spock mesh peering: subscriptions with forward_origins empty

| Field | Value |
|---|---|
| Status | **Built** (the install refusal, the metric and the alert); **measured** by a three-site Docker test and a promtool test; not yet measured on a deployment |
| Roles | [`spock-mesh-peering`](../../ops/ansible/roles/spock-mesh-peering/README.md), [`ory-narrow-repset`](../../ops/ansible/roles/ory-narrow-repset/README.md), [`spock-forward-origins-check`](../../ops/ansible/roles/spock-forward-origins-check/README.md) |
| Error | GB-351, GB-441 |
| Alert | `SpockSubscriptionForwardOriginsSet` |

## The rule

`spock-mesh-peering` wires every pair of sites in a goatnet with two Spock subscriptions, one
each way. `ory-narrow-repset` does the same for the Ory databases. Every subscription is created
with `forward_origins` empty: a site applies the changes its provider made, and does not pass on
changes that the provider received from a third site.

A subscription with forward_origins set in a mesh replicates in a loop. With `forward_origins`
set to `'{all}'` on three or more sites, site A applies B's change and passes it to C, C passes it
back to B, and so on, without end. Every subscription still reads `replicating`, and
`spock.exception_log` stays empty. `SpockSubscriptionNotReplicating` and
`SpockApplyExceptionLogged` therefore stay silent while the loop runs. A full mesh needs no
forwarding, because every site already subscribes to every other site directly.

So the install refuses it, and an alert fires if a subscription has it set.

## The install refuses it

The playbooks that run the two roles (`ops/ansible/site-bootstrap.yml` Phase 7B and 7D, and
`ops/ansible/spock-mesh-wire.yml`) first run `spock-forward-origins-check`, under the same
conditions. It stops the run with GB-351:

1. when `spock_mesh_forward_origins` or `ory_spock_forward_origins` is anything other than `[]`
   or `['none']`;
2. when any subscription, in any database, on this host's Postgres or on a peer's, has
   `spock.subscription.sub_forward_origins` set (anything but empty or `none`). The message
   names each one as `<host> <database>.<subscription>`.

The second check catches a subscription made by hand, or one made before this check existed. The
roles create subscriptions only `IF NOT EXISTS`, so they would otherwise leave it as it is. The
fix is to drop the subscription and run the playbook again; the role then creates it with
`forward_origins` empty.

A peer that does not answer over SSH is not read, and the run goes on: a site can be added
while another site is down. The role prints one `goatbuilder-owed:` line for each such peer,
naming it and the play that reads it once it is back (`spock-mesh-wire.yml --limit <this host>`);
goatbuilder keeps that line in the run record and prints it when the run ends. When this host
itself does not answer, the check still stops the run with GB-351.

The wiring itself goes on the same way. `spock-mesh-peering` and `ory-narrow-repset` reach every
peer they wire, so the playbooks that apply them (`site-bootstrap.yml` Phase 7B and
`spock-mesh-wire.yml`) first ask each peer of the role's own inventory walk over SSH
([`tasks/spock-peers-owed.yml`](../../ops/ansible/tasks/spock-peers-owed.yml)). When one does not
answer, the rest of that run wires only the peers that did: `spock_mesh_topology` and
`ory_spock_topology` become `explicit`, and their peer lists lose each peer that did not answer.
Each such peer is named on a `goatbuilder-owed:` line with the three runs that wire it once it is
back: the peer-side mirror on it, this site's `spock-mesh-wire.yml`, and `spock-drift-watch.yml` on
both. When every peer answers, nothing changes. A joiner none of whose peers answers is refused, as
it would wire nothing.

goatbuilder's joiner steps also run `spock-mesh-wire.yml` and `spock-drift-watch.yml` on each peer
the joiner names besides its founder. Those steps pass `spock_peer_owed_if_down`, so on a peer that
does not answer they print a `goatbuilder-owed:` line and end for that host
([`tasks/spock-peer-owed-if-down.yml`](../../ops/ansible/tasks/spock-peer-owed-if-down.yml)). The
founder's steps and the joining site's own steps do not pass it, and still fail when their host
does not answer.

During a run that leaves a peer out, the role writes `spock_mesh_expected_subscriptions` for the
peers it wired, so `SpockMeshSubscriptionsMissing` does not count the owed peer until the wiring
runs again.

The catalog is read by `files/spock-forward-origins.sh`, through
`docker exec -u postgres <container> psql` over the local socket, so no password is passed or
printed.

## Ory schema-readiness preflight

Before `ory-narrow-repset` changes either Ory database, its built preflight inspects both configured
Kratos and Hydra containers on every attempt. A container is ready only when Docker reports its
state as exactly `running` and its guarded health status as exactly `healthy`. An `exited`, `paused`,
`restarting`, or other non-running container, a healthcheck in `starting` or `unhealthy`, no
healthcheck, a missing container, or another inspection error keeps
the attempt failed. Exhaustion reports every failing container, its observed state, and, for an
inspection error, Docker's exit status and stderr. The inspection is read-only and retains the
role's existing retry count and five-second delay.

## An alert fires if a subscription has it set

The Phase 7B task also installs `spock-forward-origins.timer` on the host. Every minute it runs
the same script, which writes `spock_subscription_forward_origins{datname,subscription_name}`
to node-exporter's textfile directory: 1 when the subscription has forward_origins set, else 0. The
file is written to a temp file and then moved into place. The mgmt host's Prometheus scrapes the
local node-exporter and the peer's, and loads every file in `monitoring/rules/`.

| Alert | Severity | Fires when | Status |
|---|---|---|---|
| `SpockSubscriptionForwardOriginsSet` | critical | `spock_subscription_forward_origins == 1` for 2m, one series per database and subscription | built ([`rules/spock-forward-origins.yml`](../../ops/compose/mgmt-host/monitoring/rules/spock-forward-origins.yml)); measured by its promtool test ([`tests/spock-forward-origins.test.yml`](../../ops/compose/mgmt-host/monitoring/tests/spock-forward-origins.test.yml)) |

The alert reads only the subscription setting. It does not wait for the loop's symptoms, so it
fires while the subscription still reads `replicating`.

## A site's publisher host is its own

Each peer subscribes to a site at that site's publisher host: `spock_mesh_publisher_host`, or the host of its `signal_uri` when that is unset. A joining site whose `signal_uri` names its founder's enrolment name, and which sets no `spock_mesh_publisher_host`, advertised the founder's own host. The founder's subscription to it then pointed at the founder itself and failed, censored, after the joiner's own subscription was already made (measured in a VM founder run, join-node phase 13). `spock-mesh-peering` now refuses, with GB-441 and before it wires anything, a local publisher host that is also a peer's. The fix is to set `spock_mesh_publisher_host` to the address the other sites reach the site's Postgres at.

## The replicator password is read under the founder's name

The replicator password is one value for the whole goatnet (class `cluster` in [`newsite-secrets.sh`](../../ops/scripts/newsite-secrets.sh)). `spock-mesh-peering` and `ory-narrow-repset` read it as `<FOUNDER>_REPLICATOR_PASS` first, the founder being `join_founder_site` (the site's own id at the founder), and as the site's own `<SITE>_REPLICATOR_PASS` second. A machine that never ran a site's join holds the value only under the founder's name, and the founder-side mirror row of every later join runs from such a machine. Each role refuses, before it wires anything, when both names are empty, and names both.

## The replicator may connect to every database it wires

Each peer's subscriptions dial in as the replicator, a REPLICATION LOGIN with no database grants. A database open to PUBLIC lets it connect; `goat_admin` is closed to PUBLIC from its creation ([`01-databases.sql`](../../ops/postgres/spock/init/01-databases.sql), ADR 1296), so `spock-mesh-peering` grants the replicator CONNECT on each database it wires, at this site and at each peer, before the first subscription ([`tasks/replicator-connect.yml`](../../ops/ansible/roles/spock-mesh-peering/tasks/replicator-connect.yml)). It grants only where the login exists and lacks it, so a database open to PUBLIC is left as it is, and CONNECT is all it grants.

## Status

| Part | Status |
|---|---|
| Subscriptions created with `forward_origins` empty by both roles | built |
| Ory containers are both running and exactly healthy before repset work | built; measured by the production-task fixture in [`test-container-health.py`](../../ops/ansible/roles/ory-narrow-repset/tests/test-container-health.py) against a stand-in Docker CLI and by a focused local Docker Engine 29.1.3 check with disposable synthetic containers; not measured on a deployment |
| Install refusal of a non-empty setting, and of an existing subscription with forward_origins set (GB-351) | built; measured by [`test_three_sites.py`](../../ops/postgres/spock/tests/forward-origins/test_three_sites.py) (three postgres-spock sites in a full mesh, CI `postgres-spock.yml` job `forward-origins`): with `'{all}'` the role refuses and names all six subscriptions, and with `forward_origins` empty it passes |
| A peer that does not answer is named as owed and the check goes on; this host not answering still stops it | built; measured by [`tests/unreachable-peer/run.sh`](../../ops/ansible/roles/spock-forward-origins-check/tests/unreachable-peer/run.sh), the role's own tasks with `ansible-playbook` against a peer at a documentation address and a stand-in Docker CLI (CI `ansible-syntax-check.yml`); not measured on a deployment |
| The wiring goes on while a peer is down: a peer that does not answer is left out of both roles for the run and named as owed; a peer's mirror and drift-watch steps end as owed; a joiner with no peer answering is refused | built; tested by [`test_spock_wiring_peer_down.py`](../../tests/test_spock_wiring_peer_down.py), which runs the tasks `spock-mesh-wire.yml`, `site-bootstrap.yml` Phase 7B and `spock-drift-watch.yml` run before their roles, then the role's own peer walk, with `ansible-playbook` against a peer at a documentation address; not measured on a deployment |
| `spock_mesh_expected_subscriptions` counting an owed peer, so the alert names it until it is wired | designed, not built |
| A warning before the Spock wiring naming listed peers that are down | built: join-node's phase 0, for a joining core, runs [`spock-peers-answer.yml`](../../ops/ansible/spock-peers-answer.yml), which pings each peer the forward-origins check would read (the role's own `tasks/peers.yml`) and prints a `goatbuilder-warning:` line for each that does not answer, shown at the normal output level; it never fails the run. Measured by [`tests/peers-answer/run.sh`](../../ops/ansible/roles/spock-forward-origins-check/tests/peers-answer/run.sh) against a peer at a documentation address (CI `ansible-syntax-check.yml`) and by `joinnode` and `runner` unit tests; not measured on a deployment |
| `spock_subscription_forward_origins` from the timer's script | built; measured against real Spock by the same test (1 for every subscription with `'{all}'`, 0 with it empty) |
| `SpockSubscriptionForwardOriginsSet` | built; measured by promtool |
| The timer running on a deployed mgmt host | built, not measured on a deployment |
| Refusal of a local publisher host that is also a peer's (GB-441) | built; tested by [`test_spock_mesh_publisher_host_not_shared.py`](../../tests/test_spock_mesh_publisher_host_not_shared.py), which runs the role's own tasks with `ansible-playbook`; not measured on a deployment |
| The replicator password read under the founder's name first, the site's own second, in both roles | built; tested by [`test_replicator_password_reads_the_founders_name.py`](../../tests/test_replicator_password_reads_the_founders_name.py), which runs each role's own resolve and refuse tasks with `ansible-playbook`; not measured on a deployment |
| The replicator may connect to each database it wires, at this site and each peer, before the first subscription (`goat_admin` is closed to PUBLIC) | built; tested by [`test_spock_mesh_replicator_connect.py`](../../tests/test_spock_mesh_replicator_connect.py), which runs the role's own task file with `ansible-playbook` against `postgres:16`; not measured on a deployment |
| An alert on the loop's apply rate, as a second signal | not built |
| Demonstrating the loop itself in CI | not built: the test writes no rows, so no loop runs in CI |
| `spock_mesh_expected_subscriptions{datname}` written to node-exporter's textfile directory by this role and `ory-narrow-repset`, one per declared peer site for each database each wires; `SpockMeshSubscriptionsMissing` fires when fewer replicate, including a subscription that never started | built; measured on a five-site Docker mesh and by promtool; the files by `roles/spock-mesh-peering/tests/test-expected-metrics.sh` |
| Room for the mesh's slots: 64 replication slots and 64 WAL senders per site in the postgres-spock image (#2292), one per other site for each replicated database and one for a streaming standby ([`ops/postgres/spock/README.md`](../../ops/postgres/spock/README.md), "Slot and sender capacity"); takes effect at a Postgres restart, a pair's standby first | built; not measured on a deployment |
| Room for the mesh's background workers: `max_worker_processes` 96 (#2292), for D × N + 3 Spock and replication workers at D replicated databases and N sites, and 8 parallel workers (same section) | built; measured in a Docker mesh of three, four and five sites (12, 15 and 18 workers; 16 held four sites), and with 48 at five and eleven sites (18 and 36 workers, all 60 and 330 subscriptions `replicating`); not measured on a deployment |
