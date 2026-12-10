# ADR 1314 — Parsers an outside actor reaches are fuzzed, state machines are property-tested, and every crash becomes a regression test

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-08 |
| Repo scope | goat core (`goat-relay-protocol/`, `signal-server/`, `ops/enrollment/`, `ops/consistency/rust/`, `crates/goatbuilder/`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md) (signed commits), [`../design/fuzzing-and-property-tests.md`](../design/fuzzing-and-property-tests.md) (the targets and their status), [`../../SECURITY.md`](../../SECURITY.md) (Fix, Batch, Deploy, Disclose) |

## TL;DR (for a layperson)

Several parts of goat read data that someone outside the goatnet can send: a relay client's messages, another signal server's forwarded messages, an enrolment bundle handed to a machine. A fuzzer feeds such code millions of malformed inputs to find the one that crashes it, and a property test runs long random sequences of steps through a state machine, checking after each step that a rule still holds. This decision says which code gets each kind of test, where the inputs are kept, that every crash found becomes a permanent test, and that a crash in code an outsider can reach is handled as a security report, kept private until its fix is released. Without it, these defects are found by whoever sends the bad input first.

## Context

Only `goat-relay-protocol` has property tests: `src/messages/peer_state.rs`, and `tests/fuzz_parse.rs`, which feeds 1024 random byte strings of up to 4096 bytes to each message parser (auth, auth response, hello, hello response, transport, close, health check, peer list) and to `read_msg_type` on every pull request and checks that none panics. Random bytes rarely get past a parser's header checks, and no Rust code has a coverage-guided fuzz target, which keeps the inputs that reach new code and builds on them. `signal-server/internal/server/fuzz_test.go` holds two Go fuzz targets, which `go test` runs on their seed inputs only; nothing runs them for longer. Outside the relay crate, the parsers that read input an outside actor controls are exercised only by hand-written cases and the Go targets' seeds; inside it, only by hand-written cases and uniformly random bytes.

A fuzzer run in public CI publishes what it finds: a public repository's workflow logs and artifacts can be read by anyone, so a crash input in them discloses the defect before a fix exists. `SECURITY.md` requires a confirmed defect to be fixed and tested privately before anything about it is pushed.

## Decision

1. **Which code is fuzzed.** Every parser that reads bytes an actor outside the goatnet's operators controls has a fuzz target: the relay protocol's frame, handshake, auth, payload and peer-list parsers; the signal server's federation surface (`Forward` and `PresenceUpdate`, from the protobuf bytes another server sends); the enrolment bundle (`ops/enrollment/bundle.Unmarshal` and the checks a machine runs on it); the signed intent and its signature check (`verify_intent` in `ops/consistency/rust/goat-consistency/src/verify.rs`); goatbuilder's self-update readers of the Sigstore bundle and the in-toto statement it downloads (`update/sigstore_bundle.rs`, `update/attestation.rs`), which parse them before any signature is checked. Readers of files the operator's own repository supplies (fleet pins, target type files, release-file pins) have fuzz targets too, as robustness targets. The design document lists each target and its status.
2. **Which engine.** Rust code uses `cargo-fuzz` (libFuzzer): a `fuzz/` crate beside each crate that has targets (`cargo-fuzz`'s own layout, outside the workspace, for example `goat-relay-protocol/fuzz/`), one file per target under `fuzz_targets/`, each calling one function of the crate under test. Go code uses Go's own fuzzing: a `FuzzX` function in the package's `_test.go` file, as `signal-server` already does.
3. **The inputs are kept in the repository.** A Rust target's seed corpus is `fuzz/corpus/<target>/`, minimized, at most 1 MiB per target; its crash inputs are `fuzz/regressions/<target>/`. A `#[test]` in the crate replays both directories through the same function the target calls, so every pull request's `cargo test` runs them on the stable toolchain. A Go target's inputs are `testdata/fuzz/FuzzX/`, which `go test` replays already.
4. **Every crash becomes a regression test.** The fix for a crash commits the input under the target's regressions directory (Rust) or `testdata/fuzz/FuzzX/` (Go), in the same pull request as the fix.
5. **A crash in a parser an outside actor reaches is a security finding.** It is reported privately and handled as `SECURITY.md` sets out: the input, the fix and its regression test stay private until the release that discloses it, and the regression input lands with the public fix. A crash in a robustness target is fixed in the open.
6. **The long runs are nightly and private.** A scheduled job runs every target for a fixed time each night, starting from the repository's corpus, in the private overlay's CI on throwaway runners, where the candidate suites of `docs/design/upstream-upgrade-process.md` (step 7) already run, so a crash is never written to a public log or artifact. A crash input goes to a private advisory; new corpus inputs that cover new code are minimized and proposed to the repository as a corpus-only pull request.
7. **State machines get model-based property tests.** The federation run journal (`crates/goatbuilder/src/federate/state.rs`) and the federation key rotations (`federate/rotation.rs`, `federate/ca_rotation.rs`) each get a `proptest` test that runs random sequences of operations against the real code and a small reference model, and checks the stated invariants after every step. A failing case's seed is committed in proptest's regressions file. The other state machines that hold invariants (the change journal, the WAL retention governor ledger, the pull converger's acceptance rule, the one-holder lock record) get the same kind of test when their code is built or next changed; the design document lists them.

## Alternatives considered

- **The nightly runs in public CI (GitHub-hosted runners on this repository).** No new place to run anything, and the runs are free. Rejected: a crash input in a public log or artifact discloses a vulnerability before its fix, which decision 5 forbids.
- **`cargo-fuzz` for the Go code too, through a Rust wrapper.** One engine everywhere. Rejected: the Go code has no Rust bindings, and Go's own fuzzing is built into its test tool and already used here.
- **Replay the Rust corpus with `cargo fuzz run -runs=0` in each pull request.** Uses the fuzzer's own replay. Rejected: it needs the nightly toolchain in every pull request; a stable `#[test]` replays the same inputs through the same function.
- **Property tests only, no fuzzing.** Property tests generate structured values and miss malformed bytes a parser never expects. Rejected for parsers; kept for state machines, where the inputs are operations, not bytes.

## Consequences

**Positive.**
- Every outside-reachable parser is exercised by malformed input every night, and every input that once crashed it is re-run on every pull request.
- A crash found by the project's own fuzzing follows the same private path as a reported vulnerability.

**Negative.**
- The fuzz crates add the nightly Rust toolchain and `libfuzzer-sys` to the nightly job, not to pull-request CI.
- Corpus files add to the repository, held at 1 MiB per target.
- The nightly job's results are visible only to those with access to the private CI.

## Assessor view (SCA-R)

Flaw remediation and software testing (SI-2, SA-11): parsers that read untrusted input are tested with generated malformed input every night (SA-11(8), dynamic analysis), and each defect found is held by a regression test that runs on every change (SA-11, CM-3). Vulnerability handling (SI-2, IR-6) follows the existing private process in `SECURITY.md`, so a defect the project finds itself is not disclosed before its fix. No waiver is needed.

## Trigger conditions for revisit

- A new component reads input an actor outside the goatnet's operators controls (it gets a target under decision 1).
- A state machine the design document lists is built or changed (it gets its test under decision 7).
- The private CI cannot run the nightly job.
- A target's corpus cannot be kept under 1 MiB without losing coverage.
