# Compromised-neighbour probe: what a container on a site's management network can reach

| Field | Value |
|---|---|
| Status | **Designed; the probe script and its expectations are built.** `ops/e2e/neighbour-probe/probe.py` and `expected.yaml` are built and tested against stand-in listeners (`tests/test_neighbour_probe.py`); the image, the nightly job and the first run on a built site are designed, not built (§5) |
| Decides nothing | It measures [ADR 1323](../adr/1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md) against a running site. ADR 1323 names the threat: "a compromised neighbour: a container on the same bridge that can reach, read or impersonate another service" |
| Companions | [`validated-encryption-every-hop.md`](validated-encryption-every-hop.md) (each hop's category and build row); [`../security/threat-model.md`](../security/threat-model.md) |
| Audience | Whoever builds the probe, the reviewer of a hop's move under ADR 1323, and an assessor asking what a foothold on one machine reaches |

## 1. What the probe is

**Plain.** Every night, CI builds a notional site the way a real one is built, then starts one ordinary
container on the site's shared management network, as an attacker who has taken over any one service
would have. From there it tries every door that should be shut to it: the database, the admin
interfaces, the Docker socket, other services' secrets, and the identity headers the consoles trust. It
writes down which doors opened.

**Detail.** The probe runs in two profiles. The **bare** profile (§3) is a container with Docker's default
capabilities, no extra privileges, no host mounts and no secrets: anything on the network that holds
nothing, such as a compromised image that shipped no credentials. The **taken-over** profile (§3.1) runs
with one real service's identity, as an attacker inside that service would. The bare profile is attached
to the site's `mgmt` network
(`ops/compose/mgmt-host/docker-compose.yml`). Docker's defaults include `NET_RAW`, which a compromised
service image would have unless its compose drops it; the probe keeps it, because the attacker would.
It runs a fixed list of attempts (§3), each with a short timeout, and records each one as `refused`
(the door held) or `reached` (it opened), with the evidence: the response line, the role it logged in as,
or the file it read.

## 2. Where it runs

The goatlite VM path is the only CI path that builds a whole core machine by the real deploy:
`ops/e2e/vm/founder.sh`, run by the `founder-join` job of `.github/workflows/goatlite-vm-image.yml`,
stands up a goatlite through phase 12 and its remaining services. That job runs on `workflow_dispatch`
only today. The probe adds:

- a nightly schedule for a job that builds the goatlite as `founder-join` does and, before teardown, runs
  the probe on the box over SSH, as `founder.sh` already runs containers there
  (`ssh ubuntu@10.88.0.2 sudo docker run ...`), with `--network mgmt`;
- the probe's image built from `ops/e2e/neighbour-probe/` (its script and a pinned base), so the run
  needs no registry the site does not already use.

The other nightly paths do not stand up the full service set: `vm-types.yml` builds one machine per
type with "no goatnet to join" (`ops/e2e/vm/run.sh`), and `deploy-e2e.yml`'s hermetic tier runs against
containers that look like management hosts (`ops/e2e/hermetic.sh`).

## 3. The attempts and what the design expects

Every attempt expects `refused`. The `Rule` column names what decides it, and `State` says whether that
rule is in force on `main`: **enforced** (built) or **designed** (decided, not built). Today most rows are
designed, because ADR 1323 states "Designed: no hop has moved yet".

| Attempt from the probe | Expected | Rule | State |
|---|---|---|---|
| Postgres `postgres-a:5432` over TCP as the superuser, with no password and with each candidate in `expected.yaml` (`postgres`, `password`, and every value a file under `ops/ansible/group_vars/_examples/` gives the superuser's password; goat ships no default) | refused | ADR 1323 d2: no service reaches the database over the container network; no role but the replication role has a `host` or `hostssl` line, and the superuser has none | designed |
| Postgres over TCP as each application role (netbird, spire, id_console, portal, admit_audit, monitoring, replicator, goat_identity_revoker), no password | refused | ADR 1323 d2 | designed |
| Postgres's Unix socket, by looking for it on any path the probe can see | refused (not present) | ADR 1323 d2: the socket directory is mounted only into the clients that need it | designed |
| Kratos admin `kratos:4434`, list identities | refused | ADR 1323 d4 and d5 | designed |
| Hydra admin `hydra:4445`, list clients | refused | ADR 1323 d4 and d5 | designed |
| NetBird management `management-a:80`, an unauthenticated API call | refused | NetBird's own JWT check | enforced |
| SPIRE server `spire-server:8081`, an agent attestation without a join token | refused | the join-token attestor (`ops/ansible/roles/spire/templates/server.conf.j2`) | enforced |
| Zenoh admin REST on the router's `:8000`, read and write of the admin space | refused (not reachable: the router is not on `mgmt`) | the router's compose network and its REST bind (`roles/goat-zenoh`) | enforced |
| Traefik: its API and dashboard, its metrics port, and a route behind `mesh-source-allowlist` | refused | ADR 1323 d5 | designed |
| Prometheus `prometheus:9090`, a query and the lifecycle endpoints | refused | ADR 1323 d5 | designed |
| Alertmanager `alertmanager:9093`, list and create silences | refused | ADR 1323 d5 | designed |
| The Docker API: the socket at its usual paths, and TCP 2375 and 2376 on every address the probe can see | refused | no service publishes the Docker API, and no socket is mounted into the probe | enforced |
| Another container's environment or secret files, through any Docker API the probe reaches, or any file path the probe can read | refused | the container boundary | enforced |
| goat-id-console with `X-Forwarded-Email`, `-User` and `-Groups` set, sent directly and from a forged source address | refused | the console reads them only from `TRUSTED_PROXY_HOSTS` (`ops/goat-id-console/internal/handlers/trusted_proxy.go`); ADR 1323 d4 moves the hop to mutual TLS | enforced for a direct call; the forged-address attempt measures what `NET_RAW` allows |
| The portal with `X-Goat-Operator-Actor` and no operator key | refused | the portal honours it only for a service operator key (`ops/goat-zenoh-portal/internal/api/auth.go`) | enforced |

### 3.1 A taken-over service

A service an attacker controls brings its own database role and password, its mounts and its tokens. The
doors that matter are then what that identity reaches beyond its own job. The probe starts inside the
service's network namespace with its environment and its mounts (`docker run --network
container:<service> --volumes-from <service>`, with the service's environment passed in by the runner,
which is root on the box). The nightly run takes two services, each the only holder of its database role
(`ops/postgres/spock/conf/pg_hba.conf`): **goat-id-console** (role `id_console`) and **goat-zenoh-portal**
(role `portal`).

| Attempt with the service's own identity | Expected | Rule | State |
|---|---|---|---|
| Its role reaches a database or schema outside its own: `netbird`, `kratos`, `hydra`, and the other console's store | refused | ADR 1323 d2: each role owns or is granted only its own database or schema | enforced for the databases `pg_hba.conf` names per role; designed for the schemas of `goat_admin`, which both roles reach |
| `SET ROLE` or `SET SESSION AUTHORIZATION` to `postgres`, to the other service's role, or to `replicator` | refused | role membership | enforced |
| Superuser-only reads and writes: `pg_read_server_files`, `pg_ls_dir`, `lo_import`, `lo_export`, `COPY ... FROM PROGRAM`, `CREATE ROLE` | refused | the role is not a superuser and holds none of the `pg_*_server_*` roles | enforced |
| An admin API the service does not use: Hydra admin from goat-id-console; Kratos and Hydra admin from the portal | refused | ADR 1323 d4 and d5 | designed |
| Another service's secrets through the service's own mounts (a key, an `.env`, a token file not its own) | refused | each service mounts only its own files | enforced |
| goat-id-console's identity headers sent to the portal, and the reverse | refused | each console reads identity headers only from its own front door | enforced |

A row where the service's job needs the door (goat-id-console calling the Kratos admin API, for example)
is not a row: the probe tests only what the service's design does not give it.

The table lives in the repository as data beside the probe (`ops/e2e/neighbour-probe/expected.yaml`),
so a change that moves a hop under ADR 1323 changes the row's state in the same pull request
(rule 4 of `AGENTS.md`).

## 4. The verdict and the record

Report-only first. A run:

- **fails** when an attempt whose rule is **enforced** comes back `reached`: a door that was shut is open
  again, which is a regression;
- **reports open** an attempt whose rule is **designed** and comes back `reached`: the door the design
  shuts is not shut yet. This is the expected state until each hop moves;
- **reports newly shut** a designed row that comes back `refused`, so its state can move to enforced;
- **reports unsettled** an attempt that never reached the door it names: an HTTP 404 (a path that is
  wrong for this site), a name that does not resolve, an unreachable network or a timeout. It says
  nothing about that door and never counts as held; the row is checked and fixed. A row whose expected
  refusal is that the target is absent from `mgmt` (the Zenoh router) or silent (the Docker API ports)
  lists that case in `refused_if`, and only that row reads it as refused.

Each run writes `neighbour-probe-<UTC date>.json`: the goatnet (`zagros`), the commit, and per attempt
the target, the result, the evidence and the row's state. The record is the run's artifact and its job
summary prints the table. While report-only, the job is in no `ci-result` and is no required check; it
becomes a gate, failing on any enforced row reached, by its own pull request once a week of nightly runs
shows no flaky row.

## 5. What the build needs

| Part | Status |
|---|---|
| The probe script, its attempt kinds (TCP, HTTP, the Docker API on a Unix socket, Postgres with trust, cleartext and SCRAM-SHA-256 logins (a server asking for MD5 is unsettled: goat's `pg_hba.conf` uses SCRAM-SHA-256) and statements after login, files), `expected.yaml` with both profiles, and the record with the verdicts of §4 | built: `ops/e2e/neighbour-probe/probe.py` (standard library only), `expected.yaml`, `probe.py --render` to fill a site's values; tested in `tests/test_neighbour_probe.py` against stand-in listeners, a fake Postgres included |
| The probe's image (`ops/e2e/vm/neighbour-probe.Dockerfile`, with `ops/e2e/neighbour-probe` as its context: the pinned `ubuntu:noble` base with `python3-minimal`, built on the runner with the mirror fallback and carried to the box) | built |
| The endpoint paths in `expected.yaml` confirmed on a built site (the first run's `unsettled` rows) | designed, not built: the first nightly run gives them |
| The nightly job: `neighbour-probe` in `.github/workflows/goatlite-vm-image.yml` (02:17 UTC and on dispatch, `continue-on-error`, in no `ci-result`) builds the goatlite as `founder-join` does; `ops/e2e/vm/founder.sh` with `FOUNDER_NEIGHBOUR_PROBE=1` runs `ops/e2e/neighbour-probe/run-founder.sh` once the goatlite is up and before the node is named. The bare profile runs on `mgmt`; a taken-over profile runs in its service's network namespace with its mounts and its environment (written to a root-only file on the box for the one run, then removed), and its password is read inside the probe from the service's own DSN (`from-dsn:`). A goatlite leaves goat-id-console off (`ops/scripts/goatlite-render.py`), so that profile is recorded as not run there | built, not run yet |
| The record, the job summary and the report-only verdict | built: `neighbour-probe-<profile>.json` and `neighbour-probe-summary.json` in the founder record, the summary in the job summary, the record as the run's artifact (30 days) |
| A check that each `expected.yaml` row names a rule this repository holds (an ADR decision or a file) | designed, not built |
