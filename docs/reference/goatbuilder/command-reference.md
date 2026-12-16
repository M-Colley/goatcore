# goatbuilder — command reference

_Generated from the `goatbuilder` command tree — always in sync with what the binary does. Regenerate with `goatbuilder docs --markdown`._

## `goatbuilder`

Build and ship a goat environment: declare, converge, verify — under one deploy contract

**Options**

| Flag | Description | Default |
|---|---|---|
| `--output, -o <OUTPUT>` | Output format: a table for a person; JSON or YAML for a program | `table` |
| `--repo, -C <REPO>` | The repository root. Defaults to the checkout this binary is run in |  |
| `--yes` | Confirm a declarative verb without prompting (for automation) |  |
| `--frozen` | Refuse any run that would need to fast-forward the checkout (strict C3) |  |
| `--offline` | An islanded site: do not fetch the trunk; judge the checkout against the cached one, and record the run as offline (C3; ops/scripts/fresh-source.sh) |  |
| `--mock <MOCK>` | Run against a fixture directory instead of hosts: no registry, no transport, deterministic (goatbuilder-conformance.md §"The fixture") |  |
| `--lang <LANG>` | Language for help and error explanations (a tag such as fr, uk, de); output a pipeline reads stays English. Default: the OS locale |  |
| `--color <COLOR>` | Color the table's ok/FAIL glyph and verdict (auto\|always\|never). `auto` colors only a terminal; NO_COLOR and CLICOLOR_FORCE override. JSON and YAML are never colored | `auto` |
| `--verbose, -v` | Show more while a command runs, on stderr: -v adds the full output of the tools underneath (ansible, the scripts), -vv also every command run and the name and source of each setting and input it reads, never a value. The default shows one line per step. The whole output always goes to the run's log, output.log, whose path prints at the start of a run with steps and on any failure. -o json\|yaml stays a clean document at every level. RUST_LOG still sets the trace filter |  |
| `--quiet, -q` | Show only failures on stderr, and only the verdict and the problems in the table. Each failure prints in full, as at every level |  |
| `--progress <PROGRESS>` | How progress reaches stderr: text for a person, or json, one event per line (goatbuilder.progress/v1: run-start, graph, step-start, step-running, step-finish, run-finish) for a program, with the tools' output in the run's log only. Results stay on stdout either way | `text` |
| `--timeout <TIMEOUT>` | Seconds to bound the connect/reach phase before failing fast — the one phase that can block on an unreachable host (`update`'s fetch of the served version). Does NOT cap a play's own run or the binary download (stall-bounded). Also reads GOATBUILDER_TIMEOUT |  |

**Subcommands**

- [`goatbuilder validate`](#goatbuilder-validate) — Check a config against the versioned schema and the cross-field rules, offline
- [`goatbuilder doctor`](#goatbuilder-doctor) — Probe what a run needs before anything is cut: deps, checkout freshness, each environment's transport, and that every component's playbook resolves to a definite target mode
- [`goatbuilder image`](#goatbuilder-image) — Build a model's golden path one proven step at a time (rpi5: ops/rpi-base-image)
- [`goatbuilder status`](#goatbuilder-status) — Declared against recorded, per machine: converged, pending or unknown (C7, C8). Reads only. Exit 3 while any machine is not converged
- [`goatbuilder deploy`](#goatbuilder-deploy) — Put the pin main declares onto one environment and prove it: resolve the component and the environment's groups from the pins, the play and its target mode, every secret the play templates, the transport; run the play through ansible-preflight; read the deploy ledger back from every host and call it done only when the newest row names the declared digest with action=deploy (C7). On a fixture (`--mock`) the scripted converger stands in for the hosts
- [`goatbuilder preflight`](#goatbuilder-preflight) — Before a rollout, the readiness and reversibility readout (ADR 1211): three facts — State (stateless \| stateful), Rollback (pin-revert \| restore-required \| none) and Scope (single \| coupled) — declared per component and FAIL-CLOSED when undeclared, with the readiness half the other verbs prove (ref pullable, pins --check, the secrets gate, fresh source, the declared end state) and a validation of the rollback fact (rollback --dry-run for pin-revert, the retention window for restore-required). `deploy` runs it first; honesty-graded, never a false green. Reads only; exit 3 when not clean
- [`goatbuilder release`](#goatbuilder-release) — Take a release candidate from a tag on main through the dev goatnet's live validation to the preprod rung (ADR 1173); after the soak, with `--from prod`, graduate it, fold it into fleet:, deploy prod and re-verify every rung. Replaces ops/scripts/rc.sh step for step
- [`goatbuilder rollback`](#goatbuilder-rollback) — Roll a deployed component back to its N-th most recent ref, by artifact type, reading the on-host ledger as the source of truth (ADR 1060). Replaces ops/scripts/rollback.sh: exit 3 refused unsafe (data, cert, forward-only, reversible:false), 4 guided (config, acl)
- [`goatbuilder fastlane`](#goatbuilder-fastlane) — One command from a merged commit to every goatnet (ADR 1127): the deliberate exception to the ladder. Replaces ops/scripts/fastlane.sh step for step; refuses an unpinned digest or an open graduation set, and runs the deploys through this binary
- [`goatbuilder mitigate`](#goatbuilder-mitigate) — The switch that takes one component off the network while its fix is built (ADR 1340 decision 2). `--list`: every component's mitigation stanza from fleet-pins.yaml, its exposure, its switch and what the switch breaks. Reads only. Throwing and lifting a switch are designed, not built
- [`goatbuilder standup`](#goatbuilder-standup) — A site from nothing to verified: the standup's phases in the doctrine's order with a fail-closed gate at each end, the observability host as a parallel leg, the rescue classes and the cross-goatnet surfaces last (ADR 1183). Replaces ops/scripts/goat-standup.sh step for step. On a fixture (`--mock`) every component of every class is converged by the scripted converger and the declared → verified time is the one-hour goatnet's measure
- [`goatbuilder teardown`](#goatbuilder-teardown) — A site from verified to nothing — standup's mirror, records kept (a burn-down appends teardown rows, never erases). On a fixture (`--mock`) it rehearses the burn-down in reverse phase order; on real hosts it prints the order and refuses to execute until each phase declares its teardown play (docs/design/goatbuilder-speed.md)
- [`goatbuilder join-node`](#goatbuilder-join-node) — One more machine of a class at a live site, declared → converged → verified: the node-addition sequence of docs/tutorials/02-first-federated-node.md as numbered phases with its gates (reach, key, repo work first, baseline, kernel WireGuard before and after enrolment, the kernel ACL plane as the enrolment gate, the class's converge, acceptance)
- [`goatbuilder admit-site`](#goatbuilder-admit-site) — At the goatnet's hub, admit a site to join (ADR 1205 D9, ADR 1309): writes an admit_site directive into the hub's ledger, which every site's spock-hub-directives timer applies. join-node (phase 0) and the Spock wiring refuse a site the hub has not admitted (GB-646). The hub is the one the site's group_vars name (goatnet_hub_site); `--dry-run` prints the play it would run and writes nothing
- [`goatbuilder restore-check`](#goatbuilder-restore-check) — The data-only check on a restore in an eviction rebuild (ADR 1319 decision 9): walks a restored directory, or one file, and refuses executables and scripts, private keys and certificates, SSH keys and authorized_keys, container images and archives it cannot look inside, systemd units, cron entries, links and setuid files, naming each path (GB-674). gzip is read through. With --kind postgres, a pg_dump archive holding anything but tables and their rows, or rows of an identity table, is refused. Reads only
- [`goatbuilder extract`](#goatbuilder-extract) — One site's people, machines and processes as a signed extract, the only thing a rebuilt site carries over (ADR 1237 D1/D2): read at the hub in one read-only transaction per store, written as <site>-<UTC time>.extract.json (goat-site-extract/v1) and signed with the signer's hardware key, who must be on goatnet_rebuild_approvers (GB-652). Refused while any live mesh peer has no provenance row naming its site (GB-651). Beside it, <site>-<UTC time>.drift.json (goat-site-drift/v1), signed the same way, lists every NetBird setting the configuration does not declare; nothing applies it (ADR 1319 decision 5)
- [`goatbuilder endpoint-evidence`](#goatbuilder-endpoint-evidence) — The evidence a machine needs before it re-enrols in an eviction rebuild (ADR 1319 decision 6): `verify` gives each signed goat-endpoint-evidence/v1 record its verdict, accepted or held (GB-676). Reads only
- [`goatbuilder rebuild-check`](#goatbuilder-rebuild-check) — The root-of-trust check an eviction rebuild passes before the first site is burnt down (ADR 1319 decision 8): the release, images, configuration commits, approvers' keys, offline CA and administrative workstation, each PASS, FAIL or NOT BUILT. Exit 0 only when every row passes; otherwise refused, naming each row (GB-673). A hygiene rebuild needs no such check. Reads only
- [`goatbuilder import`](#goatbuilder-import) — Comb a rebuilt site's extract (ADR 1237 D3/D4): verify its signature and that it is this goatnet's, this site's and the hub's (GB-675), sort each person, machine and process into a tier, run the machine checks the extract can answer and list its indicators of concern, then write the signed validation record <site>-<UTC time>.validation.json (goat-rebuild-validation/v1). The hub's copy of each element is read (still enrolled, not revoked) unless --offline. Report-only: nothing is held or released
- [`goatbuilder bundle`](#goatbuilder-bundle) — Build a site's bundle (ADR 1277, docs/design/site-bundle.md): every image the site's pins name, copied by digest with crane into one OCI layout, and a manifest of every item, for a stand-up that downloads nothing. With --ubuntu, a partial mirror of that release's archive holding the site's packages and their dependencies. Each file the roles download with a declared digest, fetched into bin/<sha256> and checked
- [`goatbuilder grow`](#goatbuilder-grow) — Hand a goatlite over to the full preset (gate row G1): goatlite.yaml grown into ops/goatbuilder/goatbuilder.yaml with the same values, the generated headers taken off the files its render wrote, and goatlite.yaml removed. Shows the difference first; --dry-run stops there
- [`goatbuilder obs-targets`](#goatbuilder-obs-targets) — A site's obs_scrape_targets written from the LAN addresses the inventory declares for its core machines (ADR 1326 decision 8): group_vars/<obs group>/scrape-targets.yml, the one file of the obs group that sets the list. `--check` compares and exits 1 on a difference
- [`goatbuilder federate`](#goatbuilder-federate) — A sovereign peering declared, converged and verified (ADR 1157): our half measured, the packages exchanged through the peering directory, one agreement composed and verified, the leaves minted from it, the rules rendered by the one writer, the edge deployed, the transport the agreement chose opened, acceptance in all four tiers. Replaces ops/scripts/peering-standup.sh step for step
- [`goatbuilder pins`](#goatbuilder-pins) — ONE resolution pass with TWO renderings: every listed member's group_vars pins.yml and every listed goatnet's IntentV1 artifact, from ops/pins/fleet-pins.yaml. Replaces ops/pins/generate-pins.py byte for byte. `--check` validates, regenerates and refuses drift, an unsigned or tampered intent, and a governed pin defined outside pins.yml (exit 1)
- [`goatbuilder promote`](#goatbuilder-promote) — Guide and observe release graduation across the goatnet ladder (ADR 1120, 1125): status, open a candidate, graduate, graduate a set, the hotfix path, review, readiness, abandon, check. Replaces ops/release/graduate.py step for step. Nothing here graduates by itself: a mutation runs only when invoked, prints what it did, and asks for --yes without a terminal (C10, ADR 1177)
- [`goatbuilder lock`](#goatbuilder-lock) — One holder changes a goatnet at a time (ADR 1294). `lock take <env> --purpose TEXT --for 4h`, `lock release <env>`, `lock status [<env>]`, `lock break <env> --reason TEXT`, `lock check <env>`. The record is on the overlay's `goatnet-locks` branch; join-node, standup, deploy and ansible-preflight refuse a goatnet another holder has locked (GB-510), and refuse when the lock cannot be read (GB-517)
- [`goatbuilder migrate`](#goatbuilder-migrate) — A goatnet's state moved to a new shape, site by site, in one command. `migrate admin-stores <env>`: the admin stores into the one database `goat_admin` (ADR 1296) through drive.sh, the services' deploys and their health; stops at the first site that fails and prints its rollback; a re-run skips finished sites; prints each site's portal and console downtime, and `--drill` writes it into the drill record
- [`goatbuilder explain`](#goatbuilder-explain) — Interpret an error: a code (`GB-007`, `X-SSH-001`, `E_OFF_MESH`), or any error text — this binary's own, or a tool's words it carried (ansible, ssh, op, aws, git, gh, cosign, docker, netbird). Prints what happened, why, what to do and where to read more; `-` reads the text from stdin
- [`goatbuilder tutor`](#goatbuilder-tutor) — Lessons, vimtutor-style: each names the exact command to run against a throwaway copy of a fixture (or, read-only, against this checkout), then checks what that command actually did — its exit and its rows — before the next unlocks. `tutor` shows the lesson you are on and marks it done when your runs satisfy it; `tutor <n>`, `--list`, `--reset`
- [`goatbuilder secrets`](#goatbuilder-secrets) — The declared secrets posture (ADR 1204): which store is in force (1password, openbao, sops, git-crypt, env-file, env), what is available, how to supply what is missing, and the store's own checks. `init --env <goatnet>` writes the zero-SaaS quickstart's env file: a strong random value for every variable the goatnet's plays template, 0600, gitignored, never rotating a value already there. Same module as ops/scripts/with-secrets
- [`goatbuilder verify`](#goatbuilder-verify) — Read every host's newest deploy-ledger row for one component and say whether it names the ref main declares (C7). Reads only; exit 3 while any host is pending or unknown. The same check `deploy --verify-only` runs
- [`goatbuilder diff`](#goatbuilder-diff) — What is different from main right now (C8): main's declared ref against each host's newest ledger row, for one component or, without one, every component of the environment, read in one pass per member group. Reads only; exit 3 on any drift or unreadable host
- [`goatbuilder runs`](#goatbuilder-runs) — The runs this machine recorded, newest first: one row per run, with its id, verb, exit code, number of commands and arguments. Each run of a verb that drives hosts leaves a record at <state>/runs/<id>/run.json, kept until you remove it. Reads only
- [`goatbuilder show`](#goatbuilder-show) — One recorded run, phase by phase and command by command, each with its exit code and log, then its inputs with their sources. `-o json` prints the record itself. Reads only
- [`goatbuilder history`](#goatbuilder-history) — The deploy ledger as a timeline, newest first, on every host of the environment (C8): one row per record, with the machine, the time, the action (deploy or rollback) and the version. Each record's prior version and the operator who ran it are in `-o json`. Reads only
- [`goatbuilder plan`](#goatbuilder-plan) — Write what a declarative verb would do to a plan file for review: the declared refs, the play and target, the ledger, main's commit, the transport (deploy); the artifact type and the target ref (rollback). Touches no host's state. Run it as reviewed with `apply`
- [`goatbuilder apply`](#goatbuilder-apply) — Run exactly a reviewed plan. Refuses (exit 1, naming what moved) when main's declaration, the pins commit, the play or the rollback target moved since the plan was written; a changed transport is reported, not refused
- [`goatbuilder adopt`](#goatbuilder-adopt) — Declare what an environment already runs: read every host's ledgers and propose a pins deviation for each component whose running ref differs from main's declaration. A report by default; with --yes the edits are written into a fresh worktree of main for review. Never deploys
- [`goatbuilder assay`](#goatbuilder-assay) — Check that a goatnet was built correctly, layer by layer: every acceptance check that applies to the site, including the checks an operator runs with the goat CLI. The standup's acceptance phase as its own command. Reads only; exit 3 while any check fails or cannot answer
- [`goatbuilder endstate`](#goatbuilder-endstate) — Check that a goatnet is in its declared end state: every service its own declarations say it runs is deployed, running, healthy and doing its job, with its zero-trust edges wired, and nothing runs that it does not declare. Reads only; exit 3 while anything is off
- [`goatbuilder survey`](#goatbuilder-survey) — How consistent the software is inside each goatnet and across the ladder's goatnets, read in one parallel pass. Reads only
- [`goatbuilder labels`](#goatbuilder-labels) — Write the label sheet of a site's machines (ADR 1282), from the inventory. Reads the inventory only
- [`goatbuilder update`](#goatbuilder-update) — Replace this binary with the release its goatnet serves at `get.<site>.<zone>/goatbuilder/`: the download is checked against its `.sha256` and the signed `SHA256SUMS` before anything is touched, and the swap is atomic. Already current: one row, exit 0. `--check` reads only (exit 3 when behind). The surface: `GOATBUILDER_UPDATE_URL`, else `--site` from its group_vars, else the one the last update used
- [`goatbuilder completion`](#goatbuilder-completion) — Print a shell completion script to stdout (`goatbuilder completion zsh >> ~/.zshrc`). For live candidates a static script cannot know — the sites, components and goatnets this checkout declares — wire a hook to `goatbuilder _complete` (see the generated script's header)
- [`goatbuilder docs`](#goatbuilder-docs) — The command reference: `goatbuilder docs` points at it; `--markdown` emits the whole thing, walked from the live command tree so it can never drift from `--help`

## `goatbuilder validate`

Check a config against the versioned schema and the cross-field rules, offline

**Arguments**

| Argument | Description |
|---|---|
| `<CONFIG>` | The config file. Defaults to ops/goatbuilder/goatbuilder.yaml under the repo, or goatlite.yaml at its root when the checkout has no config of its own |

## `goatbuilder doctor`

Probe what a run needs before anything is cut: deps, checkout freshness, each environment's transport, and that every component's playbook resolves to a definite target mode

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | Limit the environment checks to one environment |  |
| `--site <SITE>` | Also scan every input a standup of this site will reach (role asserts, `\| mandatory`, the secrets its plays template) and list each one that is missing, all at once, before any host is touched |  |
| `--all` | Print every check, not only the problems. `-o json` always has them all |  |
| `--credentials` | Check the stored credentials as well: the AWS profile, and whether a 1Password session is open. Either can prompt you (a Keychain or biometric prompt, or a wait on a passphrase), so a plain run reads only what is declared on this machine and prompts for nothing |  |
| `--browser-tests` | Require the browser tests' toolchain (the console's Playwright suite the release's live rows run). Without this flag a missing toolchain is a note, not a failure |  |
| `--target <TARGET>` | Check the site's machines of one target type (ops/goatbuilder/targets/) instead: the platform family each declares, and that the type's plays are in this tree. Reads only; reaches no host. Needs --site |  |
| `--node <NODE>` | With --target: check this machine alone, by its inventory name |  |
| `--live` | With --target: also read each machine over Ansible and check the end state its type declares (a network tap's), and, as root, that of each machine of the small-computer family against what its model delivers. It changes nothing |  |

## `goatbuilder image`

Build a model's golden path one proven step at a time (rpi5: ops/rpi-base-image)

The model's own builder runs each step, or its directions are printed where a person is needed; each step runs only once the step before it is proven, and its own result is read after. A step whose result holds already runs nothing. With no --step, every proof that can be read is read and the next step is named; nothing is changed, and it exits 3 until the last step's proof holds. A step that is refused or fails exits 1.

**Arguments**

| Argument | Description |
|---|---|
| `<MODEL>` | The model: a platform of ops/bootstrap/hardware-classes.yaml whose builder goatbuilder wraps (rpi5) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--step <STEP>` | Run this step (after its prerequisite step's proof is read), then read its proof |  |
| `--check` | With --step: read the step's proof only, and run nothing |  |
| `--host <HOST>` | The machine, as ssh reaches it (user@address) |  |
| `--device <DEVICE>` | The card to flash or read back: a whole disk (/dev/sdX, /dev/mmcblkN, /dev/diskN) |  |
| `--image <IMAGE>` | The golden image file, if it is not in $IMAGES_DIR or ~/Downloads |  |
| `--unlock <UNLOCK>` | How the root unlocks at boot | `yubikey` |
| `--headless` | Encrypt over SSH into the initramfs (03b), not at the console |  |
| `--dry-run` | Print the steps, what each runs and what proves it; run and read nothing |  |
| `--ubuntu <UBUNTU>` | The Ubuntu release to build (24.04); needed when the model's builder builds more than one |  |
| `--authorized-key <AUTHORIZED_KEY>` | A file of OpenSSH public keys, one a line, that the image lets in as its user; repeatable, merged. Without it: the file GOATBUILDER_AUTHORIZED_KEYS names. prerequisites, flash, verify-image and boot need one (GB-515) |  |

## `goatbuilder status`

Declared against recorded, per machine: converged, pending or unknown (C7, C8). Reads only. Exit 3 while any machine is not converged

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment to read |  |
| `--component <COMPONENT>` | One component; default every component declared for the environment |  |

## `goatbuilder deploy`

Put the pin main declares onto one environment and prove it: resolve the component and the environment's groups from the pins, the play and its target mode, every secret the play templates, the transport; run the play through ansible-preflight; read the deploy ledger back from every host and call it done only when the newest row names the declared digest with action=deploy (C7). On a fixture (`--mock`) the scripted converger stands in for the hosts

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (the pins' goatnet key) to converge |  |
| `--component <COMPONENT>` | One component. Required on real hosts; on a fixture, default every component declared for the environment |  |
| `--ack <ACK>` | Who is declaring (C4: every declaration and record carries the actor); with --skip-rung, the operator the skip is attributed to | `` |
| `--group <GROUP>` | One member group of the environment instead of every member |  |
| `--node <NODE>` | One machine of --group, by its inventory name: the play and the reading back touch no other. Real hosts only |  |
| `--dry-run` | Decide everything and print it; touch no host |  |
| `--verify-only` | Skip the play; only read the ledgers back |  |
| `--skip-rung` | Deploy above a rung of the release ladder (ADR 1120, GB-373) whose rung below has not run this digest. Needs --reason and --ack; both are written into the deploy ledger row (ladder_skip) |  |
| `--reason <REASON>` | With --skip-rung: why the rung below is skipped | `` |

## `goatbuilder preflight`

Before a rollout, the readiness and reversibility readout (ADR 1211): three facts — State (stateless | stateful), Rollback (pin-revert | restore-required | none) and Scope (single | coupled) — declared per component and FAIL-CLOSED when undeclared, with the readiness half the other verbs prove (ref pullable, pins --check, the secrets gate, fresh source, the declared end state) and a validation of the rollback fact (rollback --dry-run for pin-revert, the retention window for restore-required). `deploy` runs it first; honesty-graded, never a false green. Reads only; exit 3 when not clean

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (the pins' goatnet key) |  |
| `--site <SITE>` | On real hosts: the `site:` whose ledger the rollback validation reads (as `ops/ansible/group_vars` names it), so one goatnet's reversibility is checked and no other |  |

## `goatbuilder release`

Take a release candidate from a tag on main through the dev goatnet's live validation to the preprod rung (ADR 1173); after the soak, with `--from prod`, graduate it, fold it into fleet:, deploy prod and re-verify every rung. Replaces ops/scripts/rc.sh step for step

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--rc <RC>` | The rc number; default the next free one on origin |  |
| `--ack <ACK>` | Who nominates (required: a candidate reaches preprod and is attributed) | `` |
| `--from <FROM>` | Resume at a step: tag \| dev \| rows \| preprod \| preprod-rows \| prod (preprod-rows: preprod already runs the tag; redo only its deploy check, live rows and evidence, without reopening the record or re-pinning) | `tag` |
| `--tag <TAG>` | An existing tag to validate as-is instead of cutting one |  |
| `--dry-run` | Print every command; mutate nothing |  |

## `goatbuilder rollback`

Roll a deployed component back to its N-th most recent ref, by artifact type, reading the on-host ledger as the source of truth (ADR 1060). Replaces ops/scripts/rollback.sh: exit 3 refused unsafe (data, cert, forward-only, reversible:false), 4 guided (config, acl)

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (an Ansible role with a deploy-history.yml, or a release component of the pins) |
| `<N>` | Steps back (1..7; a release component: 1) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--list` | Show the deploy history, newest first (host ledger if reachable, else in-repo) |  |
| `--status` | Show the running ref and the artifact type per host |  |
| `--dry-run` | Print the remote shell each host would run; touch nothing |  |
| `--env <ENV>` | The environment, on a fixture (`--mock`): the rollback declares the earlier ref there and converges it (C9). Real hosts read it from the ledger |  |
| `--site <SITE>` | On real hosts: only the `hosts:` entries of deploy-history.yml with this `site:`, so one goatnet is rolled back and no other |  |
| `--ack <ACK>` | Who is declaring, on a fixture (C4: the declaration and every record carry the actor) | `` |

## `goatbuilder fastlane`

One command from a merged commit to every goatnet (ADR 1127): the deliberate exception to the ladder. Replaces ops/scripts/fastlane.sh step for step; refuses an unpinned digest or an open graduation set, and runs the deploys through this binary

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--ref <REF>` | The sha-tag or full ref CI built from a merged commit | `` |
| `--reason <REASON>` | Why this cannot wait for the ladder (recorded) | `` |
| `--ack <ACK>` | Who ships it (required: a fastlane reaches production) | `` |
| `--dry-run` | Resolve and report; stop before any mutation |  |
| `--no-deploy` | Land the pin only; deploy per goatnet afterwards |  |

## `goatbuilder mitigate`

The switch that takes one component off the network while its fix is built (ADR 1340 decision 2). `--list`: every component's mitigation stanza from fleet-pins.yaml, its exposure, its switch and what the switch breaks. Reads only. Throwing and lifting a switch are designed, not built

**Options**

| Flag | Description | Default |
|---|---|---|
| `--list` | Every component's exposure, switch and degrades sentence |  |

## `goatbuilder standup`

A site from nothing to verified: the standup's phases in the doctrine's order with a fail-closed gate at each end, the observability host as a parallel leg, the rescue classes and the cross-goatnet surfaces last (ADR 1183). Replaces ops/scripts/goat-standup.sh step for step. On a fixture (`--mock`) every component of every class is converged by the scripted converger and the declared → verified time is the one-hour goatnet's measure

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) the site belongs to |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site id (the `site_id` in the site's group_vars) |  |
| `--profile <PROFILE>` | Topology profile, lan\|internet; default read from the site's config |  |
| `--ack <ACK>` | Who is declaring (C4). Phase 14 passes it to the deploy of a listed service whose rollout is not cleanly reversible (ADR 1211), which a run needs it for and records in the ledger row | `` |
| `--from <FROM>` | Resume from this phase, 1..14 (every phase is idempotent) | `1` |
| `--to <TO>` | Stop after this phase, 1..14 | `14` |
| `--skip-obs` | Build no observability host even when the site declares one |  |
| `--obs-only` | Run only the observability legs, in the foreground |  |
| `--dry-run` | Print every phase and command; run nothing |  |
| `--mode <MODE>` | How the steps run: max-speed (the default), everything the graph allows side by side: the observability legs and the image pull beside the phases, phase 12 in waves (ops/goatbuilder/standup-dag.yaml); or sequential, one step at a time |  |
| `--parallel` | Kept for one release: --mode max-speed |  |
| `--graph <GRAPH>` | The view of the run's graph drawn before its first step: main (one node per phase, the legs and their joins; a run's default) or detailed (every step, and which run together; --dry-run's default) |  |
| `--graph-charset <GRAPH_CHARSET>` | The characters the graph is drawn in: auto (box drawing on a UTF-8 terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or TERM is dumb), unicode or ascii | `auto` |
| `--bundle <BUNDLE>` | A site bundle (goatbuilder bundle): its images are loaded on the hosts before the pre-pull, which then fetches only what the bundle lacked and names each one. Refused before phase 1 when it is not this run's (GB-458) |  |
| `--check` | Run the acceptance phase (13) on a goatlite, where it is off by default; `goatbuilder assay <site>` runs it on its own. Every other goatnet runs it always |  |
| `--show-setup-key` | Show the single-use setup key phase 6 makes, once, at the end of the run, to this terminal only. Without it the key is never shown; no log ever holds it. Refused when stderr is not a terminal (GB-434) |  |

## `goatbuilder teardown`

A site from verified to nothing — standup's mirror, records kept (a burn-down appends teardown rows, never erases). On a fixture (`--mock`) it rehearses the burn-down in reverse phase order; on real hosts it prints the order and refuses to execute until each phase declares its teardown play (docs/design/goatbuilder-speed.md)

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) the site belongs to |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site id |  |
| `--profile <PROFILE>` | Topology profile, lan\|internet; default read from the site's config |  |
| `--dry-run` | Print the burn-down order; run nothing |  |
| `--services` | Stop the services only (compose-down steps, volumes kept) and leave every step that holds data, or is not built, in place |  |
| `--from <FROM>` | First standup phase to take down, 1..14 | `1` |
| `--to <TO>` | Last standup phase to take down, 1..14 | `14` |
| `--mode <MODE>` | How the stops run, on the stand-up's graph with every edge reversed: sequential (the default), one stop at a time in the reverse of the stand-up's order; or max-speed, every stop nothing still needs side by side, layer by layer |  |
| `--graph <GRAPH>` | The view of the teardown's graph drawn before its first stop: main (a run's default) or detailed (every stop; --dry-run's default) |  |
| `--graph-charset <GRAPH_CHARSET>` | The characters the graph is drawn in: auto (box drawing on a UTF-8 terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or TERM is dumb), unicode or ascii | `auto` |

## `goatbuilder join-node`

One more machine of a class at a live site, declared → converged → verified: the node-addition sequence of docs/tutorials/02-first-federated-node.md as numbered phases with its gates (reach, key, repo work first, baseline, kernel WireGuard before and after enrolment, the kernel ACL plane as the enrolment gate, the class's converge, acceptance)

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site the node joins |  |
| `--node <NODE>` | The node's inventory name |  |
| `--class <CLASS>` | The machine class, one of this build's types: billie, breakglass, core, federation-boundary, first-bite, goat-processors, goatrope, network-jump, network-tap, obs, octo-pod, phone, phone-peer, scapegoat, simple-boundary, vendor-gateway. A checkout with type files of its own in ops/goatbuilder/targets/ reads those instead, and a private overlay adds its own (ops/goatbuilder/overlay/targets/) |  |
| `--address <ADDRESS>` | The node's LAN address (required to run; phase 1 says how to find it). Not taken with `--via usb` |  |
| `--and <AND>` | Another machine of the same site and class, joined in the same run: <node>=<address>. Repeat for each. --mode sequential joins them one after another; --mode max-speed joins them side by side, each its own leg and log, the phases that write the mesh account (10) and a core machine's replication set (13) one machine at a time |  |
| `--bundle <BUNDLE>` | A site bundle (goatbuilder bundle): its images are loaded on the node first in phase 13, whose plays then pull only what the bundle lacked. Refused before phase 1 when it is not this run's (GB-458) |  |
| `--pass-var <PASS_VAR>` | The env var holding the node's first-login password (default <SITE>_NODE_PASS) |  |
| `--via <VIA>` | How this machine reaches the goatnet's hosts: `mesh` (this machine is on its mesh) or `door` (through its env door; the plan opens it first). `usb`, with `--class phone`: the node over the Android debug bridge until it is enrolled, the goatnet's other hosts over the mesh | `mesh` |
| `--from <FROM>` | Resume from this phase. Phase 0, the read-only goatnet readiness check, runs first unless --from is 1 or later | `0` |
| `--to <TO>` | Stop after this phase | `99` |
| `--dry-run` | Print every phase and command; run nothing |  |
| `--mode <MODE>` | How the steps run: sequential or max-speed. join-node's graph is a chain of its phases until its edges are proved, so both run today's order; the graph drawn before the first step says so |  |
| `--graph <GRAPH>` | The view of the run's graph drawn before its first step: main (a run's default) or detailed (every step; --dry-run's default) |  |
| `--graph-charset <GRAPH_CHARSET>` | The characters the graph is drawn in: auto (box drawing on a UTF-8 terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or TERM is dumb), unicode or ascii | `auto` |
| `--reseed` | Rebuild the node from its founder after a slot it needs was lost (a joiner site or a phone cut off past its slot cap): eight steps, journaled, resumed where one refused. Rows only the node holds are exported first and replayed after the copy, never dropped silently. `--from`/`--to` count those steps. Takes the node's mesh address from the mesh inventory |  |
| `--slots` | List every Spock subscription and slot of the node, each slot's wal_status read where it lives (the node, its founder, each --peer), and name the ones that cannot recover (refused GB-387 when one is lost). Reads only; needs no --yes |  |
| `--peer <PEER>` | Another site the node replicates with, whose side of the slots `--slots` and `--reseed` also read (at its first host in the mesh inventory). Repeat for each |  |
| `--accept <ACCEPT>` | With `--reseed`: the digest the export step (or the replay step) printed, after reading the file it names. Those steps refuse until the rows only the node holds, or the rows not written back, are accepted |  |
| `--ack <ACK>` | Who accepts the risk of a service the type lists whose rollout is not cleanly reversible (ADR 1211): phase 13 passes it to that service's deploy, which records it in the ledger row. A run needs it for such a service and refuses before its first phase without it | `` |

## `goatbuilder admit-site`

At the goatnet's hub, admit a site to join (ADR 1205 D9, ADR 1309): writes an admit_site directive into the hub's ledger, which every site's spock-hub-directives timer applies. join-node (phase 0) and the Spock wiring refuse a site the hub has not admitted (GB-646). The hub is the one the site's group_vars name (goatnet_hub_site); `--dry-run` prints the play it would run and writes nothing

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site to admit, by its site id (as join-node's --site) |  |
| `--reason <REASON>` | Why the site is admitted; recorded with the directive |  |
| `--expires <EXPIRES>` | Until when: an RFC 3339 time with its offset, ahead of now (e.g. 2026-12-15T00:00:00+00:00). After it the site can no longer enter; a site already joined keeps replicating |  |
| `--ack <ACK>` | Who issues the directive, recorded as its actor (C4) |  |
| `--via <VIA>` | How this machine reaches the hub: mesh, or door (its env door) | `mesh` |
| `--dry-run` | Decide and print the play; write nothing |  |

## `goatbuilder restore-check`

The data-only check on a restore in an eviction rebuild (ADR 1319 decision 9): walks a restored directory, or one file, and refuses executables and scripts, private keys and certificates, SSH keys and authorized_keys, container images and archives it cannot look inside, systemd units, cron entries, links and setuid files, naming each path (GB-674). gzip is read through. With --kind postgres, a pg_dump archive holding anything but tables and their rows, or rows of an identity table, is refused. Reads only

**Arguments**

| Argument | Description |
|---|---|
| `<PATH>` | The restored directory, staged before it is loaded, or one file |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--kind <KIND>` | What the restore is: files (an object or file store), or postgres (a pg_dump custom or directory archive, listed with pg_restore) |  |
| `--json` | Print one canonical goat-restore-check/v1 JSON object (RFC 8785) for the validation record |  |

## `goatbuilder extract`

One site's people, machines and processes as a signed extract, the only thing a rebuilt site carries over (ADR 1237 D1/D2): read at the hub in one read-only transaction per store, written as <site>-<UTC time>.extract.json (goat-site-extract/v1) and signed with the signer's hardware key, who must be on goatnet_rebuild_approvers (GB-652). Refused while any live mesh peer has no provenance row naming its site (GB-651). Beside it, <site>-<UTC time>.drift.json (goat-site-drift/v1), signed the same way, lists every NetBird setting the configuration does not declare; nothing applies it (ADR 1319 decision 5)

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site to extract, by its site id |  |
| `--signer <SIGNER>` | Who signs: a handle on goatnet_rebuild_approvers |  |
| `--key <KEY>` | The signer's FIDO2 SSH key (its private key handle or its .pub with the key in the agent), the one goatnet_rebuild_approvers lists |  |
| `--out <OUT>` | The directory to write the extract and its signature in |  |
| `--at-site` | Read the site's own stores instead of the hub's: the file says "source": "site", evidence only for the import (ADR 1237 D2) |  |
| `--via <VIA>` | How this machine reaches the hosts: mesh, or door (its env door) | `mesh` |
| `--dry-run` | Decide and print the play; read nothing |  |
| `--mode <MODE>` | The rebuild's mode, signed into the file (ADR 1319 decision 1): hygiene (routine upkeep) or eviction (a presumed compromise) |  |
| `--scope <SCOPE>` | For an eviction: the sites presumed compromised, comma-separated; it names the site being rebuilt |  |
| `--compromised-since <COMPROMISED_SINCE>` | For an eviction: the earliest time the compromise is presumed to have begun, RFC 3339 |  |

## `goatbuilder endpoint-evidence`

The evidence a machine needs before it re-enrols in an eviction rebuild (ADR 1319 decision 6): `verify` gives each signed goat-endpoint-evidence/v1 record its verdict, accepted or held (GB-676). Reads only

**Subcommands**

- [`goatbuilder endpoint-evidence verify`](#goatbuilder-endpoint-evidence-verify) — Each record's verdict: accepted when an approver recorded a fresh install from media on goatnet_known_good_media, for this eviction and a machine of this extract; otherwise held, with the reason. Exit 0 only when every record is accepted (GB-676)

## `goatbuilder endpoint-evidence verify`

Each record's verdict: accepted when an approver recorded a fresh install from media on goatnet_known_good_media, for this eviction and a machine of this extract; otherwise held, with the reason. Exit 0 only when every record is accepted (GB-676)

**Arguments**

| Argument | Description |
|---|---|
| `<FILES>` | The goat-endpoint-evidence/v1 records, each signed beside it (<FILE>.sig) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (goatnet) |  |
| `--extract <EXTRACT>` | The site's signed extract (goat-site-extract/v1) the machines come from |  |
| `--scope <SCOPE>` | The sites presumed compromised, comma-separated: every record must name the same |  |
| `--compromised-since <COMPROMISED_SINCE>` | When the compromise is presumed to have begun (RFC 3339): every record must name it and be made after it |  |
| `--json` | Print one canonical goat-endpoint-verdicts/v1 JSON object (RFC 8785) for the validation record |  |

## `goatbuilder rebuild-check`

The root-of-trust check an eviction rebuild passes before the first site is burnt down (ADR 1319 decision 8): the release, images, configuration commits, approvers' keys, offline CA and administrative workstation, each PASS, FAIL or NOT BUILT. Exit 0 only when every row passes; otherwise refused, naming each row (GB-673). A hygiene rebuild needs no such check. Reads only

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--mode <MODE>` | The rebuild's mode: eviction, or hygiene (which needs no check) |  |
| `--release-dir <RELEASE_DIR>` | The downloaded release the rebuild runs: its files and `.sha256`s |  |
| `--bundle <BUNDLE>` | The release's offline verification bundle (ADR 1317) |  |
| `--compromised-since <COMPROMISED_SINCE>` | When the intruder may first have been in (RFC 3339, e.g. 2026-01-31T00:00:00Z): every signed record must be made after it |  |
| `--scope <SCOPE>` | The sites presumed compromised, comma-separated, as extract --mode eviction takes them: every signed record must name the same |  |
| `--workstation <WORKSTATION>` | The administrative workstation's goat-rebuild-workstation/v1 record, signed by its operator beside it (<FILE>.sig) |  |
| `--ca-custody <CA_CUSTODY>` | The offline CA's goat-rebuild-custody/v1 record, signed by its custodian beside it (<FILE>.sig) |  |
| `--token-statement <TOKEN_STATEMENT>` | One approver's goat-rebuild-token/v1 statement, signed beside it (<FILE>.sig); once per approver |  |
| `--json` | Print one canonical goat-root-of-trust/v1 JSON object (RFC 8785) for the validation record and the review page |  |

## `goatbuilder import`

Comb a rebuilt site's extract (ADR 1237 D3/D4): verify its signature and that it is this goatnet's, this site's and the hub's (GB-675), sort each person, machine and process into a tier, run the machine checks the extract can answer and list its indicators of concern, then write the signed validation record <site>-<UTC time>.validation.json (goat-rebuild-validation/v1). The hub's copy of each element is read (still enrolled, not revoked) unless --offline. Report-only: nothing is held or released

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site whose extract this is, by its site id |  |
| `--extract <EXTRACT>` | The extract, <site>-<UTC time>.extract.json, its .sig beside it |  |
| `--signer <SIGNER>` | Who runs the import and signs its record: a handle on goatnet_rebuild_approvers |  |
| `--key <KEY>` | The signer's FIDO2 SSH key, the one goatnet_rebuild_approvers lists |  |
| `--out <OUT>` | The directory to write the validation record and its signature in |  |
| `--recent-change-days <RECENT_CHANGE_DAYS>` | A credential, key or group changed within this many days before the extract is an indicator of concern | `7` |
| `--dormancy-days <DORMANCY_DAYS>` | A machine unseen for longer than this many days is dormant | `14` |
| `--dry-run` | Verify and comb; write nothing |  |
| `--offline` | Read nothing at the hub, for the everything-down case (phoenix-import.md §9): the checks that need it are recorded not run |  |
| `--via <VIA>` | How this machine reaches the hub: mesh, or door (its env door) | `mesh` |
| `--approve <APPROVE>` | Approve this review page (<site>-<UTC time>.review.json) as --signer: writes and signs <page>.approval.json (ADR 1319 decision 10). The approver is on goatnet_rebuild_approvers, did not sign the extract and is not on the page (GB-681) |  |
| `--strike <STRIKE>` | With --approve: privileged element ids to strike, comma-separated; they stay held |  |

## `goatbuilder bundle`

Build a site's bundle (ADR 1277, docs/design/site-bundle.md): every image the site's pins name, copied by digest with crane into one OCI layout, and a manifest of every item, for a stand-up that downloads nothing. With --ubuntu, a partial mirror of that release's archive holding the site's packages and their dependencies. Each file the roles download with a declared digest, fetched into bin/<sha256> and checked

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site the bundle is for |  |
| `--arch <ARCH>` | The architecture of the site's machines | `amd64` |
| `--out <OUT>` | Where to write the bundle (default: the state directory, site-bundle-<env>-<site>-<arch>) |  |
| `--ubuntu <UBUNTU>` | The Ubuntu release of the site's machines, as ops/goatbuilder/bundle-ubuntu.yaml names it (for example 24.04): the bundle mirrors the site's packages from that release's archive, resolved in its container with docker |  |
| `--sign` | Sign the manifest keylessly with cosign, as you, so whoever receives the bundle can see who built it. Optional: a run checks each item against its checkout and does not need this signature; it checks one that is there |  |
| `--dry-run` | Print what would be copied; write nothing |  |

## `goatbuilder grow`

Hand a goatlite over to the full preset (gate row G1): goatlite.yaml grown into ops/goatbuilder/goatbuilder.yaml with the same values, the generated headers taken off the files its render wrote, and goatlite.yaml removed. Shows the difference first; --dry-run stops there

**Options**

| Flag | Description | Default |
|---|---|---|
| `--dry-run` | Show the full configuration's difference from goatlite.yaml and what would change; write nothing |  |

## `goatbuilder obs-targets`

A site's obs_scrape_targets written from the LAN addresses the inventory declares for its core machines (ADR 1326 decision 8): group_vars/<obs group>/scrape-targets.yml, the one file of the obs group that sets the list. `--check` compares and exits 1 on a difference

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The site whose core machines are scraped |  |
| `--check` | Render and compare with the written file; write nothing |  |
| `--dry-run` | Show the file it would write; write nothing |  |

## `goatbuilder federate`

A sovereign peering declared, converged and verified (ADR 1157): our half measured, the packages exchanged through the peering directory, one agreement composed and verified, the leaves minted from it, the rules rendered by the one writer, the edge deployed, the transport the agreement chose opened, acceptance in all four tiers. Replaces ops/scripts/peering-standup.sh step for step.

At a terminal, `goatbuilder federate <partner>` is the whole procedure: it asks for the partner's key and CA fingerprint and the agreement digest, makes the plan and asks to approve it, shows what our core will admit and asks again, then carries on through acceptance. A run that stops resumes where it stopped. Values come from the deployment's declarations; a FED_* variable set in the environment overrides one.

Each stage also runs alone: `plan <partner>`, `deploy <partner>`, `test <partner>`, `status [<partner>]`. `allocate [<peering>]` writes a peering's values and files for review; `backout <partner>` backs one peering out and leaves the others as they were; `rotate <partner> <key>` replaces one key of a running peering. `goatbuilder federate init|lint|compose|diff|verify|apply` runs one of the six federation verbs in process, with the flags and exit codes of `goat federate <verb>`.

**Arguments**

| Argument | Description |
|---|---|
| `<WITH>` | The peering name (the counterparty, as declared), or a stage run alone: `status [<partner>]`, `deploy <partner>`, `test <partner>`, `allocate [<peering>]` |
| `<PARTNER>` | The partner, after a stage word; after `allocate`, the one peering to allocate and render, beside peerings that are still hand-written |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--context-dir <CONTEXT_DIR>` | The six verbs: the directory holding federation.toml, mtls.cert.pem and ca-roots.pem (default: $GOAT_CONTEXT_DIR, else the goat context directory, found the way goat finds it) |  |
| `--cert <CERT>` | The six verbs: our mTLS certificate (default: mtls.cert.pem in the context directory) |  |
| `--ca-roots <CA_ROOTS>` | The six verbs: the CA roots (default: ca-roots.pem in the context directory) |  |
| `--context <CONTEXT>` | The six verbs: the goat context to read, as `goat --context` (default: $GOAT_CONTEXT, else current_context in the profile's config.toml, else default) |  |
| `--profile-dir <PROFILE_DIR>` | The six verbs: the goat profile directory, as `goat --profile-dir` (default: $GOAT_PROFILE_DIR, else ~/.goat) |  |
| `--over-ssh <OVER_SSH>` | init: measure this peering's edge and core over SSH from this machine, reaching the hosts of inventory groups <PEERING>_edge and <PEERING>_core in ops/ansible/inventory/peering-edges.ini as the plays reach them. Only read-only commands run there; nothing is copied to either host |  |
| `--ssh-edge-group <SSH_EDGE_GROUP>` | init --over-ssh: the edge's inventory group (default <PEERING>_edge) |  |
| `--ssh-core-group <SSH_CORE_GROUP>` | init --over-ssh: the core's inventory group (default <PEERING>_core) |  |
| `--edge-host <EDGE_HOST>` | init --over-ssh: the edge host to measure, when its group has several |  |
| `--core-host <CORE_HOST>` | init --over-ssh: the core host to measure, when its group has several |  |
| `--router-container <ROUTER_CONTAINER>` | init --over-ssh: the core router container, by hand (default: the name the core host's variables give, else the one discovery finds there) |  |
| `--side <SIDE>` | init --over-ssh: measure one half of phase 3 on this machine, for a peering no one machine reaches both hosts of (docs/design/federation-router-discovery.md): `edge` measures only the edge and writes the result to --half-out; `core` measures only the core, joins the edge half read from --edge-half, and builds the package. Without it, both hosts are measured here, as always. On a peering run, `--side edge` is the edge driver's run of a two-driver peering (`drivers: two`): built for phases 1 and 3, refused with GB-267 for another phase (docs/design/federation-two-drivers.md) |  |
| `--half-out <HALF_OUT>` | init --over-ssh --side edge: the file the edge half is written to |  |
| `--edge-half <EDGE_HALF>` | init --over-ssh --side core: the edge half the edge driver wrote |  |
| `--edge-half-sha256 <EDGE_HALF_SHA256>` | init --over-ssh --side core: the edge half's sha256 as the edge driver printed it, read from there and confirmed here (the full digest, or its first 32 hex digits; spaces and dashes are ignored) |  |
| `--expect-commit <EXPECT_COMMIT>` | With --side edge: the commit the edge driver's checkout must be at, as a hand-off object names it. The run refuses a checkout at another commit or with changes (GB-278) |  |
| `--expect <EXPECT>` | With --side edge: a file the controller produced, under the edge driver's <work> or its checkout, and the sha256 the hand-off names. The run refuses a file that is not there or has another digest (GB-278) |  |
| `--stop <STOP>` | With --side edge at phase 11 or 13: the stop's own value, as the hand-off's command names it. The edge's result carries it, and the controller imports only a result for the stop that waits |  |
| `--plan <PLAN>` | deploy: the plan to execute (default <work>/plan.json) |  |
| `--approve-plan <APPROVE_PLAN>` | deploy: approve exactly this plan hash, after reading the plan. --yes never approves a plan |  |
| `--confirm` | Phases 5, 6 and 10: confirm the keys, the agreement digest and the admission here, at this terminal, instead of stopping for them by hand. The default when both stdin and stderr are a terminal |  |
| `--no-confirm` | Stop at phases 5 and 10 for the steps by hand even at a terminal, as before confirming at the terminal was the default |  |
| `--partner-key <PARTNER_KEY>` | Phase 5: the partner's verifying key, as read aloud on the call |  |
| `--partner-ca-fingerprint <PARTNER_CA_FINGERPRINT>` | Phase 5: the partner's CA fingerprint, as read aloud on the call. Give it once per CA their package names: its current CA and, on package v2 during a planned rotation, the next CA it announces (ADR 1242) |  |
| `--agreement-digest <AGREEMENT_DIGEST>` | Phase 6: the agreement digest, as compared with the partner |  |
| `--place-pointer-package <PLACE_POINTER_PACKAGE>` | Phase 5: place the package the partner's single pointer named and the directory held back, after confirming on the call that it is the package for this peering (its digest, as the stop shows it) |  |
| `--accept-partner-package <ACCEPT_PARTNER_PACKAGE>` | Phase 5: use the partner's new package, signed by the key already bound (after it rotated its WireGuard key, for example), after comparing its digest on the call (as the stop shows it). --yes never confirms it |  |
| `--approve-admission <APPROVE_ADMISSION>` | Phase 10: approve exactly this admission digest, after reading what our core will admit. --yes never approves it |  |
| `--review-in-pr` | Phase 10: write what our core would admit for review in a pull request, and stop |  |
| `--env <ENV>` | The environment the peering is declared on (checked against goatbuilder.yaml peerings:) |  |
| `--as <AS_PARTY>` | Which party we are (default: read from the declaration) |  |
| `--edge-group <EDGE_GROUP>` | The ansible group the edge runs in (default <peering>_edge) |  |
| `--work <WORK>` | The working directory (default $FED_WORK, else /var/lib/goat-federation/<peering>) |  |
| `--from <FROM>` | Resume from this phase | `1` |
| `--to <TO>` | Stop after this phase | `99` |
| `--dry-run` | Print every phase and command; run nothing |  |
| `--resume` | Skip the phases the run journal (<work>/state.json) shows passed, whose inputs and local outputs are unchanged now; checks and plays always run again. This is the default; the flag is kept so scripts that pass it keep working |  |
| `--no-resume` | Run every phase in range, even ones the run journal shows passed with unchanged inputs (the behavior before resuming was the default) |  |
| `--bilateral <BILATERAL>` | `federate test` only: run phase 14 on a session both sides derive from the agreement, each side's result signed and the partner's verified under the key bound at phase 5 (default attempt 1). Both sides start phase 14 within FED_SESSION_WAIT of each other, normally on the same call, and phase 1's clock check (GB-268) runs first, alone. Without it, phase 14 is unchanged |  |

**Subcommands**

- [`goatbuilder federate init`](#goatbuilder-federate-init) — Generate our half of a federation, read from the running system
- [`goatbuilder federate lint`](#goatbuilder-federate-lint) — Check one package: is it well-formed, and does it agree with itself?
- [`goatbuilder federate compose`](#goatbuilder-federate-compose) — Combine two packages into one agreement and print its digest
- [`goatbuilder federate diff`](#goatbuilder-federate-diff) — Two digests disagree? Run this. It names the field
- [`goatbuilder federate verify`](#goatbuilder-federate-verify) — Could we actually deliver this agreement? Dry-run it here
- [`goatbuilder federate apply`](#goatbuilder-federate-apply) — Render the access rules and configuration this agreement implies
- [`goatbuilder federate plan`](#goatbuilder-federate-plan) — The bounded plan of one peering before anything changes: versions, agreement digest, rendered-configuration hashes, owned resources, restarts, acceptance policy and phase 1's readiness, written to <work>/plan.json with a stable hash. Reads only; changes no host
- [`goatbuilder federate backout`](#goatbuilder-federate-backout) — Back out ONE peering: survey its hosts, confirm, remove its tunnel, SPIRE federation, edge router, republisher, forwarder mapping and core admission, and leave every other peering and the core as they were
- [`goatbuilder federate directory`](#goatbuilder-federate-directory) — Read the peering directory (saltlick): `ls`, `show <party>`, `check <party> [--for <counterparty>]`. Reads only. `check` says, for each file a peering reads, whether it is there, not uploaded by the party, or a route the directory's release does not serve. URL from --url or $FED_DIRECTORY_URL
- [`goatbuilder federate rotate`](#goatbuilder-federate-rotate) — Replace one key of a running peering and run the command again from the first phase it changes: `rotate <partner> leaves` (phases 8 to 14), `rotate <partner> carrier` or `transport` (phases 2 to 14), `rotate <partner> signing --new-seed <file>` (phases 3 to 5, stopping at confirmation 1 with our new key to read aloud), or on an ipsec-fips peering `rotate <partner> ipsec-leaf\|ipsec-ca` (phases 11 to 14). `ca` runs in stages (docs/design/federation-key-rotation.md)
- [`goatbuilder federate import`](#goatbuilder-federate-import) — A two-driver peering's import of an edge result, as a hand-off object names it: checked against the edge driver's confirm code, placed under the working directory and journaled. Built for phases 1 and 3; another phase's import refuses with GB-267 (docs/design/federation-two-drivers.md)

## `goatbuilder federate init`

Generate our half of a federation, read from the running system.

Every capability in the package is MEASURED here, not typed: what transports are installed and configured, what image the router is actually running, what version the fabric is. A capability an operator types is a claim, and a wrong claim stays wrong until the link fails in front of a partner.

Where a value cannot be derived this fails and names it. It never prompts and never fills one in — a silent default is how a link ends up with no rate limit.

Exit 23 means something could not be derived; the list is the output.

**Options**

| Flag | Description | Default |
|---|---|---|
| `--with-transport` | Also derive `transport_offer` — that we are willing to connect |  |
| `--with-data` | Also derive `data_offer` — that we are willing to exchange |  |
| `--package-version <PACKAGE_VERSION>` | The package version to emit: v1 (the default) or v2. A peering selects it; both parties select the same one | `v1` |
| `--next-ca-fingerprint <NEXT_CA_FINGERPRINT>` | Our next CA's fingerprint (`sha256:<hex>`), announced in a v2 package as `identity.ca_fingerprint_next` while our CA's rotation is announced (ADR 1242). A v1 package carries one CA, so it is refused there |  |
| `--signing-key <SIGNING_KEY>` | Our Ed25519 signing key: 64 hex characters (the RFC 8032 seed) or 44 base64 characters. Without it this prints the exact bytes to sign and stops — it will not invent a key |  |
| `--out <OUT>` | Write the package's canonical bytes here |  |
| `--json` | One JSON object instead of the glyph lines |  |
| `--declaration <DECLARATION>` | Read the declaration from this file instead of federation.toml in the context directory: a peering's own federation.toml, which goatbuilder generates from the environment's. Identity is still read from the context directory |  |

## `goatbuilder federate lint`

Check one package: is it well-formed, and does it agree with itself?

Runs the structural rules on a single file — required members, integers that are really integers, no duplicate member names, complete blocks, a signature of the right shape. It does NOT verify the signature: the verifying key is bound to a party over a channel authenticated independently of this link, so a lone package cannot be authenticated by looking at it. `compose` does that.

Reads one file and nothing else. No network, no credentials.

Exit 21 means the package is refused, and the finding names the rule.

**Arguments**

| Argument | Description |
|---|---|
| `<PACKAGE>` | The package to check |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--json` | One JSON object instead of the glyph lines |  |

## `goatbuilder federate compose`

Combine two packages into one agreement and print its digest.

Both parties compose independently and compare the digest. Equal digests prove both sides hold the identical agreement — that is the whole point of the format, and the comparison may travel by any channel at all, including one nobody trusts.

A refusal is an outcome, not a failure: it is the mechanism working. Exit 20, with the rule that fired.

Reads two files and the keys you pass. No network, no credentials, no host access — this runs in an empty container, which is what lets a partner trust it with their package.

**Arguments**

| Argument | Description |
|---|---|
| `<FIRST>` | One party's package |
| `<SECOND>` | The other party's package. Order does not matter: the agreement has no "us" and "them", so both sides compute the same bytes whichever way round they pass the files |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--key <KEYS>` | A verifying key bound to a party, as `<sovereign_id>=<44 base64 characters>`. Repeat for each party |  |
| `--keyring <KEYRING>` | A JSON file of bound keys, `{"<sovereign_id>": "<base64>"}`. Convenient for several partners; it establishes nothing that --key does not |  |
| `--now <NOW>` | The evaluation date, `YYYY-MM-DD`. Defaults to today in UTC — never the local date, which would let two parties either side of local midnight reach different verdicts on the day a package falls due |  |
| `--out <OUT>` | Write the agreement's canonical bytes here — no trailing newline, no byte-order mark, because that is the digest input |  |
| `--package-version <PACKAGE_VERSION>` | The package version this peering selected: v1 (the default) composes only a v1 pair, by v1's literal pin; v2 composes only a v2 pair. Both parties select the same one, so any other pair is refused | `v1` |
| `--print` | Print the agreement's canonical form on stdout |  |
| `--json` | One JSON object instead of the glyph lines |  |
| `--party <PARTIES>` | A party the agreement must be between, by `sovereign_id`: once or twice (ours, the counterparty's). Every party named must be one of the two packages' parties, or compose refuses (GB-191) and writes nothing. A keyring can bind more parties than the two of one peering; this holds the agreement to the two it is for |  |

## `goatbuilder federate diff`

Two digests disagree? Run this. It names the field.

This is the verb for the one loud failure this design has. Two parties compose the same pair, compare digests, and they differ — so each side prints its agreement and this diffs them, and the offending field names itself. Loud in the first hour instead of silent for three weeks.

It also answers the case that reads as impossible: the digests differ and the two agreements are identical. There is then no field to show, and the instinct is to re-run everything. The answer is one measurement — a trailing newline, a byte-order mark, or an encoding difference — and this prints which of the three it is.

Exit 22 when they differ, 0 when they match.

**Arguments**

| Argument | Description |
|---|---|
| `<OURS>` | The agreement we composed — the exact bytes we hashed |
| `<THEIRS>` | The agreement they composed |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--json` | One JSON object instead of the glyph lines |  |

## `goatbuilder federate verify`

Could we actually deliver this agreement? Dry-run it here.

Agreeing is not the same as being able to deliver. This runs the agreement through our own configuration generator WITHOUT applying it and asserts the output would be valid on this system, then prints the conformance attestation to publish: one line over the digest, signed with the same key that signed our package.

Reads local state. Changes nothing.

Exit 24 means we could not deliver it, and the failing check says why.

**Arguments**

| Argument | Description |
|---|---|
| `<AGREEMENT>` | The composed agreement, as the bytes that were hashed |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--as <AS_PARTY>` | Which party we are. Read from the declaration file when omitted |  |
| `--signing-key <SIGNING_KEY>` | Sign the attestation with this Ed25519 key — the same key that signed our package (§10). Without it the line is printed unsigned and says so |  |
| `--json` | One JSON object instead of the glyph lines |  |

## `goatbuilder federate apply`

Render the access rules and configuration this agreement implies.

The only verb here that writes. The agreement is the sole input, so the release set we forward and the prefix the far side admits cannot drift apart by being typed twice.

Prints what it would write and stops. Pass --confirm to write.

**Arguments**

| Argument | Description |
|---|---|
| `<AGREEMENT>` | The composed agreement |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--as <AS_PARTY>` | Which party we are. Read from the declaration file when omitted |  |
| `--out <OUT>` | Where to write. Files land under this directory, mirroring the repo paths they belong at |  |
| `--edge-group <EDGE_GROUP>` | The ansible group the edge runs in. The generated group_vars land at `group_vars/<GROUP>/`, and `--limit <GROUP>` is what deploys them |  |
| `--partner-audience <PARTNER_AUDIENCE>` | Release-sets this partner holds an audience slot in, so the edge grants it a READ of `keys/<set>/**` and it can obtain a data key (ADR 1169 decision 3). Repeatable |  |
| `--confirm` | Write. Without this, the rendering is printed and nothing is touched |  |
| `--json` | One JSON object instead of the glyph lines |  |

## `goatbuilder federate plan`

The bounded plan of one peering before anything changes: versions, agreement digest, rendered-configuration hashes, owned resources, restarts, acceptance policy and phase 1's readiness, written to <work>/plan.json with a stable hash. Reads only; changes no host

**Arguments**

| Argument | Description |
|---|---|
| `<WITH>` | The peering name (the counterparty, as declared) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment the peering is declared on |  |
| `--as <AS_PARTY>` | Which party we are |  |
| `--edge-group <EDGE_GROUP>` | The ansible group the edge runs in (default <peering>_edge) |  |
| `--work <WORK>` | The working directory (default $FED_WORK, else /var/lib/goat-federation/<peering>) |  |
| `--no-live` | Skip phase 1's live reads of the hosts; each is reported SKIP |  |
| `--recheck` | Recheck the saved plan instead of writing one: refused when the file was altered, an input changed, or a live prerequisite fails |  |
| `--accept <ACCEPT>` | Accept this check's SKIP, as it reads now, into the plan and its hash: deploy then goes ahead while it reads exactly the same, and refuses when it reads otherwise. Only host-allocation, a check deploy does not run again. Repeatable |  |

## `goatbuilder federate backout`

Back out ONE peering: survey its hosts, confirm, remove its tunnel, SPIRE federation, edge router, republisher, forwarder mapping and core admission, and leave every other peering and the core as they were

**Arguments**

| Argument | Description |
|---|---|
| `<PARTNER>` | The partner whose one peering is removed (its sovereign id, as declared) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment the peering is declared on (checked against goatbuilder.yaml peerings:) |  |
| `--as <AS_PARTY>` | Which party we are (default: read from the agreement in the working directory) |  |
| `--edge-group <EDGE_GROUP>` | The ansible group the edge runs in (default <partner>_edge) |  |
| `--work <WORK>` | The working directory (default $FED_WORK, else /var/lib/goat-federation/<partner>) |  |
| `--dry-run` | Survey the peering's hosts read-only and print every resource the back-out would remove, per host; change nothing |  |

## `goatbuilder federate directory`

Read the peering directory (saltlick): `ls`, `show <party>`, `check <party> [--for <counterparty>]`. Reads only. `check` says, for each file a peering reads, whether it is there, not uploaded by the party, or a route the directory's release does not serve. URL from --url or $FED_DIRECTORY_URL

**Options**

| Flag | Description | Default |
|---|---|---|
| `--url <URL>` | The directory's base URL, e.g. https://directory.example. Default $FED_DIRECTORY_URL |  |

**Subcommands**

- [`goatbuilder federate directory ls`](#goatbuilder-federate-directory-ls) — Every party listed, with its expiry and the files it hosts, and the directory's release
- [`goatbuilder federate directory show`](#goatbuilder-federate-directory-show) — One party's entry, and each file it hosts with its size and sha256
- [`goatbuilder federate directory check`](#goatbuilder-federate-directory-check) — Whether a peering can be exchanged through the directory: the party's entry, its CA and SPIFFE bundle, and its package for one counterparty. Each missing item says whether the directory lacks the route (move the directory's pin) or the party has not uploaded the file (ask them to run phase 5). Exit 0 when everything is there, 1 (GB-372) otherwise

## `goatbuilder federate directory ls`

Every party listed, with its expiry and the files it hosts, and the directory's release

## `goatbuilder federate directory show`

One party's entry, and each file it hosts with its size and sha256

**Arguments**

| Argument | Description |
|---|---|
| `<PARTY>` | The party's sovereign id, as listed by `ls` |

## `goatbuilder federate directory check`

Whether a peering can be exchanged through the directory: the party's entry, its CA and SPIFFE bundle, and its package for one counterparty. Each missing item says whether the directory lacks the route (move the directory's pin) or the party has not uploaded the file (ask them to run phase 5). Exit 0 when everything is there, 1 (GB-372) otherwise

**Arguments**

| Argument | Description |
|---|---|
| `<PARTY>` | The party whose files are checked |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--for <COUNTERPARTY>` | The counterparty: check the package the party signed for it |  |

## `goatbuilder federate rotate`

Replace one key of a running peering and run the command again from the first phase it changes: `rotate <partner> leaves` (phases 8 to 14), `rotate <partner> carrier` or `transport` (phases 2 to 14), `rotate <partner> signing --new-seed <file>` (phases 3 to 5, stopping at confirmation 1 with our new key to read aloud), or on an ipsec-fips peering `rotate <partner> ipsec-leaf|ipsec-ca` (phases 11 to 14). `ca` runs in stages (docs/design/federation-key-rotation.md)

**Arguments**

| Argument | Description |
|---|---|
| `<PARTNER>` | The partner whose peering's key is replaced (the peering name, as declared) |
| `<KEY>` | The key: leaves, carrier, ipsec-leaf, ipsec-ca, transport, signing or ca. This build rotates leaves, carrier, ipsec-leaf, ipsec-ca, transport and signing, and our CA in stages (ca with a stage word; ca alone prints where its rotation stands) |
| `<STAGE>` | For `ca` only, the stage: announce, switch, retire, gap or distrust. Without it, `rotate <partner> ca` prints where the rotation stands |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--partner-holds-ipsec-ca <PARTNER_HOLDS_IPSEC_CA>` | ipsec-ca only: the partner's attestation that it placed our new IPsec CA beside its current one: the sha256 fingerprint it read back from the file it placed. goatbuilder checks the fingerprint is our staged CA's; it cannot check the partner's edge |  |
| `--retire <RETIRE>` | ipsec-leaf or ipsec-ca: run the retire step of this rotation id, which removes the set-aside key. Only once phase 14 passed here after the switch (check the partner's on the call), and only while no other rotation is under way |  |
| `--new-seed <NEW_SEED>` | For `signing` only: the file of our new Ed25519 seed, made by hand like the first (64 hex characters or 32 bytes base64). It is written over the seed this peering signs with, and the current one is kept beside it for the directory hand-over (ADR 1289) |  |
| `--next-ca <NEXT_CA>` | `ca announce` and `ca gap`: our next CA's certificate (PEM, the certificate alone) |  |
| `--compromised` | `ca gap`: the CA may be compromised; never overlapped, retired at once |  |
| `--back` | `ca switch --back`: before phase 14 passes, put back the leaves the switch replaced |  |
| `--and-retire` | `ca switch --and-retire`: switch and retire in one run, so each of our nodes restarts once: our package and the agreement name our next CA alone, and phase 8 re-issues our leaves under it |  |
| `--fingerprint <FINGERPRINT>` | `ca distrust`: the fingerprint of the partner's CA this peering stops trusting now and never trusts again (sha256:<hex>, as read aloud) |  |
| `--data-from-partner-stops` | `ca distrust` of the partner's last trusted CA: data from the partner stops until a package naming another CA is confirmed. Without it, that distrust is refused |  |
| `--env <ENV>` | The environment the peering is declared on |  |
| `--as <AS_PARTY>` | Which party we are |  |
| `--edge-group <EDGE_GROUP>` | The ansible group the edge runs in (default <partner>_edge) |  |
| `--work <WORK>` | The working directory (default $FED_WORK, else /var/lib/goat-federation/<partner>) |  |
| `--from <FROM>` | Start at this phase instead of the key's first; a start after that phase replaces nothing | `1` |
| `--dry-run` | Print the phases and commands; change nothing |  |

## `goatbuilder federate import`

A two-driver peering's import of an edge result, as a hand-off object names it: checked against the edge driver's confirm code, placed under the working directory and journaled. Built for phases 1 and 3; another phase's import refuses with GB-267 (docs/design/federation-two-drivers.md)

**Arguments**

| Argument | Description |
|---|---|
| `<WITH>` | The peering name (the counterparty, as declared) |
| `<PHASE>` | The phase whose edge result this is |
| `<RESULT>` | The result file the edge driver wrote |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--sha256 <SHA256>` | The confirm code the edge driver printed (the result's sha256, or its first digits) |  |
| `--work <WORK>` | The working directory (default `$FED_WORK`, else /var/lib/goat-federation/<peering>) |  |
| `--edge-group <EDGE_GROUP>` | Phase 3: the edge's inventory group whose host the edge half must have been measured on (default <peering>_edge) |  |
| `--ipsec-ca <IPSEC_CA>` | Phase 11 over ipsec-fips: our per-peering IPsec CA certificate (PEM), to check it issued the leaf the edge's result carries. Without it the import says the leaf's chain was not checked |  |

## `goatbuilder pins`

ONE resolution pass with TWO renderings: every listed member's group_vars pins.yml and every listed goatnet's IntentV1 artifact, from ops/pins/fleet-pins.yaml. Replaces ops/pins/generate-pins.py byte for byte. `--check` validates, regenerates and refuses drift, an unsigned or tampered intent, and a governed pin defined outside pins.yml (exit 1)

**Options**

| Flag | Description | Default |
|---|---|---|
| `--check` | Validate + diff instead of writing; exit 1 on drift |  |

## `goatbuilder promote`

Guide and observe release graduation across the goatnet ladder (ADR 1120, 1125): status, open a candidate, graduate, graduate a set, the hotfix path, review, readiness, abandon, check. Replaces ops/release/graduate.py step for step. Nothing here graduates by itself: a mutation runs only when invoked, prints what it did, and asks for --yes without a terminal (C10, ADR 1177)

**Subcommands**

- [`goatbuilder promote status`](#goatbuilder-promote-status) — Cross-rung matrix: per component, the effective value on each live rung, graded
- [`goatbuilder promote open`](#goatbuilder-promote-open) — Start a candidate: write the record, print the preprod deviation edit
- [`goatbuilder promote graduate`](#goatbuilder-promote-graduate) — Verify the hop gates, mark the record graduated, print the fold-to-fleet edit
- [`goatbuilder promote graduate-set`](#goatbuilder-promote-graduate-set) — Graduate every member of a set in one act, or refuse and name every member that is not ready
- [`goatbuilder promote hotfix`](#goatbuilder-promote-hotfix) — Expedited prod path: record + prod deviation edit; owes a backfill
- [`goatbuilder promote review`](#goatbuilder-promote-review) — The start-of-day / end-of-day review: every open record sorted by what a person must DO. Read-only
- [`goatbuilder promote readiness`](#goatbuilder-promote-readiness) — The `release-readiness-v1` document. Read-only, derived, no verdict of its own
- [`goatbuilder promote abandon`](#goatbuilder-promote-abandon) — Mark a record abandoned WITH a machine-readable reason (C8)
- [`goatbuilder promote check`](#goatbuilder-promote-check) — CI invariants C1–C10 (fail-closed, current-tree). Exit 0/1

## `goatbuilder promote status`

Cross-rung matrix: per component, the effective value on each live rung, graded

**Options**

| Flag | Description | Default |
|---|---|---|
| `--json` |  |  |

## `goatbuilder promote open`

Start a candidate: write the record, print the preprod deviation edit

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` |  |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--ref <REFERENCE>` |  |  |
| `--reason <REASON>` |  |  |

## `goatbuilder promote graduate`

Verify the hop gates, mark the record graduated, print the fold-to-fleet edit

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` |  |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--ack <ACK>` |  |  |
| `--override-runtime-health <OVERRIDE_RUNTIME_HEALTH>` | Graduate although the runtime-health gate fails; REASON and the --ack name are written into the record |  |

## `goatbuilder promote graduate-set`

Graduate every member of a set in one act, or refuse and name every member that is not ready

**Arguments**

| Argument | Description |
|---|---|
| `<NAME>` |  |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--ack <ACK>` |  |  |

## `goatbuilder promote hotfix`

Expedited prod path: record + prod deviation edit; owes a backfill

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` |  |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--ref <REFERENCE>` |  |  |
| `--reason <REASON>` |  |  |
| `--ack <ACK>` |  |  |
| `--previous-ref <PREVIOUS_REF>` | The ref being moved away from; required when fleet: has already been rewritten |  |

## `goatbuilder promote review`

The start-of-day / end-of-day review: every open record sorted by what a person must DO. Read-only

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | Limit to one component |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--json` |  |  |
| `--ack <ACK>` | Your name, filled into the printed graduate commands |  |
| `--detail` | The narrative per item: what it is, if left, if acted, command |  |
| `--no-header` | Omit the REVIEW line (a wrapper prints its own) |  |

## `goatbuilder promote readiness`

The `release-readiness-v1` document. Read-only, derived, no verdict of its own

**Options**

| Flag | Description | Default |
|---|---|---|
| `--out <OUT>` | Write the document here instead of stdout |  |

## `goatbuilder promote abandon`

Mark a record abandoned WITH a machine-readable reason (C8)

**Arguments**

| Argument | Description |
|---|---|
| `<RECORD>` |  |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--reason <REASON>` |  |  |
| `--superseded-by <SUPERSEDED_BY>` |  |  |

## `goatbuilder promote check`

CI invariants C1–C10 (fail-closed, current-tree). Exit 0/1

## `goatbuilder lock`

One holder changes a goatnet at a time (ADR 1294). `lock take <env> --purpose TEXT --for 4h`, `lock release <env>`, `lock status [<env>]`, `lock break <env> --reason TEXT`, `lock check <env>`. The record is on the overlay's `goatnet-locks` branch; join-node, standup, deploy and ansible-preflight refuse a goatnet another holder has locked (GB-510), and refuse when the lock cannot be read (GB-517)

**Arguments**

| Argument | Description |
|---|---|
| `<ARGS>` | The lock verb and its arguments, passed to ops/scripts/goatnet-lock.py |

## `goatbuilder migrate`

A goatnet's state moved to a new shape, site by site, in one command. `migrate admin-stores <env>`: the admin stores into the one database `goat_admin` (ADR 1296) through drive.sh, the services' deploys and their health; stops at the first site that fails and prints its rollback; a re-run skips finished sites; prints each site's portal and console downtime, and `--drill` writes it into the drill record

**Subcommands**

- [`goatbuilder migrate admin-stores`](#goatbuilder-migrate-admin-stores) — The admin stores (portal registry, ID console onboarding and orgs) into `goat_admin` (ADR 1296), every site of the environment in its declared order. Per site: drive.sh preflight and backup, stop the portal and the ID console, drive.sh merge, the committed `admin_stores_shared_database: true`, their deploys (the store roles, then the start), their health. Stops at the first site that fails and prints its rollback; a re-run skips finished sites. Prints each site's portal and console downtime

## `goatbuilder migrate admin-stores`

The admin stores (portal registry, ID console onboarding and orgs) into `goat_admin` (ADR 1296), every site of the environment in its declared order. Per site: drive.sh preflight and backup, stop the portal and the ID console, drive.sh merge, the committed `admin_stores_shared_database: true`, their deploys (the store roles, then the start), their health. Stops at the first site that fails and prints its rollback; a re-run skips finished sites. Prints each site's portal and console downtime

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | The environment (goatnet) whose sites move, in the order ops/goatbuilder/goatbuilder.yaml declares them |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--drill` | This run is the drill (drive.sh preflight --drill --goatnet <env>; only on the drill record's drill_goatnet). Each finished site's downtime is written into the overlay's ops/drills/admin-stores-merge/record.json |  |
| `--dry-run` | Print every site's steps and the commands they run; run and write nothing |  |
| `--ack <ACK>` | Who runs it, passed to each service's deploy (ADR 1211) | `` |

## `goatbuilder explain`

Interpret an error: a code (`GB-007`, `X-SSH-001`, `E_OFF_MESH`), or any error text — this binary's own, or a tool's words it carried (ansible, ssh, op, aws, git, gh, cosign, docker, netbird). Prints what happened, why, what to do and where to read more; `-` reads the text from stdin

**Arguments**

| Argument | Description |
|---|---|
| `<INPUT>` | A code, or words of the error. `-` reads stdin. A flag (`-o`, `--lang`) parses wherever it appears; to read text that itself starts with a hyphen, put `--` before it |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--report` | Also write the text and its interpretation to ~/.goat/error-reports/ (a file to share when the catalog does not know the error) |  |
| `--list` | List every code the catalog knows |  |

## `goatbuilder tutor`

Lessons, vimtutor-style: each names the exact command to run against a throwaway copy of a fixture (or, read-only, against this checkout), then checks what that command actually did — its exit and its rows — before the next unlocks. `tutor` shows the lesson you are on and marks it done when your runs satisfy it; `tutor <n>`, `--list`, `--reset`

**Arguments**

| Argument | Description |
|---|---|
| `<LESSON>` | The lesson to open (1..); default the first not yet done. A finished lesson opens to read again and changes nothing |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--lesson <LESSON_FLAG>` | The same as the number on its own: `tutor --lesson 2` |  |
| `--list` | Every lesson, with done / next / locked / needs-a-newer-build |  |
| `--reset` | Start over: a fresh copy of every fixture, no progress |  |
| `--workspace <WORKSPACE>` | Where the fixtures' copies, the progress and the run log live (default $GOATBUILDER_TUTOR, else ~/.goatbuilder/tutor) |  |

## `goatbuilder secrets`

The declared secrets posture (ADR 1204): which store is in force (1password, openbao, sops, git-crypt, env-file, env), what is available, how to supply what is missing, and the store's own checks. `init --env <goatnet>` writes the zero-SaaS quickstart's env file: a strong random value for every variable the goatnet's plays template, 0600, gitignored, never rotating a value already there. Same module as ops/scripts/with-secrets

**Arguments**

| Argument | Description |
|---|---|
| `<ARGS>` | store \| available \| missing NAME… \| hint NAME… \| doctor \| init --env GOATNET [--file PATH] [--force] \| exec -- CMD… |

## `goatbuilder verify`

Read every host's newest deploy-ledger row for one component and say whether it names the ref main declares (C7). Reads only; exit 3 while any host is pending or unknown. The same check `deploy --verify-only` runs

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (the pins' goatnet key) |  |
| `--group <GROUP>` | One member group of the environment instead of every member |  |
| `--dry-run` | Print what would be read and the digest required; read nothing |  |

## `goatbuilder diff`

What is different from main right now (C8): main's declared ref against each host's newest ledger row, for one component or, without one, every component of the environment, read in one pass per member group. Reads only; exit 3 on any drift or unreadable host

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key); omit it for every component |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (the pins' goatnet key) |  |
| `--all` | Every component the environment runs (the default without a component) |  |
| `--group <GROUP>` | One member group of the environment instead of every member: a site's own comparison, which another site's drift does not fail |  |

## `goatbuilder runs`

The runs this machine recorded, newest first: one row per run, with its id, verb, exit code, number of commands and arguments. Each run of a verb that drives hosts leaves a record at <state>/runs/<id>/run.json, kept until you remove it. Reads only

**Options**

| Flag | Description | Default |
|---|---|---|
| `--verb <VERB>` | Only the runs of this verb (standup, join-node, deploy, federate, ...) |  |
| `--last <LAST>` | How many runs to list | `20` |

**Subcommands**

- [`goatbuilder runs diff`](#goatbuilder-runs-diff) — Compare two recorded runs: their arguments, their inputs (value and source), their commands in order, and each phase's exit code. Reads only

## `goatbuilder runs diff`

Compare two recorded runs: their arguments, their inputs (value and source), their commands in order, and each phase's exit code. Reads only

**Arguments**

| Argument | Description |
|---|---|
| `<A>` | The first run: an id, a unique prefix of one, or `last` |
| `<B>` | The second run |

## `goatbuilder show`

One recorded run, phase by phase and command by command, each with its exit code and log, then its inputs with their sources. `-o json` prints the record itself. Reads only

**Arguments**

| Argument | Description |
|---|---|
| `<RUN>` | The run: its id, a unique prefix of it, or `last` |

## `goatbuilder history`

The deploy ledger as a timeline, newest first, on every host of the environment (C8): one row per record, with the machine, the time, the action (deploy or rollback) and the version. Each record's prior version and the operator who ran it are in `-o json`. Reads only

**Arguments**

| Argument | Description |
|---|---|
| `<COMPONENT>` | The component (a fleet-pins key or a role with a ledger) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--component <COMPONENT_FLAG>` | The component, as a flag (the same as the argument) |  |
| `--env <ENV>` | The environment (the pins' goatnet key) |  |

## `goatbuilder plan`

Write what a declarative verb would do to a plan file for review: the declared refs, the play and target, the ledger, main's commit, the transport (deploy); the artifact type and the target ref (rollback). Touches no host's state. Run it as reviewed with `apply`

**Arguments**

| Argument | Description |
|---|---|
| `<VERB>` | deploy \| rollback |
| `<COMPONENT>` | The component |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (deploy) |  |
| `--group <GROUP>` | One member group (deploy) |  |
| `--n <N>` | Steps back (rollback) | `1` |
| `--site <SITE>` | One goatnet to roll back (rollback), its `site:` in the ledger (its `site_id`). Required for a component that spans more than one goatnet; carried in the plan so apply stays narrowed to it |  |
| `--out <OUT>` | Where to write the plan |  |

## `goatbuilder apply`

Run exactly a reviewed plan. Refuses (exit 1, naming what moved) when main's declaration, the pins commit, the play or the rollback target moved since the plan was written; a changed transport is reported, not refused

**Arguments**

| Argument | Description |
|---|---|
| `<PLAN>` | The plan file `goatbuilder plan` wrote |

## `goatbuilder adopt`

Declare what an environment already runs: read every host's ledgers and propose a pins deviation for each component whose running ref differs from main's declaration. A report by default; with --yes the edits are written into a fresh worktree of main for review. Never deploys

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENV>` | The environment (the pins' goatnet key) |  |

## `goatbuilder assay`

Check that a goatnet was built correctly, layer by layer: every acceptance check that applies to the site, including the checks an operator runs with the goat CLI. The standup's acceptance phase as its own command. Reads only; exit 3 while any check fails or cannot answer

**Arguments**

| Argument | Description |
|---|---|
| `<SITE>` | The goatnet site (its `ops/ansible/group_vars/<site>_hosts` name) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--plan` | List the checks that apply to this site, by layer; probe nothing |  |
| `--only <ONLY>` | Run only these checks, by the names `--plan` prints (comma-separated) |  |
| `--var <VARS>` | Override one value for this run (`k=v`), e.g. `goat_via=user@host` for a machine that holds the goat context |  |
| `--rows-out <ROWS_OUT>` | Also write each row's verdict to this file as JSON lines |  |
| `--values <VALUES>` | Use this value set instead of deriving one from the site's group_vars (a fixture's, for a rehearsal with --plan) |  |

## `goatbuilder endstate`

Check that a goatnet is in its declared end state: every service its own declarations say it runs is deployed, running, healthy and doing its job, with its zero-trust edges wired, and nothing runs that it does not declare. Reads only; exit 3 while anything is off

**Arguments**

| Argument | Description |
|---|---|
| `<SITE>` | The goatnet site (its `ops/ansible/group_vars/<site>_hosts` name) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--facts <FACTS>` | Grade facts read earlier (`endstate.py observe`) instead of reading the hosts |  |
| `--assay-rows <ASSAY_ROWS>` | The assay's rows (`goatbuilder assay --rows-out`) for the functional grade, instead of running the assay first |  |
| `--no-assay` | Skip the assay: the functional grade then reads unknown |  |
| `--strict` | A grade nothing can observe (no health signal, no acceptance row) fails too |  |
| `--root <ROOT>` | Read the declarations from this tree instead of the repository (a fixture) |  |

## `goatbuilder survey`

How consistent the software is inside each goatnet and across the ladder's goatnets, read in one parallel pass. Reads only.

Inside a goatnet: main's declared ref against each host's newest ledger row and the containers it runs from that image (a running one; a stopped one only on a warm standby with none running), hosts of one goatnet that disagree, the goat CLI on each host against the one its goatnet serves, and what goat-get serves against main. Across goatnets: one row per component, one column per goatnet, with the ladder's grade for every difference, as promote status grades it. Exit 3 on any drift or anything unread; a difference the ladder declares is reported, not failed.

**Options**

| Flag | Description | Default |
|---|---|---|
| `--env <ENVS>` | One goatnet (repeatable); default the ladder's rungs (dev, preprod, prod) |  |
| `--all` | Every goatnet fleet-pins.yaml declares, not only the ladder's |  |
| `--intra` | Only the findings inside each goatnet |  |
| `--inter` | Only the findings across goatnets, and the matrix |  |
| `--html <HTML>` | Also write a self-contained HTML report to this file (or `survey.html` in this directory) |  |

## `goatbuilder labels`

Write the label sheet of a site's machines (ADR 1282), from the inventory. Reads the inventory only

A front, a top and a box label for each machine of an inventory group, with its name, its role in words, its rung, site and location, its persistent port and that port's MAC (a blank line until `goat_mac` is declared), and on the box its model and serial. One self-contained HTML file per paper size; print it from a browser. Every name is held to ADR 1282 first (GB-473), and a label that cannot be filled is refused (GB-474); nothing is written then.

**Arguments**

| Argument | Description |
|---|---|
| `<GROUP>` | The inventory group whose machines are labelled, directly or through its child groups (a site's group, e.g. `zagros_site`) |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--inventory <INVENTORY>` | The INI inventory [default: ops/ansible/inventory/mgmt-hosts.ini of the checkout] |  |
| `--group-vars <GROUP_VARS>` | The group_vars directory [default: the inventory's ../group_vars] |  |
| `--paper <PAPER>` | The paper size of the sheet | `both` |
| `--out <OUT>` | The directory the sheet is written to | `.` |

## `goatbuilder update`

Replace this binary with the release its goatnet serves at `get.<site>.<zone>/goatbuilder/`: the download is checked against its `.sha256` and the signed `SHA256SUMS` before anything is touched, and the swap is atomic. Already current: one row, exit 0. `--check` reads only (exit 3 when behind). The surface: `GOATBUILDER_UPDATE_URL`, else `--site` from its group_vars, else the one the last update used

**Options**

| Flag | Description | Default |
|---|---|---|
| `--site <SITE>` | The goatnet that serves goatbuilder (its group_vars site) |  |
| `--check` | Report running against served; change nothing |  |
| `--force` | Reinstall the running version (re-verifies the checksum); never an older one |  |
| `--allow-downgrade` | Install the served release even when it is older than this binary |  |

**Subcommands**

- [`goatbuilder update verify-release`](#goatbuilder-update-verify-release) — Verify a downloaded goatbuilder release without installing it: the keyless signature over `<DIR>/SHA256SUMS` (`SHA256SUMS.cosign-bundle`), with the checks `update` makes before it installs, for the release workflow of `--signer` at `goatbuilder/v<version>`; then every other file in `<DIR>` against that `SHA256SUMS`. With `--bundle`, a goat or goatbuilder release checked from its offline verification bundle, for the declared signers: signatures, digests, provenance and SBOM, and the source commit (ADR 1317). Reads only. Exit 0 verified; 1 refused (GB-261 a signature, GB-074 a file, GB-647 the bundle, GB-648 the commit, GB-649 an attestation)

## `goatbuilder update verify-release`

Verify a downloaded goatbuilder release without installing it: the keyless signature over `<DIR>/SHA256SUMS` (`SHA256SUMS.cosign-bundle`), with the checks `update` makes before it installs, for the release workflow of `--signer` at `goatbuilder/v<version>`; then every other file in `<DIR>` against that `SHA256SUMS`. With `--bundle`, a goat or goatbuilder release checked from its offline verification bundle, for the declared signers: signatures, digests, provenance and SBOM, and the source commit (ADR 1317). Reads only. Exit 0 verified; 1 refused (GB-261 a signature, GB-074 a file, GB-647 the bundle, GB-648 the commit, GB-649 an attestation)

**Arguments**

| Argument | Description |
|---|---|
| `<DIR>` | The downloaded release: its files, SHA256SUMS and SHA256SUMS.cosign-bundle |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--signer <SIGNER>` | `<owner>/<repo>` the release was built and signed in. With `--bundle`, a signer trusted beside the declared ones |  |
| `--trusted-root <TRUSTED_ROOT>` | A Sigstore trusted_root.json trusted beside the embedded public one |  |
| `--bundle <BUNDLE>` | The release's offline verification bundle (`<binary>-offline-bundle.tar`): check the signature, digests, provenance and SBOM, and source commit from it (ADR 1317) |  |

## `goatbuilder completion`

Print a shell completion script to stdout (`goatbuilder completion zsh >> ~/.zshrc`). For live candidates a static script cannot know — the sites, components and goatnets this checkout declares — wire a hook to `goatbuilder _complete` (see the generated script's header)

**Arguments**

| Argument | Description |
|---|---|
| `<SHELL>` | The shell to generate for |

## `goatbuilder docs`

The command reference: `goatbuilder docs` points at it; `--markdown` emits the whole thing, walked from the live command tree so it can never drift from `--help`

**Options**

| Flag | Description | Default |
|---|---|---|
| `--markdown` | Emit the full command reference as Markdown (for the committed reference or offline reading) |  |

