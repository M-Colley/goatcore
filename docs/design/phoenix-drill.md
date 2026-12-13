# Phoenix drill: sever a joiner site, rebuild it from nothing, comb its extract, restore it

| Field | Value |
|---|---|
| Status | **Designed; its plan and step 1 built.** `ops/e2e/phoenix-drill.py plan` is built (§7): it writes the drill's record with each step runnable or blocked, and runs no step. Step 1, `preflight`, and a report-only `run` that stops at step 2 are built (§7); steps 2 to 12 are designed, not built. This document designs the drill of decision D7 of [ADR 1237](../adr/1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md). ADR 1237 and [ADR 1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md), which amends it, are Accepted. Building waits for `goatbuilder import`. An eviction run of the drill (ADR 1319) is designed, not built, and not yet written here |
| Gate | Not a gate row. Listed under "Fast follow after 1.0" in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md): the phoenix row (ADR 1237) and, in the same run, the sever-and-restore row (ADR 1205 D4 and D12) |
| Companions | `phoenix-site-extract.md` (slice 1, pull request #2900), `phoenix-provenance.md` (slice 2, #2908), `phoenix-import.md` (slice 3, #2914); the partition drill of gate row I5 (`ops/e2e/partition-drill.py`), whose shape this drill follows |
| Audience | Whoever builds the drill, whoever runs it, and the reviewer of its record |

## 1. What the drill shows

**Plain.** On a goatnet of two sites, the hub cuts the other site off, takes the list of that site's people
and machines from its own copy, shuts them all off, and the cut-off site is destroyed and built again
from empty machines. The list is then checked entry by entry. The drill passes when every good entry is
back, every planted bad entry is still shut off, an entry made at the cut-off site after the cut is
nowhere, and both sites agree.

**Detail.** The goatnet is the VM harness's two-site goatnet at the full preset, as gate row I5 uses it
(`ops/e2e/vm/founder.sh --preset full --phase-11-stand-in --joiner-site beta`): `zagros` is the hub,
`beta` the joiner. It runs as a cloud-horse job, like I5's `drill-7`. A drill on a second standing goatnet
follows, as for I5. The drill is `ops/e2e/phoenix-drill.py`, whose `plan`, `preflight` and report-only `run` subcommands are built (§7); `run` without `--report-only` and
`teardown`, as the partition drill has them, are not built. It reuses that drill's steps for
admitting a person through a site's console and enrolling a machine through its portal.

## 2. The planted elements

Before the sever, the drill makes at `beta` one element of each outcome the comb must produce, so the
record shows each outcome happening and not only the easy one.

| Element | Made by | Expected outcome |
|---|---|---|
| P1, a routine person | admitted through `beta`'s console (the partition drill's admit step) | released by machine checks |
| P2, a person in `IAM-ADMIN` | admitted through `beta`'s console at tier `iam-admin` | stays held until an approver signs; an approval signed by the extract's signer is refused |
| P3, a person no sponsor explains | created through `beta`'s Kratos admin API with no proposal behind it | stays held; indicator "no declaration or sponsor explains it" |
| P4, a revoked person | admitted at `beta`, then revoked (`goat_revoke_identity`) | stays held; indicator "revoked" |
| P6, a routine person offboarded during the hold | admitted through `beta`'s console; offboarded at `zagros` (`goat_revoke_identity`) after step 6's hold and before the comb | stays inactive after the comb: the offboard wrote its own `kratos.identity` row, which the release of the import's `kratos.identity.rebuild_hold` leaves standing (`phoenix-import.md` §2) |
| M1, a routine machine | enrolled through `beta`'s portal (the partition drill's enrol step) | released: its peer back in its groups, a new fabric leaf at the new generation |
| P5, a person made after the sever | created at `beta` after the sever has taken effect | in no extract the hub takes; listed from `beta`'s own extract (`--at-site`) as in the site's copy and not the hub's; exists at no site after the rebuild |

## 3. The steps

Each step writes its result to the drill's record, `phoenix-drill.json`; the first step that fails stops the
run and is named, as in the partition drill.

