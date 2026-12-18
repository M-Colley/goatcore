# Scheduling a guard that reads live state

A guard that reads the running mesh cannot run in PR CI, so it tends to run
nowhere. A guard
nobody runs is indistinguishable from no guard.

This doc is the decision about where such guards run, and — more importantly —
what a scheduled job on a mgmt host owes the person who later has to work out
whether it was involved in an incident.

## 1. Where it runs, and why not GitHub

| Option | Verdict |
|---|---|
| GitHub-hosted runner, token in repo secrets | **Rejected.** |
| Self-hosted runner on the mesh | Viable, unnecessary here. |
| **systemd timer on the goatnet's mgmt host** | **Chosen.** |
| Named person, named cadence, no automation | Rejected as the *whole* answer; kept as half of it. |

**Why not GitHub.** The check needs an admin-scoped NetBird PAT — listing setup
keys is admin-only and the setup key is the entire baseline. Actions secrets are readable by any
workflow on a same-repo branch. A repo secret would therefore convert *push
access to this repo* into *NetBird admin on a production goatnet*. That trades a
preventive control away to buy a detective one, which is a bad trade at any
detection value.

Note the tempting wrong reason to reject it: reachability. The NetBird
management API is the enrolment endpoint and is public by construction, so a
GitHub-hosted runner **is** a sufficient vantage point for this particular
check. Public reachability made the hosted runner *possible*; it never made it
*right*. Guards that read a mesh-internal surface (the portal, say) are excluded
by reachability as well — but do not reach for that argument when the real
objection is the credential.

**Why the mgmt host.** It already holds a token for this API. Running the audit
there adds no new credential exposure — the read happens where reads of this API
already happen.

**Why "a named person on a named cadence" is not the whole answer.** It is what
we already had. The check depended on somebody remembering, and nobody did.
But it survives as half the answer, because a timer **detects** and a person
must **act**. Automating
detection without naming a responder moves the silence one step later.

## 2. What a background job on a mgmt host owes you

The failure mode this guards against is not "the job breaks". It is *an incident
six months from now where the job is a suspect and there is no evidence either
way*. Each rule below exists to make the job cheap to exonerate.

**It must be visible when it is working, not only when it fails.** The audit
writes `mesh_membership_reconcile_last_run_timestamp_seconds` to the
node_exporter textfile collector on every successful read. A timer that died,
a host that lost its token, and a mesh that stopped answering then all look the
same honest way: a number that stops moving. A job whose only trace is a journal
line nobody greps is invisible by default.

**Its exit code must mean exactly one thing.** `0` = the mesh was read and no
declared-absent group has come back. `1` = a deliberate removal is present
again. `2` = the mesh was not read at all, which says *nothing* about
membership and must never be read as clean.

**It must not fail for a backlog.** The audit gates on reverted removals, not on
drift, because standing drift rows would leave the unit permanently failed —
and a permanently failed unit is muted, then ignored, then invisible.

**It must be provably not the cause.** The unit is read-only against the mesh
(four GETs) and confined against the host: `ProtectSystem=strict`,
`NoNewPrivileges`, an empty `CapabilityBoundingSet`, and `ReadWritePaths`
limited to its report directory and the textfile directory. Whatever changed on
that host, this did not change it.

**It must not collide.** `RandomizedDelaySec=600` and a schedule offset from the
host's other timers, plus `Nice=10` and idle IO. Two unrelated jobs firing on
the same second is how they end up in each other's incident timelines.

**`enabled: false` must tear it down.** Not skip — remove: stop, disable, delete
the units, the script, the env file, and the stale metric. A gate that only
declines to redeploy leaves a timer running on a host with nothing in the repo
admitting it exists, which is the precise shape of an untraceable background
process.

