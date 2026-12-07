# goatbuilder run graph: one declared graph for every phase, run in one of two modes

| | |
|---|---|
| Status | **Built in part.** Built: the graph file with a node for every step of every phase, its shape checked by `standup-dag.py --check`, and every step of every recorded plan held to exactly one node (step 2a); `--mode sequential\|max-speed` on `standup` in both avenues, with `--parallel` kept for one release as `--mode max-speed`, sequential joining the observability legs and the image pull where each starts, and maximum speed running what runs side by side today (the legs, the pull, phase 12's waves); `--graph main\|detailed` and the drawing at the start of every `goatbuilder standup` run and in its `--dry-run` (step 2b); maximum speed as `standup`'s default in both avenues (step 6); `join-node --mode` and `--graph`, its drawing, and `ops/goatbuilder/join-node-dag.yaml` as a chain of its 15 phases (item 10's first step); several machines of a site in one `join-node` run (`--and`, `crates/goatbuilder/src/joinmany.rs`, #1608), not run on the VM harness; the graph as one structured `--progress json` event, `graph`, for `standup` and `join-node` (`graph_event` in `crates/goatbuilder/src/standup.rs` and `joinnode.rs`); the same drawing in the scripts avenue, printed by `goat-standup.sh` before phase 1 and drawn by `standup-dag.py --draw` from the script's own `--plan` pass, compared with `goatbuilder standup`'s by the standup parity gate; `goatbuilder teardown` on the stand-up's graph with every edge reversed: `--mode sequential\|max-speed` (sequential the default, the reverse of the stand-up's order) and `--graph main\|detailed`, its drawing before the first stop and in its `--dry-run`, and maximum speed running the reversed graph's layers, each layer's stops side by side with their own logs (`down_steps`, `down_layers`, `draw_teardown` and `run_teardown_steps` in `crates/goatbuilder/src/standup.rs`). Not built: the overlap check over commands, the `writes:` declarations, the scheduler, the edges of `join-node`'s chain, and `--mode` on `goat-teardown.sh` |
| Applies to | `goatbuilder standup`, `goatbuilder join-node`, `goatbuilder teardown`, and the scripts avenue (`ops/scripts/goat-standup.sh`, `goat-teardown.sh`), ADR 1201 |
| Related | [goatbuilder-speed.md](goatbuilder-speed.md) (phase 12 in waves, the legs), [goatbuilder-output.md](goatbuilder-output.md) (the output standard), issues #1569 (every stand-up saving, with a time budget per step: this record is its items 2 and 7), #1563 (the relay tier as a leg) and #1564 (this record), #1562 (output levels) |

## Summary

A stand-up runs as a declared graph. Each step names the steps it needs and the
shared things it writes. The operator picks one of two modes. **Sequential**
runs one step at a time, legs included. **Maximum speed** runs every step the
graph allows at the same time, inside a phase as well as between phases. Before
the first step, the run prints its graph as an ASCII drawing, so the two modes
look different before anything runs.

Today `standup` mixes three behaviours, and the operator controls one of them.
Phase 12 runs in series unless `--parallel` is passed. The observability host
and the image pre-pull always run beside the phases. Every other step runs in
series because the shell driver had that order, not because of a dependency.
This record replaces the three with one graph and one choice.

## The graph file

**Plain.** `ops/goatbuilder/standup-dag.yaml`, which today covers phase 12, is
extended to every step of every phase. A step is a node. An edge is a `needs:`
entry, and each one cites the dependency it stands for. Both avenues read the
file, as they read it today.

**Detail.** A node has these keys:

| Key | Meaning |
|---|---|
| `id` | unique, lower case with hyphens: `relay-tier`, `public-tls`, `acl` |
| `phase` | the phase the step belongs to: 1 to 14 for `standup`, 1 to 15 for `join-node` |
| `label` | matched against the start of the plan step's label after its `[...] ` tags (`[internet] `, `[joiner] `, `[obs] `, `[signal federation] ` and the like). A label that starts with `*` is found anywhere in the step's label, for a step whose label starts with a site's name |
| `leg` | optional: the side leg the step runs in (`obs-host`, `obs-stack`, `pull`, `relay`, `renewal`). A leg is a chain of nodes that may run beside the phases, from its `phase` |
| `joins_before` | a leg's: the phase that waits for it (the image pull joins before 5, the observability host before 12, its stack and the relay's renewal proof before 13) |
| `needs` | the ids it waits for. A need on a step the site does not run counts as met, as it does now |
| `writes` | the shared things it changes, as tokens. Absent means the step may overlap nothing (see below) |
| `serial` | optional: a reason. The step overlaps nothing in either mode, and the detailed view prints the reason |
| `why` | the evidence for each edge: a line of the play, the script or a design record, quoted where there is one |

The `writes` tokens name what two concurrent steps could break by writing at
once:

| Token | What it stands for |
|---|---|
| `apt:<group>` | the package manager on the hosts of an inventory group |
| `compose:<project>` | one compose project on its host |
| `db:<instance>/<database>` | one database |
| `netbird:<site>` | the site's NetBird account (groups, policies, setup keys, service users) |
| `file:<path>` | a file of the checkout or the state directory, relative to the repository |

Every step the plan emits is matched by exactly one node (built for every recorded plan: `crates/goatbuilder/tests/standup_graph_covers_every_step.rs` reads the full-plans and target-type-plans records). A plan step that no
node matches, or that two nodes match, is refused. A node may name a step no
recorded plan reaches yet (the dashboard's fences, a joiner's relay wiring);
refusing a node that matches no recorded step waits until the records reach
every step, and is not built.

## When two steps may overlap

**Plain.** The plan's order is the sequential schedule. In maximum-speed mode a
step starts as soon as everything it needs has passed and no running or earlier
step conflicts with it. An undeclared pair stays in order.

**Detail.** Steps S and T, with S earlier in the plan, may overlap only when all
of these hold:

1. neither needs the other, directly or through other steps;
2. both declare `writes:` (an empty list counts), and the two lists share no token;
3. neither declares `serial:`.

Otherwise T waits for S. **The rule is deliberate: a step with no `writes:` key
runs alone in maximum-speed mode.** Nothing overlaps by default, and each
overlap is a declaration a change makes and a reviewer reads. Maximum speed
therefore gains time as steps are declared: step 4 of the order of work below
declares them, phase by phase.

The checker (`ops/goatbuilder/standup-dag.py --check`, and the same check in
Rust over the recorded plans) refuses:

- a cycle, a need on an unknown id, or an edge with no `why`;
- two steps allowed to overlap whose commands run Ansible against the same
  inventory group, unless each declares a `writes:` token for that group. The
  group is read from the step's command (`-e target=`, `-l`, the play's
  inventory). No graph may let two
  steps that write the same thing overlap;
- a `writes:` token outside the table above.

Phase 12's waves keep their meaning. The waves are what this rule gives for
phase 12's current edges, with each NetBird writer declaring `netbird:<site>`.

## The two modes

**Plain.** `--mode sequential` runs one step at a time, nothing beside it.
`--mode max-speed` runs everything the graph allows, each step on its own
thread, joined where a later step needs it. The phases are not barriers: only
the graph is.

**Detail.**

- Spelling: `--mode sequential|max-speed`. `--parallel` stays for one release
  as an alias of `--mode max-speed`, and says so in one line when used. The same
  flag is on `standup`, `join-node` and `teardown`, in both avenues.
- Sequential runs the plan's order. A leg's steps run where the leg starts: the
  observability host's baseline after phase 2, and so on. `--skip-obs` keeps its
  meaning in both modes.
- Maximum speed runs each step as a child process from a scheduler. The
  scheduler starts a step when the rule above allows it. Nothing else bounds
  the number of concurrent steps. Each concurrent step writes its own log,
  `<state dir>/standup-<site>-<id>.log`, as phase 12's waves do now.
- **Default: maximum speed**, for `standup` in both avenues. **Built.** It
  became the default once the founder VM harness passed three runs in a row in
  maximum-speed mode, on 2026-12-01: `ops/e2e/vm/founder.sh --mode max-speed
  --phase-11-self --joiner-site beta`, each run passing every check, the
  founder's stand-up, its phase 12 in eight waves, the joining site's node
  through phase 15 and `doctor --target`. Those runs carried the change that
  keeps the account baseline, which reloads NetBird management, alone in its
  wave. Sequential stays one flag away (`--mode sequential`). `join-node` keeps
  sequential as its default: its graph is a chain, so both modes run the same
  order.
- `join-node` gets its own file, `ops/goatbuilder/join-node-dag.yaml`, with the
  same schema. It starts as a chain, every phase needing the one before, so
  both modes give today's order. Each edge that is later removed carries its
  own proof. A type's phase-13 services may then overlap where each declares
  `writes:`.
- `teardown` walks the stand-up's graph with every edge reversed: a step comes
  down only after every step that needed it has come down. **Built** in
  `goatbuilder teardown`: the phases are a chain, phase 12's wave steps keep
  their needs from the graph file, and a leg is needed by every step from the
  phase it joins before. Sequential, its default, runs the reverse of the
  stand-up's order, as before. Maximum speed runs the reversed graph's layers
  one after another, the stops of a layer side by side, each with its own log
  `<state dir>/teardown-<site>-<phase>-<component>.log`; a failed stop lets the
  others of its layer finish, and no later layer starts.

## Failure and resume

**Plain.** In maximum-speed mode a failure stops new steps from starting. Steps
already running finish. The run names every failed step and its log. A resume
does not repeat the steps that passed.

**Detail.**

- The failure message names the node as the graph names it (its `id` and
  label), its leg, and its log file. Lines are labelled by step at every output
  level of #1562.
- A step that is running when another fails is not killed. Every step is
  idempotent, and a kill halfway through a play leaves more to repair than
  letting it finish.
- The run records each step that passed in
  `<state dir>/standup-<site>-done.tsv`: the node id, the digest of the plan it
  ran in, and the time. A resume (`--from N`) under the same plan digest skips
  the steps recorded as passed, and shows them as done. A different digest
  skips nothing.
- Sequential mode stops at the first failure, as a run does now.

## The drawing at the start of a run

**Plain.** Before the first step, every `standup`, `join-node` and `teardown`
run prints its graph as plain ASCII within 100 columns. There are two views.
**Main stages**, the default, shows one node per phase plus the legs and where
they join. **Detailed** shows every step inside every phase.

**Detail.**

- **Main stages** draws the phases down the left as the spine, and one column
  per leg. A phase that holds several steps shows how many: `12 services (16 steps)`.
  A leg's column ends at its join, marked on the phase it joins before.
- **Detailed** (`--graph detailed`) lists every node by layer. Nodes that may
  run together share a line, separated by ` | `. A node pinned by `serial:`
  shows its reason in brackets. `--dry-run` prints the detailed view.
- **Sequential mode** prints the main stages as one line of steps, for example
  `1 > 2 > 3 > ... > 14`, and the detailed view as one step per line.
- A step is named as the progress lines name it. A finished step is not
  redrawn: the progress lines carry state.
- The drawing is shown at the normal output level and above, not at quiet.
  `--progress json` carries the detailed graph as its first event instead of a
  drawing: `{"event": "graph", "mode": ..., "nodes": [{"id", "phase", "label",
  "leg", "serial"}], "edges": [[from, to], ...]}`. A program folds the nodes by
  `phase` to get the main-stages view. **Built** for `standup` and `join-node`:
  the event follows `run-start`. A stand-up's nodes are the run's steps, with
  the ids of `ops/goatbuilder/standup-dag.yaml`, and its edges are the order the
  run keeps: in maximum speed, phase 12's waves by their needs and each leg from
  the step before it to the step it joins before; in sequential, one chain.
  `join-node`'s nodes are its phases (`phase-<n>`), chained in both modes.

The main-stages view of an internet founder site in maximum-speed mode, with
the relay leg of #1563, would read as follows. The layout is illustrative; the
renderer's test fixes the exact bytes.

```text
graph: standup zagros, mode max-speed, main stages
 core                                obs                       relay
 1  gates
 |-----------------------------------+-------------------------+
 2  host baseline + LUKS             baseline + LUKS           relay inventory
 |-- pull images --+                 utility (Forgejo)         relay tier
 3  secrets        |                 |                         |
 4  leaf certs     |                 |                         |
 5  mgmt stack (2 steps)  <- pull    |                         |
 6  identity stack                   |                         |
 7  public TLS                       |                         |
 8  mesh enrolment  <- relay         |                         x
 9  router + SPIRE                   |    stack (Prometheus)
 10 dashboard + OIDC                 |    |
 11 first login (a person)           |    |
 12 services (16 steps)  <- obs      x    |
 13 acceptance  <- obs stack              x
 14 rescue nodes + cross-goatnet surfaces
```

`x` ends a leg's column at its join; `<- name` on a phase marks the leg it
joins before it starts.

## Both avenues

Both avenues read the same file. The scripts avenue reads it through
`standup-dag.py`, which gains a `--schedule` output (the nodes in plan order,
each with its needs, writes and serial reason) for `goat-standup.sh` to run
with background jobs and `wait`, as it runs phase 12's waves now. The standup
parity gate compares the two avenues' detailed drawings from `--dry-run`, byte
for byte, in both modes. Built: `standup-dag.py --draw` reads `goat-standup.sh`'s
plan text and prints the drawing (`--graph main|detailed`, both modes), and the
parity gate compares the detailed drawing in both modes. Not built: `--schedule`.

## What users read

Each change that adds or changes an option carries its user text in the same
pull request:

- `goat tutor` (`crates/goat-cli/src/cmd/tutor.rs`): the stand-up lesson shows
  `--mode` and `--graph`, and says when to pick each mode. Sequential is for
  following a run or finding what went wrong. Maximum speed is for a run that is
  known to work.
- The goatbuilder book, `docs/reference/goatbuilder/`: `command-reference.md`,
  `10-sites.md`, `11-workflows.md`, `12-errors.md`, `15-speed.md`.
- The tutorials `docs/tutorials/00-goatlite.md` to `04-two-sovereigns.md`:
  wherever one runs `standup` or `join-node`, its expected output matches the
  new output, drawing included, and it names the options once.
- The gym modules under `ops/gym/` that run those commands.
- `--help` for every verb that takes the options.

## Machine-type builds (item 10 of #1569)

**Plain.** A machine build (`join-node`, every type) runs on the same graph
schema as a stand-up. It starts as a chain of its phases, and gains overlap one
proved edge at a time.

**Detail.**

- `ops/goatbuilder/join-node-dag.yaml` (`verb: join-node`) has one node per
  phase, each needing the one before; a node with an empty label is every step
  of its phase. `standup-dag.py --check` holds it to the schema (phases 1 to 15;
  the phase-12 wave rule is the stand-up's alone). Built.
- `join-node --mode sequential|max-speed` and `--graph main|detailed` take the
  stand-up's spelling; the drawing says the graph is a chain and maximum speed
  runs the order sequential does. Built.
- Per type, each phase declares what it writes, and each chain edge that is not a
  real dependency is removed in its own change, proved in the VM type harness
  (`ops/e2e/vm/types/`) in both modes: core and obs first, then federation
  boundary, simple boundary, goat-processors and the small-computer types. Not
  built; after the freeze. The first is phase 13 of the obs type, whose three
  plays (the baseline and disk encryption, the utility leg, the monitoring
  stack) run one after another today: which may run side by side, by each one's
  `writes:`; what each spends on package and image downloads, which the bundle
  removes; and a time budget for each.
- A type's services in phase 13 run side by side where each declares
  `writes:`; the type file's `services:` list is the source. Not built; after the
  freeze.
- Several machines of a site in one `join-node` run: `--and <node>=<address>`,
  repeated, beside `--node` and `--address`. Sequential mode (and a dry run)
  joins each machine whole, one after another. Maximum speed runs each machine
  as a leg on its own thread, each phase a `goatbuilder join-node` child of the
  binary with its output in `<state dir>/join-node-<site>-<node>-leg.log`, and
  a phase that writes what the machines share runs for one machine at a time:
  phase 10 (the site's mesh account, where the setup key is minted, and the
  checkout's mesh inventory and group_vars) and, for a core machine, phase 13
  (the founder's replication set). A failed leg stops at its phase; the others
  go on, and the run names each failed machine, its phase and its log. Built
  (`crates/goatbuilder/src/joinmany.rs`). Not run: the VM harness with two
  joiners in both modes.
- `goatbuilder image`'s numbered steps are declared in the same schema as a
  chain: its steps a person makes and its reboots keep it sequential, and it
  gains the drawing and the output levels. Not built.

## Order of work

Each step is one revertible pull request, with a test that fails without it:

1. This record.
2. The graph file for every phase, the checker, `--mode` and `--graph`, and the
   drawing. No new overlap: maximum speed overlaps exactly what runs side by
   side today (the legs, the pre-pull, phase 12's waves), and sequential runs
   all of it in line.
3. The scheduler, in both avenues: maximum speed runs any overlap the graph
   allows; one log per step; the record of passed steps and the resume that
   reads it.
4. The `writes:` declarations, one pull request per phase (phase 12's NetBird
   writers first, then phases 2 to 11 and 13 to 14), each with the checker's
   test over the recorded plans. A step left undeclared after this step names
   its reason in `serial:`, so no step is undeclared without one. Then one pull
   request for each new overlap between phases, each proved in the founder VM
   harness in both modes. The candidates in #1564, with their times from one timed run:
   the secrets and leaf certificates beside phase 2 (14 s), the public
   certificate after the front proxy (1 min 21 s), the relay-health box's
   enrolment beside the hosts' enrolment (1 min 03 s), and the router beside
   the workload-identity server (2 min 00 s). The relay tier is the leg of
   #1563, which converts to graph nodes in step 2.
5. `join-node` and `teardown` modes: the chain file, then the reversed walk.
   Built for `join-node`'s chain and `goatbuilder teardown`'s reversed walk.
6. The change of default, once three founder VM runs in a row pass in maximum
   speed. Built for `standup`.

## Not built

Everything in this record except phase 12's waves and the two existing legs. Not
designed here: a bound on concurrent steps below what the graph allows (the
maintainer's decision is that only the graph bounds it), and overlap across
two sites in one run.
