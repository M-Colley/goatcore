# ADR 1294 — One holder changes a goatnet at a time: a lock record that join-node, standup, deploy and every live play check

| Field | Value |
|---|---|
| Status | Proposed. Built in the change that adds this record (`ops/scripts/goatnet-lock.py`, `goatbuilder lock`, the checks in join-node phase 0, standup phase 1, deploy preflight and ansible-preflight); no goatnet has taken a lock yet |
| Date | 2026-12-04 |
| Repo scope | goat core (`ops/scripts/goatnet-lock.py`, `crates/goatbuilder/src/lock.rs`, `ops/scripts/join-readiness.py`, `ops/scripts/ansible-preflight.sh`); each overlay's `goatnet-locks` branch holds its records |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1120](1120-release-graduation-ladder.md) (the release ladder, the other gate ansible-preflight applies), [ADR 1177](1177-graduation-is-never-automated-the-daily-review-is.md) |

## TL;DR (for a layperson)

Two people changing the same goatnet at the same time can leave it in a state
neither intended: one person's half-finished repair can stop another's join.
This decision adds a lock per goatnet. The person about to change it takes the
lock, naming why and for how long. Every tool that changes a goatnet checks the
lock first and stops if someone else holds it. The lock expires on its own, so
a holder who disappears does not block everyone forever, and it can be broken
early only with a written reason.

## Context

A goatnet is changed by `goatbuilder join-node`, `goatbuilder standup`,
`goatbuilder deploy` and direct plays through `ops/scripts/ansible-preflight.sh`.
Nothing recorded that someone was already changing a goatnet. On 2026-12-04 a
repair on one site of a dev goatnet left rows that stopped another person's
`join-node` on the same goatnet, and the two learned of each other only through
a third person. The tools need one record they all read before changing a
goatnet, and the record has to be visible from every machine that deploys.

## Decision

