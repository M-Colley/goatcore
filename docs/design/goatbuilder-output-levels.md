# goatbuilder output levels: what a command shows while it runs

Status: built, 2026-12-07. **Built** (the second to fourth PRs below):
the four levels and `GOATBUILDER_LEVEL`, the run's log and its retention, the
failure block, quiet's table, debug's setting names for the project settings
and a run's inputs, the running line of a step that runs in the foreground,
with its usual time and its task, `--progress json`'s events, steps that
run side by side included, the `skipped` and `stopped` results, the steps of
`grow` and `image`, and the read-only verbs' child processes at verbose and
debug, and the running lines of steps that run at the same time (one block on
a terminal, each step's own line elsewhere, `step-running` with its `node` in
JSON), all unit- and fixture-tested, not measured on a host.
Tracking issue: #1562.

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
- With no `-q` and no `-v`, `GOATBUILDER_LEVEL` (`quiet`, `normal`, `verbose`
  or `debug`) sets the level, so a harness that keeps a run's output sets it
  once. A flag wins over it. Any other value stops the run before anything
  starts (GB-433).
- `RUST_LOG` still sets the trace filter when given. At debug, goatbuilder's
  own trace events are on (`goatbuilder=debug,warn`, today's `-v` filter).
- At verbose and debug the tools' output goes to stderr, in table mode too.
  Today the runner sends it to stdout in table mode, so a table and the tools'
  output no longer share a stream.
- Debug's setting names: **built** for the project's settings
  (`ops/goatbuilder/goatbuilder.yaml`'s `deploy.*` and the environment
  variables `crates/goatbuilder/src/settings.rs` reads) and for a run's inputs
  (`inputs.rs`, the list every run record keeps), each once, by name and source,
  never a value. The other reads (a site's group_vars, which the plays read
  themselves) are **not built**.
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
- A step the plan holds that does not run prints its heading and
  `skipped: <why>` (`deploy`'s verify step for a group it skips, a `federate`
  phase unchanged since it passed). A step that ends the run on purpose prints
  its heading and `stopped: <why>` (the operator step of `standup` and
  `federate`). **Built**.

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
  running line: the terminal is the child's until it exits. Its output is on
  the terminal at every level, quiet included, and is in no log, as today; its
  failure block has no `why` lines.
- At verbose and debug the tools' output is on the terminal, so the line is
  never redrawn there: a new `running` line prints every 30 seconds instead.
- Steps that run at the same time (the observability legs, the image pull, the
  phase-12 waves, and the parallel legs of #1563 and #1564) each have their own
  running line, named by the step's graph node or its step id, with the task
  its own log last names (**built**: `crates/goatbuilder/src/runner.rs`, a step
  started in the background with its own log; the line stops when the verb
  waits for the step or the run ends). On a terminal they are one block, one
  line per running step, in the order they started, the foreground step's
  among them; a line the run prints erases the block, prints, and draws the
  block again under it. Off a terminal, each prints its own line every 30
  seconds. In `--progress json`, each is a `step-running` event whose `node`
  names the step.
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

A line a step prints as `goatbuilder-owed: <text>` names work it left undone
without failing. It does not reach the running line either: the run record keeps
it (`owed[]` in [goatbuilder-legibility.md](goatbuilder-legibility.md)) and the
run's end prints it, whether the run waited for the step or started it in the
background.

A line a step prints as `goatbuilder-warning: <text>` is something a person
should know now that does not stop the step, such as a Spock peer that does not
answer before the phase that reads it. It is shown at normal as
`  warning: <text>` when it is read (at verbose the step's own line already
shows it), and it stays in the run's log.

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
- A command whose output goatbuilder reads rather than streams (a captured
  command) never put that output on the screen, so its failure shows only the
  lines the catalog matched, never its last lines.
- The resume line and the stop rows are the verb's own, as its report has them
  today.
- The log line names the run's log on every failure.

At quiet, the failure block is the whole of stderr. A failure at normal and at
quiet therefore reads the same, and a person who reruns with `-v` sees the same
block after the tools' output.

### No credential value

The output never carries a credential value, at any level and in no log
(#1586). Every line a child prints passes through one redaction
(`crates/goatbuilder/src/redact.rs`) before it reaches the terminal, the run's
`output.log` or a per-command log; a command's captured output reaches the
verb that asked for it unchanged, and its logs redacted. Two lists decide what
is withheld, and each value becomes `[credential withheld]`:

- the values the run itself knows to be secret: the service tokens a stand-up
  minted or loaded from the store, and the token it holds from the operator's
  environment;
- the shapes of the credentials goatcore's tools print: a NetBird setup key
  (an upper-case UUID, as `mgmt-host-bootstrap create-setup-key` mints it), a
  NetBird personal access token (`nbp_…`), a GitHub token (`ghp_…`, `gho_…`,
  `github_pat_…`), and a PEM private key, line by line or inside one line of
  Ansible's JSON. A lower-case UUID is an identifier and is kept.

A child's output is handled in whole lines, so a line shows when it ends. A
line a child leaves open (a prompt with no newline) shows when the child exits;
a program that prompts keeps the terminal instead (the interactive list).
A setup key reads `[setup key withheld: …]`, naming where to get one. A person
who needs it asks: `standup --show-setup-key` shows each key the run withheld
once, at the run's end, to a terminal only; off a terminal the flag is refused
(GB-434). Without the flag the key is never shown. Keeping the key in the
declared secret store instead is a follow-up. **Built**, and tested by `no_level_and_no_log_carries_a_credential_value`
(`crates/goatbuilder/tests/legibility.rs`): a phase prints a synthetic setup key,
and at `-q`, the default, `-v` and `-vv` it is on neither stream and in no log.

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
  (`$TMPDIR/goatbuilder-runs-<uid>/<id>/output.log`), so fixture runs and tests
  never write to the real state directory.

**Retention.** A run that writes a record (`run.json`) keeps its log beside the
record, and records are kept until the operator removes them, as today. A run
that writes no record (a dry run, a read-only verb, a `--mock` run) keeps only
the newest 20 such directories per verb; the oldest are removed when the next
run of that verb starts. Only a directory that holds `output.log` and nothing
else, written over an hour ago, is ever removed: a run that drives hosts has
per-command logs (`logs/`) before its record exists, so a run still going, or
one that was killed, is never pruned. No other verb's directory, and no link,
is touched. A `--mock` run's directory is per user
(`$TMPDIR/goatbuilder-runs-<uid>`), and one that is a link or another user's
holds no log.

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
| `graph` | `mode` (`sequential` or `max-speed`), `nodes` (each `id`, `phase`, `label`, `leg`, `serial`), `edges` (pairs of node ids). Once, after `run-start` and before the first step, from `standup` and `join-node` (goatbuilder-run-graph.md) |
| `step-start` | `step` (the step id: a phase number, `image-pull`, a leg's id), `node` (the graph node, for a step that runs beside others under one phase id), `name`, `usual_secs` (absent when unknown) |
| `step-running` | `step`, `elapsed_secs`, `task` (absent with no marker). Every 30 seconds while the step runs; a reader may ignore it |
| `step-finish` | `step`, `node` (as on its `step-start`), `name`, `secs`, `result`, `exit` (absent when the step started no command), `log` (the step's own log, when there is one); on a failure also `why` (the lines), `codes` (the matched catalog codes) and `fix` |
| `run-finish` | `exit`, `secs` (absent when the run was refused before it started); on a failure also `step` (the one that stopped the run); when the run ended on an error, `error` (its text) and `code` (its catalog code) instead of the human error lines |

- `result` is one of `ok`, `failed`, `not-converged`, `not-waited` (a step
  running in the background when the run stopped, which the run did not wait
  for; its log has its end), `skipped` (a step the plan holds that did not run,
  with its reason in `why`) and `stopped` (a step that ends the run on purpose,
  such as the operator step), each with its reason in `why` and no `exit`. A
  `stopped` step is not the run's failed step. `skipped` and `stopped` are
  **built**: `skipped` for `deploy`'s skipped verify steps and `federate`'s
  phases unchanged since they passed, `stopped` for the operator step of
  `standup` and `federate`.
- Steps run side by side in max-speed: phase 12's waves, the observability
  legs and the image pull start in the background. Each step's `step-finish`
  comes when the run waits for that step, keyed to it, with its own time and
  result; opening the next step does not end it. Phase 12's wave steps share
  the phase id `12`, so they carry `node`, their id in
  `ops/goatbuilder/standup-dag.yaml`, and a reader pairs `step-start` with
  `step-finish` by `step` and `node`.
- Within `v1`, fields are added and never removed or retyped, as for the
  `-o json` documents (goatbuilder-output.md, rule 1).
- The level still decides the log file's contents (always debug) and nothing
  else under `--progress json`: tool output never goes to stderr in JSON mode,
  only to the log.
- Every stderr line is one event that parses as JSON. A verb's own lines for a
  person (a deprecation note, `run record:`, `report written:`) go to the run's
  log. A refusal, the parser's included (GB-242), is the `run-finish` event,
  with its text in `error` and its code in `code`. `standup --show-setup-key`
  is refused under `--progress json` (GB-434), because the key goes to a
  terminal only and in no log.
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
  **Built** for `grow`: a real run's hand-over is three steps, `1` write the
  grown configuration, `2` hand the rendered files over (the renderer), `3`
  remove `goatlite.yaml`, and it writes a run record as the long-running verbs
  do; `--dry-run` writes none. A step done in this process, with no command,
  prints `ok: <what>` (`runner::done`); step 1 on a configuration an earlier run
  wrote prints `skipped`. **Built** for `image`: a real `image --step` is one
  of the builder's numbered steps, framed by the runner, and writes a run
  record; without a step, with `--check` or with `--dry-run` it only reads and
  writes none. A step whose proof already holds prints `skipped`; a person's
  step (the boot, the encryption, the Tang binding) prints `stopped` with what
  the person does. The builder's scripts that prompt are on
  `crates/goatbuilder/tests/legibility-interactive.txt`, so they keep the
  terminal at every level: `00-prerequisites.sh` asks with `read -p` on stderr,
  and the scripts run on the Pi over `ssh -t` (02 to 05) prompt for `sudo`'s
  password, and some with `read -p`, on `ssh`'s own output.
- `preflight`, `doctor`, `status` and `validate` run checks, not steps. Their
  child processes go through the runner outside a phase, as probes. At normal
  they print what they print today; at quiet their table keeps the verdict and
  the problems; at verbose and debug a probe's output and command show as for a
  step. **Built**: such a verb starts no run, so each child process it runs is
  a probe outside a run. The verb's `output.log` keeps its command as
  `[probe] $ <command>` and its captured output as `[probe] <line>`; verbose
  prints the captured output, indented, and debug prints `  $ <command>` before
  it. A command that streams its own output (`status` in the runner) keeps the
  terminal as before. Every line is redacted; the caller gets the output
  unchanged. Only these verbs' probes show: a dry run of a verb that drives
  hosts also starts no run, and its probes stay off stderr at every level, so
  `-o json` stdout and stderr together stay one JSON document (the parity
  gates read them so). For the same reason a read-only verb run with `-o json`
  or `-o yaml` writes its probes to its log alone, at every level.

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
| Harnesses that keep a run's output as evidence | **Built**: the ones that run goatbuilder on this machine export `GOATBUILDER_LEVEL=verbose` unless already set (`ops/e2e/hermetic.sh`, `rehearsal.sh`, `live-canary.sh`, `feeds-release.sh`, `runner-release.sh`, `pipe-release.sh`, `release-file.sh`, `ops/e2e/vm/run.sh`, `ops/federation-e2e/run.sh` and `live.sh`). The VM founder harness (`ops/e2e/vm/founder.sh`) starts goatbuilder on another machine over SSH, where that variable does not reach, so each of its goatbuilder commands passes `-v`: its step logs keep the phase headings and the tools' output. **Built**. |
| A value a step prints for the person to keep | Phase 6 prints the goatnet's single-use setup key through Ansible. The key is minted with `--usage 1`, the usage limit in the notice is the one `mgmt-host-bootstrap` reports for the row it stored, and a reported limit other than 1 stops the play before the key is shown (built; `tests/test_site_bootstrap_key_single_use.py`). It is withheld from every level and every log ("No credential value"); `--show-setup-key` shows it once at the run's end, on a terminal only. The goatlite tutorial's stand-up does not pass it, since an agent's terminal keeps a transcript; section 6 names the flag and the dashboard at the moment the key is needed. |
| `--help` | Every verb's help names `-q`, `-v`, `-vv` and `--progress`; `command-reference.md` is regenerated from it. |

## The PRs

Each is one revertible change with a test that fails without it, and carries its
help, book, tutorial and tutor text.

1. This record.
2. **Built.** The levels, the log file and the failure block: `progress.rs`;
   the runner prints through it; `-q`, the counted `-v`, `GOATBUILDER_LEVEL`;
   the run log and its retention; quiet's table for every verb; the harnesses
   on this machine set `GOATBUILDER_LEVEL=verbose`. Normal prints start and end
   lines only.
3. **Built.** The running line: the usual time from run records, the task
   markers, the terminal and non-terminal forms, and the lines of steps that
   run at the same time.
4. **Built.** `--progress json` and its schema, with its own `step-finish` for
   each step run in the background, and only events on stderr.
5. The verbs without phases today: `grow` and `image` move to `runner::phase`,
   and the read-only verbs' child processes print as probes at verbose and debug.
   **Built** for `grow`, `image` and the read-only verbs' probes.
   (Quiet's table for every verb came with PR 2.)

When a PR lands, the part of this record it builds moves from **designed** to
**built**, and this record's status line says so.

## Reverting

Each PR reverts alone. Reverting PR 2 restores today's frame and stream, and
the flags it added are gone; PRs 3 to 5 revert with it, as each prints through
the module PR 2 adds.
