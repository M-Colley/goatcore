# Release roadmap — goatbuilder 1.0.0 and its 1.x releases, and goat CLI 1.0

| Field | Value |
|---|---|
| Status | **Designed.** goatbuilder is at 0.18.9; its 1.0 gate closed on `goatbuilder/v0.18.8` and the 1.0.0 tag is held. `goat` is at 0.5.21; its gate is open ([goat-cli-v1-gate.md](goat-cli-v1-gate.md)). No release named below is cut. No dates are set: a release is cut when its rows pass |
| Reads with | [goatbuilder-v1-gate.md](goatbuilder-v1-gate.md) ("Fast follow after 1.0") · [goat-cli-v1-gate.md](goat-cli-v1-gate.md) · [ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) · [ADR 1313](../adr/1313-from-1-0-the-goat-cli-keeps-five-surfaces-and-removes-only-in-a-major-release.md) (Proposed) · [release-graduation.md](release-graduation.md) |
| Audience | whoever cuts a release of `goatbuilder` or `goat`, and anyone planning work that must land in one |

## What this is

This document says which release each piece of planned work ships in. It
covers three things: the condition for tagging `goatbuilder/v1.0.0`, the
goatbuilder 1.x minor releases with what each must prove, and where `goat` 1.0
falls beside them.

Two bodies of work are placed. The first is the list "Fast follow after 1.0"
in goatbuilder's gate. The second is nine assurance practices, listed here
because each one lets a reviewer, or an operator with no network, check a
security claim without trusting it:

