# One peering between two standing goatnets, measured

**What this is.** The procedure for goatbuilder 1.0 gate row B9: federate two goatnets that are
already running, outside the test laboratory, with the released `goatbuilder` binary, and keep
both sides' acceptance reports as the measurement. Two operators do it together, one on each
goatnet, in about the time a call takes. The full procedure and what each phase does are in
[sovereign-federation-runbook.md](sovereign-federation-runbook.md); this page is the order of
acts and what to keep.

Status: WIP — gate: one peering between two standing goatnets, set up with the released binary,
with both sides' acceptance reports kept (goatbuilder 1.0 gate row B9).

The examples call the two goatnets `xaa` and `xab`. Each operator runs everything below on their
own side, with `<us>` their own id and `<partner>` the other's. `<work>` is the peering's working
directory: `--work` if you give it, else `$FED_WORK`, else `/var/lib/goat-federation/<partner>`.

## A goatnet stood up as a goatlite

The federate verbs read `ops/goatbuilder/goatbuilder.yaml`. A goatlite has only `goatlite.yaml`,
so on a goatlite checkout they stop with GB-244. Grow it into a full configuration first, on the
same box and with nothing stood up again ([goatlite-growth.md](../design/goatlite-growth.md) §6):

1. Add `repo:` and `components:` to `goatlite.yaml`. A four-fact file has neither, and `grow`
   refuses without them (GB-306). A goatlite runs goat's own released images, so `repo:` names
   goat's release source, and each component is declared in the checkout's pins file. Add this
   below the `lite:` block:

   ```yaml
   repo:
     source: usareur-af/goatcore
     image_namespace: ghcr.io/usareur-af
   components:
     netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}
     ory: {declared_in: ops/pins/fleet-pins.yaml}
     zenoh-router: {declared_in: ops/pins/fleet-pins.yaml}
     spire: {declared_in: ops/pins/fleet-pins.yaml}
     portal: {declared_in: ops/pins/fleet-pins.yaml}
     grant-keyd: {declared_in: ops/pins/fleet-pins.yaml}
   ```

   A goatnet that builds and publishes its own images names its own repository and registry
   namespace instead.
2. `goatbuilder grow --dry-run`, read it, then `goatbuilder grow`. It writes
   `ops/goatbuilder/goatbuilder.yaml` and removes `goatlite.yaml`; from then on every `standup`
   names `--site`.
3. Publish your SPIRE server's bundle endpoint. Phase 13 forwards the partner's refreshes of
   your trust domain to it, and without it phase 14's `spire/refresh` fails on both sides. A
   goatlite deploys its SPIRE server without one: `ops/ansible/group_vars/<name>_hosts/spire.yml`
   says `spire_federation_enabled: false`. Replace that line with these four:

   ```yaml
   spire_federation_enabled: true
   spire_federation_publish_bundle_endpoint: true
   spire_federation_bundle_host_bind: "{{ mesh_ip_a }}"
   spire_federation_bundle_host_port: "8444"
   ```

   Commit, then deploy SPIRE again with standup's phase 9, before the call:

   ```bash
   goatbuilder standup <name> --site <name> --from 9 --to 9
   ```

   Phase 9 also deploys the core router again, which is why it runs before the peering's phase
   10 changes that router. The endpoint serves your public bundle on the box's own mesh address
   only. Recognition is not authorization: what the partner may do stays the edge's access
   control. Federation phase 1 checks that the endpoint is published where phase 13 forwards to
   it (`spire-bundle`, [GB-638](../reference/errors/GB-638.md)), and phase 13 checks it again
   before it declares anything.

A goatlite has one machine. The runbook keeps the edge router off the core's machine, so a real
peering needs a second machine on the goatnet's mesh for the edge (the `federation-boundary`
target type). For a rehearsal with synthetic data only, the peering can name the one box as both
edge and core (`edge_class: core`, and `hosts:` with the box for `edge` and `core`), as
[tutorial 4](../tutorials/04-two-sovereigns.md)'s two-host run does.