**Its credential must be its own.** A dedicated service user per goatnet
(`svc-zagros-membership-reconcile`, `svc-zagros-prod-membership-reconcile`), minted
explicitly by `ops/scripts/netbird-service-identities.py <goatnet> --mint`
(identity `membership-reconcile` in `ops/netbird/service-identities.yaml`) rather
than as a side effect of a playbook — creating a mesh admin is a decision, not a deploy
step.

Be honest about what that buys. NetBird has no read-only role that can list
setup keys, so the dedicated user is still `role: admin`. It is **not** least
privilege. It buys two real things: revocation without collateral (a shared token serves other surfaces), and attribution — its reads appear in the activity log as this service
user rather than as another anonymous admin uuid.

## 3. Operating it

```bash
# install / update
cd ops/ansible
OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES aws-vault exec usareur-af --no-session -- \
  ../scripts/ansible-preflight.sh -i inventory/mgmt-hosts-mesh.ini \
  mesh-membership-reconcile.yml -e target=zagros_hosts

# remove it, properly
... mesh-membership-reconcile.yml -e target=zagros_hosts \
    -e mesh_membership_reconcile_enabled=false

# on the host
systemctl list-timers mesh-membership-reconcile.timer
journalctl -u mesh-membership-reconcile.service -n 50
cat /var/lib/goat/membership-reconcile/last-run.txt
```

| Series | Read it as |
|---|---|
| `mesh_membership_reconcile_last_run_timestamp_seconds` | Stops moving ⇒ the audit is dead. This is the one to alert on. |
| `mesh_membership_reverted_total` | Non-zero ⇒ a deliberate removal came back. Expected 0 by construction. |
| `mesh_membership_drift_total` | The backlog. Non-zero today and not an alarm. |
| `mesh_membership_unknown_baseline_total` | Peers the check *cannot speak about*. Not clean, not dirty. |

The timer's output is discoverable, not pushed; reading it is the named-owner half of §1.

**And do not treat the metric as the whole answer.** That is why the unit *also* fails: a red
`systemctl --failed` is a second, independent surface that does not depend on
the Prometheus path being healthy. Two surfaces is not belt-and-braces here, it
is the minimum — a guard whose only signal rides one pipeline inherits every
outage of that pipeline.

## 4. Adding another guard — the contract

A second guard is its own role that **conforms to this contract**, not an entry
in a shared list. That is a deliberate reversal of a proposal made on the
session bus on 2026-08-14, and the reasons are worth stating because the
opposite instinct is the usual correct one:

- **The first instance has not run in anger yet.** At the time of writing, the
  membership audit has never fired on a real mgmt host. Generalising an
  abstraction over one unproven implementation and one unbuilt one is the wrong
  order, whatever the line count says.
- **The differences are not config.** The provenance guard (ADR 1130) needs two
  credentials on two planes, a portal service key written into the portal's
  hot-reload key directory, a rendered allowlist file, and a per-goatnet
  enforce/report-only flag. A list-driven role covering that needs conditional
  *install* logic per entry, which is where list-driven ansible roles stop being
  simpler than two roles.

So: **two roles, one contract, and fold at three.** Two bespoke roles is
tolerable; three is the duplication
[ADR 1016](../adr/1016-complexity-budget-substrate-encapsulation.md) exists to
prevent. The fold is a named follow-up once both have run in production long
enough to show which parts are genuinely common.

Conform to these, and folding later is mechanical rather than a redesign:

