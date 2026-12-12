# ADR 1339 — Decoys add SSH and PostgreSQL listeners and bait files, placed by a secret draw that rotates

| Field | Value |
|---|---|
| Status | Accepted — built in `ops/decoy/listen/`, `ops/decoy/decoy.py` (`plan`, `host-facts`) and `ops/ansible/roles/decoy`; the labyrinth hand-off, a MySQL listener and a scheduled rotation run are designed, not built |
| Date | 2026-12-12 |
| Repo scope | goat core (`ops/decoy/`, `ops/ansible/roles/decoy/`, `ops/compose/goat-obs/grafana/dashboards/`, `docs/design/deception-layer.md`, `docs/operations/decoy-layer-runbook.md`) |
| Amends | [ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md) (decision 2, the four decoy kinds; decision 6, one standard-library responder process; decision 10, a declaration that names every planted path) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1337](1337-the-interactive-decoy-tier-is-a-labyrinth-of-microvms-with-no-route-to-a-goatnet-drawn-at-random-per-session.md) (the labyrinth the `Handoff` interface attaches to) · [ADR 1123](1123-client-demand-must-not-amplify.md) · [ADR 1168](1168-self-hosted-paging-and-automatic-oncall-enrolment.md) · [`deception-layer.md`](../design/deception-layer.md) |

## TL;DR (for a layperson)

A goatnet's decoys now include the things an intruder looks for first: a file called `passwords.txt`, a `.env`, a database backup, an SSH key, a login server and a database server that answer but never let anyone in. Every attempt to use them is recorded and pages the on-call operator. Where each decoy goes, what it is called and which port it uses is drawn at random from a secret, differently on every host and again every month, and copies the host's own names. Someone who reads every repository, public and private, learns what kinds of decoy may exist but not where they are, so an AI agent cannot be told how to avoid them.

## Context

ADR 1247 built four kinds: false documentation, a decoy credential, an HTTP and DNS responder, and a stop notice. An intruder's first moves are usually different: look for files named like secrets, scan for SSH and database ports, and try credentials there. None of those met a decoy.

ADR 1247's declaration also named every planted path. A person who read a goatnet's overlay could give an AI agent a list of places to avoid. The decoys were secret only as long as the overlay was.

## Decision

1. **Four more kinds.** A decoy SSH listener, a decoy PostgreSQL listener, bait files (`passwords`, `dotenv`, `db-dump`, `ssh-key`) and decoy services, which are the listeners under unit and process names that suggest a valuable target. Each touch of a listener pages through `DecoyTouched` with `kind` `ssh` or `postgres`; a planted file found changed at a deploy pages with `kind` `file`.
2. **The listeners are one Go program on maintained protocol libraries** (`golang.org/x/crypto/ssh`, `github.com/jackc/pgx/v5/pgproto3`). They take a client through authentication, record it and refuse; they never grant a session. They hold only the responder key, run as the responder's user behind its egress rule, bind only the address decoy names resolve to, use ports 1024 to 65535 that no real service on the host holds, and store nothing but a metrics file.
3. **Every credential in a bait file leads to a listener or the responder** and is recognized there by a mark under the responder key: a password by its mark, an SSH key by recomputing it from the user name.
4. **Placement is drawn, not declared.** An entry point without a `path` is drawn from public grammars with a placement key derived from the seed, the host's identity and the rotation period. The repositories hold the generator and each goatnet's policy, never an instance. Draws copy the host's own directory names, units, SSH banner and ports.
5. **Draws rotate** every `deception_rotation_days` (30 by default) at the first deploy of a period. A rotation keeps every name and credential already handed out valid, keeps the listeners' host key, and keeps the previous period's ports answering for one more period.
6. **A mark has more than one shape:** the 40-bit tag of ADR 1247 written as 8 base32 or 10 hex characters, after any of several separators or none. `check` recognizes every shape.
7. **The labyrinth attaches at one point**, the listener's `Handoff` interface, which is absent in every build of this tree. Declaring a hand-off is refused until the labyrinth has its own decision.

## Alternatives considered

- **Run cowrie or another full honeypot.** Rejected: it emulates a shell and a file system, which is stored state to keep consistent and a larger attack surface on the responder host. The authentication stage is where the signal is; the labyrinth decision will cover what comes after.
- **Write the SSH protocol in the responder's Python.** Rejected: the key exchange and authentication are where implementation mistakes are easy, and a maintained library exists. The standard library has no SSH.
- **One process for every listener.** Rejected: a decoy service is meant to be seen as its own unit and process, and one process per kind also keeps each kind's metrics in its own file.
- **Draw from the seed alone, without the host or the period.** Rejected: every host of a goatnet would carry the same names, so one compromised host would reveal the others' decoys for good.
- **Rotate by keeping a record of what was planted.** Rejected: a record on a host is the map of the decoys. Earlier periods' placements are recomputed from the seed and removed.
- **Keep the 8-character base32 suffix as the only mark shape.** Rejected: a fixed suffix shape is a filter an intruder's tool could apply to every name it finds.

## Consequences

**Positive.** An intruder's usual first steps now meet decoys, and each step that uses one pages. A captured password or key shows which bait was read. Reading the code or the overlay no longer tells anyone where a goatnet's decoys are.

**Negative.** The responder host runs a Go binary that the deploy builds, so the control machine needs the Go toolchain for this role. The touch records hold the passwords that were tried, which may include a person's real password typed into the wrong host; the journal of the responder host is handled as sensitive. A rotation waits for the goatnet's next decoy deploy until a scheduled run exists. A changed bait file is found at the next deploy, not when it changes.

## Assessor view (SCA-R)

The layer is detection only (SI-4, IR-4) and grants no access; identity and mesh access rules stay the controls (AC-3). The listeners are confined like the responder: no capabilities, egress denied by the firewall and tested on every deploy (SC-7), reachable only on the mesh address decoy names resolve to. Records go to the host journal (AU-2, AU-12). The residual risk is the listener code on the responder host; it is limited to unauthenticated protocol handling in maintained libraries, rate-limited per source, with a memory ceiling.

## Trigger conditions for revisit

- The labyrinth is decided and implements `Handoff`.
- A touch of kind `ssh` or `postgres` comes from a goatnet's own tooling more than once in a month.
- x/crypto/ssh or pgproto3 stops being maintained, or a vulnerability in either reaches the authentication path.
- A scheduled decoy deploy exists, so the rotation period can be enforced rather than waiting for a deploy.
