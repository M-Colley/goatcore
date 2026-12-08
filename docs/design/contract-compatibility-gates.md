# Contract compatibility gates

**Status:** designed, not built. Five gates, one pull request each, for goatcore 1.2. The decision is [ADR 1315](../adr/1315-every-contract-is-checked-against-the-last-release-and-a-break-ships-only-as-a-new-major-version.md).

A contract here is a format that one released binary writes and another, released separately, reads. CI compares each contract with its version in the last release and fails a pull request whose change would stop a reader at HEAD from reading what the release wrote. For the formats exchanged between machines that upgrade separately (the enrollment bundle, the event protobufs and the signal RPCs), it also fails one that would stop the released reader from reading what HEAD writes. The rules are [ADR 0506](../adr/0506-fabric-schema-evolution.md)'s: a new reader reads old data, an old reader ignores new fields, new fields are optional, a field is deprecated before it is removed, and a type never changes in place.

goatbuilder's own configuration, commands, output documents and error codes are already held to its last release by [ops/goatbuilder/compat](../../ops/goatbuilder/compat/README.md). These gates cover the contracts that had no such check.

## 1. Gates, order and state

| # | Gate | Contracts | Checked against | State |
|---|---|---|---|---|
| 1 | This document and ADR 1315 | all below | — | written |
| 2 | JSON Schema | IntentV1; goatbuilder configuration, platform families, target types | `goatbuilder/v<x.y.z>` | designed |
| 3 | Pin table | `ops/pins/fleet-pins.yaml`, `ops/pins/parity-capabilities.yaml` | `goatbuilder/v<x.y.z>` | designed |
| 4 | Enrollment bundle | `EnrollmentBundle` in `ops/enrollment/bundle/bundle.go` | `goatcore/v<x.y.z>` | designed |
| 5 | Event protobufs | `EnvHealthV1`, `FabricHealthV1`, `OperatorActionV1`, `CryptoPostureV1` | `goat-cli-v<x.y.z>` | designed |
| 6 | Signal RPC protobufs | `signal-server/proto/federation.proto`, `signalexchange.proto` | `goatcore/v<x.y.z>` | designed |

A row's state changes only in the pull request that makes its gate run in CI.

## 2. The last release

The last release of a contract is the newest tag of the binary that reads it, reachable from HEAD, with no pre-release suffix (a `-rc.N` tag is not a release). The gate reads the contract at that tag with `git show`. It keeps no copy in the tree and uses no network, the way `ops/ci/check-error-codes-kept.py` reads the error catalog. Each job that runs a gate checks out with `fetch-depth: 0` so the tags are present.

A contract that did not exist at the last release is new: the gate records that and passes.

## 3. The gates

### 3.1 JSON Schema (gate 2)

Each schema passes two checks, and a change must pass both.

**Rule check.** The script compares the schema at the release with the schema at HEAD, after resolving every `$ref`, and refuses:

- a property added to `required`;
- an enum value removed;
- a `type` changed, a widening included ([ADR 0506](../adr/0506-fabric-schema-evolution.md): a type never changes in place, since a reader decodes the old type);
- `additionalProperties` closed, or a property removed where `additionalProperties` is `false`;
- a `const` or `pattern` changed, or a bound (`minimum`, `maximum`, `minLength`, `maxLength`, `minItems`, `maxItems`) tightened;
- a branch removed from `anyOf` or `oneOf`, or a branch added to `oneOf` (a document could then match two branches) or to `allOf`;
- any change to an `if` or a `not`.

Branches of `anyOf`, `oneOf` and `allOf` are compared in order, and `then`, `else` and `propertyNames` are compared like any other subschema, with the same rules. Adding a branch to `anyOf` is allowed.

**Replay.** Every committed document of the contract present at the release is validated against the HEAD schema. The documents present at HEAD are not validated against the release schema: every object with named properties in these four schemas sets `additionalProperties: false`, goatbuilder compiles three of them into its binary, and goatbuilder promises a newer build reads an older file, not the reverse ([goatbuilder-v1-gate.md](goatbuilder-v1-gate.md), "What 1.0 promises"). The documents are the fixtures that already exist for these readers, mapped to a schema by path: `ops/consistency/testdata/generations/*.intent.json` (IntentV1); every `goatbuilder.yaml` under `ops/goatbuilder/compat/documents/fixtures/` and `ops/goatbuilder/fixtures/`, and the files `crates/goatbuilder/tests/compat/configs/manifest.yaml` marks `expect: valid` (the goatbuilder configuration); `ops/goatbuilder/families/*.yaml` (platform families); `ops/goatbuilder/targets/*.yaml` (target types). A document the manifest marks `refused` or `error` is not replayed.

