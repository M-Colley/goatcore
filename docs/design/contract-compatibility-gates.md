# Contract compatibility gates

**Status:** built. Five gates, one pull request each, for goatcore 1.2. Gates 2 (JSON Schema), 3 (pin table), 4 (enrollment bundle), 5 (event protobufs) and 6 (signal RPC protobufs) are built and measured; their result, `contract-gates-result`, is a required check on main. The decision is [ADR 1315](../adr/1315-every-contract-is-checked-against-the-last-release-and-a-break-ships-only-as-a-new-major-version.md).

A contract here is a format that one released binary writes and another, released separately, reads. CI compares each contract with its version in the last release and fails a pull request whose change would stop a reader at HEAD from reading what the release wrote. For the formats exchanged between machines that upgrade separately (the enrollment bundle, the event protobufs and the signal RPCs), it also fails one that would stop the released reader from reading what HEAD writes. The rules are [ADR 0506](../adr/0506-fabric-schema-evolution.md)'s: a new reader reads old data, an old reader ignores new fields, new fields are optional, a field is deprecated before it is removed, and a type never changes in place.

goatbuilder's own configuration, commands, output documents and error codes are already held to its last release by [ops/goatbuilder/compat](../../ops/goatbuilder/compat/README.md). These gates cover the contracts that had no such check.

## 1. Gates, order and state

| # | Gate | Contracts | Checked against | State |
|---|---|---|---|---|
| 1 | This document and ADR 1315 | all below | — | written |
| 2 | JSON Schema | IntentV1; goatbuilder configuration, platform families, target types | `goatbuilder/v<x.y.z>` | built, measured |
| 3 | Pin table | `ops/pins/fleet-pins.yaml`, `ops/pins/parity-capabilities.yaml` | `goatbuilder/v<x.y.z>` | built, measured |
| 4 | Enrollment bundle | `EnrollmentBundle` in `ops/enrollment/bundle/bundle.go` | `goatcore/v<x.y.z>` | built, measured |
| 5 | Event protobufs | `EnvHealthV1`, `FabricHealthV1`, `OperatorActionV1`, `CryptoPostureV1` | `goat-cli-v<x.y.z>` | built, measured |
| 6 | Signal RPC protobufs | `signal-server/proto/federation.proto`, `signalexchange.proto` | `goatcore/v<x.y.z>` | built, measured |

A row's state changes only in the pull request that makes its gate run in CI.

## 2. The last release

The last release of a contract is the newest tag of the binary that reads it, reachable from HEAD and not on HEAD itself, with no pre-release suffix (a `-rc.N` tag is not a release). On a tag push HEAD carries the new release's tag, so the gate compares the new release with the one before it. The gate reads the contract at that tag with `git show`. It keeps no copy in the tree and uses no network, the way `ops/ci/check-error-codes-kept.py` reads the error catalog. Each job that runs a gate checks out with `fetch-depth: 0` so the tags are present.

A contract that did not exist at the last release is new: the gate records that and passes.

## 3. The gates

### 3.1 JSON Schema (gate 2)

Built: `ops/ci/check-schema-compat.py`, run by `.github/workflows/contract-gates.yml` on every pull request that changes one of the four schemas, a replayed document or the script, on every push to main the merge queue did not build green, and on every `goatbuilder/v*` tag. Each schema passes two checks, and a change must pass both.

**Rule check.** The script compares the schema at the release with the schema at HEAD, after resolving every local `$ref`, and refuses:

- a property added to `required`;
- an enum value removed, or an enum added where there was none;
- a `type` changed, a widening included ([ADR 0506](../adr/0506-fabric-schema-evolution.md): a type never changes in place, since a reader decodes the old type);
- `additionalProperties` closed, or a property removed where `additionalProperties` is `false`;
- a `const` changed, a `pattern` added, or a bound (`minimum`, `maximum`, `minLength`, `maxLength`, `minItems`, `maxItems`, `minProperties`, `maxProperties`) tightened;
- a branch removed from `anyOf` or `oneOf`, or a branch added to `oneOf` (a document could then match two branches) or to `allOf`;
- an `anyOf` or `oneOf` added where none of its branches accepts everything the release's schema accepted, so a property that becomes "the old form or a new one" passes. For a `oneOf`, every other branch must also declare only types the release's schema did not, since a document matching two branches is refused; when that cannot be shown, the change is undecided (below);
- an `if`, a `not`, a `multipleOf`, a `dependencies` or a `contains` added, or `uniqueItems` set.

