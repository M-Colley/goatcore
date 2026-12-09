# ADR 1315 — Every contract is checked against the last release in CI, and a break ships only as a new major version

| Field | Value |
|---|---|
| Status | Proposed — built: the five gates in [contract-compatibility-gates.md](../design/contract-compatibility-gates.md) run on every pull request and merge group, and their result `contract-gates-result` is a required check on main |
| Date | 2026-12-08 |
| Deciders | maintainer |
| Repo scope | goat core |
| Amends | [ADR 0506](0506-fabric-schema-evolution.md) (its rules were enforced by pull request review; CI enforces them now, for every contract named here, not only fabric data; its rule that an old reader ignores new fields applies to the formats exchanged between machines, not to files read from the repository) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 0507](0507-event-telemetry-schema.md) (event schemas), [ADR 0308](0308-offline-enrollment-cbor-bundles.md) (the enrollment bundle), [ADR 1110](1110-typed-consistency-foundation-and-console.md) (IntentV1), [ADR 1036](1036-environment-health-surface.md) (EnvHealthV1), [ADR 0703](0703-pinned-digests-and-pin-regression-ci.md) (pins), [ADR 1228](1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) (goatbuilder's deprecation period) |

## TL;DR (for a layperson)

Several goat formats are read by software that is released separately from the software that writes them: an operator's goatbuilder reads intents and pin tables from the repo, a device decodes an enrollment bundle made by an older or newer tool, and `goat health` decodes health messages from publishers on other machines. If one of these formats changes in a way a reader cannot handle, the reader fails in the field: a new goatbuilder refuses a file the last release accepted, or a device running the last release cannot read a new bundle. From now on, CI compares each format with the version in the last release and fails the pull request when the change would break a reader. A deliberate break is still possible, as a new major version of the format that sits beside the old one until the old one's readers are gone.

## Context

[ADR 0506](0506-fabric-schema-evolution.md) sets the compatibility rules: a new version reads old data and an old reader ignores new fields; new fields are optional; a field is deprecated before it is removed; a type never changes in place. It leaves enforcement to pull request review, and it covers fabric data only.

goatbuilder already holds four of its own surfaces to its last release in CI (configuration, commands and flags, output documents and error codes; [ops/goatbuilder/compat/README.md](../../ops/goatbuilder/compat/README.md)). The other contracts have no such check:

| Contract | Written by | Read by | Defined in |
|---|---|---|---|
| IntentV1 | goatbuilder | goatbuilder, the consistency console | `ops/consistency/schema/intent-v1.schema.json` |
| goatbuilder configuration, platform families, target types | operators and the repo | goatbuilder | `ops/goatbuilder/schema/*-v1.schema.json` |
| The pin table | the repo | goatbuilder | rules in `crates/goatbuilder/src/pins.rs`; no schema file |
| The enrollment bundle | `ops/enrollment/cmd/bundle-create` | the device's enrollment | the Go type in `ops/enrollment/bundle/bundle.go`, CBOR, `Version = 1` |
| Health and audit events | publishers on each host | `goat health`, `goat top`, the consistency console, panoscope | hand-written prost structs in `crates/goat-cli/src/health_wire.rs`, `crates/goat-cli/src/cmd/audit.rs`, `ops/consistency/rust/goat-consistency-wire` and `crates/panoscope-core`; the `.proto` files they name are not in goatcore |
| Signal RPCs | the signal server | clients and peer signal servers | `signal-server/proto/*.proto` |

## Decision

1. **CI checks every contract in the table against the last release.** The last release of a contract is the newest release tag, reachable from HEAD and without a pre-release suffix, of the binary that reads it: `goatbuilder/v<x.y.z>` for IntentV1, the goatbuilder schemas and the pin table; `goat-cli-v<x.y.z>` for the event protobufs; `goatcore/v<x.y.z>` for the enrollment bundle and the signal RPCs. The check reads the release's version with `git show` at that tag. It keeps no copy and uses no network.

2. **A reader at HEAD accepts everything the last release wrote, and a reader from the last release accepts what HEAD writes in the formats exchanged between machines.** Every contract is checked in the first direction. The enrollment bundle, the event protobufs and the signal RPCs are also checked in the second: a reader from the release must accept what HEAD writes, ignoring fields it does not know, because the machines at the two ends upgrade separately. The schema files and the pin table are read from the repository by the goatbuilder that operates it, so they are checked in the first direction only, as goatbuilder's own promise is ([goatbuilder-v1-gate.md](../design/goatbuilder-v1-gate.md), "What 1.0 promises"). Each kind of contract has its own check:
   - **Protobuf:** `buf breaking`, category `WIRE_JSON` for event messages decoded by hand-written structs and `FILE` for generated code. A test also holds each hand-written struct to its `.proto` file, field by field.
   - **JSON Schema:** a rule check that follows `$ref` (no new required property, no removed enum value, no changed type, no closed `additionalProperties`). A replay also validates every committed document that the released schema accepted against the head's schema.
   - **The pin table:** the head's goatbuilder validates the release's pin files.
   - **The enrollment bundle:** a bundle encoded by the release's code is decoded by the head's code with every field intact, and a bundle from the head is decoded by the release's code.

3. **A break ships only as a new major version.** A change the check refuses lands as a new contract beside the old one: `intent-v2.schema.json`, `EnvHealthV2`, bundle `Version = 2`. The old contract stays checked until it is removed. A field or contract is removed only after `ops/contracts/deprecations.yaml` records the release that deprecated it and the reading binary's deprecation period has passed: [ADR 1228](1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md)'s for the contracts goatbuilder reads (two minor releases and at least 90 days, removal only in a major release), ADR 0506's for the others (two minor releases).

4. **The canonical `.proto` file of every event message goatcore reads is kept in goatcore**, beside the structs that decode it, and buf reads it.

5. **The check is a required status on every pull request that changes a contract or one of its readers.**

## Alternatives considered

- **Pull request review only (ADR 0506 as written).** Review does not see a change to a schema reached through `$ref`, or a struct tag that drifts from a `.proto` file in another repository. Rejected.
- **A schema compare alone.** The goatbuilder and intent schemas use `$ref`, `oneOf`, `if`/`then`/`else` and `propertyNames`, which no structural compare covers completely. The replay of real documents covers the gap. Kept, with the replay.
- **A replay alone.** It misses a break that no committed document exercises, such as a removed enum value no fixture uses. Kept, with the compare.
- **A schema registry service.** ADR 0506 rejected one; nothing has changed.

## Consequences

**Positive.** A break is refused on the pull request that makes it. The canonical event schemas are back in the repository that reads them.

**Negative.** CI checkouts that run the check fetch the release tags (`fetch-depth: 0`). A hand-written struct and its `.proto` file change together.

## Assessor view (SCA-R)

CM-3 (configuration change control: a contract change is checked before merge), CM-4 (impact analysis: the check names the reader a change would break), SA-10 (developer configuration management), SI-10 (input validation: readers keep accepting what writers produce).

## Trigger conditions for revisit

- A contract gains a second supported release line, so that "the last release" names more than one tag.
- A reader of one of these contracts moves out of goatcore.
