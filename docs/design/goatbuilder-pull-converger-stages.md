# The pull converger, in stages

| Field | Value |
|---|---|
| Status | Stage 1 **built** (`crates/goatbuilder/src/pull.rs`), tested offline; stages 2 to 4 **designed**. `converger: pull-agent` is still refused on real hosts with GB-307 |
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

## Stage 2: the agent, on one machine (designed)

A timer on the machine fetches the intent and signature, runs the acceptance rule with the
serial it last applied, runs the member group's existing play against itself
(`ansible-playbook` with a local connection; ADR 1109 D3: Ansible stays the one engine), and
writes its status line. The rule moves with it into the agent's own binary, outside
`goatbuilder` (ADR 1198), shared with `goatbuilder` as a library. The agent's refusals and
failures get catalog codes. `observe`'s deadline is derived from the agent's poll interval
and jitter (goatbuilder.md, "The converger interface").

Stage 2 also decides where a class is mapped to its member group. D6 adds a per-class entry
(class, release digest) to IntentV1; until the maintainer decides it, a machine reads its
member group's cells, which IntentV1 already carries. Adding the entry changes the IntentV1
schema, both renderers held to byte parity (`goatbuilder pins` and `ops/pins/generate-pins.py`,
`ops/goatbuilder/parity-pins.sh`) and every signed intent of a goatnet that pulls.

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