Branches of `anyOf`, `oneOf` and `allOf` are compared in order. `then`, `else`, `items`, `propertyNames` and `additionalProperties` are compared like any other subschema, with the same rules. A property new to HEAD is compared with every release `patternProperties` schema whose key matches its name, or, when none matches, with the release's `additionalProperties`. A `$ref` is followed wherever it points, the schema root included. A comparison stops where a side has followed a `$ref` back to a pair of nodes already on the current path: a recursive schema meets either itself or the same release node again, such as the `{}` that stands for an absent `additionalProperties` or `items`. Adding a branch to `anyOf` is allowed. Removing a property from a closed object is refused; for the contracts goatbuilder reads, a removal lands only in a major version (ADR 1228), as a new schema file.

**A change the rules cannot decide.** Whether a changed `pattern`, `if`, `not`, `multipleOf`, `dependencies` or `contains`, changed `patternProperties` keys, a changed tuple `items` or `additionalItems`, or a change to a keyword the rules do not judge only widens what the schema accepts cannot be decided mechanically. The script refuses such a change until `ops/contracts/widenings.yaml` records it: the contract, the JSON path, the keyword, the old value, the new value and the reason. The record matches only that exact change, so it never covers a later one, and the reviewer checks the reason. A type, a `required` list, an enum or a bound cannot be recorded this way.

**Replay.** Every committed document of the contract present at the release is validated against the HEAD schema. The documents present at HEAD are not validated against the release schema: every object with named properties in these four schemas sets `additionalProperties: false`, goatbuilder compiles three of them into its binary, and goatbuilder promises a newer build reads an older file, not the reverse ([goatbuilder-v1-gate.md](goatbuilder-v1-gate.md), "What 1.0 promises"). The documents are the fixtures that already exist for these readers, mapped to a schema by path: `ops/consistency/testdata/generations/*.intent.json` (IntentV1); every `goatbuilder.yaml` under `ops/goatbuilder/compat/documents/fixtures/` and `ops/goatbuilder/fixtures/`, and the files `crates/goatbuilder/tests/compat/configs/manifest.yaml` marks `expect: valid` (the goatbuilder configuration); `ops/goatbuilder/families/*.yaml` (platform families); `ops/goatbuilder/targets/*.yaml` (target types). A document the manifest marks `refused` or `error` is not replayed.

The rule check catches a break that no fixture exercises. The replay catches what the rule check cannot follow, such as a document matching two `oneOf` branches.

**Measured.** At HEAD against `goatbuilder/v0.18.9`, all four contracts pass, replaying 3, 181, 4 and 15 documents. Run over every pair of consecutive goatbuilder releases, the rules refuse one change: `goatbuilder/v0.11.1` turned `os.golden_image.file` in the platform family schema from a string into an object. They report the two `pattern` changes in the target type schema at `goatbuilder/v0.9.0` as undecided, which a record accepts. They pass the platform family's `models` at `goatbuilder/v0.9.0`, which became a `oneOf` of the old array form and a new map form. The self-test (`--self-test`) holds 27 rule cases and 8 repository cases.

### 3.2 Pin table (gate 3)

Built: `crates/goatbuilder/tests/pins_compat.rs`, run by the `pin-table` job of `.github/workflows/contract-gates.yml` on every pull request that changes the pin files, goatbuilder's source or the test. That job checks out with `fetch-depth: 0` and sets `PINS_COMPAT_REQUIRE_TAG=1`, so a missing release tag fails the gate there. The binary the test runs embeds files from outside goatbuilder's source: the error and phase catalogs, the deprecations file, the federation vectors and others, through `include_str!`, `include_bytes!`, rust-embed folders and `goat-errors`'s `build.rs`. So the `changes` job's path list names each of those files too. `tests/test_contract_gates_changes.py` reads every such reference in goatbuilder and its path dependencies, and fails when the list misses one. It runs in `ci.yml`. The test also runs in every job that runs goatbuilder's whole test suite (`macos` in `.github/workflows/goatbuilder-pr.yml`, `rust-test` in `.github/workflows/ci.yml`); those jobs check out shallow with no tags, and in a tree with no reachable `goatbuilder/v<x.y.z>` tag (a shallow or tagless clone, a fork, a source tarball, an assembled or patched tree, or a directory outside git) the test prints `pins_compat: skipped` and passes. `.github/workflows/tagless-clone.yml` runs goatbuilder's whole suite in a depth-1 clone with no tags, nightly on `main`, by hand, and on a pull request that changes a goatbuilder test, and checks that the skip is printed. A second test in the file, `last_release_is_none_without_tags_and_the_newest_release_below_head_with_them`, covers the tag choice on a scratch repository.

