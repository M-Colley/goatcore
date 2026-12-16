---
name: goatbuilder
description: "Build, deploy, prove and change a goatnet with the `goatbuilder` CLI: stand up a site, join a node, deploy or roll back a component, release through the ladder, federate with a partner, build an offline bundle, take the goatnet lock, set up secrets, read state (status, verify, diff, survey, assay, endstate, runs, show) and interpret a GB-NNN error. Use when someone names a goatbuilder verb or a GB code, asks to stand up, join, deploy, roll back, release, federate or tear down anything on a goatnet, or asks whether a goatnet is converged or in its end state. Use BEFORE running an ops/scripts/*.sh or ansible-playbook by hand against a goatnet: goatbuilder replaces those scripts step for step and adds the lock, the ledger and the verification. Examples use the synthetic goatnet zagros. For the `goat` operator CLI, see the goat-cli skill; for a one-host goatlite, the goatlite skill."
allowed-tools: Bash, Read, Grep, Glob
audience: both
---

# The `goatbuilder` CLI

The tool that takes a goatnet from declared to converged to verified. Source:
`crates/goatbuilder`. Build it with `cd crates && cargo build --release -p goatbuilder`.
The book is `docs/reference/goatbuilder/` (start at `README.md`).

**The command reference is generated, and it is current.**
`docs/reference/goatbuilder/command-reference.md` is `goatbuilder docs --markdown` of this tree:
every verb, argument and flag. A test in `crates/goatbuilder` fails when it differs from the
binary, and `ops/ci/check-skills-current.py` fails when this skill names a verb or flag the
reference does not have, or leaves a top-level verb out. Read the reference for any flag this
page does not show. Every error code has its page in `docs/reference/errors/`, and
`goatbuilder explain <code or pasted text>` prints it. An installed binary may be older than
the tree: run `goatbuilder --version`, and `goatbuilder update --check` on a goatnet that serves it.

## The method

1. **Read before you change.** Start with the read-only verbs; they are safe anywhere.
   `goatbuilder doctor --env zagros` (add `--site <site>` to list every missing input of a
   standup at once) says what a run needs before anything is cut.
2. **Dry-run every declarative verb first.** `deploy`, `rollback`, `standup`, `join-node`,
   `teardown`, `federate`, `bundle`, `release` and `fastlane` take `--dry-run`, which decides
   everything, prints every phase and command, and touches nothing.
3. **Take the goatnet's lock for a change that spans runs.** `goatbuilder lock take zagros --purpose TEXT --for 4h`,
   then `lock release zagros`. `join-node`, `standup` and `deploy` refuse a goatnet another
   holder has locked (GB-510) and refuse when the lock cannot be read (GB-517). `goatbuilder lock status`
   says who holds what.
4. **Attribute it.** `--ack <name>` names the person on `deploy`, `release`, `fastlane`,
   `standup` and `promote graduate`; a run without it is refused where the contract needs it.
5. **Resume, never restart.** Every phase is idempotent. A stopped run resumes with
   `--from <phase>`; `goatbuilder runs` lists recorded runs and `goatbuilder show last` prints
   one phase by phase with each command's exit and log. `goatbuilder runs diff <a> <b>` compares two.
6. **Believe the exit code, not the colour.** Unknown is not done: a machine whose ledger
   cannot be read is `unknown`, and the verb exits 3.

Without a terminal a declarative verb needs `--yes` (GB-008). `-o json` gives one clean
document for a program at every verbosity; `--progress json` streams events on stderr.

## Which verb