In the [fallback run recorded in row C4](../design/goatbuilder-v1-gate.md#c-it-is-proven-on-real-machines-by-people-who-did-not-build-it),
both goatlites completed phases 1 through 13 of `goatbuilder federate` with
`goatbuilder/v0.18.8`. An agent followed the published instructions in place of
an independent outside reader.

In the acceptance session
(step 6) your own probes run on the edge host, here the box: give it in `hosts:` by its IPv4
address, or set `goat_federation_probe_rest_ip` to that address.

## Before the call (each side, alone)

0. **Check with the partner, before anything else:**
   - **Both sides run goatcore at or after the stage 2 commit** (`feafbd3b`, which carries
     `ops/federation/standup/acceptance_session.py`). The commit that counts is the goatcore
     commit the deployment pins (its overlay's `goatcore.ref`), never the overlay's own commit.
     Run the check in the goatcore checkout at that pin, not in the overlay:

     ```bash
     git -C <goatcore checkout> merge-base --is-ancestor feafbd3b HEAD && echo ok
     ```

     The bilateral acceptance session (step 6) needs it on both sides. If the partner's
     goatcore is older, the session cannot run: your local acceptance result alone ends with
     exit 3, and B9 is not met. Record that as the outcome rather than a measurement.
   - **How the packages are exchanged.** Through the peering directory, or by hand. Use the
     hand exchange when either side cannot reach a directory, and when either side already runs a
     peering through a directory that holds one package per party: publishing a second package
     would replace the first, until one package per counterparty is the default (gate row B6).
     For the hand exchange, set `goat_federation_no_directory: true` in the edge group's
     group_vars (or `FED_NO_DIRECTORY=1`); phase 5 then names the files to send and where to put
     the partner's.
   - **Other peerings on your core.** If your core already carries peerings with other partners,
     phase 10 restarts your core router, which drops their sessions while it restarts. Tell those
     partners when the window is, and check them before and after (step 5).

1. **The released binary.** Install the published release as its release notes say (download,
   verify `SHA256SUMS` and its signature, install), then record its version:

   ```bash
   goatbuilder --version
   ```

   Both sides use a published release, not a build from a checkout. A release reads the
   checkout in the format of its own release: when a real run refuses one of the checkout's
   files as not valid (GB-374, for example `ops/goatbuilder/families/cloud.yaml`), the
   checkout is newer than the release. The measurement then needs a release at least as new as
   the checkout; a build from the checkout runs the peering but is not this row's measurement.

   The machine that runs `goatbuilder` needs, besides the binary:
   - **ansible-core 2.19 or later**, which runs every later phase's plays; without it, `plan`
     refuses (GB-694).
   - **A docker client.** Phases 1 and 3 read the core router with `docker` over SSH
     (`DOCKER_HOST=ssh://<user>@<core>`); without the `docker` command, `plan` refuses
     (GB-138). The SSH user must also be in the core host's `docker` group.
   - **The docker compose plugin**, for phase 12; without it, `plan` refuses (GB-146).
     `goatbuilder doctor --env <env>` checks for it when the environment declares a peering
     (row `env:<env>:docker-compose`, GB-543).
   - **The goat context that holds your profile.** `federate` reads the context named by
     `GOAT_CONTEXT`, else `current_context` in the profile's `config.toml`, else `default`.
     On a goatlite the founder's context is named after the goatnet
     (`ops/scripts/create-founder-identity.sh <goatnet>` installs it), so set
     `GOAT_CONTEXT=<goatnet>` in the shell that runs `goatbuilder`. Without the profile
     certificate and CA bundle in the context it reads, `plan` refuses (GB-144).
   - **No AWS credentials on a goatnet with no cloud account.** When `goatbuilder.yaml`
     declares `deploy.cloud: none` (`goatbuilder grow` writes it for a goatlite on its LAN),
     every phase runs its plays and probes with `GOAT_AWS_MODE=none`, so `aws-vault` is never
     called even where it is installed. The dry run lists it among the inputs. A
     `GOAT_AWS_MODE` you set yourself wins.

   The `federation.toml` that `plan` checks is the one `allocate` generates for the peering,
   `ops/federation/<env>/peerings/<peering>/federation.toml`, from the environment's own file
   (step 2). A peering run from hand-written files reads `federation.toml` in the goat context
   instead, and `FED_DECLARATION=<path>` names another file.

2. **The declarations**, in your goatnet's own repository, reviewed and merged like any other
   change:
   - the peering in `goatbuilder.yaml` `peerings:` (`with: <partner>`, `environment`, `site`,
     `edge_class`), with `offer:` only if this partner receives fewer release sets than
     `federation.toml` offers;
   - `secrets.federation` (the paths of your signing key, CA certificate and CA key). On a
     goatnet that began as a goatlite the CA key is encrypted with age, at
     `<state_dir>/<goatnet>-ca/ca.key.age`. Leave `ca_key` out for it, or name that `.age`
     file: either way `goatbuilder` reads it as the age-encrypted key, never as a plain key.
     Then set `goat_federation_ca_key_from_age: true` in the edge group's group_vars (or
     `FED_CA_KEY_FROM_AGE=1`): phase 8 opens the age-encrypted key only with it, and without
     it `plan` and phase 1 refuse (GB-130) and name it. Phase 8 decrypts the key with your age
     identity, `~/.config/age/keys.txt` unless `goat_federation_age_identity` or
     `FED_AGE_IDENTITY` names another;
   - when `goatbuilder` runs on another machine than the edge host (a laptop or a workspace),
     `goat_zenoh_edge_install_certs: true` in a hand-written file under
     `ops/ansible/group_vars/<edge_group>/` (for example `certs.yml`), or under
     `group_vars/peering_edges/` or `group_vars/all/` for every edge. Phase 8 places the leaves
     and our CA on the machine that runs `goatbuilder`, and the role then copies them to the edge;
     `goatbuilder` does not read the switch from a site group's group_vars. Without it, phase 12
     refuses ([GB-275](../reference/errors/GB-275.md)). Set it before `allocate` (step 3): with
     it on, `allocate` renders the paths the role installs to on the edge, not the
     `<work>/pki` paths on this machine. Set later, run `allocate` again before phase 12, or
     phase 12 refuses ([GB-628](../reference/errors/GB-628.md));
   - `environments[].peering_directory` (the directory's `url`, and `ca_cert` if its
     certificate is not a public one);
   - the edge and core in your site inventory, if the peering does not name `hosts:`;
   - when your goatnet runs a SPIRE server, its bundle endpoint published: the four lines of
     step 3 above in the server site's `spire.yml`, deployed with standup's phase 9. Phase 1
     refuses without it ([GB-638](../reference/errors/GB-638.md));
   - if your core is deployed by the goat-zenoh role and already admits other partners, each
     `zenoh_sovereign_peerings` entry's `sovereign` written as a literal id, not a template.
     Admission finds a partner's existing entry by that literal value; an entry whose
     `sovereign` is templated is not found, and a second entry for the same partner is added.
   - for a WireGuard transport, the link's FIPS statement, in `ops/ansible/group_vars/all.yml`.
     WireGuard's primitives are not FIPS-approved, so phase 11 refuses to open the link
     (`goat-peering-wg refuses: peering_wg_fips_required is true ...`) until one of these is
     set. `plan` does not check it, so it reports READY without it:

     ```yaml
     # the link proceeds under waiver DBB-WVR-001, with the reason recorded:
     peering_wg_fips_waived_reason: "<why this link proceeds without a FIPS claim>"
     # or: this edge is outside the FIPS claim
     # peering_wg_fips_required: false
     ```
   - `ops/federation/<env>/federation.toml`, the environment's own file that `allocate` copies
     into each peering's. Besides `sovereign_id`, `term_days` and `cut_contact`:

     ```toml
     [transport]
     endpoint     = "192.0.2.10:<the tunnel port>" # this side's own address, on both sides
     listener     = true                           # on the one side that accepts inbound UDP only
     measured_mtu = 1380

     [data]
     release                  = ["release/all/**", "release/<partner>/**"]  # what you offer
     accept_hz                = 100       # what you receive: without the three accept_*
     accept_bytes_per_message = 1048576   # limits you receive nothing, and with neither
     accept_distinct_keys     = 5000      # side receiving the plan reads "0 flow(s)"
     ```

     Without `endpoint`, phase 3 refuses the file (`missing field 'endpoint'`). The tunnel port
     is `wg_listen_port` in `ops/goatbuilder/peering-values.yaml`, written by the first
     `allocate`; run `allocate` again after you set it.

3. **The per-peering files.** Write them, read what changed, and commit it:

   ```bash
   goatbuilder federate allocate <partner> --dry-run
   goatbuilder federate allocate <partner>
   ```

   `allocate` reads the switches of step 2 from your hand-written files under
   `ops/ansible/group_vars/<edge_group>/` and leaves those files as they are. A hand-written
   file there that sets only switches (`goat_federation_no_directory`,
   `goat_federation_ca_key_from_age`, `goat_zenoh_edge_install_certs`,
   `goat_federation_partner_core_cn` and the like) is not taken for a peering that already
   runs. One that sets a value of the peering itself (a tunnel port or interface, a certificate
   path, your own core's address or `goat_zenoh_edge_core_cn`, the partner's
   `goat_zenoh_edge_partner_cn` or the ingress or egress key expressions) is: `allocate` then refuses to move it
   ([GB-230](../reference/errors/GB-230.md)), naming the file. Do not edit the files
   `allocate` generates (`peering-values.yml`, `peering-deployment.yml`); pin a value under the
   peering's `values:` in `goatbuilder.yaml` and run `allocate` again.

4. **The dry run**, to read every phase and command before anything changes:

   ```bash
   goatbuilder federate <partner> --env <env> --dry-run
   ```

## On the call (both sides, at the same time)

5. **Run the command at a terminal**, each on your own side:

   ```bash
   ops/scripts/with-secrets goatbuilder federate <partner> --env <env>
   ```

   The working directory must exist and be yours before the first run. The default is under
   `/var/lib`, so create it once, owned by you:
   `sudo install -d -o "$USER" -m 0700 /var/lib/goat-federation /var/lib/goat-federation/<partner>`.
   `allocate` records the peering's certificate directory as `<work>/pki` for that default, so
   a `--work` elsewhere is refused (GB-128) unless you pin `values.cert_dir` on the peering to
   `<your work>/pki` and run `allocate` again.

   If your core already carries other peerings, stop before phase 10 instead and check them
   first. `FED_EXISTING_WORKS` names their working directories, separated by `:`:

   ```bash
   ops/scripts/with-secrets goatbuilder federate <partner> --env <env> --to 9
   export FED_EXISTING_WORKS=/var/lib/goat-federation/<other partner>[:...]
   ops/federation/standup/acceptance.sh <work>/agreement.json --before
   ops/scripts/with-secrets goatbuilder federate <partner> --env <env>
   ```

   The `--before` run keeps the other peerings' state in `<work>/evidence/acceptance/before/`.
   With `FED_EXISTING_WORKS` still set, phase 14 and the session's `test` run check them again
   and compare ([federation-acceptance.md §2.3](../design/federation-acceptance.md#23-existing-partnerships-before-and-after)).

   It stops and asks at three points. Each is a decision; answer only what you have checked
   with the other operator on the call.

   | Phase | It asks | You check |
   |---|---|---|
   | 5 | type the verifying key the partner reads aloud; confirm they read their CA fingerprint | the key and fingerprint they read, not the ones the directory delivered. If their package is not in the directory yet, the run says so: run the same command again once they have run theirs. With the hand exchange, phase 5 stops and names the files to send and where to put theirs; once they are in place, run the same command again, not `--from 6`: phase 5 then reads what you placed, asks for the key and fingerprint, and carries on. Without a terminal, give them as `--partner-key <key> --partner-ca-fingerprint <fingerprint>` |
   | 6 | is the agreement digest the same on both sides | read yours aloud; theirs must match digit for digit. Without a terminal, pass it as `--agreement-digest <digest>`; a run without it names the digest at phase 6, and `deploy` refuses (GB-194) until it is compared, naming the command |
   | 10 | approve the plan's hash; then approve what your core admits | the plan's changes, and the access rules, certificates and files the summary lists. On a goatlite core (the goat-zenoh role in `per-uuid-slot-pool` mode) the rules are the role's dry run of your core's configuration with the partner's entry, and the agreed fragment follows as what was agreed. Typing `pr` writes the summary for review instead, and stops. Without a terminal, `deploy <partner> --yes --approve-plan <plan hash>` prints the summary and its digest and refuses (GB-630); the same command with `--approve-admission <digest>` carries on |

   After phase 10 the run carries on through phase 14 by itself. Phase 12 restarts your core
   router and then waits for it to answer on its port again before it checks that the edge
   reached it: on a goatlite core that loads a thousand storages this takes about a minute, and
   phase 12 waits up to `goat_zenoh_edge_inward_wait_seconds` (300 s). **Phase 14 is reported as
   failed: this is expected.** Phase 14 can observe only your own side, so the checks that need
   the partner's side read BLOCKED and acceptance exits 3. goatbuilder then prints
   `!! Phase 14 (...) FAILED — exit 3 (GB-183)`, records phase 14 as failed in the journal and
   exits 1. Phases 1 to 13 are done, and nothing needs resuming: step 6 proves the partner's half.

6. **The acceptance session.** One operator (say `xaa`) writes the session manifest and sends it
   to the other by any means; both read its digest aloud and compare:

   ```bash
   S=ops/federation/standup/acceptance_session.py
   python3 $S new --agreement <work>/agreement.json --us <us> --out <work>/session.json   # one side
   python3 $S digest <work>/session.json                                                   # both sides
   ```

   The receiving side saves the copy it was sent as its own `<work>/session.json`. Give the
   manifest as an absolute path from here on: goatbuilder runs acceptance from the repository
   root, not from the directory you are in.

   Then each side, in the same window:

   ```bash
   FED_ACCEPTANCE_SESSION=<work>/session.json goatbuilder federate test <partner> --env <env>
   ```

   In a session, goatbuilder gives phase 14 your own probe launcher, `FED_PROBE_LAUNCHER_OURS`
   (`ops/federation/standup/probe-identities.sh`): three probe sessions on your edge host, each
   holding an identity from your CA (your agreed name, a name nobody agreed, the partner's core's
   name), dial the partner's edge, and the partner judges them on its own edge's trace. Without
   them the partner's refusal rows stay BLOCKED and `combine` exits 3. goatbuilder derives what
   the launcher reads from your deployment:

   | Value | From |
   |---|---|
   | the agreement, your outward leaf, the partner's CA certificate | `<work>/agreement.json`, `<work>/pki`, `<work>/theirs-ca.pem` |
   | your edge host, reached over ssh with sudo (`FED_PL_SSH`) | `hosts.edge` and `hosts.user` of the peering, else the edge group's one inventory host |
   | the address the probes' REST ports bind to (`FED_PL_REST_IP`) | that host, when it is an IPv4 address; else `goat_federation_probe_rest_ip` in the edge group's group_vars |
   | the partner's link address (`FED_PL_FAR_IP`) | `goat_peering_remote_link_ip`, which phase 9 rendered |
   | the probes' image (`FED_PL_IMAGE`) | your edge's `goat_zenoh_edge_image`, pinned by digest, its `{{ ghcr_org }}` filled as the edge play fills it: the edge group's own `ghcr_org`, else the one in `ops/ansible/group_vars/all.yml` (`GHCR_ORG`, else `usareur-af`); never `repo.image_namespace`. It is the image your edge runs |
   | your CA's issued-certificates record (`FED_PROBE_ISSUED_RECORD`) | `goat_federation_probe_issued_record`, else `issued-leaves.jsonl` beside your CA's state (`<state_dir>/<site>-ca/`) |
   | the partner's core's name (`FED_PROBE_PARTNER_CORE_CN`) | `goat_federation_partner_core_cn` in the edge group's group_vars: never derived |

   The partner's core's name crosses in neither the package nor the agreement. Each side reads
   its own `FED_CORE_CN` in `goatbuilder federate <partner> --env <env> --dry-run` and gives it
   to the other before the call. The REST ports are 8600 to 8602 on the edge host
   (`FED_PL_PORT` moves them). A value set in the environment wins. A value nothing gives stops
   phase 14 before anything starts, with GB-623 naming it and where it is read; set it, then run
   the same command again.

   **This run, too, is reported as failed on both sides, even when everything works.** In a
   session, the checks of what your side sent (its delivery and persistence on the partner's
   core) can only be observed by the partner, so they read BLOCKED here, acceptance exits 3, and
   goatbuilder prints `!! Phase 14 (...) FAILED — exit 3 (GB-183)` and exits 1. Do not stop there: go on to
   `import` and `combine`. Only `combine` decides whether the peering is proven.

   Exchange your `<work>/evidence/acceptance/result.json` files, and on each side:

   ```bash
   python3 $S import --manifest <work>/session.json --us <us> --evidence <work>/evidence/acceptance <their result.json>
   python3 $S combine --manifest <work>/session.json --us <us> --evidence <work>/evidence/acceptance
   ```

   `combine` exits 0 only when the required checks of both sides passed. Exit 1 is a failure to
   fix before going on; exit 3 means a required check did not run. Either way the peering is not
   proven, and B9 is not measured.

## What to keep as the measurement

Keep these from **each** side, in your goatnet's own private records (they name your hosts and
identities, so they do not go into a public repository):

| What | Where |
|---|---|
| the goatbuilder version and the goatcore commit | `goatbuilder --version`; `git -C <goatcore checkout> rev-parse HEAD`, in the goatcore checkout at the deployment's pin. Never the overlay's commit: it belongs to a private repository and does not go in a public row |
| the plan and its hash | `<work>/plan.json`, and the hash the phase 10 prompt showed |
| the agreement digest, and the session manifest's digest | from the phase 6 prompt; `acceptance_session.py digest <work>/session.json` |
| your own acceptance result, observed locally | `<work>/evidence/acceptance/result.json` and `summary.md`, and its run id (`run.id`) |
| the partner's result, as imported | `<work>/evidence/acceptance/peer/<partner>/`, which `import` marks peer-reported and unauthenticated: it is what the partner reports, not something you observed |
| the combined bilateral result | `<work>/evidence/acceptance/bilateral/<session id>.json` and `.md` |
| the existing-partnership checks, before and after | `<work>/evidence/acceptance/before/`, and the existing-partnership rows of the result above (only when the core carries other peerings) |
| the run journal, and what `status` says afterwards | `<work>/state.json`; `goatbuilder federate status <partner> -o json`. `status` reads only this side's journal and local acceptance result: after the session it still shows phase 14 failed, `ACCEPTANCE INCOMPLETE`, and a `Next:` line that names phase 14 again. The combined bilateral result above is the verdict; nothing needs re-running |

What goes into the public gate row B9 is only: both acceptance run ids, the session id, the
combined result's verdict, the agreement digest, and the goatbuilder version and goatcore commit.

## After the measurement

Publishing `exchanging` is a separate act, a reviewed change to the partner file by both
operators (`acceptance_session.py propose`; the runbook, step 1, `test`). B9 does not need it. If
acceptance fails and the cause cannot be fixed on the call, back the peering out on each side and
leave every other peering as it was:

```bash
goatbuilder federate backout <partner> --env <env> --dry-run
goatbuilder federate backout <partner> --env <env>
```
