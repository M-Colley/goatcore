# goatbuilder output levels: what a command shows while it runs

Status: designed, 2026-11-29. Every part below is **designed** and
**not built**. Tracking issue: #1562.

| Related | |
|---|---|
| Output standard | [goatbuilder-output.md](goatbuilder-output.md): the final result, its table and its `-o json` document. This record covers what a command prints *while it runs*. |
| The runner | [goatbuilder-legibility.md](goatbuilder-legibility.md) §"The runner" and §"Run record": the one door every child process goes through, its frame, its per-command logs and `run.json`. |
| Phase catalog | `ops/phases/catalog.yaml`: the name and purpose a step prints. |
| Error catalog | `ops/errors/catalog.yaml` and `goatbuilder explain`: the fix a failure prints. |

## The problem

A long `goatbuilder` command prints a lot and still leaves the person unsure
whether it is working.

- `standup`, `join-node` and every other verb that drives hosts print a frame
  for each step through the runner (`crates/goatbuilder/src/runner.rs`):
  `Phase 5 · <name>`, the command, then `ok in <n>s`. Between the first lines
  and the last, the runner copies the full output of the playbooks underneath to
  stderr, unfiltered.
- A step that runs for minutes prints nothing of its own until it ends. A step
  of 8 minutes and a hang look the same, unless the person reads ansible's
  stream and knows what it should say.
- `-v` adds goatbuilder's own trace events, mostly the external commands it
  starts. There is no quiet level, no debug flag (only `RUST_LOG`), and no level
  between "everything the tools print" and nothing.
- `-o table|json|yaml` shapes the final result only. A program cannot follow a
  run step by step.
- Only verbs that write a run record keep a log (`<state>/runs/<id>/logs/`, one
  file per command). A dry run, a read-only verb or a `--mock` run keeps none.

## What changes

One module, `crates/goatbuilder/src/progress.rs`, owns what every verb prints
while it runs. The runner calls it for every step and every child process; a
verb never prints progress itself. Every verb takes the same flags.

### The four levels

| Level | Flag | stderr shows |
|---|---|---|
| Quiet | `-q`, `--quiet` | Failures, and nothing else. The final verdict is on stdout. |
| Normal | none (the default) | One line when a step starts, one line when it ends with its time. While a step runs longer than 30 seconds, a running line: the elapsed time, the step's usual time when known, and its current task. |
| Verbose | `-v` | Normal, plus the full output of the tools underneath, as the runner streams it today. |
| Debug | `-vv` | Verbose, plus every command goatbuilder runs (the line, the host, its log) and the name and source of each setting it reads. |

- `-v` and `-vv` are one counted flag (`-v -v` is `-vv`; a third `v` is still
  debug). `-q` with `-v` is a usage error (GB-242, as every clap refusal).