| # | Step | Passes when |
|---|---|---|
| 1 | Preflight: the goatnet is two sites, `zagros` is the hub (`goat_hub_site`), `goatnet_rebuild_approvers` names two approvers with keys the drill holds, and the stores replicate | every condition holds; touches no host |
| 2 | Plant P1 to P4, P6 and M1 at `beta` (§2) | each is read at `zagros` |
| 3 | Sever: insert a `sever_site` directive naming `beta` at `zagros` (`goat_hub_directives`, `ops/postgres/spock/hub-authority/netbird.sql:27`) | `goat_hub_directive_applied` at `zagros` reads `applied`; `zagros`'s subscriptions from `beta` are disabled (the applier changes nothing at `beta` itself, `ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh`) |
| 4 | Plant P5 at `beta`; take `beta`'s own extract (`goatbuilder extract beta --at-site --mode hygiene`) | P5 is not read at `zagros` after 60 s (the site's later writes reach no one, ADR 1205 D4) |
| 5 | Extract at the hub: `goatbuilder extract beta --mode hygiene`, signed by approver A | the extract verifies; it holds P1 to P4, P6 and M1, not P5 |
| 6 | Hold: `goatbuilder import beta --extract <file> --hold`; then offboard P6 at `zagros` | at `zagros`, P1 to P4 and P6 are inactive, M1's peer is in the hold group alone, and P1 cannot sign in; P6's offboard wrote a `kratos.identity` row whose actor is not the import's |
| 7 | Burn down: `goatbuilder teardown zagros --site beta`, then the harness deletes `beta`'s VMs and their disks | `teardown` refuses with exit 3 and touches nothing: on real hosts a full teardown reaches the refused steps (Ory, the mgmt stack, the NetBird account rows; `goatbuilder-speed.md`, the teardown table) and the `Teardown` help in `crates/goatbuilder/src/main.rs` says it refuses until each phase declares its teardown play. The step passes on the deletion: no VM or disk of the old `beta` exists |
| 8 | Join again: fresh VMs, `goatbuilder join-node` for `beta` | the join finishes; the seed shows P1 to P4 and P6 inactive and M1 held at the new `beta` |
| 9 | Comb: `goatbuilder import beta --extract <file> --evidence <beta's own extract>`; approver A's approval of P2 is attempted, then approver B's | P1 and M1 released; A's approval refused (signer of the extract); B's accepted and P2 released; P3 not released, with "no declaration or sponsor explains it"; P4 and P6 not released, with "revoked"; P5 listed from the evidence |
| 10 | Restore: insert a `restore_site` directive naming `beta` | `goat_hub_directive_applied` reads `applied` at both sites |
| 11 | Agree | both sites read P1, P2 active, P3, P4, P6 inactive, P5 absent, M1 in its groups; P6's `kratos.identity` revoke stands; the validation record verifies; every reinstate row's `actor` names the record's SHA-256 |
| 12 | Teardown of the drill's own material (its approver keys, its synthetic administrator), in a `finally` | always runs |

The record keeps the extract, `beta`'s own extract, the validation record and each step's readings, so a
reviewer can check the pass without the goatnet.

## 4. Probes before the first full run

Each question below is answered by a probe of seconds to minutes, before any full drill runs.

| Question | Probe |
|---|---|
| Does `join-node` accept a site whose Spock node name the hub still holds, with its subscriptions disabled by the sever? | in the partition harness (`ops/postgres/spock/tests/partition-harness/`): create a node, sever it, drop its database, create it again under the same name |
| Does the data-only seed carry the ledger rows and the inactive state, and do the guards hold them at the new site? | the same harness: hold an identity and a peer at the hub, seed a fresh node, write a stale active row at it |
| Does advancing a slot's generation stop the old leaf at the router before the site is gone? | the portal's registry tests (`ops/goat-zenoh-portal/internal/registry/`), which already cover a revoke's generation step |

## 5. What the drill does not show

The drill covers one joiner site. The environment orders of ADR 1237 D8 (rolling, with hub authority
moved and moved back; and everything down at once, with every hub element approved by a person) are each
a later run of the same tool, once this one passes.

