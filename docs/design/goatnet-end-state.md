# A goatnet's declared end state

| Field | Value |
|---|---|
| Status | **Built** (2026-10-29/30): the catalog, the derivation, the grades with all six edge kinds, the flag every deploy obeys, both avenues, the CI gates |
| Decision | [ADR 1206](../adr/1206-goatnet-declared-end-state.md), realising [ADR 1125](../adr/1125-fleet-reconciliation-join-and-graduation-sets.md) for service presence |
| Commands | `goatbuilder endstate <site>` · `ops/scripts/goatnet-endstate.sh <site>` · `python3 ops/goatbuilder/endstate/endstate.py model <site>` |
| Files | `ops/goatbuilder/endstate/catalog.yaml` (what each service is), `endstate.py` (derive, observe, grade, check), `edges.py` (the zenoh, NetBird and secrets edges), `baseline.txt` (today's declaration gaps), `ops/goatbuilder/fixtures/endstate/`, `ops/ci/check-role-honours-presence-flag.py` |
| Errors | GB-066 (cannot derive or read), GB-067 (a new or stale declaration gap), GB-068 (not in its declared end state) |

## What it answers

`goatbuilder endstate <site>` answers one question: is this goatnet running exactly what it says it should, and is each of those services up, healthy, doing its job and wired to the services around it? It reads only. Exit 0 means yes; 3 means something is off, and every off grade is printed with its reason.

```text
goatbuilder endstate zagros-dev                 # derive, read the host once, run the assay, grade
goatbuilder endstate zagros-dev --no-assay      # skip the acceptance rows (functional reads unknown)
goatbuilder endstate zagros-dev -o json         # one check per service and per orphan
python3 ops/goatbuilder/endstate/endstate.py model zagros-dev   # the derived end state alone, no host read
```

## Where the end state comes from

**Plain:** nothing new is typed out per goatnet. A catalog says what each service is; each goatnet's existing configuration says which services it runs and on how many machines; the end state is the two joined.

**Detail.** Five sources each answer part of "which services does this goatnet run", and none answers all of it. Measured 2026-10-29:

| Source | What it actually declares |
|---|---|
| `ops/pins/fleet-pins.yaml` | Versions. It renders all 31 components for every founder member (zagros, zagros-dev, zagros-prod, zagros-cloud) and declares absence only for joiners (`absent: true`) |
| group_vars `<name>_enabled` flags | Presence for about 20 services; the rest have no flag at all |
| `isitup_services` | The served names and their health paths (35 on zagros-dev, 45 on zagros) |
| repo ledger `ops/ansible/roles/*/deploy-history.yml` | Rollback host rows: 4 of zagros-dev's 31 pinned components carry an zagros-dev row |
| whichever plays were run | Everything else: minio, airdefenders, goat-get, goat-docs, admit-audit and lan-dns run on zagros-dev with no flag of their own in any role |

The end state therefore uses each source only for what it is authoritative for:

| Fact | Read from |
|---|---|
| What a service is: containers, class, ledger, served names, OIDC clients, SPIRE paths, acceptance tokens | `ops/goatbuilder/endstate/catalog.yaml` (not per-goatnet) |
| Whether the site runs it | the site's group_vars flag (else the role default, else the catalog's default) where the service has one; otherwise the pin table and the every-site rule (`present: {every_site: true}`): every site that replicates runs every service a site cut off from the others needs, a founder and a joiner alike ([ADR 1165](../adr/1165-island-mode-multi-writer-every-site-admits.md), gate group I; [ADR 1233](../adr/1233-a-joiner-runs-the-replication-core.md)). No row is founder-only. A pin that merely renders a component is its version, not a presence vote; only `absent: true` speaks to presence |
| Which machines | the inventory group; the observability class on `<site>_obs_hosts` when `has_obs_host: true`, else on the management host |
| The served name and health path | the site's `isitup_services` row |
| The declared version | the site's rendered `pins.yml` |

Every presence declaration consulted must give the same answer: an `absent: true` against a flag that says on is a **contradiction**; none at all is **undeclared**. Neither is guessed.