The pin table has no schema file. Its rules are code in `crates/goatbuilder/src/pins.rs`, so the gate runs the reader itself. The test builds a scratch tree from the release: its `ops/pins/fleet-pins.yaml`, `parity-capabilities.yaml` and `unmigrated-pins.txt`, read with `git show`, and its target types and platform families, since the table places components by them. The intent schema is this build's, because the intent the build renders is this build's output and a newer build is not held to an older reader of it. The public table declares no goatnet, so the test adds a synthetic one, `zagros`, and declares each row with no public image absent on it, the way `crates/goatbuilder/tests/first_bite_public_pins.rs` does. This build's `goatbuilder pins` must then render the tree; any nonzero exit fails the gate.

The pin tables under `ops/goatbuilder/fixtures/` are partial tables made for other tests: `goatbuilder` 0.18.8 refuses each of them in the 0.18.8 tree. They are not replayed.

The gate runs in its own job because it needs the release tags (`fetch-depth: 0`), which the other jobs' checkouts do not fetch.

**Measured.** On cloud-horse at commit `73044973`, the test passes against `goatbuilder/v0.18.9`. Against a throwaway local tag on `goatbuilder/v0.18.0`'s commit it passes. Against one on `goatbuilder/v0.15.0`'s commit it fails: this build refuses that table because component `audit-subscriber` declares no `cutover:`, a declaration later builds require.

### 3.3 Enrollment bundle (gate 4)

Built: `ops/enrollment/bundle/compat_test.go` and `compat_release_test.go`, run by the `enrollment-bundle` job of `.github/workflows/contract-gates.yml` on every pull request that changes the bundle package or its module.

The bundle is CBOR encoded from a Go struct. Its decoder ignores keys it does not know, and `Verify` re-encodes the decoded payload and checks the signature over those bytes. The gate holds both directions:

- **New reads old.** `ops/enrollment/bundle/testdata/compat/` holds one bundle per goatcore release, named after its tag (`goatcore-v0.7.3.cbor`). `record.sh <tag>` builds `record/main.go` in the release's own tree, read with `git archive`; the program sets every field of the release's struct and writes what the release's `Marshal` encodes. The test decodes each fixture with HEAD's `Unmarshal`, encodes it again with HEAD's `Marshal`, and requires the same bytes. Different bytes mean a bundle the release signed fails `Verify` at HEAD; the failure names each key that is gone, added or changed. A new field passes only with `omitempty`.
- **Old reads new.** The test parses the release's type declarations, read at the tag with `git show`, and HEAD's, and compares them by cbor key from `EnrollmentBundle` down. Every key the release reads must still be written by HEAD with the same wire type and the same options. A named type is compared by what it declares, so renaming a Go field or a type passes. The release's decoder drops a key it does not know, and its `Verify` re-encodes what it decoded, so a bundle HEAD signs with a key the release does not know fails `Verify` at the release. A key HEAD adds therefore passes only with `omitempty`, and a bundle verifies at the release only while that key is unset; the gate cannot see whether a writer sets it. For the same reason `omitempty` is never added to or taken from an existing key: one side leaves a zero value out and the other writes it back before checking the signature. Letting a set new key verify at an older release needs a change to `Verify` or to the signed payload (verify the signed bytes as received instead of a re-encoding), a decision tracked in [#2969](https://github.com/USAREUR-AF/goatcore/issues/2969) that is settled before the first new bundle field.

The fixture is the one copy a gate keeps in the tree: a release's encoding exists only as the output of its own code. The test fails when the last release has no fixture, naming the `record.sh` command, and when the fixture leaves out a key the release declares. A test that HEAD reads past a key it does not know keeps that premise true for the next release.

The parts that need the release tags carry the build tag `contractgates`; the round trip and the comparer's self-test also run in `enrollment.yml`'s `go test ./...`.

**Measured.** Locally, against `goatcore/v0.7.3` (the bundle is unchanged since that tag), the gate passes at HEAD. Each change below to `bundle.go` fails it, and a new field with `omitempty` passes (a bundle that sets it fails `Verify` at the release):

| Change | Fails |
|---|---|
| new field `zone` without `omitempty` | both: `zone` added by HEAD without `omitempty` |
| `omitempty` added to `device_id` | old reads new: options changed |
| `node_class` tagged `cbor:"-"` | both: `node_class` gone at HEAD |
| `setup_key` renamed `setupkey` | both: `inner_mesh_setup.setup_key` gone |
| `rosenpass_permissive` `bool` to `int` | both: HEAD cannot decode it; type changed in place |
| fixture removed | names the `record.sh` command |

