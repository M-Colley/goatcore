# Federating from two drivers: the contract

| Field | Value |
|---|---|
| Status | **Designed; the hand-off stop at phases 1, 2, 3, 11, 12, 13 and 14 is built, and the two-drivers-per-sovereign scenario is measured: phases 1 to 14 on both sides passed in run `eb5f8895caf7-20261205T021352-64914` (gate row B10).** The federation test environment's two-driver scenario on 90ecd3d3 (run `90ecd3d39829-20261113T083718-2510969`, harness 159b1674) measured it: both controllers stopped at phase 1 with an object whose commands parse, the follower's controller run passed with its clean-checkout, edge-commit and carry checks, and the edge step was refused with GB-267 as built; 15 checks passed and the 7 that need the edge run failed. Phase 1's `import` and its core half are built: `goatbuilder federate import <peering> 1 <file> --sha256 <code>` checks the edge result against the edge driver's confirm code, places it under `<work>/handoff/1/` and journals its sha256, and `--from 1` hashes it again, runs preflight `--side core` and joins the two sides' results (GB-277 refuses a result that cannot be imported). The edge driver's run of phase 1 is built: `goatbuilder federate <peering> --side edge --from 1 --to 1 --expect-commit <commit>` refuses a checkout at another commit or with changes, and a carried file (`--expect <file>=<sha256>`) that is missing or differs (GB-278), runs preflight's edge checks into `<work>/handoff/1/edge.json`, and prints the way-back object with the confirm code. Phase 3's hand-off is built ("Phase 3: the hand-off around the two halves"): the controller stops at phase 3 with the edge half's object, the edge driver's `--side edge --from 3 --to 3` measures the edge half alone over SSH and prints the way back, `import` runs the core half's file checks (GB-114), and `--from 3` hashes the file again and runs the core half against it. Phase 2's hand-off is built, with the edge's own leaf keys: the edge driver's `--side edge --from 2 --to 2 --as <us>` runs `peering-prepare.yml` with `peering_prepare_half=edge`, which makes the federation interface and the edge's two leaf keys on the edge and writes the interface's public key and the keys' certificate requests to `<work>/handoff/2/edge.json` (`goatbuilder.phase2-edge/v2`), and a two-driver phase 8 signs those requests, so the edge's keys never leave it; `import` checks it is this peering's interface and key, or no interface; phase 3's `import` refuses an edge half measured on another interface or with another public key than that result handed over (GB-114, `phase_3s_edge_half_must_measure_the_key_phase_2_handed_over`); when there is nothing to compare (phase 2's result names no interface, or phase 3 could not measure the key), the import prints a row saying the key binding was NOT checked and why, which `-o json` marks skipped (`an_unchecked_key_binding_is_a_row_that_says_why`); and `--from 2` hashes it again and runs `peering_prepare_half=core`, the SPIRE bundle export on the SPIRE server host, which never reaches the edge host (`the_edge_driver_runs_phase_2_and_the_controller_imports_it`, `tests/test_peering_prepare_halves.py`; not measured). A phase 2 with a forwarder's steps spliced around it is refused as not built (GB-267). Phase 11's hand-off is built, for both transports ("Phase 11: the transport, on the edge alone"): the controller stops at phase 11 carrying every file its play reads from `<work>` by sha256, the edge driver runs the transport play alone and writes what the edge holds to `<work>/handoff/11/edge.json`, and `import` checks it (wireguard: exactly the partner's key; ipsec-fips: the agreement's two identities, our leaf certificate issued to ours and, with `--ipsec-ca`, by our IPsec CA, the link service active, our link address) and journals phase 11 passed; then the controller goes on with `--from 12` (not measured). Phase 13's hand-off is built ("Phase 13: the SPIRE forwards on the edge, our server's tasks on the core"): the controller stops at phase 13 carrying what phase 9 rendered for the edge group (no bundle file), the edge driver runs `peering-spire.yml` with `peering_spire_half=edge`, the forwards alone, `import` checks both forwards are active and where the edge listens for our SPIRE server, and `--from 13` runs `peering_spire_half=core`, the tasks on our SPIRE server host alone, never reaching the edge (`the_edge_driver_runs_phase_13s_forwards_and_the_controller_the_spire_server_tasks`, `tests/test_peering_spire_halves.py`; not measured). Phase 14's hand-off is built ("Each hand-off, filled in", the paragraph "Phase 14 binds by id, not by time"): the controller's half fires every probe first and stops carrying the ids it fired, the edge driver's `ops/federation/standup/edge-trace.sh` returns only the edge log's lines for those ids, `import` checks them against the ids (GB-277), and `--from 14` decides from them, firing nothing (`the_edge_driver_returns_phase_14s_lines_and_the_controller_decides_from_them`, `ops/federation/standup/test_edge_trace_half.py`; not measured). Phase 12's hand-off is built ("Phase 12: the edge router on the edge, the republisher on the core"): the controller runs phase 12's checks against our core itself (`peering-zenoh-core-checks.yml` on `<with>_core`), then stops at phase 12 carrying what phase 9 rendered for the edge group, the agreement, the two edge certificates phase 8 signed, our CA's certificate, the partner's CA and the core checks' record, never a key; the edge driver runs `peering-zenoh-edge.yml` alone, told the grant the controller checked, with `goat_zenoh_edge_keys_on_edge`, which installs the certificates beside the edge's own keys and writes what each edge host's router runs with; `import` checks every edge host's router runs and presents, in a TLS handshake, the outward leaf carried, and holds the inward leaf and partner CA carried, and journals that per edge host; `--from 12` checks our core again, then runs the republisher on our core alone; and a later stop that would hand the edge other certificates than the first stop handed out, or than an edge host runs with, is refused (GB-549) (`the_edge_driver_runs_phase_12s_edge_router_and_the_controller_the_republisher`, `tests/test_peering_edge_router_result.py`; not measured). Not built: the contract's end state, so gate row B10 is not passed. A peering declares two drivers with `drivers: two` ("Which peerings have two drivers"). The controller's run stops at phase 1, 2 or 3 with the hand-off object (GB-265); a checkout with changes is refused (GB-266). A `federate deploy` admits the edge at phase 10 and stops at phase 11's hand-off, and a rotation of a two-driver peering's keys is refused before it acts (GB-267). A two-driver run from phase 3 with `FED_MEASURE=here` is refused the same way: measured on one machine, phase 3 has no halves. The edge driver's `--side edge` run of a phase other than 1, 2, 3, 11, 12, 13 and 14 is refused with GB-267. It is the product contract goatbuilder 1.0 gate row B10 is proven against |
| Design | [goatbuilder.md](goatbuilder.md) (the federate sections) · [federation-plan.md](federation-plan.md) · [federation-preflight.md](federation-preflight.md) · [ADR 1225](../adr/1225-federation-belongs-to-goatbuilder-one-command-one-decision.md) |
| Audience | whoever builds the two-driver run, writes its scenario, or runs a peering where no one machine reaches both the edge host and the core host |

## What this is

Some sites have no single machine that reaches both their peering edge host and their core
host. They have an **edge driver**, a machine that reaches the edge host, holds no CA key and has
no route to the core; and a **controller**, a machine that reaches the core host and holds the CA
key. Gate row B10 asks that `goatbuilder federate` can be driven from the two, with the plan
approval, the run journal and resume holding across them. This document says how, and what has to
be built for it, because today the command assumes one machine reaches both.

Status: measured: `two-drivers-per-sovereign`, in which the edge driver holds no CA key and has no
route to the core, passes every required acceptance check on both sides in run `eb5f8895caf7-20261205T021352-64914` at
eb5f8895 (goatbuilder 1.0 gate row B10).

## Where each phase needs to run, today

The 14 phases are not split at one point between the edge and the core: the core and the CA key
are needed as early as phase 1, and the edge as late as phase 14. Every phase command below is
from `plan_verbs` in `crates/goatbuilder/src/federate/mod.rs`; the plays run with
`--limit <edge group>` unless the table says otherwise.

| Phase | What it does | Reaches the edge | Reaches the core | Needs the CA key | Source |
|---|---|---|---|---|---|
| 1 | preflight | yes: edge ports | yes: core ports, the core router, its receive stores; the slot registry | yes: check `signing-ca` resolves the CA key file and checks it matches our CA certificate (it reads the key and signs nothing) | `ops/federation/standup/preflight_live.py` `CHECKS`; `ops/ansible/peering-preflight.yml` runs on `peering_edges:peering_cores` |
| 2 | the federation interface, and the SPIRE bundle export | yes | yes, when this side runs SPIRE: the export is delegated to `peering_spire_server_host` | no | `ops/ansible/peering-prepare.yml`; `roles/goat-peering-spire/tasks/export.yml` (`delegate_to`) |
| 3 | `init`, our half measured | yes: the interface, transports | yes: the core router, the core's SPIRE trust domain | no; the package is signed with the signing key, resolved where the run is | `crates/goatbuilder/src/federate/measure.rs` module doc |
| 4 | `lint` | no | no | no | local |
| 5 | the exchange through the directory, and the key read-back | no | no | no; the signing key signs the pointer | `ops/federation/standup/directory.py` |
| 6 | `compose` | no | no | no | local |
| 7 | `verify` | no | no | no | `crates/goat-federation/src/verbs/verify.rs`: reads local state |
| 8 | mint the peering leaves | no | no | **yes** | `ops/federation/standup/mint-peering-leaves.sh`; `peering_leaf_material.py` makes each leaf's key and signs it in one place |
| 9 | `apply`, the rendered files | no | no | no | local |
| 10 | admission on our core | no | yes | no | `crates/goatbuilder/src/federate/admit.rs` |
| 11 | the transport | yes | no | no | `peering-wg.yml` or `peering-edge.yml` |
| 12 | the edge router, then the republisher | yes: `peering-zenoh-edge.yml` | yes: `peering-republisher.yml` with `--limit <with>_core` | no | `plan_verbs`, phase 12 |
| 13 | SPIRE federation | yes | yes: tasks delegated to `peering_spire_server_host` | no | `roles/goat-peering-spire/tasks/main.yml` (`delegate_to`) |
| 14 | acceptance | yes: the edge's log for the refusal checks | yes: our core's REST surface | no | `ops/federation/standup/acceptance.sh` |

Two consequences shape the contract:

- **No single hand-off point works.** An edge driver cannot run phases 1 to 7 and hand over at 8:
  phase 1 needs the core and the CA key, and phases 2 and 3 need the core. The edge's work
  continues after phase 8, in phases 11 to 14.
- **Phase 8 makes the edge's private keys on the controller.** `peering_leaf_material.py` creates
  each leaf's key and certificate request and signs it with the CA key, in one process. When the
  edge group has `goat_zenoh_edge_install_certs` on (allocate renders it on for its groups; the
  role's default is off), phase 12 installs the edge's leaves from `<work>/pki` on the machine
  running the play; with it off, the leaves are placed on the edge by hand. A two-driver run
  must move those keys to the edge driver, or have the edge make its own keys and send only a
  signing request.

## Where state lives, today

- **The journal** is `<work>/state.json` on the machine that runs the command, under the lock
  `<work>/.lock` (`federate/state.rs`, `federate/lock.rs`); host-level allocation takes a second
  lock, `<root>/.allocation.lock`. `<work>` defaults to
  `/var/lib/goat-federation/<partner>`.
- **The plan** is `<work>/plan.json`. A plan is accepted only from its own working directory:
  `check_binding` refuses a plan whose directory is not the `work` it records (GB-201,
  `federate/plan.rs`). Before deploy changes anything, two checks run, each refusing with GB-188:
  the plan's inputs are derived again on the machine running deploy, from its files and
  declarations and without reading any host, and compared with the plan (`deploy::inputs_hold`);
  and the live prerequisites are checked again on the hosts (`plan::recheck_live_prerequisites`,
  called from `deploy`). A plan made on one machine and deployed from another is refused when the
  two derive different inputs.
- **The approvals** (the keys, the agreement digest, the plan's hash, the admission digest) are
  confirmations in that machine's `state.json`, each bound to what it approved
  (`federate/state.rs`, `confirm`).
- **`--from N`** runs phases N to the end, skips nothing, and, when the journal's last word on
  phase N−1 is a by-hand stop with unchanged inputs, records that phase as done by the operator
  (`federate/run.rs`, `Run::begin`). Resume is on by default (`--no-resume` turns it off) and applies
  only to a run from phase 1 or one given `--only`: it skips a phase this journal holds passed with
  unchanged inputs (the same function). With `--from N` above 1 and no `--only`, nothing is skipped,
  and the run says so.
- **`status`** reads the journal and the evidence in the working directory of each declared
  peering on the machine it runs on (`federate/status.rs`). It merges nothing from another machine.

## Which peerings have two drivers

A peering opts in on its own `peerings:` entry in the deployment's `goatbuilder.yaml`, read like
every other peering value, so nothing about a deployment is in the binary:

```yaml
peerings:
  - with: xab
    environment: zagros
    site: alpha
    edge_class: edge
    drivers: two
```

| Value | Meaning |
|---|---|
| `one`, or absent (the default) | one machine reaches both the edge host and the core host and runs every phase, as before |
| `two` | an edge driver and a controller, as this document describes: the controller stops at each phase that needs the edge |

The schema (`ops/goatbuilder/schema/goatbuilder-v1.schema.json`, `peering.drivers`) allows only
those two values. `crates/goatbuilder/src/federate/handoff.rs` reads it (`two`) from the peering
entry the run resolves, and it marks each phase's side (`side_of`) as the table above does. The
choice is the deployment's, not the machine's: a reachability probe would hand off on a passing
SSH failure, and an environment variable is easy to forget on one of the two machines.

Status: built (`federate_two_drivers.rs`).

**Phase 1 passes only when both sides' results are ready.** A phase 1 result that carries
`side` `edge` or `core` (written by the phase-1 sides change, #558, not yet on main) is never
ready on its own, however its own checks went: `crates/goatbuilder/src/federate/plan.rs` (`read_readiness`) reads it
as not ready and adds a BLOCKED `sides` row that says why. Combining it with the other side's
result is the import, which is not built. Status: built (the test
`a_one_sided_phase_1_result_is_never_ready_on_its_own`).

## The contract

**The controller is the run of record.** It holds the CA key, the plan, every approval and the
journal. The edge driver holds no approval: it runs only the edge-side work the controller hands
it, and what it produces comes back to the controller before the run goes on.

1. **Which phases each driver runs.** Every phase is marked with the side it needs: *edge*,
   *core* (which includes the CA key), *both* or *either*, as in the table above. The controller
   runs every *core* and *either* phase, and the core half of each *both* phase. The edge driver
   runs the edge half of each *both* phase (1, 2, 3, 12, 13, 14) and every *edge* phase (11).
2. **At the first phase that needs the other side,** the driver stops before acting, with a
   named hand-off and a catalog code. The stop says which phase, what the other machine runs,
   and the exact command, for example: "phase 3 needs the edge: on the edge driver run
   `goatbuilder federate <partner> --side edge --from 3 --to 3`, bring its result file here,
   import it, then run `goatbuilder federate <partner> --from 3` here". An edge driver that reaches
   a *core* phase stops the same way, naming the controller's command.
3. **The controller imports the edge result, then carries on with `--from N`.** For a *both*
   phase N, the controller first imports the file the edge driver wrote for phase N's edge half.
   The import checks its digest and records it in the controller's journal as an operator step on
   phase N, bound to that digest. `goatbuilder federate <partner> --from N` then runs phase N's core
   half, which reads the imported edge result, and the phases after it. `--from N` alone does not
   carry the hand-off: as built it records phase N−1 as done only when N−1 is a by-hand phase (5,
   10, or phase 3's re-exchange) whose last journal record is its stop (`federate/run.rs`, the
   module comment). In the example, `--from 3` without the import would record nothing about the
   edge's phase 3 and would treat phase 2 as the phase before. Resume, which is on by default for a
   run from phase 1, skips only what this machine's own journal holds; it stays a one-machine
   convenience and does not see the other machine's work.
4. **What moves between the machines.** From the edge driver to the controller: the edge half of
   each *both* phase's result (phase 1's edge checks, phase 2's interface and key, phase 3's edge
   measurement, phase 14's edge log), as files under `<work>` with their digests. From the
   controller to the edge driver: the agreement, the rendered edge files, and the edge's leaves.
   The edge's private keys are made on the edge driver, which sends a signing request; the
   controller signs it in phase 8 and returns only certificates. No private key crosses between
   the machines.
5. **The plan and its approval** stay on the controller, in its `<work>`, where `check_binding`
   and `inputs_hold` already expect them. They are not committed to the checkout: the approval is
   bound to inputs derived on the machine that deploys, which is the controller.
6. **`status`** on the controller shows the whole peering: its own journal, and for each edge
   result it imported, the phase, the time and the digest. On the edge driver it shows what that
   driver ran and the hand-off it is waiting on.

## The hand-off object

**Plain:** every hand-off stop is also printed as one JSON object, so a script
or a test reads the next command instead of parsing a sentence. The object
names the phase, the machine that acts next, the exact command to run there,
everything that command reads from the other machine, the file it writes, and
the two commands the controller runs after it. The sentence a person reads
names the same commands.

Status: built at the stop, at phases 1, 2, 3, 11, 12, 13 and 14: the controller's run with `-o json` carries
`handoff`, its text names every argv on its own line, quoted for a POSIX shell, and a checkout with
changes gives no object (GB-266), naming each file. Phase 3's result is the edge half
(`handoff/3/edge-half.json`). Phase 11's object carries files ("Phase 11: the transport, on the
edge alone"), and so does phase 13's ("Phase 13: the SPIRE forwards on the edge, our server's
tasks on the core"); phase 14's carries the ids its own half fired ("Phase 14 binds by id, not by
time"). Phase 12's carries the edge router's certificates, never a key ("Phase 12: the edge
router on the edge, the republisher on the core"). Every phase that needs the edge hands off, so
a two-driver run stops at the first such phase it runs.
The refusal comes before the run acts: before the peering's lock and journal. A run from 4 to 10
needs no edge and is not refused, and a run from 4, or a `federate deploy`, which runs phase 10
then 11, admits the edge at phase 10 and stops at phase 11's hand-off, so the admission is whole
and the transport waits on the edge driver (`crates/goatbuilder/src/federate/handoff.rs`,
`refused_before_running`; tests `a_two_driver_run_at_12_is_refused_with_no_object`,
`a_two_driver_run_from_12_to_the_end_runs_nothing` and
`a_two_driver_deploy_admits_then_stops_at_11_with_the_object` in `federate_two_drivers.rs`). A
rotation of a two-driver peering's keys (`federate rotate <partner> <key>`) reaches the edge after
phase 11, and a leaf the edge made needs a new request from it: it is refused before it acts
(GB-267, test `rotating_a_two_driver_peerings_leaves_is_refused`). `--side` is one flag: on `init --over-ssh` it picks a phase 3 half
(`federate/measure.rs`), and on a peering run `--side edge`, given with no other measure flag, is
the edge driver's run: built for phases 1, 2, 3, 11, 12, 13 and 14, on a peering declared with two drivers, and refused with GB-267 for another phase.
Beside another measure flag, after a verb's name (a misplaced `init` flag), or on `status`, it gets
the message it got before (test `side_edge_alone_on_a_peering_run_is_the_edge_drivers_run`).

Every command the phase 1 and phase 2 objects name parses today with the binary that printed it,
and none is a usage error. Phase 1's edge `command`, with its `--expect-commit`, runs the edge
checks and ends with the way back, and phase 2's makes the federation interface and ends with the way back;
`--expect-commit` or `--expect` without `--side edge` is refused as a misplaced flag (GB-189). `import` (`goatbuilder federate import <partner> <phase> <result>
--sha256 <code>`, a reserved peering name) parses, and for phases 1 and 2 refuses a result file that is
not there with GB-277, reading and recording nothing. `then` is an ordinary run, which stops at the same hand-off
again while nothing is imported (test
`every_command_a_hand_off_names_parses_and_refuses_as_not_built`). Built for phase 1: the edge run with its
way-back object, `import`, and `then` running the core half against the imported result. The
object in `status` is built ("Where it appears"). Phase 3's two halves, which the phase 3 object wraps, are on main at
the `init` level ([federation-router-discovery.md](federation-router-discovery.md), "Phase 3 in
two halves"); the one command does not run them yet.

### Where it appears

- **At the stop.** With `-o json`, a run that stops at a hand-off prints its
  report with one added member, `handoff`. The stop exits 0, as a by-hand stop
  does today (GB-192).
- **While the run waits.** `goatbuilder federate status <partner> -o json`
  shows the same object for that peering, as `handoff`, and its `next` names
  the edge driver's command, the import and `then`. The run writes the object
  to the journal on the phase it stopped at (`handoff` in that phase's record),
  and `status` reads it from there. Once the edge result is imported, `status`
  shows no object and `next` is the object's `then`; the next outcome recorded
  for the phase drops the object. `status` also lists each edge result imported
  (`imported`: the phase, the file under `<work>`, the sha256 the journal bound
  it to, when, and whether the file still holds that sha256), and its table
  prints both (`Waiting:`, `Imported:`). Built (`federate/status.rs`,
  `handoff_stop` and `imports`; tests
  `status_shows_the_waiting_hand_off_then_the_imported_result` in
  `crates/goatbuilder/tests/federate_two_drivers.rs` and
  `the_table_shows_a_waiting_hand_off_and_each_import`).
- **At the end of an edge run.** The edge driver's `--side edge` run prints
  the object for the way back (`run_on: "controller"`), with the result it
  wrote and its confirm code.
- **In the text.** The person's text prints each argv of the object, quoted
  for a POSIX shell, on its own line. A test renders each argv the same way
  and checks that the text holds it.

Both reports are additions to existing documents (`goatbuilder.output/v1` and
`goatbuilder.federate.status/v1`), so neither needs a new schema version.

### The members

```json
{"handoff": {
  "phase": 3,
  "code": "GB-NNN",
  "run_on": "edge",
  "command": ["goatbuilder", "federate", "xab", "--side", "edge", "--from", "3", "--to", "3",
              "--expect-commit", "<commit>"],
  "commit": "<commit>",
  "carry": [],
  "result": "handoff/3/edge-half.json",
  "import": ["goatbuilder", "federate", "import", "xab", "3", "{result}", "--sha256", "{code}"],
  "then": ["goatbuilder", "federate", "xab", "--from", "3"]
}}
```

| Member | Meaning |
|---|---|
| `phase` | the phase the hand-off belongs to |
| `code` | `GB-265`, "the run is waiting on the other driver", the same for every hand-off |
| `run_on` | `edge` or `controller`: the machine that acts next |
| `command` | what to run on `run_on` now, as an argv. `null` in the edge's way-back object, where nothing more runs on the edge |
| `commit` | the commit of the deployment's checkout on the controller. The edge's plays read the checkout: the inventory, the group_vars that `allocate` renders and that phase 10 places, and the roles. `command` carries `--expect-commit <commit>`, and the edge driver refuses to run unless its checkout's `HEAD` is that commit and its tree is clean. The controller emits a hand-off object only when its own tree is clean, so that `commit` holds every `in: checkout` file: phase 10 places rendered group_vars in the checkout and admission writes `peerings.yml`, and until they are committed the controller stops instead, naming each file to commit. A file the checkout ignores is never read from the checkout by an edge step; a file the edge reads is either committed or carried as `in: work` |
| `carry` | every file the edge step reads that the controller produced, each `{"file": "<path>", "in": "checkout" \| "work", "sha256": "<digest>"}`. A `checkout` file is pinned by `commit` as well; a `work` file exists only under the controller's `<work>` and is copied to the same path under the edge driver's. `command` names each with `--expect <file>=<sha256>`, and the edge driver refuses a file whose digest differs. `[]` when the step reads nothing but the pinned checkout |
| `stop` | at phases 11 and 13 only: the stop's own value, 32 lowercase hex digits from the system's random source, drawn anew at each stop and journaled with it (`handoff_stop`). `command` names it with `--stop`; the edge driver refuses its run of 11 or 13 without it (GB-278), and stamps it into its result beside `commit` and `carried`; `import` refuses a result that names another stop's value (GB-277), so a result made for an earlier stop is never imported for a new one, even at the same commit and with the same carried files (built: tests `each_stop_at_11_and_13_carries_a_value_of_its_own`, `an_earlier_stops_edge_result_is_not_imported_for_a_new_stop`) |
| `result` | the file `command` writes, as a path under the writer's `<work>`. Each driver has its own `<work>` (`--work`, else `$FED_WORK`, else `/var/lib/goat-federation/<partner>`), so the controller cannot name the edge's absolute path; the edge's way-back object adds `result_path`, the absolute path it wrote, and `result_sha256` |
| `import` | what the controller runs to take the result in, as an argv |
| `then` | what the controller runs after the import, as an argv: `--from N` for a *both* phase, which runs phase N's core half against the imported result (contract step 3) |

Every argv element is literal except two tokens, each standing for a whole
element:

- `{result}`: where the operator put the result file on the controller;
- `{code}`: the confirm code.

The controller's own objects (the stop and `status`) carry both tokens, because
the controller knows neither. The edge's way-back object fills `{code}` and
keeps `{result}`.

### The confirm code and the imported file

**Plain:** the confirm code reaches the controller only through a person, or a
test, reading the edge driver's own output. It is never in the file, and never
in anything that travels with the file. The controller checks the file against
it once on import, and again each time it reads the file.

- Before its play or half runs, the edge run removes the result file an
  earlier run left, so a run that writes nothing confirms no old file. When
  that file cannot be removed, the run is refused (GB-184) and nothing runs.
- The edge run prints the confirm code: the first 32 hex digits of the
  result's sha256, in groups of four. In its JSON the code is the member
  `confirm_code` of the way-back object, and it is filled into `import`. That
  JSON is the edge driver's screen, in another form.
- The code never appears in `result`, in the result file, or in `carry`. The
  way-back JSON, with `confirm_code` and `result_sha256`, never travels with
  the file: a code carried beside a changed file would confirm the change.
- `import` refuses a file whose sha256 does not begin with the code given. It
  copies the file to the controller's `<work>/handoff/<N>/` and records the
  full sha256 in the journal as an `operator-step` confirmation on phase N.
- **Every `then` hashes the file again before reading it.** Phase N's core
  half reads `<work>/handoff/<N>/…` only after its sha256 equals the one the
  journal holds, and it stops with the hand-off code when it does not. The
  operator does not type the digest again.

A scenario that reads the code from the edge driver's JSON is reading the edge
driver's own output, which is exactly what the binding rests on. It must not
read the code from the controller, from the result file, or from anything
copied with it.

### Phase 3: the hand-off around the two halves

Phase 3's two halves are built at the `init` level:
`goatbuilder federate init --over-ssh <peering> --side edge --half-out <file>`
writes the edge half (schema `goatbuilder.phase3-edge-half/v1`) and prints its
sha256, its confirm code and the line `goatbuilder federate init --over-ssh
<peering> --side core --edge-half <file> --edge-half-sha256 <code>`
([federation-router-discovery.md](federation-router-discovery.md)). The phase 3 object wraps those two halves as they are:

- **`command`** (`--side edge --from 3 --to 3`) runs the edge half,
  `init --over-ssh xab --side edge --half-out <work>/handoff/3/edge-half.json`,
  with the init flags the plan gives. The file, its schema and its confirm code
  are the edge half's own. The edge driver holds no declaration (phase 3
  carries nothing): the half is measured for the interface the edge group
  declares in the checkout at the stop's commit (`peering_wg_interface`, else
  the goat-peering-wg role's default), as phase 2's import reads it.
- **`import`** runs the core half's file checks, nothing more:
  - the file's sha256 begins with the code;
  - its schema and peering are an edge half's for this peering;
  - it was measured no more than 24 hours ago and no more than 5 minutes in the
    future;
  - its edge host is the one this checkout's inventory names, checked only when
    the inventory names exactly one edge host; otherwise the import says the
    host was not checked.

  Each failure is GB-114. It then copies the file under `<work>/handoff/3/` and
  journals its sha256.
- **`then`** (`--from 3`) hashes the file again (above), then runs the core
  half: `init --over-ssh xab --side core --edge-half
  <work>/handoff/3/edge-half.json --edge-half-sha256 <the journaled sha256>`,
  with the plan's init flags. The core half runs every file check again,
  including the 24-hour bound at that moment. At measure time it also checks
  that the half was measured for the interface the init flags ask for. It then
  joins, builds and signs the package.

One thing changes in the halves as written: when the edge half runs inside the
one command, its last line names the one command's `import` and `then` instead
of the `init --side core` line, and it prints the way-back object with `-o
json`. `init` run on its own keeps printing what it prints.

Status: built (`crates/goatbuilder/src/federate/handoff.rs`, `import_edge_half`;
`federate/mod.rs`, the phase loop's halves; tests
`phase_3_stops_with_the_edge_half_hand_off_object`,
`the_edge_driver_measures_phase_3s_edge_half_and_the_controller_joins_it`,
`the_edge_driver_measures_phase_3s_edge_half_with_no_declaration_of_its_own`,
`a_phase_3_edge_half_that_does_not_hold_is_not_imported` and
`a_two_driver_phase_3_measured_here_is_refused` in
`crates/goatbuilder/tests/federate_two_drivers.rs`, against stand-in `ssh` and
`ansible-inventory` commands that record which host each call reached). Both
halves run in process with their reports on stderr, so `-o json` stays one
document. The edge driver's run reaches only the edge host and the controller's
`--from 3` only the core host. The import takes `--edge-group <group>` when the
edge's group is not `<peering>_edge`. Phase 3 of a two-driver peering always
measures over SSH: a run from phase 3 with `FED_MEASURE=here` is refused before it
acts (GB-267). In the tests no core router answers, so the core half stops at its
own refusal (GB-113) after the join; the package built and signed from the two
halves inside the one command is not shown by a test. Not measured: the test
environment's two-driver scenario has not run phase 3.

### Phase 11: the transport, on the edge alone

Phase 11 has no core half. Its hand-off moves the transport play to the edge driver, and its
import is the controller's whole part of it.

- **The stop** carries every file the play reads from the controller's `<work>`, each by its
  sha256 (`handoff::phase_11_carry`): each file in `<work>/applied/ops/ansible/group_vars/<edge>/`,
  the agreement, and the partner's package (from `FED_COUNTERPARTY`, else
  `<work>/theirs.canonical.json`, carried as `theirs.canonical.json`). `command` names each with
  `--expect <file>=<sha256>`, and the stop's text names each file to copy to the same path under
  the edge driver's `<work>`. `command` also names the controller's `--edge-group` (and `--env`
  when the run has one), so the edge runs on the same group; `then` names both and `import`
  the edge group, and so do the way back's `import` and `then`. The stop journals the
  object's commit and the digest of what it carries on phase 11's record (`handoff_commit`,
  `handoff_carried`). When one is missing here, the stop gives no object and nothing of
  phase 11 runs (GB-344). A phase 11 that is not one transport play (no play for the agreement's
  transport, or other steps around it) is refused as not built (GB-267). Over ipsec-fips the
  stop carries the agreement alone: `peering-edge.yml` reads its values from the checkout, at the
  stop's commit, and nothing from `<work>` (see "Phase 11 over ipsec-fips" below).
- **`command`** (`--side edge --from 11 --to 11`) checks the commit and every carried file
  (GB-278); it needs the carried files named (`--expect`), read from its `<work>` alone. Since the
  play loads every file in the folder of its own edge group's rendered group_vars, that folder
  (`applied/ops/ansible/group_vars/<the run's edge group>/`) must hold exactly the carried files,
  both ways: a carried file missing there, a carried group_vars file for another group, and any
  other file, folder or link there are each refused before anything runs (GB-278). It then runs
  `peering-wg.yml` with one JSON `-e` naming `peering_transport_result=<work>/handoff/11/edge.json`,
  `peering_transport_peering=<peering>` and `fed_counterparty=<work>/theirs.canonical.json`, the
  edge driver's own `<work>` (`handoff::phase_11_half`). With a result asked for, the play's
  first task refuses to run on more than one host, before the role changes any. The play's last task
  (`ops/ansible/tasks/peering-transport-result.yml`) reads the interface
  back with `wg show <interface> allowed-ips` and `ip -o -4 addr show dev <interface>` and writes
  what it holds on the driver: public keys and addresses, no other column. The edge driver's
  goatbuilder then adds the commit it ran at and `carried`, the sha256 of the sorted
  `<file>=<sha256>` lines it was carried, before it hashes the file for the confirm code.
- **`import`** checks the confirm code, then that the file is this peering's edge result: the
  schema, the peering, the edge side, the wireguard transport, an interface name, exactly one
  peer, that peer's key the one the partner's package here offers (`transport_offer.public_key`),
  its one allowed address the partner's link address and the interface holding ours (both as
  phase 9 rendered them, `goat_peering_remote_link_ip` and `goat_peering_local_link_ip`; a key two
  rendered files set differently, or a rendered file that is not a mapping, is refused), the
  interface the edge group declares (`peering_wg_interface` in its group_vars at the stop's
  commit, else the role's default), and that it is this hand-off's result (checked under the peering's lock, on
  the journal read there): its `commit` and `carried` are the ones the stop journaled, and what this hand-off carries here still has
  that digest. A result of an earlier hand-off made at the same commit from the same carried set
  is the same interface state, and is taken as this one's. Anything else is GB-277, and nothing is placed or
  recorded. The import places the file, journals its sha256, and records phase 11 passed, bound
  to it; `then` is `--from 12`, which stops at phase 12's hand-off. When the run waiting at phase 11 was a `federate deploy`,
  phase 11 ran on the edge and changes nothing on the controller, so the import first holds the
  plan to phase 10's baseline (`<work>/plan/deployed.json`, `deploy::holds_at_import`): anything
  the plan was made from that changed while the run waited is refused (GB-188) before anything is
  placed or recorded, and the baseline is left as phase 10 wrote it. That check runs under the
  peering's lock; when the plan is gone or replaced, the import says in a row read as not
  checked that it could not hold it, and a deploy of that plan refuses before it runs a phase.

**Phase 11 over ipsec-fips.** The same stop, command and import, with what `peering-edge.yml`
reads and holds:

- **The stop** carries `agreement.json` alone (the edge driver's plan reads its transport to
  choose the play). The IPsec play loads no rendered folder and reads no partner package; its
  values (`peering_edge_*`) come from the edge group's group_vars in the checkout, which the
  edge driver holds at the stop's commit, and its certificates are already on the edge, placed
  by the offline CA ceremony.
- **`command`** refuses any carried file beside the agreement (GB-278), then runs
  `peering-edge.yml` with one JSON `-e` naming `peering_transport_result` and
  `peering_transport_peering`, and no `fed_counterparty`. With a result asked for, its first
  task refuses more than one host. Its last task (`ops/ansible/tasks/peering-edge-transport-result.yml`)
  writes, as `goatbuilder.phase11-edge/v1` with transport `ipsec-fips`: the link interface
  (`peering_edge_link_ifname`) and its addresses, whether `goat-peering-link@<name>.service` is
  active, the two peering identities (`peering_edge_local_id`, `peering_edge_remote_id`), our
  leaf certificate's subject common name, sha256 and the certificate itself (`leaf.pem`, public),
  and the partner CA certificate's sha256. It reads certificates with `openssl x509` (subject,
  fingerprint, PEM) and never opens the key.
- **`import`** checks the schema, the peering, the edge side and the ipsec-fips transport; the
  interface the edge group declares (`peering_edge_link_ifname`, else the role's default
  `ipsec-<peering_edge_name>`); the link service active; both identities the agreement's
  `peering_cn` for us and for the partner (the partner is the party whose package is here); our
  leaf issued to our identity; both sha256 values 64 hex digits; `leaf.pem` exactly one
  certificate whose DER has the leaf's sha256 and whose subject common name is our identity; the
  interface holding our link address from the agreement's `link_subnet`; and `commit` and
  `carried` as for wireguard. Anything else is GB-277, nothing placed or recorded. An `our-leaf`
  row names the leaf's sha256. The controller holds no copy of our per-peering IPsec CA either
  (the offline-CA ceremony issues the leaf), so its chain is checked only when the operator gives
  that CA's certificate: with `--ipsec-ca <file>` (exactly one CA certificate, PEM) the import
  checks the leaf's issuer is the CA's subject and the CA's key signed it, refuses otherwise
  (GB-277), and an `our-ipsec-ca` row names the CA's sha256
  (`an_ipsec_phase_11_import_checks_our_leaf_against_our_ipsec_ca`,
  `an_ipsec_phase_11_import_refuses_a_leaf_our_ipsec_ca_did_not_issue`); without it that row reads
  "not checked" and `-o json` marks it skipped. `--ipsec-ca` on another phase's import or a
  wireguard one is refused (GB-277). The controller holds no copy of the
  partner's per-peering IPsec CA (it comes from the partner outside their package), so the
  import prints its sha256 in a `partner-ca` row that reads "not checked", for the operator to
  read against the fingerprint the partner gave; `-o json` marks the row skipped, so no reader
  takes the partner CA as checked.
- **Rotation.** `goatbuilder federate rotate <partner> ipsec-leaf|ipsec-ca` passes the
  rotation into phase 11's play, and the edge driver's command is the plain transport run,
  which carries none: on a two-driver peering it is refused before the rotation's record is
  written (GB-267, `rotating_a_two_driver_peerings_ipsec_credentials_is_refused`), as every
  rotation of a two-driver peering is.

Status: built (`crates/goatbuilder/src/federate/handoff.rs`, `phase_11_carry`, `phase_11_half`,
`import`; tests `phase_11_stops_with_the_transport_hand_off_carrying_what_its_play_reads`,
`the_edge_driver_runs_phase_11_and_the_controller_imports_it`,
`a_phase_11_edge_result_that_does_not_hold_is_not_imported`,
`the_edge_driver_refuses_a_phase_11_carried_file_that_changed`,
`phase_11_with_nothing_rendered_hands_off_nothing`,
`a_phase_11_with_no_play_for_the_transport_is_refused_as_not_built`,
`an_ipsec_phase_11_stops_carrying_the_agreement_alone`,
`the_edge_driver_runs_an_ipsec_phase_11_and_the_controller_imports_it`,
`an_ipsec_phase_11_edge_result_that_does_not_hold_is_not_imported`,
`the_edge_driver_refuses_an_ipsec_phase_11_carrying_more_than_the_agreement`,
`the_edge_driver_refuses_a_file_phase_11_did_not_carry`,
`an_imported_phase_11_holds_the_deploy_to_phase_10s_baseline` and
`an_imported_phase_11_of_a_plain_run_writes_no_baseline`
in `crates/goatbuilder/tests/federate_two_drivers.rs`, against a stand-in play;
`tests/test_peering_transport_result.py` runs the real play's own tasks with stand-in roles, `wg`
and `ip`, and `tests/test_peering_edge_transport_result.py` runs `peering-edge.yml`'s with
stand-in roles, `systemctl`, `ip` and `openssl`). Not measured: the test environment's
two-driver scenario has not run phase 11.

### Phase 12: the edge router on the edge, the republisher on the core

Phase 12 is two plays, the edge router (`peering-zenoh-edge.yml`) on the edge group and the
republisher (`peering-republisher.yml`) on our core group, and on two drivers each runs where it
reaches (`federate/handoff.rs`, `phase_12_half`). The edge router play's read-only checks against
our core run on the controller, which reaches the core (`peering-zenoh-core-checks.yml`,
`phase_12_core_checks`).

With one driver, neither play restarts its stack: both run with `goat_peering_restart_together`
on, each records the restart it owes on its host, and the republisher's run, limited to
`<edge group>:<with>_core`, ends with a play that restarts the edge router and the republisher in
one task on both hosts at once, so a stage that changes both stops the flow once. A host's mark
is removed only after its restart succeeds, so a failed run leaves it to the next. The edge's
check that it dialled our core (`roles/goat-zenoh-edge/tasks/inward-link-check.yml`) then runs in
that play, on the restarted container; the edge play skips it when it defers. The same task can
restart our core router, which listens only after it has loaded its storages (about a minute for a
goatlite core with a thousand), so the check first waits, up to `goat_zenoh_edge_inward_wait_seconds`
(300 s), for the core to answer a TLS handshake on its port from the edge's network namespace (a
port docker publishes accepts a TCP connection while the router behind it is still starting), then gives
the edge `goat_zenoh_edge_inward_settle_seconds` (8 s) to dial it. It counts only a connection the edge
opened (the core's address and port as the peer), and refuses a core that never answered apart from an
edge that did not dial a core that answers (F-474) (**built**, `tests/test_peering_restart_together.py`).
The edge's ledger
entry is still promoted in the edge play, after its other gates and before the joint restart. With two drivers
each half switches it off: the edge driver's play restarts the edge, and the controller's runs keep
`--limit <with>_core` and restart the republisher in its own play (**built**,
`tests/test_peering_restart_together.py` and the phase 12 tests in `federate/mod.rs` and
`tests/federate_two_drivers.rs`; not yet measured in a rotation run).

- **The core checks.** Before the stop, the controller removes any record an earlier run left and
  runs `peering-zenoh-core-checks.yml` on `<with>_core` with the edge group's applied values,
  which writes `<work>/handoff/12/core-checks.json` (`goatbuilder.phase12-core-checks/v1`: the
  grant's digest and the core configuration's). A play that fails, or a record that is not that
  schema with a `sha256:` grant, is phase 12 failed (GB-183), and no hand-off is given.

- **The stop.** The controller stops at phase 12 carrying, by sha256, every file the edge
  router play reads from `<work>`: what phase 9 rendered for the edge group, the agreement, the
  two edge certificates phase 8 signed from phase 2's requests (`pki/peering-outward.pem`,
  `pki/peering-inward.pem`), our CA's certificate (`pki/our-ca.pem`) and the partner's CA
  (`theirs-ca.pem`), and the core checks' record. It never carries a key: the edge made its own two keys in phase 2, and our
  core's leaf key in `<work>/pki` stays on the controller. A file to carry that is missing, or a
  certificate file that holds a private key, is GB-344, and no object (`phase_12_carry`). The stop
  has its own value, as at 11 and 13, and journals its commit and carried digest.
- **The edge driver.** `--side edge --from 12 --to 12` checks the carried files as at 11 and 13
  (the edge group's folder holds exactly what was carried) and runs the edge router play alone
  with `goat_zenoh_edge_keys_on_edge=true`, so the role installs the certificates beside the
  edge's own keys and reads no key on the driver, and with `goat_zenoh_edge_core_checked` set to
  the grant in the carried record, so the role skips its own core checks for that grant only. With `peering_edge_router_result` the play
  ends by writing, once and on the driver, an entry for every edge host it was given
  (`ansible_play_hosts_all`; a host with no entry means no result is written):
  `goatbuilder.phase12-edge/v2`, by edge host, whether the router's container runs, its
  configuration's sha256, the sha256 of the leaf the partner-facing listener presents in a TLS
  handshake made from the edge host (DER, read as the partner reads it), and the sha256 of the
  inward leaf and partner CA files the configuration names, read on the host
  (`ops/ansible/tasks/peering-edge-router-result.yml`). Nothing is read inside the container, and
  only digests and the running state leave the edge.
- **The import.** `import` holds the result to its stop (the commit, carried digest and value it
  journaled, and what `<work>` carries still that set), then checks every edge host: its router
  runs, its configuration digest is a sha256, its listener presents the outward leaf carried (the
  sha256 of that certificate's DER), and it holds the inward leaf and partner CA carried. Anything
  else is GB-277, and nothing is placed or recorded. The first import journals, per edge host,
  what its router runs with (`state.json`, `edge_presented`); an import whose edge host runs with
  other certificates than the journal holds for it is GB-277.
- **The core half.** `--from 12` uses the import only while phase 12 is the stop it was imported
  for and the result still holds against `<work>` (`phase_12_current`); otherwise it makes a new
  hand-off, as at 13. Then it runs the core checks again into `handoff/12/core-checks.again.json`
  and compares that with the carried record: one that differs (another grant or core
  configuration) exits 75 before the republisher, phase 12 fails, and the next run makes a new
  stop (`phase_12_core_again`). Then it runs the republisher play alone on our core.
- **An edge keeps the trust it was handed.** The first phase 12 stop journals the certificates it
  hands out (`state.json`, `edge_handed`); once `edge_presented` holds an edge host, that is the
  reference instead. A phase 12 stop that would carry another outward or inward leaf, or another
  partner CA, is refused before any hand-off (GB-549), with or without an import: the edge may run
  the first set already, and a re-run does not hand it new trust. No phase outcome and no removed
  hand-off file clears either journal; changing them is a rotation, refused on two drivers
  (GB-267). The role refuses the same on the edge (an
  installed certificate whose bytes differ, GB-267).

### Phase 13: the SPIRE forwards on the edge, our server's tasks on the core

Phase 13 is one play, `peering-spire.yml`, whose role (`goat-peering-spire`) runs the bundle
forwards on the edge and delegates the rest to our SPIRE server host. `peering_spire_half` splits
it: `edge` runs the forwards on the edge alone, `core` runs the tasks on our SPIRE server host
alone, `values` changes nothing and writes what the edge half will read on each edge host, and
`both`, the default, runs everything as with one driver.

- **The stop** carries, each by its sha256 (`handoff::phase_13_carry`), each file in
  `<work>/applied/ops/ansible/group_vars/<edge>/`: they name the partner, its trust domain and the
  two link addresses the forwards use. The bundle files `ours.spiffe-bundle` and
  `theirs.spiffe-bundle` are not carried: only the tasks on our SPIRE server host read them, and
  those are the core half. A missing file gives no object and runs nothing of phase 13 (GB-344). A
  phase 13 that is not that one play is refused as not built (GB-267). Then the stop asks this
  controller's own Ansible what the edge half will read (`handoff::phase_13_values`): it runs the
  same play here, at the stop's commit, with `peering_spire_half=values`,
  `peering_spire_values_result=<work>/handoff/13/values.json` and `ansible_connection=local`. The
  values half gathers no facts and reaches no host
  (`roles/goat-peering-spire/tasks/values.yml`): each edge host sets, from its own variables as
  Ansible resolves them, whether SPIRE is on (`peering_spire_enabled | bool`), the partner, the
  inbound forward's address and port, each forward's target, the declared outbound listen address
  and the outbound port,
  and the controller writes them all as `goatbuilder.phase13-values/v1`. A play that fails or
  leaves no answer gives no object (GB-277), and so does a checkout that is no longer clean at the
  stop's commit once the play ran, since the answer would not be that commit's. The stop journals
  the commit, the digest of the carried set, as phase 11's does, and the sha256 of the answer.
- **`command`** (`--side edge --from 13 --to 13`) checks the commit and every carried file
  (GB-278), each named with `--expect` and read under the edge driver's `<work>` alone (a copy in
  the checkout does not stand in for one), and the rendered folder there holding exactly the
  carried files, since the play loads every file in it (GB-278, as phase 11). Then it runs the play
  with `peering_spire_half=edge`,
  `peering_spire_result=<work>/handoff/13/edge.json` and `peering_spire_peering=<peering>`
  (`handoff::phase_13_half`). The edge half runs the forwards (their units, sockets and the
  refusal of another peering's forward on the same address) and nothing on our SPIRE server host.
  Each edge host sets its own entry (`roles/goat-peering-spire/tasks/edge-result.yml`): the
  address it listens on for our SPIRE server (`peering_spire_outbound_listen`, read from the edge's
  route when not set), and each forward socket's unit, listen address, target (our SPIRE server's
  address inbound, the remote link address outbound, each with the bundle port) and whether
  `systemctl is-active` says it is active; with SPIRE off on that host (`peering_spire_enabled:
  false`), its entry says so and nothing else. The play's last play writes every edge host's entry
  once, keyed by host, on the driver (`goatbuilder.phase13-edge/v2`). It counts every edge host the
  play was given (`ansible_play_hosts_all`), so an edge host that failed or could not be reached
  has no entry: the play names it and writes no result. Edge hosts whose forwards differ show as
  different entries rather than one overwriting another. The edge driver's goatbuilder stamps the result with the commit it ran at and the
  digest of what it was carried.
- **`import`** checks the confirm code, then that the file is this peering's edge result: the
  schema, the peering, the edge side, at least one edge host and every edge host's entry the same
  (`phase_13_edge_entry`; edge hosts whose entries differ are refused, naming both hosts and the
  key), and in that entry either SPIRE off, or both forwards active, the listen
  address an IPv4 address (the role writes it unbracketed into the forwards and our bundle
  endpoint URL, so an IPv6 one is refused) and the outbound forward listening on it. Under the
  peering's lock it holds the result to the stop: the commit and carried digest the stop
  journaled, the checkout here still at that commit, and what phase 9 rendered for the edge group
  still that carried set. It then holds the result to this controller's answer at the stop
  (`phase_13_agrees`): the answer still the one the stop journaled, every edge host's entry whole
  and the same as the others' on each side (a multi-host edge group whose hosts read different
  values, on the controller or on the edge, is refused naming the hosts and the key), the edge
  result naming exactly the edge hosts the answer names, each port a decimal port number, and the
  result agreeing with it on whether SPIRE is
  on, the partner, the inbound forward's address and port, each forward's target (naming
  `peering_spire_server_addr` or `peering_spire_remote_link_ip` when the address differs, and
  `peering_spire_server_bundle_port` or `peering_spire_bundle_port` when the port differs), the
  outbound port and, when one is
  declared for the edge, the outbound listen address (the core half is given the edge's, and an
  extra variable outranks a declared one). Both sides are Ansible's own reading of the same commit
  and carried files, so the import models none of Ansible's variable rules: inventory plugins and
  executable inventories, group and host precedence, role dependencies, imported playbooks,
  templated defaults and `ansible.cfg` are read by Ansible on each side, and a difference between
  the two drivers' Ansible, its configuration or its environment shows as a difference
  (`phase_13s_import_refuses_a_result_this_controllers_ansible_does_not_agree_with`,
  `phase_13s_import_holds_every_edge_host_to_the_controllers_answer`,
  `tests/test_peering_spire_values.py`). Each refusal is GB-277 naming the key, and nothing is
  placed or recorded. Phase 13 does not pass at the import.
- **`then`** (`--from 13`) hashes the imported file again, reads it again, and uses it only for
  the stop it was imported for: phase 13 still waiting on the edge driver, the checkout still at
  the stop's commit, and the result still held to the stop as at the import (`phase_13_current`).
  Each new stop at phase 13 drops the earlier import, so even at the same commit and carried set
  it needs a new edge run and import (the edge's address and forwards are live state). The stop's own
  value (`stop` in the hand-off object), which the edge stamps into its result, is compared at
  the import, so a result made for an earlier stop is refused (built). When the import is gone, changed or no longer held, `--from 13` runs no
  play, says why the import is not used, and makes a new hand-off bound to what is here now.
  Otherwise it runs the play with
  `peering_spire_half=core` and `peering_spire_outbound_listen=<that address>`. The play gathers
  no facts in the core half, and every task it runs is delegated to our SPIRE server host or runs
  on the controller, so it never reaches the edge host: the partner's bundle imported unless ours
  holds a newer one, the relationship declared with the partner's bundle endpoint at the edge's
  outbound forward, and our server read back holding the partner's bundle. The role refuses a core
  half with no listen address before it acts. With SPIRE off on the edge, the core half is given
  no address, and our side's own `peering_spire_enabled` decides: off, the role says NOT DONE and
  stops. Phase 13 passes when the core half does.

Status: built (`crates/goatbuilder/src/federate/handoff.rs`, `phase_13_carry`, `phase_13_half`,
`phase_13_edge_result`, `phase_13_edge_entry`, `phase_13_bound`, `phase_13_values`, `phase_13_agrees`,
`phase_13_current`; `federate/run.rs`, `bind_handoff`, `bind_values`; `federate/mod.rs`;
`roles/goat-peering-spire/tasks/main.yml`, `roles/goat-peering-spire/tasks/values.yml`;
tests
`phase_13_stops_with_the_spire_hand_off_carrying_what_its_edge_half_reads`,
`the_edge_driver_runs_phase_13s_forwards_and_the_controller_the_spire_server_tasks`,
`a_phase_13_edge_result_that_does_not_hold_is_not_imported`,
`a_phase_13_edge_with_spire_off_imports_and_the_core_half_names_no_address`,
`phase_13_with_nothing_rendered_hands_off_nothing`,
`the_edge_drivers_phase_13_runs_only_on_what_it_was_carried`,
`phase_13s_result_is_bound_to_the_commit_and_files_of_its_stop`,
`an_imported_phase_13_result_is_used_only_for_the_stop_it_was_imported_for`,
`a_new_phase_13_stop_never_runs_on_an_earlier_stops_import`,
`a_phase_13_import_that_is_gone_or_changed_gives_a_new_hand_off`,
`phase_13s_import_holds_the_result_to_what_was_rendered_and_declared_for_the_edge`,
`phase_13s_stop_records_this_controllers_answer_without_reaching_the_edge`,
`phase_13s_stop_gives_no_hand_off_when_this_controllers_answer_fails`,
`phase_13s_stop_gives_no_hand_off_when_the_checkout_moves_during_its_answer`,
`phase_13s_import_refuses_a_v1_edge_result`,
`phase_13s_from_13_does_not_use_a_result_whose_edge_hosts_differ`,
`phase_13s_import_holds_every_edge_host_to_the_controllers_answer`,
`phase_13s_import_refuses_a_result_this_controllers_ansible_does_not_agree_with` and
`phase_13s_import_refuses_an_ipv6_listen_address` in
`crates/goatbuilder/tests/federate_two_drivers.rs`, against stand-in plays;
`tests/test_peering_spire_halves.py` runs the real play's two halves, each against a host it must
not reach, with stand-in `docker` and `systemctl`, the edge half in check mode;
`tests/test_peering_spire_values.py` runs the real play's values half with a stand-in `ssh` that
must not be called, once for each way of setting a value that Ansible honours, and once with each
of its two guards alone: no facts gathered, and `ansible_connection=local`). Not measured: the
test environment's two-driver scenario has not run phase 13.

### Phase 12's core checks, from the controller

**Built.** goat-zenoh-edge's `tasks/core-checks.yml` holds both checks, `main.yml` reaches the
core only through it, the controller's play is `ops/ansible/peering-zenoh-core-checks.yml`, and
the skip and the GB-550 refusal are tested (`tests/test_zenoh_core_checked.py`, localhost with a
stand-in `docker`). goatbuilder runs that play before phase 12's stop, carries its record, tells
the edge play its grant and runs the checks again at `--from 12` ("Phase 12: the edge router on
the edge, the republisher on the core"; `federate/handoff.rs`, `phase_12_core_checks`,
`phase_12_core_again`; tests in `crates/goatbuilder/tests/federate_two_drivers.rs` against
stand-in plays). Not measured.

Phase 12's edge play, `peering-zenoh-edge.yml`, runs two read-only
checks against our core router before it writes anything: that the core's key storage is covered
by the key-bundle grant (goat-zenoh-edge's `tasks/key-storage-check.yml`) and that each admitted
ingress scope has a receive store on the core (`tasks/ingress-storage-check.yml`). Both find the
core router through `tasks/find-core.yml`, on the edge host or on the one host of
`<partner>_core`, and read its configuration there. The edge driver has no route to the core, so
on two drivers these checks run on the controller, which reaches the core, and the edge run uses
their result:

1. Before it makes phase 12's stop, the controller runs the checks alone: a play against
   `<with>_core` that loads the edge group's applied values, as phase 11's and 13's plays do
   (`ops/ansible/tasks/peering-applied-vars.yml`), and includes goat-zenoh-edge's checks with the
   core router found on that host. It writes nothing on the core. It writes
   `handoff/12/core-checks.json` in `<work>`: the digest of the grant values the checks read
   (`goat_zenoh_edge_key_bundle_key_exprs`, `goat_zenoh_edge_ingress_key_exprs` and the two
   scope-check switches, as canonical JSON) and the sha256 of the core configuration they read
   (the text the read returned, without its final newline). The play needs `fed_work`,
   `fed_edge_group` and exactly one core host, and a run given `goat_zenoh_edge_core_checked`
   refuses and writes nothing: the record comes only from a run that read the core.
   A check that fails is phase 12 failed, and no stop is made.
2. The stop carries that file by sha256 like its other carried files, so its digest is journaled
   in the carried set beside the commit, and the edge driver's run passes the grant in it to the
   edge play as `goat_zenoh_edge_core_checked`.
3. On the edge, goat-zenoh-edge computes the same digest from the values it was given. When it
   equals `goat_zenoh_edge_core_checked`, the role skips `find-core.yml` and both checks and says
   so with the digest; when it differs, the role refuses before its first write. Without
   `goat_zenoh_edge_core_checked` the role runs the checks as today.
4. `--from 12` runs the checks on the core again before the republisher, into
   `handoff/12/core-checks.again.json`. A record that differs from the one the stop carried (a
   grant digest or core configuration) exits 75 before the republisher: phase 12 fails, and the
   next run sets the import aside and makes a new stop, as a changed commit does.

The edge's skip rests on the controller's checks: the digest binds them to the values the edge
play uses, and the stop binds them to its commit and carried files. A grant the edge driver
changes after the stop no longer matches and is refused.

### Each hand-off, filled in

For a peering `xab` seen from `xaa`, with default working directories and an
edge group `<edge>`. Every `command` begins `["goatbuilder", "federate", "xab",
"--side", "edge", "--from", "<N>", "--to", "<N>", "--expect-commit",
"<commit>"]` and ends with one `--expect <file>=<sha256>` pair per `carry`
entry. Every `import` is `["goatbuilder", "federate", "import", "xab", "<N>",
"{result}", "--sha256", "{code}"]`. Every `then` hashes its file first.

| Phase | What `command` runs on the edge | `carry`, beyond the pinned checkout | `result` | `then` |
|---|---|---|---|---|
| 1 | preflight's edge checks only | none | `handoff/1/edge.json` (the edge checks' results) | `--from 1`: the core checks and `signing-ca`, then the join |
| 2 | the federation interface and its key, and the edge's two leaf keys and their certificate requests (built: `peering-prepare.yml` with `peering_prepare_half=edge` and `peering_prepare_edge_keys`, which runs goat-zenoh-edge's `tasks/edge-keys.yml`: each key made once under umask 077 in the role's certificate directory (0700), 0600 as made; refused while `goat_zenoh_edge_install_certs` is off) | none | `handoff/2/edge.json` (`goatbuilder.phase2-edge/v2`: the interface and its public key, or none on an edge with no WireGuard interface, and one certificate request per edge leaf, `peering-outward` and `peering-inward`, each exactly `CN=<the name phase 8 derives>`; no private key; the import refuses a v1 result, a `PRIVATE KEY` block, another leaf's request or a body that is not one request) | `--from 2`: the SPIRE bundle export on the SPIRE server host (`peering_prepare_half=core`), which reaches no edge host |
| 3 | the edge half above | none | `handoff/3/edge-half.json` (`goatbuilder.phase3-edge-half/v1`) | `--from 3`: the core half, then phases 4 to 10 on the controller |
| 11 | the transport: `peering-wg.yml` (wireguard) or `peering-edge.yml` (ipsec-fips) with `peering_transport_result` | every file phase 9 rendered for the edge group, `applied/ops/ansible/group_vars/<edge>/federation-xab.yml` and `…/federation-xab-transport.yml` (`work`: the play's pre-task reads that folder under `fed_work`, `ops/ansible/tasks/peering-applied-vars.yml`, not the copies phase 10 places in the checkout); `agreement.json` (`work`: the edge driver's plan reads its transport to choose the play); `theirs.canonical.json` (`work`: the partner's package, `fed_counterparty`, whose offered key the role dials). Over ipsec-fips, `agreement.json` alone (`peering-edge.yml` reads the checkout and nothing from `<work>`) | `handoff/11/edge.json` (`goatbuilder.phase11-edge/v1`: wireguard, the interface, each peer's public key and allowed addresses, the interface's addresses; ipsec-fips, the link interface, its service, the two peering identities, our leaf's subject, sha256 and certificate, the partner CA's sha256, the interface's addresses) | `--from 12`: phase 11 has no core half; its import journals it passed; `--from 12` stops at phase 12's hand-off |
| 12 | the edge router: `peering-zenoh-edge.yml` with `goat_zenoh_edge_keys_on_edge`, `peering_edge_router_result` and `peering_edge_router_peering` (built) | every file phase 9 rendered for the edge group (`work`, as at 11); `agreement.json` (`work`: the role checks the leaves against the identities it derives); `pki/peering-outward.pem` and `pki/peering-inward.pem` (`work`: the two edge certificates phase 8 signed from phase 2's requests; the edge's keys never left it); `pki/our-ca.pem` (`work`); `theirs-ca.pem` (`work`: the partner CA, `goat_zenoh_edge_partner_ca_src`, installed at `goat_zenoh_edge_partner_ca_path`); `handoff/12/core-checks.json` (`work`: the record of the controller's checks against our core, whose grant the edge play is told). Never a key: a carried file that holds one is refused (GB-344) | `handoff/12/edge.json` (`goatbuilder.phase12-edge/v2`: by edge host, whether the router runs, its configuration's sha256, the sha256 of the leaf its partner-facing listener presents, and of the inward leaf and partner CA files) | `--from 12`: the core checks again, compared with the carried record, then the republisher on the core alone, `peering-republisher.yml` with `--limit <with>_core` |
| 13 | the edge's SPIRE forwards (`goat-peering-bundle-in-xab`, `goat-peering-bundle-out-xab`): `peering-spire.yml` with `peering_spire_half=edge` and `peering_spire_result` (built) | every file phase 9 rendered for the edge group, `applied/ops/ansible/group_vars/<edge>/federation-xab.yml` and `…/federation-xab-transport.yml` (`work`, as for 11): the partner, its trust domain and the two link addresses (`goat_peering_partner_trust_domain`, `goat_peering_local_link_ip`, `goat_peering_remote_link_ip`, `crates/goat-federation/src/render.rs`; the SPIRE role reads them through its own `peering_spire_*` defaults). The bundle endpoint (`peering_spire_server_addr`, `peering_spire_bundle_port`) is set in the deployment's own variables; each driver's Ansible reads it, and the import compares the two readings for each edge host (the controller's answer and the edge result each hold every forward's target), so a value set on one driver only is refused. The bundle files `ours.spiffe-bundle` and `theirs.spiffe-bundle` are not carried: only the tasks delegated to the SPIRE server host read them, and those run in the controller's half | `handoff/13/edge.json` (`goatbuilder.phase13-edge/v2`: for each edge host, where it listens for our SPIRE server, and each forward socket's unit, listen address, target and whether it is active; or SPIRE off) | `--from 13`: `peering_spire_half=core` with `peering_spire_outbound_listen`, the tasks delegated to the SPIRE server host |
| 14 | the edge's log, filtered as below (built: `ops/federation/standup/edge-trace.sh`, which reads our edge router's log where acceptance.sh reads it and keeps what `edge_trace_filter.py --from-ids` keeps) | `acceptance/ids.json` (`work`: the ids and the window the controller's half fired, `goatbuilder.acceptance-ids/v1`) | `handoff/14/edge.json` (`goatbuilder.phase14-edge/v1`: only the edge's log lines that carry those ids; the import refuses a file for other ids, another window, or with a line the filter would not keep) | `--from 14`: hashes the file again and decides the pending checks from it (`FED_EDGE_TRACE_FILE`), firing nothing |

**Phase 14 binds by id, not by time.** It is the one hand-off that comes
after the controller has acted. The controller runs its half first and records
the ids it fired: the session id of each probe and the nonce of the
round trip. Its stop carries them, with the window they were fired in, as
`acceptance/ids.json` by sha256, and its `command` runs `edge-trace.sh` with
that file (built; the ids are carried as a file rather than as `--ids` and
`--window` flags, so the edge driver's digest check covers them). The edge returns only log lines that carry one of
those ids and fall in the window widened by 5 minutes on each side, the clock
skew phase 3 also allows. This is the filter `acceptance.sh` applies today
when it keeps only the trace lines of the probe's own session (`CZID`).
The controller's `--from 14`, after the import, matches each returned line to
the probe that fired it by id, uses the window only as an outer bound, and fires
nothing again (acceptance.sh with `FED_EDGE_TRACE_FILE`). An import is used only
for the stop it was imported for: a new stop drops the earlier import, and
`--from 14` decides from an import only while phase 14 is still that stop, the
checkout is at its commit, `acceptance/ids.json` is the file it carried, and the
imported file still answers those ids; otherwise it says why, fires its half again
and makes a new stop (built: `handoff::phase_14_current`; tests
`a_new_phase_14_stop_never_decides_from_an_earlier_stops_import` and
`a_phase_14_import_that_is_gone_or_changed_gives_a_new_hand_off`). A controller half
that fails is phase 14 failed, and one that writes no ids file gives no hand-off
(GB-344); an ids file an earlier run left is removed before the half fires, so
the stop carries only this run's. The ids file names exactly one run id and
zenoh session ids (hex), in a window of at most 12 hours, so no ids file can
select every session's lines. The edge driver's `--from 14` needs the ids file
named with `--expect` and checks it under its `<work>`, where `edge-trace.sh`
reads it (GB-278), and `edge-trace.sh` reads the log over ssh only with the
edge host's key checked against `FED_SSH_KNOWN_HOSTS`, piping it straight into
the filter, so the log is never written to disk.

**What the controller trusts in the edge's lines.** The import checks that the
returned file answers this run's ids and window and holds only lines the filter
keeps (GB-277), and the confirm code binds the file the edge driver wrote. It
cannot check that the lines are the edge router's own: a line made up or left
out between the router and the file is not detected. Phase 14's edge checks
therefore trust the edge driver and the edge host as far as the operator who
runs the edge driver is trusted with that host, the same trust phase 11 puts in
the interface the edge driver reports. Binding the lines to the router itself
(a signed log) is not built.

The split run is for a drill's probes, the ones this gate row is proven with. Each side's own
probes in a session (`FED_PROBE_LAUNCHER_OURS`, federation-acceptance.md §6.4) are judged by
the partner's run start and probe ids, and the split run carries neither for them: its window is
this run's own, and its file run fires nothing. So `FED_ACCEPTANCE_TRACE=deferred` or
`FED_EDGE_TRACE_FILE`, together with `FED_PROBE_LAUNCHER_OURS` or in a session
(`FED_ACCEPTANCE_SESSION`), is refused (exit 2) before anything is fired or `ids.json` is
written, as a derived session already is. **Not built**: the split run with a session's own
probes. It would add the partner's ids to the ids the run fired, open the window at the
partner's run start less 30 s, and restore the partner's ids in the file run. Tested by
`test_a_split_run_with_our_own_launcher_or_in_a_session_is_refused_before_anything_fires`
(`ops/federation/standup/test_acceptance_trace_by_id.py`).

One hand-off covers one phase. Batching consecutive edge halves (1 to 3) into
one is not designed.

## A single hand-off at phase 8, against the code

| Proposal | What the code says | In the contract |
|---|---|---|
| The edge driver stops at phase 8, the CA key, saying "continue on the controller: `goatbuilder federate <partner> --from 8`" | Phase 1 already needs the core and the CA key (`signing-ca`), and phases 2 and 3 need the core | Hand-offs at every phase that needs the other side, not one at phase 8 |
| The plan and its approval digest are committed to the checkout both machines pull | A plan is accepted only from its own `<work>` (GB-201), and its inputs are rechecked on the deploying machine (GB-188) | The plan and approvals stay on the controller, the only machine that deploys |
| The journal is per machine | It is, today: `<work>/state.json` | Kept |
| `status` merges the two | It reads one machine's working directories | The controller's `status` shows the edge results it imported; no merge of two journals |

## What has to be built

- Each phase's side, in the phase list, and a `--side edge` mode that runs only the edge half of
  a *both* phase and only *edge* phases, refusing anything else with a hand-off.
- The halves of phases 1, 2, 3, 12, 13 and 14 as separate steps (built for 12: its two plays, each run alone): preflight's checks selected by
  side (`preflight.py --only` exists and selects by check); phase 3 measuring the edge and the core
  separately and joining the two before signing. As built, phase 3's over-SSH measurement reaches
  the edge and the core from one machine in one call (`federate/measure.rs`, `over_ssh`), and it is
  the default (`FED_MEASURE=here` measures on the host instead, which reaches the core through
  `DOCKER_HOST`), so phase 3 cannot run on either driver alone until its two halves are separate:
  the *both* marking of phase 3 depends on that split; the SPIRE tasks that delegate from the edge
  play to the SPIRE server host, run from the controller (built for phase 13:
  `peering_spire_half`, "Phase 13: the SPIRE forwards on the edge, our server's tasks on the
  core").
- Leaf issuance from a signing request: the edge's keys made on the edge driver, signed in
  phase 8. The signing is built, not yet wired: `mint-peering-leaves.sh --request
  peering-outward=<file> --request peering-inward=<file> --key-record <file>` signs each
  edge leaf from its request with our CA (the CA whose fingerprint the agreement names for
  us), under the names phase 8 derives from the agreement and its own extensions, and writes
  no key file for it. It refuses (GB-313), before signing either edge leaf, a request whose
  subject is not exactly one attribute, CN = the derived name; one with any extension or
  attribute (refused, never stripped); a key that is not EC P-256; a signature weaker than
  ECDSA with SHA-256, or a self-signature that does not verify; and a reused key: the other
  request's, our CA's, another leaf's in the output folder or a previous set there, or one
  the key record lists. The key record holds each signed key's fingerprint, outside the
  output folder, so the check outlives the folder being cleaned; a `--key-record` that resolves
  inside the output folder, links followed, is refused before anything is signed
  (`ops/federation/standup/peering_leaf_material.py`, tests in
  `ops/federation/standup/test_peering_leaf_requests.py` with real OpenSSL). Wired for phases 2
  and 8: the edge makes its keys and requests in phase 2 (above), and a two-driver phase 8 writes
  the two imported requests beside the imported result, after hashing it again, and signs them
  with `--request` and `--key-record <deploy.state_dir>/<site>-ca/<peering>-edge-leaf-keys.json`,
  outside `<work>` (`handoff::phase_8_requests`). The record stays beside our CA's state unless
  the peering's entry sets `edge_key_record:`, which must be an absolute path (`~` allowed) that
  does not resolve inside `<work>`, links followed; `<work>` holds phase 8's output folder,
  `<work>/pki`, so this is stricter than the helper's own check, which still runs. Once a
  two-driver phase 8 passes, two places say a record exists: the journal (`edge_key_record` in
  `<work>/state.json`) and a marker beside our CA's state,
  `<deploy.state_dir>/<site>-ca/<peering>-edge-leaf-keys.expected`, which names the record
  wherever `edge_key_record:` puts it, with the record's length and sha256 when that phase 8
  finished, and outlives `<work>`. A later phase 8 that either one says should find a record,
  and that finds none at the place it would use, an empty one, or one that does not begin with
  exactly the bytes the marker hashed (the helper only appends), is refused before it signs
  anything (GB-340), because a record emptied, edited or swapped would forget keys signed
  before. The journal holds the same length and sha256, so the check stands with the marker
  gone. A record moved intact to a new `edge_key_record:` passes the same check. A record
  that is a symbolic link, and a declared `edge_key_record:` with a `..` step, are refused. A
  fresh or wiped `<work>` is refused the same way, by the marker. A marker that cannot be read
  is refused too. The refusal names both places when the setting moved and the file did not.
  The edge's own keys carry a marker too: phase 2 writes `.edge-made-<leaf>` beside each key it
  makes, holding the sha256 of the key's public half, and refuses to send for signing a key
  there that no marker names (a one-driver peering's phase 12 installs the controller's key at
  the same path). `peering_prepare_new_edge_keys: true` in the edge group's group_vars, for one
  run of phase 2's edge half, removes both keys and their markers so the edge makes new ones,
  and is refused while a certificate for a current key is installed beside it (the peering runs
  on that key; replacing it is a rotation):
  the way out of a reused-key refusal (GB-313) or a key that is not the edge's. Phase 2's result
  holds exactly its six fields, and each request is exactly one PEM block; anything else is
  refused at import.
  The one phase 8 that may start a record is a peering's first signing, with neither a journal
  entry nor a marker. A marker that cannot be written after phase 8 signed fails the phase,
  and the next run, whose journal names the record, writes it. The record and the marker live
  in the CA state folder beside `ca.key.age`, which is backed up as one unit
  (`docs/operations/sovereign-federation-runbook.md`, "A two-driver peering's edge key record").
  Recovery is from that backup only: no command starts a new record. Losing both the record
  and the marker, together with `<work>`, looks like a first signing; the recovery is then a CA
  rotation and new edge keys, an operator decision (`handoff::key_record`,
  `handoff::key_record_marker`, `handoff::key_record_expected`; tests
  `a_missing_key_record_is_refused_after_the_working_folder_is_gone`,
  `a_marker_that_cannot_be_written_fails_the_signing`,
  `a_two_driver_phase_8_signs_the_requests_it_imported`, `a_one_driver_phase_8_is_as_before`,
  `a_missing_key_record_is_refused_once_phase_8_has_signed`,
  `a_key_record_setting_is_used_only_outside_work` and
  `a_key_record_moved_without_its_file_is_refused`
  in `crates/goatbuilder/tests/federate_two_drivers.rs`, `tests/test_zenoh_edge_keys.py`,
  `tests/test_peering_prepare_halves.py`). The edge driver's phase 2 needs our sovereign id to
  name the requests: the controller's phase 2 object carries `--as <us>`. The role's install
  beside keys made on the edge is built (`goat_zenoh_edge_keys_on_edge`, goat-zenoh-edge's
  `tasks/certificates-check.yml`: no key read on the driver or copied; each edge key a regular
  0600 file owned by `goat_zenoh_edge_cert_owner`, with one link, readable without a
  passphrase, the key of its certificate and named by its `.edge-made-<leaf>` marker; an
  installed leaf, partner CA or our CA that differs from the one checked refused (GB-267), so
  each is installed once; `roles/goat-zenoh-edge/tests/test-certificates.sh`). Phase 12's hand-off turns it
  on (built). Not built: rotating an edge-made leaf (`rotate <partner> leaves` on a two-driver peering is refused,
  GB-267).
- The carrier for an edge result: a file the edge driver writes and the controller imports,
  with its digest, and the journal entry recording it.
- The import step on the controller: it checks the edge result's digest and records an
  `operator-step` confirmation on phase N, bound to that digest, so that the following `--from N`
  runs phase N's core half against it. Today `operator-step` is recorded only for a by-hand
  phase's stop (5, 10, phase 3's re-exchange); it has to be extended to the edge half of a *both*
  phase (1, 2, 3, 12, 13, 14).
- The hand-off stops, with one new catalog code, and the hand-off object of "The hand-off
  object": in the run's `-o json` report, in `status -o json` while the run waits, and on the
  edge driver's way back, with the human text naming the same argvs and a test checking it.
- The `import` stage word, which checks a result against its confirm code, copies it under
  `<work>/handoff/<N>/`, and journals its sha256. Built for phase 1, with phase 1's core half
  against it and the join of the two sides' results (`federate/handoff.rs`, `import`,
  `check_imported`, `join_phase_1`; tests in `crates/goatbuilder/tests/federate_two_drivers.rs`);
  a result that cannot be imported is GB-277. Built for phase 3, with the core half's file checks
  (GB-114) and the core half against the imported edge half (`import_edge_half`). Built for phase
  11, which has no core half: the import checks the interface holds the partner's key, and
  journals phase 11 passed.
- The controller's clean-tree rule: no hand-off object while its checkout has uncommitted changes;
  the stop names each file to commit.
- `--side edge` runs ending with the way-back object and its confirm code; `--expect-commit`
  and `--expect` on the edge driver, refusing a checkout at another commit or with changes, and
  a carried file whose digest differs. Built for phase 1 (`federate/handoff.rs`, `edge_run` and
  `way_back`; tests `an_edge_drivers_phase_1_writes_its_result_and_prints_the_way_back` and
  `the_edge_driver_refuses_a_checkout_or_carried_file_not_the_controllers` in
  `crates/goatbuilder/tests/federate_two_drivers.rs`); a refusal is GB-278. A carried file is
  read under the edge driver's `<work>` when it is there, else in its checkout. Built for phase 3:
  the edge half (`the_edge_driver_measures_phase_3s_edge_half_and_the_controller_joins_it`).
  Built for phase 11, with the files it carries
  (`the_edge_driver_runs_phase_11_and_the_controller_imports_it`).
- Every `then` hashing its imported file against the journaled sha256 before reading it.
- Phase 14 split by id: the controller's half first, recording the ids it fired; the edge's log
  lines carrying those ids, within the window and 5 minutes either side; the controller matching
  them by id. Built (`handoff::phase_14_carry`, `phase_14_half`, `phase_14_core`; tests
  `phase_14_fires_first_then_hands_the_edge_the_ids_it_fired`,
  `the_edge_driver_returns_phase_14s_lines_and_the_controller_decides_from_them`,
  `a_phase_14_edge_file_for_other_ids_is_not_imported` and
  `a_phase_14_half_that_fails_or_fires_nothing_hands_off_nothing` in
  `crates/goatbuilder/tests/federate_two_drivers.rs`).
- `status` showing imported edge results: built ("Where it appears").

## The scenario that proves it

Two sovereigns, each with two drivers. On each side the edge driver holds no CA key and has no
route to the core host (enforced in the test environment by the network, not by convention), and
the controller has no route to the edge host. Each side follows the hand-offs from phase 1 to
phase 14. The scenario passes when:

- every required acceptance check passes on both sides;
- no private key is present on a machine other than the one that made it;
- the controller's journal holds every phase, with each edge result's digest;
- a run killed during an edge half and started again with `--from` on the same machine finishes;
  the WireGuard peering role restarts its link when the interface does not hold the agreement,
  not only when its files changed, so a kill between writing the files and restarting the link
  does not leave a resume that changes nothing (built, #597; measured: the kill-resume scenario aims phase 11's
  kill after both of the role's files are written and before the handler, which fails on goatbuilder 0.6.0 and
  passes with the fix);
- `status` on each controller shows the peering at phase 14 with its evidence.
- each side is driven only from the hand-off objects: the scenario runs `command` on `run_on`,
  carries `result`, reads the confirm code from the edge driver's own JSON, runs `import` and
  `then`, and checks that the text of every stop names the same argvs.

The federation test environment reads each condition as follows (`ops/federation-e2e/units/twodrivers.sh`,
`ops/federation-e2e/lib/handoff.py`, `ops/federation-e2e/lib/edgekill.sh`; built, measured in run `eb5f8895caf7-20261205T021352-64914`):
the text of each stop is the report's own `handoff` row, which must hold each of `command`,
`import` and `then` as a whole line quoted as goatbuilder quotes it (`handoff.py stop-text`); each argv is run as the operator types it,
with `--yes` after `goatbuilder`, since the harness has no terminal to confirm on (GB-008;
`handoff.py run-line`); the
journal is each controller's `federate status -o json`, in which phases 1 to 14 must have passed at
their latest line and phases 1, 2, 3, 11, 12, 13 and 14 must each list an imported edge result with
its sha256, the file still as imported (`handoff.py journal`); phase 14 with its evidence is the same
status with phase 14 passed, no hand-off waiting, and an acceptance with verdict PASS, no check
failed, blocked or skipped, on the agreement in the working folder (`handoff.py at14`); and on the
first side the edge half of phase 11 is started in a process group of its own, killed by that
group's id once its play runs, checked to have printed no way back, and run again with the same
command on the same machine, which must finish (`edgekill.sh`, `td_kill_resume`). Phases 5 and
10 stop for a person and hand nothing off: each side is followed to the phase-5 stop, the
packages are exchanged by hand as for the one-driver scenarios, each side runs phase 5 again over
what the exchange placed (goatbuilder records the step done by hand at `--from 6` only while phase 5
reads what it read when it stopped), each side is followed from 6 to
the phase-10 stop, both cores are reviewed and admitted, each side is followed from 11 to 13, and then, with
the round-trip responder started on each core and the three probes on each edge as the one-driver
scenarios start them, each side's phase 14 is followed with the environment those scenarios give
acceptance (`accept_as`), less our edge's log, which is the edge driver's trace, plus the
partner's agreed probe session id (`FED_PROBE_THEIRS_ZID`), since that trace keeps only the lines
carrying an id the controller named. The agreed probe holds the edge's outward leaf, which the
edge made and keeps, so its leaf, key and partner CA are read on the edge. `accept_as` reads both
sides from the lab's own host; with two drivers the controller reads the partner's surfaces
itself, so for phase 14 only it joins the partner's network at the partner's drill reach address
(`drill_reach_ip`, which the partner edge's host firewall admits to its probe ports) and its ssh
key is let in on the partner's core for the SPIRE checks, both taken back after phase 14. The
edge driver's run is given a known_hosts holding the edge host's own key, read on the edge host
(`FED_SSH_KNOWN_HOSTS`). The verdict is the controller's run after the import (built);
`TD_PHASE_14_ONLY=1` runs these steps alone on a lab `env up` kept at phase 13; each
stop is read from the same status, with that phase stopped, every phase before it passed (phase
5 still reads stopped at the phase-10 stop) and no hand-off waiting (`handoff.py stopped`). The
edge driver runs the edge's plays over SSH from its own address, so the scenario adds that
address to the edge's declared management sources (`goat_host_firewall_management_sources`)
through the trunk before phase 1. The harness checks these readers without Docker (`ops/federation-e2e/tests/test_harness.py`).
