# ADR 1320 — The documented ceremonies are scripts CI runs against software tokens

| Field | Value |
|---|---|
| Status | Proposed — built in part. Built: the certificate-signing ceremony as `ops/ceremonies/ca-cert-signing.sh`, shown verbatim in [`internal-tls-ca.md`](../design/internal-tls-ca.md) section 7.6; the check that refuses a runbook differing from its script (`ops/ci/check-ceremony-runbooks.py`); the ceremony image (`ops/ceremonies/image/Dockerfile`); and `.github/workflows/ceremonies.yml`, which runs them every night and on a pull request that changes what they run, not as a required check. Not built: the hardware-key and recovery ceremonies of decision 5 |
| Date | 2026-12-10 |
| Repo scope | goat core (`ops/ceremonies/`, `ops/ci/check-ceremony-runbooks.py`, `.github/workflows/ceremonies.yml`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 0315](0315-peer-key-attestation-via-offline-ca.md) (the offline CA), [ADR 0407](0407-internal-x509-ca-for-service-tls.md) (internal X.509 CA), design [`release-roadmap.md`](../design/release-roadmap.md) practice P7 and row 1.4-d, [`internal-tls-ca.md`](../design/internal-tls-ca.md) section 7, [threat model](../security/threat-model.md) "Offline CA and PIV ceremony" |

## TL;DR (for a layperson)

Some of the most sensitive work on a goatnet is done by hand from a written
procedure, a ceremony: creating the certificate authority that every machine
trusts, signing certificates with it, putting keys onto hardware. A written
procedure goes stale silently when a command it names changes, and the first
person to find out is the operator in the middle of the ceremony. This record
makes each documented ceremony a script that the procedure shows word for
word, and has CI run that script every night against software stand-ins for
the hardware keys. A change that breaks a ceremony then fails in CI, before
an operator meets it.

## Context

The certificate-signing ceremony is written as commands in
[`internal-tls-ca.md`](../design/internal-tls-ca.md) section 7: `ca-init`
creates the CA key and its root certificate, `cert-sign` issues a leaf, and
`openssl` checks it. Nothing runs those commands as written. The Go test
`ops/enrollment/x509ca/ceremony_test.go` exercises the library underneath,
so a flag of `ca-init` or `cert-sign` can be renamed or removed with every
test green while the runbook still names it.