A change to `Version` is the major-version path in section 4: HEAD keeps decoding every release fixture in the tree. Removing a fixture once `ops/contracts/deprecations.yaml` allows it is designed, not built.

### 3.4 Event protobufs (gate 5)

Built: `proto/events/` holds the four canonical files, `env_health_v1.proto`, `fabric_health_v1.proto`, `operator_action_v1.proto` and `crypto_posture_v1.proto`. `ops/ci/check-event-protos.sh` and `crates/goat-cli/tests/event_protos.rs` check them, run by the `event-protos` job of `.github/workflows/contract-gates.yml` on every pull request that changes the files, the gate or a struct it compares.

`goat health`, `goat top` and the consistency console decode health and audit messages with hand-written prost structs, without protoc: `crates/goat-cli/src/health_wire.rs`, `crates/goat-cli/src/cmd/audit.rs` and `ops/consistency/rust/goat-consistency-wire/src/lib.rs`. These are the only goatcore sources that derive prost structs. The files came from the repository the services were first written in. There, `env_health_v1.proto` lagged the structs that run: `HostClockHealthV1` lacked tags 12 to 14 (a reading taken by a neighbor) and `EnvHealthV1` lacked `oneof` arm 17, the peer domain of [ADR 1232](../adr/1232-faults-on-peers-we-do-not-own-follow-one-five-stage-path.md). The structs are what goatcore runs, so the committed file was brought up to them.

Three checks run:

- **`buf breaking`**, category `WIRE_JSON` (`proto/events/buf.yaml`), against the files at the last `goat-cli-v<x.y.z>` tag. `WIRE_JSON` refuses a changed field number, a changed type and a removed field whose number and name are not `reserved`. It does not refuse a renamed message, because no generated code depends on names. At the first release that carries `proto/events/` the files are new: the script says so and passes.
- **Struct against file.** The test parses each `.proto` (the proto3 subset these files use) and each struct source (with `syn`). Each source is listed with the messages it must declare a struct for by name, the ones published on a topic (`EnvHealthV1`, `FabricHealthV1`, `ProducerFootprintV1`, `CryptoPostureV1`, `OperatorActionV1`, `ConsistencyReportV1`); a root that is renamed or removed fails the test, so it cannot drop out of the check. Every prost struct in a listed source must also be compared with some message, by its name or through a field or arm, so a published struct the list misses fails as well. A struct named after a message is compared with it by field tag, and so is every message it reaches through a field or an arm, whatever the Rust type is called. It refuses a struct field or arm the message does not declare, and a declared one whose name, type or label (`repeated`, `optional`) differs, and an enum value whose number or name differs. A struct may leave out fields and arms, since a reader skips what it does not know; `goat-consistency-wire` declares only arm 15. The test also fails when a source in goatcore derives a struct named after one of these messages and is not on its list.
- **Bytes on the wire.** Nodes on one goatnet run different versions during a rollout, so the encoded form of a message may not move with a library upgrade. `proto/events/golden/event-wire.tsv` holds each published message with every field set, as protobuf JSON and as the bytes Google's protobuf makes for it. The prost structs in the three sources above must decode those bytes and encode them again unchanged, and `prost-reflect`, which `goat mock` encodes with, must make them from the JSON.

**Measured.** Locally, `buf` 1.76.0 and the test pass at HEAD; `check-event-protos.sh` reports the files as new since `goat-cli-v0.5.21`. Each change below fails:

| Change | Fails |
|---|---|
| `env_health_v1.proto` as first copied, before tags 12 to 14 and arm 17 | test: no tags 12, 13, 14; no arm 17 |
| `neighbor_offset_ms` renumbered 13 to 15 | test: no tag 13 |
| `rms_offset_ms` `double` to `float` | test: type differs; `buf breaking`: changed type |
| `optional` dropped from `declared_peers_absent` | test: label differs |
| arm 15 removed | test, for both `goat-cli` and `goat-consistency-wire`: no arm 15 |
| `CLOCK_AHEAD` renamed | test: enum value 1 differs |
| `PeerFaultV1.zid` renamed | test: name differs |
| struct `EnvHealthV1` or `CryptoPostureV1` renamed in `health_wire.rs` | test: required root not declared |
| struct `ConsistencyReportV1` renamed in `goat-consistency-wire` and `intent_serial` made `uint32` | test: required root not declared; with the root left off the list, struct compared with no message |
| arm 17 renumbered 18, against a tag that has the files | `buf breaking`: field 17 deleted without `reserved` |

