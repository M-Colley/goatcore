# Upstream upgrade process: one path for every load-bearing dependency

| Field | Value |
|---|---|
| Status | **Built:** the tool (`check`, `bump`, `patches`, `watch`, `sign-report`, `verify-report`), `check` in CI, the 7-day minimum age and the source-ref check in `bump` with the `adoption` record `check` enforces (§3.1, ADR 1324), the signed bump report (§3.2, ADR 1324 decision 9), manifests for Zenoh, NetBird and Ory, the candidate rows for Zenoh (mixed versions), NetBird (management migrates forward, mixed-version peers connect) and Ory (Kratos and Hydra migrate forward, sign-in end to end) (§4). **Written, not yet run:** the private weekly watcher and the Zenoh candidate workflow. **Designed, not built:** the remaining §4 rows, manifests for the other dependencies in the inventory |
| Decision | [ADR 1262](../adr/1262-one-upgrade-process-for-load-bearing-upstream-dependencies.md) |
| Tool | [`ops/upstream/upstream.py`](../../ops/upstream/upstream.py) |
| Manifests | [`ops/upstream/deps/`](../../ops/upstream/deps/) |
| CI | [`.github/workflows/upstream-pins.yml`](../../.github/workflows/upstream-pins.yml) |
| Ladder | [`release-graduation.md`](release-graduation.md) (ADR 1120) |

## 1. What this is

**Plain.** A new upstream version of Zenoh, NetBird, Ory or another dependency goat cannot run
without becomes, by a fixed sequence of steps, a tested candidate that a platform admin can
roll out. Every dependency goes through the same steps; only its manifest and its candidate
tests differ.

**Detail.** The steps, where each runs, and who approves:

| Step | Trigger | Runs | Where | Gate | Approves |
|---|---|---|---|---|---|
| 1. Manifest | — | `ops/upstream/deps/<name>.yaml` holds version, facts, rules, patches, moves-with | goatcore, goatstuff | `upstream.py check` in CI on every pull request | goat-owners review |
| 2. Watch | Weekly schedule or by hand | `upstream.py watch --json`: newer releases of the dependency and its companions, keyword hits in release notes, carried patches whose upstream pull request has shipped | Private overlay (scheduled workflow, one private issue per dependency) | None; a notice | — |
| 3. Assess | The issue | An engineer reads the notes against our findings and patches and writes go or no-go in the issue | Private issue | Written decision | One platform admin |
| 4. Bump | Go, and the release is 7 days old (§3.1) | `upstream.py bump <name> <version> --src <upstream checkout> --set fact=value --lockfiles` writes the bump report (§3.2); deletes patches whose fix shipped; `patches --src` proves the rest still apply | A branch in goatcore (and goatstuff) | `bump` refuses a younger release and a `source_ref` outside the release; a person signs the report; `check` passes; the image builds apply every remaining patch | goat-owners |
| 5. Embargo stop | Before first push | The private public-push scan refuses a push that changes a file an open embargo's patch changes | Operator laptop and session hooks | Fails closed | Embargo owner, in writing |
| 6. Build | Candidate branch pushed | The dependency's existing image workflows, dispatched on the branch (a workflow that calls `_image-build.yml`, such as `netbird-mgmt-fips-image.yml` or `ory-fips-image.yml`, builds there without publishing; its image is published from `main`); when the tree pins images built from itself (Zenoh's router images), a second `bump --set` points those pins at the candidate builds | goatcore CI | Plugin or service boot test, FIPS probe where applicable | — |
| 7. Candidate suite | Build green | `upstream-candidate-<name>.yml` (§4), dispatched with the candidate image; reusable rows in `ops/upstream/candidate/<name>/` | Private overlay CI on throwaway runners (finding rigs and advance builds are private) | Every row passes; results attached to the candidate record | — |
| 8. Ladder | Suite green | `graduate.py` moves the pin up the dev, preprod and prod rungs with a soak per rung; clients and partner text follow the server via `coupled_with` | Private overlay | ADR 1120 gates, rollout preflight (ADR 1211) | A platform admin per rung, by explicit instruction. Never automated (ADR 1177) |

## 2. Dependencies in the process

**Plain.** A dependency is load-bearing when a goatnet stops working without it and moving it
needs more than a digest bump: a schema migration, clients that must move too, or patches we
carry. Those get a manifest. Everything else stays with Dependabot.