| # | Practice | Finished when |
|---|---|---|
| P1 | One threat model | Every trust boundary has rows linking a threat to its control and its test, and CI refuses a new component or hop without a row ([ADR 1312](https://github.com/USAREUR-AF/goatcore/pull/2934), in review) |
| P2 | Fuzzing and property tests | Fuzz targets with a kept corpus for every parser of untrusted input, property tests for the state machines, a nightly job, each crash a regression test |
| P3 | SBOM and build provenance on every artifact | Every binary and image carries both, signed, and `update` and the serving deploy refuse an artifact without them |
| P4 | Reproducible builds, checked | A second clean build of each release artifact gives the same digest, or the release fails |
| P5 | An offline verification bundle | One file per release lets a machine with no network check commits, digests, SBOMs and provenance from one root of trust |
| P6 | Breaking-change gates on every contract | Every `.proto` and every JSON schema is compared with the last release |
| P7 | Executable runbooks | The certificate-authority, hardware-key and recovery ceremonies run in CI against software tokens |
| P8 | Performance regression gates | Relay throughput, failover time and memory are tracked per merge, and a regression past a stated margin blocks |
| P9 | Nightly partition and chaos runs | Loss, long severance, one-way partition, clock skew and node kills, with the invariants published per release |

## Rules for a version number

- **A patch release** (1.2.3) fixes defects and changes no kept surface. A
  security release is a patch release ([SECURITY.md](../../SECURITY.md)).
- **A minor release** (1.3.0) adds to a kept surface: a command, a flag, a
  value, a field, a machine type. It removes and renames nothing (ADR 1228,
  ADR 1313). It is cut when every row of its own table below passes, and its
  release notes name those rows.
- **A check that becomes stricter** in a minor accepts every release cut
  before that minor on the checks it had. No running install is stranded by
  an update.
- **Order.** Minors are cut in the order below. A theme whose rows pass before
  the one ahead of it is released first and takes the next number, except
  that the four fast-follow items keep the order goatbuilder's gate decided:
  encryption validated, encryption deployed, the pull converger, the phone
  peer profile.
- **Supported releases** are the newest minor and the one before it
  (proposed). A security release is cut for each.

## The condition for tagging `goatbuilder/v1.0.0`

The gate closed on `goatbuilder/v0.18.8`. The 1.0.0 tag is cut when all six
of the following hold for one candidate build, tagged
`goatbuilder/v1.0.0-rc.<n>` on a commit of `main`
([release-candidate-validation.md](release-candidate-validation.md)). The two
periods are proposed values.

| # | Condition | Proven by |
|---|---|---|
| S1 | **Settled.** For 14 days in a row, no test of a gate row fails on `main`, and no 0.18.x release is cut to fix a gate row. A release cut for such a fix starts the count again | The workflow runs on `main` over the period, and the release list |
| S2 | **The surfaces are reviewed.** Every command, flag, `-o json` and `-o yaml` document and configuration field is read once more and either kept or changed before the candidate. This is the last release in which a removal needs no deprecation period | A record of the review in the candidate's pull request; `ops/goatbuilder/compat/deprecations.yaml` reviewed; the kept set recorded from the candidate, which becomes the 1.0 baseline |
| S3 | **Revalidated on the candidate.** The rows a machine can run are run again on the candidate, on all four platforms: A2 to A5, E1 to E5, the refusal corpus of C5, the legibility tests of F1, the zero-SaaS lab run of C6, one founder run and one two-site partition drill on the VM harness (I5). A hardware row is run again only when the code it measures changed since 0.18.8 | One record that names the candidate's commit and the run of each row |
| S4 | **One cold read.** One round of C4's cold-read drill on the candidate, with no stops | The drill's log |
| S5 | **Secure.** The security release in preparation is published, the candidate contains its fixes, and no advisory of high or critical severity is open against goatbuilder or anything it installs by default | The published advisories; `cargo-deny` and `rust-audit` passing at the candidate |
| S6 | **Deployed.** The candidate builds and runs the dev goatnet of the release ladder for 7 days, with `goatbuilder status` and `verify` passing at the start and the end | The ladder's record ([release-graduation.md](release-graduation.md)) |

A candidate that fails a condition is abandoned and the next takes the next
`rc` number. 1.0.0 is the candidate's commit with no change.

From the 1.0.0 tag, ADR 1228's rules bind, and the deprecation check
(`ops/goatbuilder/compat/compat.py`, `period_problems`) reads 1.0.0 as its
baseline.

## goatbuilder 1.x

Each minor is one theme. "Adds" lists what the release adds to a kept
surface. A row's state is the state of its work on 8 Dec 2026.

### 1.1 — Every hop is validated, and the claims have tests

Carries: validation of encryption on every hop (fast follow 1,
[ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md));
P1; the first wave of P2. State: designed, being built. Adds: no command; the
probes run under existing verbs.

| # | Requirement | Proven by |
|---|---|---|
| 1.1-a | Every hop of [validated-encryption-every-hop.md](validated-encryption-every-hop.md) §2 passes its probe: the module is in FIPS mode in the running process, an approved handshake is accepted, a handshake without a certificate is refused | The probes on the VM harness and on one standing goatnet |
| 1.1-b | The threat model has a row for every trust boundary and every hop, and its gate is required | A test pull request that adds a component with no row fails |
| 1.1-c | The parsers that read untrusted input before trust is established are fuzzed: the relay protocol, the Sigstore bundle and attestation readers of `update`, the pins, release-file and type-file readers | The nightly fuzz job passes for 7 nights in a row; every crash found has a regression test |

### 1.2 — A release can be checked

Carries: P3, P4, P6. State: not built. Adds: nothing a caller sees except new
`GB-nnn` codes for the refusals.

| # | Requirement | Proven by |
|---|---|---|
| 1.2-a | Every binary and image of the release carries a signed SBOM and build provenance | The release's assets and the image index's attestations |
| 1.2-b | `goatbuilder update`, the serving deploy and the pin path refuse an artifact whose SBOM or provenance is missing or names another repository, tag or workflow | A stand-in release missing either is refused by each of the three, with a catalog code |
| 1.2-c | Every release artifact is reproduced by a second clean build | The release's reproduction record; a deliberately non-deterministic test build fails |
| 1.2-d | Every `.proto` and JSON schema is compared with 1.1's | A test pull request that removes a field from `signal-server/proto/federation.proto`, and one that adds a required property to `ops/consistency/schema/intent-v1.schema.json`, both fail |

### 1.3 — Encryption is deployed everywhere, and a release is checked with no network

Carries: deployment of encryption on every hop (fast follow 2, ADR 1302
decision 12); P5. State: designed. Adds: the flag `--offline` on
`goatbuilder update verify-release`.

| # | Requirement | Proven by |
|---|---|---|
| 1.3-a | Every goatnet in the pin table runs the validated builds, with TLS on every hop and Postgres at `sslmode=verify-full` with client certificates | 1.1-a's probes on each goatnet, after its deploy through the ladder |
| 1.3-b | On a machine with networking off, `goatbuilder update verify-release --offline` passes on the real release and refuses a bundle with one changed byte in any SBOM, provenance, digest or commit | A test on a stand-in release, and one run on the published one |

### 1.4 — A site joins, leaves and returns on the hub's word

Carries: the hub's authorization of a join and a rejoin, the sever-and-restore
drill and the list and revocation of a severed site's writes
([ADR 1205](../adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md)
D4, D9, D11, D12); the rows moved out of B3 and I5; P7; P9. State: built in
part, in review. Adds: the commands and flags its pull requests name for
admit, sever and restore.

| # | Requirement | Proven by |
|---|---|---|
| 1.4-a | A site joins, and a severed site rejoins, only on the hub's authorization | A join with no admission is refused, on the VM harness |
| 1.4-b | The sever-and-restore drill passes on a standing two-site goatnet: the severed site's later writes reach no one, and it returns only by rebuild, re-seed and the hub's restore | The drill's record |
| 1.4-c | The partition drill passes on a second standing two-site goatnet, and the certificate authority's `ca-gap` and `ca-distrust` stages on a running peering | The drills' records |
| 1.4-d | The documented ceremonies are scripts CI runs against software tokens | A pull request that changes a flag a ceremony uses fails |
| 1.4-e | The nightly chaos run holds its invariants: no subject is admitted twice, and the sites converge within the stated time after the link returns | 14 nights in a row with every fault class; a planted admission without the hub's check is caught |

### 1.5 — Machines converge by pulling

Carries: the pull converger (fast follow 3,
[goatbuilder-pull-converger-options.md](goatbuilder-pull-converger-options.md));
the second wave of P2; P8. State: designed. Adds: `converger: pull-agent`
converges where 1.0 refuses it with GB-307.

| # | Requirement | Proven by |
|---|---|---|
| 1.5-a | A machine declared `converger: pull-agent` fetches its environment's signed index, verifies it with 1.2-b's verifier and applies its class's release | The founder harness with one pulled machine; an index with a lower serial or a bad signature is refused |
| 1.5-b | The agent's acceptance rule, the change journal and the rotation stages have property tests | The tests in the pull-request workflow |
| 1.5-c | A regression in relay throughput, failover time or memory past the stated margin blocks a merge | A planted 20% throughput regression is blocked; 20 ordinary merges pass |

### 1.6 — Phones and small computers

Carries: the phone peer profile (fast follow 4,
[phone-peer-profile.md](phone-peer-profile.md)); H7, H8 and J12; the Ubuntu
26.04 and arm64 cells moved out of J31. State: built in part. Adds: the
`phone-peer` type's group and health publishers; platform cells in the family
files.

| # | Requirement | Proven by |
|---|---|---|
| 1.6-a | `join-node --class phone-peer` builds a phone that is a mesh peer and not a replication member | One run on a phone, to a verified node |
| 1.6-b | A phone is built from a reset VM by one command in one run, runs for seven days and returns after a reboot without a person (H7, H8) | The run's record |
| 1.6-c | `goatbuilder image` builds a small computer from blank media to a verified machine (J12) | One run on the bench |
| 1.6-d | Every family's Ubuntu 26.04 cell, and arm64 `core` and `obs`, pass the platform matrix | The matrix's record |

### 1.7 — More places to run

Carries: `core` and `obs` on the cloud family on real machines (moved out of
J31); a second cloud provider
([ADR 1307](../adr/1307-any-cloud-provider-may-serve-any-service-adopted-one-at-a-time-after-goatbuilder-1-0.md));
the network-gear connector in place of its stand-in
([ADR 1299](../adr/1299-the-network-gear-connector-is-goats-own-public-component.md));
a site rebuilt from an extract
([ADR 1237](../adr/1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md),
Proposed); the items goatbuilder's gate marks "Later" in group D. State:
designed. Each item is a value or a type added to an existing field, and each
brings its own row when its design is accepted.

Work not named above gets a minor by a change to this document.

## goat CLI 1.0 beside goatbuilder

`goat` 1.0.0 is tagged after `goatbuilder/v1.0.0`, with goatbuilder 1.3. Its
gate closes one step earlier, on the 0.x release that ships with goatbuilder
1.2.

Three reasons fix that position. `goat`'s gate needs releases that carry an
SBOM and provenance and are reproduced (rows B5 and B6), and both binaries are
built by one workflow, `_release-binary.yml`, so `goat` gets them when
goatbuilder 1.2 does. The verifier `goat update` needs (row B2) is
goatbuilder's, moved into the crate both share. And `goat`'s promise has more
to test than goatbuilder's had: 146 commands and 130 `--json` flags, with
three of the five surfaces not yet compared release to release.

`goat` follows the pattern that worked for goatbuilder: the gate closes on a
0.x release, nothing is frozen there, and 1.0.0 is tagged after conditions S1
to S6, read for `goat` (S3 runs its gate's rows A2 to A8 and B1 to B6; S6 is
the candidate served by the dev goatnet's download surface and installed from
it).

| goatbuilder | goat | What ties the pair |
|---|---|---|
| 1.0.0 | 0.6.0 | `goat`'s surface is reviewed and cleaned (its gate's step 1), and the scope decisions of its group D are made. Both are built from one commit of the shared crates (`goat-errors`, `goat-selfupdate`, `goat-federation`) |
| 1.1.0 | 0.7.0 | The fuzz targets of 1.1-c cover `goat`'s parsers (row F3) and the threat model covers the profile and the update path (F4). `goat`'s promise tests are on (A1 to A4, A6, A7) and `goat update` verifies in process (B2) |
| 1.2.0 | 0.8.0, which closes `goat`'s gate | One change to the release workflow gives both binaries an SBOM, provenance and a reproduction check (B5, B6). The update gate and the serving check are on for `goat` (B3, B4). The cold-read drill's final round runs on this release (C1, C2) |
| 1.3.0 | 1.0.0 | The offline verification bundle covers both binaries. `goat` 1.0.0 is tagged when its settling ends and does not wait for 1.3's own rows |
| 1.4 and later | 1.1 and later | Released separately. A change to a shared crate, to the error catalog's format or to the federation package is released in both together |

`goat` 0.6 to 0.8 are minimums: a 0.x release cut for another reason takes
the next number and the pairing moves with it.

## How this document is kept

- A release's rows are marked in the pull request that cuts it.
- Work moves between minors, and a minor is added, only by a pull request that changes this file and says why.
- The periods in S1 and S6 and the supported-release rule are proposed until a pull request marks them decided.
