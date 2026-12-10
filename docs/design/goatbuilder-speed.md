# goatbuilder speed — a goatnet in an hour, a node in fifteen minutes, a burn-down in fifteen

| Field | Value |
|---|---|
| Status | **Built; the hour not yet measured on hardware.** Built: SSH multiplexing for direct hosts, per-phase timing, a static required-input scan as a phase-1 gate, phase 12 in dependency waves (`--parallel`), the bot-token pause removed, phase 8 enrolment as a scripted step, a parallel pre-pull of every pinned image, the site cache on the obs host, and a teardown with a built way down for every step that is not refused, in both avenues. The autoinstall seed per node class is built and **Status: WIP, not for production use — gate: a timed host baseline on a seeded Karbon 801 against a stock one, recorded as a measurement** |
| Design | [goatbuilder.md](goatbuilder.md) §"Standing up a goatnet in an hour" · [phoenix-architecture.md](phoenix-architecture.md) · [ADR 1201](../adr/1201-two-avenues-scripts-documented-cli-supported.md) (both avenues) |
| Targets | founder site declared → verified ≤ 90 min for 1.0, ≤ 60 min after it · one new node ≤ 15 min · burn-down to nothing, records kept ≤ 15 min. Each is a goal, with 10 minutes' leeway (decided 3 Dec 2026; recorded in row C1 of [goatbuilder-v1-gate.md](goatbuilder-v1-gate.md)) |

## Where the day goes

Past buildouts took a day or more. Most of that time was not Ansible running.
It was a run stopping on a defect, the defect being fixed on main, and the run
resuming. Each defect cost a stop, a diagnosis, a pull
request and a resume. The runtime itself is the second cost.

Ranked by the minutes each costs a founder standup:

| # | Time sink | Cost before | Lever and status | Saving |
|---|---|---|---|---|
| 1 | Defects found during the run, one stop each | hours to days; the inchworm skill's case: 16 runs of a 5-min play to find 12 missing inputs, 80 min | **built**: `goatbuilder doctor --site <s>` and the phase-1 gate in both avenues scan every play the plan reaches for inputs it requires and secrets it reads, in one pass | **measured**: one scan takes 6–13 s per site. **Modelled**: each input it names is one stopped run avoided |
| 2 | A fresh SSH connection per Ansible task | 62–133 min | **built**: multiplexing for direct hosts | **modelled** from M-120's measured per-call cost: 14–30 min remain |
| 3 | Human pauses | each one waits on a person; any absence adds hours | **built**: the bot step reads its token and continues; phase 8 enrols the hosts and re-mints the router certificate with no one at the keyboard. Phase 11 stays a person: the first NetBird token needs a browser login | two stops removed; phase 11 is the one left |
| 4 | Serial phase-12 steps | 16 steps one after another | **built**: every step declares `needs:`; `--mode max-speed` runs them in 6 waves | **modelled**: 14 step-durations become 6, about 8 min at a minute a step |
| 5 | Host baseline + LUKS per host (215 tasks) | 10–20 min per host (**modelled**) | **built, WIP**: an autoinstall seed per node class (`node-seed.py`); unproven until a seeded host is timed | **modelled**: 3–5 min per host |
| 6 | Image pulls per role | unmeasured | **built**: every pinned image pulled on the box in parallel between phases 2 and 5; the obs host runs apt-cacher-ng and a registry mirror, and a core host that declares `site_cache_host` uses both, with fallback to upstream | pre-pull: phases 3–4 overlap the pulls. Cache: apt and Docker Hub pulls on rebuilds and joiners, not the first standup; ghcr.io images do not go through it (below) |
| 9 | The relay's renewal proof (`certbot renew --dry-run`, a full ACME round trip with a DNS propagation wait) inside phase 7's relay tier | minutes, on the critical path of an internet site | **built**: a run that reaches phase 13 tells the relay tier to leave it (`relay_renewal_proof_later=true`), runs it as `relay-renewal-proof.yml` beside phases 8 to 12, and joins it before acceptance, which a failed proof stops (GB-500); a run that ends earlier proves renewal inside the relay tier as before, and a resume from phase 8 to 12 runs the proof again. The proof runs in its own process group, which a run that stops before the join kills (the script by an EXIT trap, the binary by a guard and a watcher on its own pid); certbot on the relay, under Ansible's async, ends by itself, and the next proof waits for it. `--mode sequential` joins it where it starts | **modelled**: the round trip leaves the critical path whenever phases 8 to 12 outlast it; not yet timed on hardware |
| 7 | Fact gathering per play | small | `gathering = smart` with a one-hour cache | none needed |
| 8 | A Go build on the operator's machine inside a phase (the time-hygiene agent, the certificate tools) | 265 s measured in phase 5 on a cold build cache | **built**: phase 1 runs `ops/scripts/controller-builds.sh`, which builds every such binary before any host changes and prints the time of each; the plays' own build-if-absent tasks then find them current. A goatlite's first run is exempt: it has a step budget of its own, gains no step, and its plays build what is absent | **measured**: the compile leaves the phases; a current tree costs under a second |

