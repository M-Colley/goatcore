# ADR 1312 — One threat model, with a row for every component and hop; CI refuses a component or hop without one

| Field | Value |
|---|---|
| Status | Accepted — built in `ops/ci/check-threat-model.py` and `docs/security/threat-model.md` |
| Date | 2026-12-08 |
| Repo scope | goat core: `docs/security/threat-model.md` (new), `ops/ci/check-threat-model.py` (new) and its workflow |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) (the hop inventory this rule reads, [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) §8.2), [`SECURITY.md`](../../SECURITY.md) (how a fix is released and disclosed) |

## TL;DR (for a layperson)

goatcore's reasoning about attacks is spread over many design documents and decisions, so no one
can read in one place what an attacker could try at each boundary, what stops it, and which test
proves that. This decision creates one document for that. It is divided by trust boundary: the
places where one party stops trusting another, such as a partner's network meeting ours. Each
threat names its control and its test. A check in CI fails when someone adds a component or a
connection between components without saying where it sits in the document, so the document
cannot fall behind the code without someone noticing.

## Context

Threats are written where each component was designed: `egress-proxy.md` §2, `ghcr-private-pull.md`,
`mgmt-plane-threat-mitigations.md`, `federation-security.md`, and the Context and Assessor view
sections of many ADRs. None of them is checked against what goatcore ships. A component can land
with no threat written, and a threat can name a control or a test that has since moved or been
removed.

goatcore already holds two lists that a check can read. The components a goatnet runs are the keys
under `components:` in `ops/pins/fleet-pins.yaml` (63 on `main` at `99e30412`): every deployed image or
binary has a pin there. The connections between components are the hop groups of ADR 1302's inventory,
the table in `validated-encryption-every-hop.md` §8.2. Neither list is kept in step with any other
document today.

## Decision

**D1 — One document, one section per trust boundary.** The threat model is
`docs/security/threat-model.md`. Each `##` section is one trust boundary. The first version holds at
least these five: the offline CA and PIV ceremony; a relay or edge node under partition; active-active
Postgres state tampering; the build, CI and dependency supply chain; a federation partner. It adds any
other section that a pinned component or hop group needs, so that every one of them has a place.

**D2 — A threat is one table row with its control and its test.** Each section has one threats table
with the columns `ID`, `Threat`, `Control`, `Test`. The ID is `TM-<section>-<n>`, where the section key is
fixed when the section is written. An ID is never reused.

- `Control` cites the thing that stops the threat: a repository path in backticks, an ADR link, or both.
  When the control is not built, the cell starts with `designed` or `not built` and links its design.
- `Test` cites the test that proves the control: a test file, a CI workflow, or a partition-harness
  scenario, by repository path in backticks. When no test exists, the cell starts with `designed` or
  `not built`. A cell is never blank.

**D3 — Two coverage tables place every component and hop.** At the end of the document,
`## Coverage` holds two tables. The `Components` table has one row per key under `components:` in
`ops/pins/fleet-pins.yaml`, spelled exactly as the key. The `Hops` table has one row per hop group in
`validated-encryption-every-hop.md` §8.2, spelled exactly as that table's first column. Each row names
the section or sections it belongs to and the threat IDs that apply to it. A row may name a section
whose threats table is still empty, and may list no threat IDs.

**D4 — `ops/ci/check-threat-model.py` enforces D2 and D3.** It runs on every pull request and fails, naming
the row and the rule, when any of these holds:

1. A key under `components:` in `ops/pins/fleet-pins.yaml` has no row in the `Components` table.
2. A hop group in `validated-encryption-every-hop.md` §8.2 has no row in the `Hops` table. The check fails
   too when it cannot find that heading or its table, so moving it cannot make the check pass with nothing read.
3. A coverage row names a pinned component or hop group that no longer exists, a section that is not a `##`
   heading of the document, or a threat ID that is in no threats table.
4. A threat row has a blank `Control` or `Test` cell, or a cell that neither cites an existing repository path
   nor starts with `designed` or `not built`.
5. An ID appears twice.

The check reads files only, needs no network, and runs in seconds. It prints the number of coverage rows
whose sections have no threat rows yet, as a count and not a failure.

**D5 — A threat that is the subject of an embargoed finding enters at disclosure.** A threat row or a coverage
row never names or describes a vulnerability before the Disclose step of [`SECURITY.md`](../../SECURITY.md)
publishes its advisory. No placeholder, gap marker or `not built` row stands in for it, since one would point at it. The row is
added in the change that discloses it, or after it.

**D6 — The document moves with the code.** A pull request that adds a pinned component or a hop group adds its
coverage row, and the check fails until it does. A pull request that moves or removes a cited control or test
updates the row, and the check fails while the cited path does not exist.

## Alternatives considered

| Alternative | Why not |
|---|---|
| One document per trust boundary, under `docs/security/threat-model/` | The coverage check and a reader both need one place to find a component's boundary; one file per boundary spreads the coverage over several files. A section per boundary keeps one file and one table of contents |
| A threat section in each component's design document | That is today's state: reasoning per component, nothing that shows a boundary whole, nothing checked |
| Key components on the Ansible roles under `ops/ansible/roles/` | Many roles are not components with a trust boundary (preflight checks, host baselines, test fixtures). The pin table lists exactly what a goatnet runs |
| Key hops on compose files or Traefik routes | Those describe one deployment's wiring, not the hop groups the design names; ADR 1302's inventory is the list the project already keeps |
| A machine-readable register (YAML) with the document generated from it | Two artifacts to keep in step for a document people read; the tables are already parseable, as `ops/ci/island-g3-record.py` shows by reading the tables of `island-mode-write-inventory.md` |
| No CI rule; review alone | Review missed the drift this decision addresses; a check that reads two files is cheap |

## Consequences

**Positive.** One place answers what can go wrong at a boundary, what stops it and what proves it. A new
component or hop cannot land without a row. A control or test that moves is caught while it is still being moved.
Gaps are visible as `not built` cells instead of missing text.

**Negative.** Every pull request that adds a pinned component or a hop group carries a documentation row. The
coverage depends on the pin table and ADR 1302's §8.2 table staying complete. A component with no pin, or a
connection §8.2 does not list, is not caught by this check.

## Assessor view (SCA-R)

The document is the system's threat model for NIST SP 800-53 RA-3 (risk assessment) and SA-11 (developer testing
and evaluation): each threat traces to a control and to the test that evaluates it. The CI rule is a CM-4 security
impact check on every change that adds a component or a connection. D5 keeps undisclosed vulnerabilities out of a
public document, in line with the coordinated disclosure in `SECURITY.md`. Residual risk: a threat no one writes
down. The coverage check guarantees a place for every component and hop, not that every threat in that place is
found; review of each section and the findings process cover that.

## Trigger conditions for revisit

- The pin table stops listing every deployed component, or a second component list becomes authoritative.
- ADR 1302's hop inventory moves out of `validated-encryption-every-hop.md` §8.2 or is superseded.
- The document grows past what one file serves a reader well; splitting it would change D1 and the check's inputs.