A service the site turns off carries a `reason`: the declarations that say so, worded for a person ("`isitup_enabled` is false in group_vars"); the grade reads it as N/A. A service the end state declares at every site that a joining site does not run yet is not absent: it carries the catalog's `gap` ("declared, not yet built at this site", with the gate row that closes it: I1 and I4 for the admin surfaces; or, when no gate row does, the decision it waits on), and the grade reads it as `GAP`, never N/A. A gap may name a site switch that closes it (`closes_with`): the NetBird dashboard's gap closes at a joining site that sets `netbird_dashboard_read_only`, which then runs the dashboard container alone, on its `dashboard` route, with its own client `netbird-dashboard-<site_id>` (the gap's `containers`, `surfaces` and `oidc_clients`); the switch is not a presence vote, so a founder's value is never read. The grade, acceptance and the `join-node` plan all print the same text, so they cannot disagree. Built (`absent_reason` and `gap_at` in `endstate.py`, `declared_gaps` in `ops/validation/run-acceptance.py`).

`endstate.py not-running <site> <service>` prints that same text, the gap or the reason, when the site runs no such service, and nothing when it runs it. `ops/scripts/create-founder-identity.sh` writes it for the portal into the goat context it installs (`portal_absent` in `profile.toml`; on a re-run with the same leaf only that line is brought in line), and `goat status` reads the portal row of such a context as N/A with that text instead of probing a portal the site does not run. A joining site's context therefore passes `goat status` while its portal is a gap. Built (`not_running` in `endstate.py`, `probe_portal_any` in `crates/goat-cli/src/cmd/status.rs`), tested in `tests/test_goat_status_declared_absent_portal.py` and `a_portal_the_site_declares_absent_reads_not_applicable`.

**The flag is what the deploy obeys.** Each role (or play) that deploys a catalog service reads the service's flag: the role's `tasks/main.yml` imports its tasks under `when: <name>_enabled | default(true) | bool`, its rollback-ledger dependency carries the same condition (so a skipped deploy writes no ledger row, F-530), and the observability plays bring up only the services the site's `prometheus_enabled`, `alertmanager_enabled`, `grafana_enabled` and `obs_exporters_enabled` select. Unset means on, so no site's deploy changed when the guards landed. `ops/ci/check-role-honours-presence-flag.py` refuses a catalog service whose flag no deploying code reads.

## Declaring a goatnet's shape

**Plain:** to run without a service, set its flag to false in the goatnet's group_vars. To run on one machine, declare no observability host.

| The goatnet | Declare in `ops/ansible/group_vars/<site>_hosts/vars.yml` |
|---|---|
| has no Grafana | `grafana_enabled: false` (likewise `prometheus_enabled`, `alertmanager_enabled`, `obs_exporters_enabled`) |
| has no sandbox | `zenoh_sandbox_enabled: false` |
| has no notional pub/sub | `synth_vendors_enabled: false` |
| runs a service no flag names yet | `<catalog var>: true`, the `var:` its catalog row names (e.g. `minio_enabled`) |
| runs on one machine | `has_obs_host: false`; the observability services are graded on the management host |
| is a joiner | `goatnet_founder: false`; every service reads present, as at the founder. What it does not run yet reads `GAP` with its gate row: the admin surfaces (the NetBird dashboard, the portal, the id console, the onboarding engine; I1, I4) (ADR 1233). Mesh DNS is not a gap: `join-node` runs it (I3, ADR 1235) |
| should not run a pinned component | `absent: true` for the member in `ops/pins/fleet-pins.yaml` (then regenerate and re-sign the pins) |

`python3 ops/goatbuilder/endstate/endstate.py model <site>` prints the result: every service with present, absent, undeclared or contradicted, and the declaration behind each answer.

**What a single machine gives up.** The site has one failure domain: a host fault takes the control plane and the observability that would report it down together, and the obs stack's disk and CPU contend with the services it watches. The end state grades the same services; it does not hide the trade.

## The grades

**Plain:** every service the goatnet declares is checked five ways, and its connections to the identity and security services are checked one by one.

| Grade | PASS means | Read from |
|---|---|---|
| presence | the declarations agree it runs here | the model |
| deployed | the host ledger's newest row is `action: deploy` and names the declared digest; for a serving surface (goat-get, goat-docs) the row's `served` payloads are also the ones main declares, judged by `ops/scripts/served-payloads.py` | `/var/lib/goat/<ledger>/deploy-history.jsonl` |
| active | every catalog container is running; a one-shot (a migration) exited 0. A service with no container of its own (pgBackRest, inside the database container) is active when its acceptance rows pass, FAIL when one fails, UNKNOWN otherwise: an empty container list is never read as running | `docker inspect`; for a service with no container, the assay rows |
| healthy | the docker healthcheck is `healthy`, and isitup's probe of the declared health path matches the row's `expect_codes` (default `2\|3`) | the container's own address, as isitup probes it |
| functional | every acceptance row whose `requires` names one of the service's tokens passes, less a site-wide row its catalog entry excludes (`assay_exclude`) | `goatbuilder assay` rows (ADR 1115) |

**Edges** are the zero-trust threads between services:

| Edge | Wired means |
|---|---|
| route `<name>` | the served name resolves on the site's host, the certificate it presents verifies for that name, and the front door does not answer 404/502/503/no answer. A row declaring `probe_front_door: false` (or `probe_gate: false`) is not a front door and is skipped |
| oidc-client `<id>` | the client exists in Hydra's admin API and one of its redirect URIs is on the service's own name. A service whose sign-in a site switch turns on (catalog `oidc_clients_when`, MinIO's `minio_operator_idp_enabled`) declares its clients only where the switch, or its role default, is true; a switch the model cannot decide keeps them, and so does one set for the site's hosts where the model does not read (host_vars, a parent inventory group, `group_vars/all/`) (built) |
| spiffe `<path>` | SPIRE has a registration entry for `spiffe://<trust domain><path>` |
| zenoh-cert | the fabric client's certificate (read from its container's environment or its mounted cert) chains to the router's root CA, is unexpired, and its CN is named by an ACL subject |
| zenoh-grant `put\|sub <key>` | the router's live `access_control` (its rendered `config.json5`, parsed on the host) allows the client's CN each key its catalog `zenoh:` row declares, decided as zenohd 1.9.0 decides: a deny inside a subject wins over that subject's allows, the first allow across subjects wins, otherwise `default_permission` |
| zenoh-denied `put <key>` | the paired negative: a put on the operator-audit trail (`ops/audit/operator/…`) and on a key no service declares is refused to the client; an allow is an over-grant |
| netbird-path `<GROUP>→INFRA <proto>/<port>` | the site's declared matrix (`ops/ansible/netbird_acl_matrix.yml`, the founder's for a joiner) admits the group on the port (tcp/443 for any front door; the catalog's `mesh.reach` for the router and DNS), and the live account carries one of the admitting rules enabled |
| netbird-closed `<GROUP>→INFRA <proto>/<port>` | the paired negative: the catalog's `mesh.internal` ports (postgres 5432, MinIO 9000) are admitted to no participant group (OBSERVER, DEVELOPER, MONITOR) |
| netbird-acl declared-only | on the NetBird management service: every enabled live policy is one the matrix declares and none is an All-group rule (ADR 1185); read with `<SITE>_NB_API_TOKEN` |
| secrets | every secret the service's deploy play templates (`lookup('env', …)` bindings it references) is available to a deploy from this checkout: the shell, the declared posture's references, and, until ADR 1186 retires them, the main checkout's legacy `.envrc.local.d/*.envrc`, which the grade names. Names only; no value is read |

**Orphans** are the negative side: a container, Hydra client or SPIRE entry (other than the agents) that no present service declares. A client or entry left behind is still a way to obtain a credential, so it fails the verdict.

**UNKNOWN and UNOBSERVED are different.** UNKNOWN is a grade that exists but could not be read this time (a host unreachable, the assay not run); it keeps the verdict red. UNOBSERVED is a grade nothing could read because the service declares no signal for it (no healthcheck and no isitup row; no acceptance row; no deploy ledger). It is counted and listed apart, as ADR 1125 separates coverage from sync and health, and `--strict` fails it.

## Both avenues and CI

`goatbuilder endstate` and `ops/scripts/goatnet-endstate.sh` run the same `endstate.py` (ADR 1201). goatcore's CI (`goatbuilder-pr.yml`) runs:

- `endstate.py --self-test`: the edge primitives on their own (the JSON5 reader on comments, unquoted keys and `//` inside strings; key-expression inclusion with `*`, `**`, `$*` and verbatim `@` chunks; the zenoh decision order; NetBird port ranges and bidirectional rules), then three fixtures: a single-host site in its end state (exit 0), a site with its own obs host and no Grafana or sandbox (exit 0, both absent, no orphans), and a site with orphans, a missing OIDC client, a contradiction, a dead container, an over-granted fabric publisher, a participant path to postgres and a missing secret (exit 3, each named);
- `check-role-honours-presence-flag.py --self-test`: the checker's own cases;
- `check-role-honours-presence-flag.py` on the whole catalog, **built**: it judges every row whose deploying code is in goatcore, so a goatcore role or play that does not read its flag fails CI. A row deployed from a sibling repository names it under `home:` (goatstuff, goatrodeo) and is printed as SKIP while its code is absent. Because a SKIP is an escape from the check, each `home:` row must also be listed in `ops/ci/presence-flag-allowlist.txt` as `home: <service> <repository>` with a reason; an unlisted one, or one listed with another repository, is refused, and a listed one whose row lost its `home:` is stale. A row refused for a known reason is on the same list, printed as KNOWN with the reason; a listed row that stops failing makes its line stale, and the check refuses it. Every entry needs a reason, and CI holds the list to the pull request's base (`--base`): an entry the base does not list is refused, so the list only shrinks. Today the list holds `brief`, whose deploying code is in none of goatcore, goatstuff, goatrodeo or goatenv;
- `parity-endstate.sh`: both avenues print the same lines and exit the same on every fixture;
- the binary's unit and golden tests.

Two checks need a deployment's configuration, so they run only on an assembled tree (goatcore at its pinned commit plus the deployment's overlay), in that overlay's own CI:

- `endstate.py check`: every governed site models, every catalog row is well formed, and the overlay's `baseline.txt` only shrinks (GB-067);
- `check-role-honours-presence-flag.py` on the whole catalog of an assembled tree: every catalog flag is read by the code that deploys the service, the rows with `home:` included, since their roles are in that tree. **Designed, not built**: neither goatenv's CI nor goatstuff's runs it today. Run by hand on goatcore with goatstuff's and goatrodeo's `ops/ansible/` laid over it, every row but `brief` reads its flag.

In goatcore alone, `ops/ansible/group_vars/` holds only `_examples` and `all.yml`, so `check` models the governed sites from role defaults and reports `baseline.txt` rows that hold only with the deployment's configuration. goatcore's CI running `check` against the example overlay is **not built**.

The assay runner accepts the model: `run-acceptance.py --endstate <model.json>` (the `endstate.py model` output is the file). A row that requires any service the site declares absent is N/A, since it cannot pass without that service, and its evidence names the present services it would also have checked (`not checked by this row: …`). A service the model declares present (`present: true`; an undeclared service is not counted) that some row requires, where every such row is N/A for that reason, reads UNKNOWN as a row of its own, `coverage:<service>`, so the absence of one service cannot leave another unchecked without saying so. A coverage UNKNOWN fails the run (exit 1), before the rule for a run in which nothing passed; every other UNKNOWN keeps the runner's exit rules (non-zero only under `--require-pass`). Only tokens a service owns count; a capability token such as `spock-mesh-peering` names no service. `--plan` lists the same rows and services. **Built**, in the runner's self-test.