Hosts in one play already run together: `ansible.cfg` sets `forks = 10`, and the
obs leg runs beside the core host. Sink 5's saving is per host, not per site.

## The budget

| Phase | Minutes | Basis |
|---|---|---|
| 1 gates, preflight, required-input scan, door | 3 | **measured**: the scan takes 6–13 s |
| 2 host baseline + LUKS (hosts together; installer seed per class) | 10 | **modelled**, sink 5 |
| 3–4 secrets, leaf certs, name snapshot | 2 | **modelled** |
| 5–6 mgmt stack, relay connect, identity | 15 | **modelled** |
| 7 public TLS and relay | 5 | **modelled** |
| 8 enrolment (scripted) | 3 | **modelled** |
| 9 router and workload identity | 5 | **modelled** |
| 10–11 dashboard, OIDC clients, first admin and token | 4 | a person, phase 11 |
| 12 services in 6 waves | 8 | **modelled**, sink 4 |
| 13 acceptance | 3 | **modelled** |
| 14 rescue classes and cross-goatnet surfaces | 2 | **modelled** |
| **Total** | **60** | |

The first timed run on hardware replaces the modelled rows. A new node is the
phase-1 and class-converge subset: ≤ 15 min. A burn-down of the services is
phase 12 in reverse: ≤ 5 min (**modelled**). `--services` from phase 1 also stops
the router, SPIRE, the dashboard, the relay tunnel and the obs stacks; no timed
run backs a number for that yet. The NetBird account, the identity store and the
database come down only by a person's hand.

## What is built

### The required-input scan (sink 1)

`ops/scripts/standup-required-inputs.py <site>` reads the plan that
`goat-standup.sh <site> --plan` prints. It follows every play, role, included
task file and meta dependency the plan reaches. It collects the variables each
one requires (`assert`, `| mandatory`) and the environment each one reads. Each is
checked against the site's group_vars, host_vars, role defaults and role
parameters. Secrets are checked through the secrets posture (ADR 1204), the same
way `goatbuilder doctor` checks them. A requirement inside a `when:` it cannot
evaluate is reported as possible, not as missing. It runs as the phase-1 gate in
both avenues and as `goatbuilder doctor --site <s>`.

| Code | Meaning |
|---|---|
| GB-060 | an input the run will reach is required and not set |
| GB-061 | a secret the run reads is one the secrets posture cannot supply |
| GB-062 | an input may be required: its condition cannot be decided before the run |
| GB-063 | a play's `--limit` selects no host, so the play does nothing |