| Reach for | When |
|---|---|
| `goatbuilder validate` | Is the config well-formed? Offline, no hosts |
| `goatbuilder doctor` | Everything a run needs: deps, fresh checkout, transport, inputs (`--site`), credentials (`--credentials`), a target type's machines (`--target`) |
| `goatbuilder secrets` | Which secret store is in force and what is missing; `secrets init --env zagros` writes the zero-SaaS env file |
| `goatbuilder status` · `goatbuilder verify` · `goatbuilder diff` · `goatbuilder history` | Declared against recorded per machine, one component's ledger, drift from main, the ledger as a timeline |
| `goatbuilder survey` | Software consistency inside each goatnet and across the ladder, in one pass |
| `goatbuilder assay` | Was this site built correctly: every acceptance check, layer by layer (`--plan` lists them) |
| `goatbuilder endstate` | Is the site in its declared end state: everything declared running and healthy, nothing undeclared |
| `goatbuilder deploy` | Put main's pin for one component onto one goatnet and prove it from every host's ledger. `--node` for one machine |
| `goatbuilder preflight` | Before a rollout: state, rollback and scope of a component; `deploy` runs it first |
| `goatbuilder plan` · `goatbuilder apply` | Write a deploy or rollback to a plan file for review, then run exactly that plan |
| `goatbuilder rollback` | Back to the N-th previous ref from the on-host ledger. `--list` and `--status` read only. Exit 3 refused unsafe, 4 manual steps printed |
| `goatbuilder adopt` | Propose the pins for what an undeclared environment already runs. Never deploys |
| `goatbuilder pins` | Render every pins.yml and intent from `ops/pins/fleet-pins.yaml`; `--check` refuses drift |
| `goatbuilder obs-targets` | Write a site's `obs_scrape_targets` from its core machines' LAN addresses in the inventory (ADR 1326, GB-684). `--check` refuses drift; `--dry-run` shows the file |
| `goatbuilder release` | A release candidate from a tag through the dev goatnet to preprod; `--from prod` after the soak |
| `goatbuilder promote` | The ladder: `promote review` (what a person must do today), `status`, `open`, `graduate`, `hotfix`, `abandon`. Nothing graduates by itself |
| `goatbuilder fastlane` | One merged commit to every goatnet, the deliberate exception to the ladder. Needs `--reason` and `--ack` |
| `goatbuilder mitigate --list` | Before choosing a mitigation for an advisory: each component's exposure, its switch (firewall-close, stop, ...) and what the switch breaks, from its `mitigation:` stanza (ADR 1340). Reads only |
| `goatbuilder standup` | A site from nothing to verified, 14 phases. `--from`/`--to` to resume or stop; `--bundle` for an offline site |
| `goatbuilder join-node` | One more machine of a class (core, obs, breakglass, network-jump, phone) at a live site. `--slots` reads replication slots; `--reseed` rebuilds a node from its founder |
| `goatbuilder admit-site` | At the hub, before a site joins the Spock mesh: records the hub's admission of that site with a reason, an expiry and who acks it (ADR 1309, GB-646). `join-node` refuses a site the hub has not admitted |
| `goatbuilder extract` | Before a site is rebuilt from nothing: one site's people, machine slots and processes as a signed `goat-site-extract/v1` file, read at the hub with named columns only and signed by a person on `goatnet_rebuild_approvers` (ADR 1237, GB-651, GB-652). `--mode hygiene` or `--mode eviction --scope <sites> --compromised-since <RFC 3339>` is signed into it (ADR 1319, GB-672); beside it a signed `<site>-<time>.drift.json` lists the NetBird settings the configuration does not declare. Reads only |
| `goatbuilder endpoint-evidence verify` | In an eviction rebuild, before a machine re-enrols: each approver-signed `goat-endpoint-evidence/v1` record is accepted only for a fresh install from media on `goatnet_known_good_media`, for this eviction and a machine of the extract; otherwise held (ADR 1319 decision 6, GB-676). `--json` for the validation record. Reads only |
| `goatbuilder rebuild-check` | Before an eviction rebuild: the root-of-trust check of ADR 1319 decision 8, six rows (release from its offline bundle, images, configuration commits, approvers' hardware keys, offline CA, administrative workstation), each PASS, FAIL or NOT BUILT; rows 4 to 6 read signed records (`--workstation`, `--ca-custody`, `--token-statement`) made for this eviction (`--scope`, `--compromised-since`); refused unless every row passes (GB-673). `--json` for the validation record. Reads only |
| `goatbuilder restore-check` | In an eviction rebuild, before a restored object or file store is loaded: `--kind files` walks it and refuses executables, scripts, keys and certificates, `authorized_keys`, images and archives it cannot look inside, systemd units, cron entries and links, naming each path; `--kind postgres` refuses a pg_dump archive holding anything but tables and their rows, or identity table rows (ADR 1319 decision 9, GB-674). `--json` for the validation record. Reads only |
| `goatbuilder import` | After a rebuilt site has joined: verify its extract (signed by an approver, this goatnet's and site's, read at the hub; GB-675), sort each element into a tier, run the checks the extract can answer, list indicators of concern, and write the signed `<site>-<time>.validation.json` and the review page `<site>-<time>.review.json`. Report-only: holds and releases nothing. `--approve <page>` (another approver, not on the page) signs the page's approval (GB-681) |
| `goatbuilder migrate admin-stores` | A goatnet's admin stores into the one database `goat_admin` (ADR 1296), every site in one command through `drive.sh`, stopping at the first site that fails with its rollback. `--dry-run` first; `--drill` on the drill goatnet. Each site commits `admin_stores_shared_database: true` and `admin_stores_merge_offhost` first (GB-592) |
| `goatbuilder teardown` | Standup's mirror; records are kept. `--services` stops services and keeps data |
| `goatbuilder bundle` | Every image, file and (with `--ubuntu 24.04`) package a site needs, for a standup that downloads nothing |
| `goatbuilder grow` | Hand a goatlite over to the full configuration |
| `goatbuilder federate` | A sovereign peering end to end: `federate <partner>` at a terminal, or one stage (`plan`, `deploy`, `test`, `status`), `federate backout`, `federate rotate`, and the six package verbs `init`, `lint`, `compose`, `diff`, `verify`, `apply` |
| `goatbuilder image` | Build a hardware model's golden image one proven step at a time |
| `goatbuilder labels` | The printable label sheet of a site's machines, from the inventory |
| `goatbuilder update` | Replace this binary with the release its goatnet serves, checksum and signature checked. `update verify-release` checks a download without installing |
| `goatbuilder explain` | An error code or pasted error text: what happened, why, what to do. `--list` every code |
| `goatbuilder tutor` | Lessons that run each verb against throwaway fixtures |
| `goatbuilder completion` · `goatbuilder docs` | Shell completion; the command reference |

The older scripts each verb replaces are in `docs/reference/goatbuilder/appendix-b-script-equivalents.md`.
Prefer the verb: it reads the lock, writes the ledger and verifies, which the script does not.

## Rehearse without hosts

`--mock <fixture-dir>` runs a verb against a fixture: no registry, no transport, deterministic.
`goatbuilder --mock <fixture> standup zagros --site zagros-a` rehearses a whole standup. The
fixtures and the contract they test are in `docs/design/goatbuilder-conformance.md`.

## Exit codes

`0` ok · `1` refused, a precondition failed (the report names it and the fix) · `2` usage, or
names something the config does not declare · `3` not converged, pending, unknown or drifted
(for `rollback` and `teardown`: refused as unsafe) · `4` guided, manual steps printed.
Chapter 6 of the book (`docs/reference/goatbuilder/06-contract.md`) has the contract C1 to C11
behind them.

## Before you push

Run the gates for what you touched (`CONTRIBUTING.md`, "Gates"). Then, for the pull request:

- **Scan its text before posting it.** `git public-text-scan < pr-body.md` scans a title, body or
  comment with the leak gate's name list and prints `hit on line N`, never the name. Reword any line
  it names; the example goatnet is `zagros`. The `leak-gate` check scans only after the text is
  public, and GitHub keeps every earlier version in the edit history.
- **If a name reached a public page:** rename it in place; scan the branch's commit messages and
  comments for the same name; see `leak-gate` pass on the new text; delete each earlier revision in
  the web UI (**edited**, the revision, **Delete revision from history**); record it in the
  maintainers' private register without the name. The steps are in `CONTRIBUTING.md`, "If
  identifying text reached a public page".

## Where to read more

| Question | Read |
|---|---|
| A worked procedure (first session, deploy, release, rollback, founder site, joiner site, peering) | `docs/reference/goatbuilder/11-workflows.md` |
| Which secret store, and what a run reads | `docs/reference/goatbuilder/04-secrets.md` |
| How a run reaches hosts, and doors | `docs/reference/goatbuilder/05-reaching-hosts.md` |
| A refusal or a failed phase | `docs/reference/goatbuilder/12-errors.md`, then `goatbuilder explain` |
| A standup's phases | `ops/goatbuilder/standup-dag.yaml` and `docs/reference/goatbuilder/10-sites.md` |

## Before you push a change to goatcore

Changing goatcore itself (code, docs or this skill): run `ops/ci/local-gates.sh` before every push; the [ci skill](../ci/SKILL.md) covers it.
