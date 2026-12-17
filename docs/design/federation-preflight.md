# Federation preflight (phase 1)

## Status

**Built:** the phase-1 checks below in `ops/federation/standup/preflight.py` and
`preflight_live.py`, run by both avenues (`goatbuilder federate` and
`ops/scripts/peering-standup.sh`) as the same phase-1 command; the read-only
probe play `ops/ansible/peering-preflight.yml`; input derivation in
`crates/goatbuilder/src/federate/preflight.rs`; codes GB-130 to GB-149 and
GB-268 in `ops/errors/catalog.yaml`. Unit tests cover each check with fakes.
**Built, not yet run against a live peering:** the `clock` check (GB-268;
ADR 1232, in review);
its probe reads were run once on a single machine, not on a peering's hosts.
**Not built:** the allocated per-peering values are not yet passed in (the
caller passes `None` until allocation lands, and preflight.py reads the group's
own vars and then the roles' port defaults); the phase-10 restart step that calls
the slot recheck. **Not measured:** no run against real hosts.

Status: measured on the `goatbuilder` avenue (run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717: `preflight-port-in-use`, `preflight-store-wider` and `preflight-slot-list` refuse at phase 1, and `nothing-hand-written` passes phase 1 with no input exported by hand); not measured on the script avenue, which the matrix does not run — gate: the federation test environment's port-collision, wide-store
and slot-drift scenarios refuse at phase 1 on this branch, and a clean two-party
peering passes phase 1 with no input exported by hand, on both avenues.

## What it stops

Phase 1 runs before anything is measured, signed or deployed. Each failure the
first driven runs hit late is checked here first, and each check names its fix:

| id | Checks | Code when it does not pass |
|---|---|---|
| `inputs` | every input the later phases need is present; each missing one is listed with where to declare it | GB-130 |
| `edge-ports` | the tunnel listen port (UDP) and the edge router listen port (TCP, by address) are free on the edge; NetBird holds UDP 51820 on a mesh host | GB-131, GB-133 |
| `core-ports` | the republisher metrics port is free on the core (only when we offer a release set) | GB-132, GB-133 |
| `clock` | each edge and core host's clock is synchronized to an outside reference and within the offset budget of UTC (`FED_CLOCK_BUDGET_MS`, default 250 ms) | GB-268 |
| `slot-anchors` | the committed slot list equals the registry (`sync-slot-anchors.py --check`) | GB-134, GB-135 |
| `core-router` | the core router container is found, by the selection phase 3 uses | GB-138, GB-139 |
| `ingress-stores` | once the core admits the peering, it has a receive store equal to each scope the edge admits (only when we accept data; before admission, NOT APPLICABLE) | GB-136, GB-137 |
| `signing-ca` | our CA certificate is a CA, and the signing key phase 8 would use resolves and matches it. Which key is phase 8's own rule, `ops/federation/standup/ca_key_source.py`: a key file wins; the age-encrypted key counts only with the opt-in (`FED_CA_KEY_FROM_AGE=1`), and without it the check is BLOCKED and names the opt-in, without opening the key | GB-130, GB-140, GB-141 |
| `spire-bundle` | when phase 13 federates SPIRE (`peering_spire_enabled`), our SPIRE server's host (`peering_spire_server_host`) publishes the server's bundle endpoint from the `spire-server` container at the address and port phase 13's inbound forward dials (`peering_spire_server_addr`, `peering_spire_server_bundle_port`). A goatlite's server is deployed without it (`spire_federation_enabled: false`); the fix names the four lines of `group_vars/<site>_hosts/spire.yml` and `goatbuilder standup <env> --site <env> --from 9 --to 9` | GB-638, GB-130, GB-133 |

The checks that were already there keep running and now carry codes: the
declaration and profile (GB-144), the signing key (GB-142), the peering
directory values (GB-147), the working directory (GB-148), the inventory groups
(GB-143), C1 (GB-149), the core certificate's SANs (GB-145) and the local
`docker compose` (GB-146).

The machine's own ansible-core is checked too (built): phase 1 refuses with GB-694
when `ansible-playbook --version` names a release older than the one in
`ops/ansible/ansible-core-min.txt`, or none that can be read, because every later
phase that changes a host runs a play from this machine. `goatbuilder doctor` and
`ops/scripts/ansible-preflight.sh`, which a stand-up and a deploy start their plays
with, read the same file, and
the goat-peering-spire role asserts the same release for a play started by hand.

## Outcomes

Every check reports one word: PASS, FAIL, BLOCKED (an input it needs is
missing), SKIP (not checked; never counted as a pass) or NOT APPLICABLE (the
deployment has nothing for it to look at, such as no lazy slot storage, or a
send-only declaration for the receive stores). Phase 1 refuses on any FAIL or
BLOCKED. A SKIP is printed in the final line as not verified; with
`FED_PREFLIGHT_STRICT=1` it refuses too. `FED_PREFLIGHT_NO_LIVE=1` skips the
live reads, and each is reported SKIP.

The results are written to `<work>/preflight/result.json` (schema
`goat-federation-preflight/v1`): one object per check with `check`, `label`,
`outcome`, `detail`, `code` and `fix`.

## Inputs: derived, not exported

`goatbuilder federate` derives each input from the deployment and exports the
ones the operator has not set before it builds the plan, so phase 1, the
commands of phases 3 to 14 and their helpers read one value. **Built:** the
export is to the run's own environment (`crates/goatbuilder/src/federate/runenv.rs`),
never the process's. The run reads it first, and every child it starts gets
it in its environment; an in-process verb sees it for its duration only. So
a run on one thread changes nothing another thread reads (tested by
`a_run_on_another_thread_leaves_this_threads_environment_alone`). A variable the
operator sets always wins, which keeps the script avenue working with values
exported by hand. A value no source declares stays unset and GB-130 names it.
A declared value holding a quote, `$`, a backtick, a backslash or a control
character is not exported either, because the phase commands run through
`bash -c` with values in single quotes; preflight then names it as missing.

| Variable | Read by | Derived from |
|---|---|---|
| `FED_WORK` | driver, script, directory.py | `--work`, else `/var/lib/goat-federation/<peering>` |
| `FED_COUNTERPARTY_ID` | preflight, directory.py | `peerings: with` |
| `FED_CORE_GROUP` | preflight | the allocated core group, else `<with>_core` |
| `FED_SLOT_ENV` | preflight | `peerings: environment` |
| `GOAT_AWS_PROFILE` | script, plays, preflight probe | `deploy.aws_profile`, else `default` |
| `FED_WG_INTERFACE`, `FED_WG_LISTEN_PORT`, `FED_EDGE_LISTEN_PORT`, `FED_REPUBLISHER_METRICS_PORT` | preflight | the allocated values; preflight.py then reads `peering_wg_*`, `goat_zenoh_edge_listen_port` and `goat_fed_republisher_metrics_port` from the group's vars, its parent group's (`peering_edges`, `peering_cores`) and `all`, then the roles' defaults. A templated declaration is not guessed: the port check is BLOCKED until the value is exported. host_vars are not read |
| `FED_SIGNING_KEY` | preflight, phase 3, directory.py | `goat_federation_signing_key` in the edge group's vars |
| `FED_DIRECTORY_URL`, `FED_NO_DIRECTORY`, `FED_PACKAGE_URL` | preflight, phase 5 | `goat_federation_directory_url`, `goat_federation_no_directory`, `goat_federation_package_url` |
| `FED_CA_CERT` | preflight, phase 5, phase 8 | `goat_federation_ca_cert`, else `ops/ansible/enrollment/ca/<site>/root-cert.pem` (the portal role's `portal_ca_root_src`) |
| `FED_CA_KEY` | phase 8 | `goat_federation_ca_key` (a plaintext PEM path) |
| `FED_CA_KEY_FROM_AGE` | preflight, phase 8 | `goat_federation_ca_key_from_age: true` gives `1`; unset otherwise (phase 8 then opens no age-encrypted key, and preflight's `inputs` and `signing-ca` name the opt-in) |
| `FED_CA_KEY_AGE`, `FED_AGE_IDENTITY` | preflight, phase 8 | `goat_federation_ca_key_age`, else `<deploy.state_dir>/<site>-ca/ca.key.age` (`portal_ca_key_src`); `goat_federation_age_identity`, else `~/.config/age/keys.txt` |
| `FED_CORE_SAN` | preflight, phase 8 | the names the core certificate carries, in this order without duplicates: the addresses the edge dials (`goat_zenoh_edge_core_endpoints` in any file of `group_vars/<edge>/`, the hand-written `deployment.yml` or the rendered `peering-deployment.yml`), the address the core's republisher dials (`goat_fed_republisher_core_endpoint` in `group_vars/<core>/` or `group_vars/all/`), and the core's address from `site_values::core_address` (the peering's `hosts: core`, else the `ansible_host` of the one host of `[<core group>]` in the peering inventory), the same function the rendered halves use. Phase 8 mints no core certificate without it, so preflight refuses (GB-130) when none of these declares one, naming each place it looked. Status: measured (run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717: `nothing-hand-written` passed phase 8 with `FED_CORE_SAN` withheld) — gate: scenario nothing-hand-written mints the core certificate with FED_CORE_SAN unset |
| `FED_CORE_CN` | phase 8 | the CN the edge pins for its core: `goat_zenoh_edge_core_cn` in `group_vars/<edge>/` (the rendered `peering-deployment.yml` included), else the core's site-inventory name (`site_values::phase8_core_cn`) |
| `FED_DECLARATION` | preflight, phase 3 | `ops/federation/<environment>/peerings/<with>/federation.toml`, when `goatbuilder federate allocate` generated it (its first line is the generated marker); preflight's declaration check (GB-144) reads the same file (`declaration_path` in preflight.py, which also finds it without FED_DECLARATION on the script avenue), and phase 3 passes it to `init --declaration`, so nothing is copied into the goat context. Unset, init reads the goat context's `federation.toml`. Status: measured (run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717: `nothing-hand-written` passed phase 3; no goat context holds a peering's federation.toml there) — gate: scenario nothing-hand-written runs phase 3 with no hand-copied context federation.toml |
| `FED_ROUTER_DOCKER_HOST` | preflight, phase 3 | `ssh://<user>@<core>` from the peering's `hosts: core` (`hosts: user`, else `deploy.ssh_user`); else `ssh://<ansible_user>@<ansible_host>` of the one host in `[<core group>]` of the peering inventory, `peering-edges.ini` or the per-peering `peering-<edge group>.ini` (`deploy.ssh_user` when the host names no user). Nothing when the group has several hosts. When nothing gives it, the driver exports `FED_ROUTER_DOCKER_HOST_SOURCES`, and the core-router refusal (GB-138) names each place it looked. Status: measured (run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717: `nothing-hand-written` passed phase 3 with `FED_ROUTER_DOCKER_HOST` withheld) — gate: nothing-hand-written finds the core router with FED_ROUTER_DOCKER_HOST unset |
| `FED_SLOT_DB` or `FED_SLOT_REGISTRY_STORE` with `FED_SLOT_PG_SSH` | preflight | not derived; `portal_store` and `portal_db_*` in `group_vars/<env>_hosts/` are read for the rest |

Preflight proves the age-encrypted key opens and matches the certificate,
decrypting in memory and writing nothing. Phase 8 opens the same key itself when
no plaintext key file is given and the deployment opts in
([federation-certificate-lifecycle.md](federation-certificate-lifecycle.md#the-ca-key)).

### Inputs declared in goatbuilder.yaml

Built: `crates/goatbuilder/src/federate/declared.rs` reads the optional
declarations below, and `preflight::derive_inputs` merges them into the inputs
above, so the plain run, `goatbuilder federate plan` and `deploy`'s recheck all
see them. A deployment that
declares none of them gets exactly the inputs it got before. A declared value
fills an input nothing else derived, and replaces one derived only by convention
(for example the enrollment CA path); a value in the edge group's group_vars
still wins over it, and a variable set in the environment wins over both.

Status: not measured as stated: `nothing-hand-written` declares none of these, and its list of what was written by hand in run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717 names none of them, since the tree derives them — gate: the federation test environment's nothing-hand-written
scenario no longer lists these variables when its deployment declares them.

| Declaration | Gives |
|---|---|
| `secrets.federation.signing_key`, `.ca_cert`, `.ca_key` | `FED_SIGNING_KEY`, `FED_CA_CERT`, `FED_CA_KEY`. Paths only. A relative path is inside the active goat context directory (`$GOAT_PROFILE_DIR`, else `~/.goat`, then `contexts/<context>/`, the context from `$GOAT_CONTEXT`, else `current_context` in its `config.toml`, else `default`). The age-encrypted CA key stays opt-in (`goat_federation_ca_key_from_age`) |
| `environments[].peering_directory.url`, `.ca_cert` (the environment the peering names) | `FED_DIRECTORY_URL`, and `SSL_CERT_FILE` when a CA is declared. A directory whose certificate chains to a public root declares no CA. `SSL_CERT_FILE` replaces the system roots for every TLS client the run starts, so a run that also reaches public services names a bundle that holds both |

## Live reads

Nothing on a host is changed.

- **Ports.** `ops/ansible/peering-preflight.yml` runs `ss`, `wg show all
  listen-port`, `docker ps` and `docker inspect` on the edge and core groups,
  through the same inventory and AWS wrapper the peering plays use, and writes one
  JSON answer per host on the controller under `<work>/preflight/probe/` (the old
  answers are removed first). Python judges them. On an edge it also reads the
  peerings the host firewall baseline stored there (`host_firewall_peerings`),
  which the plan uses to render the same input the deploy renders
  ([federation-plan.md](federation-plan.md#host-firewall)); phase 1 does not judge them. A port held by this peering's
  own WireGuard interface, or by a process whose container is this peering's edge
  router or republisher (directly, or as the container publishing the port), is a
  re-run, not a collision. A kernel socket that no WireGuard interface owns, any
  other process, and any other container publishing the port (with Docker's
  userland proxy off a published port has no socket for `ss` to show) is a
  collision. No answer for a host is GB-133, never a
  pass.

  The edge router's TCP port is judged by address and port, because several
  peerings share one edge and each router binds its own link address (apply
  renders `goat_zenoh_edge_bind_address` from the agreement). This router's
  address is `FED_EDGE_BIND_ADDRESS`; else apply's rendered value; else what the
  deployment declares for the edge group; else pending, until phase 9 renders the
  link address. A holder collides when it listens on the same address, or when
  either side is a wildcard (`0.0.0.0`, `::`, or a container publishing on every
  address). While the address is pending, only a wildcard holder collides, and
  another peering's router on its own link address is reported, not refused.
  Overlapping link subnets are the federation plan's host-level check. The tunnel's UDP port is still
  judged by port alone: a WireGuard interface listens on every address.
- **Clocks.** A Zenoh router refuses a timestamp more than 500 ms ahead of
  its own clock. The partner's fabric is synchronized separately, and before
  the tunnel exists neither side can read the other's clock, so each side
  checks its own hosts against UTC
  (ADR 1232 and `docs/design/peer-fault-handling.md`, both in review). The same probe
  play reads each host's time service: `chronyc -c tracking` (reference,
  stratum, system time offset, leap status) and `timedatectl show -p
  NTPSynchronized -p TimeUSec`. Both use what the host already runs; neither
  installs a package or opens a port. Python prefers chrony's report, and
  reads systemd's flag when chronyd does not answer.

  A host passes when it is synchronized to an outside reference (chrony: leap
  status Normal, or a leap second pending, and a reference that is neither
  none nor chrony's own local clock; systemd: `NTPSynchronized=yes`) and,
  where chrony reports an offset, its absolute system time offset is at most
  the budget. The budget is half the router limit, because the other side may
  be off as far in the other direction; `FED_CLOCK_BUDGET_MS` sets it, from 1
  to 500, and another value is a missing input (GB-130) that blocks the check.
  systemd reports no offset, so a host read that way passes on its flag alone,
  and the detail says the offset was not reported. `goatbuilder join-node`
  phase 3 judges a joining node by this same rule and the same code
  (`ops/scripts/join-node-clock-check.py` reads the node over ssh, through the
  SSH configuration the run wrote for a phone reached over USB, and calls
  this module), with its own budget variable, `JOIN_NODE_CLOCK_BUDGET_MS`, and
  its own refusal, GB-297; a node it could not read is reported not verified
  and the run goes on. The PASS detail prints each
  host's offset; a FAIL (GB-268) prints the host, its offset or "not
  synchronized", the budget and the router limit. A host the probe did not
  answer for, or whose time service answered neither command, is SKIP
  (GB-268), never a pass; a FAIL on another host wins. An inventory group with
  no host is SKIP for that side, so a deployment with no core group is not
  refused for it; both groups empty is BLOCKED. The result's `facts` record,
  per host, the method, whether the reading was grounded (synchronized to a
  reference outside the host), and the offset when one was reported.
- **Core router.** The same selection as `goat federate init`
  ([federation-router-discovery.md](federation-router-discovery.md)), against the
  same daemon: `FED_ROUTER_DOCKER_HOST`, else an ambient `DOCKER_HOST`, else the
  local runtime; with a daemon named, Docker only, as phase 3. The contract has a
  Rust and a Python implementation; both are tested against
  `ops/federation/standup/fixtures/router-discovery.tsv`, so one cannot change
  without the other failing.
- **Receive stores.** `docker exec <router> cat /etc/zenoh/config.json5`
  (`FED_CORE_CONFIG_PATH` for another path), judged by the filter the edge role
  already uses ([federation-ingress-storage-preflight.md](federation-ingress-storage-preflight.md)).
  The required scopes are the rendered `goat_zenoh_edge_ingress_key_exprs` when
  apply has run, else the spec's wire name for the partner, `from/<partner>/**`.
  An unreadable configuration is SKIP with GB-137; the configuration is never
  printed.

  The store is required only once the core admits the peering. The goat-zenoh
  role renders the per-partner store `sovereign_from_<them>` (key `from/<them>/**`)
  only for a peering listed in `zenoh_sovereign_peerings`
  (`roles/goat-zenoh/templates/config.json5.j2`, the `{% for _p in
  zenoh_sovereign_peerings %}` storage block). The list is empty by default
  (`roles/goat-zenoh/defaults/main.yml`), and the runbook adds the peering when phase 10
  admits the edge (`docs/operations/sovereign-federation-runbook.md`, the
  phase table: "review what apply rendered; admit the edge on our core"). A new
  peering's store therefore cannot exist at phase 1. The check reads admission
  from the same configuration: the ACL subject `sovereign-<them>` (the role) or
  `fed-<them>` (apply's spliced fragment). Without it, NOT APPLICABLE ("not yet
  expected; created at phase 10"). With it (a re-run, or a deploy after phase
  10), a missing or too-wide store is a FAIL with GB-136. The plan's recheck,
  which the deploy runs before phases 11 to 13, reruns this check, so the store
  is enforced after admission. A core whose configuration lives elsewhere (a
  hand-run core) needs `FED_CORE_CONFIG_PATH`; without it the check is SKIP
  (GB-137), not a pass.
- **Slot list.** `ops/scripts/sync-slot-anchors.py --env <environment> --check`.
  Exit 1 is drift (GB-134); exit 2 is an unreadable registry (GB-135), which is
  not a drift verdict. NOT APPLICABLE when the environment has no
  `zenoh-lazy-storage.yml`.
- **CA.** `openssl x509` reads the certificate and its basicConstraints;
  `openssl pkey -pubout` compares the key's public half with the certificate's.

## The restart recheck

Slots minted between fixing the list and restarting the core router drift it
again. Built: core admission checks the committed slot list against the registry
once more, immediately before the restart (`ops/scripts/sync-slot-anchors.py --check`,
step 3 in `crates/goatbuilder/src/federate/admit.rs`). The same check alone, from a
shell: `python3 ops/federation/standup/preflight.py <peering> --work <dir> --only slot-anchors --result <file>`
(exit 0 or 1).

## By side

Status: not built: the edge driver's run is not built (goatbuilder 1.0 gate row B10), and `two-drivers-per-sovereign` fails in run `8cd5b71721aa-20261114T043329-1599826`, the federation test environment's full matrix on `main` at 8cd5b717 — gate: goatbuilder 1.0 gate row B10, a scenario with two drivers per sovereign in
which the edge driver holds no CA key and has no route to the core (the contract is
docs/design/federation-two-drivers.md).

**Built** (offline tests; not yet used by the one command, and not run on two machines):
`preflight.py <peering> --work <dir> --side edge|core` runs one side's checks, for a peering
where no one machine reaches both hosts. Each live check has a side in `preflight_live.SIDES`:

| Side | Live checks | Static checks |
|---|---|---|
| edge | `edge-ports` | the edge inventory (phases 2 and 11 to 13 run the edge's plays there) |
| core | `core-ports`, `slot-anchors`, `core-router`, `ingress-stores`, `signing-ca`, `spire-bundle` | the declaration, the profile certificate and CA roots, the signing key, the peering directory, the republisher inventory, the core certificate's names (`FED_CORE_SAN`) |
| both | `inputs`, `clock` (each side reads the clocks of its own group's hosts) | the working directory, one inventory name per peering, declared first, the local ansible-core and `docker compose` |

Each side asks only for the inputs its own checks need: the edge side never asks for the CA,
the signing key, the core certificate's names or the declaration (`federation.toml`, which only
core checks read: the declaration check itself, the republisher inventory, `core-ports` and
`ingress-stores`; phase 1's hand-off carries nothing to the edge driver), and the core side never
asks for the edge's interface and ports. The port probe is limited to that side's group, and the core's container
runtime is reached only by a core check. `--only` with a check of the other side is refused
(exit 2), naming the side that runs it. The result file records `side` (`edge`, `core`, or
`both` when `--side` is not given). Without `--side`, every check runs as before.

Phase 1 passes only when both sides' results are ready: one side's READY says nothing about the
other side's checks. When the one command hands phase 1 off between drivers (not built), the
controller refuses a one-sided result: a result whose `side` is not `both` counts only together
with the other side's result file, both present and both ready.

## Dry run

`goatbuilder federate <partner> --dry-run` lists the phase-1 checks under the
plan table. With `-o json` it adds one `preflight-check` row per check and one
`preflight-input` row per input, with its derived value and source, or the place
to declare it. A dry run exports nothing, so its phase commands stay the
script's, word for word (the parity gate `ops/goatbuilder/parity-federate.sh`).

## Reverting this

Reverting restores the earlier phase 1: the same static checks without codes,
and every input exported by hand again. No other phase reads the result file.