**Detail.** Version, patches and companions per dependency, read from the tree on 2026-11-26:

| Dependency | Ours | Upstream latest | Carried on top | Moves with it | Manifest |
|---|---|---|---|---|---|
| Zenoh (router, rocksdb plugin, Rust, Python, TypeScript clients) | 1.9.0 | 1.10.2 | 7 patch files in `ops/zenoh/pqc-image/patches/` (F-253, F-268, F-524, F-614, PQC, FIPS, one backport); the vendored `zenoh-link-tls` at `vendor/zenoh-link-tls`, one copy | Every fabric service, partner clients, partner-facing portal text | [`zenoh.yaml`](../../ops/upstream/deps/zenoh.yaml) |
| NetBird (management built here as netbird-mgmt; dashboard; stock fallbacks) | 0.85.0 (source; fleet image moves on the ladder) | 0.85.0 | 3 patch files in `ops/netbird/patches/`, 2 client patches in `ops/netbird/client-patches/` applied by no build here; goat-client embeds a fork branch | Dashboard, host agents, goat-client, goat-relay | [`netbird.yaml`](../../ops/upstream/deps/netbird.yaml) |
| Ory (Kratos, self-service UI, Hydra) | Kratos 1.3.1, Hydra 2.3.0 | 26.2.0 (one calendar version for both) | 5 patch files in `ops/ory-consent/patches/` | Consent image, goat-id-console, every sign-in | [`ory.yaml`](../../ops/upstream/deps/ory.yaml) |
| AWS-LC FIPS (`aws-lc-fips-sys`, with `aws-lc-rs`, rustls and rustls-webpki held to it) | 0.13.11 (AWS-LC FIPS 3.1.0, CMVP 5298/5314) | set by the CMVP certificate, not the release calendar | none | the data router FIPS image and its fips-probe; every Rust crate built with `aws-lc-rs` `fips` | [`aws-lc-fips.yaml`](../../ops/upstream/deps/aws-lc-fips.yaml) |

Further rows are added as each dependency's manifest lands; the full inventory with every
pinned location is kept beside the fleet pins in the private overlay, because it names where
each goatnet runs what.

### Upgrade plans for the three named dependencies