GB-063 is a note at phase 1, where a new site may have no hosts in the
inventory yet. The plays that run on the founder alone (SPIRE, the LAN service
surface, the LAN TLS routes, the dashboard, the NetBird admin reconcile, the
NetBird account baseline, the portal, grant-keyd) are limited to the site's
first host: the host of `<site>_hosts` whose inventory line declares
`router_role=A` (the A side of an ADR 1282 core pair, `core-a-...`, or a
goatlite's one box), else, where no host declares it, the hosts named
`mgmt-<site>-01*`. The host is found by its declared role, so a founder named by
ADR 1282 is found as one named `mgmt-<site>-01`. The account baseline writes
the NetBird store, which only the founder holds: limited to the site's group,
it also ran on a node join-node had added to that group, and a rerun of phase
12 failed there (`standup::tests::the_account_baseline_reaches_the_founder_alone`). When the play runs,
its own command first reads that host from `inventory/mgmt-hosts.ini` and
`inventory/mgmt-hosts-mesh.ini` into `FOUNDER_HOST`
(`ops/scripts/inventory-hosts.py <site>_hosts --first-host <site> --require
GB-355`), and the play runs with `-l "$FOUNDER_HOST"`. It refuses the play with
GB-355 when there is no such host. Without the check, a limit that selects no
host of the group let ansible print "skipping: no hosts matched" and exit 0
having done nothing. Both avenues run it (`founder_check` in
`crates/goatbuilder/src/standup.rs`, `FOUNDER_CHECK` in
`ops/scripts/goat-standup.sh`), and the phase-1 preflight
(`check_first_host_name` in `ops/scripts/standup-config-preflight.py`) applies
the same rule. **Built**: tested by
`standup::tests::a_founder_limit_that_selects_no_host_of_the_group_is_refused`,
which runs each check against a founder that neither declares the role nor
follows the name rule (refused), a founder named by the rule (limits to it) and
an ADR 1282 core pair (limits to the `router_role=A` host), and by
`tests/goat-standup-lan-services.bats` for the shell avenue. **Not measured** on
a running site.

Measured on 2026-10-29, with the secrets check off:

| Site | Requirements checked | Missing | Time |
|---|---|---|---|
| zagros-dev | 91 | 0 | 5.9 s |
| zagros | 101 | 0 | 8.4 s |
| zagros-prod | 132 | 0 | 13.1 s |
| fixture `ops/goatbuilder/fixtures/required-inputs` | 6 | 3, plus 1 secret | 0.1 s |

The scan found a real defect before it found zero. The relay-connect step of phase 5 on zagros runs
`zagros-rathole-client.yml`, whose hosts line requires `rathole_client_target`.
Neither avenue passed it, so every zagros standup stopped there. Both avenues now
pass the site's group.

### Phase 12 in waves (sink 4)

`ops/goatbuilder/standup-dag.yaml` names each phase-12 step, the steps it needs
and why. A step's wave is one more than the latest wave it needs. A need on a
step the run skips counts as met.

| Wave | Steps |
|---|---|
| 1 | declared ACL, dead-man watcher, acceptance probe identity |
| 2 | enrolment of the site's own hosts, ACL gate |
| 3 | INFRA peers |
| 4 | service-identity mint |
| 5 | service-identity gate |
| 6 | account baseline, alone |
| 7 | portal, mesh DNS |
| 8 | pub/sub mirror, intake, runner, grant-keyd, id-admin console, synthetic publishers |
| 9 | isitup |

The steps that write the site's NetBird account (the declared ACL, the
enrolment, the INFRA peers, the service-identity mint and the account
baseline) each declare `writes: [netbird:site]` and run one wave after another,
in the plan's order; `standup-dag.py --check` refuses two of them the waves
could run together.

The account baseline reloads NetBird management
(`ops/ansible/goat-netbird-account-init.yml`), and a call to the management API
during the reload fails. It declares `restarts: [netbird-management]` and runs
alone in its wave, after the service-identity gate and before the portal;
`standup-dag.py --check` refuses a step that restarts a service sharing its wave
with any other step.

The dry run prints each step's `needs:` in both avenues, and the standup parity
gate compares them. Under `--mode sequential` the run is serial as before. Under `--mode max-speed`,
each wave's steps run together with one log each. A failed step stops the run
after its wave, and the message names every failed step and its log.
`standup-dag.py --check` refuses a cycle or an unknown need.

One graph for every phase, with a sequential and a maximum-speed mode and a
drawing of the graph at the start of each run, is designed, not built, in
[goatbuilder-run-graph.md](goatbuilder-run-graph.md).

### Pauses that became inputs (sink 3)

The bot step in phase 12 used to stop the run so a person could export
`FORGEJO_PUBSUB_TOKEN` and resume. It now reads the token from the operator's
envrc with `ops/scripts/envrc-var.sh` and continues. `goatbuilder` does the same,
and keeps the token as the run's own state (`RunState` in `crates/goatbuilder/src/standup.rs`):
only the phases that read it, the mint step and the mirror play, receive it, and
every other phase child is started without it (built).

### Phase 8 enrolment as a scripted step (sink 3)

Phase 8 was a person: run the `netbird up` line `ops/preflight-enrollment.sh`
printed, check the peer, fill the mesh IP into inventory and re-mint the router
certificate. It is two steps now, in both avenues, on an internet site:

| Step | What it does |
|---|---|
| 8 A `mesh-enroll-host.yml -e target=<site>_hosts` | per host, one at a time: nothing if `netbird status --json` already shows the management connection and a mesh IP. Otherwise it checks the site's declared `mesh_enrollment_url` against where the host resolves the name and refuses a pair that disagrees; mints a single-use key (one use, one hour, role bootstrap) with `mgmt-host-bootstrap create-setup-key` on the site's first host; hands it to `netbird up --setup-key-file` through a 0600 file under `/run`, removed afterwards; adds the rosenpass flags when `rosenpass_enabled`; waits up to `mesh_enroll_wait_seconds` (180 s) for the connection and a mesh IP. It writes each host's IP to `~/.goat/state/standup-<site>-mesh-ips.json` |
| 8 T `standup-mesh-record.py <site> --ips <file>` | `mesh_ip_a` / `mesh_ip_b` in the site's group_vars (the manifest's mesh-IP placeholders resolve from them), each host's `ansible_host` in its `mgmt-hosts-mesh.ini` line (a host with no line keeps its transport), a literal old IP in the manifest's router leaf, then the router pair re-minted. A second run with the same IPs mints nothing |

