# The pull converger, in stages

| Field | Value |
|---|---|
| Status | Stage 1 **built** (`crates/goatbuilder/src/pull.rs`) and stage 2 **built** (`crates/goat-pull`, `crates/goat-pull-agent`), both tested offline; stages 3 and 4 **designed**. `converger: pull-agent` is still refused on real hosts with GB-307 |
| Decisions this builds on | [ADR 1109](../adr/1109-fleet-management-dimension-and-pull-convergence.md) D6 and D7 (Accepted 2026-11-24). [ADR 1198](../adr/1198-goatbuilder-config-driven-deploy-release-cli.md) (Accepted) item 5 and its rejected alternative "Build the pull agent and registry chain into `goatbuilder`" |
| Design | [goatbuilder-pull-converger-options.md](goatbuilder-pull-converger-options.md) (option A, decided 15 Nov); [goatbuilder.md](goatbuilder.md), "The converger interface"; the gate's "Fast follow after 1.0" ([goatbuilder-v1-gate.md](goatbuilder-v1-gate.md)) |

A pull converger has two halves. On each machine, an agent fetches its goatnet's signed
intent on a timer, checks it and applies its part. In `goatbuilder`, the converger checks
what is published and reads back what each machine reports. The halves meet at two
documents: the signed intent the machine fetches, and the status line the machine writes.
Stage 1 fixes those two documents and builds `goatbuilder`'s half over them. Later stages add
the agent, the distribution and the selection.

## What the stages build on

