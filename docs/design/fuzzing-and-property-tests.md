# Fuzzing and property tests

| Field | Value |
|---|---|
| Status | **Designed, not built**, except where a row below says otherwise |
| Decision | [ADR 1314](../adr/1314-parsers-an-outside-actor-reaches-are-fuzzed-and-state-machines-property-tested.md) (Proposed) |
| Release | 1.1, wave 1 |
| Audience | whoever adds a target, fixes a crash, or adds a parser that reads outside input |

## What is tested, and how

**Plain:** code that reads bytes someone outside the goatnet can send is fuzzed; code that walks through states is property-tested. Each target below is added by its own pull request. A crash in a parser an outside actor reaches is a security finding and goes through `SECURITY.md`'s private process, not a public issue.

| Target | Code | Who controls the input | Engine | Status |
|---|---|---|---|---|
| relay frame | `goat_relay_protocol::framing::Frame::parse` | any relay client | cargo-fuzz | built: target `frame` in `goat-relay-protocol/fuzz/` |
| relay handshake | `handshake::HandshakeRequest::parse` | any relay client | cargo-fuzz | built: target `handshake` |
| relay auth and hello | `messages::auth::{Auth, AuthResponse, Hello, HelloResponse}::parse` | any relay client | cargo-fuzz | built: target `auth` |
| relay payload and peer list | `messages::payload::Transport::parse`, `messages::peer_state::parse_peer_list`, `messages::close::{parse_close, parse_health_check}` | any relay client | cargo-fuzz | built: target `payload` |
| signal federation | `Server.Forward` and `Server.PresenceUpdate` (`signal-server/internal/server/federation.go`), from the protobuf bytes of `EncryptedMessage` and `PresenceDelta` | a federated signal server | Go fuzzing | built: `FuzzForward` and `FuzzPresenceUpdate` (`signal-server/internal/server/fuzz_test.go`), seeds in `testdata/fuzz/<target>/`, run in `go test`; each checks the delivery or presence-ownership rule after every call. `FuzzProtoUnmarshalEncryptedMessage` and `FuzzRegistryRegisterDeliverUnregister` in the same file cover unmarshal-and-correlate and the in-memory registry |
| enrolment bundle | `bundle.Unmarshal`, then `Verify`, `CheckExpiry`, `CheckActivationDeadline` and `CheckCPDeviceKeypair` (`ops/enrollment/bundle/bundle.go`) | whoever hands a machine a bundle | Go fuzzing | built: `FuzzBundle` (`ops/enrollment/bundle/fuzz_test.go`), seeds in `testdata/fuzz/FuzzBundle/`, run in `go test`; checks that `Verify` rejects every parsed bundle under a key it was not signed with, that the canonical encoding is stable across a round trip, and that a parsed bundle once signed still verifies after transport |
| signed intent | `verify_intent` and `verify_detached` (`ops/consistency/rust/goat-consistency/src/verify.rs`) | whoever can write the intent or its signature file | cargo-fuzz | built: target `intent` in `ops/consistency/rust/goat-consistency/fuzz/`, through `load_verified`, the read both long-running readers use; every input is checked against a key whose private half was discarded, so the target fails on any input that verifies as well as on a panic |
| goatbuilder self-update bundle | `crates/goatbuilder/src/update/sigstore_bundle.rs` (`read` and `read_dsse`, from the Sigstore bundle JSON, and `root_of`, the log's inclusion proof), with `claims_provenance` (`src/provenance_claim.rs`), the test release_file.rs makes of a component's attestation before any cryptography | whoever serves the release download; parsed before any signature is checked | cargo-fuzz | built: targets `sigstore_bundle` and `inclusion_proof` in `crates/goatbuilder/fuzz/`; an accepted bundle must agree with a reference read of the same JSON, and the inclusion proof RFC 9162 defines for any leaf of a tree of up to 64 must lead to the tree's root while a longer or shorter one does not |
| goatbuilder self-update attestation | `crates/goatbuilder/src/update/attestation.rs` (`check_statement`, the in-toto statement, read as the kind its caller asks for: SLSA provenance v1, or an SBOM as an SPDX 2.3 document) | whoever serves the release download; parsed before it is trusted | cargo-fuzz | built: target `attestation_statement` in `crates/goatbuilder/fuzz/`, for both kinds; an accepted statement must agree with a reference read and no statement is read as both kinds; a provenance statement made from the input's name, digest and workflow path is accepted exactly when the path is a workflow file, and an SBOM made from the name and digest exactly when its document is SPDX 2.3 |
| fleet pins reader | `parse_yaml` and `table_from_values` (`crates/goatbuilder/src/pins_table.rs`: the parse in `read_yaml`, and `load_table` after its reads, with the lite sidecar merge), re-exported by `pins.rs` | the operator's repository (robustness) | cargo-fuzz | built: targets `pins_yaml` and `pins_table` in `crates/goatbuilder/fuzz/` |
| intent artifact | `parse_committed`, `render_intent`, `canonical_json`, `content_hash` and `self_consistent` (`crates/goatbuilder/src/intent.rs`, re-exported by `pins.rs`, which reads and writes each goatnet's `intent.json`) | the operator's repository (robustness) | cargo-fuzz | built: target `intent` in `crates/goatbuilder/fuzz/`; the canonical bytes, the content hash and the self-consistency answer must equal those of goat-consistency's `intent` module, the second implementation the artifact's readers use; a render must be self-consistent and read back as itself, an unchanged body must render the same bytes at a later time, and a changed body must move the serial by one with the previous generation first in its history |
| target type reader | the type and family file reads in `crates/goatbuilder/src/targets.rs` (`read`, `shape_problem`, `target_problem`, `source_problem`, `encryption_problem`) | the operator's repository and its overlay (robustness) | cargo-fuzz | not built |
| inventory readers | `ini_section`, `ini_groups`, `ini_group_values`, `ini_host_values`, `in_ini_vars` and `host_pattern_covers`, Ansible's host patterns with ranges (`crates/goatbuilder/src/ini_inventory.rs`, re-exported by `targets.rs`, which reads the files) | the operator's repository (robustness) | cargo-fuzz | built: targets `inventory_ini` and `host_pattern` in `crates/goatbuilder/fuzz/` |
| release file pin reader | `Pin::parse` and the pins release-pin and signer checks (`crates/goatbuilder/src/release_pin.rs`, re-exported by `release_file.rs` and `pins.rs`) | the operator's repository (robustness) | cargo-fuzz | built: target `release_pin` in `crates/goatbuilder/fuzz/` |
| goat CLI enrolment bundle | `verify_at` (`crates/goat-cli/src/bundle_wire.rs`, re-exported by `src/bundle.rs`), the check `goat profile init` runs before it installs a bundle | whoever hands an operator a bundle; decoded before any signature is checked | cargo-fuzz | built: target `bundle` in `crates/goat-cli/fuzz/`, with the clock fixed; a reference check written apart from the verifier sorts the keys, strips the signature and judges the lifecycle bounds, every accepted input must pass it, and every input that decodes as a map is signed again by a test key and must be accepted exactly when the reference accepts it |
| goat CLI self-update readers | `advertised_version`, `listed_digest`, `strict_semver`, `valid_repo`, `release_identity` and the cosign error classifiers (`crates/goat-cli/src/update_wire.rs`, imported by `src/cmd/update.rs`), with `goat_selfupdate::parse_checksum` and `parse_semver`: what `goat update` reads from `version.json`, `<asset>.sha256`, `SHA256SUMS` and cosign's error text | whoever serves the download surface, a mirror; read before any signature is checked | cargo-fuzz | built: targets `update_sums`, `update_version` and `update_cosign` in `crates/goat-cli/fuzz/`; reference checks written apart from the readers must agree with every answer, and text naming a certificate, identity, subject, signature or issuer must never be classified as a trust-root or old-cosign failure |
| federation run journal | `crates/goatbuilder/src/federate/state.rs` (`<work>/state.json`) | state machine | proptest, model-based | built: `model::the_journal_agrees_with_its_model_after_every_step` in `state.rs`; the resume rule it checks is `State::passed_unchanged`, which `federate/run.rs` calls |
| federation key rotations | `crates/goatbuilder/src/federate/rotation.rs`, `ca_rotation.rs` | state machine | proptest, model-based | built for `rotation.rs`: `model::the_rotation_records_agree_with_their_model_after_every_step`, which found rotation ids repeating within one second; built for `ca_rotation.rs` and the `ca_stages.rs` stages: `tests::model::the_ca_rotation_record_agrees_with_its_model_after_every_step`, which found the retire and `switch --back` record rules that #2974 enforces |

`goatbuilder` has a library target, `src/lib.rs`, beside its binary, so the fuzz crate `crates/goatbuilder/fuzz/` can link its readers. Each target moves the text-in part of a reader into a module of the library with no dependence on the rest of the binary; the module the binary reads the file in re-exports it, so callers name it as before. `src/release_pin.rs`, `src/pins_table.rs`, `src/ini_inventory.rs`, `src/provenance_claim.rs` and `src/intent.rs` are built this way. The release signature verifier, `src/update/signature.rs` with the Sigstore bundle and in-toto statement readers under it, needs nothing else of the binary either: the library compiles it from where it is, as `goatbuilder::signature`, and the binary's `update` module re-exports it, so its unit tests run with the library's (`cargo test -p goatbuilder --lib`). The type-file target is designed the same way, not built. `goat-cli` has the same shape: its library target, `src/lib.rs`, holds `src/bundle_wire.rs`, the bundle decoding and signature and lifecycle checks, which `src/bundle.rs` re-exports beside the trust roots it reads from disk, and `src/update_wire.rs`, the `goat update` readers, which `src/cmd/update.rs` imports; `crates/goat-cli/fuzz/` links both.

`goat-relay-protocol/tests/fuzz_parse.rs` stays: its proptest checks that no wire parser panics on 1024 random byte strings, on the stable toolchain in every pull request, beside the corpus replay. The replay covers the inputs the fuzzer found reach deeper code; the proptest check covers new random input each run.

Other state machines hold invariants and get the same model-based test when their code is built or next changed. Each is designed, not built, as a test:

| State machine | Code | Code status |
|---|---|---|
| change journal | `ops/postgres/change-journal/` ([ADR 1290](../adr/1290-a-site-catches-up-after-a-long-outage-from-a-compacted-change-journal.md)) | built as a prototype |
| WAL retention governor ledger | `ops/ansible/roles/pgbackrest/files/wal-retention-governor.sh` | built |
| pull converger's acceptance rule | [ADR 1109](../adr/1109-fleet-management-dimension-and-pull-convergence.md) D6-D9 | designed, not built |
| one-holder lock record | `ops/scripts/goatnet-lock.py`, `goatbuilder lock` ([ADR 1294](../adr/1294-one-holder-changes-a-goatnet-at-a-time.md)) | built |

The engine for the shell, SQL and Python ones is chosen by the pull request that adds the test.

## Where the inputs live

| | Rust (cargo-fuzz) | Go |
|---|---|---|
| Target | `<crate>/fuzz/fuzz_targets/<target>.rs` | `FuzzX` in the package's `_test.go` |
| Seed corpus | `<crate>/fuzz/corpus/<target>/`, minimized, at most 1 MiB | `testdata/fuzz/FuzzX/` |
| Crash inputs | `<crate>/fuzz/regressions/<target>/` | `testdata/fuzz/FuzzX/` |
| Replayed on every pull request by | a `#[test]` in the crate that feeds both directories through the target's function, on the stable toolchain | `go test` |

## The nightly run

A scheduled job in the private overlay's CI, on throwaway runners, runs each target for a fixed time, starting from the repository's corpus: cargo-fuzz with `-max_total_time`, Go with `-fuzztime`. It writes nothing public. A crash input goes to a private advisory (ADR 1314 decision 5); new corpus inputs are minimized (`cargo fuzz cmin`, or Go's cache trimmed to the inputs that add coverage) and proposed as a corpus-only pull request. Status: designed, not built.

## Property tests for the state machines

Each test drives the real code with a random sequence of operations, mirrors each operation in a small reference model, and checks the invariants after every step. The invariants are stated in the test's own documentation. For the journal: each phase holds its last record with its attempt count; a resumed run skips a phase only when that record passed with the same input and output digests (`State::passed_unchanged`); one confirmation is in force per kind and phase; an owned resource is listed once; events are kept in order and a save keeps the newest 1000; run ids are unique; a saved journal reads back as written; and a write killed before its rename leaves the previous journal readable, with `sweep_stale_temp` removing only what such writes leave. proptest's default of 256 cases runs in pull-request CI; a failing seed is committed in the test's `proptest-regressions` file.

## Running a target yourself

Heavy runs belong on a build host, not a shared workstation. signal-server's `gen/` packages are protoc output and are not committed: generate them first, as the `go` job in `.github/workflows/ci.yml` does (protoc, `protoc-gen-go` v1.34.2, `protoc-gen-go-grpc` v1.5.1, then its `signal-server protobuf bindings` step). The nightly job does the same before the signal targets.

```bash
cargo +nightly fuzz run frame --fuzz-dir goat-relay-protocol/fuzz -- -max_total_time=60
(cd signal-server && go test -run '^$' -fuzz=FuzzProtoUnmarshalEncryptedMessage -fuzztime=60s ./internal/server/)
```