- `RUST_LOG` still sets the trace filter when given. At debug, goatbuilder's
  own trace events are on (`goatbuilder=debug,warn`, today's `-v` filter).
- The level never changes stdout in `-o json` or `-o yaml`. It never changes an
  exit code.
- The level changes the table on stdout only at quiet: the table keeps the
  verdict line and every row that did not pass, so a script that greps a table
  at `-q` sees only what needs a person.

`-v` changes meaning. Today it shows the commands goatbuilder runs; under this
design those are debug (`-vv`), and `-v` shows the tools' output, which today is
the default. The changelog entry of the PR that builds the levels says so, with
the new flag for each old use.

### The lines at normal

A step's start line is its heading, as the runner prints it today, with its
usual time when one is known:

```text
log ~/.goat/state/runs/20261129T101500Z-standup-4242/output.log
Phase 1 · gates
  ok in 41s
Phase 2 · baseline: host baseline, then LUKS on the data disk   (usually 7m50s)
  running 4m30s of usually 7m50s · TASK [goat-baseline : install base packages]
  ok in 7m58s
```

- The first line names the run's log (below). It prints before any step.
- `ok in <time>` ends a step that passed; `not converged (exit 3) in <time>`
  ends one that is waiting (C10), as today.
- A step outside a phase (a probe: the fresh-source check, a `git` read) prints
  nothing when it passes, as today.

**The running line.** While a step runs past 30 seconds, one line says it is
alive:

- On a terminal, the line is drawn once and redrawn in place each second (the
  elapsed time) and whenever the current task changes. It is erased when the
  step ends, so the step leaves two lines behind: its heading and its result.
  There is no spinner.
- When stderr is not a terminal (a pipe, a file, CI), nothing is redrawn. A new
  `running` line is printed every 30 seconds, so a log read later still shows
  the step was alive and what it was doing.
- A child that keeps the terminal (a program on
  `crates/goatbuilder/tests/legibility-interactive.txt`, or `GOATBUILDER_CHILD_TTY=1`) gets no
  running line: the terminal is the child's until it exits.
- Steps that run at the same time (the observability legs, the image pull, the
  phase-12 waves, and the parallel legs of #1563 and #1564) each have their own
  running line. On a terminal they are one block, one line per running step, in
  the order they started. Off a terminal, each prints its own line every 30
  seconds.
- The line is cut to fit 80 columns: the task is shortened from its end, never
  the time.

**The usual time** is the median duration of the same step (the same verb, the
same step id and name) in the newest five run records on this machine whose step
passed (`<state>/runs/*/run.json`, its `phases`). With no such record, the line
says no usual time. When the elapsed time passes the usual time by half again,
the line says `longer than usual` after the time. A usual time is a hint from
this machine's history, not a limit: it never stops a step.

**The current task** comes only from markers the runner can trust, never from an
arbitrary line of output:

- ansible's own headings, `PLAY [<name>]` and `TASK [<role> : <name>]`;
- a line a goatcore script prints on purpose to name its step,
  `goatbuilder-task: <text>`.

Any other output never reaches the running line. A tool's last line may hold a
value that must not be on the screen (a phase prints a setup key, for one), and
at normal the person did not ask to see tool output. With no marker yet, the
line has the elapsed time alone.

### A failure prints the same at every level

When a step fails, every level prints the same block on stderr, after whatever
that level printed before it:

```text
Phase 5 · mgmt-stack: site-bootstrap up to the account seed
  FAILED: exit 2 in 3m12s
  why:
    fatal: [alpha-core-a]: FAILED! => {"msg": "Missing sudo password"}
  GB-331: a standup phase failed
  X-ANSIBLE-002: sudo on the host wants a password
    fix: run ops/ansible/mgmt-host-baseline.yml against the host once
  resume: goatbuilder standup zagros --site alpha --from 5
  log ~/.goat/state/runs/20261129T101500Z-standup-4242/output.log
```

- `why` holds the lines of the step's output that matched an error-catalog
  pattern (`goat_errors::interpret`, the evidence of each hit), at most 10. With
  no match, it holds the step's last 15 lines of output. At verbose the person
  has seen those lines scroll by; they print again so the block reads alone.
- Each catalog entry the output matched prints its code, title and first fix,
  as `goatbuilder explain` prints them; `goatbuilder explain <code>` prints the
  whole entry.
- The resume line and the stop rows are the verb's own, as its report has them
  today.
- The log line names the run's log on every failure.

At quiet, the failure block is the whole of stderr. A failure at normal and at
quiet therefore reads the same, and a person who reruns with `-v` sees the same
block after the tools' output.

### The log file

Every run of a verb in scope writes its whole output to one file:

```text
<state>/runs/<id>/output.log
```

- `<state>` is the declared `deploy.state_dir` (default `~/.goat/state`), as for
  run records. `<id>` is the run record's id, `<UTC time>-<verb>-<pid>`.
- The file holds everything at debug, whatever the level on screen: each step's
  heading and result, every command and the setting names read, the tools' full
  output, and the failure block. Each line of a tool's output is prefixed with
  its step id, so the parallel steps' lines stay readable.
- The per-command logs under `logs/` stay as they are (the run record names
  them), and the failure block names the step's own log beside the run's log.
- The directory is made `0700` and the file `0600`: tool output can hold a value
  that must stay on this machine, as the per-command logs can today.
- The path prints at the start of every run that has steps, and in every failure
  block. A verb with no steps (`validate`, a `status` that finds nothing wrong)
  prints it only on a failure.
- A `--mock` run writes its log under the system's temporary directory
  (`$TMPDIR/goatbuilder-runs/<id>/output.log`), so fixture runs and tests never
  write to the real state directory.

**Retention.** A run that writes a record (`run.json`) keeps its log beside the
record, and records are kept until the operator removes them, as today. A run
that writes no record (a dry run, a read-only verb, a `--mock` run) keeps only
the newest 20 such directories per verb; the oldest are removed when the next
run of that verb starts. No other run's directory is ever touched.

### Progress for a program: `--progress json`

`--progress json` replaces the human lines on stderr with one JSON object per
line. Results stay on stdout, so `-o json --progress json` gives a program the
document on stdout and the events on stderr. `--progress text` is the default.

Every event carries `schema` and `event`:

```json
{"schema":"goatbuilder.progress/v1","event":"run-start","at":"2026-11-29T10:15:00Z","run":"20261129T101500Z-standup-4242","verb":"standup","log":"/home/op/.goat/state/runs/20261129T101500Z-standup-4242/output.log"}
{"schema":"goatbuilder.progress/v1","event":"step-start","at":"2026-11-29T10:15:02Z","step":"2","name":"baseline","usual_secs":470}
{"schema":"goatbuilder.progress/v1","event":"step-running","at":"2026-11-29T10:15:32Z","step":"2","elapsed_secs":30,"task":"TASK [goat-baseline : install base packages]"}
{"schema":"goatbuilder.progress/v1","event":"step-finish","at":"2026-11-29T10:23:00Z","step":"2","name":"baseline","secs":478.2,"result":"ok","exit":0,"log":"/home/op/.goat/state/runs/20261129T101500Z-standup-4242/logs/004-2.log"}
{"schema":"goatbuilder.progress/v1","event":"run-finish","at":"2026-11-29T11:02:40Z","exit":0,"secs":2860.1}
```

| Event | Fields besides `schema`, `event`, `at` |
|---|---|
| `run-start` | `run`, `verb`, `log` |
| `step-start` | `step` (the step id: a phase number, `image-pull`, a leg's id), `name`, `usual_secs` (absent when unknown) |
| `step-running` | `step`, `elapsed_secs`, `task` (absent with no marker). Every 30 seconds while the step runs; a reader may ignore it |
| `step-finish` | `step`, `name`, `secs`, `result`, `exit` (absent when the step started no command), `log` (the step's own log, when there is one); on a failure also `why` (the lines), `codes` (the matched catalog codes) and `fix` |
| `run-finish` | `exit`, `secs`; on a failure also `step` (the one that stopped the run) |

- `result` is one of `ok`, `failed`, `not-converged`, `skipped` (a step the plan
  holds that did not run, with its reason in `why`) and `stopped` (a step that
  ends the run on purpose, such as the operator step).
- Within `v1`, fields are added and never removed or retyped, as for the
  `-o json` documents (goatbuilder-output.md, rule 1).
- The level still decides the log file's contents (always debug) and nothing
  else under `--progress json`: tool output never goes to stderr in JSON mode,
  only to the log.
- When the step ids of #1564's declared graph land, `step` is the graph's node
  id, so a program can join events to the graph.

### Where it applies

Every verb in the issue's scope takes `-q`, `-v`, `-vv` and `--progress`:
`standup`, `join-node`, `teardown`, `deploy`, `release`, `rollback`,
`fastlane`, `federate`, `grow`, `image`, `preflight`, `doctor`, `status`,
`validate`. The flags are global, as `-o` and `-v` are today, so the other verbs
accept them too.

- Verbs that drive hosts (`standup`, `join-node`, `teardown`, `deploy`,
  `release`, `rollback`, `fastlane`, `federate`, and `apply` and `assay`, which
  the runner already frames) have steps: the runner's phases.
- `grow` and `image` have steps of their own (`image`'s numbered stages; `grow`'s
  plan). Each moves to `runner::phase`, so they print through the same module.
- `preflight`, `doctor`, `status` and `validate` run checks, not steps. Their
  child processes go through the runner outside a phase, as probes. At normal
  they print what they print today; at quiet their table keeps the verdict and
  the problems; at verbose and debug a probe's output and command show as for a
  step.

### Not in scope

- `goat` (the operator CLI in `crates/goat-cli`) has its own `-v`. It does not
  change here.
- What a step does, and the order of steps. #1563 and #1564 change the order and
  the concurrency; this record only says how concurrent steps print.
- The ASCII graph #1564 prints at the start of a run. It prints at normal and
  above, not at quiet, and goes to the log at every level.

## How the tests and the documents move

| What reads today's output | How it moves |
|---|---|
| `-o json` and `-o yaml` documents, the golden plans (`crates/goatbuilder/tests/fixtures/full-plans.golden.json`, `target-type-plans.golden.json`), the parity gates (`ops/goatbuilder/parity-*.sh`) | Unchanged. The level never touches stdout in a machine format. A test runs the corpus at each level and holds the documents byte for byte equal. |
| The runner's frame tests (`runner.rs` unit tests, `crates/goatbuilder/tests/legibility.rs`) | Rewritten for the normal frame; the legibility check that the frame prints before the child's output runs at `-v`, where the output is on screen, and at normal reads the order from `output.log`. |
| `crates/goatbuilder/tests/output_standard.rs` | Gains the levels: stdout at normal, verbose and debug is the same; quiet's table is the verdict and the problems; `--progress json` lines each parse and carry `goatbuilder.progress/v1`; no running line and no carriage return when stderr is not a terminal. |
| The tutorials (`docs/tutorials/00-goatlite.md` to `04-two-sovereigns.md`) | Their "what you see" text quotes tool output (`failed=0`, `OK: ...`) that normal no longer shows. Each such line moves to what normal prints, and each tutorial names the levels once, where it first runs `standup` or `join-node`. |
| The goatbuilder book (`docs/reference/goatbuilder/`): `command-reference.md` (generated by `goatbuilder docs --markdown`), `10-sites.md`, `11-workflows.md`, `12-errors.md`, `15-speed.md` | The flags, the levels, the log file and its retention, and the failure block, in the PR that builds each. `15-speed.md` gains the running line's usual time. |
| The tutor | The stand-up lesson is in goatbuilder's own tutor (`crates/goatbuilder/src/tutor.rs`), which the issue's comment names through `goat tutor`: `goat`'s tutor (`crates/goat-cli/src/cmd/tutor.rs`) has no stand-up lesson. The goatbuilder lesson shows the levels and when to pick each, and its translations are regenerated. |
| The gym modules | They live in goatstuff (ADR 1132). A goatstuff PR moves any module that runs `standup` or `join-node`, after the goatcore PR that changes the default lands. |
| Harnesses that keep a run's output as evidence (`ops/e2e/hermetic.sh`, `ops/e2e/rehearsal.sh`, the VM harness) | They pass `-v`, so their logs keep the full stream, and record the run's `output.log` path. Changed in the PR that makes normal the default. |
| `--help` | Every verb's help names `-q`, `-v`, `-vv` and `--progress`; `command-reference.md` is regenerated from it. |

## The PRs

Each is one revertible change with a test that fails without it, and carries its
help, book, tutorial and tutor text.

1. This record.
2. The levels, the log file and the failure block: `progress.rs`; the runner
   prints through it; `-q`, the counted `-v`; the run log and its retention;
   the harnesses pass `-v`. Normal prints start and end lines only.
3. The running line: the usual time from run records, the task markers, the
   terminal and non-terminal forms, concurrent steps.
4. `--progress json` and its schema.
5. The verbs without phases today: `grow` and `image` move to `runner::phase`;
   quiet's table for `preflight`, `doctor`, `status` and `validate`.

When a PR lands, the part of this record it builds moves from **designed** to
**built**, and this record's status line says so.

## Reverting

Each PR reverts alone. Reverting PR 2 restores today's frame and stream, and
the flags it added are gone; PRs 3 to 5 revert with it, as each prints through
the module PR 2 adds.