ADR 1109 D6 makes the signed document a machine fetches its goatnet's IntentV1
(`ops/consistency/intent/<goatnet>/intent.json`, rendered by `goatbuilder pins`), with no
second signed index. D7 makes its signer the goatnet's offline CA through the existing
`ops/enrollment/cmd/intent-sign`, which writes the detached signature `intent.json.sig`
(base64 of a DER signature over SHA-256 of the file's bytes). The acceptance rule follows
D6 and D7; a later change to the document or its signer changes the rule, and the converger
interface stays the same.

IntentV1 already carries what a machine needs to know what to run: a `serial` that only
increases, and for each component the value each member group (an Ansible group of the
goatnet) resolves to. A machine knows its member group from its own inventory.

## Stage 1: the shared contract and goatbuilder's half (built)

Stage 1 is offline. It reaches no host, adds no command or flag, and changes no committed
intent.

### The acceptance rule

`pull::accept(raw, sig_b64, spki_pem, goatnet, last, member)` is what a machine does with a fetched
intent. It checks, in this order, and stops at the first that fails:

| Step | Check | Refusal |
|---|---|---|
| 1 | The signature verifies over the raw bytes against the CA public key the machine holds, before the document is parsed (D7). openssl not runnable counts as not verified | `Unverified` |
| 2 | The document parses, `format` is `goat-intent-v1`, and it has `goatnet` and `serial` | `Malformed` |
| 3 | `goatnet` is the machine's own goatnet | `OtherGoatnet` |
| 4 | `members` lists the machine's member group | `NotAMember` |
| 5 | `serial` is not lower than `last`, the serial the machine last applied (D6: a revert is a new, higher serial) | `Older` |

When every step passes, the result is `Apply` with the member group's refs: each component
whose cell for that member is `resolved`, with its `value`. A component `absent` for the
member is not run. A serial equal to `last` gives `AlreadyApplied`, so a machine that fetches
the same intent twice does nothing the second time (C5).

The signature check is `pins::openssl_verify`, the same `openssl dgst -sha256 -verify` that
`pins --check` runs, now shared by both callers.

### The status line

After each attempt a machine appends one JSON line to its status file; the newest line is
last.

| Field | Meaning |
|---|---|
| `format` | `goat-pull-status-v1` |
| `ts` | ISO 8601 UTC |
| `goatnet`, `member` | Whose intent, and the machine's member group |
| `serial`, `content_hash` | The intent this attempt read |
| `action` | `applied`; `refused` (the acceptance rule said no); `failed` (accepted, and the play did not finish) |
| `components` | Component to ref, what the machine runs after an `applied` line |
| `detail` | The refusal or failure, in words |

A `refused` or `failed` line leaves the last `applied` line in force: the machine keeps
running what it last applied. A file with a line that does not parse, or of another format,
is unreadable, and its machine is unknown (C7).

### `converger::Pull`

`pull::Pull` implements the `Converger` trait over a directory, so the verbs' default steps
(`deploy`, `deploy --dry-run`, `status`, `verify`) run through it unchanged. The trait gains
one method with a default, `machines_for(env, component)`: the machines a declaration of
that component must reach, every machine of the environment for the other convergers.
`deploy --dry-run` and `status` (when the declarations give no scope) take their machines from it.

```text
pull.yaml                        environments: <env>: {goatnet, ca_key, machines: {<machine>: {member}}}
index/<env>/intent.json(.sig)    the published intent, as the machines fetch it
status/<env>/<machine>.jsonl     each machine's status lines
```

| Call | What `Pull` does |
|---|---|
| `machines` | The machines `pull.yaml` lists for the environment |
| `machines_for` | The machines of the member groups the published intent runs the component on; `deploy --dry-run` and `status` count and grade these. Every machine when the intent cannot be read or verified (`publish` reports it with GB-383) |
| `publish` | Writes nothing. Runs the acceptance rule on the published intent for every member group of the environment, as its machines would, and refuses (GB-383) an intent they would refuse. Refuses (GB-046) a component no member group runs, or a member group that runs another ref than the declared one. Refuses (GB-383) a serial lower than one it published before. Returns the intent's serial |
| `observe_on` | One read of the newest line of each machine whose member group runs the component in the published intent; a machine of another group is not observed; no play runs. Converged: `applied`, naming the declared ref, at the published serial or later. Pending: no line yet, an older serial, another ref, or a `refused` or `failed` line. Unknown: the file cannot be read |
| `read_record` | The newest `applied` line that names the component, as a `Record` |

`converger::select` does not choose `Pull`, and `refuse_pull_agent` still refuses
`converger: pull-agent` on real hosts with GB-307.

### Tests

All in `crates/goatbuilder/src/pull.rs`, run by `cargo test -p goatbuilder`. Each makes a CA
key pair with openssl and signs a canonical IntentV1 as `intent-sign` does.

| Test | Shows |
|---|---|
| `a_signed_intent_is_applied_with_the_member_s_refs_alone` | A verified intent gives the member group's refs; an absent cell is not run |
| `the_signature_is_checked_before_the_document_is_read` | One changed byte, a body that is not JSON, another key's signature, a signature that is not base64 and a key that is not a public key are all `Unverified`; a signed non-intent is `Malformed` |
| `a_lower_serial_is_refused_and_the_same_serial_is_already_applied` | Step 5 and `AlreadyApplied` |
| `an_intent_for_another_goatnet_is_refused` | Step 3: a valid signature from a CA key the machine holds, naming another goatnet |
| `a_member_group_the_intent_does_not_list_is_refused` | Step 4 |
| `a_status_line_round_trips_and_a_foreign_line_is_unreadable` | The status line's format |
| `publish_returns_the_signed_serial_and_refuses_what_the_intent_does_not_declare` | GB-046 for another ref or an unrun component; GB-383 for an intent its machines would refuse |
| `publish_refuses_a_serial_lower_than_one_it_published` | `publish` never goes back a serial |
| `observe_reads_each_machine_s_status_line` | Converged, pending (older serial, no line, a refusal) and unknown; a machine whose group does not run the component is not observed, before or after `publish`; the record stays the last applied line |
| `deploy_status_and_verify_run_through_the_pull_converger` | The verbs' default steps through `Target::Converger` with `Pull`: the dry-run plan naming core1 and core2 only, deploy's rows, exit 3 while a machine is pending, `status` and `verify` grading core1 and core2 with no scope given, and a second deploy reaching exit 0 with no row for a machine whose group does not run the component |

## Stage 2: the agent, on one machine (built)

Built and tested offline: the `goat-pull` crate with the `Verify` argument; `goat-pull-agent tick`
with its configuration, back-off, bounded status file and codes GB-661 to GB-668;
`Converger::check_publish`; and `Pull` waiting for the agents.

Stage 2 is the program that runs on a machine: on each tick of a timer it reads its goatnet's
signed intent, applies the acceptance rule from stage 1, runs the existing Ansible deploy play
against itself for whatever changed, and appends a status line that `converger::Pull` reads.
Like stage 1, it is built and tested offline: the agent runs in its tests against fixture
directories and a stand-in `ansible-playbook`, on no machine. Installing it on a machine, fetching
from a registry and choosing `Pull` for a verb are stages 3 and 4.

### What moves out of `goatbuilder`

The acceptance rule and the status line move into a library crate, `crates/goat-pull`, that
both the agent and `goatbuilder` depend on. ADR 1198 rejects building the agent into
`goatbuilder` ("the chain and the agent are the pull converger's own parts"), and the machine
and `goatbuilder` must apply the same rule, so the rule lives in neither binary.

| Item | Today (stage 1) | Stage 2 |
|---|---|---|
| `accept`, `Refusal`, `Verdict`, `Accepted` | `crates/goatbuilder/src/pull.rs` | `goat_pull::accept` and its types; the signature check is an argument (below) |
| `StatusLine`, `read_status`, `STATUS_FORMAT` | `crates/goatbuilder/src/pull.rs` | `goat_pull::StatusLine`, `goat_pull::read_status`, `goat_pull::STATUS_FORMAT` |
| `converger::Pull` | `crates/goatbuilder/src/pull.rs` | stays in `goatbuilder`, calling `goat_pull` |

`goat_pull::accept` takes the signature check as an argument, `Verify`: given the raw bytes,
the decoded signature and the CA key, it answers `Verified`, `Failed` or `Unavailable`. A check
that is `Unavailable` is refused as `Unverified`, never applied. `goatbuilder` passes
`pull::openssl_verifier`, the `openssl dgst -verify` call `pins --check` makes, so the agent links
no `goatbuilder` code. Until the agent carries its own check, its binary passes one that answers
`Unavailable`, so it refuses every intent; its tests pass a fixture check.

The status-line test moves to `goat-pull`, with new tests of the `Verify` argument. The
acceptance tests that sign with openssl stay in `goatbuilder`, run through `openssl_verifier`,
and pass unchanged, as do the `Pull` tests.

### The agent: `goat-pull-agent`

A new crate, `crates/goat-pull-agent`, with one command a timer runs. The tick is also its
library, `goat_pull_agent::agent::tick`, so `goatbuilder`'s tests run it against the
directories `Pull` reads:

```text
goat-pull-agent tick --config /etc/goat/pull-agent.yaml
```

One tick does the following, in order, and holds an exclusive lock on its state directory for
the whole tick, so a second tick started while one runs exits 0 at once without reading anything.
A tick exits 0 unless a play failed or the configuration, state directory or source could not
be read; then it exits 1, and systemd records the unit as failed.

1. Read `last`, the serial of the newest `applied` line in its own status file (none on a new
   machine).
2. Read `intent.json` and `intent.json.sig` from `source` (stage 2: a directory; stage 3: the
   nearest registry that answers).
3. `goat_pull::accept(raw, sig, ca_key, goatnet, last, member)`.
4. On a refusal: append a `refused` line whose `detail` is the refusal, run nothing, and exit 0.
   The machine keeps running what it last applied. When the newest line is already `refused`
   with the same serial, code and detail, the tick appends nothing, so an intent refused on every tick
   writes one line and not one per interval.
5. On `AlreadyApplied`: write nothing and exit 0 (C5: fetching the same intent twice does
   nothing the second time).
6. On `Apply`: for each component in the member group's refs, in name order, run the
   component's deploy play against this machine with the ref as the play's variable (below).
   When every play finishes, append an `applied` line with the serial, the content hash and the
   refs. When a play fails, append a `failed` line naming the component and the play's exit
   status, and stop. The next tick runs the whole intent again; the plays are idempotent (C5).

The agent reconciles nothing itself (ADR 1109 D3: Ansible stays the one engine); it chooses
when to run the play and records what happened.

### The agent's configuration

`/etc/goat/pull-agent.yaml`, one file per machine. In stage 2 its tests write it; in stage 4
the role that installs the agent renders it from the inventory.

| Field | Meaning |
|---|---|
| `goatnet` | The machine's own goatnet; an intent naming another is refused (`OtherGoatnet`) |
| `member` | The machine's member group, the Ansible group of the goatnet it is in |
| `machine` | Its inventory name, the play's `--limit` |
| `ca_key` | Path of the goatnet CA's public key (D7) |
| `source` | Where the intent is read from |
| `state_dir` | The lock and `status.jsonl`, the status file `Pull` reads (stage 3 carries it back) |
| `ansible` | `dir` (the `ops/ansible` tree on the machine), `inventory` (the machine's own) |
| `plays` | Component to deploy play, written from `fleet-pins.yaml` by the rule `push.rs` uses (`deploy_playbook:`, else `<ledger>-deploy.yml`, else `<component>-deploy.yml`), so push and pull run the same play for a component |
| `interval`, `jitter` | The timer's period and its random delay (systemd `OnUnitActiveSec`, `RandomizedDelaySec`); default 300 s and 60 s |

### Running a play on the machine

For a component `c` whose cell gives ref `r` and variable `v` (IntentV1 carries `var` per
component, for example `portal_image`):

```text
ansible-playbook -i <inventory> --limit <machine> --connection local <plays[c]> -e '{"<v>": "<r>"}'
```

The `-e` value is JSON, so ansible-playbook reads `r` as one value whatever it holds; in
`<v>=<r>` form it would split on whitespace and read further variables. A `v` that is not an
identifier (letters, digits and `_`, not starting with a digit) fails the play before it runs.
The play runs from `ansible.dir`, with the exit status and the last lines of output kept for the
status line's `detail`. How the `ops/ansible` tree and the images reach the machine is stage 3;
which secrets the play can resolve on the machine is stage 4.

### Backing off after failures

After a `failed` tick the agent waits longer before the next attempt, so a play that cannot
succeed does not run every interval across a fleet (ADR 1109 D2, load must decay under failure;
ADR 1081). The state directory keeps the count of consecutive failed ticks; a tick returns
without reading the intent until `interval × 2^failures`, capped at 8 × `interval`, has passed
since the last failure. An `applied` line resets the count. A refusal does not count as a
failure: the agent ran nothing.

### Keeping the status file bounded

A `refused` line is written once per serial, code and detail (step 4), and back-off spaces `failed`
lines at least 8 × `interval` apart once failures repeat. To keep `status.jsonl` bounded over
months, a tick that finds it over 1 MiB rewrites it before appending, under the state directory
lock. The rewrite keeps the newest `applied` line and the newest 1000 lines, writes them to a new
file in the state directory and renames it over the old one. `Pull` reads the newest `applied`
line and the newest line, and the rewrite keeps both.

### Codes

Every refusal and failure the agent writes carries a code from the shared catalog
(`ops/errors/catalog.d/`, ADR 1281), as `goatbuilder`'s do, so `goat explain` reads an agent's
status line the same way. One code per `Refusal` variant, one for a failed play, one for an
unreadable configuration or state directory, and one for a source that cannot be read.

### `Pull` waits for the agents

Today `Pull::observe_on` reads every status file once. Stage 2 makes it read again until every
machine it observes is converged or a deadline passes, as goatbuilder.md's converger interface
describes. The deadline is `interval + jitter + apply`, read per environment from `pull.yaml`
(`poll: {interval, jitter, apply}` in seconds, where `apply` is the time one tick's plays may
take). It reads every 5 s, and the deadline counts those pauses; a machine still pending at the
deadline is pending in the report, and `deploy` exits 3. With no `poll` entry the deadline is
zero and `observe_on` reads once, as in stage 1.

### The dry run refuses what `publish` refuses

In stage 1, `plan_with` shows a component that no member group runs in the published intent as a
row with 0 machines, and the deploy then stops at `Pull::publish` with GB-046. Stage 2 makes the
dry run give the same answer. The `Converger` trait gains `check_publish(env, component,
reference)`, which runs `publish`'s checks without recording anything. Its default accepts, so the
push convergers' plans do not change. `Pull` implements it with the checks `publish` already
makes, and `publish` calls it first:

- GB-046 when a member group's ref differs from the declared one
- GB-046 when no member group runs the component
- GB-383 when the published intent cannot be read, would be refused, or has a serial lower than
  one published before

`plan_with` shows a refusal as a failing row with the same code and message, so `deploy --dry-run`
exits as `deploy` would.

The acceptance rule's goatnet check, the other stage 1 review item, is built in stage 1
(`OtherGoatnet`, step 3). Stage 2's agent takes `goatnet` from its configuration, and
`each_refusal_writes_refused_and_runs_no_play` covers it.

### Where a class meets its member group

The agent reads its member group's cells, which IntentV1 already carries, and its configuration
names the member group. ADR 1109 D6's per-class release entry (class, release digest) is not
read in stage 2: adding it changes the IntentV1 schema, both renderers held to byte parity
(`goatbuilder pins` and `ops/pins/generate-pins.py`, `ops/goatbuilder/parity-pins.sh`) and every
signed intent of a goatnet that pulls, and it is its own change.

### Tests

| Test | Shows |
|---|---|
| `goat-pull`: `an_unavailable_check_refuses_and_never_applies` | An `Unavailable` check refuses as `Unverified`; the same intent with a verified check is applied |
| `goat-pull`: `a_failed_check_refuses_before_the_document_is_read`, `the_verifier_gets_the_raw_bytes_the_decoded_signature_and_the_key` | Step 1 runs the caller's check before the document is parsed |
| `goat-pull`: the status-line test, moved; `goatbuilder`: the openssl acceptance tests | The rule and the line format are unchanged by the move |
| `a_new_serial_runs_each_component_s_play_and_writes_applied` | One play per component, in name order, with `--connection local`, `--limit`, and `-e '{"<var>": "<ref>"}'`; then one `applied` line |
| `the_play_variable_is_passed_as_one_json_value` | A ref holding whitespace, `=` and quotes reaches the play as one value; a `var` that is not an identifier is refused |
| `the_same_serial_again_runs_nothing_and_writes_nothing` | C5 |
| `each_refusal_writes_refused_and_runs_no_play` | `Unverified`, `Malformed`, `OtherGoatnet`, `NotAMember`, `Older`, each with its code; the newest `applied` line stays the record |
| `the_same_refusal_on_every_tick_writes_one_line` | A second tick refused with the same serial, code and detail appends nothing; another code appends a line |
| `a_status_file_over_its_cap_keeps_the_newest_applied_line` | Over 1 MiB, the rewrite keeps the newest `applied` line and the newest 1000 lines; `read_record` and `observe_on` read the same before and after |
| `a_failed_play_writes_failed_and_the_next_tick_runs_again` | The failed component and exit status in `detail`; the next tick reruns the whole intent |
| `failures_back_off_and_an_applied_line_resets_them` | `interval × 2^failures`, capped at 8 × `interval`, on an injected clock |
| `a_second_tick_while_one_runs_exits_without_reading` | The state directory lock |
| `an_unreadable_configuration_or_source_is_coded` | The configuration and source codes; nothing is written to the status file for an unreadable configuration |
| `goatbuilder`: `the_dry_run_refuses_what_publish_refuses` | A component no member group runs, and one whose declared ref differs from the intent's: `plan_with` gives a failing row with GB-046 and `publish` refuses with the same code and message; a push converger's plan is unchanged |
| `goatbuilder`: `deploy_converges_as_the_agent_ticks` | `Target::Converger` with `Pull` over the agent's own status files: deploy publishes, the agent ticks on core1 and core2 with `true` as the play, and `observe_on` reports them converged after one pause; with core2's tick held back, deploy waits out the deadline and exits 3 with core2 pending |

The stand-in `ansible-playbook` records its arguments and exits with a status the test sets,
as the stand-ins in `crates/goatbuilder/tests/release_deploy.rs` do.

## Stage 3: distribution (designed)

`publish` pushes the signed intent into each site's pull-through registry and the agent
fetches from the nearest registry that answers (ADR 1109 D8). The site registry is a new
always-on service and owes its ADR 0213 promotion in the change that builds it. Status lines
travel back to where `Pull` reads them.

## Stage 4: secrets, selection and measurement (designed)

The play runs on the machine, so every value it templates must be resolvable there; the push
converger resolves secrets on the operator's machine instead
(goatbuilder-pull-converger-options.md, "What the push converger assumes that pull changes").
`converger::select` chooses `Pull` from `converger:`, GB-307's refusal becomes a working
`converger: pull-agent` for the first class (ADR 1109: the observability host), the
conformance suite runs against `Pull`, and the result is measured on real machines.