| | |
|---|---|
| **Units** | `<guard>.service` + `<guard>.timer`, `Type=oneshot`, `Documentation=` pointing at this doc. |
| **Exit codes** | `0` read + clean · `1` the condition the guard exists to catch · `2` **the source could not be read**, which says nothing and must never be taken as clean. |
| **Never fail on a backlog** | Gate on the regression, not on standing debt. A permanently failed unit is muted, then ignored, then invisible. |
| **Metrics** | `<guard>_last_run_timestamp_seconds` written to the node_exporter textfile dir on every successful read, plus one gauge per condition counted. Atomic write. Stamped only after all reads succeed. |
| **Metrics directory** | Built. Only [`ops/ansible/tasks/node-exporter-textfile-dir.yml`](../../ops/ansible/tasks/node-exporter-textfile-dir.yml) creates the node_exporter textfile dir; a role includes it and never sets the directory's owner or mode itself. Root owns the directory, mode `01775`: group 65532 can add files; each writer replaces only its own. The mesh-health meter (uid and gid 65532) writes its file there by tmp+rename. Any container running as uid or gid 65532 on that host can add textfile metrics there. On the goat-obs stack the directory is `/opt/<site>-obs/expected-vendors/textfile`, and `obs.yml`, which hands the rest of its synced tree to root, leaves that directory's files with their writers, so a writer that runs as its own user keeps writing its file after an observability run. |
| **Report** | Human-readable last run at a fixed path, and echoed to the journal so `journalctl -u <guard>` is self-sufficient. |
| **Confinement** | Read-only against its source; `ProtectSystem=strict`, empty `CapabilityBoundingSet`, `ReadWritePaths` limited to report + metrics dirs. |
| **Politeness** | `Nice=10`, idle IO, `RandomizedDelaySec` ≥ 300, schedule offset from the host's other timers. |
| **Teardown** | `<guard>_enabled: false` stops, disables and removes units, script, env file **and the stale metric**. Never merely skip. |
| **Credentials** | Dedicated service identity per guard per goatnet, minted by an operator-run script, never as a playbook side effect (the one exception is the bootstrap identity, which a founder's standup mints: [ADR 1274](../adr/1274-standup-mints-the-bootstrap-netbird-token-through-the-management-image.md), Proposed). Refuse to install unconfigured rather than deploying a unit that fails nightly. |
| **Config on the host** | Anything a reviewer would want to see — allowlists, exception lists — is rendered from `group_vars`, never hand-edited on the box. |

## 5. Guards built to this contract

| Guard | Role | Reads | Finding | Status |
|---|---|---|---|---|
| `mesh-membership-reconcile` | `roles/mesh-membership-reconcile` | the NetBird management API, with a dedicated service identity | a peer's group membership differs from what its setup key granted | built |
| `mesh-membership-reconcile`, client-minimum leg | `roles/mesh-membership-reconcile` | the same peer list, no extra read | a peer whose NetBird client is older than the goatnet's declared minimum (`MeshPeerBelowClientMinimum` at 1 hour) | built; tested against a fake management API (`ops/ci/test_membership_reconcile.py`) and a promtool suite (`ops/compose/goat-obs/prometheus/tests/mesh-peer-below-client-minimum.test.yml`); run on no goatnet |
| `site-tunnel-watch` | `roles/site-tunnel-watch` | `netbird status --json` on the founder, through the local daemon's socket; no credential | a declared host-site peer the founder has no tunnel to (`HostSiteTunnelDown` at 55 minutes; `SiteTunnelWatchStale` when the guard stops) | built; tested against a fake `netbird` (`tests/test_site_tunnel_watch.py`), not yet run on a goatnet |
| `enrolment-watch` | `roles/enrolment-watch` | the NetBird management container's log, through `docker logs`; no credential | a peer refused enrolment at least `enrolment_watch_threshold` times in the window and never enrolled (`NetbirdPeerStuckEnrolling` at 30 minutes; `EnrolmentWatchStale` when the guard stops; `EnrolmentWatchMetricsAbsent` at 3 hours when its last-run metric was never written). A textfile directory that does not exist fails the deploy and makes the run exit 2. Teardown also removes its alert rules and reloads Prometheus; a failed reload fails the run | built; tested against a stand-in `docker` and on localhost (`roles/enrolment-watch/tests/test_missing_textfile_dir.py`) |
| `machine-provenance-guard`, gear leg | `roles/machine-provenance-guard` | the NetBird management API and the portal machine registry, with the `provenance-guard` service identity and a portal service key | a peer in a gear-class group with no custody edge in the registry (ADR 1130) | built |
| `machine-provenance-guard`, census legs | `roles/machine-provenance-guard` | the NetBird management API on the same identity, `spock.node` in each Spock database as the replicator login, and the declared set read from the inventory on main | a live machine (an infra-group peer, or a Spock node) with no inventory record on main (`MachineUndeclared` at 12 hours; the band on the console's `/holds` page) | built; tested against fixtures (`ops/scripts/test_host_census_reconcile.py`, `ops/ci/test-machine-provenance-guard-wrapper.sh`, the band in `holds_census_test.go`); the replicator's read of `spock.node` measured on a `postgres-spock` container (`roles/id-admin-console-store/tests/spock-access/run.sh`); run on no goatnet |

### The client-minimum leg

A management server that requires a capability only newer clients carry, such as ML-KEM in strict mode, refuses every older client. The leg names those peers before the floor is raised.

| Part | What it is | Status |
|---|---|---|
| The minimum | `mesh_membership_reconcile_netbird_client_min_version` in the goatnet's group_vars, `MAJOR.MINOR.PATCH`. Empty by default: the goatnet declares no minimum, the leg is skipped and the run says so. The role refuses a value of any other shape at deploy time; the check refuses it at run time and skips the leg. | built |
| Below the minimum | A peer whose reported version, a leading `v` removed, is older than the minimum, or is not an exact `MAJOR.MINOR.PATCH` (`development`, empty, a hand-built suffix). This is the test `netbird-pq-mlkem-floor.yml` applies before it sets strict. | built |
| Report | A `BELOW CLIENT MINIMUM` section in `last-run.txt`, connected peers first, with each peer's version and last-seen date. | built |
| Metrics | Only when a valid minimum is declared: `mesh_membership_client_min_version_info{minimum}`, `mesh_membership_peers_below_client_min`, `mesh_membership_peers_below_client_min_connected`, and one `mesh_membership_peer_below_client_min{peer_id,peer,version,connected}` series per peer below (`peer_id` keeps apart two peers that share a name). With no minimum, none of them exists, so the alert cannot fire. | built |
| Alert | `MeshPeerBelowClientMinimum`, warning, when `mesh_membership_peers_below_client_min > 0` for 1 hour. It ships in the role's rules file, so it exists only where the audit runs. | built |
| Dashboard | Two stats and a per-peer table on `mesh-control-plane` (goat-obs). The stats are instant queries, so when a run without a minimum removes the series they read "No data", not the last count in the time range. An audit that stops running leaves its last file in place, and the exporter keeps serving that count; `MeshMembershipAuditStale` reports that state once no run has completed for 36 hours and that has held for 30 minutes. | built |
| Governed scope | Where `mesh_membership_reconcile_enabled: false` because warrant membership is the read-back ([mesh change control §5](mesh-change-control.md#5-read-back)), the audit does not run, and the leg produces no series. Reporting the minimum from the warrant converger on a governed scope is designed, not built. | designed |

## 6. The census legs of machine-provenance-guard

The census asks whether every live machine of a goatnet is declared in the inventory on main. It is two more legs of `machine-provenance-guard`, in the same hourly run on the same management host, reading the mesh with the same `provenance-guard` service identity. It adds no service identity and no unit. The check is `ops/scripts/host-census-reconcile.py`; the role installs it beside the gear check and its wrapper runs both.

| Leg | Live side | Declared side | Finding |
|---|---|---|---|
| Mesh | every peer in the goatnet's infra group, `<GOATNET>-INFRA` (ADR 1158), from `GET /api/peers` | each inventory host's name and `ansible_host` | an infra peer that is not a declared host: where the inventory gives a host a mesh address, only a peer at that address is that host, and a peer wearing the host's name (`name`, `hostname`, `dns_label`, first label) at another address is named as an impostor; a host with no address is matched by name; and two or more live peers matching one declared host are all named, since one host is one machine |
| Spock | `SELECT node_name FROM spock.node` in each Spock database of the guard's site, as the replicator login | each Spock site's node name, derived as that site derives its own | a node name no declared site has |

Peers outside the infra group, people's devices and gear, are counted as not judged in the report, the metrics and the band. The gear leg and the access reconciliation cover them.

**The declared set is read at deploy, from main only.** A site host holds no copy of the deployment's inventory, so the play reads it where it runs (`host-census-reconcile.py render`): `ansible-inventory --list` over every `ops/ansible/inventory/*.ini` with group_vars and host_vars applied, and each site's Spock node name from the expression `spock-mesh-peering` sets its own from (`tasks/peer-sites.yml`, `spock_mesh_local_node_name`), read from that task rather than copied. It writes `/etc/goat/machine-provenance-guard/declared.json` only when, after a fetch, the checkout's HEAD is an ancestor of `origin/main` and the inventory, group_vars and host_vars are unmodified. Otherwise the host keeps the set it has and the play prints why. An unmerged branch would declare the machine the census exists to find, and an older set can only add findings, never hide one. The set records the commit it was read from and when; the report, the metric `machine_provenance_guard_census_declared_rendered_timestamp_seconds` and the band show both. A machine declared after the set was read stays a finding until the play runs again from main.

**Fail-closed.** The check exits 2 when the mesh or a Spock database cannot be read, when no peer is in the infra group, or when the NetBird URL, token, or Spock host or login is not supplied (GB-677; nothing is built into the script). It exits 3 when the declared set cannot be read, including when none has been rendered on the host yet. The wrapper turns either into its own 2: no timestamp, no census series, and a report that says it read nothing. The console's band shows such a report as unread, never as clean.

**Within a day.** The timer runs hourly with up to five minutes of jitter, so a machine that goes live is in the report within about 65 minutes. `MachineUndeclared` fires on `machine_provenance_guard_undeclared_machine == 1` held for 12 hours, which leaves a join in progress room to merge its inventory change and pages within 14 hours of the machine going live. Under `machine_provenance_guard_enforce`, an undeclared machine also fails the unit; otherwise it is standing debt in the report and the metrics, as a gear violation is.

| Series | Read it as |
|---|---|
| `machine_provenance_guard_undeclared{kind}` | live machines with no inventory record on main, `mesh_peer` and `spock_node` |
| `machine_provenance_guard_undeclared_machine{kind,name}` | one series per undeclared machine; the alert names it |
| `machine_provenance_guard_census_not_judged_peers` | peers outside the infra group |
| `machine_provenance_guard_census_declared_off_mesh` | declared hosts on the mesh under no name; listed, not a finding |

**The admin surface.** The guard writes `census.json` in its report directory. The id-admin-console role mounts that directory read-only and sets `CENSUS_REPORT_PATH`; the `/holds` page reads it with `meshstate.ReadCensus` and shows a band that names each undeclared peer and node, the counts judged and not judged, and the commit and time the declared set was read. A missing, unparseable or unread report, or one whose `checked_at` is not a time, says so and never reads as clean. A report more than three hours old (the bound of `MachineProvenanceGuardStale`) is not a current result: with nothing undeclared the band says when it ran and that it is not current, never that every machine is declared; its findings stay listed, marked as of that time. Built; tested in `internal/handlers/holds_census_test.go` and `internal/meshstate/census_test.go`.

**Configuration.** `machine_provenance_guard_census_enabled` (default true) turns both legs on; false removes the declared set and the census report. The goatnet's name comes from `goatnet_name`. The Spock leg runs where the host's site has a Spock node (`participates_in_spock`), against `spock_mesh_databases` less `spock_mesh_skip_databases`, at the site's publisher host on port 5432, as the replicator, whose password the play reads as `spock-drift-watch` does. `spock-mesh-peering` already grants that login USAGE on schema `spock` and SELECT on its tables in every Spock database (`tasks/per-database.yml`). The role refuses to install the census without the goatnet's name or, at a Spock site, the replicator password.
