# OpenSSF Best Practices badge, passing level: answers for goatcore

The answers to the [passing-level criteria](https://www.bestpractices.dev/en/criteria/0), read from `main` at `74738efde` on 10 December 2026, with the evidence for each. They are entered at https://www.bestpractices.dev/en/projects/new under the maintainer's account ([#3307](https://github.com/USAREUR-AF/goatcore/issues/3307)). The plan they belong to is [openssf-scorecard.md](../design/openssf-scorecard.md).

Registration fields:

| Field | Value |
|---|---|
| Name | goat (goatcore) |
| Repository URL | `https://github.com/USAREUR-AF/goatcore` (Scorecard finds the badge by this exact URL) |
| Home page | `https://usareur-af.github.io/goatdocs/goat/` |
| Description | the repository description: "goat: a self-hosted, open-source data fabric. WireGuard mesh (NetBird), brokerless Zenoh pub/sub and identity-based zero-trust access that keeps working when links fail. CLI, builder, roles and design record." |
| Languages | Rust, Go, Python, Shell, TypeScript |
| License | Apache-2.0 |

Scorecard's CII-Best-Practices check gives 2 as soon as the project is registered (in progress) and 5 at passing.

## Basics

| Criterion | Answer | Justification and evidence |
|---|---|---|
| description_good | Met | README first screen says what goat is: "A self-hosted data fabric that keeps working when the network around it fails." [README.md](../../README.md) |
| interact | Met | How to get it (README, `stable` branch and `goatcore/v` tags), give feedback (issues with templates) and contribute (CONTRIBUTING.md). [README.md](../../README.md), [CONTRIBUTING.md](../../CONTRIBUTING.md) |
| contribution | Met | [CONTRIBUTING.md](../../CONTRIBUTING.md): pull requests against `main`, the gates, review and merge queue. |
| contribution_requirements | Met | Conventional Commits, DCO sign-off, signed commits, gates per change type, design document moves with code. [CONTRIBUTING.md#commits](../../CONTRIBUTING.md#commits) |
| floss_license | Met | Apache-2.0. [LICENSE](../../LICENSE) |
| floss_license_osi | Met | Apache-2.0 is OSI-approved. |
| license_location | Met | `LICENSE` at the repository root. |
| documentation_basics | Met | Tutorials from `docs/tutorials/00-goatlite.md`, one design document per component in `docs/design/`, ADRs in `docs/adr/`. [docs/tutorials/00-goatlite.md](../../docs/tutorials/00-goatlite.md) |
| documentation_interface | Met | External interfaces: the goat CLI book [docs/goat-cli-book](../../docs/goat-cli-book), the goatbuilder book [docs/goatbuilder-book](../../docs/goatbuilder-book), the error catalog and reference [docs/reference](../../docs/reference) |
| sites_https | Met | GitHub and GitHub Pages, HTTPS only. |
| discussion | Met | GitHub issues and discussions, searchable, URL-addressable. https://github.com/USAREUR-AF/goatcore/issues |
| english | Met | All documentation and the issue tracker are in English. |
| maintained | Met | Many commits a day to `main`; releases on 8 and 10 Dec 2026. https://github.com/USAREUR-AF/goatcore/commits/main |

## Change control

| Criterion | Answer | Justification and evidence |
|---|---|---|
| repo_public | Met | https://github.com/USAREUR-AF/goatcore |
| repo_track | Met | Git records who changed what and when; every commit is signed and verified (ADR 1226) and signed off. |
| repo_interim | Met | Every change lands on `main` through a pull request before release; releases are tagged from `main`. |
| repo_distributed | Met | Git. |
| version_unique | Met | Each component has its own tag series (`goatbuilder/vX.Y.Z`, `goat-cli-vX.Y.Z`, `goatcore/vX.Y.Z`). [CHANGELOG.md](../../CHANGELOG.md) |
| version_semver | Met | Semantic versions on every tag series. [CHANGELOG.md](../../CHANGELOG.md) |
| version_tags | Met | Every release is a git tag; `goatcore/v` tags are signed. https://github.com/USAREUR-AF/goatcore/tags |
| release_notes | Met | Per component: [crates/goatbuilder/CHANGELOG.md](../../crates/goatbuilder/CHANGELOG.md), [docs/goat-cli-book/src/release-notes.md](../../docs/goat-cli-book/src/release-notes.md), release pages from [.github/release-notes.](../../.github/release-notes.) CHANGELOG.md maps each tag to its record. |
| release_notes_vulns | Met | SECURITY.md: a security release publishes each advisory with its patched version and "one changelog entry lists them". [SECURITY.md#how-a-fix-is-released](../../SECURITY.md#how-a-fix-is-released) |

## Reporting

| Criterion | Answer | Justification and evidence |
|---|---|---|
| report_process | Met | CONTRIBUTING.md "Reporting a bug or proposing a feature": open an issue with the template. [CONTRIBUTING.md#reporting-a-bug-or-proposing-a-feature](../../CONTRIBUTING.md#reporting-a-bug-or-proposing-a-feature), [.github/ISSUE_TEMPLATE](../../.github/ISSUE_TEMPLATE) |
| report_tracker | Met | GitHub issues. |
| report_responses | Met | Every one of the 200 most recent issues has at least one response. |
| enhancement_responses | Met | Same tracker; `user_story` template for proposals. |
| report_archive | Met | GitHub issues are public and retained. |
| vulnerability_report_process | Met | [SECURITY.md](../../SECURITY.md) |
| vulnerability_report_private | Met | GitHub private vulnerability reporting: https://github.com/USAREUR-AF/goatcore/security/advisories/new |
| vulnerability_report_response | Met | SECURITY.md commits to acknowledgement in 3 working days (the criterion asks for 14 days or less). |

## Quality

| Criterion | Answer | Justification and evidence |
|---|---|---|
| build | Met | Cargo workspace in `crates/`, Go modules under `ops/`, built in CI on every pull request. [.github/workflows/ci.yml](../../.github/workflows/ci.yml) |
| build_common_tools | Met | cargo, go, pip/pytest, npm, docker. |
| build_floss_tools | Met | All build tools are FLOSS. |
| test | Met | cargo test, go test, pytest, Bats, end-to-end workflows; released under the same license in the repository. |
| test_invocation | Met | `ops/ci/local-gates.sh` runs the gates for a change; CONTRIBUTING.md#gates maps change type to command. |
| test_most | Met | Each component has its tests; `ops/ci/check-ci-scripts-wired.py` and the coverage-wired workflow check tests are wired into CI. [.github/workflows/test-coverage-wired.yml](../../.github/workflows/test-coverage-wired.yml) |
| test_continuous_integration | Met | GitHub Actions on every pull request and in the merge queue; required result checks `ci-result`, `contract-gates-result`. |
| test_policy | Met | CONTRIBUTING.md: "New functionality comes with its tests" (PR #3301) and "A fix shows its failure on main". [CONTRIBUTING.md#commits](../../CONTRIBUTING.md#commits) |
| tests_are_added | Met | Recent `feat` pull requests add tests in the same change, for example #2753 (acme, 2 test files), #2155 (goatbuilder, 7 test files) and #1238 (goatbuilder, 4 test files). |
| tests_documented_added | Met | Same rule, in the instructions for change proposals. |
| warnings | Met | `cargo clippy --workspace -- -D warnings`, `go vet`, shellcheck, actionlint, zizmor. [AGENTS.md#before-you-push](../../AGENTS.md#before-you-push) |
| warnings_fixed | Met | Warnings fail CI (`-D warnings`), so none merge. |
| warnings_strict | Met | Clippy with `-D warnings` and a workspace `clippy.toml`. [clippy.toml](../../clippy.toml) |

## Security

| Criterion | Answer | Justification and evidence |
|---|---|---|
| know_secure_design | Met | The maintainer wrote the threat model with a row per component and hop (ADR 1312) and the security design documents. [docs/security/threat-model.md](../../docs/security/threat-model.md) |
| know_common_errors | Met | CodeQL on every pull request, rules W1-W5 for workflows, the threat model's mitigations per hop. [docs/design/ci-discipline.md](../../docs/design/ci-discipline.md) |
| crypto_published | Met | Only published algorithms: TLS 1.3, WireGuard (Noise), ML-KEM hybrid groups, Ed25519, AES-GCM, SHA-2. |
| crypto_call | Met | Calls rustls/aws-lc-rs, Go crypto, OpenSSL (FIPS provider) and WireGuard; the project implements no primitives. |
| crypto_floss | Met | All of those are FLOSS. |
| crypto_keylength | Met | Defaults use TLS 1.3 groups (X25519, P-256, ML-KEM hybrids), AES-128-GCM or stronger and Ed25519, ECDSA P-256 or RSA keys, all at or above NIST's 2030 minimums. RSA keys the roles generate are 2048 bits, and those the Terraform modules generate are 4096. |
| crypto_working | Met | No broken algorithm is used for a security purpose. Postgres `md5()` is used only to derive identifiers, not for security. |
| crypto_weaknesses | Met | The Traefik TLS options set `minVersion: VersionTLS13` ([ops/ansible/roles/traefik/templates/dynamic.yml.j2](../../ops/ansible/roles/traefik/templates/dynamic.yml.j2)), and TLS 1.3 has no CBC or SHA-1 suites. |
| crypto_pfs | Met | TLS 1.3 and WireGuard both give forward secrecy. |
| crypto_password_storage | Met | User passwords are stored by Ory Kratos with bcrypt (`hashers.algorithm: bcrypt`). [ops/ansible/roles/ory/templates/ory/kratos.yaml.j2](../../ops/ansible/roles/ory/templates/ory/kratos.yaml.j2) |
| crypto_random | Met | Keys and nonces come from the OS CSPRNG (`OsRng`/`getrandom` in Rust, `crypto/rand` in Go). |
| delivery_mitm | Met | Releases over HTTPS from GitHub; `SHA256SUMS` with a keyless cosign signature, per-asset Sigstore bundles and SLSA provenance. [docs/design/openssf-scorecard.md#release-signatures-and-provenance](../../docs/design/openssf-scorecard.md#release-signatures-and-provenance) |
| delivery_unsigned | Met | No hash is fetched over HTTP; checksums are signed. |
| vulnerabilities_fixed_60_days | Met once the open advisory triage lands | Applies to medium-or-higher vulnerabilities publicly known more than 60 days. Scorecard lists 20 OSV advisories in Cargo lock files today; [#3302](https://github.com/USAREUR-AF/goatcore/issues/3302) fixes each by upgrade or records why it does not apply in `osv-scanner.toml`. Met once #3302 is closed; its pull requests are the evidence. |
| vulnerabilities_critical_fixed | Met | SECURITY.md: fix or mitigation for a confirmed high or critical issue within 30 days. |
| no_leaked_credentials | Met | `leak-gate` (required), secret scanning with push protection enabled, `ops/ci/check-no-live-secret.sh`. |

## Analysis

| Criterion | Answer | Justification and evidence |
|---|---|---|
| static_analysis | Met | CodeQL (Go, Python, JavaScript/TypeScript, Actions, Rust) on every pull request and push to `main`; clippy; hadolint on Dockerfiles (`hadolint.yml`). [.github/workflows/codeql.yml](../../.github/workflows/codeql.yml) |
| static_analysis_common_vulnerabilities | Met | CodeQL's security query suites. [docs/design/codeql-coverage.md](../../docs/design/codeql-coverage.md) |
| static_analysis_fixed | Met | Code-scanning results are triaged and recorded; [docs/security/code-scanning-2026-11-04.md](../../docs/security/code-scanning-2026-11-04.md) |
| static_analysis_often | Met | Every pull request. |
| dynamic_analysis | Met | cargo-fuzz targets for the goat CLI ([crates/goat-cli/fuzz](../../crates/goat-cli/fuzz)), end-to-end and chaos runs (hermetic, federation-e2e, partition harness). |
| dynamic_analysis_unsafe | N/A | The released code is Rust, Go and Python. The grant-crypto C ABI is a header over Rust code. |
| dynamic_analysis_enable_assertions | Met | Tests and fuzzing run debug builds with assertions and overflow checks on. |
| dynamic_analysis_fixed | Met | Findings from fuzzing and e2e runs are fixed through ordinary `fix` pull requests with a reproducing test (CONTRIBUTING.md). |