`buf breaking` was measured against a local tag carrying these files, since no `goat-cli` release carries them yet.

### 3.5 Signal RPC protobufs (gate 6)

Built: `buf.yaml` at the repository root names `signal-server/proto` as its one module. `ops/ci/check-signal-protos.sh` runs `buf lint` (the `STANDARD` rules) and `buf breaking`, category `FILE`, against the files at the last `goatcore/v<x.y.z>` tag; the signal server's Go code is generated from these files, so a rename that `WIRE_JSON` would allow breaks it. The `signal-protos` job of `.github/workflows/contract-gates.yml` runs it on every pull request that changes the files, `buf.yaml` or the script. The release has no `buf.yaml` for the module, so the against side is read as a plain directory under this tree's rules.

The gate only reads the protos. A lint rule the files broke when the gate was added is exempted in `buf.yaml` for those files (`ignore_only`), not fixed: `DIRECTORY_SAME_PACKAGE`, `PACKAGE_DIRECTORY_MATCH`, `PACKAGE_VERSION_SUFFIX`, `RPC_REQUEST_RESPONSE_UNIQUE`, `RPC_REQUEST_STANDARD_NAME`, `RPC_RESPONSE_STANDARD_NAME` and `SERVICE_SUFFIX` for both files, `FIELD_LOWER_SNAKE_CASE` for `signalexchange.proto`. An exemption covers its whole file; a new file in the module is linted in full.

buf 1.76.0 is downloaded and checked against its release checksum, as in gate 5.

**Measured.** Locally, `buf` 1.76.0: the gate passes at HEAD (lint clean, `FILE` against `goatcore/v0.7.3`), and `ops/ci/check-event-protos.sh` still passes beside the root `buf.yaml`. Each change below was made to a local copy and fails, except the last two:

| Change | Result |
|---|---|
| `EncryptedMessage.body` renumbered 4 to 5 | `buf breaking`: field 4 deleted |
| `EncryptedMessage.key` `string` to `bytes` | `buf breaking`: changed type |
| `EncryptedMessage.body` renamed | `buf breaking`: changed name and `json_name` |
| `PresenceDelta.removed` removed | `buf breaking`: field 4 deleted |
| RPC `SignalFederation.PresenceUpdate` removed | `buf breaking`: RPC deleted |
| `ForwardResult.delivered` `bool` to `uint32` | `buf breaking`: changed type |
| new field in camelCase on `PresenceAck` | `buf lint`: `FIELD_LOWER_SNAKE_CASE` |
| new file with an unversioned package beside the two | `buf lint`: `DIRECTORY_SAME_PACKAGE`, `PACKAGE_DIRECTORY_MATCH`, `PACKAGE_VERSION_SUFFIX` |
| new field in camelCase on `EncryptedMessage` | passes: `FIELD_LOWER_SNAKE_CASE` is exempted for `signalexchange.proto` |
| new `uint64` field on `EncryptedMessage` | passes: an added field is compatible |

## 4. A deliberate break

A change a gate refuses lands as a new major version beside the old contract: `intent-v2.schema.json` beside `intent-v1.schema.json`, `EnvHealthV2` beside `EnvHealthV1`, bundle `Version = 2` with the version 1 decoder kept. The gate checks the old contract against the release until the old contract is removed.

A field or a whole contract is removed only after it is deprecated. `ops/contracts/deprecations.yaml` records each deprecation: the contract, the field (or none, for the whole contract) and the release that deprecated it. A gate allows the removal once the reading binary's deprecation period has passed: for the contracts goatbuilder reads, two minor releases and at least 90 days, with removal only in a major release ([ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md)); for the others, two minor releases (ADR 0506).

## 5. Where the gates run

Each gate runs locally with the same result: a script under `ops/ci/` or a test in the crate or module that reads the contract. In CI, `.github/workflows/contract-gates.yml` runs on every pull request and on the merge queue's commit, with no path filter. Its `changes` job holds the gates' inputs (each contract, its fixtures, its readers and the gate itself) and runs the five gates when the change touches one of them; otherwise they are skipped. A tag push and `workflow_dispatch` run all five, so a tag push checks the release before it is published. A push to main runs all five only when the merge queue did not build that commit green: when this workflow's merge-group run for the commit passed `contract-gates-result`, that run carries the result (`ops/ci/queue-built-green.py`).

One job, `contract-gates-result`, always runs and fails when the `changes` job or any gate failed or was cancelled; a skipped gate passes. It is the one check to require on main, because it reports on every pull request and on the queue's commit, where a path-filtered check would not. Built; it is a required status of the `main-protection` ruleset.