The rule check catches a break that no fixture exercises. The replay catches what the rule check cannot follow through `$ref`, `oneOf` and `if`/`then`/`else`.

The script is `ops/ci/check-schema-compat.py`, in Python like the other gates. CI runs it from `.github/workflows/goatbuilder-pr.yml` when a schema, a fixture or a reader changes.

### 3.2 Pin table (gate 3)

The pin table has no schema file. Its rules are code in `crates/goatbuilder/src/pins.rs`, so the gate runs the reader itself: the HEAD goatbuilder validates the pin files from the release, written by `git show` into a scratch tree beside the HEAD tree's other inputs.

The fixture pin tables under `ops/goatbuilder/fixtures/*/ops/pins/` run the same way. The gate builds goatbuilder, so CI runs it on the cargo runners of `goatbuilder-pr.yml`.

### 3.3 Enrollment bundle (gate 4)

The bundle is CBOR encoded from a Go struct, and its decoder ignores fields it does not know. A Go test in `ops/enrollment/bundle` holds both directions:

- **New reads old.** `testdata/compat/` holds one bundle encoded by each release's `Marshal`, with every field set, written by a small program run at the release tag. The test decodes each with HEAD's `Unmarshal` and compares every field with the values it was written from.
- **Old reads new.** The test encodes a bundle at HEAD and decodes it with the release's struct, read at the tag. Every field the release knows must come back unchanged.

A change to `Version` is the major-version path in section 4. The test then checks that HEAD still decodes the previous version for as long as `ops/contracts/deprecations.yaml` keeps it.

### 3.4 Event protobufs (gate 5)

`goat health`, `goat top`, the consistency console and panoscope decode health and audit messages with hand-written prost structs, without protoc: `crates/goat-cli/src/health_wire.rs`, `crates/goat-cli/src/cmd/audit.rs`, `ops/consistency/rust/goat-consistency-wire/src/lib.rs` and `crates/panoscope-core/src/presence.rs`. Three of them name canonical `.proto` files that are not in goatcore (`crates/panoscope-core/src/presence.rs` names the message only). Gate 5 adds those four files to goatcore, under `proto/events/`, each checked against the structs that decode it before it is committed.

Two checks then run:

- `buf breaking`, category `WIRE_JSON`, against the files at the last `goat-cli-v<x.y.z>` tag. `WIRE_JSON` refuses a changed field number, a changed type and a removed field that is not `reserved`. It does not refuse a renamed message, because no generated code depends on names.
- A Rust test reads each `.proto` file and refuses a struct whose field tags, types or `oneof` arms differ from it. A struct may declare only the arms its crate decodes; `goat-consistency-wire` declares only its own.

### 3.5 Signal RPC protobufs (gate 6)

A `buf.yaml` at the repository root lists `signal-server/proto` as a module. The gate runs `buf lint` and `buf breaking`, category `FILE` (the signal server's Go code is generated from these files), against `goatcore/v<x.y.z>`. The gate only reads the protos. A lint rule the existing files break is listed as an exception in `buf.yaml`.

buf is pinned by version and checksum in the workflow, like every other tool CI downloads.

## 4. A deliberate break

A change a gate refuses lands as a new major version beside the old contract: `intent-v2.schema.json` beside `intent-v1.schema.json`, `EnvHealthV2` beside `EnvHealthV1`, bundle `Version = 2` with the version 1 decoder kept. The gate checks the old contract against the release until the old contract is removed.

A field or a whole contract is removed only after it is deprecated. `ops/contracts/deprecations.yaml` records each deprecation: the contract, the field (or none, for the whole contract) and the release that deprecated it. A gate allows the removal once the reading binary's deprecation period has passed: for the contracts goatbuilder reads, two minor releases and at least 90 days, with removal only in a major release ([ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md)); for the others, two minor releases (ADR 0506).

## 5. Where the gates run

Each gate is a script under `ops/ci/` that runs locally with the same result. CI runs it on every pull request that changes the contract, one of its fixtures or one of its readers, as a required status. A tag push runs all five before the release is published.
