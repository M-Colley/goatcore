# ADR 1354 — A read-only verb checks every night that each goatnet can be deployed

| Field | Value |
|---|---|
| Status | Proposed — designed, not built |
| Date | 2026-12-17 |
| Repo scope | goat core (goatbuilder `deployability`, `ops/secrets/posture.py`, `ops/scripts/systemd/`); every overlay repository that declares its owners and exclusions |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1120](1120-release-graduation-ladder.md) (the ladder) · [ADR 1201](1201-two-avenues-scripts-documented-cli-supported.md) (both avenues) · [ADR 1204](1204-declared-secrets-posture-and-zero-saas-quickstart.md) (the secrets posture) · [ADR 1211](1211-rollout-preflight-readiness-and-reversibility.md) (preflight of one component) · ADR 1352 (one release for every rung) |

## TL;DR (for a layperson)

An update to a goatnet can stop halfway because a password reference is missing, a machine does not answer, or
an earlier step was never finished. All of these can be seen before the update starts. Under this decision,
one command looks for them without changing anything, and it runs every night for every goatnet. Each problem
goes to a named owner the next morning, so it is repaired before anyone starts an update.

## Context

`goatbuilder preflight` checks one component on one goatnet, when a person asks. It reads the pins, the
secrets gate and the source, and how the rollout could be undone. It does not test the transport, the
hosts' names or the rung below. `deploy` then checks the rest as it goes: the
ladder, the transport, each host. A rung that deploys several components meets a fault in the third one
after the first two have changed hosts.

The faults that stop a rung come from a small number of places:

- a secret that a play needs has no reference, or its reference points to nothing;
- a host does not answer on the transport the deploy chooses, or the address leads to another host;
- a connection through a door opens and then passes no data, so the run waits without end;
- the pin on this rung is not what the rung below runs, or the rung below cannot be read;
- a group is left out of a deploy on purpose, and the reason is recorded somewhere else or nowhere.

Each can appear on any day, through a change that has nothing to do with the next deploy.

## Decision

1. **`goatbuilder deployability --env <goatnet>` answers one question: would a deploy of the current pins
   go through now?** It runs no play, takes no goatnet lock and writes nothing on a host. It opens a door
   when the deploy would, and closes only a door it opened itself.

2. **It covers the whole goatnet.** The scope is every component pinned on the goatnet and every member
   group, with `--component` and `--group` to narrow it. A group is checked even when no pinned component
   targets it, because a play that changes no component still has to reach its hosts.

3. **It asks with the deploy's own code where the deploy already asks.** The plan, the ladder gate, the
   choice of transport and the source check are the functions `deploy` calls, so a new rule in one of them
   applies to this verb without a second change. Two checks go further than `deploy` does today. The check
   that `/etc/hostname` is the host's inventory name is new; it is written once and `deploy` calls it too.
   For secrets, `deploy` checks that each required name is supplied, and this verb also resolves each
   reference through the store.

4. **Each check gives one row per subject, with one of four results.**

   | Check | Subject | `ok` means |
   |---|---|---|
   | `secret` | a variable name | the declared store returned a value for it |
   | `pin` | a component on a group | the pin is a digest, the signed intent agrees with it, and the registry has it |
   | `host` | a host | it answered on the transport a deploy of its group would choose, and `/etc/hostname` is its inventory name |
   | `transport` | the goatnet | every component would choose the same transport |
   | `ladder` | a component | the ladder gate passes and, where the gate names a rung below, that rung was read and runs this digest |
   | `standby` | a component with a streaming standby, on a host | the host is the primary, or a standby that follows the primary |
   | `source` | the tree | it is not behind the trunk |
   | `exclusion` | a group or host | it is declared as left out, with a reason |

   The results are `ok`, `fail`, `unknown` and `excluded`. A question that could not be asked is
   `unknown`, with what is missing: a machine with no credential for the store cannot say that a
   secret resolves.

5. **A secret is proved by resolving it, and its value is never shown.** The check passes the references
   through the same resolver a deploy uses, to a child process that prints only the names that arrived
   with a value. All references are resolved in one process, because a store may ask a person to approve
   each one. When that single resolution fails, the row names the reference the store refused. The others are
   then resolved one by one if the session needs no approval, and read `unknown` if it does.

6. **Every question has a time limit.** A host that accepts a connection and then sends nothing is a `fail`
   row that names the host. One silent host delays the run by its own limit and does not stop the other
   checks.

7. **Owners and exclusions are declared in one file of the overlay, `ops/goatbuilder/deployability.yaml`.** It
   maps each check, or a group within a check, to an owner, with one default owner. It lists each excluded
   group or host with a reason. An entry without a reason is refused. An excluded host is still asked, and a
   row says so when it answers, because the reason may have ended. A release tool that leaves hosts out of a
   deploy reads its exclusions from this file, so there is one list.