**Zenoh 1.9.0 → 1.10.2.** 1.10.2 fixes the QUIC admission stall (upstream #2719, fixed by
#2805) and ships the querier deadlock fix we backported (#2635), so that patch drops. The F-253,
F-268, F-524, PQC and FIPS patches apply unchanged to the 1.10.2 source; the zenoh-link-tls
stream change (F-614) is re-vendored at 1.10.2 and its router patch rebased after F-253.
Upstream main carries the fixes for F-253 (#2919) and the link-tls defect (#2910); the first
release containing both drops two more patches and every vendored copy. goatstuff moves after
goatcore: three of its workspaces take `panoscope-core` from goatcore by git ref.

**NetBird 0.71.4 → 0.85.0 (source moved; the fleet image moves on the release ladder).**
Three patches rebased onto v0.85.0 (`1cbd780b`): `skip-migrations` (also gating the access log
store's AutoMigrate, which left the main store's model list in 0.83), `auto-peer-name`, and
`service-user-token-bootstrap` (its `--datadir` binds upstream's admin-command variable). Dropped:
`peer-id-bound-relay-tokens` (off everywhere; upstream #8493 in 0.84.0 is its upstream form) and
`setupkey-user-id-stamp` (never called, F-237). The two ADR 1081 client patches left the
management build for `ops/netbird/client-patches/`. From 0.83.0 the
`peers.peer_status_connected/last_seen/session_started_at` columns are no longer written;
goatcore's SQL readers read `peer_connections` and `management_instances` when those tables exist
and the old columns otherwise. From 0.78 management reads `public_id` of groups, policies, routes and nameserver groups as a non-null string and backfills it only when it starts with migrations on, so goatcore's direct SQL writers (`mgmt-host-bootstrap create-account`, `goat-netbird-account-init.yml`) set it where the column exists. The tables 0.83 to 0.85 add stay out of the `netbird_mgmt` repset,
so liveness is per site ([ADR 1306](../adr/1306-netbird-0-85-tables-stay-out-of-the-management-repset.md)),
and a joiner of an upgraded goatnet adds the columns a fresh schema lacks before its seed (same
ADR). Relay: a 0.85.0 management issues the legacy relay token, and its clients send the version 1
`Auth` message `goat-relay` accepts, unless management's `PeerAuth.SigningKeyFile` is set; no goat
configuration sets it (watch row 9). Rollback is a pgBackRest restore. The stock management and
relay images stay at their pins until the rollout (ADR 1303).

**Ory → 26.2.0.** Skip 25.4.0 (the only release hit by the pagination-token SQL injection
advisories, fixed in 26.2.0). All five consent patches carry; `verify-patched.sh` decides on the
rebuilt image. Kratos 26.2.0 adds columns and a backfill on replicated tables, so it moves a
whole goatnet in one window; Hydra's migrations are site-local and move site by site. Retest:
`/admin/sessions` loses `x-total-count`, the verified-address login behaviour, the login-form
double-submit guard.

## 3. The manifest

**Plain.** One YAML file per dependency is the only place its version is written by hand.
Every other place either matches it or fails CI.

**Detail.** Keys (see [`zenoh.yaml`](../../ops/upstream/deps/zenoh.yaml) for a full example):

| Key | Holds |
|---|---|
| `version` | The version of record, quoted |
| `upstream` | `github` repo (or `pypi`, `npm`, `docker`), `companions` released in lockstep, `watch_keywords` matched against release notes |
| `facts` | Values that change with a release: image digest, plugin checksums, toolchain. `bump --set NAME=VALUE` rewrites each; `series` (major.minor) follows the version by itself |
| `rules` | Where the version appears. Kinds: `cargo` (every Cargo.toml is an exact `=X` pin, every Cargo.lock agrees), `pip`, `npm`, `gomod`, `text` (named files, a regex with named groups `v` and fact names), `regex` (the same across globs), `forbid` (a shape that must never appear: a retired image, a tag without a digest) |
| `lockfiles` | Commands that regenerate lock files; `bump` prints them or runs them with `--lockfiles`. Lock files are never text-edited |
| `patches` | Each carried patch: `file`, `finding`, `purpose`, `upstream_pr` or `upstream_issue`, `fixed_in` (first release containing the fix, or null). `bump` names every patch whose `fixed_in` is reached. `patch_dirs` makes an unlisted patch file fail `check` |
| `moves_with` | What follows the server up the ladder, in order |
| `candidate_suite` | The workflow that tests a candidate |
| `adoption` | Written by `bump`: `version`, `published` (upstream's date), `published_from` (the GitHub release, or `--published` by hand), `adopted` (the bump's date, UTC), and `fast_path` (an advisory id) when the release was taken early. See §3.1 |

A line carrying `upstream-pin: allow` is skipped by every rule; use it for a historical
mention, never for a pin. `<name>.private.yaml`, present only in an assembled tree, is merged
into the manifest and carries rules and patches that must not be described publicly. Its
top-level `exclude` (path globs) removes paths from every rule: private places that keep a
version on purpose, such as deploy records, frozen snapshots and values the release ladder moves.

### 3.1 Minimum age and the fast path

**Plain.** goat adopts an upstream release only once it has been public for seven days. Most
malicious releases are found and pulled within hours to two days, so the week keeps goat out of
them. An urgent security fix normally does not wait: it is backported.

**Detail.** `bump` reads the upstream GitHub release of the version (tag `v<version>` or
`<version>`) and refuses it when it was published less than 7 days ago, printing the first date
it will take it. A dependency with no GitHub release for the version (AWS-LC FIPS's crate)
passes `--published YYYY-MM-DD` read from its registry; `bump` refuses `--published` when upstream has a
GitHub release for the version and the dates disagree, and the `adoption` record says where the date came
from (`published_from`). Dates are compared in UTC, the calendar of GitHub's `published_at`. When the bump sets `source_ref`, the
commit must be the release tag's commit or an ancestor of it in the upstream repository; a
commit reachable only from a fork is refused.

The fast path for a security fix, in order of preference:

1. **Backport.** Apply the upstream fix commit as a patch to the version already soaked, list it
   under `patches` with its advisory, and climb the ladder through the hotfix record. The
   version of record does not change, so the minimum age does not apply.
2. **Early adoption.** When the fix cannot be backported, `bump <name> <version> --fast-path
   <advisory id>` (`GHSA-…`, `CVE-…`, `RUSTSEC-…`, `GO-…`) takes the younger release and records
   the advisory in the manifest's `adoption` record, where the pull request's reviewer reads it.
   ADR 1324 decision 2 makes a code owner's review required for `ops/upstream/`.

`bump` writes the `adoption` record on every bump. `check`, which runs in CI, refuses a
manifest with no record, a record that names another version (a version edited by hand), or a
recorded age under 7 days with no fast path. goatcore's four manifests at the versions they held when
the minimum age began (`PRE_GATE` in `upstream.py`, and for NetBird the `source_ref` it held then,
`PRE_GATE_REF`) may lack a record until their next bump; a `source_ref` move needs the record and its report.
goatstuff's three manifests, which goatstuff's CI checks with this `upstream.py`, are in `PRE_GATE` at the
versions they held when the bump report began: they carry a record, and need a report from their next bump.

### 3.2 The bump report

**Plain.** Before a load-bearing upstream moves, a person reads what changed upstream and signs
that they read it. A malicious change that waits out the seven days still has to pass a reader.

**Detail.** `bump --src DIR` reads an upstream checkout that holds both versions' tags (or the
`source_ref` commits) and writes `ops/upstream/reports/<name>-<version>.md`. The From and To refs
are the manifest's `source_ref` fact when it has one, else `v<version>` or `<version>`;
`--from-ref` and `--to-ref` name them for an upstream that tags its releases another way (for
example `aws-lc-fips-sys/v0.13.11`). A manifest with a `source_ref` fact needs `--set
source_ref=<the release's commit>` on every bump; `--to-ref`, if given, must equal it, and
`--from-ref`, if given, must equal the pinned `source_ref`. `bump` resolves both refs before it
changes any file and writes the report before the pins and the manifest, so a ref it cannot resolve
or a report it cannot write leaves them untouched. `bump` refuses a shallow clone (its history between
the refs may be cut short), a range with no commit (the To ref is the From ref or an ancestor of it),
and the version already pinned unless `source_ref` changes, so a signed report is never replaced by
one over an empty range:

| Section | What it holds |
|---|---|
| Header | Upstream, the From and To refs with their commits, publish and adoption dates, the fast path if any, commit and file counts |
| Lock file changes | Every `go.mod`, `go.sum` and `Cargo.lock` entry added, removed or moved, per file (a `go.sum` `/go.mod` line is its own entry). Only names and versions are compared: a checksum, source or replace target that changes under the same version is not listed, and the section tells the reader to read each lock file's diff |
| Build scripts and workflows changed | Upstream's `.github/`, Makefiles, Dockerfiles, shell scripts, `build.rs`, release configuration and similar, with line counts |
| Authors with no commit before the From ref | Names new to the project in this range |
| Commits | Every non-merge commit in the range |

Paths are read raw (`git diff -z`) and escaped only where the report shows them. `bump` records
the report's path and SHA-256 in the `adoption` record. The reader signs it with
`upstream.py sign-report <name> --key <ssh key> --principal <name>` (`ssh-keygen -Y sign`,
namespace `goat-upstream-bump`), which writes `<report>.sig` and `report_signer`; it signs a copy
and replaces the old signature only when the new one exists, then replaces the manifest by renaming
a complete copy over it, restoring the old signature if that fails. `check` refuses a manifest past its
`PRE_GATE` version whose report is missing, edited since `bump`, unsigned, or for another subject:
`check`, `sign-report` and `verify-report` each compare the report's dependency, To version and To
ref with the manifest's `name`, `version` and `source_ref`, and its Published, Adopted and Fast path
rows with the `adoption` record (a record with no `fast_path` matches only `none`). A report that has to be redone (edited,
or for another subject) is redone from the state before the bump, since `bump` refuses the version
already pinned. Commit any other edits to the files the bump changed (`git status` lists them: the
manifest, the files `bump` listed as rewritten, any lock files `--lockfiles` regenerated, and the
version's earlier report and signature when a same-version `source_ref` correction wrote over them), take
those files back (`git revert` the bump's commit; before it is committed, `git restore --staged
--worktree <files>`, which restores from `HEAD`), and run `bump` again. The report of a bump to a new version
needs no restore, tracked or not: `bump` writes it again in place and removes its old
signature.
`verify-report` checks each signature against OpenSSH `allowed_signers` lines; in CI they come from
the repository variable `UPSTREAM_REPORT_SIGNERS`, because committed SSH public keys are refused
(`ops/ci/check-no-identity-spillage.sh`).

The signers are the members of the `goat-owners` team, the people who approve changes to the paths
`CODEOWNERS` assigns them. Each key is one line, `<GitHub login> namespaces="goat-upstream-bump" <key>`,
with the key copied from the SSH signing keys GitHub lists for that login
(`gh api users/<login>/ssh_signing_keys`), and the signer passes the same login to `sign-report
--principal`. Only a key the person alone holds is listed: a key an agent or a shared host signs
commits with is not, since it would let that agent sign a bump report. A member with no such key
on GitHub is added once they register one. A change to the team or to a member's signing keys is
followed by the same change to the variable, made by a repository administrator.

## 4. Candidate suites

**Plain.** Before a new version goes anywhere near a goatnet, CI starts it on throwaway hosts
and runs the checks that our past failures with that dependency taught us.

**Detail.** Common rows, then the rows each dependency adds. Each row's status is in its last column; a built row is a script under [`ops/upstream/candidate/`](../../ops/upstream/candidate/).

| Row | Applies to | Pass bar | Status |
|---|---|---|---|
| Service or plugin boots from the candidate image | All | Healthy within its start timeout; plugins load (exact compiler match, F-122) | built for NetBird management, Kratos and Hydra (inside their rows); designed, not built for the Zenoh plugins |
| Old clients against the new server, new clients against the old server | Zenoh, NetBird | Publish, subscribe, query and liveliness round-trip both ways; NetBird peers connect through management, signal and relay at mixed versions | built: `zenoh/mixed-version.sh`, `netbird/migrate-and-peer.sh` (stock signal and relay; designed, not built: goat signal-server and goat-relay) |
| Access-control proofs | Zenoh, Ory | `ops/ansible/roles/goat-zenoh/tests/isolation-proof.sh` and `rr3p-live-proof.sh` pass; Ory permission checks return the recorded answers | designed, not built |
| Schema migration forward on a copy | Ory, NetBird management, PostgreSQL | Migrations complete on a restored copy; services start on the result; replication keeps applying | built for Ory and NetBird management on one database, fresh or restored from a dump: `ory/migrate-and-sign-in.sh`, `netbird/migrate-and-peer.sh`. Designed, not built: replication across two Spock sites, PostgreSQL itself |
| Finding rigs | Zenoh | F-253 accept-loop repro, F-268 and F-524 wedge rigs, M-119 slow-subscriber rig: each meets the bar recorded in its finding | designed, not built |
| Advanced Pub/Sub catch-up | Zenoh | A late subscriber receives history within the configured window | built: history check in `zenoh/mixed-version.sh` |

## 5. Public and private

**Plain.** Everything generic is public; anything that would show which fixes we carry for an
undisclosed problem, or where our goatnets run what, is private.

**Detail.**

| Piece | Lives in | Why |
|---|---|---|
| `upstream.py`, public manifests, CI check, reusable candidate rows | goatcore (goatstuff carries its own manifests) | Generic; reveals nothing beyond the public tree |
| Candidate workflows, finding rigs | Private overlay | The rigs reproduce findings, and candidate builds during an embargo are private |
| Weekly watcher schedule and its issues | Private overlay | The issue lists every patch and its upstream state |
| `<name>.private.yaml` | Private overlay, merged by `assemble.sh` | Embargoed patches and their paths; `exclude` for private places that keep a version on purpose |
| Embargo stop | Private public-push scan | Already refuses a public push touching an open embargo's files |
| Ladder records, `coupled_with`, inventory with fleet pins | Private overlay | Name goatnets and their pins |

## 6. Adding a dependency

1. Write `ops/upstream/deps/<name>.yaml`: version, upstream, facts, rules, patches.
2. Run `python3 ops/upstream/upstream.py check <name>` until it passes, tightening rules
   until every load-bearing place is matched (the count is printed).
3. Add reusable rows under `ops/upstream/candidate/<name>/` and an `upstream-candidate-<name>.yml` workflow in the private overlay with the rows from §4 that apply.
4. Add the dependency to the private watcher's list and its `coupled_with` links in the
   fleet pins.
