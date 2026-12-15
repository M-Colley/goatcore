# ADR 1340 — An exposed component is switched off within ten minutes and patched on every goatnet within the hour

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-12 |
| Repo scope | goat core |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1120](1120-release-graduation-ladder.md) (release ladder), [ADR 1127](1127-fastlane-urgent-fleet-wide-delivery.md) (fastlane), [ADR 1177](1177-graduation-is-never-automated-the-daily-review-is.md) (graduation is never automated), [`SECURITY.md`](../../SECURITY.md) (how a fix is released) |

## TL;DR (for a layperson)

When a serious flaw in goat or in something goat is built on becomes known or is being used
against a goatnet, two things have to happen fast. First, the part that is exposed is switched
off or closed to the people who could attack it: within ten minutes, on every goatnet, by one
command, and it can be switched back. Second, a repaired version is installed on every goatnet
within the hour. This record decides that both are required, what each component must declare
so the first is possible, which release rules the fast path keeps and which it sets aside, and
that a timed drill, not a document, is the proof. None of it is built yet.

## Context

The requirement is to identify, patch and deploy a newly disclosed or exploited vulnerability
in at most 60 minutes, with 10 to 15 minutes as the target for the full path to deployed. Three parts of today's tree
decide how far that is from what exists.

**A repaired build reaches a goatnet by one of two paths, and neither is both private and
fast.** A security fix is released as [`SECURITY.md`](../../SECURITY.md#how-a-fix-is-released)
describes: written and reviewed privately, built privately, deployed to the maintainers'
environments one at a time and verified on each, then disclosed. A fix for an issue that is
being exploited or has become public is released at once, by the same steps. Fastlane
([ADR 1127](1127-fastlane-urgent-fleet-wide-delivery.md), built: `goatbuilder fastlane`,
`crates/goatbuilder/src/fastlane.rs`) takes one component to every goatnet in one command and
skips the ladder's order and soak, but its floor is an image built by CI from a commit merged
to `main`, resolved under the public image organisation. A fix that is still private has no
such commit, so fastlane cannot carry it.

**Nothing declares how to remove a component's exposure without a build.** Each component in
`ops/pins/fleet-pins.yaml` declares how it is rolled back (`rollback:`, `rollback_via:`,
`restore_from:`). None declares the action that takes it out of an attacker's reach while it
stays installed: stopping a listener, closing a port in the host firewall
(`ops/ansible/roles/goat-host-firewall`), turning off a route or a feature, revoking a
credential. A person who needs that action during an event has to work it out then, per
component and per goatnet.

**A published advisory reaches the repository on a schedule and reaches no person.** The
dependency checks that read advisories run on timers: `.github/workflows/go-vuln.yml` daily,
`.github/workflows/rust-audit.yml` weekly, the OpenSSF Scorecard weekly, and Dependabot weekly
with a seven-day cooldown before it proposes a new release
([openssf-scorecard.md](../design/openssf-scorecard.md#dependency-advisories)). A red run is a
failed workflow. The path that does page a person, the alert dispatch of
[network-health-monitoring.md](../design/network-health-monitoring.md), carries network
health and nothing about advisories.

Writing a fix cannot be given a time limit: it takes what the defect takes. Removing exposure
and delivering a fix that exists can.

## Decision

Two clocks are required of the project. Each starts and stops at a recorded event, and each is
met only when a drill has measured it.

| Clock | Starts | Stops | Limit |
|---|---|---|---|
| Mitigate | a maintainer records that a component is exposed (`goatbuilder mitigate` is invoked) | the component's declared switch is verified thrown on every goatnet it runs on | 10 minutes |
| Patch | a reviewed fix exists: a private patch approved by a second owner, or a published upstream release that fixes the advisory | the fixed build is verified on every goatnet the component runs on | 60 minutes at most; the target is 15 |

A third interval feeds the first clock: from the publication of an advisory that affects a
shipped component to a page reaching the person on call, 10 minutes.

### 1. Every network-reachable component declares its mitigation (designed, not built)

The declaration is a `mitigation:` stanza on the component's entry in
`ops/pins/fleet-pins.yaml`, beside `rollback:`.

| Field | What it holds |
|---|---|
| `exposure` | who can reach the component: `public`, `partner` (across a peering), `mesh`, `site-lan`, or `none` |
| `switch` | the action that removes that reach: `stop` (the service), `firewall-close` (named ports in `goat-host-firewall`), `route-off`, `feature-off` (a named setting), or `credential-revoke` |
| `play` | the playbook and tags that throw the switch, and the ones that lift it |
| `degrades` | what stops working on a goatnet while the switch is thrown, in one sentence a person on call can read to an operator |
| `verify` | the command that shows the switch is thrown, run on each host |
| `drill` | the record of the last drill that threw and lifted this switch, written by the tool |

A component whose `exposure` is `none` declares that and nothing else. A component that cannot
be switched off without stopping the goatnet (the mesh control plane, for one) declares the
narrowest switch it has and says in `degrades` what is lost; it does not declare that it has
none.

A check in `ops/ci/`, run in the pull-request gates, refuses a component with no `mitigation:`
stanza, a stanza with a missing field, a `play` that does not exist, and a `drill` record
older than the component's last change to its `mitigation:` stanza or its deploy playbook.
Until every component has a stanza, the check reports what is missing and does not refuse.

### 2. One command throws a switch on every goatnet, and lifts it (designed, not built)

`goatbuilder mitigate <component> --reason <text> --ack <operator>` throws the declared switch
on every goatnet the component runs on, at once and not rung by rung, through the same push
path a deploy uses. It runs `verify` on each host, writes a row to each host's deploy-history
ledger, and writes one record that names the component, the reason, the operator and the time
each goatnet was verified. `goatbuilder mitigate <component> --lift` reverses it the same way.
`goatbuilder mitigate --list` prints every component's exposure, switch and what it degrades.

- It changes no pin and no image, so it needs no build, no pull request and no second owner.
  The record is the review: it is committed after the fact, and `graduate.py status` shows a
  thrown switch until it is lifted.
- `--reason` says which component is exposed and nothing about why. The mechanism of an
  unpublished vulnerability is never written in a record, a commit or a ledger row.
- A goatnet that cannot be reached is reported as not mitigated, by name. The command exits
  non-zero until every goatnet is verified.

### 3. An urgent security release carries one private fix to every goatnet (designed, not built)

The security release of `SECURITY.md` gains an urgent form for one fix to one component. It is
the private counterpart of fastlane and reuses fastlane's record class.

| Rule of the ordinary security release | In the urgent form |
|---|---|
| Fixes are batched to a cut-off | set aside: one fix, released alone |
| Deployed to one environment at a time, each verified, with the ladder's soak | relaxed: the first rung of `ops/release/ladder.yaml`, then every remaining rung together; the soak gate is replaced by the hop's `runtime-health` gate ([release-graduation.md](../design/release-graduation.md)) read once the component is up |
| The fix is reviewed by a second owner, who approves the build | kept |
| The build is private, and its artifacts stay in the private distribution repository | kept |
| Nothing about the fix is public before disclosure | kept |
| Every deploy writes the deploy-history ledger | kept |
| Advance notice to registered operators, and the disclosure date agreed with a reporter | kept, as `SECURITY.md` states them |

- **The record.** The urgent release writes a `hotfix`-class record, as fastlane does
  (ADR 1127 decision 3), so `graduate.py status` shows `hotfix-backfill-owed` until the same
  fix graduates through the ladder after disclosure.
- **The build is ready before it is needed.** The private builder for each component is kept
  able to build from a warm cache: a scheduled private build of every component at the pinned
  commit, so an urgent build compiles the fix and not the world. The measured duration of that
  scheduled build per component is the figure the patch clock is planned against.
- **A component whose rollback is not a pin revert** (`rollback: none`, or `reversible: false`
  in `fleet-pins.yaml`) is taken only after its declared `restore_from` point is confirmed
  current. Fastlane refuses such a component; the urgent release does not, because leaving a
  known defect on a stateful component is the worse outcome, and the mitigate clock has
  already removed its exposure.
- **A public upstream advisory with a published fix** needs no private lane: the dependency
  update merges by pull request and `goatbuilder fastlane` carries it. The patch clock applies
  to it unchanged.
- **Invocation.** A person starts it, with `--ack`. Nothing starts an urgent release, or
  throws a switch, without a person (ADR 1177).

### 4. An advisory that affects a shipped component pages a person (designed, not built)

A watcher runs at an interval short enough to meet the ten-minute target and reads the public
advisory feeds ([OSV](https://osv.dev/), the GitHub Advisory Database, RustSec) for the
packages in every lock file and `go.mod` on `main`, and for the upstream projects goat
assembles at the versions `fleet-pins.yaml` pins. A match of high or critical severity, or any
match listed as exploited, pages the person on call through the existing alert dispatch
([network-health-monitoring.md](../design/network-health-monitoring.md)) and opens the
component's `mitigation:` stanza in the page. A lower severity opens an issue. A private
report through `SECURITY.md` pages the same person. The scheduled dependency workflows stay as
they are; they are the record, not the alarm.

### 5. A timed drill is the acceptance

A drill throws and lifts one component's switch on every rung of the ladder, then carries a
no-change private build of one component through the urgent release, with a second owner
approving. The tool records when each clock started and when each goatnet was verified. The
drill passes when the mitigate clock reads 10 minutes or less and the patch clock 60 minutes
or less. Its record is committed, and it is what a `mitigation:` stanza's `drill` field points
at.

- This ADR becomes `Accepted` in the change that lands a passing drill record, not before.
- A drill is run again after any change to `goatbuilder mitigate`, the urgent release, a
  `mitigation:` stanza or the ladder, and at the interval the operator sets in the drill's own
  declaration.
- A drill that misses a limit is recorded as missed, with the step that took the time.

### Out of scope

- The time to write a fix for a defect in goat's own code. The mitigate clock holds the
  exposure closed while it is written.
- Deployments the maintainers do not operate. Their operators are told by the published
  advisory and, when registered, by advance notice (`SECURITY.md`); each advisory names the
  switch as its workaround.
- Detecting an attack in progress on a goatnet. That is the monitoring and deception work, not
  this record.

## Alternatives considered

**Let fastlane take a private image.** Fastlane resolves a reference only under the public
image organisation and from a merged commit, and that floor is what makes its result
reviewable (ADR 1127 decision 4). Teaching it a private source would put the embargo rules
inside a public-path tool and make every fastlane run a question of which rules applied.

**Run the ordinary security release faster.** Its one-at-a-time deploy and soak are what a
batch of fixes needs. Compressing them for every release removes that for the many to serve
the few; an urgent form that is invoked deliberately and leaves a backfill record keeps both.

**Rely on the patch clock alone.** A fix does not always exist when the exposure is known, and
a build can fail. The switch is the only step whose time does not depend on the defect.

**Write the mitigations as a runbook.** A document is not checked when a component changes,
and it is read for the first time during the event. A stanza beside the pin is checked on
every pull request and exercised by the drill.

**Throw switches automatically when the watcher fires.** A wrong match would take a goatnet's
service away with nobody deciding to. ADR 1177 keeps a person in every change to what runs.

## Consequences

**Positive.**

- The first response to a disclosed vulnerability is one command whose effect on each goatnet
  was written down and rehearsed beforehand.
- The two limits are measured figures in the tree, so a regression in build time or deploy
  time shows as a missed drill.
- Each published advisory can name a tested workaround.

**Negative.**

- Every network-reachable component owes a stanza, a play and a drill before the check can be
  made required. Until then the check reports and does not refuse.
- A thrown switch degrades a goatnet on purpose. The `degrades` sentence is what the person on
  call accepts on the operator's behalf.
- The urgent release puts a fix on every rung after one rung has run it for minutes. The
  backfill record keeps that visible; it does not undo it.
- Warm private builders cost a scheduled build per component.
- The watcher depends on public feeds. An advisory that a feed carries late is paged late.

## Assessor view (SCA-R)

The decision maps to NIST SP 800-53 SI-2 (flaw remediation, with a stated time to remediate),
SI-5 (security alerts and advisories reaching designated personnel), IR-4 (incident handling:
containment before eradication) and CP-10 (the switch is reversible and its lifting is
recorded), and to RA-5 for the advisory watch. Evidence is the committed drill record, the
per-component `mitigation:` stanza and the deploy-history ledger rows a thrown switch writes.
The approval of a private build by a second owner is unchanged, so CM-3 separation holds in
the urgent form. Residual risk: the interval before a fix exists, compensated by the thrown
switch, and a component whose only switch stops a goatnet's control plane, which is stated in
that component's `degrades` field and accepted per event by `--ack`.

## Trigger conditions for revisit

- A drill misses either limit twice in a row for the same step.
- A component is added whose exposure cannot be removed without stopping a goatnet, beyond
  those already declared so.
- The number of rungs in `ops/release/ladder.yaml` or the number of goatnets on a rung grows
  so that "every remaining rung together" no longer fits the patch clock.
- A switch thrown by `goatbuilder mitigate` is found to have left a component reachable.
- `SECURITY.md` changes how a security release is built, deployed or disclosed.