8. **The result can be compared from night to night.** `-o json` gives each row a stable id,
   `<goatnet>/<check>/<subject>`. With `--since <earlier result>` each row that is not `ok` reads `new`
   or `standing`, and a repaired one reads `cleared`. The exit code is 0 when every row is `ok` or
   `excluded`, 3 when any is `fail` or `unknown`, and 1 when the check could not run. One `unknown` does
   not count toward the exit, and only under `--nightly` (decision 10): there the `standby` row is reported
   with its reason and leaves the exit code as the other rows set it, so a goatnet with a streaming standby
   can have a green night. Without `--nightly` that row is read and counts as usual, and an `unknown` on it,
   such as from a failed privilege escalation, gives exit 3.

9. **A systemd user timer runs it every night.** The units are in `ops/scripts/systemd/`, and they run the
   verb with `--nightly`. Their environment file names the goatnets, the command that prepares a current tree, and the command that
   delivers the result. The delivery command runs every night, also when nothing is wrong, so a night with
   no message means that the check did not run.

10. **The nightly run uses an account that can only read.** The check reads `/etc/hostname`, the deploy
    ledgers and, for a release component, the file installed under `/opt/goat/releases`, which `deploy`
    hashes to confirm it (`file_read_args` in `crates/goatbuilder/src/release_deploy.rs`; the
    `release-file` role installs it world-readable, `0644` or `0755`, in a `0755` directory). Any login on a
    host can read these, so its login needs no `sudo`. The option `--nightly` selects this account's run: it
    turns off the privilege escalation that `ops/ansible/ansible.cfg` sets for plays. Without `--nightly` the
    verb escalates as `ansible.cfg` sets. It needs read access to the
    references of the goatnets it checks, and to nothing else in the store. It reads the image registry, to
    see that each pinned digest is there. It reads the ledgers of the rung below, which is a login on those
    hosts too when that rung is a goatnet the account does not otherwise check. Where a goatnet is reached
    through a door, it also needs permission to open a session to that door and no other cloud permission.
    One read is out of its reach: for a component that runs a streaming standby (`replicated_standby: true`,
    such as `hub-authority`), `deploy` confirms the standby by asking its database through `docker exec`
    with privilege escalation (`crates/goatbuilder/src/standby.rs`), and docker access is root on that host.
    Under `--nightly` the verb does not ask: the `standby` row for that host is `unknown`, with the reason, and
    does not count toward the exit code (decision 8); the other rows are judged as usual. A person runs the
    same command without `--nightly`, with their own access, which reads it.

### When a check fails: failure and rollback

- **A row fails.** Nothing on the goatnet has changed. The row carries the same error code and fix that
  `deploy` would print, and goes to its owner.
- **The run itself fails.** The delivery command reports exit 1 with its error code. When the machine is
  down, no message arrives that night.
- **A row is wrong.** The verb blocks no deploy; `deploy` still makes its own checks. Disabling the timer
  removes the nightly run and leaves nothing on any host.

## Alternatives considered

- **Run `preflight` for every component.** It does not ask whether each host answers, whether it is the right
  host, or what the rung below runs. It also grades how a rollout can be undone, which is a question for the
  person about to deploy.
- **Run `deploy --dry-run` for every component.** It stops short of the hosts by design: it names the read of
  the lower rung without making it, and opens no door. Its output is a plan for one component, with no row per
  host.
- **Probe from the monitoring already on the goatnet.** It shows that a host is up, from inside the mesh. It
  does not use the deploy's transport, pins or secrets.
- **Run the check only at the start of a rung.** The fault is then found by the person who wanted to deploy,
  at the moment they wanted to. The same command can still be run there.
- **Keep exclusions in `ops/pins/fleet-pins.yaml`.** The signed intents cover that file, so each change of an
  exclusion would need new signatures from every goatnet's key.

## Consequences

**Positive.** A missing reference, a silent host or an unfinished rung is known the next morning, with an
owner. A person can ask for the same answer before a deploy. A fault in the deploy's own checks also shows
up here, because the code is shared.

**Negative.** The machine that runs the timer needs a network path to every goatnet, a read-only login on the
hosts of each goatnet it checks and of each rung below one, a read-only credential for the store, read access
to the image registry and, for a door, permission to open its session. Each is a
credential to issue, rotate and revoke. A streaming standby stays unread by the nightly run, and its `unknown` row does not turn
the night red, so a standby that stopped following its primary is found by a person's check or by `deploy`,
not overnight. An overlay that records exclusions elsewhere has to move them. A check
passes at the time it ran, and a host can still fail between the check and the deploy.

## Assessor view (SCA-R)

This supports NIST SP 800-53 CM-3 and CM-4 (a change is checked before it is made), CA-7 (continuous
monitoring) and SI-2 (a security fix is not delayed by a fault that could be found earlier). The evidence
is the nightly result. AC-6 applies to the account: it reads world-readable files on a host (`/etc/hostname`, the deploy ledgers, the installed release
file), has no
`sudo`, and reads only the references the goatnet's plays need. Residual risk: the store credential can
read deploy secrets. The compensating controls are its scope, its separate identity in the store's audit
log, and its revocation without effect on any deploy.

## Trigger conditions for revisit

- A nightly run over all goatnets takes longer than the time between two runs.
- A deploy stops on a fault that was present the night before and had no row.
- A store offers a way to prove that a reference resolves without returning its value.