The release roadmap's practice P7 asks that the certificate-authority,
hardware-key and recovery ceremonies run in CI against software tokens, and
its row 1.4-d is proven by "a pull request that changes a flag a ceremony
uses fails". Hardware keys (a YubiKey's PIV slot, a TPM) are not available
to hosted CI runners. SoftHSM2 (a PKCS#11 token) and swtpm (a TPM 2.0) are
software tokens packaged in Debian that a job can start with synthetic
material in seconds.

## Decision

1. **A ceremony is a script.** Each documented ceremony is a bash script
   directly under `ops/ceremonies/`, run as
   `bash ops/ceremonies/<name>.sh <empty directory>`. It calls the same
   commands with the same flags an operator types, for the example goatnet
   zagros, and checks each result. Every key it uses is generated in the run
   and discarded with the directory; no secret and no deployment value is in
   a script.
2. **The runbook shows the script verbatim.** The runbook carries a line
   `<!-- ceremony: ops/ceremonies/<name>.sh -->` followed by a fenced `bash`
   block holding the whole script. `ops/ci/check-ceremony-runbooks.py`
   refuses a block that differs from its script, a ceremony no runbook under
   `docs/` shows, and a marker naming a missing script;
   `--write` copies each script into its blocks. The script is the source and
   the prose around the block explains it.
3. **CI runs every ceremony in the ceremony image.**
   `ops/ceremonies/image/Dockerfile` is the Go toolchain of the enrollment
   module (`golang:1.26.11-bookworm`, pinned by digest) with SoftHSM2,
   OpenSC's `pkcs11-tool`, swtpm, tpm2-tools, OpenSSL and libpcsclite. Its
   build runs `tokens-smoke.sh`, which makes a SoftHSM2 token and signs with
   a P-256 key in it, and starts a swtpm TPM and makes a primary key, so an
   image whose tokens do not work does not build. The image is built in the
   job that uses it and never pushed. Inside it the job builds `ca-init`,
   `cert-sign` and `age-keygen` from the tree under test and runs each
   ceremony.
4. **When it runs, and what a failure does.** `.github/workflows/ceremonies.yml`
   runs every night on `main`, on a pull request that changes
   `ops/ceremonies/`, `ops/enrollment/`, the runbook `internal-tls-ca.md` or
   the check, and on dispatch. It is not a required check and is not part of
   `ci-result`. A red night opens one issue, or comments on the one already
   open; a green night closes it. Making it required is a ruleset change by
   the maintainer.
5. **Which ceremonies, in order.** The certificate-signing ceremony of
   `internal-tls-ca.md` section 7 is first. The hardware-key ceremonies
   follow, each against the software token that speaks its interface: TPM
   2.0 enrollment (the `luks-unlock` role's `tpm2` mode) against swtpm, and a
   CA key held in a PKCS#11 token against SoftHSM2. A step that only a
   physical card performs, such as the YubiKey PIV ceremony of
   [`yubikey-piv-ca-ceremony.md`](../operations/yubikey-piv-ca-ceremony.md),
   which speaks PC/SC to the card, stays a hand step named in its runbook,
   and the script stops before it. The recovery ceremonies follow the same
   rule.

## Alternatives considered

**Test the library, not the commands.** `ceremony_test.go` already proves
the key, root and leaf fit together. It cannot see the command line: a
renamed flag passes it. The commands are what the operator runs, so they are
what the ceremony runs.

**Execute the runbook's code blocks.** A tool could extract and run the
Markdown blocks in order. The runbook would then be the program, spread
across prose, with no `set -euo pipefail` across blocks and no single file to
read, lint or run by hand. A script as the source and a checked verbatim
copy keeps one runnable file and one readable page.

**Publish the image and pin it by digest.** A published image needs a
release flow, signed provenance and a pin that lags the Dockerfile. Building
it in the job, with the image build and the ceremony together, took 39
seconds in the first run, and always matches the tree. Publishing
is reconsidered when a second workflow needs the image.

**Run against real hardware on a self-hosted runner.** That proves what
software tokens cannot (PIN lockout, touch policy, attestation), but needs
lab hardware attached to a runner and cannot run on every pull request. It
remains a lab run beside this one.

## Consequences

**Positive.** A pull request that renames or removes a flag a ceremony uses
fails `ceremonies.yml` on that pull request. The runbook cannot drift from
what CI runs. An operator can rehearse a ceremony on a laptop with the same
script before running it on the offline workstation.

**Negative.** Software tokens prove the commands and the key handling, not
the hardware: PIN retry limits, touch policy, attestation certificates and
the PIV interface itself are proven only on hardware. The nightly run costs
one runner for under a minute (39 seconds for the `run` job in the first
run). Because the check is not required, a red
run on a pull request can be merged past; the nightly issue is the backstop.

## Assessor view (SCA-R)

The decision gives SC-12 (cryptographic key establishment and management) a
repeatable test of the documented key ceremony, and CM-3 (configuration
change control) a check that a change to the ceremony's commands is seen in
review. Recovery ceremonies, when added, are CP-4 (contingency plan testing)
evidence. SA-11 (developer testing) is met by the nightly record. All key
material is synthetic and generated in the run. The residual risk is that
hardware-specific behaviour is untested here; the compensating control is
the hand-run hardware rehearsal in each hardware ceremony's runbook.

## Trigger conditions for revisit

- A second workflow needs the ceremony image (publish it, decision 3).
- A ceremony needs a token interface no software token provides in Debian.
- The maintainer makes `ceremonies.yml` a required check.