`join-node` runs the same two steps for one node at its phase 10. For a joiner it mints on the founder's first host (`mesh_enroll_mint_group`), with the groups that host's peer holds (`mesh_enroll_groups_from_peer`; the query is measured against the pinned NetBird management's schema, `ops/netbird/tests/peer-groups-query.sh`). `standup-mesh-record.py` sets `mesh_ip_a`/`mesh_ip_b` by each host's place in the inventory, so recording one node leaves the other's address alone. See [goatbuilder.md](goatbuilder.md), join-node part "(f)".

`mesh_enrollment_url` is declared per site in group_vars. The key
is minted on the first host because that is where the NetBird database is; for
the second host of a pair it crosses the Ansible connection under `no_log`.
Phase 11 stays a person: the first NetBird token needs a browser login by the
first admin.

### Image pre-pull and the site cache (sink 6)

| Part | What it does |
|---|---|
| pre-pull | `standup-image-pull.yml` starts after phase 2 and is joined before phase 5: every image the site's pins name, pulled on the site's hosts four at a time, every failure named in one run |
| site cache | the obs leg's host play (from phase 2) applies the `apt-cacher-ng` (:3142) and `docker-registry-mirror` (docker.io :5000, ghcr.io :5001, quay.io :5002) roles on the obs host's NVMe |
| cache client | a core host whose group_vars set `site_cache_host` (the obs host's LAN address) gets it as Docker's registry mirror in `daemon.json` (docker-engine role) and as apt's proxy through a probe (`site-cache-client` role, first in `mgmt-host-baseline.yml`) that answers the cache's URL when it accepts a connection and `DIRECT` when it does not. Unset, neither file changes, so no daemon restarts |

Docker has a mirror setting for Docker Hub only. The goat images on ghcr.io
therefore pull from ghcr.io on every host; the pre-pull makes those pulls
parallel, and the cache serves apt packages and Docker Hub images. A rebuild
after a burn-down, and every node that joins, finds the cache warm; the first
standup of a site fills it.

### The autoinstall seed per node class (sink 5)

**Status: WIP, not for production use — gate: a timed host baseline on a seeded
Karbon 801 against a stock one, recorded as a measurement.**

A cloned disk image is ruled out: a cloned LUKS header gives every host the same
volume key, and host-site-node-disk-encryption.md
starts from LUKS created by each host's own installer. Ubuntu Pro attachment and
FIPS enablement are per machine with a token and a reboot.

`ops/goatbuilder/node-classes.yaml` declares the class `x86-tpm2` (the Karbon 801
core and obs nodes). `ops/scripts/node-seed.py <site> --host <h> --class x86-tpm2`
writes a NoCloud seed (`user-data` + `meta-data`, 0600) to
`~/.goat/state/seeds/<h>/`:

| Part | Where it runs |
|---|---|
| LUKS-encrypted LVM on the class's disk (the largest NVMe, or `--disk-serial`): the `crypto_LUKS` → `ubuntu-vg` layout the LUKS role asserts, with the host's `<HOST>_LUKS_PASS` from the secrets posture | the installer |
| the class's packages plus the `luks-unlock` and `tang-server` default lists, read at generation time; through the site cache when `site_cache_host` is declared | the installer |
| `goat`, key-only SSH from `PLATFORM_ADMIN_SSH_PUBKEYS`, passwordless sudo, a locked password | the installer |
| `/etc/goat/node-seed.json`: the class and the seed's hash | a late command |
| Pro attach, FIPS enable, the TPM2 or Tang unlock slot | the existing plays, unchanged |

The seed holds the LUKS passphrase, so it belongs on the install media only. The
baseline play then converges a host that is already most of the way there. The
Raspberry Pi 5 (`tang_initramfs`) has no class: it installs from the Raspberry Pi
image, which has no autoinstall.

### Teardown

`ops/goatbuilder/teardown.yaml` declares how each standup step comes down. Both
`goatbuilder teardown` and `ops/scripts/goat-teardown.sh` read it, and the
teardown parity gate compares their plans.

| Action | Meaning | Steps |
|---|---|---|
| compose-down | stop the compose projects, volumes kept, proved by `docker compose ps -q` | synthetic publishers, grant-keyd, runner, intake, portal, mesh CoreDNS, the zenoh router (`/opt/<site>-zenoh`), the obs stack and Forgejo (obs host) |
| service-stop | stop named services inside a shared compose project, containers and volumes kept, proved by no running container of those services | the dashboard and SPIRE in `/opt/mgmt-host` |
| systemd-stop | stop and disable units, unit files kept, proved by no active unit | the relay tunnel (`rathole-client@*.service`) |
| command | run a line on the operator machine; `--services` leaves it in place | the cross-goatnet surfaces: `cross-env-apply.sh --absent <site>` refuses while `cross-env.yaml` lists the site, then redeploys every relay-health box without it |
| forget-stale | run a line on the operator machine, under `--services` too, that clears a copy the standing control plane proves stale and touches no host or account; the one action a tool step (`[T]`) can carry, and the only tool step teardown walks | the service-identity mint: `netbird-service-identities.py <site> --clear-stale <site>` clears each stored token this control plane no longer authenticates, where the mint wrote it ([netbird-service-identities.md](netbird-service-identities.md) §3) |
| keep | nothing to reverse | gates, phase-8 enrolment, the pub/sub mirror, the TLS certificate, the host baseline, the rescue nodes |
| refused | reversing it destroys data | the NetBird account rows (the mesh-DNS nameserver group among them; the service users among them), ACL, OIDC clients, Ory, the mgmt stack, the relay tier |

A full teardown that reaches a refused step refuses with exit 3 before touching
anything; one whose range reaches none (`--from 13` takes phase 14 only) runs.
`--services` runs every compose-down, service-stop, systemd-stop and
forget-stale step in reverse order and lists the rest as left in place. Each stop appends a row to
`/var/lib/goat/<component>/teardown.jsonl`. `deploy-history.jsonl` is never
touched, so rollback's history is unchanged.

**Each host says what it had.** Every stop's play first asks the host
whether the component is there at all: for compose-down, a compose file or a
container carrying the project's working-directory label (a container left
from a project whose file is gone is stopped too); for service-stop, a
container of a named service, running or not; for systemd-stop, a loaded
unit matching a name. A component that is not there has nothing to stop: the
play says so and writes no `teardown.jsonl` row. Each play writes what it
found, `stopped` or `nothing to stop`, to the file the operator machine names
in `GOAT_TEARDOWN_RESULT` (`ops/ansible/tasks/teardown-result.yml`); both
avenues set it for every stop and end the run with how many stops took a
component down and how many found nothing on the host. The plan itself is
unchanged: every declared step is planned, because only the host knows what
it runs. Status: built in both avenues; the driver's reading of the result is
unit-tested (`standup::tests::a_stop_counts_what_the_host_said_it_found`);
the plays have not yet run against a host. Measured before it, on a goatlite
paused at phase 11: the five phase-12 stops ran, each skipped its missing
compose file and still wrote a `teardown.jsonl` row.

**The LAN surfaces.** A LAN site's phase-10 surfaces come down with
`--services`: the LAN name server (`lan-dns`, compose-down of
`lan_coredns_dir`) with the LAN service surface step, and Traefik
(service-stop of `traefik` in the mgmt-host project) with the TLS routes
step. The SPIRE step stops `spire-agent` beside `spire-server`. STUN, the
coturn host unit the same surface starts, is left running and the
declaration says so. Status: built (`ops/goatbuilder/teardown.yaml`);
measured before it, on the same goatlite: `lan-dns`, Traefik and the SPIRE
agent were left running after `teardown --services`.

**A failed stop names its cause.** Each stop runs as a phase of the run, so
the runner keeps its output in a log; a failed stop's log is matched against
the error catalog, and the code goes into the failure row, an `interpreted`
row and the cause column of `teardown-<site>-timings.tsv`. The playbook
preflight's refusal of a checkout behind `origin/main` is X-ANSIBLE-005, with
its `git pull --ff-only` fix. Status: built and unit-tested on that refusal's
text. Measured before it: the same refusal was recorded as exit 2,
`uncatalogued`.

Planned on zagros-dev, dry run only:

| Command | Result |
|---|---|
| `goatbuilder teardown zagros_dev --site zagros-dev --dry-run` | refused: 5 steps hold data |
| `… --services --dry-run` | 11 steps come down, 6 left in place |
| `… --services --from 12 --dry-run` | 6 steps come down (the stale-token clear among them), 3 left in place |

The hermetic e2e (`ops/e2e/hermetic.sh`) runs `teardown-service-stop.yml` and
`teardown-compose.yml` against the dev canary on a container host: nothing of it
runs afterwards, two `teardown.jsonl` rows are written, and the deploy ledger's
row count is unchanged. The fixture rehearsal (`goatbuilder --mock`) verifies 5
components on 4 machines, appends 8 teardown records, and finds all 8 already
torn down on a second run.

The refused steps stay refused. Destroying a NetBird account, an identity store
or the database is a decision a person makes by hand, not a teardown flag.

## Ansible execution: what is tuned and what is not

A stand-up is about seventy steps, and most of them start one `ansible-playbook`
process. This section records how those processes are configured, where the
time goes that the configuration does not reach, and the candidates that would
remove it. Nothing here removes a check or changes what a play does.

### What is tuned

| Setting | Value | Where |
|---|---|---|
| Hosts in parallel | `forks = 10` | `ops/ansible/ansible.cfg` line 21 |
| Fact gathering | `gathering = smart`, a per-user JSON cache, one hour | `ansible.cfg` lines 22 to 29 |
| Pipelining | on for SSH hosts | `ansible.cfg` line 35 |
| Connection reuse | `ControlMaster=auto`, `ControlPersist=600s` for direct hosts | `ansible.cfg` line 43 |
| Independent phase-12 steps | waves, with `--mode max-speed` | `ops/goatbuilder/standup-dag.yaml` |
| Independent host work | the obs leg and the image pre-pull run beside the core phases | `leg_start` and `pull_start` in `ops/scripts/goat-standup.sh` |

### What is not tuned

| # | Finding | Evidence |
|---|---|---|
| 1 | No run records a time per task, so a phase's time cannot be split into its tasks, and no later row in this table has a measured saving. The one callback enabled marks only a step's start-up (finding 4) | `ansible.cfg` enables `goat_startup_trace` and no per-task timer |
| 2 | The relay tier is the longest single step and runs in sequence. It was 490 s and 630 s in two timed runs, which is over a third of phases 1 to 10. Its inputs are the relay inventory and two secrets, which exist before phase 2 | `step 7 A` in `goat-standup.sh`; `relay-server.yml` has 63 tasks |
| 3 | The relay hosts use the session-manager connection plugin. It copies every module through an object-storage bucket and fetches it with `curl`, and it has no pipelining. That is several seconds for each task | `ansible_connection=community.aws.aws_ssm` in `ops/ansible/inventory/generate-relays.sh`; the plugin's documentation |
| 4 | Every step pays a fixed cost before its first task: the credential wrapper, the phase runner, the preflight with several interpreter starts, the inventory parse and Ansible's own start. Each step now records where it goes ("Where a step's start-up goes", below); the split on a run with a reference store is not measured yet | `ANSIBLE_PRE` in `goat-standup.sh`; `ops/scripts/standup-phase-run`; `ops/scripts/ansible-preflight.sh` |
| 5 | Readiness waits poll every 5 or 10 s. 34 waits use `delay: 5` and 19 use `delay: 10`. A service that is ready after 1 s is seen after 5 | `retries:` and `delay:` across `ops/ansible`; for example `site-bootstrap.yml` lines 624 to 626 and 816 to 818 |
| 6 | Plays still pull images one service at a time after the pre-pull has run: 52 `compose pull` commands in the tree. Docker's default of three concurrent layer downloads is unchanged. The management stack's pull (`mgmt-host.yml`, "Pull images") tries again, up to four more times 15 s apart, when the registry or the network does not answer (`mgmt_host_pull_network_errors`), and stops at the first try on any other error; built (`tests/test_mgmt_host_pull_retry.py`) | `site-bootstrap.yml` line 558; the docker-engine role renders no `max-concurrent-downloads` |
| 7 | Package installs refresh the index more than once in a play. 47 tasks set `update_cache`, 38 bound it with `cache_valid_time` | `relay-server.yml` lines 90, 171 and 232 |
| 8 | Every play uses the default `linear` strategy, so in a play over several hosts the slowest host holds every other host at each task | no `strategy:` in `ops/ansible` |
| 9 | Facts cached for an hour can be older than the host's state. A play read the mesh interface from facts gathered before the host was enrolled | the router play, found in a timed run |

### Where a step's start-up goes

Each step of a stand-up records, in a file of its own, the time it passes each
layer between its start and its first task. The split shows which layer a
saving should go after, before any of them is changed.

Both avenues name the directory, `<state dir>/standup-<site>-startup/`, in
`GOAT_STARTUP_TRACE_DIR`. `ops/scripts/standup-phase-run` makes one file per
step there (mode 0600, the directory 0700) and names it to the step's layers in
`GOAT_STARTUP_TRACE`. Each layer appends one line, its time and its name, and
nothing else: no argument, variable or value.

| Layer | Written by | When |
|---|---|---|
| `phase-run` | `standup-phase-run` | the step starts |
| `store-loaded` | `standup-phase-run`, re-entered | a value store (env-file, sops, git-crypt) has been read for the step |
| `command` | `standup-phase-run` | the checks of names have passed and the step's command starts |
| `with-aws` | `ops/scripts/with-aws` | the credential wrapper starts |
| `preflight` | `ops/scripts/ansible-preflight.sh` | the preflight starts |
| `preflight-resolved` | `ansible-preflight.sh`, re-entered | `with-secrets` has resolved the references for the step |
| `ansible` | `ansible-preflight.sh` | its checks have passed and `ansible-playbook` starts |
| `playbook` | the `goat_startup_trace` callback | Ansible has read the playbook |
| `first-task` | the same callback | the first task starts |

`ops/goatbuilder/speed/startup-split.py <dir>` prints each stretch between two
layers with its median and total over the run's steps, and the median from a
step's start to its first task.

What is measured so far. On a 16-core controller at a load of 11,
`ansible-preflight.sh` takes about 0.7 s before Ansible starts. Of that, the
checks whose answer depends only on the tree take about 0.3 s. Ansible reads
the largest plays in 0.9 to 1.5 s. In eight founder passes of the VM harness
(`ops/e2e/vm/founder.sh`, an env-file store, no AWS), a step's whole time fits
4.2 s plus 0.33 s for each task line, and the smallest steps take 2 s in all.
About 17 steps of a pass run Ansible, so start-up there is at most about 35 s
a pass. Facts were gathered 2 times in 56 playbook runs: the fact cache already
spares the rest. The 11 s median from a step's start to its first task, found
on a timed first-site run, comes from layers the harness does not use: the
reference secret store, whose references are resolved on every step, and the
credential wrapper's keychain.

### The controller as a measured input

The machine a stand-up runs from changes how long every step takes. Each run
records it, so a slow run can be told from a slow product.

When a run starts, `goatbuilder standup` reads the controller in process
(`crates/goatbuilder/src/controller.rs`, so its plan gains no command) and
`goat-standup.sh` runs `ops/scripts/controller-facts.sh`, which reads the same
facts in the same words; a test holds the two to the same output. Each writes
the line as the run's first row of the timings file: the run's first phase,
the label `controller: cores=<n> load1=<x> load5=<y> load15=<z>
mem_available_mb=<m>`, 0 seconds, exit 0 and the cause `controller`. The run
shows the same line. When the one-minute load is above 75% of the cores, or
less than 1024 MB of memory is available, the run prints a warning that names
the reason, and goes on. On Linux both avenues read `/proc` (cpuinfo, loadavg,
meminfo) and print the same line. On macOS `goatbuilder` reads the cores only
and records the load and memory as `unknown`; the script reads the load with
`sysctl`. Reading the load in `goatbuilder` on macOS is not built. A resumed run writes its own row, since the load at a resume is that
part's input.

### Candidates, by saving for the effort

Savings marked "estimated" have no measurement behind them until finding 1 is closed.
The work is tracked in issues #1490 (timing), #1491 (relay tier), #1492 (per-step preamble) and #1493 (waits, pulls, facts).

| Candidate | Saving | Risk | Stage | When |
|---|---|---|---|---|
| Enable `ansible.posix.profile_tasks` in the timed runs and keep its summary in the run record. The collection is already required | none by itself; it makes every other row measurable | none: it adds output only | all | now |
| Record the time from a step's start to its first task | none by itself | none | all | now |
| Start the relay tier as a leg beside phases 2 to 6 and join it where phase 7 runs it today | up to the whole step, 8 to 10 min (measured step time; overlap estimated) | a failure is reported at the join and not when it happens; the leg mechanism already does this for the obs host | first site | next |
| Reach relay hosts by SSH through the session-manager tunnel (`AWS-StartSSHSession` as the proxy command) in place of the connection plugin. No inbound port opens. Pipelining and connection reuse then apply | estimated: from several seconds a task to under one, on 63 tasks | a host key and a login key for the relay; one more permission | first site, relay deploys | next |
| Install the relay's packages and container engine when the instance is created, so the play configures and does not install | estimated: 1 to 3 min | the install moves out of the play's own log | first site | next |
| Shorten poll intervals to 1 or 2 s and raise the retry count so the total wait is unchanged | estimated: 2 to 4 s for each wait that succeeds | none to correctness: the same condition and the same limit | all | next |
| Resolve the per-step preamble once for a run: one credential session, one preflight verdict, one parsed inventory handed to each play | estimated: 4 to 9 min of a run | the preflight must still refuse a tree that changes during a run | all | next, after it is measured |
| Skip `compose pull` where the pre-pull has loaded the pinned digest; set `max-concurrent-downloads` | estimated: seconds a service; more on a slow link | none: the digest is still checked | first site, deploy | next |
| One index refresh in a play, with `cache_valid_time` on the others | estimated: 5 to 20 s a play | none | first site, node | next |
| `strategy: free` on plays whose hosts do not depend on each other | estimated: the gap between the fastest and slowest host | output interleaves; `run_once` and cross-host tasks need review | node, deploy | after 1.0 |
| A task that reads a fact another step changes gathers it again | none; it removes a wrong result | none | all | next |

### Considered and not proposed

| Technique | Why not |
|---|---|
| Mitogen | It supports the Ansible in use, but it works as a strategy plugin, and Ansible has deprecated strategy plugins from outside the core. It would also change how every module runs. |
| Replacing Ansible, or `ansible-pull` on each host | Ansible stays the one engine that changes a host. A pull agent is decided for after 1.0. |
| Lazy-pulling image snapshotters | A host must work with no network, so every layer has to be present before the services start. |
| Longer fact caching | Finding 9: a stale fact gave a wrong address. |

## What remains

| Item | What proves it |
|---|---|
| phase 8 on hardware | a standup of an internet site whose hosts are not yet enrolled: both hosts connected, the router certificate carrying their IPs, no stop at phase 8. The play has run in no live run; CI checks its syntax, the plan lines in both avenues and the recorder's unit tests |
| the seed | a Karbon 801 installed from `node-seed.py`'s seed, its baseline timed against a stock one, recorded as a measurement |
| the site cache on hardware | the obs leg's host play on an obs host, then a core host with `site_cache_host` set pulling a Docker Hub image and an apt package through it. The client's fallback is proved in the hermetic e2e; the obs-host roles have not run in this shape |
| `teardown-systemd.yml` | a run against a host with the relay tunnel up; the hermetic container hosts have no systemd |
| ghcr.io through the cache | Docker reads no mirror for ghcr.io; serving goat images from the obs host needs the containerd image store's per-registry hosts, not built |
| a goatbuilder avenue for the seed | `node-seed.py` is a script only; the seed is not a standup phase |
| a per-lever record | the timed run records image pulls, package installs, the relay tier and each wave of phase 12 on their own ([cold-start-designs-reconciled.md](cold-start-designs-reconciled.md), build order item 1) |
| the site bundle | one signed archive of a site's pinned images and packages, read by the pre-pull in place of a registry; decided in [ADR 1277](../adr/1277-one-signed-site-bundle-is-the-cold-start-artifact.md), designed in [site-bundle.md](site-bundle.md), not built ([issue 1489](https://github.com/USAREUR-AF/goatcore/issues/1489)) |
| the hour | the first timed standup on hardware (below) |

## Both avenues

Every lever lives in both drivers: the scan gate, the `needs:` lines and waves,
the bot-token read, the rathole target, the image pre-pull, the two phase-8
steps and the teardown. The site cache is in the plays both drivers run, and the
seed generator is a script both can call. The shared facts live in
data files both read: `standup-dag.yaml` and `teardown.yaml`. The parity gates in
`goatbuilder-pr.yml` compare the standup plans, the
teardown plans, and the federate and deploy plans.

## The laptop stays awake

A run from a Mac holds an idle-sleep assertion for its own lifetime: the long
goatbuilder verbs spawn `caffeinate -i -w <pid>` (`crates/goatbuilder/src/awake.rs`)
and the drivers source `ops/scripts/lib/keep-awake.sh`, which does the same.
Without it a Mac that idles into sleep drops the mesh and stalls the play; a herd
deploy on zagros-dev took 1095 s instead of 145 s that way (#2122). One assertion
per run: `GOAT_KEEP_AWAKE` passes the holder's pid down, so a script that calls
the binary, or the reverse, does not start a second. `GOAT_NO_CAFFEINATE=1` opts
out; off macOS nothing changes.

## Measuring the hour

The first timed run on hardware is the number that matters:

```bash
goatbuilder standup <env> --site <site> --mode max-speed --yes
cat ~/.goat/state/standup-<site>-timings.tsv
```

Record the total and the per-phase rows as a measurement; the run's last
summary line gives the total since phase 1, phase 11, the stops and the three
slowest phases across resumes, read from that file. The slowest three
phases are the next three levers. A joining node's run is timed the same way,
in `~/.goat/state/join-node-<site>-<node>-timings.tsv`, and a teardown in
`~/.goat/state/teardown-<site>-timings.tsv`.

What is inside the clock and before it, how phase 11 is timed on its own, and
what a measurement records are in
[goatbuilder-hardware-measurement.md](goatbuilder-hardware-measurement.md).