## 6. Order of work

| Slice | Content | Kind | State |
|---|---|---|---|
| 1 | The extract (`phoenix-site-extract.md`) | design | written |
| 2 | Provenance (`phoenix-provenance.md`) | design | written |
| 3 | The import (`phoenix-import.md`) | design | written |
| 4 | This document | design | written |
| 5 | `goatbuilder extract`, the provenance records, `goatbuilder import`, then `ops/e2e/phoenix-drill.py` | code | `goatbuilder extract` built in part; `ops/e2e/phoenix-drill.py plan` built (§7); the provenance records, `goatbuilder import` and the drill's steps not built |

## 7. The plan, and the drill in CI on the VM tier, report-only

**The plan (built).** `ops/e2e/phoenix-drill.py plan --drill FILE --record DIR [--goatbuilder PATH]`
reads the drill file (the goatnet, the rebuild's mode, hygiene or eviction (ADR 1319), the hub and the joiner by
site id and Spock node, and approvers A and B with the keys `goatbuilder extract --key` takes) and the goatbuilder the drill would run, and writes
`DIR/phoenix-drill.json`: the goatcore commit, the goatbuilder's commands, and the twelve steps of §3, each
`runnable` or `blocked` with the pieces it lacks. A piece is a goatbuilder command or flag, read from
`goatbuilder <command> --help` (the whole flag: `--hold` is not `--hold-group`), or a file in this tree (the partition and sever drills, the VM harness,
`hub-authority/netbird.sql`). It touches no host, runs no step and records no key; it exits 0 whenever the
record is written and 2 when the drill file is not usable (`tests/test_phoenix_drill.py`, against a
stand-in goatbuilder). On goatbuilder 0.11.0, and on `main` until `extract` takes `--mode` (#3194), it reads
7 of 12 steps runnable; with `extract --mode`, every step but hold, comb and agree, which wait for
`goatbuilder import`.

**Step 1, preflight (built).** `ops/e2e/phoenix-drill.py preflight --drill FILE --record DIR --vars FILE` is §3's
step 1 and only reads. It checks that `goatnet_rebuild_approvers` in the goatnet's group_vars (`--vars`) lists both
of the drill's approvers, before any host is reached; then, at each site, over ssh as `ops/e2e/sever-drill.py`
reaches a site (the same `sql()`), that the Spock node in `netbird` is the one the drill file names and that
`goat_hub_name()` in `kratos` names the hub's node; then that the hub's subscriptions from the site are enabled and
replicating. It writes `DIR/preflight.json` with each reading. Exit 0 when every condition holds, 3 when one does
not, 1 when a site cannot be read or its answer does not parse, 2 when the drill file or `--vars` is not usable
(`tests/test_phoenix_drill_preflight.py`, against a stand-in ssh that plays both Postgres containers).

**The report-only run (built).** `ops/e2e/phoenix-drill.py run --drill FILE --record DIR --vars FILE --report-only`
writes plan's record, runs preflight as step 1, and stops at step 2, the first step the tool does not build: as
`blocked` when plan marks it so, else `not built`. Each step's `outcome` (ok, stopped, failed, blocked, not built,
not run) and the step that stopped the run are in `DIR/phoenix-drill.json`, beside each step's readiness from
plan. `--report-only` is required while no writing step is built; without it `run` refuses (exit 2) and reaches no
host. Exit 0 when preflight passes, 3 or 1 when it stops or fails (`tests/test_phoenix_drill_preflight.py`). Each
later step, once built, takes the place where the run now stops.

**In CI on the VM tier, report-only (designed, not built).** The drill's first runs are on the VM
harness's two-site goatnet (§1), in a job that reports and gates nothing: it runs `plan` against the
goatbuilder the job builds, then the steps the record marks runnable, in order, stopping at the first
blocked or failing step, and publishes the record as the job's artifact and summary. A blocked step is
a finding, not a failure, so the job stays green while `goatbuilder import` is not built. It becomes a
failing check only when every step is runnable and the drill has passed on a standing goatnet, as for I5.