- **D1. One lock per goatbuilder environment.** The lock names an environment
  as `ops/goatbuilder/goatbuilder.yaml` declares it (`environments[].name`),
  and covers that environment's inventory groups. A pins-style hyphenated key
  resolves to its underscored environment. `check` refuses a name that is not
  an environment. The record holds the holder (a person, from `--holder`,
  `GOAT_LOCK_HOLDER` or the overlay checkout's git `user.email`), the session
  (from `--session`, else `GOAT_LOCK_SESSION`, else a hash of the machine's
  stable identifier (IOPlatformUUID on macOS, `/etc/machine-id` on Linux; the
  identifier itself is never recorded) and the resolved path of the tree the
  command runs from), the purpose, the host, when it was taken and when it
  expires. A lock is the caller's own when the holder matches and, where the
  record names a session, the session matches too. Two worktrees of one person
  are two sessions, and a machine that roams keeps its session, so take the lock
  from the tree the change will run from. GB-510 prints the exact command the
  holder releases the lock with: `goatbuilder lock --session '<session>'
  release <environment>`.
  `take`, `release` and `break` write only to an overlay: from a tree with no
  `.goat-assembled` marker whose `goatbuilder.yaml` declares no environment, or
  whose origin is a repository of the public organization, they refuse. A record
  names a person, a machine and a path, and never goes to a public repository.

- **D2. The record lives on the overlay's `goatnet-locks` branch.** One file per
  environment, `locks/<environment>.json`, on the branch `goatnet-locks` of the
  overlay checkout's `origin`. An assembled tree's overlay is the checkout its
  `.goat-assembled` marker names; any other tree is its own overlay. An
  assembled tree whose marker names no overlay, or one that is missing or not a
  git checkout, is refused (GB-517), and so is an origin whose push URL is
  `no-push://` (an assembled tree's goatcore remote): no lock lives there, and
  reading it would find every goatnet free. Every
  machine that deploys a goatnet already has that remote and its credentials, so
  the lock adds no service and no secret. The branch holds lock records only;
  its history is the record of who held each goatnet, for what, and who broke a
  lock and why. A missing branch reads as no lock held, so the overlay
  repository protects the branch with a ruleset on `refs/heads/goatnet-locks`
  that refuses deletion and non-fast-forward pushes; creating it and fast
  forwards stay open, and lock commits need no signature.

- **D3. Taking and releasing is a compare-and-swap on the branch.** A read
  fetches the branch head's commit only when it is not already local, into a
  ref of its own process that it deletes again, so concurrent checks in
  worktrees that share refs do not contend. A take,
  release or break reads the branch head, builds a commit whose parent is that
  head, and pushes it without force. The remote accepts it only as a fast
  forward, so when two writers read the same head exactly one push lands. The
  other is refused, reads again, and finds the lock held (GB-510). A writer
  that loses four times in a row stops with GB-517 rather than looping.

- **D4. Checks refuse a held lock and an unreadable one.** `join-node` phase 0
  (`join-readiness.py`), the first gate of `standup` phase 1, `deploy`'s
  preflight and `ansible-preflight.sh` each check the lock before anything
  changes. Another holder's unexpired lock refuses the run (GB-510). A lock that
  cannot be read or written refuses it too (GB-517): the check never passes
  because it could not look. `ansible-preflight.sh` reads the play's inventory
  (`ansible-inventory --list` with the play's own `-i` and `--limit`) only when
  another holder's lock exists, and passes at once where `goatbuilder.yaml`
  declares no environments. Listing and check-only runs are not gated.
  `GOAT_SKIP_ANSIBLE_PREFLIGHT` does not skip the lock; the one way past it is
  `GOAT_LOCK_SKIP_REASON`, printed with the run. The play's hosts are every
  group's hosts (a host with no variables included), and a goatnet's group
  counts through its parent groups too.
  A standup that starts past phase 1 (`--from N`) checks the lock before its
  first step, in both avenues. Phase 12's NetBird ACL play runs on the
  controller rather than through `ansible-preflight.sh`, so its command checks
  the lock first.
  A record that cannot be read holds its own goatnet only: `check` on that
  goatnet refuses (GB-517), and a play is refused only when it touches it.
  An islanded site's run (`GOAT_DEPLOY_OFFLINE=1`, the drivers' `--offline`)
  still tries the origin, with a ten-second timeout, and honours a lock it
  finds held. Only when the origin cannot be reached do the checks pass, with a
  line saying the lock was not checked; a tree that is not the overlay is
  refused offline too. Taking and releasing a lock always need the origin.
  A goatlite (`goatlite.yaml` at the tree's root, ADR 1213) is one box and one
  operator, with no second holder to keep out: its standup has no lock gate, so
  its first run does not grow, and the checks pass with a line saying so.

- **D5. Expiry and breaking.** Every lock is taken for a stated span of at most
  seven days and stops holding when it expires, so a crashed holder blocks no
  one past it. `goatbuilder lock break <environment> --reason TEXT` removes
  another holder's lock early; the reason, the breaker and the broken record,
  verbatim, are written into the branch's commit. `break` does not parse the
  record, so a corrupt one can be broken.

- **D6. Taking, releasing and breaking post on the session bus**, best effort:
  when `abus` is on the path the event is posted, and a bus that is down or
  absent never stops the lock.

- **D7. Commands.** `goatbuilder lock take <environment> --purpose TEXT --for
  4h`, `lock release`, `lock status [<environment>]`, `lock break <environment>
  --reason TEXT` and `lock check <environment>` run `ops/scripts/goatnet-lock.py`
  from the tree goatbuilder is pointed at. Exit codes: 0 done or free, 1 usage,
  3 held (GB-510), 4 unreadable (GB-517).

## What remains open

The lock closes the window between two people starting changes. It does not
close the window between a check and the change it guards: a session whose
check passed before another holder took the lock is not stopped mid-run. Take
the lock before starting; the checks stop everyone after.

The lock is advisory for anything that does not run through the four checks:
an operator at a host's shell, or a tool that calls `ansible-playbook`
directly, is not stopped.

## Alternatives considered

| Option | Why not |
|---|---|
| A claim on the session bus only | The bus is not on every machine that deploys, and a bus message is not something a tool can check before it runs |
| A lock file in the overlay's main branch | Every take would be a pull request through review and CI; a lock must land in seconds |
| A table in the goatnet's own database | The goatnet being changed may be the one that is down; the lock must be readable when the goatnet is not |
| A lock service | Adds a host, a credential and a failure domain to every change, for a record a git branch already holds atomically |
