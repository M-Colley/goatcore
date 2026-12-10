# goatbuilder changelog

Each release is the tag `goatbuilder/v<semver>` on `main`, built and signed by
`.github/workflows/goatbuilder-release.yml`. Design of record:
`docs/design/goatbuilder.md`; conformance: `docs/design/goatbuilder-conformance.md`.

## Unreleased

<!-- BEGIN generated: changelog unreleased, from crates/goatbuilder/changelog.d; edit the entries, not this section -->
Changes since the last release are one file each in `crates/goatbuilder/changelog.d/`; `python3 ops/release/changelog.py show` prints them as the next release will.
<!-- END generated: changelog unreleased -->

## 0.18.10 — 2026-12-09

### For someone deploying

#### Added: goatnet_name, so the admin-write guard groups hosts by goatnet

A goatnet can declare `goatnet_name` in its group_vars, beside `goatnet_hub_site`. The admin-write guard (`ops/ansible/tasks/assert-admin-write-host.yml`) then compares `island_write_classes`, site names and the hub among the hosts that carry that name. Two named goatnets in one inventory can both open island write classes; a host of a named goatnet that names a different hub is refused whether or not it carries a class; and a hub named by hosts of two goatnets is refused once a class is open there. Hosts with no `goatnet_name` are grouped by the hub they name, as before. `host-net-publish` reports under `goatnet_name` unless `host_net_goatnet` is set. (#3054)

#### Fixed: one goatnet opening island write classes no longer refuses other goatnets' plays

The admin-write guard (`ops/ansible/tasks/assert-admin-write-host.yml`) compares `island_write_classes` and site names among the hosts that name the same hub (`goatnet_hub_site`), not across the whole inventory. An inventory that holds several goatnets can open classes at one of them while the others stay single-homed. A host that carries the classes and names a different hub is still refused. (#2915)

#### Fixed: retire never retires our next CA, and switch --back undoes a switch --and-retire whole

`goatbuilder federate rotate <partner> ca retire` now retires the CA it replaces and never the next CA, whichever CA our package names, so our current CA is never one the CA rotation record lists as retired. `rotate <partner> ca switch --back` now clears the record's `retire`: the next switch is a plain one unless it is given `--and-retire`, its retire runs phases 3 to 14, and preflight names our next CA again while the rotation is switched back. retire after a `switch --and-retire` runs no phase, and is now refused (GB-318) until that switch's phase 6 has passed since its record, as well as its phase 14; its report says that this run ran no phase and that those phases passed (#2974).

#### Changed: the console intake form's default handset limit is 0

The console's onboarding intake form asks "Phones or tablets" with 0 as the default and fills in 0 when the question is not answered, so a person onboarded through the console gets no handset key unless one is asked for, as with `goat admin onboard`. Both copies of the operator manifest schema state that default. (#2851)

#### Added: doctor and image read a Raspberry Pi set up by the Ubuntu 26.04 steps

`goatbuilder doctor --target --live` and `goatbuilder image` read a Pi whose initramfs dracut built, whose boot files are piboot-try's two copies, whose root is named by `rd.luks.name`, and whose YubiKey is enrolled as a FIDO2 token. On a dracut initramfs a keyscript on the root's crypttab line is a fault, and a FIDO2 token needs a recovery keyslot beside it. The 24.04 path with initramfs-tools reads as before (#2985).

#### Added: the FIPS data router can take SecP256r1MLKEM768 as its only key exchange, off by default

`goat_zenoh_kx_pq_only` (role goat-zenoh) and `goat_zenoh_edge_kx_pq_only` (role goat-zenoh-edge), both `false`, set `GOAT_ZENOH_KX_PQ_ONLY` for the FIPS router image. With the defaults a deploy renders the same files as before and restarts no router. When true, the core role requires `goat_zenoh_fips_variant`, and both roles fail the play unless the running router reports SecP256r1MLKEM768-only key exchange, so an older image pin is refused. A switched-on router refuses a client or partner router that does not offer SecP256r1MLKEM768: turn it on only after every one that reaches it does (ADR 1305 decision 5, step 3) (#2890).

#### Changed: a site other than the hub's first peer joins only after the hub admits it

The hub's operator runs `goatbuilder admit-site <env> --site <node> --reason '<why>' --expires <time with its offset> --ack <name>`, which writes an `admit_site` directive at the hub through `ops/ansible/admit-site.yml`. Before either side of a join creates a Spock subscription, the join check reads the hub's authorization for the joining site; a site not admitted is refused with GB-646, which prints the hub's command, and `join-node` phase 0 makes the same check before anything changes. A severed site rejoins only after a `restore_site`. The hub's first join passes unchecked, and `join-node` phase 13 installs the hub-directive applier at the founder after its mirror (ADR 1205 D9, ADR 1309) (#2894).

#### Fixed: join-node --help lists every machine class

`goatbuilder join-node --help` named five machine classes under `--class`. It now names every
type this build carries, read from the same type files join-node reads, and says that a
checkout's own type files and a private overlay's are read too.

#### Added: `join-node --class phone-peer` plans a phone that is a mesh peer, not a replication member

A new machine type, `phone-peer` (`ops/goatbuilder/targets/phone-peer.yaml`),
is the Linux VM on an Android phone as a node at a site with its own Zenoh
router and node exporter, and no Postgres, Spock slot, NetBird management or
signal, Kratos, Hydra or admission audit. `goatbuilder join-node <env> --site
<site> --node <node> --class phone-peer --via usb --dry-run` plans it: phase 1
reaches the phone over USB and phase 2 prepares and checks its VM, as for
`--class phone`; phase 13 runs only the node's router and exporter, in the
group `<site>_phone_peer_hosts`. The type declares no NetBird group yet, so a
run is refused at its first phase (GB-430) until it does. `--class phone` is
unchanged and is still the full core joiner. Design:
`docs/design/phone-peer-profile.md` (#2873).

#### Fixed: phase 12 refuses a router host whose reload script predates --check, with GB-640

A portal deploy on a site whose router role is older than the portal role used
to wait out the whole load budget and stop with GB-576, because the installed
slot-fragment reload script has no `--check`. The portal role now checks the
script first and refuses with GB-640, which names the fix: deploy the router,
phase 9 (`goatbuilder standup <goatnet> --site <site> --from 9 --to 9`), then
resume with `--from 12`.

#### Fixed: a key rotation started in the same second as the last one gets its own id

`goatbuilder federate rotate <partner> carrier`, `transport`, `ipsec-leaf`, `ipsec-ca` and `signing` named each rotation by the UTC time to the second. A second rotation of the same key started in that second took the first one's id. The roles set a key aside once per id, so it set nothing aside, made no new key and still reported the rotation done; for IPsec, the repeated id also blocked every later rotation with GB-298. Rotation ids now carry the time to the nanosecond, such as `carrier-20261208T234343123456789Z`, and an IPsec or signing id already in use takes a `-2` suffix. The stages of `rotate <partner> ca` (announce, switch, switch --and-retire, retire, gap, switch --back) get new ids the same way, so a stage started in the same second as the last one still gives phase 3 a new `rotation.json`. Rotations already under way keep the id they recorded (#2955).

#### Fixed: a pin move on a data router that is not the portal's host deploys again

In per-uuid-slot-pool mode, `goatbuilder deploy --component zenoh-router` on a router with no portal beside it (an A/B pair's router B, or a site router) stopped at the "fragment is missing" guard even when no slot named a certificate. Such a router whose slots are all unassigned now renders them unassigned again; `goatbuilder deploy`, its play rollback, the release deploy and `ops/scripts/deploy-component.sh` ask for that on every run of `zenoh-deploy.yml`. A slot that names a certificate is still refused there (#2995).

### For someone contributing

#### Added: a model-based property test of the CA rotation record

`federate/ca_stages.rs` gains a proptest that runs random sequences of `rotate <partner> ca` stages (announce, switch, switch --and-retire, switch --back, retire, gap, distrust) with random inputs, phase 14 passing and record writes killed part way, through the stages' real preconditions, the read-back check, `ca_rotation::write` and `read`, and checks the record against a reference model after every step: the stage moves only along the designed edges, a retired CA of ours never becomes current or next again, `compromised` and the partner's distrusted CAs only grow, a resumed stage keeps its id, and a killed write leaves the previous record. Each stage's record change moves, unchanged, into one pure function, `next_record`, which the stages call. A failing case's seed is committed in `proptest-regressions/federate/ca_stages.txt` (#2977).

#### Added: a model-based property test of the federation run journal

`federate/state.rs` gains a proptest that runs random sequences of the run journal's operations against a reference model and checks after every step that a resumed run skips a phase only when its last record passed with the same digests, that a killed write leaves the previous journal readable, and the journal's other invariants. A failing case's seed is committed to the test's `proptest-regressions` file when one is found. The resume rule moves into `State::passed_unchanged`, which `federate/run.rs` calls. proptest is a new dev-dependency (#2950).

#### Added: a model-based property test of the federation key rotation records

`federate/rotation.rs` gains a proptest that runs random sequences of IPsec, carrier and transport rotation starts, retire steps and phases passing against a reference model, and checks the rotation records in the working folder after every step: the IPsec ledger, the record of the rotation under way, the kept carrier and transport ids, and that every new rotation id is unused. A failing case's seed is committed in `proptest-regressions/federate/rotation.txt` (#2956).

#### Added: fuzz targets for goatbuilder's readers, through a library target

goatbuilder has a library target, and `crates/goatbuilder/fuzz` fuzzes the release file pin reader (#2997), the fleet pin table reader (#3012) and the Ansible INI inventory readers (#3022) through it (ADR 1314, `docs/design/fuzzing-and-property-tests.md`). A teardown layer's test proves its stops ran side by side by having them meet, not by timing them (#3005).

#### Changed: the partition drill runs on a standing goatnet without the lab administrator

`ops/e2e/partition-drill.py run` and `teardown` take the six seed arguments together or not at all. Given none, as on a goatnet the VM harness did not build, teardown runs no tool and records `not needed`, so a drill whose steps all pass exits 0. Given only some, both commands refuse before writing a record. (#2911)

#### Fixed: rc.sh's dry run on an assembled tree prints the commands goatbuilder release prints

On goatcore plus an overlay, `rc.sh --dry-run` and `goatbuilder release --dry-run` now print the same steps, so `ops/goatbuilder/parity-release.sh` passes there; it takes quotes out of `DRY:` lines on both sides (#2893).

#### Changed: release, fastlane and doctor reach the forge through one interface

`goatbuilder release`, `goatbuilder fastlane` and `goatbuilder doctor` now reach
the code-hosting service through `forge::Forge` (`crates/goatbuilder/src/forge.rs`,
ADR 1308). `github` is its only value and makes the same `gh` and
`ops/scripts/pr-land.sh` calls as before, so nothing changes for a checkout
that declares no forge. `repo.forge` in `goatbuilder.yaml` chooses the value;
any value other than `github` is refused with GB-650 before anything is read
or changed, and `doctor` shows it as its `forge` row (#2913).

### To be removed

Nothing.

## 0.18.9 — 2026-12-08

### For someone deploying

#### Fixed: a service a site's pins declare absent reads absent, not present with a gap

A pin's `absent: true` for a site means the site never runs that service. The
end-state model read such a service as present with a gap, so `goat status`,
the grade and acceptance reported a gap the site had declared on purpose. It
now reads absent, with the pin's reason, and its acceptance rows are N/A. A
service that is coming later is not pinned absent: the catalog's `gap` stays
its pending marker. (#2848)

#### Changed: the federate plan says to run phase 5 again after the packages are exchanged

`goatbuilder federate <partner> --dry-run` ended by saying to resume with
`--from 6` after phase 5. After a hand exchange, `--from 6` cannot record
phase 5 as done, because the files you placed change what phase 5 read. The
plan now says to run the same command again once the partner's package is in
place, at a terminal or with `--partner-key` and `--partner-ca-fingerprint`,
and the run carries on from phase 5. At that stop `goatbuilder federate status`
names the same step, `--from 5` with those two flags, where it named `--from 6`.
The federation procedure
(`docs/operations/federation-between-two-standing-goatnets.md`) says the same
for the hand exchange, and says that `federate status` still shows phase 14
failed after an acceptance session that `combine` passed. (#2836)

#### Added: join-node builds a joining site's second core as its streaming standby

A core whose `router_role` is B beside the joining site's A host is now built
as the site's streaming standby instead of being refused with GB-483. The site
declares `intra_site_pair: true` (GB-645 otherwise) and `spock_node_name`, the
name of the Spock node its A host already runs (GB-644 otherwise): `<site>`
for a site built with one core. Every place that derives a site's Spock node
name reads `spock_node_name` first, so declaring the pair renames no live node.
Phase 13 checks the A host's live node name, adds a SPIRE agent on the standby
attesting to the A host's server, runs the primary side of the pair on the A
host (`joiner-standby-pair.yml`), runs site-bootstrap on the standby (phase 6A
makes it a streaming copy) and checks that the A host sees it streaming
(#2829).

#### Fixed: join-node stops in phase 0, not phase 10, when the founder's first host does not answer

A node of any class joining a joiner site has its setup key minted in phase
10 on the first host of the founder's core group. When this machine could not
reach that host, an obs, break-glass or network-jump node's run went through
nine phases and stopped at phase 10. Phase 0 now pings that host over the
run's own inventories and transport (`ops/ansible/join-mint-host-answers.yml`)
for every class, whenever the run reaches phase 10, and stops with GB-518
before the node changes. `--via door` reaches it through the door, as phase
10 does. (#2828)

#### Fixed: join-node --class obs passes from phase 10 to phase 12 in one run

Phase 10 recorded only an obs node's mesh inventory line, so phase 12 refused
the group's scaffolded `mesh_ip_a: TBD_<SITE>_OBS_MESH_IP_A`. Phase 10 now also
sets `mesh_ip_a` (the group's first host) or `mesh_ip_b` (its second) in
`group_vars/<group>/vars.yml` where that file declares the key, and the run's
summary names the file to commit. Phase 12's refusal of a `TBD_` value now
prints each file, line and value it refuses. (#2826)

#### Fixed: a joining site's acceptance run leaves the founder's enrolment rows N/A

At a joining site, `enrollment-entrypoint-cert-identity` and the Safe Browsing
row for the enrolment apex checked surfaces that belong to the founder, which
the joiner's machines cannot reach, so both read UNKNOWN. The entrypoint row
now applies only at a founder, the same scope as the other NetBird management
rows. At a joiner, `generate-values.py` leaves the founder's apex out of
`public_auth_fqdns`. A joiner that serves public names of its own still has
them checked. A founder's rows behave as before. (#2818)

#### Changed: the netbird-mgmt image builds from upstream NetBird v0.85.0

The `netbird-mgmt` image now builds from upstream NetBird v0.85.0 (`1cbd780b`), up from
v0.71.4, with three goat patches: `skip-migrations`, `auto-peer-name` and
`service-user-token-bootstrap`. The `peer-id-bound-relay-tokens` and `setupkey-user-id-stamp`
patches are dropped. No goatnet moves with this change: the fleet pin, the stock management and
relay images and every client stay where they are until a goatnet is upgraded on the release
ladder.

What a goatnet upgraded to this image sees:

- The tables NetBird 0.83 to 0.85 add stay out of the `netbird_mgmt` repset, so peer liveness
  is per site, and a joiner adds the five new nullable columns before its seed
  ([ADR 1306](../../../docs/adr/1306-netbird-0-85-tables-stay-out-of-the-management-repset.md)).
- goatcore's SQL readers read `peer_connections` and `management_instances` where those tables
  exist, and `mgmt-host-bootstrap create-account` and the account-init play set `public_id` on
  the rows they write where the column exists.
- Clients keep authenticating to `goat-relay` with the version 1 `Auth` message, because no goat
  configuration sets management's `PeerAuth.SigningKeyFile`.
- Rollback is a pgBackRest restore
  ([upstream-upgrade-process.md](../../../docs/design/upstream-upgrade-process.md)).

(#2721)

#### Fixed: an obs machine may be a small computer

The obs type refused a machine that declares `platform_family:
small-computer` (a Raspberry Pi 5) with GB-376 before any phase, though
nothing in the obs build needs a host-class board. It is now accepted.
Obs on a small computer is obs on arm64. (#2832)

#### Fixed: a site can be added while a peer site other than the founder is down

`join-node` and a joiner's `standup` no longer stop when a peer site other than the founder does not answer over SSH. In phase 0 such a peer is named on a `goatbuilder-owed:` line instead of being refused with GB-506. The Spock wiring (`site-bootstrap.yml` Phase 7B, `spock-mesh-wire.yml`) wires the peers that answer and names each one that did not, with the three runs that wire it once it is back. The peer-side mirror and drift-watch steps on that peer end as owed. If the founder does not answer, the run is still refused, and so is a joiner none of whose peers answers. (#2831)

#### Fixed: a founder whose core pair is named by ADR 1282 no longer stops at its first-host plays

The plays that run on a founder's first host alone (SPIRE, the LAN service
surface and TLS routes, the dashboard and its fences, the NetBird admin
reconcile and account baseline, the portal, grant-keyd) were limited to hosts
named `mgmt-<site>-01*`. A founder whose first core is named by ADR 1282
(`core-a-<env>-<site>-<hw>`) matched no host, and `goatbuilder standup` and
`goat-standup.sh` refused the play (GB-355; the phase-1 preflight with GB-063).
Both now find the first host by its declared role: the host of the site's
group whose inventory line declares `router_role=A`, else, where no host
declares it, the host named `mgmt-<site>-01*` as before. A founder that kept
the `mgmt-<site>-01` inventory name and declares its ADR 1282 name as
`machine_canonical_name` needs no change. (#2833)

### For someone contributing

#### Added: phone-node-h8.py keeps the record of a phone node's seven days

`ops/scripts/phone-node-h8.py` runs the steps of gate row H8's week from the operator's computer: `day` (the VM's integrity checks over the mesh, the node's `status` rows and each site's slot readings), `slots`, `reboot` and `summary`. `summary` gives each site's WAL rate, the phone's off-time budget, and whether the row is met as written. (#2858)

### To be removed

Nothing.

## 0.18.8 — 2026-12-08

### For someone deploying

#### Fixed: a release checkout on main with the site's own commits runs past the playbook preflight

A checkout cloned from `main` while `main` was the release tag's commit, with
the site's own commit on top (the federation page's SPIRE lines), passed
goatbuilder's fresh-source check against the tag, and then every play stopped
in `ansible-preflight.sh` with "local main has diverged" (X-ANSIBLE-005), whose
fix, `git pull --ff-only`, does nothing for a checkout that is ahead. When the
trunk commit a play is judged against is an annotated `goatbuilder/v*` tag's
commit, the preflight now asks fresh-source whether the checkout is at or on
top of that tag (`fresh-source.sh --release-tag <tag> --release-only`): such a
checkout runs, on `main` as on a detached HEAD, and an edited role on it is
refused with GB-064. Any other checkout on `main` ahead of the trunk is still
refused, and the refusal and X-ANSIBLE-005 now give the fix for that case:
move the commits to a branch of their own and put `main` back on the trunk.
(#2824)

#### Fixed: the config preflight reads a joiner's ACL assertions at its founder's scope

A joining site with `assay_probe_enabled: true` was refused whenever
`netbird_acl_tests` had no entry under its own site id, though the assertions
are declared per goatnet and the acceptance row `goat-acl-declaration-holds`
already reads a joiner at its founder's scope. The preflight now reads the same
scope: `join_founder_site` for a joiner, the site's own `site_id` for a
founder; when the founder has no assertions, the message names the founder and
`join_founder_site`. (#2819)

#### Fixed: join-node phase 0 names a node's LUKS passphrase variable from its own groups

`join-node` phase 0 built a node's LUKS passphrase variable from the site
group's `luks_passphrase_envvar` template whatever the node's class, so at a
joining site with LUKS on it refused an obs machine (`GB-501`) whose own
variable was set. It now reads the node's variables in Ansible's order (its
groups and their parents, its inventory line, its host_vars) and takes the
passphrase names as `mgmt-host-luks.yml` does. (#2821)

#### Fixed: join-node ends a read-only joiner's run with the dashboard sign-in

At a joining site that runs the read-only NetBird dashboard
(`netbird_dashboard_read_only`), the run's summary and its dry run end with a
`sign-in` row: the dashboard's address, that the login is the one used at the
founder (accounts replicate, so there is no bootstrap password), and the
`/etc/hosts` line for the four names a sign-in uses where the machine does not
resolve them. (#2822)

#### Fixed: join-node checks site-bootstrap's required environment variables in phase 3

`site-bootstrap.yml` asserts every name in a site's `required_env_vars` (or its
`mgmt_stack_profile`'s list in `vars/site-required-env-vars.yml`) before any
task, and a name nothing set stopped `join-node` in phase 13. Phase 3 now
checks the same names, before phase 4 changes the node, as standup's phase 1
already does. (#2823)

#### Changed: GB-610 prints the line that activates the Python environment it found

When `join-node` refuses a run because the `python3` on PATH cannot import
yaml (GB-610), and the interpreter it found that can (Ansible's own) has an
`activate` script beside it, the refusal now prints that line, for example
`. ~/.venvs/<name>/bin/activate` written out in full. Run it in the terminal
and re-run with the same `--from`. (#2820)

### For someone contributing

#### Changed: the gate records A4, A5, E1 to E3 and E5 on 0.18.7, and rows I5 and I3 from drill-7

`docs/design/goatbuilder-v1-gate.md` records A4, A5, E1 to E3 and E5 measured
on `goatbuilder/v0.18.7` (#2817), row I5 from the VM harness run drill-7 at
`goatbuilder/v0.18.7` (#2825), and row I3's class-open half from the same run
(#2827).

#### Changed: the gate names 0.18.8 as the 0.x release that closes it

With 0.18.8 the release that closes the gate, rows E1 to E3 and E5, whose
criteria name that release, read not measured on it, with the 0.18.7 runs kept
as earlier evidence; A4 and A5 keep their 0.18.7 measurements. Row I1 says a
goatnet replicates the stores: drill-7 at `goatbuilder/v0.18.7` seeded
`goat_admin` at the joining site beta and wired it into Spock. (#2830)

### To be removed

Nothing.

## 0.18.7 — 2026-12-08

### For someone deploying

#### Fixed: a LAN joiner whose site places the identity console on another node no longer stops at its front door with GB-641

At a LAN site with the identity console on and lan-coredns deployed in the
same `join-node` run, a core node that does not carry the console ran a
strict front door (`lan-traefik-routes.yml`) before lan-coredns was up, and
stopped with GB-641. The front door now leaves the console's DNS check to a
later strict run whenever this run deploys lan-coredns after it. Where the
run plans no console's Traefik run, a step right after lan-coredns runs the
play's DNS tasks alone (`--tags console-dns`, with
`-e lan_routes_check_console_dns=true`), so no run ends without the check.
The play's guard looks for `ansible-inventory` beside the Python running it,
then on `PATH` (a pip `--user` install), and stops with GB-643 when neither
has it. (#2806)

#### Fixed: a LAN joiner's front door no longer stops with GB-641 before its LAN DNS is deployed

At a LAN site whose signal federation is off, `join-node` runs the site's
front door (`lan-traefik-routes.yml`) in phase 13 before the site services
deploy lan-coredns, and the play's check that the site's LAN DNS answers the
identity console's name (`admin.auth.<site>.<zone>`) met nothing listening
there and stopped with GB-641. When the same run also plans the console's own
Traefik run, which comes after lan-coredns, the front door now passes
`-e lan_routes_check_console_dns=false` and prints a `goatbuilder-warning:`
line saying the name is checked later in the run; the console's Traefik run
passes `-e lan_routes_check_console_dns=true` and stops with GB-641 when the
name has no answer. Where the run plans no console Traefik run, the check
follows lan-coredns as its own step (see the entry above); every other caller
of the play checks the name itself. The switch is the play's own
variable: a site's group_vars or host_vars that set it are refused with
GB-642. The play's line for a site without lan-coredns now carries the
`goatbuilder-owed:` marker. (#2801)

#### Fixed: without a terminal, an agreement digest not yet compared is named with the command that compares it

A run of phases 6 to 9 without a terminal and without `--agreement-digest`
compares nothing with the partner, and `deploy` used to refuse later with
GB-194 without naming the command. Phase 6 now names the digest and the
command that compares it (`goatbuilder federate <partner> --from 6 --to 6
--agreement-digest <digest> --yes`), and `deploy` without a terminal refuses
with GB-194 naming both, before it asks for the admission digest (GB-630).
GB-188's list of changed inputs no longer prints a URL's userinfo: a value
such as `DOCKER_HOST=ssh://user:password@host` is shown as
`ssh://<redacted>@host`. The same holds for `federate --dry-run`'s list of
inputs and phase commands (`-o json` and the tutor's log), and for
scheme-less forms: `user:pass@host:path`, `token@host:path`, and a DSN such
as `user:pass@tcp(host)/db` lose everything before the last `@`. An image
reference pinned by digest (`ghcr.io/o/i:v1@sha256:…`) is left whole (#2789).
(#2769)

#### Fixed: a commit of your own on the release checkout no longer makes every run refuse as behind main

On a checkout of the release tag `goatbuilder/v<version>`, committing a
site's own change (the SPIRE bundle endpoint in
`ops/ansible/group_vars/<name>_hosts/spire.yml`, as the federation page's
step 3 says) moved HEAD off the tag, and the release binary then refused
every real run with GB-064, behind `origin/main`, with the fix of rebasing
onto main. A checkout whose HEAD is the release tag's commit with only its
own commits on top is now judged against the tag: `standup`, `join-node`,
`deploy`, `rollback` and `federate` run, warn naming the commits on top, and
pin the tag's commit for every play; doctor's checkout row passes the same
checkout, on a detached HEAD or a branch of your own. At or on top of the
tag, only the site's own config may differ from it (group_vars, the goatlite,
door, mesh and peering inventories, the NetBird ACL files, `lite-pins.yaml`,
and the `goatnets:` rows and `deviations:` of `fleet-pins.yaml`), committed
or not; any other file under `ops/ansible` or `ops/pins`, such as an edited
role, is refused with GB-064 naming it, with the fix
`git checkout goatbuilder/v<version> -- <files>`. A checkout whose commits
past the tag are on `origin/main`, or whose history does not hold the tag,
is judged against `origin/main` as before.
(#2800)

#### Fixed: the identity console starts where `goat_admin` replicates over Spock

With `admin_stores_shared_database: true` and `goat_admin` among the Spock mesh databases, goat-id-console failed every start with `permission denied for schema spock`. The store's roles get least privilege on the `spock` schema, and the console's login gets what it reads. (#2774)

#### Fixed: the portal installs `bundle-create`, so machine enrolment mints

Nothing installed the `bundle-create` binary the portal mounts, so Docker left a directory at that path and every enrolment answered `500 {"code": "mint"}`. The portal role now builds it for the host's architecture, installs it, recreates the portal when it changes, and refuses a directory at the path, naming the `rmdir`. A goatnet that ran the portal before this fix reruns the portal play. (#2782, #2787)

#### Fixed: `bundle-create` reads a goatlite's taxonomy as Ansible does

A goatlite declares its site a second time in `netbird_acl_taxonomy.yml`, in its own marker block; `bundle-create` refused the repeated key, so enrolment still failed. It keeps the last value of a repeated key, as Ansible does. (#2788)

#### Fixed: a joining site's onboard runner mints into the goatnet's groups

The onboard runner at a joining site minted with its own site prefix, and every admission there failed with `group(s) not found`. Its NetBird site prefix now follows the founder's (`join_founder_site`). The partition drill's cut also holds for containers. (#2786)

#### Fixed: a machine enrolled at one site reaches the other

Spock runs the portal registry's apply triggers as the table's owner, which could not call the installer functions those triggers read. The owner may now call them, so a replicated registry record applies at the other site. (#2792)

#### Fixed: the configuration reference gives `ingress_prefix` as `from/<partner>/`

The `peerings:` example and prose in `docs/reference/goatbuilder/03-configuration.md` gave `from/<partner>`, which `validate` and `federate allocate` refuse with GB-025: the prefix ends in `/`. Both now give `from/<partner>/`. (#2813)

### For someone contributing

#### Changed: grant-crypto readers and grant-keyd

Each grant-crypto reader in goat-cli loads its own member's hybrid key seed (#2766). The grant-keyd image with portal-CA packages is listed under both suite v2 config options (#2781).

#### Fixed: one `aws-lc-fips-sys` pin

The pin is recorded once and checked, and fips-probe links the router's module. (#2794)

#### Changed: goat-cli's default handset limit is 0

`goat admin onboard` mints no handset key for a manifest that omits `netbird.handset_limit`. (#2795)

#### Fixed: main's goatbuilder tests pass again

The binary test of phase 14's probe launcher reads the checkout's `all.yml`. (#2789)

#### Changed: gate records and an ADR

Row I4 records the VM harness run `a-i4-all-4` (#2779); row B9 is passed by fallback at 0.18.5 (#2783); row C2 records tutorial 2 on real machines at 0.18.5 (#2770). Gate G3 records main's partition-harness run 48023593075 (#2808). ADR 1307: any cloud provider may serve any service, adopted one at a time after goatbuilder 1.0 (#2798).

### To be removed

Nothing.

## 0.18.6 — 2026-12-08

### For someone deploying

#### Fixed: allocate honours the edge switches written before it, and no longer takes them for a running peering

The federation page has you write `goat_federation_no_directory`,
`goat_federation_ca_key_from_age` and `goat_zenoh_edge_install_certs` in a hand-written
file under `ops/ansible/group_vars/<edge_group>/` before `goatbuilder federate allocate`.
`allocate` took any such file for a peering that already runs by hand and refused it
(GB-230, `wg_listen_port 51820 -> 51823`). A hand-written file in the edge group now marks
the peering as running only when it sets one of the peering's own values (a variable
`allocate` renders into `peering-values.yml` or `peering-deployment.yml`, or the partner's
CN or the ingress or egress key expressions) or was written by
`goat federate apply`; switches alone do not. GB-230 names the files that made it count.

With `goat_zenoh_edge_install_certs` seen by `allocate`, the generated files name the paths
the edge role installs to, so phase 12 no longer stops on the role's assertions about
`<work>/pki` paths. When the switch is set after `allocate`, phase 12 is refused first with
GB-628, whose fix is to run `allocate` again rather than edit the generated files. (#2757)

#### Fixed: the identity console's sign-in name gets its router and certificate, at internet and LAN sites

`goatbuilder deploy --component id-admin-console` and `join-node` now run the
site's Traefik play after the console's: `traefik-acme.yml` at a site that takes
its certificate by ACME, `lan-traefik-routes.yml` at a LAN site. The LAN Traefik
template declares the console's router at `admin.auth.<site>.<zone>`, and the
LAN `mgmt-identity` leaf and the zone files a goatlite render writes name it.
Before, Traefik served its default certificate for that name.
`lan-traefik-routes.yml` now checks that the certificate served for the name
names it and, where the site runs its LAN DNS, that the DNS answers it; it stops
with GB-641 otherwise. At a site without lan-coredns it prints that the name was
not checked in DNS, and that the site's own DNS must answer it.

A site set up before this change keeps its old leaf and zone files: nothing
rewrites them. Add the name to the manifest, move the old pair aside and mint
`--only mgmt-identity`; add the name to `ops/dns/<site>/<zone>.hosts` and re-run
`lan-coredns-deploy.yml` (at an internet site, `mesh-hosts` and
`goat-coredns.yml`); then re-run `lan-traefik-routes.yml`. The steps are in
[host-site-node-credentialing.md](../../../docs/operations/host-site-node-credentialing.md#adding-the-identity-consoles-name-to-an-existing-sites-leaf-and-zone).
(#2772)

#### Fixed: the onboard runner trusts the goatnet's own root

On a goatnet whose NetBird API serves the goatnet's CA (a LAN goatlite), the onboard runner's preflight failed with `x509: certificate signed by unknown authority` and claimed no approved proposal. The role now sets `SSL_CERT_DIR=/etc/ssl/certs:/etc/goat` when it gives the runner a root, so the runner trusts it beside the public roots; the image and its pin are unchanged. (#2773)

#### Fixed: phase 14's own probes run the image the edge runs, and a probe that does not start says why

In a bilateral session, phase 14 starts three probes of its own on your edge host
(`FED_PROBE_LAUNCHER_OURS`). goatbuilder filled the `{{ ghcr_org }}` in the edge's
`goat_zenoh_edge_image` from `GHCR_ORG`, else goatbuilder.yaml's `repo.image_namespace`,
while the edge play fills it from `ghcr_org` in `ops/ansible/group_vars/all.yml`
(`GHCR_ORG`, else `usareur-af`). Where `repo.image_namespace` names another namespace, as
tutorial 3's `ghcr.io/example-org` does, the probes named an image that does not exist, the
registry refused `docker run`, and `refusal/acl-trace` stayed BLOCKED on both sides. The
probes' image (`FED_PL_IMAGE`) now takes `ghcr_org` as the edge play does: the edge group's
own `ghcr_org`, else group_vars/all.yml's. When it cannot be read that way, phase 14 stops
first with GB-623 naming it.

`acceptance.sh` printed the last line of a launcher's output for a probe that did not
start, which is its cleanup report (`KEY_DELETED_DRIVER=verified`). It now prints the line
that names the error, such as the docker or registry error, and the launcher's exit code. (#2776)

### For someone contributing

#### Added: SecP256r1MLKEM768 for SPIRE, and hybrid key packages for portal-CA members

SPIRE server and agent built on the Go FIPS module accept SecP256r1MLKEM768 and prefer it (ADR 1305) (#2763); members identified by the portal CA publish suite v2 hybrid key packages signed by their leaf, so grant-keyd can wrap a v2 generation for an audience that includes them; no goatnet changes (#2765).

#### Fixed: the VM harness founder runs its onboard runner

`ops/e2e/vm/founder.sh` takes the operator's go-live step for the onboard runner at the founder, after its console; the product default stays off. (#2773)

#### Changed: gate records

Row C7 records deploy, status and verify through `converger::Push` on a real host at 0.18.5. (#2771)

### To be removed

Nothing.

## 0.18.5 — 2026-12-08

### For someone deploying

#### Fixed: deploy without a terminal names the admission digest it needs (GB-630)

`goatbuilder federate deploy <partner> --yes --approve-plan <hash>` without
`--approve-admission` used to stop phase 10 as a step by hand and exit 0,
printing no summary and no digest. It now prints what our core would admit,
writes the same summary to `<work>/admission/review.md`, and refuses with
GB-630 (exit 1), naming the digest and the command that carries on:
`deploy <partner> --approve-plan <hash> --approve-admission <digest> --yes`.
Nothing on the core changes. `--no-confirm` keeps the admission by hand. The
runbook's commands without a terminal now carry `--yes` on `deploy` and `test`.
(#2755)

#### Fixed: federate on a grown goatlite: no aws-vault, and an age-encrypted ca_key is read as one

On a goatnet that declares `deploy.cloud: none` (or a goatlite on its LAN),
`goatbuilder federate` now runs every phase's plays and probes, and
`federate backout` its plays, with `GOAT_AWS_MODE=none`, as the other verbs
already did, so phase 1 no longer stops on aws-vault keyring errors. A
`GOAT_AWS_MODE` set in the shell still wins. The dry run lists it among the
inputs.

`secrets.federation.ca_key` naming an age-encrypted key (a `.age` name or an
age header, such as a goatlite's `<state_dir>/<goatnet>-ca/ca.key.age`) is now
read as the age-encrypted key, which phase 8 opens with
`goat_federation_ca_key_from_age: true`, instead of a plain key that phase 1
refused (GB-141). An age-encrypted key named through `FED_CA_KEY` or
`goat_federation_ca_key` is refused with the names to use instead.
(#2744)

#### Fixed: phase 12 waits for a core router that is still starting before it judges the edge's link

Phase 12 restarts our core router together with the edge, and a core router
listens only after it has loaded its storages: about a minute on a goatlite
core with a thousand of them. The edge role's check that the edge reached our
core read once, 8 s after the restart, and refused with F-474, which sent the
reader to the edge's trust configuration. The check now waits, up to
`goat_zenoh_edge_inward_wait_seconds` (300 s), for our core to answer a TLS
handshake on its port, then gives the edge 8 s to dial it. It counts only a
connection the edge opened, and a core that never answered is refused as such,
apart from the F-474 refusal. `goatbuilder federate allocate` renders the core
endpoint with no `#root_ca_certificate_file=` override when the group_vars set
`goat_zenoh_edge_trust_mode: bundle`. (#2740)

#### Fixed: federating a goatlite stops at phase 1 when its SPIRE server publishes no bundle endpoint (GB-638)

A goatlite deploys its SPIRE server with `spire_federation_enabled: false`, so it
serves no bundle endpoint. Phase 13 still wired a forward to it and reported ok,
and phase 14's `spire/refresh` then failed on both sides. Federation phase 1 now
reads the SPIRE server host's published ports (check `spire-bundle`) and refuses
with GB-638, naming the four lines of `group_vars/<site>_hosts/spire.yml` and
`goatbuilder standup <env> --site <env> --from 9 --to 9`; phase 13 checks the
same before it declares the relationship. The federation page's goatlite section
gives the step. (#2749)

#### Fixed: GB-188 names the inputs that changed, and a stop's carry-on command takes --yes without a terminal

When `goatbuilder federate deploy` refuses with GB-188 because the plan's
inputs changed, it now names each input, with what the plan read and what it
reads now (for example a variable such as `DOCKER_HOST` set in one shell and
not the other). Before, it said only "inputs changed since the plan", and the
way out was a new plan. The command that carries on after a stop for a step by
hand (such as `deploy --no-confirm` at phase 10, then `--from 11`) now carries
`--yes` when the run had no terminal.
(#2767)

#### Fixed: SpockCeilingRefused reaches a site's obs machine

The `SpockCeilingRefused` alert rule moves to `ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml`, which a site's obs machine (`obs-host`) installs as well as the mgmt-host stack, so a refused grant alerts at that site's Alertmanager. (#2764)

### For someone contributing

#### Added: SecP256r1MLKEM768 on more hops (ADR 1305)

Kratos and Hydra in the Ory FIPS images accept SecP256r1MLKEM768 on all four TLS ports and prefer it (#2746); the data fabric routers accept it beside today's groups and goat's own clients offer it first, and ADR 1305 is Accepted (#2751); a probe measures that the pinned Traefik negotiates it with a client in FIPS mode, with no Traefik configuration change (#2745).

#### Added: the grant-keyd role can pass the suite v2 writer options

The `grant-keyd` role passes `member_hybrid_keys`, `member_hybrid_key_state` and `grant_crypto_suite` only to an image `ops/goatbuilder/image-features.yaml` lists for them, and refuses otherwise (GB-626); defaults leave every goatnet's config as before (#2759). The list names the grant-keyd image built from #2723's merge (`sha-cb00c71`); no pin or goatnet changes (#2762).

#### Fixed: the partition drill's heal waits for the link to come back, and each admission is vouched for

`ops/e2e/partition-drill.py` waits up to `timeout_s` for every address at the heal, and the cut first requires each host to reach the other site's addresses (#2758). Each admission is sponsor-approved before it is approved, as the console requires (#2764).

### To be removed

Nothing.

## 0.18.4 — 2026-12-08

### For someone deploying

#### Fixed: goat-get serves goat-cli v0.5.21, whose status reads a declared-absent portal as N/A

goat-get serves `goat-cli-v0.5.21` in place of `goat-cli-v0.5.20`, so the goat that tutorial 01
installs (the release `goat_get_release_tag` names) prints the portal row of a site that runs no
portal as N/A with its reason (`portal_absent`), instead of failing `goat status` at a joining
site. (#2741)

#### Fixed: federate phase 12's receive-store check reads the configuration the restarted core will run with

The edge's ingress storage inspection and key storage comparison read the core configuration the
restarted core router will run with: on a core whose router reads `config.json5` through a
single-file bind mount, the host file at the mount's source, not the running container's copy. Before,
phase 12 refused "require a matching receive store for each admitted ingress scope" on two goatlites,
because phase 10 had rewritten the host file and the router's restart was still owed. (#2727)

#### Changed: a core pair declared before its standby is refused with GB-625

A site that sets `intra_site_pair: true` with no `mesh_ip_b` or no `router_role=B` host in its
inventory is refused by phase 1's config preflight with GB-625; `goatbuilder explain GB-625` names the
two ways out: set `intra_site_pair: false` until the standby joins, or join the standby first. (#2625)

#### Fixed: the admin-stores merge preflight passes at a goatnet whose databases have a Spock node

`ops/postgres/admin-stores-merge/drive.sh preflight` stopped with exit 5 and changed nothing on Spock 5.0.11 (`operator is not unique: text || "char"`). It casts `sync_status` to text. (#2722)

#### Fixed: doctor --site at a joining site scans its join-node plan

Since standup refuses a joining site (GB-611), `goatbuilder doctor --site <joiner>` exited 1 whatever the site's configuration, with "the input scan for <site> produced no result". At a joining site (`goatnet_founder: false`) doctor now scans the plan of join-node, the verb that builds its machines. (#2715)

#### Fixed: phase 12 skips the admin surfaces fleet-pins.yaml declares absent

Phase 12 plans the portal, its public intake, onboard-runner and grant-keyd through the pins, as
phase 14 plans a type's services. A component `ops/pins/fleet-pins.yaml` declares `absent: true`
for the site's group or its goatnet is a SKIPPED line naming the deviation and runs no play;
`doctor --site` no longer asks such a site for `portal_cert_sign_ca_id`, and the config preflight
no longer counts it as a site the portal renders into. `goat-standup.sh` changes alike. First
shipped in 0.18.3. (#2469)

#### Added: the Pi base image enforces the OpenSSL FIPS Provider 3.1.2

`ops/rpi-base-image` enables and enforces the OpenSSL FIPS Provider 3.1.2 (CMVP certificate 4985) and records it on the image; the small-computer VM type's new step `fips-enforced` runs `goat-fips-check` on the rebooted machine. (#2708)

#### Fixed: spock drift-watch reads each site and its Spock peers

`spock_drift_watch_peers` was empty on every goatnet, so drift-watch stayed dormant and `SpockCeilingRefused` (ADR 1205 D10) could not fire. Left empty, drift-watch now reads the site itself and every peer site its Spock node wires, from the source `spock_mesh_target_peers` uses, as the replicator login. (#2696)

#### Fixed: the Spock replicator may connect to goat_admin at every site the mesh wires

`goat_admin` is closed to PUBLIC from its creation, and the replicator login had no grant on it, so the first subscription to `goat_admin` on a new goatnet failed with `permission denied for database "goat_admin"`. The replicator is granted CONNECT on `goat_admin` at this site and each peer. (#2725)

#### Fixed: standup phase 7 deploys the relay through goat-relay, whose relay reloads a renewed certificate

`goatbuilder standup` phase 7 on an internet goatnet ran `relay-server.yml`,
which installs no certbot deploy hook: certbot renewed the relay certificate
on disk, the NetBird relay container kept serving the one it started with, and
every relay failed when that certificate expired. Phase 7 now runs
`goat-relay-colocated.yml` on the same relay hosts: goat-relay with the hook
that re-stages a renewed certificate and restarts it, coturn STUN and rathole.
The certificate stays Let's Encrypt: by DNS-01 where the relay inventory
declares it, else by HTTP-01, as `relay-server.yml` issued it. Under either,
the deploy runs the renewal hook and fails unless goat-relay restarted and
serves the certificate on disk, and the renewal dry run proves the challenge
works; the hook fails when the restart fails.
A step before it writes `inventory/<site>-goat-relay-alias.ini` when the
overlay keeps none. On a goatnet whose relays run the NetBird relay container,
`goatbuilder standup <env> --site <site> --from 7 --to 7` replaces it on the
same certificate. `goat-standup.sh` runs the same rows. First shipped in 0.18.3. (#2692)

#### Fixed: a refused SSH key during standup's first phases points at your own key, not goat admin ssh-key

When a standup phase from 1 to 12, or one of its background steps, stopped on `Permission denied (publickey)`, the interpreted row (X-SSH-001) offered `goat admin ssh-key`, which registers a key through a goatnet that does not exist yet. At those steps it now offers the key on your laptop instead: `ssh-add` it into the agent, name it with `IdentityFile` in `~/.ssh/config`, or put its `.pub` line on the box's user with `ssh-copy-id`. These are the steps tutorial 0 section 1 uses. From phase 13 on, and in join-node, federate and the other verbs, the row still offers `goat admin ssh-key`. `goatbuilder explain X-SSH-001` prints both lists. First shipped in 0.18.3. (#2706)

### For someone contributing

#### Added: ADR 1304 and ADR 1305 (Proposed)

ADR 1304 puts the partner IPsec edge on OpenSSL FIPS 3.1.2 (`fips-updates` is not validated) (#2710); ADR 1305 has every mutual-TLS hop negotiate SecP256r1MLKEM768 inside its validated module (#2719).

#### Added: a 50-peer NetBird load test

`ops/netbird-loadtest` runs 50 peers against goat's NetBird management, signal and relay. (#2711)

#### Added: grant-keyd resolves each member's hybrid key from a package its SVID signs

grant-keyd resolves each member's hybrid (suite v2) key from a key package signed by the member's
SVID. (#2718)

#### Added: grant-crypto writers wrap suite v2, v1 the rollback

grant-keyd wraps new generations with the suite `grant_crypto_suite` names. Unset, it writes
`v2-x25519-mlkem768` (an X-Wing slot for every member) when `member_hybrid_keys` is on, and
otherwise `v1-ecdh-p256` with a startup warning; the `grant_keyd_write_suite{suite}` metric reports
the suite in use. `v1-ecdh-p256` set explicitly is the rollback; an explicit v2 without
`member_hybrid_keys` is refused at startup. The `grant-keyd` role does not pass either setting yet.
(#2723)

#### Added: the simple boundary host on the OpenSSL FIPS provider

Two simple-bn role switches, both off by default: `simple_bn_monitor_tls` (the monitors serve TLS
1.3 only, with client certificates) and `simple_bn_fips` (the role and the monitors require the
host's OpenSSL FIPS provider), with a probe that proves the module in the running processes. (#2703)

#### Changed: goat 0.5.21 released

goat-cli 0.5.21 is tagged; its `goat status` reads a portal the site declares absent as N/A. (#2728)

#### Changed: gate records

Row A6 measured on main: CI run 47931153303 at `c264907a` (#2724); the G3 record from main's
partition-harness run 47938788236 (#2730).

#### Changed: CI and repository housekeeping

`peering-role-tests` gets a 35-minute limit (#2717); deploy-e2e does not start for Markdown under the drivers' paths (#2561); eleven operator scripts no file references are deleted (#2565); the goat CLI book's 29 translation files drop obsolete `#~` entries (#2548); the relay comparison's raw iperf data stays in history, not the tree (#2551).

#### Changed: 15 CodeQL quality findings cleared in Python scripts and tests

Four file handles are closed, six intentional exception fallbacks are documented, three imports
and one unused assignment are cleaned up, and the federation directory helper returns `None`
explicitly. First shipped in 0.18.3. (#2653)

#### Changed: the G3 record attests island-write classes 1 to 5

The island-write class G3 record attests classes 1 to 5 from main's partition-harness run 47916686862. (#2720)

#### Changed: gate row B3, signing measured on main

Gate row B3, key `signing`, is measured on main in the federation test environment: key-rotation
run `2c68c2e0d2ca-20261207T191008-2509808` at `2c68c2e0`. First shipped in 0.18.3. (#2709)

#### Added: grant-crypto readers open suite v2 (X-Wing hybrid)

Every reader opens suite `v2-x25519-mlkem768`: the Go reference and the Rust core (#2713), then the C ABI and the Go, Python and TypeScript bindings (#2716).

### To be removed

Nothing.

## 0.18.3 — 2026-12-07

### For someone deploying

#### Fixed: a new goatnet's portal installs its registry into goat_admin at phase 12

A new goatnet keeps its admin stores in one database, `goat_admin`. The portal image it pinned
could not install the registry into a schema of that database, so phase 12 stopped at the portal
on every new goatnet that deploys it; this is the case for a goatnet built from 0.18.2. The portal
and identity console pins move to images that install into `goat_admin`: the portal at registry
schema version 27, the console at onboarding schema version 10. A CI check now refuses a portal pin
that cannot. (#2700)

#### Fixed: a scaffold does not copy federate's peering values

A scaffold built from a reference site skips any file whose first six lines say `GENERATED`, so the
`peering-values.yml` that `goatbuilder federate allocate` writes is no longer copied into the new
site. (#2568)

#### Fixed: GB-551 names a missing C compiler, pkg-config or PC/SC headers, not the go version

`mint-site-certs.sh` builds cert-sign and ca-init when they are not on PATH; both link piv-go, which
is C code. On a machine with go and no C compiler, the build failed and GB-551 said it needed a newer
go. It now checks for a C compiler and, on Linux, pkg-config and the PC/SC headers before building,
names each one missing, and gives the packages: `sudo apt install -y build-essential pkg-config
libpcsclite-dev`. First shipped in the 0.18.2 build, whose changelog does not name it. (#2687)

### For someone contributing

#### Added: Kratos and Hydra images built on the Go FIPS 140-3 module

`ops/ory-fips/Dockerfile` builds Kratos v1.3.1 and Hydra v2.3.0 from their upstream release commits
with the Go Cryptographic Module (`GOFIPS140`), without cgo, and `ory-fips-image.yml` builds them with
a runtime probe (`ops/ory-fips/tests/probe.sh`). No pin changes. (#2691)

#### Fixed: the federation harness stages a role core's whole peering entry

`admit_by_role` (`ops/federation-e2e/lib/engine.sh`) renders each partner's whole
`zenoh_sovereign_peerings` entry from its reviewed fragment, as goatbuilder's phase 10 stages it.
(#2694)

#### Changed: design documents read as main does

The grant-crypto wire format says suite `v2-x25519-mlkem768` hashes the X-Wing label first, so it
is not byte-identical to X-Wing (#2695); island mode, row I1, the spock mesh limits and the rejoin
runbook match main (#2697); ADR 1303 (Proposed) and its design doc plan the NetBird upgrade and a
hybrid ML-KEM key in place of Rosenpass (#2705).

#### Changed: gate row J31 measured on main, Ubuntu 24.04

Row J31's cells are measured on main on Ubuntu 24.04; the core and obs cells on the cloud family
follow 1.0. (#2693)

### To be removed

Nothing.

## 0.18.2 — 2026-12-07

### For someone deploying

#### Changed: a new goatlite's admin stores share one database, goat_admin

`goatlite-render.py` writes `admin_stores_shared_database: true` in a new goatnet's `vars.yml`: the
host's first boot makes `goat_admin` and none of the stores' own databases, and each store role makes
its schema there (ADR 1296). (#2664)

#### Fixed: phase 10 on a goat-zenoh role core writes the partner's whole peering entry, so data crosses

On a core deployed by the goat-zenoh role (every goatlite core), phase 10's
admission wrote only `sovereign` and `cn` into the partner's
`zenoh_sovereign_peerings` entry. The role then rendered only the partner's
two write rules: the partner could not read our wire names, our outbound
republisher had no subject, and phase 14's round trip got no reply. Admission now
also writes `release_key_exprs`, `release_interest_key_exprs`,
`republisher_cn` and `republisher_release_key_exprs`, read from the
agreement's access-control fragment. The review shows the read rules and the
republisher's subject it binds, and a field the fragment no longer grants
is taken out of the entry (#2677).

#### Fixed: phase 10 reads goat_zenoh_edge_install_certs from peering_edges and all, as allocate does

`goat_zenoh_edge_install_certs: true` set in `group_vars/peering_edges/` or `group_vars/all/` was
honoured by `allocate` and phase 12 but not by phase 10, which read only the edge group's own
group_vars and refused with GB-194 ("nothing says where their CA goes for the edge router"). Phase 10
now reads the switch through the same function as the others: the edge group, else `peering_edges`,
else `all`. GB-275, phase 12's refusal when the edge is another machine, now names where to set
the switch: a hand-written file under `ops/ansible/group_vars/<edge_group>/`, or under
`peering_edges/` or `all/`; goatbuilder does not read it from a site group's group_vars. (#2667)

#### Fixed: allocate on a grown goatlite takes the republisher's fleet pin instead of refusing with GB-232

`goatbuilder federate allocate` on a grown goatlite with a rendered peering
no longer refuses with GB-232 for `goat_fed_republisher_image`. The
goatlite's render declares `goat-fed-republisher` absent in
`ops/pins/lite-pins.yaml`, because its standup deploys no republisher; a
peering's phase 12 does, so the rendered core half now takes the component's
`fleet:` pin. An `absent` the deployment declares in
`ops/pins/fleet-pins.yaml` is still refused (#2670).

#### Fixed: assay and diff on a LAN goatlite no longer ask aws-vault, and a failing assay row says what failed

`goatbuilder assay` and `goatbuilder diff` on a goatlite without `lite.internet`, or on a
project that declares `deploy.cloud: none`, failed `deploy-ledgers-match-main` whenever
`aws-vault` was installed on the laptop: their Ansible calls went through
`ops/scripts/with-aws`, which picks aws-vault when `GOAT_AWS_MODE` is unset. Every Ansible
call goatbuilder makes for such a checkout now sets `GOAT_AWS_MODE=none`, as the standup's
plays already did; a `GOAT_AWS_MODE` you set yourself is kept. A failing `goat-cli`
acceptance row now shows the verb's first `FAIL` line, and the assay prints a FAIL or WARN
row's text whole instead of cutting it at 90 characters (#2668).

#### Fixed: a CA stage's admission leaves our core router running until phase 12's joint restart

When `goatbuilder federate deploy` runs phase 10 on through phase 12 as one driver, admission places
the core's new leaf and configuration and owes the router's restart (`goat_zenoh_restart_owed`, the
mark in `/var/lib/goat/restart-owed`) instead of recreating it; phase 12's joint restart restarts the
core with the edge and the republisher, and the check that the router runs again moves after it
(GB-196). A run that stops at phase 12 keeps "placed, restart owed to phase 12" in its journal, and
the next run's phase 12 finishes it. (#2558)

#### Fixed: phase 12 restarts the edge only for a mounted file whose bytes the running edge does not hold

`goat-zenoh-edge` restarted the edge whenever a mounted file was newer than the container's start. It
now compares each newer file's bytes with the file the running container holds at the same path, and
restarts only for one that differs, naming it; a file written again with the same bytes restarts
nothing. (#2684)

#### Fixed: a relay serves its renewed certificate

`relay-server.yml` installs a certbot deploy hook, `/etc/letsencrypt/renewal-hooks/deploy/netbird-relay-restart.sh`,
that restarts `netbird-relay` after each renewal, so the relay no longer serves its old certificate until
it expires. The deploy runs the installed hook and fails unless the container restarted, and fails
when the certificate served on `127.0.0.1:33073` is not `fullchain.pem`. (#2675)

#### Added: spock-mesh-peering wires an admin-store database

An entry of `spock_mesh_databases` may carry `repsets`, a list of `{name, tables}` (the `repset` key is
the one-item form), with each table named `schema.table`, or `table` for one in `public`. The pass
installs the spock extension in the database at this site and at each peer before its grants, and
creates each named repset with its tables by their qualified names. `spock_mesh_goat_admin_database`
is the admin stores' entry in `goat_admin`: one replication set for the portal's registry and one for
the id console's two stores (ADR 1296). (#2659)

#### Changed: goat_admin may carry spock when spock_mesh_databases names it

The admin-store paths (the shared-database step, `registry-schema.sh shared-install`, and the
provisioning checks of `goat-zenoh-portal-store` and `id-admin-console-store`) no longer refuse a
`goat_admin` that carries the spock extension where `spock_mesh_databases` names it; one that carries
it where nothing names it is still refused (GB-538). (#2660)

#### Added: GB-622, goat_admin replicated while a site keeps the admin stores in their own databases

`spock-mesh-peering` refuses, with GB-622, a goatnet whose `spock_mesh_databases` names `goat_admin`
while this site or a peer it wires keeps the admin stores in their own databases
(`admin_stores_shared_database` false or unset), naming the site. (#2671)

#### Fixed: the relay TLS alerts fire when they should and name the right hook

`RelayTlsExpiryUnobserved` uses `absent(...)`, so it fires when no relay certificate is observed; the
expiry alerts fire at 25, 14 and 7 days, one tier per fault; and the critical alert's text names the
hook each relay play installs instead of one a relay built by `relay-server.yml` did not have. Every
relay rule has a promtool test. (#2688)

#### Fixed: in a bilateral session, federate test gives phase 14 our own probe launcher

In an acceptance session (`goatbuilder federate test --bilateral`, or
`FED_ACCEPTANCE_SESSION`), phase 14 now starts with our own probe launcher,
`FED_PROBE_LAUNCHER_OURS=ops/federation/standup/probe-identities.sh`, and the
values it and `probe-launcher.sh` read, derived from the deployment: the
agreement, our outward leaf and the partner's CA certificate in the working
directory, our edge host (`hosts.edge`, else the edge group's inventory host)
and its address, the partner's link address phase 9 rendered, our edge's
`goat_zenoh_edge_image`, and our CA's issued-certificates record beside its
state. Before, nothing set the launcher, so the partner's refusal rows stayed
BLOCKED and the combined verdict stayed open. The partner's core's name is
declared as `goat_federation_partner_core_cn` in the edge group's group_vars.
A value that cannot be derived stops phase 14 before it starts, with GB-623
naming it. `probe-launcher.sh` takes the image as `FED_PL_IMAGE`, so a pins
file whose image carries `{{ ghcr_org }}` is no longer needed. A launcher or
probe the operator gives is left as it is (#2673).

#### Fixed: goat status at a joining site reads its portal row as N/A, not a failure

A joining site runs no portal until the goatnet opens a write class, yet
`goat --context <joiner-site> status` probed the portal its context names
and exited 1 on `portal /api/health 404`. `ops/scripts/create-founder-identity.sh`
now records in the context why the site runs no portal (`portal_absent`, the
end-state model's gap, from the new `endstate.py not-running <site> portal`),
and `goat status` reads that portal row as N/A with the reason. Run the
script again for an existing joining-site context to add the line (#2682).

#### Fixed: a tutorial joiner gets its NetBird client, resolves its founder's enrolment name, and passes phase 12's TBD_ gate

A goatlite's render now declares `netbird_version` (0.75.1, the VM harness's pin) in the site's
`vars.yml`, so a joiner that copies the founder's `vars.yml`, as tutorial 2 does, installs a NetBird
client at phase 5. `join-node` refuses a core machine whose site declares no `netbird_version` at the
run's first phase (GB-624), where phase 9 found no client (GB-332).

On a LAN founder, `join-node`'s phase 9 writes the founder's enrolment name (`netbird.<zone>`), at the
address the founder's zone file `ops/dns/<founder>/<zone>.hosts` gives it, into the joiner machine's
`/etc/hosts` before the enrolment preflight, which found the name unreachable.

Phase 12's `TBD_` gate reads values, not comments: the header of a scaffolded file ("Every TBD_ below
is a decision this scaffold refused to guess"), which tutorial 2's joiner copies, no longer fails it. (#2679)

#### Added: a joiner whose vars.yml replicates goat_admin seeds and wires it after its admin surfaces

Where a joining site's `vars.yml` replicates `goat_admin` (`spock_mesh_databases` names it, ADR 1296),
`join-node` leaves `goat_admin` out of the early Spock wiring (pass 3, the founder's and each peer's
mirror, the joiner's own wiring), then, among the admin surfaces, runs the id console, the portal's
store alone (`portal-deploy.yml -e portal_store_only=true`), `site-seed-admin-stores-from-peer.yml`
(the founder's rows copied, data-only, into the node's empty tables) and the founder-side mirror. A
checkout without the seed play is refused before any phase (GB-463). (#2665)

#### Added: teardown --mode and --graph, on the stand-up's graph reversed

`goatbuilder teardown` now walks the stand-up's graph with every edge
reversed: a step comes down only after every step that needed it. It draws
that graph before its first stop and in `--dry-run` (`--graph main|detailed`).
`--mode sequential`, the default, keeps the reverse of the stand-up's order;
`--mode max-speed` takes down side by side every stop that nothing still
needs, such as phase 12's independent services, each with its own log. A stop
that fails lets the others beside it finish, and no later stop starts (#2657).

#### Changed: tutorials 0 and 2 and the federation page follow what a reader met

Tutorial 0 names the Playwright install for a laptop Linux other than Ubuntu 24.04, and the
federation page asks for a WireGuard peering's FIPS statement before the call (#2663). Tutorial 2 says
how to take a newer release, lists the founder's site, and uses `sudo netbird status` (#2676), and
makes the site contexts before `join-node`'s phase 15 (#2680).

#### Fixed: tutorial 2 passes doctor and phase 0: sites: is not drift, a pins row without ca_id_var signs, a joiner does not take the founder's SPIRE identity

Tutorial 2 has you declare the founder and the joiner under the environment's `sites:` in
`ops/goatbuilder/goatbuilder.yaml`. `gen-config.py` never wrote that section, so `doctor` and
`validate` refused the file as edited by hand (GB-613), and regenerating it dropped the sites.
`gen-config.py` and goatbuilder's own comparison now carry each environment's `sites:` from the
committed file as written; every section the sources generate is still compared value for value.

A goatnet's row in `ops/pins/fleet-pins.yaml` written as tutorial 1 shows it names no `ca_id_var`,
so its intent had no `ca_id` and `intent-sign` refused it. `goatbuilder pins` and
`generate-pins.py` now read the CA id from `goat_ca_id` when the row names no key; a row that
names one is read as before.

A goatlite's rendered `spire.yml` set `fabric_health_identity_source: "spire"`. Tutorial 2 copies
that file to a joiner, and because `spire.yml` is read after `fabric-health.yml` its value overrode
the joiner's "static", so `join-node` phase 0 refused with GB-509 and named `fabric-health.yml`,
which does not fix it. The renderer and the example site now set it in a `fabric-health.yml` of its
own, and GB-509 names the file whose value wins. (#2672)

### For someone contributing

#### Changed: gate rows measured on main

I1: the portal registry v27 and the id console's stores at onboarding v10 (#2681). J22: the vm-types
run at 3ee1d8e6 (#2686). J29 and J31: goatrope measured at the CI tier, and J31's cells on Ubuntu
24.04 (#2666, #2674). J30: scapegoat's VM runs at the CI tier (#2555). G3: classes 1 to 5 attested from
main's partition-harness run 47869696945 (#2689).

#### Added: the VM harness runs goatrope, takes scapegoat's family from VM_FAMILY, and can be born on goat_admin

`ops/e2e/vm/types/goatrope.sh` is the goatrope target type's VM run (J29) (#2669);
`ops/e2e/vm/types/scapegoat.sh` takes its family from `VM_FAMILY`, as the other types do (#2662); and
with `--write-classes`, `ops/e2e/vm/founder.sh` stands up a goatnet born on `goat_admin` that
replicates it (#2661).

#### Changed: gate row A6 reads built

Gate row A6 and the table of its section in
`docs/design/goatbuilder-v1-gate.md`, "Command-line changes before step 6",
read built, each change with the pull requests that built it: the running
lines of steps that run at the same time (#2655), `teardown` on the run graph
(#2657), and the site bundle's package mirror, binaries, item-by-item checks
and optional signature (#2654, and the earlier pull requests the table names).
The status lines of ADR 1277, ADR 1279 and `docs/design/site-bundle.md` say the
same (#2658).

### To be removed

Nothing.

## 0.18.1 — 2026-12-07

### For someone deploying

#### Added: a scapegoat machine joins SCAPEGOAT alone, a class never delegable (ADR 1300)

`join-node --class scapegoat` now mints the machine's setup key with its account's
`SCAPEGOAT` group alone, where before the run was refused at its first phase (GB-430).
The class has the vendor gateway's shape (ADR 1300): its rules, which each deployment's
intents carry, let it reach the core router's fabric port and the mesh nameserver, and
let only `PLATFORM-ADMIN` reach it, on tcp 22. Only the scapegoat
type may declare it. A site whose taxonomy lacks the group, or whose rule intents give
`PLATFORM-ADMIN` no one-way SSH rule to it, refuses the run before the machine changes
(GB-431). The public `zagros` taxonomy lists the class with no rules. (#2485)

#### Fixed: the partner's SPIRE bundle refresh reaches our bundle endpoint

The edge's inbound SPIRE forward (phase 13) sent the partner's bundle fetch to
port 8443 on our core, the link's bundle port, where nothing listens: roles/spire
publishes the bundle endpoint on `spire_federation_bundle_host_port` (8444). The
fetch ended in EOF and phase 14's SPIRE rows failed. The forward now targets
`peering_spire_server_bundle_port`, which defaults to
`spire_federation_bundle_host_port`, and the core's host firewall rule
`spire-bundle` admits that port (#2634).

#### Fixed: join-node mirrors on every peer an island-mode joiner names, not only its founder

In island mode (`inter_site_spock_topology: explicit`), a joining site's Spock wiring checks the
reverse subscription on every peer its `inter_site_spock_peers` names. `goatbuilder join-node`
phase 13 now runs the mirror (`spock-mesh-wire.yml` limited to the peer, with
`inter_site_spock_peers` set to the joiner) on each of those peers after the founder's, before
the joiner's second Spock wiring; it ran on the founder only, so that wiring stopped at the
first other peer. A joiner with no explicit topology runs what it did before (#2547).

#### Fixed: phase 14 starts our round-trip responder on our core

Nothing on a goatnet stood up with goatbuilder acknowledged the partner's
round-trip nonce, so phase 14's round trip failed with no acknowledgement.
Phase 14 now starts `responder.py` on our core for the partner, over the same
ssh it runs the round trip over, and leaves it running for the partner's own
phase 14; a later run keeps it, or replaces it when `responder.py` changed. Set
`FED_ACCEPTANCE_RESPONDER=0` to start your own instead (#2635).

#### Changed: goatbuilder release --dry-run prints each command the real run starts

The dry run of `goatbuilder release` lists, under its table, every command the real
run starts, whole and in order: the worktree, tag and push, `pr-land.sh`, the intent
signing, `assemble.sh`, `door-open.sh` and the acceptance run. A step goatbuilder does
in its own process is printed as the `goatbuilder -C <tree> promote …` or `pins` line
that does the same step, marked `#`. Worktree, branch and body-file names and the image
digest are known only when a real run starts, and the page says so (#2629).

#### Added: phase 13 installs scapegoat on a scapegoat machine, where the goatnet opts in

The public pins carry an opt-in row `scapegoat` at scapegoat-v0.1.0, whose SHA256SUMS
is keyless-signed by scapegoat's release workflow. A goatnet that lists it under
`opt_in:` gets it on its scapegoat machines' groups, and join-node phase 13 runs
`ops/ansible/scapegoat-deploy.yml` there: it writes the machine's host_vars
`scapegoat_toml` to `/etc/scapegoat/scapegoat.toml` and runs the verified archive's own
`deploy/install.sh`. A second run with nothing changed restarts nothing; a changed
`scapegoat_toml` restarts the service. A machine with no `scapegoat_toml` is refused
before anything is installed (GB-604). (#2449)

#### Fixed: a joining site gets its identity admin console; the hub writes its client id-console-<site_id>

`id-admin-console-deploy.yml` wrote the console's Hydra client itself, a write only the
hub may make, so at a joining site it stopped with GB-562. When the joining site runs
id-admin-console, `join-node` now checks the hub in phase 3, has the hub write the client
`id-console-<site_id>` in phase 13 just before the console play, and runs that play with
`id_admin_console_oidc_client_at_hub=true`. A goatnet with no hub play or no
`goatnet_hub_site` is refused before any phase with GB-513 (#2643).

#### Fixed: a joining site's obs machine passes phase 15 when Grafana runs on it

At a site with an obs machine of its own, phase 15 of that machine's `join-node` failed the
acceptance row `fenced-surface-oidc-client-exists`: the end-state model expected Grafana's
sign-in client of the site's issuer, and Grafana on an obs machine signs in only at the
operator IdP, when `operator_idp_enabled` is on. The model no longer expects that client there
(#2648).

#### Fixed: serde_json 1.0.157, past RUSTSEC-2026-0649 and RUSTSEC-2026-0650

goatbuilder and the other Rust components build with serde_json 1.0.157. Before it,
parsing a JSON value from untrusted input could overflow the stack (RUSTSEC-2026-0650),
and deserializing a `RawValue` from a map skipped JSON validation (RUSTSEC-2026-0649).
Every lockfile the cargo-audit workflow scans moves to 1.0.157: the root, `crates`,
`ops/grant-crypto/sdk`, `ops/grant-crypto/keyd`, `ops/federation/republisher` and
`ops/provenance`.

#### Fixed: standup refuses a founder whose goat_ca_id names a different CA from its cert manifest

A founder site's CA id is one value: `mint-site-certs.sh` makes the CA the site's cert manifest
names (`ca.ca_id` in `ops/enrollment/manifests/<site>-certs.yaml`), and phase 12 signs the portal's
certificate under `goat_ca_id` in the site's group_vars. When the two differ, `goatbuilder standup`,
its dry run included, now stops before phase 1 and names both files and both values (GB-617), where
before the run went on to fail at phase 12. Tutorial 1 item 6 says to set both to the same id. (#2650)

#### Added: goatbuilder bundle --sign, and a run names who signed its bundle

`goatbuilder bundle --sign` signs the bundle's `manifest.json` keylessly with
cosign, as you, and writes `manifest.json.sigstore.json` beside it, so whoever
receives the bundle can see who built it. The signature is optional: a run
checks each item against its own checkout and does not need it. `standup
--bundle` and `join-node --bundle` name the signer of a signature that
verifies, refuse a bundle whose signature does not verify before phase 1
(GB-621), and say a bundle with no signature is unsigned. A signing that fails
leaves the bundle complete and unsigned (GB-620) (#2654).

#### Fixed: an inline network tap's deploy no longer fails on a correct machine

Network taps now run goatrope 0.4.2. On 0.4.1, an inline tap's `goatrope deploy` could check the
machine before the recorder had brought the bridge up, read the bridge down and its ports not
forwarding, and fail phase 13. 0.4.2 waits, up to 30 seconds, for the bridge to be up and every
port to forward before it checks (#2646).

#### Added: a running line for each step that runs at the same time as others

The observability legs, the image pull, phase 12's waves and the relay renewal
proof each print their own running line while they run, named by the step and
showing the task its log last named. On a terminal the running steps are one
block, one line each in the order they started, redrawn in place; in a pipe or
a log each prints its own `running` line every 30 seconds; with `--progress
json` each is a `step-running` event whose `node` names the step (#2655).

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.18.0 — 2026-12-07

0.18.0 carries 0.17.0, which was withdrawn before its tag: this section is everything merged since 0.16.0.

### For someone deploying

#### Changed: a checkout script that fails during bundle is GB-587, which names the Python packages it needs

`goatbuilder bundle` and the offline check of `standup --bundle` read what the site
needs from the checkout's own scripts. When one of them fails or prints no list, the
refusal is now GB-587, with the script's own error. `goatbuilder explain GB-587` names
the Python packages the scripts import: pyyaml, and jinja2, which ansible-core brings.
These failures used to carry GB-244, which is about a configuration file that cannot be
read.

#### Fixed: a joining site of a goatnet whose founder serves its zone with LAN DNS runs join-node without GB-280

A goatlite on one LAN serves its zone with LAN DNS and has no mesh zone, so a joining
site's mesh DNS step stopped `join-node` with GB-280. Every machine on such a goatnet,
your laptop included, resolves the zone through the founder's LAN DNS, so the joining
site's names now go into the founder's `ops/dns/<founder site_id>/<zone>.hosts` too:
`join-node` refuses a founder's file that lacks a name the joining site serves, listing
each line to add (GB-615), and phase 13 runs the founder's LAN DNS again so it serves
them. Tutorial 2 says so where it writes the joining site's names.

#### Changed: a joining site's pass 3 runs only the after-ory plays

`goatbuilder standup` phase 6 and `goatbuilder join-node` phase 13 run a joiner's pass 3
with `--skip-tags stack`, as a founder's phase 6 does. The `stack` plays only repeated
pass 1, so each joiner run is about ten minutes shorter. `ops/scripts/goat-standup.sh`
makes the same change (#2492).

#### Fixed: a joining site's standup uses its founder's relays and names what it changes

At a joining site, `goatbuilder standup` phase 5 generates and connects through the
founder's relay inventory, phase 7 takes the certificate token from the site's own
group_vars and plans no relay tier, and phase 14 skips the goatnet's relay-health box.
In island mode phase 6 mirrors each peer in `inter_site_spock_peers`. A founder's phase 11
prints the `/etc/hosts` line for its dashboard hosts (#2474).

#### Fixed: the mesh DNS nameserver group the hub writes for a joining site names the joining site in its description

The hub writes a joining site's `<site>-mesh-dns` group (`join-node` phase 13, `standup` phase 12) and passes the joining site as `mesh_dns_group_site`, so the group's description names the site whose CoreDNS replicas it lists.

#### Added: the scapegoat target type (join-node --class scapegoat)

`ops/goatbuilder/targets/scapegoat.yaml` is a new target type: a small computer or
host-class machine that plays the C2 side of a sensor's link, for a sensor that sends
nothing until it is spoken to first. Its root is encrypted. Phase 13 names the release
component `scapegoat`; where the pins have no pin of it, phase 13 is a declared skip
that names the missing pin, and the machine speaks to no sensor. The type declares no
NetBird group yet, so `join-node --class scapegoat` refuses a run that reaches
enrolment at its first phase (GB-430). (#2464)

#### Changed: an intent hashes only its own goatnet's pin rows; sign each goatnet's intent once

Each goatnet's intent recorded the hash of the whole of
`ops/pins/fleet-pins.yaml` (and of `ops/pins/lite-pins.yaml` for a lite
goatnet), so changing one goatnet's row, such as adding a joining site to its
`members:`, made every goatnet's intent stale and needed every CA holder to
sign again. An intent now records the hash of its own goatnet's part of each
table: its `goatnets:` row, every component definition, and the deviations for
the goatnet or its members. Another goatnet's rows no longer move it; a change
to a component definition still moves every intent.

Once, after taking this release, every committed intent's `sources` changes,
so regenerate and sign each goatnet's intent:

1. Regenerate the pins and intents: `goatbuilder pins` (or
   `python3 ops/pins/generate-pins.py`).
2. For each goatnet, its CA holder signs its intent:
   `go run ./ops/enrollment/cmd/intent-sign --intent ops/consistency/intent/<goatnet>/intent.json --root-key <ca-state-dir>/ca.key.age --age-identity ~/.config/age/keys.txt`
3. Commit the intents and their `.sig` files; `goatbuilder pins --check` passes.

Also new: `goatbuilder validate` and `goatbuilder doctor` refuse an
`ops/goatbuilder/goatbuilder.yaml` that differs from what
`ops/goatbuilder/gen-config.py` generates from its sources (GB-613), one row
per difference. Put the change in its source (a site goes into the goatnet's
`members:` in the pins), then run `python3 ops/goatbuilder/gen-config.py` (#2500).

#### Added: goatbuilder bundle --ubuntu 26.04 and --ubuntu 22.04

`goatbuilder bundle --ubuntu` resolves a site's packages in the release's official
container. The containers are pinned by the digest of their multi-arch index in
`ops/goatbuilder/bundle-ubuntu.yaml`. That file named only 24.04, so a bundle for
the 26.04 or 22.04 machines the platform families declare was refused with GB-539.
It now names 26.04 (resolute) and 22.04 (jammy) as well. A test holds the file to
every release a family's model runs, except a release a model marks not supported.

#### Fixed: a CA gap rotation resumes with its own --next-ca file

`goatbuilder federate rotate <partner> ca gap --next-ca <pem>` (with or without
`--compromised`) run again with the same file, to carry on after the partner
confirms, refused with GB-318 "--next-ca is our current CA": its first run had
already made that CA our current one. The same gap now resumes, keeping its
record; a gap that is not under way is still refused our current CA, and the CA
it replaced stays retired.

#### Added: goatbuilder federate rotate <partner> ca switch --and-retire switches and retires our CA in one run

On a package v2 peering whose CA rotation is announced,
`goatbuilder federate rotate <partner> ca switch --and-retire` re-issues our leaves
under the next CA and drops the old CA in the same run, so each of our nodes
restarts once instead of twice. Our package and the agreement name the next CA
alone; the partner confirms them as for retire, and applies the new agreement
after our phase 14 passes. Once phase 14 has passed,
`goatbuilder federate rotate <partner> ca retire` reads the leaves back from the
running containers and, when each is issued by the next CA, records the rotation
retired without running any phase. `switch` then `retire` still work as before.

#### Added: doctor checks ansible's collections and what an AWS SSM connection needs

`goatbuilder doctor` has an `ansible:collections` row: it compares the collections the
`ansible-galaxy` beside `ansible-playbook` lists with `ops/ansible/requirements.yml` and
prints the install line with that path. New rows check boto3, botocore (named in
`ops/ansible/requirements.txt`) and `session-manager-plugin`. An unset environment
variable's fix now says to export it or run under `ops/scripts/with-secrets` (#2470).

#### Changed: doctor's AWS Systems Manager refusals are GB-616, which names what to install

When a run connects through AWS Systems Manager and `goatbuilder doctor` refuses
`python:aws-ssm` (boto3 or botocore missing from the Python ansible-playbook runs on) or
`tool:session-manager-plugin`, the row now carries GB-616. `goatbuilder explain GB-616`
names both installs: `<that Python> -m pip install -r ops/ansible/requirements.txt`, and
the AWS Session Manager plugin (#2626).

#### Fixed: doctor --credentials names phase 3 for a joining site's own secrets

At a site whose group_vars say `goatnet_founder: false`, `goatbuilder doctor --credentials`
skips the `<SITE>_*` secrets that phase 3 (`join-site-secrets.py`) writes and names that
phase, until this machine's record shows phase 3 done for the site. After that a missing
value fails the row. A founder's secrets fail as before (#2505).

#### Fixed: doctor --site judges the secrets rows on that site's own group

With `--site`, `goatbuilder doctor` judges the environment that holds the site on that
site's group only. A component the site declares absent in the pins, or turns off in its
group_vars, reads "not checked, as declared" even when another site of the goatnet runs
it. Without `--site`, every group still counts (#2468).

#### Fixed: doctor's AWS SSM rows cover an internet site before its relay inventory exists

`goatbuilder doctor` checks boto3, botocore and the Session Manager plugin for a site
standup treats as an internet site, before phase 5 writes its relay inventory. An
environment or site whose transport is `ssm` needs only `tool:session-manager-plugin`;
`python:aws-ssm` appears only when ansible connects over `aws_ssm`. `--env` and `--site`
limit which environments and sites these rows judge (#2534).

#### Fixed: federation phase 10 admits a goatlite founder that has a joining site

Federation phase 10's admission runs the core router's `zenoh-admit` dry run. When the
core's inventory is `inventory/doors-groupvars.ini`, every ansible call the admission
makes now reads `-i inventory/mgmt-hosts.ini -i inventory/doors-groupvars.ini`, as
join-node's door plays do. A founder whose group_vars name the joining site's router by
`hostvars` no longer stops with GB-195. Any other inventory is read alone (#2540).

#### Added: the goatrope target type, a network tap that decodes and sends

`ops/goatbuilder/targets/goatrope.yaml` adds a network tap that also runs goatrope's
decode-and-send role, sending over the machine's management interface, never a tap port.
The type `declares: [tap, decode-and-send]`. `join-node`, `reseed`, `standup` and
`doctor --target` print the machine's roles from `goatrope_extra_toml` and refuse a bad
declaration before any phase with GB-605. Phase 13 runs `network-tap-machine.yml`, then
goatrope at its pin (#2453, #2473).

#### Fixed: grow takes repo and components from a goatlite checkout's sources

`goatbuilder grow` accepts a four-fact `goatlite.yaml`. When the checkout has no
`ops/goatbuilder/goatbuilder.yaml`, `repo` comes from `ops/goatbuilder/project.yml` and
`components` from `ops/pins/fleet-pins.yaml`, as `gen-config.py` builds them. GB-306 names
a checkout that has neither file (#2498).

#### Fixed: join-node logs in as the node's ansible_user and checks PyYAML before phase 1

The steps of `goatbuilder join-node` that reach a node over SSH directly now use the
node's `ansible_user`, read as the plays read it, falling back to `deploy.ssh_user`.
GB-251 refuses only when neither is declared, and the run record names the source. A run
whose `python3` cannot import yaml is refused before any phase with GB-610, naming an
interpreter that can. The probe runs `python3 -I` (#2495, #2512).

#### Fixed: join-node asks for --address only when a phase in range reaches the LAN address

`goatbuilder join-node` refused every real run without `--address` with GB-242. It now
refuses only when a phase in the run's range reaches the node at its LAN address: phases
1 to 11, and phase 14 with `--via door`. The refusal names that phase. A resume over the
mesh such as `--from 12` or `--from 13` needs no `--address` (#2591).

#### Fixed: join-node phase 0 runs at a goatlite founder before phase 3 and phase 13 have made what it read

`join-node`'s phase 0 no longer refuses a joining site of a goatlite founder for two
things the run itself makes later. A database with no Spock extension, or with no Spock
node yet, at the founder of a first join, one that lists no other Spock peer, is no longer
an unread one (GB-506): a goatlite founder has no Spock node until phase 13 makes it. At
any other peer, a database with no Spock node is refused. A joining site's own `<SITE>_REPLICATOR_PASS`
is shared with the founder, and phase 3 (`join-site-secrets.py`) writes it, so phase 0
takes the founder's in its place (GB-501). Tutorial 2 runs `join-node` under
`ops/scripts/with-secrets` and lists the joining site's `spire.yml`, its SPIRE federation
with the founder and `grant_keyd_standby: true`. `goatbuilder doctor` says which checkout
a goatbuilder built from source runs from (F-586), and GB-582 and GB-584 name tutorial 2's
items by title (#2595).

#### Added: join-node phase 0 warns which Spock peers of a joining core do not answer

For a joining core, `goatbuilder join-node` phase 0 runs `ops/ansible/spock-peers-answer.yml`
after the readiness gate. It pings each peer the forward-origins check will read and
prints `warning: <text>` for each one that does not answer; the run goes on. A step's
`goatbuilder-warning:` line now shows at the normal output level, and an owed line from a
step started in the background reaches the run record (#2553).

#### Fixed: join-node refuses a placeholder line in mgmt-hosts-mesh.ini before any play reaches the node

A `join-node --via mesh` run that includes a phase from 5 to 10 now stops at its first
phase with GB-606 when `inventory/mgmt-hosts-mesh.ini` declares the node with its
placeholder (`TBD_<SITE>_MESH_IP_A`). That line would make the node unreachable in phase 5.
GB-606 names the line to delete; phase 10 writes it with the enrolled address (#2467).

#### Fixed: join-node refuses a read-only joining site that would take the founder's dashboard audience (GB-476)

A joining site's `vars.yml` copied from the founder's builds `auth_audience` from
`netbird_dashboard_oidc_client_id`. Without a client id of the site's own, the audience
is the founder's, and the hub refuses to write the site's read-only dashboard client.
`join-node` now refuses that plan before any phase with GB-476 and names the line to add
to the site's group_vars: `netbird_dashboard_oidc_client_id: "netbird-dashboard-<site_id>"`.
Tutorial 2 adds the line when it copies the founder's `vars.yml`, and the hub play's own
refusal names it too (#2434).

#### Fixed: the onboard runner's env file names the NetBird token when onboard_runner_netbird_token_env is empty

The onboard runner reads its NetBird API token from the variable its env file names
with `onboard_runner_netbird_token_env`. When that was empty, the line had no name and
set no variable, so the runner had no token. An empty value now names the token by the
founder-first rule: `<FOUNDER>_NB_API_TOKEN` at a joining site, the site's own
`<SITE>_NB_API_TOKEN` elsewhere (#2417).

#### Changed: phase 12 restarts the edge router and the republisher together

When a federation stage changes the files of both the edge router and the republisher, phase 12
used to restart the edge at the end of its play and the republisher about 15 s later, at the end
of its own: two gaps in the flow. With one driver, both plays now record the restart they owe,
and the republisher's run ends by restarting both in one task, on the edge and core hosts at
once. A run that fails before that keeps the restart owed for the next run. With two drivers,
each half restarts its own stack as before.

#### Fixed: phase 13 judges the site it stood up

`goatbuilder diff` takes `--group <member>` to compare one member group. Phase 13's
`deploy-ledgers-match-main` row runs `diff --env <goatnet> --group <site group>`; the
goatnet-wide comparison is the new `deploy-ledgers-match-main-goatnet` row, at warn.
`breakglass-node-is-on-the-mesh` reads SKIPPED for a break-glass node declared and not
yet built (#2455).

#### Fixed: the vendor gateway's picogrid-ecn pin is 0.1.1, which installs on Ubuntu 24.04 and 26.04

The picogrid-ecn pin moves to `picogrid-ecn-v0.1.1`. Its archive carries `lib/<X.Y>` for
Python 3.12 and 3.14, and its install.sh picks the one the machine runs. Phase 13 of
`join-node --class vendor-gateway` now installs it on Ubuntu 26.04 (#2529).

#### Fixed: phase 3 refuses an audit-subscriber V2 pin a site has not cut over to (GB-612)

The audit-subscriber row in `ops/pins/fleet-pins.yaml` declares `cutover: v2` or
`cutover: none`; a deviation may declare its own. Phase 3 of `join-node` and `standup`
now stops with GB-612, before the node changes, when the site's pin says `v2` and its
group_vars do not set `audit_subscriber_v2_enabled: true`, or the reverse. GB-612 names
the lines to add (#2482).

#### Fixed: a Spock peer that does not answer is named as owed, not a failed run

The forward-origins check (`spock-forward-origins-check`) reads the peers that answer
and prints a `goatbuilder-owed:` line for each that does not, naming
`spock-mesh-wire.yml --limit <this host>` to read it later. The run goes on. The run's end
prints each line as `owed (phase <id>): <text>`, `run.json` keeps them as `owed[]`, and
`goatbuilder show` lists them (#2501).

#### Changed: standup refuses a joining site (GB-611); join-node builds its first machine and every later one

A site whose group_vars say `goatnet_founder: false` joins a goatnet that already has
a founder. `goatbuilder join-node <env> --site <site> --node <first core> --class core`
builds its first machine, phases 1 to 15, and every later one. `goatbuilder standup`
and `ops/scripts/goat-standup.sh` now stop before phase 1 for such a site with GB-611
and print that command. Tutorial 2 runs `join-node` on hardware.

#### Added: goatbuilder bundle reads a host-wide image cache before any registry (GOATBUILDER_IMAGE_CACHE)

Set `GOATBUILDER_IMAGE_CACHE` to a directory, an OCI image layout, and `goatbuilder bundle`
copies each pinned image whose digest the cache already holds from it, with no request
to the registry. A request by digest still counts against a registry's pull limit, such
as Docker Hub's. Only the images the cache lacks are pulled, and they are added to it
for the next bundle on the host. A cached file is used only when its bytes have the
digest that names it. Unset, every image is pulled as before (#2377).

#### Fixed: join-node writes a joining site's mesh DNS nameserver group at the goatnet's hub

On a goatnet that names its hub (`goatnet_hub_site`), only the hub creates a NetBird
nameserver group (GB-560), and `join-node` phase 13 stopped there for every joining site.
The node's run now deploys the zone's replica and writes no NetBird object; the site's
group `<site>-mesh-dns`, its replica first and the founder's second, is then written by
`goat-coredns.yml`'s NetBird part run on the hub's group, through the hub's management.
A goatnet that names no hub keeps the single step at the node (#2372).

#### Fixed: `join-node` leaves a joining site's portal as a gap until its registry replicates

A portal away from the hub starts only once the hub's slot ranges reach its registry, and the registry replicates only at ADR 1165 step 6. The end-state model now keeps a joining site's portal as a gap that waits on replication of the portal registry (gate row I4), so `join-node` no longer deploys a portal that could not start, even with a write class open (#2370).

#### Fixed: `join-node` refuses a joining site whose data router dials no router

A joining site starts from a copy of its founder's group_vars, which declare no `goat_zenoh_connect_endpoints`, so its router only listened and samples never crossed between the sites. `goatbuilder join-node` phase 0 now refuses a joining site with an empty `goat_zenoh_connect_endpoints` (GB-602), naming both routers' mesh addresses by reference (`tls/{{ hostvars['<host>'].mesh_ip_a }}:7447`) and the founder's router redeploy. Tutorial 2 declares the link at both sites the same way (#2376), and its founder router redeploy runs under `ops/scripts/with-secrets`, which the play needs to read `zenoh_slot_pool_salt` (#2381).

#### Fixed: the config preflight refuses a site with no `netbird_acl_taxonomy:` stanza, and the example site keeps its secret bindings

`standup`'s config preflight refuses a site whose NetBird ACL taxonomy is not under `netbird_acl_taxonomy:`, checking the founder's stanza for a joining site, as phase 1's gate does; before, a stanza under the wrong key passed the preflight and failed phase 1 (GB-331). A site scaffolded from the example keeps each secret that is a binding to an environment variable under the new site's prefix, instead of marking it `TBD_`, and the example's `mgmt-hosts.ini` and ACL taxonomy files carry the section and key the preflight asks for (#2308).

#### Fixed: `join-node` installs the acceptance probe identity and goat before phase 15

When a joining site declares `assay_probe_enabled`, phase 15's goat rows run `goat` on the site's first management machine. `join-node` now runs `ops/scripts/create-assay-probe-identity.sh <site> --from-config` in phase 14, the same command `standup` runs in phase 12, so that machine has the probe identity and `goat` before the acceptance gate. A site that does not declare the probe skips the step (#2375).

#### Fixed: `diff`, `deploy` and the other transport verbs reach a typed group's machines

A network-jump machine is listed only in its target type's inventory (`inventory/<site>-network-jump.ini`), which the transport did not load, so `goatbuilder diff` reported the group unreachable. The transport now also loads each member group's typed inventory when the checkout has it, the breakglass type's included. Every caller gains it: `diff`, `status`, `deploy`, `rollback`, `play-rollback`, `release deploy` and doctor's reach (#2314).

#### Fixed: a joining site's NetBird token readers use its founder's token

A joining site has no NetBird API token of its own. The onboard runner, the service-identity gate, `goat-zenoh-portal`'s token variable and `mesh-health`'s registry token now name `<FOUNDER>_NB_API_TOKEN` at a joining site and the site's own token elsewhere, so `join-node` phase 3 no longer requires a `<SITE>_NB_API_TOKEN` that no joining site has (GB-480). The secrets scan that `join-node` and `goatbuilder doctor` run resolves the founder-first name (#2393).

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.16.0 — 2026-12-05

### For someone deploying

#### Added: bundle --ubuntu carries Docker's packages from Docker's apt source, and a run installs them offline

`goatbuilder bundle --ubuntu` now mirrors the packages a site's roles install from apt
sources other than Ubuntu's archive, such as docker-ce and containerd.io from Docker's.
Each source is declared in `ops/goatbuilder/apt-sources.yaml`. Its signing key is checked
against the sha256 its role pins, and the bundle's manifest names it under `apt_sources`.
A run with `--bundle` lists such a source only with that key, and refuses any other
(GB-583) before the host is changed. Offline, `docker-engine` installs Docker from the
bundle.

The package set is now the site's: a role's packages that the site switches off are
not in it. Tailscale is carried only for a site that sets `breakglass_tailscale_installed`.

#### Fixed: a goatlite's bundle built before its first run carries only the downloads that run declares

`goatbuilder bundle` lists a goatlite's downloads from the values the goatlite render
writes in standup's phase 1, even when the render has not run yet. A bundle built first,
as the zero-SaaS lab and an offline install do, no longer carries the goat-docs and
goat-get downloads a goatlite turns off. A run with `--bundle` refused those with GB-570.
Each dest is rendered with the site's values, such as `site_id`.

#### Fixed: a joining site's leaves are signed by its founder's CA, and no CA is minted for it

A joining site's certificate manifest must name its founder's CA, whose root the plays
read at `ops/enrollment/ca/<founder>/root-cert.pem`. `mint-site-certs.sh` refuses one that
names another (GB-588), and never mints a CA for a joiner, even with `--mint-ca-if-missing`:
a CA of the joiner's own would sign leaves the founder does not trust. A goatlite joiner's
phase 4 does not pass that flag. Tutorial 2 has a step that writes the joiner's manifest.

#### Fixed: a joining site's standup takes the founder's NetBird token

A joining site's standup no longer asks for a first login on its own dashboard and a
new NetBird token at phase 11. NetBird's users and tokens replicate from the founder,
so a joining site takes the founder's bootstrap token, `<FOUNDER>_NB_API_TOKEN`. When
that token is available, phase 11 has nothing to do. When it is not, the run stops at
phase 11 and names it. Each phase of the joining site's run reads the founder's value
under the site's own name, `<SITE>_NB_API_TOKEN`, in that phase's environment only;
nothing is stored under the joining site's name. `goatbuilder standup` and
`goat-standup.sh` plan it the same way, on either profile.

#### Added: standup --bundle puts the bundle's downloads where the roles look for them

A run with `--bundle` copies each download the bundle holds (`bin/<hex>`, an item of
kind `binary` in its manifest) to the path the role that needs it downloads to, before the first
package. It copies only the downloads this checkout declares, with the same path,
checksum and file name; a bundle naming any other file is refused before anything is copied (GB-570,
GB-571). The roles check the same checksum and fetch nothing that is already in place.
The goat-get and goat-docs downloads no longer force a fresh download when the file
in place has the declared checksum.

#### Fixed: a bundle entry whose destination is a directory takes only the declared download's file name

A bundle entry whose destination ends in `/` now places the file under the last segment of the declared download's URL. A different name, or a name holding `/` or `..`, is refused with GB-571 before anything is placed. First shipped in 0.15.0.

#### Fixed: `rotate <partner> ca announce` and `gap` read term_days from the declaration phase 3 reads

On a peering whose `federation.toml` goatbuilder renders (`federation_toml: rendered`),
`goatbuilder federate rotate <partner> ca announce` and `gap` measure `--next-ca` against the
`term_days` of `ops/federation/<environment>/peerings/<partner>/federation.toml`, the
declaration phase 3 offers the package from. They no longer look for a `federation.toml` in
the goat context, which such a peering does not have. `FED_DECLARATION`, when set for the
run, names the declaration for both. When the declaration cannot be read, the refusal names
the path it read.

#### Fixed: doctor skips the secrets of components the pins declare absent, and names phase 11's NetBird token

`goatbuilder doctor --env <env> --credentials` skips the secrets of a component whose row in `ops/pins/fleet-pins.yaml` is `absent: true` for the site, or an opt-in not taken. A missing `<SITE>_NB_API_TOKEN` is named as created at standup phase 11, the first login, not as a failure before the first standup. A switch that aliases another variable is decided through it.

#### Fixed: join-node compares the joiner's goatnet with its founder's, and refuses a pin table that does not parse

A joining site listed in a different goatnet from its founder's is refused (GB-582), and so is a pin table that is in the checkout but is not valid YAML; before, both passed the membership check.

#### Changed: a network-jump machine needs its SPIRE trust domain before any phase, and its group carries only its own pins

A network-jump machine's phase 13 mints its SPIRE join token for `spire_trust_domain`, which the spire role derives from `site_id` and `site_dns_zone` read for the machine itself. Its group is not the site's group, so it takes neither from there. `join-node --class network-jump` now refuses a run that reaches phase 13 before any phase (GB-589), naming each one the machine does not resolve, unless it resolves `spire_trust_domain`. Before, phase 13 stopped at a task whose output is hidden. Declare them in `group_vars/<site>_network_jump_hosts/vars.yml`.

A target type may list `carries:`, components whose pins its own phases read. network-jump carries `spire`, `spire-agent` and `herd-connector`, so `goatbuilder pins` writes only those three into its group's `pins.yml`, where before it wrote every image of the goatnet. Run `goatbuilder pins` and sign the goatnet's intent again.

#### Fixed: join-node's portal and id console steps take the site's Postgres password

At a joining site, `goatbuilder join-node` phase 13 runs the portal and id console plays with the site's `postgres_superuser_password`, so their stores provision their databases instead of stopping in the store's input check.

#### Fixed: join-node refuses a joining site that is not a member of the goatnet, and each site publishes its own mesh health

`goatbuilder join-node` refuses, before any phase, a joining site whose group is in no goatnet's `members` while its founder's is (GB-582); the message names the row to add to the pin table. Each site now publishes its mesh health under its own name, not one shared default.

#### Changed: join-node refuses a network-jump machine whose group lacks the goatnet's SPIRE images

A network-jump machine's SPIRE agent, installed in phase 13, reads the goatnet's `spire_server_image` and `spire_agent_image`. They reach the machine only through its group's `pins.yml`, which `goatbuilder pins` writes for a member group of the goatnet. `join-node --class network-jump` now refuses a machine without them before any phase (GB-414), naming the membership and the pins step. Before, phase 13 stopped with "'spire_server_image' is undefined".

#### Added: `join-node` refuses a joining site's LAN zone that lacks the site's own sign-in name

A joining site serves its own sign-in under `oauth2.<site_id>.<zone>`, and its
dashboard and every fenced surface send logins there. When the site runs its LAN
DNS, `join-node` now checks before any phase that
`ops/dns/<site_id>/<zone>.hosts` resolves that name to the node's address, and
otherwise stops with GB-584, naming the line to add. Tutorial 2 lists the site's
own names as a step before the real run.

The acceptance row `fenced-surface-oidc-client-exists` now reads the site's end
state. A site where no running container names a client reads N/A only when the
end state expects no client there; a client it expects and that is missing fails,
naming it. MinIO's console client is expected only where the site turns MinIO's
operator sign-in on (`minio_operator_idp_enabled`).

#### Fixed: join-node refuses a pin table it cannot read

Only a pin table that is not in the checkout is skipped. Any other read error, such as a file that is not UTF-8, is refused before any phase with GB-582, naming the table and the error.

#### New: `rotate <partner> ca distrust` stops trusting a CA of the partner's at once

When a CA of the partner's may be compromised, `goatbuilder federate rotate <partner> ca distrust
--fingerprint <sha256>` stops trusting it now and never again, without waiting for the partner.
The fingerprint must be one the agreement names for the partner; one of ours is refused. The run
records the CA in the peering's CA rotation record, writes `theirs-ca.pem` without it, and the
partner CA file an edge mounts when its group names `goat_zenoh_edge_partner_ca_path` (each old
file kept beside it), and runs phases 11 to 14: the edge's partner CA file leaves it out, and
the edge role refuses it there whether it installs its certificates or mounts them, so the edge
accepts no certificate it issued. Phase 5 then refuses a package of
theirs that still names it. A distrust that leaves no CA of the partner's trusted stops the data
from the partner, and is refused unless the run passes `--data-from-partner-stops`.
`rotate <partner> ca` lists the distrusted CAs and what the partner does next.

#### Fixed: on macOS, `image rpi5 --step flash` leaves the card attached for `--step verify-image`

On macOS the flash now ends by unmounting the card instead of ejecting it.
`/dev/diskN` stays, so `goatbuilder image rpi5 --step verify-image --device
/dev/diskN` reads the card straight after the flash, without it being taken out
and put back. The card can still be removed safely. The read writes nothing to
the card.

#### Fixed: standup at a joining site takes the shared secrets from the founder

`goatbuilder standup` at a site that declares `goatnet_founder: false` ran
`newsite-secrets.sh` in phase 3, which mints new values for the names every site
of a goatnet must share: NetBird's datastore key, the replicator's password, the
Kratos cipher and Ory's network id among them. Phase 3 at a joining site now runs
the step `join-node` runs there, `join-site-secrets.py <site> --founder <founder>`:
the shared values are taken from the founder's and compared with them by digest,
only the site's own are minted, and a value the joiner already holds is never
overwritten (GB-353). A joining site that names no `join_founder_site` is refused
before anything is planned (GB-250).

#### Changed: network taps run goatrope 0.4.1, whose recorder takes each frame as it is captured

The goatrope pin in `ops/pins/fleet-pins.yaml` moves to 0.4.1, verified against its signed `SHA256SUMS`. Its recorder takes each frame as it is captured, so a power cut on an inline tap no longer loses the frames of the last half second.

### For someone contributing

#### Added: standup has one place that names a joining site's founder

`Site::joiner_founder()` returns the founder's site id on a joiner that names one, and `Site::founder_var(suffix)` the founder's name for a per-site variable (`ZAGROS_A_NB_API_TOKEN` on a joiner of `zagros-a`). Phase 3 and phase 11 of a joining site use them.

### To be removed

Nothing.

## 0.15.0 — 2026-12-05

### For someone deploying

#### Fixed: a goatnet's CA can be created with the post-quantum key current age makes

`age-keygen` 1.4 makes a post-quantum key (`age1pq1...`) by default. `ca-init` took
only classic keys (`age1...`), so creating a goatnet's CA failed with that key, in
`mint-site-certs.sh --mint-ca-if-missing`, `--mint-ca-only`, a goatlite's render and
a goatlite's phase 4. `ca-init` now takes either kind. The CA key's recipients must
all be the same kind: age cannot encrypt to a mix, and `ca-init` says so and names
the `age-keygen` flag that makes the other kind.

#### Fixed: `doctor --env` checks only what one environment's stand-up reads

`goatbuilder doctor --env <env> --credentials` now skips the rows only a release
reads (gh, a candidate's image digest, crane, the goat contexts), under every preset,
with the reason in the row. A component whose flag in
`ops/goatbuilder/endstate/catalog.yaml` is set false in the environment's group_vars
has its secrets row skipped as declared. A plain `goatbuilder doctor`, the run before
a release, still requires the release rows.

#### Fixed: phase 1 asks for the portal's release-set decision

A goatnet whose portal renders a release-set registry either declares its own sets
(`portal_release_sets`) or takes the example registry on purpose
(`portal_release_sets_use_example: true`). Phase 1 now refuses a site that does
neither with GB-573 and names the three ways out, instead of the deploy stopping at
phase 12. The phase-12 refusal now also reads as GB-573, no longer as X-ANSIBLE-003.

#### Changed: rotate <partner> ca announce checks the CA key signs under our next CA

Before anything is written, `goatbuilder federate rotate <partner> ca announce`
checks that the CA key phase 8 reaches (`FED_CA_KEY`, or the opt-in age key) is
the key of `--next-ca` and signs: `mint-peering-leaves.sh --check-signing-key`
signs a throwaway request with it, verifies it, and keeps nothing. Otherwise
announce is refused (GB-318) with what the check said. The switch reads the key
by the same path, so while the rotation is announced that path reaches the next
CA's key.

#### Added: rotate <partner> ca announce announces our next CA without a gap

On a package v2 peering, `goatbuilder federate rotate <partner> ca announce
--next-ca <pem>` starts a planned rotation of our CA (ADR 1242). It records the
rotation first, beside our CA state, with a copy of the next CA's certificate,
then runs phases 3 to 14: our package announces the next CA
(`identity.ca_fingerprint_next`), the directory step uploads both certificates,
and phase 8 places both in `our-ca.pem`. Our leaves do not change, so data keeps
flowing. Every later run of the peering keeps announcing until the rotation
moves on. No CA key is written. Running the same announce again resumes
it; another next CA while one is under way is refused (GB-318).

#### Changed: of our CA rotation's stages, only distrust is still refused

`goatbuilder federate rotate <partner> ca announce`, `switch` (with `--back`),
`retire` and `gap` now run once their preconditions hold. `rotate <partner> ca
distrust` is refused with GB-189: its run is not built, and nothing is written
or run.

#### Added: rotate <partner> ca <stage> --dry-run prints the stage's plan

`goatbuilder federate rotate <partner> ca <stage> --dry-run`, and the same
command under `--mock`, checks the stage's preconditions and prints what the
stage would do: the record it would write, the files it would place and the
phases it would run. It reads nothing from a host, checks no CA key and writes
nothing; the CA rotation record and the working folder are unchanged.

#### Changed: rotate <partner> ca announce and gap need a next CA that outlives the agreement

`--next-ca` must stay valid for the longer of the rest of the agreement's term
(to the end of the day its `expires` names) and the term the next agreement is
offered for (`term_days` in the declaration, `federation.toml`), plus a leaf's
lifetime (`FED_LEAF_DAYS`). A shorter one, an agreement on disk whose term
cannot be read, or a declaration whose `term_days` cannot be read, is refused
(GB-318) before anything is written.

#### Changed: rotate <partner> ca retire and gap wait until the goat profile derives the new CA

Our package carries the CA the goat profile derives, so `goatbuilder federate
rotate <partner> ca retire` and `rotate <partner> ca gap` are refused (GB-318)
until the profile's root bundle and certificate derive the CA the stage moves
to: rotate the site's CA first. The refusal names the CA the profile derives
now, or why none could be derived.

#### Added: rotate <partner> ca retire and gap run

`goatbuilder federate rotate <partner> ca retire`, once every leaf our hosts
present is read back under our next CA, records the rotation as retired (the
next CA now current, the old CA retired for good) and runs phases 3 to 14: our
package names one CA, and the agreement composed after the partner confirms it
drops the old one. `rotate <partner> ca gap --next-ca <pem>`, for a package v1
peering or with `--compromised`, says first that data stops from whichever side
moves first until the other has moved, records the old CA as retired at once,
and runs from phase 3; our leaves are re-issued only after the partner has
confirmed the new agreement, by the same command again (it resumes). Phase 14
passing completes the gap rotation. `--compromised` marks the record, and
announce is refused for that peering from then on.

#### Added: rotate <partner> ca retire reads our leaves back from the running containers

Once our CA's rotation is switched and the goat profile derives our next CA,
`goatbuilder federate rotate <partner> ca retire` runs
`peering-leaf-readback.yml`, which reads the edge's two leaves and the
republisher's leaf from inside the running containers. Retire is refused
(GB-318) when a read fails, when what a container reads differs from the file
on its host, or when a leaf was not read at all; it never decides on the host's
file or the controller's copy. A leaf counts as issued by our next CA only when
that CA's key signed it.

#### Changed: ca retire requires each container started after its leaf was written

`goatbuilder federate rotate <partner> ca retire` requires each container
started after its leaf was written, no pending restart, and phase 14 passed
since the switch. The read-back play now records, for each leaf, the
container's start time (`docker inspect`, `State.StartedAt`), the host leaf
file's mtime and, on the edge, whether `.restart-pending` is in its
certificate directory. retire is refused, naming the leaf, when a restart is
pending, when a container started before its leaf file was written, or when
either time was not read.

#### Added: rotate <partner> ca switch --back puts the old leaves back until phase 14 passes

A switch keeps the leaves it replaced, owner-only, at
`<work>/pki/.switch-previous` until phase 14 passes; a resumed switch that
mints again keeps the leaves the first mint replaced, and a fresh switch removes
any leaves still kept before it starts. Before then, `goatbuilder
federate rotate <partner> ca switch --back` puts them back by rename, records
the rotation as switched back, and runs phases 8 to 14 with our leaves checked
under the current CA again; the partner still trusts both CAs. Once phase 14 has
passed after a switch, the kept leaves are removed and there is no way back.

#### Changed: rotate <partner> ca switch resumes until its phase 8 passes

`goatbuilder federate rotate <partner> ca switch` run again after a switch
whose phase 8 has not passed since it was recorded resumes that switch: the
CA rotation record keeps its id and time, and phase 8 re-issues our leaves
under our next CA. Until phase 8 passes, the command a stopped or failed run
names to carry on is the same `rotate <partner> ca switch`. Once phase 8 has
passed, switch is refused and the plain run carries on.

#### Added: rotate <partner> ca switch re-issues our leaves under our next CA

After an announce, once the agreement both sides confirmed names our next CA
and the announce run's phase 14 has passed, `goatbuilder federate rotate
<partner> ca switch` records the switch, then runs phases 8 to 14: phase 8
re-issues our peering leaves under the next CA, and phases 10 and 12 install
them (ADR 1242). The partner already trusts both CAs, so the only interruption
is the edge and republisher restart. Phase 8 reads the CA key the usual way
(`FED_CA_KEY`, or the age-encrypted key when opted in), and it must be the next
CA's. Every later run checks our leaves against the next CA.

#### Fixed: secrets init no longer blanks the OWNER_EMAIL you export

Since 0.14.0, `goatbuilder secrets init` wrote `OWNER_EMAIL=` and, without a single SSH
public key, `PLATFORM_ADMIN_SSH_PUBKEYS=` into the env file. Every run loads that file over
your environment, so a value you had exported was replaced by an empty one and standup
stopped in phase 1 with GB-060. Init now writes a value it does not have as a commented
line (`# OWNER_EMAIL=`), and writes no `OWNER_EMAIL` line when `deploy.owner` is declared.
A file written by 0.14.0 needs no change: an empty value in it no longer replaces one your
environment sets.

#### Fixed: standup phase 1 stopped on a goatlite grown to a full goatnet

A goatlite grown to a full goatnet keeps its lite pin table. Standup's phase 1 config
preflight read that table's list of goatnet names as if it held pins, and stopped with
`TypeError: 'frozenset' object is not a mapping` before any host was touched. It now
reads the pins from the merged table, which already holds the goatlite's.

#### Changed: network taps run goatrope 0.4.0, whose recording survives a power cut

The goatrope pin in `ops/pins/fleet-pins.yaml` moves to 0.4.0, verified against its
signed `SHA256SUMS`. A tap restarted by a power cut keeps its earlier recording, frames
are synced to disk as they arrive, and an inline tap's bridge forwards only while it
records.

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.14.0 — 2026-12-05

### For someone deploying

#### Fixed: a failing severity: warn acceptance row is recorded as WARN and no longer stops the run

The acceptance manifest marks a row `severity: gate` or `severity: warn`, but the
runner read every failing row as FAIL, so a `warn` row stopped standup's phase 13
and failed `goatbuilder assay`. A failing `warn` row is now recorded as WARN: it is
listed with its evidence, counted in its own column and on the GATE line, and does
not fail phase 13 or `goatbuilder assay`. A failing `gate` row still fails both.

#### Fixed: a goatnet that declares the assay probe names a missing goat before phase 12

Standup's phase 12 installs on the management machine the goat-cli release of
the goat on your machine. With no goat on either, its probe script ended with no
message, and phase 12 reported no known error. The script now says `goat is not
on PATH` and how to build it, and `goatbuilder doctor` checks for goat on your
machine for every site whose group declares `assay_probe_enabled`.

#### Added: goatbuilder bundle carries the binaries the roles download

`goatbuilder bundle <env> --site <site>` now adds to the site bundle each file
the roles download for the bundle's architecture, as
`ops/scripts/bundle-binaries.py --group <site>_hosts` lists them with the
site's variables. Every download with a declared sha256 is fetched once per
digest, checked against it and stored as `bin/<sha256>`. A release asset whose
URL the role learns only at run time (goat-get, goat-docs) is fetched from the
goatnet's release mirror (`goat_release_mirror_base`) when it is set, else from
the release on GitHub. `manifest.json` names each file with its digest, URL and
destination, and lists as not in the bundle each download with no declared
address or no declared digest. A download that cannot be fetched stops the
build with GB-541, and bytes with another digest with GB-542; no
`manifest.json` is left in the output directory. (#2155)

#### New: one holder changes a goatnet at a time, and every tool that changes one checks

`goatbuilder lock take <environment> --purpose TEXT --for 4h` takes a goatnet's mutation lock; `lock release`, `lock status` and `lock break <environment> --reason TEXT` release it, show it and break it with a recorded reason (ADR 1294). The lock is a record per environment on the `goatnet-locks` branch of the overlay's origin, written so that of two people taking it at once exactly one succeeds, and it expires on its own after at most seven days. `join-node` phase 0, the first gate of `standup`, `deploy`'s preflight and `ansible-preflight.sh` refuse to change a goatnet another holder has locked (GB-510), and refuse when the lock cannot be read (GB-517). Taking, releasing and breaking post on the session bus when it is there.

#### Fixed: a new goatnet can supply what standup's phase 1 asks for

Phase 1 refuses a run without `OWNER_EMAIL` and `PLATFORM_ADMIN_SSH_PUBKEYS`, and a
site's leaf certificates need the goatnet's CA. A new goatnet had no way to learn
either variable from `goatbuilder secrets init`, and GB-071's printed fix failed
when no CA existed yet.

- `goatbuilder secrets init` writes both variables into the env file and lists them
  as `OPERATOR` values. `PLATFORM_ADMIN_SSH_PUBKEYS` is filled from your own
  `~/.ssh/*.pub` when there is one.
- `.envrc.example` lists `OWNER_EMAIL` and says where each value comes from.
- GB-071's printed fix ends `--mint-ca-if-missing` when the site's CA root
  certificate does not exist, so the command creates the CA and then the leaf.
- Tutorial 1 section 3 creates the goatnet's CA (`mint-site-certs.sh <site> --mint-ca-only`)
  and names the two values.

#### Added: a new goatnet starts its first site from an example at the release

`ops/ansible/group_vars/_examples/zagros_hosts/` is one core host on a LAN for the synthetic
goatnet zagros, written from this release. `standup-config-preflight.py <site>_hosts
--scaffold <site> --scaffold-from _examples/zagros_hosts` starts a site from it: the name is
re-threaded, every decision is marked `TBD_`, and the absent block for
`ops/pins/fleet-pins.yaml` is printed. Phase 1 now refuses a site whose assay probe has no
`zenoh_universal_read_cns` entry or no `netbird_acl_tests`, and a component the management
compose file requires that is declared absent. `goatbuilder pins` names every `fleet: null`
component a goatnet lacks a deviation for in one refusal.

#### Fixed: goatbuilder rollback postgres-spock goes back through its deploy play

A component whose fleet-pins row says `rollback_via: play` (postgres-spock) is rolled
back by its own deploy play, never by a container flip. Each host's previous image is
deployed through the play, so the standbys and the primary go back in the play's order
and each host's replication and limits are checked as a deploy checks them.
`goatbuilder rollback postgres-spock --site <goatnet>` does this. A saved rollback plan
is refused for such a component, as is more than one step back (GB-554).

#### Fixed: `image rpi5`'s clone check names the boot order the way the Pi reads it

Step 02's check said the boot order 0xf416 tries the SD card first. The Pi reads
it right to left and tries NVMe first, then the SD card, then USB; the check now
says so. The Pi README gives the encryption time as a measured rate and shows how
to resume an interrupted encryption so a dropped session cannot stop it.

#### Fixed: `image rpi5 --step flash --yes` erases the named card without a terminal, and a read of an ejected card says why

`--yes` now confirms erasing the card `--device` names, so a flash from a script
or an agent with no terminal no longer stops at `01-flash.sh`'s Enter prompt
(GB-413) before writing. With no terminal and no `--yes`, the script refuses
before it writes. On macOS the flash ejects the card after its own read-back;
`--step verify-image` on a card that is not in the reader now says that, and
asks for the card in the reader again.

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.13.0 — 2026-12-04

### For someone deploying

#### Added: standup --bundle and join-node --bundle install packages from the bundle

With a site bundle that carries packages (`goatbuilder bundle --ubuntu`),
`standup --bundle` and `join-node --bundle` copy the bundle's `apt/` to each
host and list it as the first apt source before the first package is
installed, so the hosts install from the bundle what it holds. The hosts' own
apt still checks the archive's signature and each package's digest. In an
offline run (`--offline`) the bundle is the only apt source. After the run's
last step the source and the copy are removed and the hosts' own sources are
as they were.

#### Added: goatbuilder bundle --ubuntu <release> carries the site's packages

`goatbuilder bundle <env> --site <site> --ubuntu 24.04` now adds a partial
Ubuntu mirror to the site bundle: every package a stand-up or a join of that
site can install, with all of its dependencies, resolved in the release's
official container pinned by digest in `ops/goatbuilder/bundle-ubuntu.yaml`.
The mirror keeps the archive's signed `InRelease` and its `Packages.xz`, so the
hosts check each package against the archive's own key. `manifest.json` names
each package with its sha256, and lists as not in the bundle each package the
release does not carry, such as those from a third-party apt source. A release
with no declared container stops with GB-539, and a run without docker with
GB-540, before anything is written. Without `--ubuntu` the bundle carries no
packages and its manifest says so.

#### Fixed: an offline goatlite run with a bundle no longer asks for downloads a goatlite never makes

`goatbuilder standup --offline --bundle` on a goatlite no longer refuses
(GB-548) for the goatbuilder payload goat-get serves only when
`goat_get_goatbuilder_enabled` is true, or for the relay image archive
`goat-relay-deploy.yml` fetches: a goatlite runs neither. On a goatlite
`ops/scripts/bundle-binaries.py` is run with `--preset lite`, which marks a
playbook no goatlite runs as unselected. On every site, a role's task file
included only under a condition the site's variables make false is unselected.

#### Fixed: a goatlite's first standup gives phase 12 the management name phase 1 renders

A goatlite's standup plans every phase before phase 1 renders its group_vars, so
phase 12's ACL play was given `netbird_mgmt_url=https://` with no host when phases
11 and 12 ran in one invocation, and failed with GB-331 until it was resumed with
`--from 12`. The plan now uses the name the render writes, `netbird.<zone>`.

#### Fixed: join-node counts a health rollup as built when its publisher's play ran

`goatbuilder join-node` listed a joining site's `node-net-health-rollup` and
`consistency-health-rollup` as declared with no join-node step to build them, even
when phase 13 ran the play that builds them. A rollup is built by its publisher's
play where the site turns it on (`node_net_health_rollup_enabled`,
`consistency_health_rollup_enabled`), and join-node now reports it that way.

#### Added: `goatbuilder federate rotate <partner> signing --new-seed <file>` rotates our signing key

The command takes a new Ed25519 seed that the operator made by hand. It
copies the current seed beside itself as `<seed>.previous-<id>` (0600),
writes the new seed over it, and records the rotation in
`<work>/rotation.json`. It then runs phases 3 to 5: phase 3 signs our package
with the new seed, and phase 5 hands the key over to the directory with the
previous seed. The run stops at confirmation 1 with our new key to read aloud.

The command refuses, before anything changes:

- a missing new seed, a file that is not a seed, or the current seed (GB-496);
- a seed another peering also signs with, naming that peering (GB-495).

A resumed run keeps the rotation's id. The partner takes our new key in their
phase 5 with `--partner-key` and `--accept-partner-package` (ADR 1289).

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.12.0 — 2026-12-04

### For someone deploying

#### Fixed: phase 10 admits and backs out on a slot-pool core without an org fragment

On a core router the goat-zenoh role runs with `zenoh_identity_model:
per-uuid-slot-pool` (every goatlite core), phase 10 of `goatbuilder
federate <partner>` stopped with GB-194: it fetched the org fragment at
`goat_zenoh_acl_org_path`, which the role creates only for per-vendor cores.
On such a core, with `FED_CORE_ACL_ORG` unset, admission now fetches, merges
and places no org fragment: the role renders the whole access control from
its declarations, and the partner's `zenoh_sovereign_peerings` entry carries
the admission. Every ansible call it makes runs through `with-aws` with
colour off and Ansible's output format pinned. Its dry runs and its
restart run only the role's `zenoh-admit` tasks (`--tags zenoh-admit`: the
read-only pre-flight checks, the router leaf and the render, with the
restart they notify), so an admission never delivers trust roots, the
compose file or an image. The router leaf must go where the role reads it
on the core machine, host_vars included (GB-236). The mode and the configuration path are read as the core
machine resolves them (`ansible-inventory --host`); when its variables
cannot be read, the run says so. The core group must hold one machine as
`ansible-inventory --list` counts them, and when that command fails,
admission stops (GB-236). Sovereign ids must be 2 to 16 of a-z, 0-9 and
'-', CNs only A-Z, a-z, 0-9, '.' and '-', and key expressions printable
ASCII without space, quote or backslash (GB-194).
Before approval it runs the role's play in check mode with that entry, with
Ansible's diff size limit raised, applies the diff of the configuration to
the live file, and compares the two sides as parsed entries. Refused
(GB-195): output with an escape sequence, a diff line with any other
control character but tab, a task reported changed other than the render,
the router leaf and the restart, each matched with its role; a
configuration holding a character the router could read otherwise (a
carriage return, U+2028, U+2029, other control or whitespace characters,
anything but printable ASCII in a string, also by an escape), a duplicate
key or rule, subject or policy id, a number outside JSON5's grammar, a rule or subject without an id, an unquoted
word that is not a JSON5 value, or nesting deeper than 64 levels.
The summary shows the whole diff, every entry the partner can reach (its
own rules, subjects, policies and stores, the rules its policies name,
subjects that name one of its CNs or no CN and what they link, and the
access-control settings) as the core will hold them, and every other
changed entry, counted, as applied by this restart; the agreement's
fragment follows, labelled as the agreed rules. The approval digest covers
the entries the partner can reach and the digest of the other changes:
other changes than the ones shown need another approval. A dry run whose
diff Ansible skipped, that names another file, that changes none of the
partner's entries while its entry changes, that changes lines but no parsed
value, that changes another sovereign's entries, that adds a subject
with no CN (it matches every certificate), or that changes a policy or rule
reached through one already live is refused (GB-195), as are
`FED_CORE_ACL_SEED` or `FED_CORE_ACL_OUT` (GB-194). The dry run after
placing must give the same approval digest, and the live configuration must
not change before the restart, or nothing restarts and the placed files are
put back (GB-195). The CA bundle the router loads at the restart is read
from the core and each certificate shown by fingerprint and subject; the
approval digest binds the fingerprints. A trust root that
`goat_zenoh_extra_ca_paths` names but the bundle does not hold yet is
refused until the core is deployed with its play (GB-195), and the bundle
must be the same just before the restart (GB-195, placed files put back)
and after it (GB-196). The render must name that bundle only (an
endpoint carrying its own root is refused), keep mTLS on, and listen on
and dial `tls/` and `quic/` endpoints only. The configuration, the TLS
folder and everything in it must not be symbolic links on the core host,
before approval and just before the restart (GB-195). Its module calls on the core pass their arguments as JSON, and an
inventory path it reads that is not in clean absolute form, or a value
holding a Jinja statement or comment, is refused (GB-236). The compose
file the restart uses is shown in the summary; it must be the role
template's tree: the same keys at every depth and list items, the values
the template writes, and each value it fills in its variable's form with
no quote or line break (so no entrypoint, configs, secrets, device
request, other healthcheck command, port on every interface or extra
label; no `$` even written as a YAML escape, YAML tags such as
`!!binary`, YAML anchors, aliases, merge keys or explicit keys, YAML
directives or NUL; no volume mode other than `ro` and no read-write
configuration or TLS mount, mount paths Compose would clean, two volumes
with one target, or a volume inside another's target), mount the
configuration and TLS folder admission reads, and its digest is bound and
checked like the bundle. An inventory that sets `goat_zenoh_admit_restart`,
or fleet pins that deploy the router with another play than
`zenoh-deploy.yml`, are refused (GB-236). A change to
`access_control.enabled` or `default_permission` is refused. The restart
always recreates the router, and the run checks the container is new and
running and the role's wait ended ok after its retries, and that nothing
outside the render, the leaf and the restart changed in that run (GB-196). An admission writes no
rollback-ledger row. After the restart the live configuration is read
again; when any entry is not the one the dry run after placing rendered
(the portal's slot and carry subjects that reach no sovereign aside), the
run says so (GB-196).
`goatbuilder federate backout <partner>` on such a core reads no
org fragment either: it takes the partner out of `zenoh_sovereign_peerings`,
runs the role's play with the paths the core machine resolves, and
converges only when the live configuration, read after the run, no longer
holds the partner's rules; a value in any entry the role would render raw
stops it, naming the file, the entry and the field. Per-vendor cores and
`FED_CORE_ACL_ORG` work as before. (#1921)

#### Changed: federate's refusal of an unagreed transport carries GB-553

When the signed agreement selects a transport this checkout has no play for,
`goatbuilder federate` phase 11 refuses and opens neither transport, as
before. Its phase label, and so the failed row a run prints, now carries
GB-553, which names the transports there are plays for and how to resume.

#### Fixed: the goatlite image list holds the images its plays' roles run with no pin

`ops/scripts/standup-images.py --preset lite`, which a prepared VM image, a
site bundle and the local-registry recipe read, listed only the pin table.
It now also lists every digest-pinned image a goatlite play's roles name with
no pin governing it (a role default, `group_vars/all.yml`, or a template's
default): the NetBird dashboard, grant-keyd, spiffe-helper, CoreDNS, Ory Hydra,
Ory Kratos and Traefik, which a goatlite on a site with no route out otherwise
fetched on its first run. With `--image-registry`, a goat image that only a
role names is left out of the list and named on stderr (#2063).

#### Changed: goatbuilder image writes the SSH keys from a key list, and refuses without one (GB-515)

`goatbuilder image rpi5` now takes the SSH public keys the image lets in from
a key list, and refuses its `prerequisites`, `flash`, `verify-image` and
`boot` steps with GB-515 when there is none. Name the list once for the shell:

```bash
export GOATBUILDER_AUTHORIZED_KEYS=~/zagros-overlay/authorized_keys
```

The file holds OpenSSH public key lines, one key a line; blank lines and `#`
comments are skipped. Or give it with `--authorized-key FILE`, repeated to
merge several files (the flags win over the variable; a key in two files is
written once). The workstation's own `~/.ssh/id_ed25519.pub` is no longer put
in the image: add it to the list if it is to log in. A line that is not exactly
one public key (options before the key, an unknown type, a key that does not
decode, a quote or other unsafe character in its comment) is GB-516, naming
the file and line.

`01-flash.sh` writes every listed key into the card's `user-data` and leaves
the checkout's `user-data`, placeholder and all, as it is.
`01b-verify-image.sh` fails a card whose `user-data` authorizes a key missing
from the list or misses a listed one, and the first-boot proof adds a keys row
that fails naming any listed key the Pi's login user does not authorize. A
read of every proof and `--dry-run` need no list. The scripts run by hand
without `AUTHORIZED_KEYS_FILE` work as before.

#### Fixed: a coded refusal under -o json or -o yaml names its code on stderr too

With `-o json` or `-o yaml`, a refusal printed only its message on stderr; its code
was in the document on stdout alone. stderr now carries the same
`(GB-NNN — goatbuilder explain GB-NNN)` line as in table mode, so a log of stderr
names the code.

#### Changed: rotate <partner> ca prints where our CA's rotation stands and checks each stage

`goatbuilder federate rotate <partner> ca` no longer refuses outright (GB-282).
With no stage word it prints where our CA's rotation stands on that peering and
the next stage (ADR 1242), and changes nothing. A stage word (announce, switch,
retire, gap or distrust) has its preconditions checked before anything runs:
announce needs a package v2 peering and `--next-ca` with our next CA's
certificate alone; switch needs the agreement both sides confirmed to name it;
retire needs every leaf our hosts present to be issued by it; gap is for a v1
peering or, with `--compromised`, a CA that may be compromised. A failed
precondition is GB-318. The stages' runs are not in this release: a stage
whose preconditions hold is refused with GB-189. An unknown stage word is
GB-282, whose title is kept from the release that refused every `ca`.

#### Fixed: a goatlite's SPIRE server binds on its LAN address without spire_server_bind_on_mesh

On a goatlite, `mesh_ip_a` is the machine's own LAN address, and a SPIRE server
bind on it without `spire_server_bind_on_mesh` was refused, by the role's
assertion and by join-node's network-jump plan (GB-490). A bind equal to a
`mesh_ip_a` outside NetBird's 100.64.0.0/10 is now the LAN path and is taken.
Inside that range the switch is still required, and every other refusal stays.
A SPIRE server outside that range that `inventory/mgmt-hosts-mesh.ini` names on
no line is no mesh peer: join-node's plan no longer reads the live policy for it
and says no mesh rule can reach it, and a check at run time stops the run
(GB-491) when the mesh inventory does name the server or cannot be read (#2068).

#### Added: standup --offline --bundle checks, before phase 1, that the site bundle holds everything the run needs

An offline stand-up fetches nothing, so the site bundle must hold every image,
binary and package the run would download. `goatbuilder --offline standup
--bundle <dir>` now compares the bundle with the checkout before phase 1: each
image digest the site's pins name in the bundle's image layout, each download
the roles declare with a digest under `bin/<sha256>` with those bytes, and the
bundle's packages. When anything is missing it is refused (GB-548), listing
each missing item by kind and name, and no host is touched. A download with no
declared digest cannot be carried by a bundle and is listed too.

Until `goatbuilder bundle` copies binaries and packages into a bundle, every
offline run with a bundle is refused for those two kinds. A run without
`--offline` is not checked: it fetches what the bundle lacks.

#### Changed: a role's sessions as postgres in a site's databases set role none and read a login's tables with COPY

Every psql session that goatbuilder's roles run as postgres in a site's
store databases (the portal registry, the id console's stores, the admit
audit and the Spock tooling) now starts with `role=none`, a search path of
`pg_catalog, pg_temp`, standard conforming strings, and no reads through
views or foreign tables. A login's tables are read with COPY. The drift
watch and the audit forwarder refuse a login that is a member of a superuser
role (#2060).

#### Added: phase 5 binds a partner's new signing key when both values are given

When a partner changes the key that signs its package, phase 5's directory
step saves the new package at `<work>/theirs.rekey.json`, with the new key
beside it, and places nothing. Phase 5 of `goatbuilder federate <partner>` now
places that package and binds the new key only when both values read aloud on
the call are given: the new key (`--partner-key`, or typed at a terminal) and
the package's digest (`--accept-partner-package`, or `yes` at a terminal). The
package must verify under that key and name the declared partner, and a package
older than the one held is still refused (GB-308).

The old package is kept aside, the partner's line in the keyring is rewritten
with the new key, and the run journal records `partner-key-rebound` with the
old key, the new key, the digest and how each was given. Every later check
uses the new key. A missing value stops the run and a wrong one fails it
(GB-191), each named, and nothing is placed. A run without values names a
waiting re-binding and the two flags that confirm it.

#### Added: a two-driver peering hands phase 12 to the edge driver

On a peering declared `drivers: two`, `goatbuilder federate` now hands phase 12
off as it does phases 1, 2, 3, 11, 13 and 14. The controller first runs the
edge router's read-only checks against our core itself
(`peering-zenoh-core-checks.yml`), then stops carrying the edge group's rendered
files, the agreement, the edge's two certificates, our CA's certificate, the
partner's CA and the checks' record, never a key. The edge driver runs
`peering-zenoh-edge.yml` alone; `goatbuilder federate import` checks that every
edge host runs the router and presents the outward leaf carried, and
`--from 12` checks our core again before the republisher runs. A later phase
12 stop that would hand the edge other certificates is refused with GB-549
(#2107).

#### Fixed: goatbuilder federate runs from a checkout at its release tag

A federation run from a checkout at the goatbuilder release tag, as the
federation runbook asks, stopped at phase 2 with GB-064: each play judged the
tag against the trunk's main, though `goatbuilder standup` accepts the same
checkout. `goatbuilder federate` now judges the checkout once before its first
phase, as standup does, and every play is judged against the commit that check
passed. A checkout behind main is still refused.

#### Fixed: phase 10 places the router leaf under a state directory in the controller's home

Phase 10 admission on a goat-zenoh role core refused every goatlite core with
GB-236: the controller's state directory is declared as
`{{ lookup('env', 'HOME') }}/.goat/state`, which admission read as a template.
Admission now renders that one form as the role's own filter does, so the
router leaf goes where the play reads it. Every other templated value is still
refused with GB-236 (#2119).

### For someone contributing

#### Changed: the component_source tests name the Python modules they need instead of failing

The two dry-run tests in `crates/goatbuilder/tests/component_source.rs` need
python3 with PyYAML and jsonschema. Without them the tests now print the module
names and `pip install pyyaml jsonschema` and stop, as `flows.rs` does, instead
of failing with GB-383 (#2093).

#### Fixed: in test builds a runner call from another thread leaves the open run alone

goatbuilder's run state and progress frame sink are process-wide, and tests run
side by side in one process, so a test's runner calls on its own thread could
land in another test's open run and leave a step without its `step-finish`. In
test builds a run now belongs to the thread that began it, and the ticker
thread it starts; a runner call from any other thread sees no run and writes
to stderr. Release builds are unchanged (#2089).

### To be removed

Nothing.

## 0.11.1 — 2026-12-04

### For someone deploying

#### Added: the directory step, admission and the peering edge carry a partner's confirmed CA set

When the agreement (v2) names a partner's next CA beside its current one
(ADR 1242), phase 10 of `goatbuilder federate deploy` admits the edge with
both: their CA file must hold exactly one certificate per CA fingerprint the
agreement names for them, in any order, and that file is what it places for the
edge. A certificate missing, extra or present twice is refused (GB-194), naming
it. A v1 agreement, or one naming no next CA, is admitted with its one CA as
before.

The `goat-zenoh-edge` role's certificate check takes the same set: the partner
CA file it installs holds one CA certificate per fingerprint the agreement names
for the partner, so the partner-facing listener trusts both CAs during the
overlap. A certificate the agreement does not name is refused before anything is
written.

Phase 5's directory step places the same set: one certificate per CA
fingerprint the partner's package names, current CA first. Phase 5 tells it the
set it confirmed, and a package that names another set (its next CA changed,
added or dropped since the fingerprints were read aloud) is a new phase 5
question: nothing is placed (GB-327).

The admission summary you approve names every certificate their CA file holds,
in the file's order, each with its role (current or next), subject, fingerprint
and validity, and the approval binds to that list: a file that holds anything
else, or the same certificates in another order, is refused (GB-194) and nothing
is placed.

#### Changed: a CA file holds only CERTIFICATE blocks in the standard form

A CA file holds only CERTIFICATE blocks in the standard form. The edge's CA
files are written from the certificates the check read, in standard form.

#### Added: the directory step uploads our next CA beside the current one

When our package (v2) announces the CA that will issue our leaves next
(ADR 1242), phase 5's directory step uploads both CA certificates, current
first, from `FED_CA_CERT` (a bundle holding both) or with the next one in
`FED_NEXT_CA_CERT`, and reads both fingerprints aloud. A set it cannot complete
uploads no CA, naming the missing one. A v1 package uploads its one CA as
before. Nothing yet makes our package announce a next CA.

#### Added: doctor checks docker compose for an environment that declares a peering

`goatbuilder doctor` runs `docker compose version` for each environment that
declares a peering in `goatbuilder.yaml` `peerings:`, as row
`env:<env>:docker-compose`. The row passes with the version, or is refused with
GB-543, naming the environment and its partners, when docker, its compose plugin
or the plugin's version is missing. `federate` phase 12 deploys the edge with
`docker compose` from this machine (#2035).

#### Added: the peering edge checks our leaves against our own CA set

When the agreement (v2) names our next CA beside the current one (ADR 1242),
the `goat-zenoh-edge` role's certificate check requires our CA file to hold
both, and accepts our leaves issued under either, naming which. When the role
installs our CA file, and when it is placed by hand, it must hold exactly the
CAs the agreement names for us; one missing or extra is refused before anything
is written. Our CA file never holds the partner's CA, and an agreement naming
one CA for both parties is refused. A v1 agreement, or one naming no next CA
for us, is checked against our one CA as before.

#### Added: a two-driver peering's phase 11 over ipsec-fips runs on the edge driver

A peering declared `drivers: two` whose agreement chose ipsec-fips used to
refuse phase 11 (GB-267). Now the controller stops at phase 11 with a
hand-off that carries the agreement alone, by sha256: `peering-edge.yml`
reads its values from the checkout at the hand-off's commit, and nothing
from `<work>`. The edge driver runs the hand-off's command, which runs
`peering-edge.yml` with `peering_transport_result` and writes what the edge
holds: the link interface and whether its service is active, the two peering
identities, our leaf certificate (its subject, sha256 and the certificate
itself), the partner CA's sha256 and the interface's addresses. No private
key is read. On the
controller, `goatbuilder federate import <peering> 11 <file> --sha256 <code>`
refuses a result whose identities are not the agreement's, whose leaf
certificate is not the one whose sha256 the edge read or is not issued to our
identity, whose link service is not active, or whose interface does not hold
our link address (GB-277), and prints the partner CA's sha256 to read against
the fingerprint the partner gave. Give the import our per-peering IPsec CA
certificate with `--ipsec-ca <file>` and it also checks that CA issued our
leaf, refusing it otherwise (GB-277); without the flag it prints a row saying
the leaf's chain was not checked. The controller then goes on with
`--from 12`.

#### Changed: a peering's SPIRE server host at a joining site is refused (GB-493)

`goatbuilder federate`'s plan is BLOCKED with GB-493, and goat-peering-spire stops before any task reaches the host, when `peering_spire_server_host` names a host whose own values put it at a joining site (`goatnet_founder: false`, or `join_founder_site` set). A partner federates with the founder's SPIRE server; name a host of the founder's site.

#### Changed: a peering's SPIRE server host that is not in the inventory blocks the plan (GB-493)

`goatbuilder federate`'s plan is BLOCKED with GB-493 when `peering_spire_server_host` names a host that is not in the peering's inventory (`inventory/peering-edges.ini` and the per-peering files), as goat-peering-spire already refuses it: whether that host is at the founder's site cannot be read. Add it to the inventory, or name the host of the founder's site that runs its SPIRE server.

#### Fixed: a two-driver import is used only for the stop that waits for it

In a two-driver peering, `federate --from 14` decides from the edge's lines only
while phase 14 is still the stop they were imported for: the same commit, the
same carried `acceptance/ids.json`, the imported bytes unchanged and no earlier
phase ended since. Otherwise it fires its half again and makes a new stop, and a
row names the reason. Each stop of phases 11 and 13 draws its own value, which
the hand-off passes to the edge driver with `--stop`; the import refuses a result
that names another stop's value (GB-277) (#2043).

#### Fixed: an empty first-login password variable is refused with its code, GB-535

When `join-node`'s phase 2 has to seed the SSH key with the node's first-login
password and the variable that holds it is empty or unset, the refusal now
starts with `GB-535:` and names the variable, so a drill log or a terminal
names the error. Nothing is sent to the node, as before, and the exit is still 65.

#### Changed: GB-374 names the release tag checkout as well as the source build

A release binary run from a checkout newer than itself meets GB-374. Its fix, in
`doctor`'s `targets` row and the catalog entry, now also names the release's own
tag: `git fetch origin tag goatbuilder/v<version> && git checkout
goatbuilder/v<version>` (#2017).

#### Changed: goat-get and goat-docs check each release asset against a digest the goatnet declares

goat-get serves the goat CLI, and when enabled the SDK, kmod and octo-pod. goat-docs serves the docs. Each now downloads a release asset only if the sha256 declared for it matches. The digests are declared by release tag (`goat_get_release_sha256`, `goat_get_sdk_release_sha256`, `goat_get_kmod_release_sha256`, `goat_get_octopod_release_sha256`, `goat_docs_release_sha256`, `goat_docs_goatbuilder_release_sha256`). The roles' defaults declare them for their default tags. A goatnet that sets its own release tag declares that tag's digests in its group_vars, from the release's `SHA256SUMS`. Otherwise the role refuses before any download and names each asset that has no digest. kmod and octo-pod declare none by default, so enabling either needs its tag's digests. goat-docs no longer reads the `.sha256` file published beside its tarball.

#### Fixed: a goatlite's first plan shows phase 11 as the run does it, with no author banner

A goatlite's first `standup` is planned before phase 1 renders its group_vars.
The plan now counts such a goatlite as a founder, as the run does: phase 11 is
shown as minted, not manual, and the "author the config surface first" banner is
not printed (#2016).

#### Added: grow's hand-over prints its three steps

A real `goatbuilder grow` prints its hand-over as three steps: write the grown
configuration, hand the rendered files over, and remove `goatlite.yaml`, each
with its heading and how it ended, as the long-running verbs print their
phases. Under `--progress json` each step has its `step-start` and
`step-finish`. A run again after the configuration was written says that step
is skipped. A real run now writes a run record; `--dry-run` writes none.

#### Changed: a hand-placed bundle must name exactly the agreement's CAs

The `goat-zenoh-edge` role's certificate check now holds a hand-placed our-CA
file (`goat_zenoh_edge_our_ca_path`) to the same rule as the file the role
installs: exactly the CAs the agreement names for us, each once. A bundle that
also carries a root or another issuer, such as our CA named as an intermediate
beside its root, was accepted before and is now refused before anything is
written. The refusal names the file and says to supply our CA set only; replace
the bundle with our CA certificate (and, during a CA rotation, our next CA's).

#### Fixed: goatbuilder image rpi5 asks for root once per step

`goatbuilder image rpi5 --step flash` asks for root once. On a run with no
terminal it used to ask for each command, because sudo then keeps nothing
between calls: the unmount, the write, the read-back reads and the eject each
asked. `01-flash.sh` now runs the whole step as one root process, through
`SUDO_ASKPASS` when there is no terminal. That process writes the card, copies
the boot files, reads the card back with `01b-verify-image.sh` and unmounts or
ejects it, and the flash's exit is its proof. goatbuilder no longer reads the
card before a flash or after it. `--step verify-image` on a card you cannot
read asks once, and a card that is not there is refused before anything asks.
The Linux path changes the same way.

#### Fixed: goatbuilder image rpi5 asks for root once per card, and reads a card on macOS

`goatbuilder image rpi5` asks for root once per card. After a flash whose
read-back held, the next step it names is boot, not verify-image, and a run
reads the card at most once, so `--step verify-image` asks once. When sudo
asks through `SUDO_ASKPASS`, the dialog opens once: an answer that timed out or
failed ends the step instead of opening the dialog again.

On macOS, `01-flash.sh` turns Spotlight off on the boot partition as soon as it
is mounted for the copy, copies without `._` files, and unmounts it before the
read-back. `01b-verify-image.sh` no longer fails on what a Mac writes on a FAT
volume it mounts (`.Spotlight-V100`, `.fseventsd`, `.Trashes`,
`.TemporaryItems`, `.metadata_never_index`, `.DS_Store`, `._` files), and
still fails on any other extra file. It reads the card from `/dev/rdiskN` in
4 MiB blocks instead of through the buffered `/dev/diskN`, which moves
16 KB at a time.

#### Added: image prints its step as the long-running verbs print their phases

A real `goatbuilder image <model> --step <step>` prints the step's heading and
how it ended, and under `--progress json` its `step-start` and `step-finish`. A
step whose proof already holds says it is skipped; a person's step (the boot,
the encryption, the Tang binding) says it is stopped, with what the person does.
The builder's scripts that ask questions keep the terminal at every level, so
their prompts show. A real step now writes a run record; `image` without a step,
with `--check` or with `--dry-run` writes none.

#### Added: goatbuilder image takes the Ubuntu release to build

`goatbuilder image <model> --ubuntu <release>` builds that release, with the
image its model's entry pins for it: `os.golden_image` in the family file is
now one pinned image per release, and `00-prerequisites.sh` downloads the one
goatbuilder names. A release the entry does not mark built or measured is
refused before anything runs (GB-536), as is a missing `--ubuntu` where more
than one is. On the `rpi5`, 24.04 is built and needs no `--ubuntu`; 26.04's
image is pinned and its steps are not built yet.

#### Fixed: join-node refuses a joining site's LAN DNS without its zone file

When a joining site declares its LAN DNS (`lan-coredns`), `goatbuilder join-node`
now checks, before any phase, that the zone file its play serves,
`ops/dns/<site_id>/<zone>.hosts`, is in the checkout and carries
`mgmt-<site_id>-01.<zone>`, the name the play's smoke test asks. Without it the
run stops with GB-520, which names the file and the name, instead of failing
partway through phase 13. The VM lab's two-site run now writes the joining
site's zone file.

#### Changed: the mesh DNS step reads the founder's management name or refuses

`goatbuilder join-node` takes the founder's management API for a joining site's mesh DNS step from the founder's own group_vars only: `public_mgmt_fqdn`, else the founder's `site_dns_zone`, read from any file of the group. When the founder declares neither, join-node refuses the plan (GB-497) and names the setting to add.

#### Added: join-node gives a network-jump machine a SPIRE agent that attests to its own site's server

`goatbuilder join-node --class network-jump` now runs, in phase 13 before the machine's own play, `spire-agent-deploy.yml`: an agent-only SPIRE node that holds no CA and attests to its site's own SPIRE server (ADR 1164), the site's router_role A host. The server's values, read where Ansible reads them (host_vars, inventory line, the site's group_vars, group_vars/all), declare how the agent reaches its attestation port: a LAN IPv4 address the machine shares with the server (`spire_server_bind_address`), or the server's own mesh address with `spire_server_bind_on_mesh: true`. With neither, join-node refuses the plan (GB-490). Before the agent attests, a gate reads the live NetBird policy through the founder's management API, as the founder's group_vars name it (`ops/scripts/spire-mesh-rule-check.py`): on the mesh path it requires the one rule from every network-jump machine of the site alone to the server peer alone, tcp on that port alone, one-way, and no other rule between them; on the LAN path it requires that no such rule is left (`--absent`) (GB-491). The founder's management API token is needed for that gate. standup prints the step as a SKIP for a founder's network-jump machine: its SPIRE agent there is designed, not built.

#### Changed: join-node runs an obs node's baseline plays once per run

`goatbuilder join-node --class obs` no longer runs the host baseline (and, where
the node declares disk encryption, the site cache client and the encryption plays)
a second time in phase 13 when phase 5 of the same run has already run them on the
node with the same values. Phase 13's baseline row runs the rest of its plays
(`tang-server.yml`) and names what it left out. A run that starts after phase 5
runs the whole row, as before.

#### Added: join-node builds a joining site's isitup, consistency console, relay-health and compliance proxy

When the end-state model marks `isitup`, `consistency-console`, `relay-health`
or `compliance-proxy` present on a joining site's core node, `goatbuilder
join-node` phase 13 now builds it, after the site's services and before its
admin surfaces, and no longer names it "not built yet (gate row I3)". Each
surface's OAuth2 client is written first at the goatnet's hub, under
`<surface>-<site_id>`, by the new `ops/ansible/site-oidc-client-at-hub.yml`;
the surface's play then runs on the node with its client at the hub
(`isitup_oidc_client_at_hub`, `consistency_console_oidc_client_at_hub`,
`relay_health_oidc_client_at_hub`) and writes none. The hub play writes only
an https redirect URI on the site's own names, and records the site, its zone
and the surface in the client's metadata. Phase 3 runs the hub play's checks for
each surface, check only, and requires each credential the plays read (GB-513);
the run is refused before any phase (GB-513) when the goatnet names no hub
that a group of the inventory is. Every site group names the same hub;
join-node refuses an inventory that disagrees (GB-513). Without the switches, the plays, `standup` and
`site-services.yml` run as before.

#### New: join-node phase 0 checks the goatnet is ready to take the node before anything changes

`join-node` now runs phase 0 before phase 1. It changes nothing on any host, takes seconds, and reads what a run would otherwise stop on partway through phase 13: every secret the Spock and front-door plays look up, each existing peer site's replicator password included (GB-501); a core pair's streaming application names (GB-502); the router leaf's declared mesh addresses (GB-503); free replication slots and origin states on every existing Spock site (GB-504); dead replication state there, lost slots and subscriptions from retired sites (GB-505); whether each of those sites can be read at all (GB-506); free disk on this machine (GB-507); router endpoints declared on every site the new router dials (GB-508); and a joining site that takes fabric-health's identity from SPIRE (GB-509). Each problem is one line with its code and the exact fix. Phases 1 to 15 keep their numbers; `--from 1` skips phase 0.

#### Added: join-node runs a joining site's key service (grant-keyd) in standby

A joining site's core node now gets its own key service in phase 13, after its data router and its own SPIRE server: `grant-keyd-deploy.yml`, when its pinned image knows standby. The site declares the standby: add `grant_keyd_standby: true` to its own group_vars before joining; join-node refuses the plan without it (GB-487), and refuses it set in `group_vars/all`. In standby the daemon has its SVID, its connection to the site's router, and its health and metrics, and publishes nothing, while the founder's key service answers for the goatnet's release-sets (ADR 1164). grant-keyd has one writer of `keys/**` per goatnet (ADR 1287), so the site's router grants a standby no `keys/**` write. It needs no portal. The daemon exports `grant_keyd_standby` (1 in standby, 0 for the writer). The grant-keyd role stops a deploy whose standby disagrees with `goatnet_founder` (GB-492): a joining site's key service runs in standby, the founder's does not. Its config carries `"standby": true` only in standby. A standby taking over as the goatnet's writer is designed, not built. Standby needs a grant-keyd image built with it (config `standby`), which an older image refuses, so join-node deploys it only when the site pins an image that `ops/goatbuilder/image-features.yaml` lists; otherwise it prints "grant-keyd standby: skipped, needs grant_keyd_image >= <the minimum>; pin it to add the standby" and the join continues. A malformed `image-features.yaml` is refused (GB-486). The grant-keyd role, run by any playbook or script, refuses a standby whose pinned image that file does not list, before it changes anything, and fails the deploy when the standby is not running steadily, naming the image (GB-494).

#### Added: join-node builds a joining site's LAN DNS, docs and log shipper

When the end-state model marks `lan-coredns`, `goat-docs` or `goat-logship`
present on a joining site's core node, `goatbuilder join-node` phase 13 now runs
its play there, after the site's own MinIO and audit subscriber, and no longer
names it "not built yet (gate row I3)". Each credential those plays read is
required in phase 3, before the node changes (GB-512): the release token when the
site declares a private docs release, the log shipper's S3 ingest pair when its
sink is `s3`. The LAN DNS play is now `ops/ansible/lan-coredns-deploy.yml`;
`site-services.yml` imports it where its play used to be, so a founder's
`standup` runs the same steps as before.

#### Fixed: the management stack's deploy tries an image pull again when the registry does not answer

The management stack's `docker compose pull` (`mgmt-host.yml`) now tries again, up to four more times 15 s apart, when the network or the registry does not answer: a timeout, a reset or refused connection, a name that does not resolve, rate limiting, a 5xx. Any other error, such as an unknown manifest or a refused login, stops at the first try, and the last error still names the image. `mgmt_host_pull_retries` and `mgmt_host_pull_delay` change the count and the wait. (#1927)

#### Added: phase 5 confirms a partner's announced next CA with its own fingerprint

When a partner on package v2 announces the CA that will issue its leaves next
(ADR 1242), phase 5 of `goatbuilder federate <partner>` reads both CA
fingerprints aloud and confirms each: `--partner-ca-fingerprint` is given once
for each, in any order, and each certificate must be in their CA file. A
fingerprint missing, extra or not in their package is refused (GB-191), naming
it. The confirmation records the set, and the checks before each later phase
hold it. A v1 partner, or a v2 partner announcing nothing, is confirmed with its
one fingerprint as before.

#### Added: phase 5 places a partner's changed CA set when it is confirmed, keeping the old file

When a partner announces a next CA, or retires its old one (ADR 1242), their CA
file on disk holds another set than their package names. Phase 5's directory
step still never replaces that file: it holds the new set beside it as
`theirs-ca.pem.replacement`. Phase 5 places it only when this run's values
(`--partner-ca-fingerprint` once for each CA, given in this run; a `yes`
at a terminal alone does not place it)
confirm the package's set: the replacement is recorded first in the peering's
CA rotation record (`FED_CA_ROTATION_RECORD`, derived beside the CA state), and
the old file is kept as `theirs-ca.pem.replaced-<UTC time>` (0600). Without
those values, with values that differ, or for a CA this peering distrusted,
nothing moves (GB-319).

#### Added: --progress json carries the run's graph as one graph event

Under `--progress json`, `goatbuilder standup` and `goatbuilder join-node` now
emit one `graph` event after `run-start` and before the first step. It carries
`mode`, `nodes` (each with `id`, `phase`, `label`, `leg` and `serial`) and
`edges` (pairs of node ids, in the order the run keeps). A stand-up's node ids
are those of `ops/goatbuilder/standup-dag.yaml`. In maximum speed, phase 12's
waves and the legs show as the run starts and joins them; a sequential run is
one chain. `join-node` has one node per phase (`phase-<n>`), chained in both
modes. The drawing for a person is unchanged.

#### Added: doctor, status and preflight show the commands they run at -vv and their output at -v

A verb that runs checks rather than steps (`doctor`, `status`, `preflight`)
now writes each command it runs to its `output.log` as
`[probe] $ <command>`, with the command's captured output as `[probe] <line>`.
With `-v` the captured output also prints on stderr, indented; with `-vv` the
command prints first, as `  $ <command>`. With `-o json` or `-o yaml` they go
to the log alone, so stdout and stderr together stay one document. The default
level prints what it printed before. Every line is redacted, and the verb's own result is
unchanged.

#### Changed: on an internet site the relay's renewal proof runs beside phases 8 to 12

`goatbuilder standup` and `ops/scripts/goat-standup.sh` no longer wait in phase 7
for the relay's `certbot renew --dry-run`, a full ACME round trip. When the run
reaches phase 13, the relay tier is run with `relay_renewal_proof_later=true` and
the same proof runs as `ops/ansible/relay-renewal-proof.yml` in the background,
from the end of the relay tier; it is joined before phase 13, and a failed proof
stops the run there with GB-500, before acceptance. A run that ends before phase
13 proves renewal inside the relay tier, as before, and a resume from phase 8 to 12
runs the proof again. A run that stops before the join (a failed phase, the
person's step, Ctrl-C) stops the proof with it. `--mode sequential` joins the
proof where it starts.

#### Changed: the mc client, tailscale's key, chrony_exporter and rathole are checked against declared digests

The MinIO backup tier installs the mc client from its last release on GitHub (`RELEASE.2025-08-13T08-35-41Z`). It takes the build for the host's architecture and checks the release's published sha256. dl.min.io no longer serves mc, and the old task fetched the arm64 build on every host. A host whose mc has other bytes gets the pinned one. tailscale's archive key, chrony_exporter's tarball and rathole's archive are each checked against a sha256 declared for the pinned version, per architecture. A version moved without its digests now fails the download. tailscale's apt source line is written by the role rather than downloaded. (#1971)

#### Fixed: goatlite.yaml may declare lite.time_sources and lite.nts_sources

The schema `goatbuilder` checks `goatlite.yaml` against now declares
`lite.time_sources` and `lite.nts_sources`, the keys the renderer reads for the
box's time sources. A `goatlite.yaml` that declares a LAN time server no longer
stops `standup` with GB-025 before phase 1 (#2026).

#### Added: a skipped or stopped step says so, with why

A step the plan holds that does not run now prints its heading and
`skipped: <why>`: `deploy`'s verify step for a group it skips, and a
`federate` phase unchanged since it passed. A step that ends the run on purpose,
the operator step of `standup` and `federate`, prints its heading and
`stopped: <why>`. Under `--progress json` each ends with a `step-finish` whose
`result` is `skipped` or `stopped`, with the reason in `why` and no `exit`; a
`stopped` step is not the step that failed the run.

#### Changed: a run names a partner package that waits unconfirmed

When a package of the partner's waits at `<work>/theirs.incoming.json` and
no one has confirmed it, a run of `goatbuilder federate <partner>` that
carries on from the confirmed package (resumed past phase 5, or started after
it) still places nothing, and now says so once: a warning row names the
waiting package's digest and the flag that confirms it,
`--accept-partner-package <digest>`. A run that reaches phase 14 with the
package still waiting says it again at the end: in phase 14's summary and as
the run's last row.

### For someone contributing

#### Added: goat-zenoh-edge installs the peering certificates beside keys the edge made

The `goat-zenoh-edge` role takes `goat_zenoh_edge_keys_on_edge` (default
`false`). With it on, the role installs the two peering certificates beside the
keys the edge made in its own phase 2, after checking each key on the edge, and
reads or copies no key on the driver. An installed file whose bytes differ from
the one checked is refused with GB-267. Nothing in goatbuilder turns the variable
on yet; a two-driver run that reaches phase 12 is still refused (GB-267) (#2002).

### To be removed

Nothing.

## 0.11.0 — 2026-12-03

### For someone deploying

#### Fixed: doctor refuses a checkout whose machine-type files standup refuses (GB-374)

`goatbuilder doctor` has a `targets` row that reads `ops/goatbuilder/targets/` and
its platform families with the function `standup` and `join-node` read them with.
A checkout newer than goatbuilder can name a check this goatbuilder does not know;
`doctor` then fails the row with the standup's own message and `GB-374`, where it
passed and the standup refused. The fix names building goatbuilder from the
checkout (#1891).

#### Added: doctor --target first-bite --live reads each first-bite machine

`goatbuilder doctor --target first-bite --site <site> --live` now reads each
machine of the type and says whether first-bite is installed and capturing as the
machine declares: its release is in place, `/etc/first-bite/first-bite.env`
captures on the declared `first_bite_interface`, that interface is on the machine,
the settings decode with the installed dictionary when `first_bite_dictionary` is
set, and the `first-bite` service is active and running. It changes nothing on the
machine. A fact it cannot read is reported as UNKNOWN, never as a pass. Without
`--live` the row says what `--live` would read.

#### Added: doctor --target vendor-gateway --live reads each vendor gateway

`goatbuilder doctor --target vendor-gateway --site <site> --live` now reads each
machine of the type and says, for each bridge its `vendor_bridges` names, whether
the bridge is installed and running as the play made it: the version current
under `/opt/vendor-bridges/<bridge>` is the version of its release in place,
`/etc/vendor-bridges/<bridge>.yml`, `fabric.json5` and `<bridge>.env` are root's
with group `vendor-bridges` and mode 640, and `vendor-bridges-<bridge>.service` is
enabled, active and running as the user `vendor-bridges`. A machine whose `vendor_bridges`
names no bridge fails (GB-469). It changes nothing on the machine. A fact it cannot
read is reported as UNKNOWN, never as a pass. Without `--live` the row says what
`--live` would read.

#### Fixed: federate allocate no longer takes a CA-key opt-in file as a running peering

A hand-written file in a partner's edge group that sets only settings for the peering to come, `goat_zenoh_edge_install_certs` and now `goat_federation_ca_key_from_age`, no longer makes `goatbuilder federate allocate` treat the peering as already running and refuse it (GB-230). The CA-key opt-in can be declared before the first allocate. A file with any other key still marks the peering as running. (#1919)

#### Fixed: goatbuilder -o json federate prints one JSON document from every phase

When `goatbuilder -o json federate` ran a federation verb in process (phase 4's
lint, phase 6's compose, and the other verbs phases 7 and 9 run), the verb's
report was printed on stdout before the run's JSON document, so the output did
not parse. The verb's report now goes to stderr, as phase 3's halves' already
did, and stdout holds the run's report alone. A driver reading a two-driver
peering's hand-off from `-o json` reads it at every phase.

#### Added: a two-driver peering's phase 11 runs the transport on the edge driver

A peering declared `drivers: two` used to refuse every run that reached
phase 11, including `goatbuilder federate deploy` (GB-267). Now the
controller stops at phase 11 with a hand-off that carries, by sha256, every
file the transport play reads from its working folder: what phase 9 rendered
for the edge group, the agreement and the partner's package. The edge driver
runs the hand-off's command, `goatbuilder federate <peering> --side edge
--from 11 --to 11 --expect-commit <commit> --expect <file>=<sha256> ...`,
which runs `peering-wg.yml` on the edge alone and writes what the interface
holds. On the controller, `goatbuilder federate import <peering> 11 <file>
--sha256 <code>` checks the interface holds exactly one peer, the key the
partner's package offers, on the link addresses phase 9 rendered, and that
the result was made at this checkout's commit from exactly what this
hand-off carries; then it records phase 11 passed. Under a deploy's approved
plan, the import first refuses (GB-188) anything the plan was made from that
changed while the run waited. The edge driver refuses a file in the rendered
folder that the hand-off did not carry. A deploy now admits the edge at
phase 10 and stops at phase 11's hand-off. A missing file to carry is
refused with a new code, GB-344. Phase 11 over ipsec-fips, phases 12 to 14,
and rotating a two-driver peering's keys are still refused as not built
(GB-267).

#### Added: a two-driver peering's phase 13 runs the SPIRE forwards on the edge driver

A peering declared `drivers: two` used to refuse every run that reached
phase 13 (GB-267). Now the controller stops at phase 13 with a hand-off
that carries, by sha256, what phase 9 rendered for the edge group, and no
SPIRE bundle file. The edge driver runs the hand-off's command, which runs
`peering-spire.yml` with `peering_spire_half=edge`: the bundle forwards on
the edge alone, writing, for each edge host, where it listens for our
SPIRE server, where each forward sends and whether each forward socket is
active; an edge host the play could not reach is named and no result is
written. It needs every carried file named
with `--expect`, reads them under its own `<work>` only, and refuses a
file in the rendered folder that was not carried (GB-278). On the
controller, `goatbuilder federate import <peering> 13 <file> --sha256
<code>` refuses a result for another peering, a forward that is not
active, a listen address that is not an IPv4 address, a result made at
another commit or from other carried files than the stop's, an import
while the checkout is no longer at the stop's commit, or a result whose
partner, inbound forward, forward targets (our SPIRE server's address,
the remote link address), outbound port, declared listen address or SPIRE
setting differs from what this controller's own Ansible reads for the edge
(GB-277, naming the key). At the stop, the controller runs the same play
with `peering_spire_half=values` and `ansible_connection=local`, which
gathers no facts, reaches no host and changes nothing, and records each
edge host's values as Ansible resolves them; a play that fails gives no
hand-off, as does a checkout that moved while it ran. Edge hosts that
read different values on either driver, an edge result naming other edge
hosts than the controller's answer, a missing value or a port that is not
a decimal number are refused at the import (GB-277, naming the host and
the key).
`goatbuilder federate <peering> --from 13` runs `peering_spire_half=core`,
the tasks on our SPIRE server host alone, told where the edge listens. It uses an imported result
only for the stop it was imported for: each new stop needs a new edge run
and import, and after the rendered files or the commit changed, once
phase 13 passed or failed, or when the imported file is gone or changed,
it makes a new hand-off and runs no play. With one driver,
`peering_spire_half` defaults to `both` and phase 13 runs as before.

#### Added: a two-driver peering's phase 14 decides the edge's checks from the edge driver's lines

A peering declared `drivers: two` used to refuse every run that reached
phase 14 (GB-267). Now `goatbuilder federate <peering> --from 14` on the
controller runs its half first: acceptance fires every probe, reads no edge
log, and leaves the checks that read our edge's ACL trace pending, writing
the ids it fired to `<work>/acceptance/ids.json`. The run then stops with a
hand-off that carries that file by sha256. The edge driver runs the
hand-off's command, `goatbuilder federate <peering> --side edge --from 14
--to 14 --expect-commit <commit> --expect acceptance/ids.json=<sha256>`,
which runs `ops/federation/standup/edge-trace.sh`: it reads our edge
router's log on the edge host and writes only the lines that carry one of
those ids, inside the window the probes fired in. On the controller,
`goatbuilder federate import <peering> 14 <file> --sha256 <code>` refuses a
file for other ids, another window or with a line the filter would not keep
(GB-277), and `goatbuilder federate <peering> --from 14` decides the pending
checks from it, firing nothing again. A half that wrote no ids file gives
no hand-off (GB-344). The edge driver needs `FED_SSH_KNOWN_HOSTS`, a
known_hosts file holding the edge host's key, to read the log over ssh. Phase 12 of a two-driver peering is still
refused as not built (GB-267).

#### Fixed: phase 3's edge half runs on an edge driver that holds no declaration

`goatbuilder federate <partner> --side edge --from 3 --to 3` and
`goatbuilder federate init --over-ssh <partner> --side edge` measure the edge half
for the federation interface the edge group declares in the checkout:
`peering_wg_interface` in its group_vars, else the goat-peering-wg role's default.
They no longer read `federation.toml`, which an edge driver does not hold, so the
edge half no longer stops with GB-144 there. The controller's core half still
checks the interface against the declaration's `[transport] interface` when it
joins the half (GB-114).

#### Fixed: federate plan no longer reads ready on an age-encrypted CA key that phase 8 will not open

`goatbuilder federate plan` and phase 1 now choose our CA signing key by phase 8's own rule: a key file wins, and the deployment's age-encrypted key (`ca.key.age`) counts only with the opt-in, `goat_federation_ca_key_from_age: true` in the edge group's vars or `FED_CA_KEY_FROM_AGE=1`. Without the opt-in, the `signing-ca` check is BLOCKED (GB-130) and names the opt-in, instead of passing and leaving phase 8 to refuse after phases 1 to 7 have run. (#1918)

#### Changed: join-node adds a first-bite machine to FIRST-BITE

`join-node --class first-bite` was refused at phase 10 (GB-430). Its type file
now declares its own node class (ADR 1284), so phase 10 mints the machine's key
with `FIRST-BITE` alone. The class is not delegable, and only the first-bite
type may declare it. The run is refused before the machine changes (GB-431)
unless the site's taxonomy has the class and a rule of its rule intents lets
PLATFORM-ADMIN reach it on SSH. The public `zagros` taxonomy lists the class
with no rules, so a site supplies the rules in its own intents.

#### Changed: join-node joins a goat-processors machine only where INFRA reaches FUSION on SSH

A goat-processors machine sits in its site's FUSION group and is finished and
tended over the mesh by the site's management hosts (ADR 1275 2d). `join-node
--class goat-processors` now refuses, at the run's first phase and before the
machine changes (GB-431), a site whose rule intents carry no accepted rule
letting INFRA reach FUSION on tcp 22, beside the rule letting PLATFORM-ADMIN
reach it. Add a one-way rule from INFRA to FUSION with `port_set: shell` to the
site's rule intents and apply the declared ACL (standup phase 12). Phase 15
gains the acceptance row `goat-processors-reached-by-infra-on-ssh`, which reads
the machine's SSH banner at its mesh address from the site's first management
machine.

#### Added: join-node runs a joining site's portal, id console and onboard-runner once the goatnet opens a write class

When the goatnet opens a write class (`island_write_classes`), the end-state
model no longer names the portal, the id console and the onboard-runner as
gaps at a joining site, and phase 13 at the site's core node runs
`portal-deploy.yml`, `id-admin-console-deploy.yml` and
`onboard-runner-deploy.yml`, in that order, each limited to the node. Each
credential their plays read is required in phase 3 (GB-480). The run is
refused before any phase (GB-479) when the node declares no `goatnet_site` or
the goatnet no `goatnet_hub_site`. With no class open, nothing changes: the
three stay named gaps. The NetBird dashboard stays at the admin writer.

#### Fixed: join-node and standup encrypt a node's disk before the baseline installs Docker

`join-node` had no disk-encryption step. A node that declares `luks_installer_partitions` and `luks_encrypted_lvs` reached phase 13 with `/opt/docker-data` unmounted, and the baseline had installed Docker before the encrypted volume existed. Phase 5 now runs `site-cache-client.yml` (so apt reaches the site cache first, as the baseline's own role arranges) and then `mgmt-host-luks.yml`, limited to the node, before the baseline, so Docker's data-root is on the mounted encrypted LV. A node that declares no LUKS entry gets a SKIP line saying so. A node whose `platform_family` encrypts with LUKS in every model, and that declares no entry and no exclusion, is refused at the run's first phase, a resumed run included, before it changes (GB-481). `standup` phase 2, the observability host's baseline leg and `goat-standup.sh` now run the site cache, Tang and LUKS before the baseline too. Every one of these paths runs `mgmt-host-luks.yml` again after the baseline, whose reboot locks a passphrase or FIDO2 volume (a goatlite's docker-data volume among them) that only the LUKS play reopens. A LUKS list set to text that is neither a list nor a template is refused (GB-481). `luks-unlock` refuses, at its first step, to mount an encrypted LV over a directory that holds files, a symlink, or another device's mount.

#### Added: a joining site's SPIRE server and its founder's federate, and the spire role takes a sibling's bundle from its own server (GB-467)

The sites of one goatnet recognise each other's SPIRE trust domains by federation (ADR 1164 D2). After a joining site's own SPIRE server, `join-node` phase 13 checks that the host the joining site names runs the founder's server (`spire-server-check.yml`, read-only), deploys the founder's server again there so each server federates with the other, and checks that each holds the other's bundle. The plan is refused (GB-467) unless both sites' group_vars declare it with each other: `spire_federation_enabled: true`, `spire_federation_publish_bundle_endpoint: true`, `spire_federation_bundle_host_bind: "{{ mesh_ip_a }}"`, and a `spire_federates_with` entry for the other site with its `bootstrap_from` host; the message names each line.

The spire role takes a sibling's bundle from the sibling's own server, an inventory host whose `server.conf` names that trust domain, only while it holds none, and sets only the CA certificates whose URI SANs are exactly that trust domain. A site that publishes its bundle endpoint does so on its own mesh address, port 8444 by default (8443 is Traefik's on loopback); a site that does not publishes nothing and its spire-server is not recreated. The role now restarts spire-server when a deploy changes its `server.conf`, or when the file differs from the one it last loaded (it keeps that file's checksum beside it), so a newly declared sibling is loaded; a deploy that changes nothing restarts nothing. When either site's trust domain cannot be read, join-node refuses (GB-468) if the joining site declares federation (in its own group_vars or `group_vars/all`) or the founder declares it toward the joining site, and otherwise says in a SKIP line that the two servers are not federated. Phase 13 judges the joining node's federation settings again on the values Ansible resolves for it (host_vars, its inventory line, its groups and `group_vars/all`) before the site's SPIRE server is deployed, and the spire role refuses the same at a joining site whichever command runs it. The role reads `spire_federation_enabled` as Ansible's `bool` everywhere, `server.conf` included, so a value such as `enabled` no longer turns federation on. A `spire_federates_with` entry takes its bundle one way, `bundle_b64` or `bootstrap_from`; join-node (GB-467) and the role, as its first task, refuse an entry with both. The join deploys the founder's SPIRE server again: its spire-server is recreated once for the published bundle port and restarted once to load its new `server.conf`, and its agents keep serving their cached SVIDs meanwhile.

#### Fixed: join-node phase 3 reads secret references from GOAT_REFS_DIR

`join-node` phase 3 now reads and writes a joining site's secret references in
the directory `GOAT_REFS_DIR` names, when it is set, as `with-secrets` does.
Before, it read only the checkout's `.envrc.local.d`, so a run that resolved
under `with-secrets` was refused with GB-352 (#1816).

#### Added: a write class opens only once its gate G3 has passed (GB-475)

When `island_write_classes` lists a class that
`ops/ansible/files/island-write-class-g3.json` does not record as passed,
join-node refuses before any phase with GB-475, and the admin-write guard
refuses the admin surfaces, for `island_write_classes` and each surface's own
class list, in every play that includes it; the portal, id console and
onboard-runner roles refuse the same in every play that runs them, and
their env templates never render such a class. `ops/ci/island-g3-record.py` computes the record
per class from the write inventory and the partition harness; `--explain`
lists what holds each class back. The guard also refuses a surface's own class
list set apart from `island_write_classes`. No class passes today.

#### Added: join-node runs a joining site's read-only NetBird dashboard, its client written at the hub

At a joining site whose group_vars set `netbird_dashboard_read_only: true`,
phase 13 first writes the site's public OAuth2 client,
`netbird-dashboard-<site_id>`, at the hub's Hydra
(`dashboard-oidc-client-at-hub.yml`), then runs `dashboard-deploy.yml` on the
core node, read-only, with the client at the hub and the site's management
audience. No secret is read. Before any phase the run is refused with GB-476
when the goatnet names no hub that a group of the inventory is, the site is
the hub, the site declares no `auth_audience` in its own group_vars, or a
group_vars file of the site or of `all` cannot be read. In phase 3, before
the node changes, join-node also runs the hub play check only
(`dashboard_oidc_client_check_only=true`, no call to Hydra) and stops with
GB-476 when the hub refuses: the audience or `site_id` is another site's,
the hub has no single admin writer, or the hub does not answer. The
end-state model then names no gap for the dashboard at that site; without
the flag it stays a gap.

join-node now reads `goatnet_founder` as Ansible 2.20's `bool` filter does,
as site-bootstrap already reads it: `y`, `t` and a value padded with spaces
are false, so a site that sets one of them is a joining site.

#### Fixed: join-node --reseed copies its tables as the subscription's roles and resumes after a stop

The table copy of `join-node --reseed` runs as the roles of the subscription's connection strings. The reseed step now gives each a role, for the length of the copy, holding exactly what the copy needs, and the synced step drops it. Before it truncates anything, the step refuses a copied table the copy cannot run under, a trigger or row-level security, naming each (GB-485). A run that stops after its truncate resumes the copy, including what the founder changed while it was stopped; a table it recorded that is no longer there is named (GB-488). (#1898)

#### Fixed: join-node --reseed from the hub keeps the hub's platform admins

In a database with the platform-admin guard, the table copy of `join-node --reseed` from the hub now keeps the identities holding `PLATFORM-ADMIN` as the hub has them; from a founder that is not the hub the group is stripped and logged, as before. The synced step refuses while the rebuilt site holds a platform admin the hub does not, naming each (GB-349), and the reseed step refuses a founder subscription name too long for the guard to tell the copy apart (GB-489). (#1899)

#### Changed: join-node --reseed's first step deletes and names copy markers a stopped run left

In a database with the platform-admin guard, the first step of `join-node --reseed` (`lost`) now deletes each copy marker (`goat_reseed_copy`) a stopped run left and prints a line naming it, its role and when it was written. The one marker it keeps is that of the subscription from the founder the rebuild copies through, in a database it rebuilds, while that copy is under way; it prints a line saying so, and the rebuild's synced step deletes it. The reseed step's own sweep keeps the same marker and deletes every other. (#1905)

#### Added: join-node runs a joining site's own SPIRE server and agent, before its data router (GB-465, GB-466, GB-482 to GB-484)

Every site runs its own SPIRE server under its own trust domain (ADR 1164), so a site cut off from the others still issues its workloads' identities. At a joining site's core node, phase 13 now runs `spire-deploy.yml`, limited to the node, after the site's service leaves and before its data router, with the site's own Postgres password and its own SPIRE datastore password, `<SITE>_SPIRE_DB_PASS`, which phase 3 mints. A gate before it refuses that password unset or unresolved (GB-466). The plan is refused (GB-465) unless the site's group_vars wire the server's CA into the site's own router, as goatlite does for a founder: the CA (`/opt/spire/data/server/spire-ca.pem`) among `goat_zenoh_extra_ca_paths`, and the site's own router trust file and container as `spire_trust_sync_router_trust_file` and `spire_trust_sync_restart_containers`. The message gives each line to add. The plan is also refused when the site's group_vars federate its SPIRE server with a trust domain other than its founder's, or name federated edges (GB-482); when another host of the site's group has `router_role` A, or the node's own `router_role` is not A, so a second core node would start a second CA (GB-483); and when `spire_server_host_port` is the NetBird management container's port (GB-484). The end-state model no longer names `spire` and `spire-agent` as a gap at a joining site. A site joined before this change runs no SPIRE, so `goatbuilder diff` and `status` report its `spire` and `spire-agent` as unknown until it gets them: run `goatbuilder join-node` for its core node again with `--from 13`.

#### Added: join-node runs Grafana at a single-host joining site, its OAuth2 client written at the hub

At a joining site with no obs host of its own, once the goatnet names its hub
(`goatnet_hub_site`) and a site group of the inventory is that hub, phase 13
first writes the site's Grafana OAuth2 client, `grafana-<site_id>`, at the
hub's Hydra (`grafana-oidc-client-at-hub.yml`, at the hub group's admin
writer), then runs `obs.yml` on the core
node with Grafana on and no client write at the site's Hydra. Grafana's admin
password (16 characters or more) and client secret (32 or more) are required
in phase 3 (GB-472). A node joined at the hub's own site keeps the client
id `grafana`. With no hub a
group is, Grafana stays off and is named as not built, as before. `obs.yml`
takes the client id from `obs_grafana_oidc_client_id` (default `grafana`). A rerun of
the Grafana client role rewrites the client only on a real change and says
`secret re-minted` when its secret is new. It checks the secret by signing in
as the client at Hydra's token endpoint, and keeps no copy or hash of it.

#### Fixed: join-node phase 3 explains a missing GOAT_SECRET_VAULT

When `join-node` phase 3 stops because `newsite-secrets.sh` has no 1Password
vault to write a joining site's own values to, the failed phase now names
`X-SECRETS-006` and its fix: set `GOAT_SECRET_VAULT` to the vault the
goatnet's `op://` references use, then resume with `--from 3`. Before, it said
there was no known error in the output (#1813).

#### Fixed: two machines of one router_role each check their own LUKS passphrase

`mgmt-host-luks.yml` checked one variable built from the site and the machine's `router_role`, so two observability machines of one site, both `router_role: C`, were refused on one shared name while their LUKS entries named per-machine variables. It now checks the passphrase each entry carries: every installer partition, and every data volume that sets `passphrase:`, must resolve to a non-empty value, and a refusal names the machine and each empty entry without printing any value. `join-node --class obs` at a joining site no longer asks for `luks_passphrase_envvar` or a `router_role` (GB-454). An entry that uses `luks_passphrase_envvar` still gets `<SITE>_<ROLE>_LUKS_PASS` when the machine does not declare the name.

#### Fixed: Docker is running at the end of the LUKS run that follows the baseline's reboot

The baseline's reboot leaves a passphrase-unlocked volume locked, so Docker and containerd, which require its mount, fail at boot. The LUKS run that follows the baseline (standup phase 2, the observability host's baseline leg, join-node phase 5) reopened and mounted the volume but started neither. `luks-unlock` now starts each service named in a volume's `systemd_requires` once the volume is mounted, if it is installed and not active. A FIDO2-only volume is not opened by the play: open it with its key before that run.

#### Added: join-node puts tcpdump, ethtool and the watchdog device on a network tap before goatrope

goatrope installs no package and refuses without `tcpdump` and `ethtool`, and its
`check` fails without a hardware watchdog device. `join-node --class network-tap`
phase 13 now runs `ops/ansible/network-tap-machine.yml` before goatrope's own play:
it installs both packages, loads the watchdog module a machine declares in its
host_vars as `tap_watchdog_module` (now and at every boot; on Ubuntu, with the
extra modules of every later kernel), and, where goatrope is pinned for the tap,
fails unless the machine has `/dev/watchdog0`, saying what to declare. A machine
whose firmware gives it the device declares nothing, and a tap with no goatrope
pin is not held to the device.

#### Fixed: a checkout at goatbuilder's own release tag passes doctor and runs

A checkout of goatcore exactly at the release tag of the goatbuilder that runs
it (`goatbuilder/v<its version>`, a shallow clone of the tag or a full clone
checked out at it) is the release that goatbuilder is. `goatbuilder doctor`
refused it as a detached HEAD, and a real run's fresh-source check refused it
as behind origin/main (GB-064), or, from a shallow clone, as having no main to
judge against (GB-065). Now doctor's checkout row passes on that tag, and the
fresh-source check of `deploy`, `rollback`, `standup` and `join-node` judges the
checkout against the tag on the trunk remote in place of main. With `--offline`,
the local tag must be an annotated tag, on the cached main when one exists, at a
commit whose goatbuilder version is the tag's; an annotated tag of that name made
locally on a main commit at that version is trusted offline, while online the
remote's tag decides. An assembled tree, and a checkout whose fresh-source check
predates this release (including one at an earlier release tag), are run exactly
as before. Any other detached HEAD or tag is refused as before, and the GB-064 and
GB-065 refusals name both checkouts a run may go from: exactly at the release
tag of this goatbuilder, or current with main.

`goatbuilder join-node` now runs the fresh-source check once before its first
play and pins the trunk it judged on every play, as `standup` does, so a merge
that lands while a node joins no longer stops it partway, and a dry run names
the check.

#### Changed: store roles' postgres queries resolve names only from pg_catalog, the first part of the fix for GHSA-gcm3-xj25-hjmq

Every `psql` the playbooks and roles run as `postgres` in a database a service
login owns now starts with `search_path=pg_catalog,pg_temp` and names its tables
with their schema, so the names it uses resolve only from `pg_catalog`. This
release includes the first part of the fix for advisory GHSA-gcm3-xj25-hjmq.
`ops/ci/check-postgres-psql-search-path.py` refuses a new `psql` run as
`postgres` without the option (#1932).

#### Changed: join-node adds a vendor gateway to VENDOR-GATEWAY

`join-node --class vendor-gateway` was refused at phase 10 (GB-430). Its type
file now declares its own node class (ADR 1275 2f), so phase 10 mints the
machine's key with `VENDOR-GATEWAY` alone. The class is not delegable, only the
vendor-gateway type may declare it, and an overlay's type never does. The run is
refused before the machine changes (GB-431) unless the site's taxonomy has the
class and a rule of its rule intents lets PLATFORM-ADMIN reach it on SSH. The
public `zagros` taxonomy lists the class with no rules, so a site supplies the
rules in its own intents.

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.10.0 — 2026-12-02

### For someone deploying

#### Changed: a release's attestation read sends a GitHub token when the environment holds one

Phase 3 of `join-node` reads a release component's attestations from GitHub's
attestations API. With `GITHUB_TOKEN` (as a CI job has) or `GH_TOKEN` set, the
read now sends it, to `https://api.github.com` alone, so it is not held to the
rate limit that unauthenticated reads from one address share. Public
attestations still need no token.

#### Added: goatbuilder bundle copies a site's pinned images into one OCI layout, with a manifest

`goatbuilder bundle <env> --site <site> [--arch amd64] [--out DIR] [--dry-run]` copies every image the site's pins name (the stand-up's pre-pull list; on a goatlite, the lite preset's) into one OCI image layout, each by its pinned digest, with crane, and writes `manifest.json`: every image with its digest, the checkout commit, the digest of the pin table and crane's version. A copy whose digest differs from the pin is refused, and without crane nothing is written (GB-455). The package mirror and the binaries are not in the bundle yet, and the manifest says so.

#### Added: a joining site's core node runs its own node_exporter, on its mesh address only

`join-node --class core` at a joining site now runs `node-exporter-deploy.yml`
for the node in phase 13, with `-e node_exporter_listen_on_mesh=true`: the
exporter listens on the node's mesh address (`mesh_ip_a`) and on no other
interface, and the play refuses a host whose mesh address is not filled in yet.
An observability machine of the site scrapes it over the mesh. Before, nothing
deployed an exporter on a joined core, so a scrape target naming it read as down.

#### Fixed: doctor --target asks a joining site only for the plays it runs

`goatbuilder doctor --target obs --site <site>` refused a joining site because `utility-host-bootstrap.yml` was not in the tree. That play belongs to the obs utility leg, which runs only at the founder: `join-node` skips it at a joining site. doctor now checks only the plays of the steps that apply to the site, as join-node picks them. At a joining site, the plays row says so.

#### Added: a two-driver peering's edge makes its own leaf keys, and phase 8 signs their requests

For a peering declared `drivers: two`, phase 2's edge half now also makes the
edge's two peering leaf keys on the edge host. They are made under umask 077,
in goat-zenoh-edge's certificate directory, and are 0600 as made. Only their
certificate requests go back in the edge result. The edge driver's command
carries `--as <us>` so the requests are named as phase 8 derives them.

Phase 8 on the controller signs the two requests with our CA, and no edge key
is ever on the controller. It refuses (GB-313) a request with another name,
an extension, a key that is not P-256, a signature weaker than SHA-256, or a
key used before. It keeps a record of every edge key it signs beside the CA's
state, outside the working folder. A peering's `edge_key_record:` can move
the record, but only to an absolute path outside the working folder (GB-340).
Once phase 8 has signed, it leaves a marker beside the CA's state, and a
later phase 8 that finds the record missing is refused (GB-340), even from a
fresh working folder, so a lost record is never silently started again.

The edge refuses to make keys while `goat_zenoh_edge_install_certs` is off.
Rotating a two-driver peering's leaves is refused as not built (GB-267). A
peering with one driver is unchanged. (#1629)

#### Changed: join-node enrols a federation-boundary machine with no group and waits for its PEERING-EDGE placement

`join-node --class federation-boundary` was refused at phases 1 and 10 (GB-430),
at a joining site and at the founder's own site. Its type file now declares
`PEERING-EDGE`, the federation edge router's class (ADR 1219), which the site's
membership declaration places and no setup key carries. Phase 10 enrols the
machine with a key that carries no group, then waits until the declaration has
put it in `PEERING-EDGE` alone, and stops with GB-456 if it has not. Before any
key, the site's taxonomy must have the class and a rule of its rule intents must
let PLATFORM-ADMIN reach it on SSH (GB-431). The public `zagros` taxonomy lists
the class with no rules.

#### Added: phase 14's probe identities, issued from your own CA for each run

`ops/federation/standup/probe-identities.sh` is the launcher to give as
`FED_PROBE_LAUNCHER_OURS`. It gives each of your probes its identity and
hands it to `probe-launcher.sh`. The agreed probe holds a copy of your
outward leaf. The forged-name probe and the impersonation probe each hold a
leaf issued from your own peering CA for that run, by
`mint-peering-leaves.sh --probe <run id>`. A leaf bearing the partner's
core's name (`FED_PROBE_PARTNER_CORE_CN`, never defaulted) is issued only
with `--impersonate-for-run` naming the same run, and never when that name is
one your own side uses: your core's name (`FED_CORE_CN`, required) and SAN
names, your outward, inward and republisher names, every subject your core's
ACL admits by name, every peering's inward name, the names in
`FED_PROBE_OUR_NAMES` and in your core group_vars (`FED_PROBE_GROUP_VARS`),
and every name on any certificate in `FED_PROBE_PKI`. Run ids, party ids and
names are checked as whole strings.
Each probe leaf is a
client certificate only, marked `urn:goat:acceptance-probe:<run id>`, valid
for `FED_PROBE_TTL` plus 15 minutes, and recorded in your CA's
issued-certificates record (`FED_PROBE_ISSUED_RECORD`: point it at the record
your CA's other issuances go to, or a file kept with it). It never goes into a
trust file. On the machine running phase 14, the identity sits in a private
folder on memory-backed storage only while the start copies it to the edge
host. The folder is deleted on any exit, and the deletion is checked and
recorded in the run's probe manifest as `key_deleted_driver`. A copy that
was not deleted fails `cleanup/probes`. Before, you issued these identities
yourself. (#1631)

#### Changed: join-node adds a goat-processors machine to its account's FUSION group

`join-node --class goat-processors` was refused at phase 10 (GB-430). Its type
file now declares `mesh_groups: [FUSION]` (ADR 1275 2d), so phase 10 mints the
machine's key with the account's FUSION group and no other. The run is refused
before the machine changes (GB-431) unless the site's taxonomy has FUSION and a
rule of its rule intents lets PLATFORM-ADMIN reach FUSION on SSH, which is how
join-node finishes the machine in phases 11 to 14. Only the goat-processors type
may declare FUSION.

#### Added: join-node takes --mode and --graph, and draws its graph before the first step

`goatbuilder join-node` takes `--mode sequential|max-speed` and `--graph main|detailed` as `standup` does, and draws the run's graph before its first step (`--dry-run` draws every step). Its graph, `ops/goatbuilder/join-node-dag.yaml`, is a chain of its 15 phases until each edge is proved removable, so both modes run today's order, and the drawing says so.

#### Changed: join-node --class obs at a joining site names every missing site fact before any phase (GB-454)

An observability machine sits in its own inventory group, which is not under the site's group, so it takes none of the facts the site's core group carries. At a joining site, `join-node --class obs` now checks that the machine resolves each site fact its plays read — `netbird_version`, `mesh_enrollment_url`, `site_enrollment_dns`, `join_founder_site`, `site_id` and `site_dns_zone`, and `luks_passphrase_envvar` unless the machine's line carries a `router_role` — and refuses before any phase with GB-454, naming every one that is missing. Before, the run went as far as phase 9's enrolment preflight and stopped there because no NetBird client had been installed.

#### Fixed: join-node --class obs on a goatlite's goatnet no longer says the taxonomy has no INFRA group

`join-node` reads the site's NetBird taxonomy and ACL matrix as Ansible does: a key that appears twice keeps its last value. A goatlite named after a goatnet the checkout already lists (zagros, as in the tutorials) appends its own block after the checkout's, and `join-node` refused that whole file, so an obs machine was refused with GB-431 ("the taxonomy of zagros has no INFRA group"). A taxonomy or matrix that is not valid YAML now refuses the run with the parser's message, instead of reading as a missing group.

#### Changed: join-node refuses a joining site whose SPIRE trust domain would be the founder's (GB-464)

Every site runs its own SPIRE trust domain (ADR 1164). Before any phase, `join-node` at a joining site's core node now resolves the trust domain the spire role would use there (`spire_trust_domain` from the site's group_vars, else from `group_vars/all`, else `<site_id>.<site_dns_zone>`) and refuses with GB-464 when it equals the founder's: a name set once for the whole goatnet, or the founder's name copied into the joining site's group. A name each site derives, or pins in its own group_vars, passes. The id console's mTLS allow-list, the onboarding runner's expected console id and the two spiffe-helper configs now fall back to the same `<site_id>.<site_dns_zone>` when no `spire_trust_domain` is set, not to a fixed name or an empty one.

#### Added: join-node --and joins several machines of a site in one run

`goatbuilder join-node <env> --site <site> --class <class> --node <node> --address <address> --and <node>=<address> ...` joins several machines of one site and class in one run. `--mode sequential` joins them one after another; `--mode max-speed` joins them side by side, each machine a leg with its own log under the state directory, and runs phase 10 (the site's mesh account and the checkout's mesh inventory) and a core machine's phase 13 (the founder's replication set) for one machine at a time. A machine that fails stops there; the others go on, and the run names each failed machine, its phase and its log.

#### Added: join-node deploys a joining site's own MinIO and audit subscriber when the site declares them

At a joining site's core node, phase 13 now runs `minio-bootstrap.yml` when
the site's end-state model marks MinIO present (`minio_enabled`), and then
`audit-subscriber-deploy.yml` when it marks the audit subscriber present (its
pin, not declared absent), each limited to the node, after the health
publishers. Each credential the two plays read is required in phase 3, before
the node changes, and a missing one stops the run with GB-462, naming the
variable. One it cannot deploy (its play is not in the checkout, or the site's
leaf manifest carries no leaf for the subscriber) is refused at plan time
with GB-463. A site that declares neither is unchanged. (#725)

#### Changed: the output never carries a credential value, at any level or in any log

Every line the tools under goatbuilder print is redacted before it reaches the
terminal, the run's `output.log` or a per-command log: the tokens the run
minted or loaded, NetBird setup keys and access tokens, GitHub tokens and
private keys each read `[credential withheld]`. Phase 6's single-use setup key
is kept in no log and never shown unless you ask: `goatbuilder standup
--show-setup-key` shows it once, at the end of the run, on a terminal only (and
is refused off one, GB-434). Without the flag, make a key in the NetBird
dashboard under Setup Keys.

#### Added: the MinIO console is an opt-in component

`goatbuilder deploy minio-console` runs `minio-console-deploy.yml` on a goatnet
that lists `minio-console` under `opt_in:`: it provisions the console's sign-in
client, then applies the minio role with it, at the MinIO image the pins hold.
The play leaves two kinds of host as they are, each with one line: a host at a
joining site, since the sign-in client is an identity write the founding site
makes, and a host that declares `minio_enabled: false`. MinIO holds data, so the
component is `restore-required`: an image re-pin restores no object.

#### Changed: every verb shares four output levels, and -v now shows the tools' output

A run now prints, by default, the path of its log, then one line when each phase
starts and one when it ends, with its time. The full output of Ansible and the
scripts no longer streams to the terminal unless you ask for it:

- `-q` shows only failures, and the table keeps only the verdict and the problems.
- `-v` adds the full output of the tools underneath, on stderr. Before this
  change, that output was the default.
- `-vv` adds every command goatbuilder runs and the name and source of each
  setting it reads. Before this change, `-v` showed the commands; use `-vv` for
  that now.
- `GOATBUILDER_LEVEL=quiet|normal|verbose|debug` sets the level when no flag
  does, for a harness that keeps a run's output.

Whatever the level, the whole output goes to the run's log,
`<state>/runs/<id>/output.log` (a `--mock` run's under the system's temporary
directory), and a phase that fails prints the same block: what failed, the lines
that say why, the error catalog's fix, and the log. A run that writes a record
keeps its log beside it; any other run keeps the newest 20 of its verb.
`-o json` and `-o yaml` are unchanged.

#### Changed: a failed phase-12 wave step prints GB-331 on its failed row

`standup --parallel` stops on a phase-12 step that fails in its wave with the
row `!! Phase 12 FAILED: <step> (wave N of M) (GB-331)`, as the failed row of
any other standup phase prints GB-331. It printed no code before, so a log of
that run held an error without one. The exit is unchanged.

#### Added: --progress json, one event per line, for a program following a run

`--progress json` replaces the human lines on stderr with one JSON object per
line, each with `"schema": "goatbuilder.progress/v1"`: `run-start` (the run's id
and log), `step-start` (the step and its usual time), `step-running` every 30
seconds (elapsed time and the current task), `step-finish` (seconds, result,
exit, the step's log, and on a failure why, the matched codes and the fix) and
`run-finish` (exit, seconds, the step that stopped the run, or the error). The
tools' output goes to the run's log only, and the result stays on stdout, so
`-o json --progress json` gives a program both. Every stderr line is an event:
goatbuilder's own notes go to the run's log, and a refusal, the parser's
included, is the `run-finish` event with its error and code. In max-speed,
each step that runs beside others ends with its own `step-finish` when the run
waits for it (phase 12's wave steps carry `node`, their graph id); one still
running when the run stops ends as `not-waited`. `standup --show-setup-key` is
refused under `--progress json` (GB-434).

#### Changed: a release component's download is tried again after a passing network or server failure

When `deploy`, `verify`, `fastlane` or `join-node` fetches a release
component's files from GitHub, or reads its attestations, a request that gets
no answer, is cut off, or is answered 429 or 5xx is tried again, up to four
times, after waits of 2, 4 and 8 seconds. Any other answer, such as 404, is
final. What arrives is verified exactly as before.

#### Fixed: rolling back a release component touches only the groups that pin it

`goatbuilder rollback <component>` and `rollback.sh` for a release component
used to run on every member group of the goatnet, so a group that never had
the component failed the rollback when it could not be reached or had no
ledger. Both now skip a member group whose `pins.yml` has no pin of the
component, and say so, as `deploy` does.

#### Added: a long phase shows how long it has run, against its usual time, and its current task

At the default output level a phase now prints its usual time on this machine
beside its heading (the median of its last five passes in the run records), and,
once it has run 30 seconds, a running line: how long it has run, its usual time,
`longer than usual` past one and a half times it, and the task Ansible last named
(`TASK [...]`, `PLAY [...]`) or a script's `goatbuilder-task:` line. No other
output reaches that line. On a terminal it is redrawn in place and erased when
the phase ends; in a pipe, a log or at `-v` a new line prints every 30 seconds.
`-q` shows none.

#### Fixed: goatbuilder secrets <subcommand> --help prints the usage

`goatbuilder secrets init --env <goatnet> --help`, and `-h` or `--help` after
any other `secrets` subcommand, printed "unknown argument --help" and exited
2. It now prints the subcommands' usage, exits 0, and changes nothing. After
`secrets exec --`, a `--help` still belongs to the command being run.
(#1609)

#### Changed: join-node adds a simple-boundary machine to SIMPLE-BOUNDARY and a network tap to TAP

`join-node --class simple-boundary` and `--class network-tap` were refused at
phase 10 (GB-430). Their type files now declare their own node classes (ADR
1275 2a and 2b), so phase 10 mints each machine's key with that class alone:
`SIMPLE-BOUNDARY` or `TAP`. Neither class is delegable, and only its own type
may declare it. The run is refused before the machine changes (GB-431) unless
the site's taxonomy has the class and a rule of its rule intents lets
PLATFORM-ADMIN reach it on SSH. The public `zagros` taxonomy lists both classes
with no rules, so a site supplies the rules in its own intents.

#### Fixed: phase 12 runs again on a founder after a node of its own site joined

Phase 12's NetBird account baseline writes the NetBird store, which only the
founder holds. It ran on every host of the site's group, so after `join-node`
added a node to the founder's own site, a rerun of phase 12 failed on that node
with X-ANSIBLE-004 ("No such container: postgres-a"). It now runs on the
founder alone (`--limit 'mgmt-<site>-01*'`), with the same GB-355 check as the other
plays limited to the founder, in `goatbuilder standup` and `goat-standup.sh`.

#### New: standup --bundle and join-node --bundle load a site bundle's images on the hosts

`goatbuilder standup --bundle DIR` and `goatbuilder join-node --bundle DIR` take a bundle from `goatbuilder bundle`. Its images are loaded on each host before the image pre-pull, which then pulls only what the bundle lacked; the result names each image that was fetched. A bundle built for another site is refused before phase 1 (GB-458). `goat-standup.sh --bundle DIR` does the same.

#### Changed: standup runs in maximum-speed mode unless told otherwise

`goatbuilder standup` and `goat-standup.sh` now run as `--mode max-speed` when
no mode is given: the observability host and the image pull beside the phases,
and phase 12 in waves. `--mode sequential` still runs one step at a time, the
way to follow a run or find what went wrong. `join-node` keeps sequential as its
default.

#### Changed: standup runs in a sequential or maximum-speed mode, and draws its graph before the first step

`goatbuilder standup` and `goat-standup.sh` take `--mode sequential` (the default for now: one step at a time, the observability host and the image pull joined where each starts) or `--mode max-speed` (the observability host and the image pull beside the phases, phase 12 in waves). `--parallel` is kept for one release as `--mode max-speed`. A default run is slower than before until the default becomes maximum speed, once the founder VM harness passes three runs in a row in that mode. `goatbuilder standup` draws the run's graph before its first step: `--graph main` (one line per phase, the legs and where they join; a run's default) or `--graph detailed` (every step, and which run together; `--dry-run`'s default).

#### Fixed: in max-speed, phase 12's steps that write the NetBird account run one after another

`standup --mode max-speed` ran the enrolment of the site's own hosts, the service-identity mint and the account baseline in one wave, though all three write the site's NetBird account. They now run one wave after another, after the declared ACL and the INFRA peers, in the order sequential mode runs them. Each declares `writes: [netbird:site]` in `ops/goatbuilder/standup-dag.yaml`, and `standup-dag.py --check` refuses two such steps the waves could run together. The account baseline, which reloads NetBird management, runs alone in its wave, after the service-identity gate and before the portal; it declares `restarts: [netbird-management]`, and the check refuses a restarting step that shares its wave.

#### Added: a stand-up records the machine it runs from and where each step's start-up goes

`goatbuilder standup` and `goat-standup.sh` write the controller's cores, load averages and free memory as the first row of the timings file, show it, and warn when the one-minute load is above 75% of the cores or less than 1024 MB of memory is free. Each step keeps a start-up trace under `<state dir>/standup-<site>-startup/`: the time it passed each layer before its first task, names and times only, in files of mode 0600. `ops/goatbuilder/speed/startup-split.py` reads a run's traces back.

#### Fixed: a long list of trunk commits no longer cuts off the fresh-source refusal or refuses a branch

The fresh-source check (`ops/scripts/fresh-source.sh`, run by `deploy`,
`preflight`, `rollback` and the scripts before the first host) lists the first
ten commits a checkout lacks, or the first five a branch carries. When the list
was longer than the pipe could take at once, the script could stop while
printing it: a checkout behind the trunk was refused without its count line
and its `fix:` command, so goatbuilder printed a generic fix, and a branch far
ahead of the trunk was refused when it should have run with a warning. The
list is now cut without stopping the script, so both reach their last line.

#### Fixed: a member group of a target type carries only the type's components

A goatnet member group that is the group of a target type declaring components (its `services:` and its phases' `component:`) now gets a `pins.yml` naming exactly those components. A goat-processors machine's group carries the runner's pin and none of the core set, and an opt-in component a type declares lands only in the groups of a type that lists it, so opting a goatnet in to goat-processors-runner no longer puts it on the core groups. `goatbuilder diff`, `verify` and `status` therefore expect the type's components on its machines alone. An opt-in component no type declares is placed goatnet-wide as before. `ops/pins/generate-pins.py` renders the same bytes.

#### Added: a target type's may_run: lists components its machines may also run

A target type file may list `may_run:`, components of `ops/pins/fleet-pins.yaml`
a machine of the type may also run. `join-node` does not install them;
`goatbuilder deploy --component <c> --group <group>` puts one on a machine. The
type's member group carries their pins beside its own components'. The network
tap lists first-bite, so `goatbuilder pins` and `ops/pins/generate-pins.py` render
`first_bite_release` into a tap's group and `deploy` finds it there.

### For someone contributing

#### Changed: the compatibility check is held to goatbuilder/v0.9.0

`ops/ci/check-goatbuilder-compat.sh` now compares each build with
`goatbuilder/v0.9.0`, the last published release: its command surface and its
kept `-o json` documents, including one for `image`, the verb v0.9.0 added.
The configuration files of v0.8.0 and v0.9.0 are kept for gate row A2 with the
outcome each release's published binary gives them. `test_compat.py` now refuses a
baseline older than the newest release the upgrade tests pin
(`crates/goatbuilder/tests/upgrade/releases.sha256`). (#1646)

#### Changed: the upgrade tests run from goatbuilder/v0.8.0 and v0.9.0

The upgrade tests' list pins the four published binaries of v0.8.0 and v0.9.0
(`crates/goatbuilder/tests/upgrade/releases.sha256`), and v0.9.0's published
`SHA256SUMS` and `SHA256SUMS.cosign-bundle`
(`crates/goatbuilder/tests/upgrade/signatures.sha256`), so gate rows E1 to E3
run from the last published 0.x release. A new test,
`the_pins_trail_the_changelog_by_at_most_the_release_being_cut`, fails when the
changelog names a release older than the newest and the list does not pin it.

#### Added: the upgrade tests run against a published release candidate

With `GOATBUILDER_CANDIDATE` naming a directory that holds a release's
published binary, `SHA256SUMS` and `SHA256SUMS.cosign-bundle`, the tests of
gate rows E1 to E4 run that binary in place of cargo's build, from every
pinned release older than it. `ops/goatbuilder/upgrade-candidate.sh <version>
--out <dir>` downloads and checks a candidate, verifies its signature with the
newest pinned release's verifier, runs the four tests and prints one verdict
line. The upgrade tests' list also pins v0.8.0's published `SHA256SUMS` and
bundle.

### To be removed

Nothing.

## 0.9.0 — 2026-11-29

### For someone deploying

#### Added: in a bilateral session each side proves the partner's refusals and SPIRE trust on its own systems

Before, a bilateral acceptance session in which each side held only its own
core, edge and SPIRE server could not reach a combined PASS: the refusal rows
needed probe sessions holding the partner's identities, and
`spire/svid-chains` needed the partner's SPIRE server. Now
`FED_PROBE_LAUNCHER_OURS` names your own probe launcher: its sessions hold
your own identities and dial the partner's edge, and the run stages only
their zenoh ids beside this run's challenge, for the partner to judge on its
own edge's trace. With `FED_SPIRE_OURS` the run also stages your server's
bundle and one workload certificate, never a key, and checks the partner's
against the bundle your server holds. A staged value holding private key
material stops the run. A probe kind is staged only when its session
answered, with the run's start beside the ids; the partner counts only its
edge's lines for an id from that start on, and refuses one id staged for
two kinds, so each session's id must be unique to its kind and run.
`FED_PROBE_LAUNCHER_OURS` is refused outside a session and beside
`FED_PROBE_LAUNCHER`. Phase 14 split across two drivers
(`FED_ACCEPTANCE_TRACE`, `FED_EDGE_TRACE_FILE`) is refused with it and in a
session, before anything fires: it is built for a drill's probes. Without it, the partner's refusal
rows stay BLOCKED and name you (#815).

#### Fixed: phase 10's admission finds the core router's play on a goatnet whose group_vars carry a rendered pins.yml

`goatbuilder federate deploy` admits the edge on our core through the play
that deploys the core router, found from the fleet pin whose variable the core
group's group_vars set. A rendered `pins.yml` sets the image variable of every
component the goatnet runs, each with its own deploy play, so no single play
was found and admission refused with GB-236. It now looks first among the
variables the goat-zenoh role reads, which name the core router's play alone,
and then among all of the group's variables, as before.

#### Changed: Ansible caches gathered facts under the user's home directory

`ops/ansible/ansible.cfg` now caches the facts a play gathers in
`~/.cache/goat/ansible-facts`, the running user's own directory, instead of
`/tmp/ansible_facts_cache`, which every local user shares.
`ANSIBLE_CACHE_PLUGIN_CONNECTION` still overrides it. The first run after the
change gathers facts again.

#### Changed: budget-notify runs only where budget_notify_enabled is set

`budget-notify-deploy.yml` has a switch, `budget_notify_enabled`, off by
default. A site that runs the notifier sets `budget_notify_enabled: true` in its
host group's group_vars; until it does, a run of the play says in one line that
the switch is off and changes nothing. With the switch on the play runs as
before.

#### Added: join-node runs the budget notifier on a joining core machine

The core type (`ops/goatbuilder/targets/core.yaml`) gains a phase for host
services with a switch of their own, and its first play is
`budget-notify-deploy.yml`, run on the joining node of a joining site. It
follows `budget_notify_enabled`, off by default: with it off the play says so
in one line and changes nothing.

#### Added: join-node runs the host network health publisher on a joining core machine

The core type's phase for host services with a switch of their own
(`ops/goatbuilder/targets/core.yaml`) also runs `host-net-publish-deploy.yml`
on the joining node of a joining site. It follows `host_net_publish_enabled`,
off by default: with it off the play says so in one line, changes nothing and
writes no deploy-ledger row.

#### Added: join-node runs the self-claims collector on a joining core machine

The core type's phase for host services with a switch of their own
(`ops/goatbuilder/targets/core.yaml`) also runs `names-collector-deploy.yml` on
the joining node of a joining site. It follows `names_collector_enabled`, off
by default: with it off the play says so in one line and changes nothing.

#### Added: join-node runs the image substrate client on a joining core machine

The core type's phase for host services with a switch of their own
(`ops/goatbuilder/targets/core.yaml`) also runs `oci-substrate-deploy.yml` on
the joining node of a joining site. It follows `oci_substrate_enabled`, off by
default: with it off each of the play's two plays says so in one line and
changes nothing, and docker is not restarted.

#### Added: join-node runs the decoy layer, the dead-man watcher and the Traefik compression exporter on a joining site's core machine

The core type (`ops/goatbuilder/targets/core.yaml`) gains a phase that runs
`decoy-deploy.yml`, `deadman-watch-deploy.yml` and
`traefik-compression-metrics-deploy.yml` on the joining node of a joining site, as the health publishers are. Each follows the
switch the site's group_vars set: `deception_enabled`, `deadman_watch_enabled`,
`traefik_compression_metrics_enabled`. With the switch off, decoy and the
watcher end at once, and the exporter is taken down if it is there. A site that
runs none of them gets none of them. The founder's first machine is built by
`standup`, which does not read this phase; there these plays are still run by
hand, and so they are on a founder site's other core machine.

#### Changed: dashboard-fence ends the everyday fence at once on a host whose switch is off

`dashboard-fence-deploy.yml` failed on a host where
`dashboard_oauth2_proxy_enabled` was off, because its role asserted the switch.
Its everyday fence now ends at once there: it says so in one line and changes
nothing. Traefik sends the dashboard through the fence only when the switch is
on, so a site without it is left as it is. With the switch on it runs as before.
The admin fence keeps its own switch (`netbird_dashboard_split_enabled`) and
still refuses an admin address whose fence is off. This lets a verb run the
play after `dashboard-deploy.yml` on every site.

#### Changed: diff and status report a site's declared gap as GAP

`goatbuilder diff` and `goatbuilder status` read the end-state model of each
site. A component the model marks as not yet built at that site (an admin
surface at a joining site, gate rows I1 and I4) is reported as
`GAP: declared, not yet built at this site`, with the model's reason, instead of
an unknown that fails the verb. A component the model says the site runs, with
no ledger, is still unknown and still fails.

#### Added: `doctor --target --live` reads whether a machine installs security updates by itself

A type file may list `checks: [automatic-updates]`. `doctor --target <type>
--site <site> --live` then reads on each machine of the type, and changes
nothing: the `unattended-upgrades` package installed and its service enabled,
the `apt-daily` and `apt-daily-upgrade` timers enabled and running, and
`APT::Periodic` asking for both. Each machine gets one row, `automatic security
updates <machine>`, that names what is off; a fact it cannot read is UNKNOWN,
never a pass. Without `--live` the row says it is not checked. The `octo-pod`
type lists it.

#### Fixed: join-node phase 9 verifies a LAN site's management against the goatnet's root

The enrollment preflight checks the management URL and the clock from the new
node, and a fresh node trusts only the public roots, so on a LAN site, whose
management serves the goatnet's own certificates, both checks warned and phase 9
stopped the join. Phase 9 now gives the preflight the goatnet's root as PEM
(`NETBIRD_MANAGEMENT_CA_PEM`); only those two checks verify against it.

#### Added: a partner's new package is taken at phase 5 once its digest is compared, and `rotate <partner> transport` runs

When a partner publishes a new package signed by the key already bound (after
rotating its WireGuard key, for example), the directory step saves it at
`<work>/theirs.incoming.json` and places nothing. Phase 5 of
`goatbuilder federate <partner>` shows which members changed and the new
package's digest, and places it only once a person confirms the digest compared
on the call: `yes` at a terminal, or `--accept-partner-package <digest>`.
`--yes` never confirms it. A scripted run that gives only the keys
(`goatbuilder federate <partner> --partner-key <key> --partner-ca-fingerprint <fp>`)
now stops at phase 5 with GB-192 and exit 0 when a new package waits, so a script
cannot tell that stop from a pass by its exit code; it reads the stop line. The old package is kept as a copy,
`theirs.canonical.json.previous-<UTC time>`, and the place is never empty; if the
folder cannot be synced after the new package is placed, the run says the new one
is in place, not confirmed, and the old one is at the copy (GB-184). A
package not signed by the bound key, one the parser refuses, or one issued more
than 7 days after today (UTC) is refused (GB-191) and set aside, and the
directory step does not save one issued that far ahead; one that came
through the partner's single pointer is asked about saying so. A package that names a
party other than the peering's partner (`peerings: with`) is refused (GB-191)
before its signature is checked, placed by hand or offered by the directory, and
the directory step does not save one for phase 5. The directory step run by hand
(`ops/federation/standup/directory.py`) without `--their-id` now offers no new
package at all, since it has no partner to check one against; goatbuilder always
passes it. A package issued before the one held, or without a
readable issued date while the held one has one, is refused (GB-308) even with
its digest given, so a replay is never asked about. When the keys confirmed before are
unchanged, the new package's digest is the only question: phase 5 carries on
without asking the keys again, and phase 6 does not ask an agreement digest
already compared with the partner. Before each phase after 5, whatever phase a run
starts from, the package on disk must be the last one confirmed, with the keys
confirmed for it (GB-191, naming phase 5). `goatbuilder federate compose` run as a verb
applies the same check to a package in a peering's working folder: one that is
not the package confirmed at phase 5 there is refused (GB-191, exit 1, the
contract's "refused: a precondition failed"); a package outside a working
folder composes as before. A peering confirmed by an earlier build has
its held package recorded as confirmed on its first run, as a migration, and the
run prints that package's digest to compare with the partner at the next call; one
that cannot be read stops every run that executes a phase (deploy, test, a resume)
with GB-310, exit 1. This follows ADR 1229, which is
accepted.

`goatbuilder federate rotate <partner> transport` now replaces our WireGuard
peering key from phase 2, and carries our run past phase 5 and phase 6 when the
keys and the agreement are as confirmed before; any change to either stops at phase 5. The tunnel is down until the partner runs
`goatbuilder federate <us> --from 5 --accept-partner-package <digest>` with the
digest compared on the call. Neither is measured on a running peering.

#### Changed: the federation library's own refusals print their own codes

The federation verbs (`goatbuilder federate init|lint|compose|diff|verify|apply`,
on their own or inside a peering run) now print a code of the federation
library's own for each of its refusals, in place of GB-338: X-FED-001 a file
it cannot read, X-FED-002 a file it cannot write, X-FED-003 a `--now` that is
not a date, X-FED-004 a `--key` or `--keyring` key it cannot use, X-FED-005 a
signing key that is not an Ed25519 seed, X-FED-006 `apply --confirm` without
`--out`, X-FED-007 `apply` with no party to apply for. The message is
unchanged, and `goat federate` prints the same codes. They still exit 1.
GB-338 is left for a fault with no code of its own, such as a report that
could not be written to a closed pipe.

#### Added: a probe launcher for phase 14's acceptance probes on your own edge hosts

`ops/federation/standup/probe-launcher.sh` starts, stops and checks the
probe sessions phase 14's refusal rows need, on a real edge host reached over
ssh with sudo (`FED_PL_SSH`) or on the edge host itself (`FED_PL_LOCAL=1`).
Give it as `FED_PROBE_LAUNCHER_OURS` in a bilateral session, with your own
identities in `FED_PL_DIR`, or as `FED_PROBE_LAUNCHER` when you run both
goatnets. Its image is the edge host's `zenoh_router_image` from
`FED_PL_PINS`, pinned by digest; its REST port binds to `FED_PL_REST_IP`
only; its files live under `/run/goat-probe`, the key mode 0600, and the
key is deleted on stop and on any exit of a start that did not complete,
each deletion checked on the edge host and recorded in the run's probe
manifest as `key_deleted`; a key that could not be deleted fails
`cleanup/probes`. It carries
no identity and mints nothing: you supply the certificates. A missing or
malformed setting is X-PROBE-001, pins without a digest X-PROBE-002, and a
probe that does not answer X-PROBE-003. Before, no launcher shipped for a
deployment (#919).

#### Added: the `first-bite` type, installed at first-bite's pinned, attested release

`join-node --class first-bite` builds a decoder by push, on a small computer or
a host-class machine. The machine declares `first_bite_interface`, the interface
it captures on, and may name one of the release's dictionaries in
`first_bite_dictionary`; a missing interface or an unknown dictionary is refused
(GB-415). Its phase 13 installs the release component `first-bite` where
`ops/pins/fleet-pins.yaml` pins it for the machine's group: each archive is held
to its own GitHub artifact attestation on the operator's machine, and
`ops/ansible/first-bite-deploy.yml` runs the archive's own installer, then
checks the settings it keeps (GB-416) and the running service. Where there is no
pin, phase 13 is a declared skip and the machine decodes nothing. `standup`
builds none.

#### Fixed: a founder stand-up and a site join run unattended on hardware

A founder site was stood up on hardware, phase 1 to phase 14 to a green
acceptance, and a second site joined it. Each stop found there is fixed:

- **Tokens minted in phase 12 reach the steps after it**, in both drivers, and
  a run resumed past phase 12 reads them once before any step or refuses,
  naming each one (`GB-394`). (#1482, #1533)
- **The secret store answers in phase 1.** One bounded read before any host
  changes; a store that waits for a person is `GB-392`, not a hang in a later
  phase. (#1497)
- **No compile inside a phase.** Phase 1 runs `ops/scripts/controller-builds.sh`,
  which builds the time-hygiene agent and the certificate tools and prints the
  time of each (`GB-393` when a build fails). It needs `go` and `make` on the
  operator's machine, as the plays already did. A goatlite's first run is
  exempt and keeps its plays' build-if-absent tasks. (#1541)
- **`--parallel` is safe with standard input closed.** Each step of a wave,
  each observability leg and the image pull opens its own standard input.
  (#1531)
- **The goatnet's relay-health box deploys in a stand-up.** `newsite-secrets.sh`
  generates `<SITE>_RELAY_METRICS_BEARER_TOKEN`; the box takes the site's
  enrolment URL; phase 8 records the core and box addresses where the
  observability group reads them. (#1497, #1502)
- **A rebuilt control plane does not inherit old tokens.**
  `netbird-service-identities.py <goatnet> --forget-stored <goatnet>` empties
  each stored service token and proves it empty. (#1536)
- **A second site can join.** The seed-is-current gate leaves a column that is
  stamped on use out of its checksum; the Spock peer walk survives a
  management host with no address; a join resumed after the Spock wiring gets
  past the seed pass; the pgbackrest ownership guard excepts the role's own
  scheduler log; a joining site generates its founder's relay inventory before
  it wires into it. (#1497, #1503)
- **The acceptance reads an off-site dead-man receiver as off-site** when the
  observability group names it by its own recorded address. (#1528)

#### Act on this before a join or a stand-up with this release

`<SITE>_RELAY_METRICS_BEARER_TOKEN` is a seventh value every site of a goatnet
shares. A goatnet stood up before this release has none: generate it once on
the founder (`ops/scripts/newsite-secrets.sh <founder-site>`, which adds only
what is missing) before the next site joins.

#### Fixed: `federate allocate` says when the pin it reads is declared absent for the peering's environment

When a site value such as `goat_fed_republisher_image` cannot be derived,
GB-232 lists where `goatbuilder federate allocate` looked. A component that a
deviation declares absent for the peering's environment gives no value, and a
goatlite's render declares every component above its tier absent, the
republisher among them. GB-232 listed only that the component's pin was read,
which looked like a value it should have found. It now says the component is
declared absent for that environment, and names the group_vars in which to set
the variable to run it for the peering.

#### Added: goat-map is an opt-in component (gate J25)

`ops/pins/fleet-pins.yaml` declares `goat-map`, the map surface, at the
multi-arch image index goatstuff built from its commit 08adeefb. It is opt-in:
a goatnet that lists it under `opt_in:` deploys it with `goatbuilder deploy
goat-map` (or `deploy-component.sh goat-map`) in a tree that layers goatstuff,
whose play and roles it runs. It runs on the one host `goat_map_host` names in
each member group, and verification expects its ledger row there only. A goatnet
that does not list it resolves, deploys and verifies no map. Its `sources` hash
moves, so every committed intent is signed again, as on an image bump.

#### Added: the goat-processors runner, an opt-in release component (`goat-processors-runner`)

`ops/pins/fleet-pins.yaml` declares the goat-processors runner at 0.8.1 (its TLS fix release), opt-in:
a goatnet runs it only when its row lists `goat-processors-runner` under
`opt_in:`, and it then sets `goat_processors_runner_config` in the group_vars of
each member group that runs it. `goatbuilder deploy` and `deploy-component.sh`
verify the release's Sigstore bundle, and `goat-processors-runner-deploy.yml`
installs the package by the runner's deploy contract, up to its health check.
With no configuration the play stops before it installs anything (GB-395).
Every goatnet's intent is signed again after this change, as for any change of
the pins table; no goatnet's resolved components change.

#### Added: the `goat-processors` type, for a host-class machine

`join-node --class goat-processors` builds a machine for the goat-processors
engines, on a host-class machine only. Its phase 13 names the release component
`goat-processors-runner`, the engines' runner, installed by its own play where
`ops/pins/fleet-pins.yaml` pins it for the machine's group. Where there is no
pin, phase 13 is a declared skip that says which pin is missing, and the machine
runs no engine. No release component or play for the runner ships yet, so today
every such machine is the skip. `standup` builds none.

#### Added: goat-xf-pipe-zenoh, an opt-in release component verified by its attestations (`goat-xf-pipe-zenoh`)

`ops/pins/fleet-pins.yaml` declares goat-xf-pipe-zenoh at 0.1.6, opt-in: a goatnet
runs it only when its row lists `goat-xf-pipe-zenoh` under `opt_in:`, and it then
sets `goat_xf_pipe` (from_format, to_format, in, out, metrics) in the group_vars of
each member group that runs it. Each archive is verified by its own GitHub
attestation; `goat-xf-pipe-deploy.yml` unpacks it and runs it as a systemd service,
up to its health check. With no conversion the play stops before it installs
anything (GB-396). Every goatnet's intent is signed again after this change, as for
any change of the pins table; no goatnet's resolved components change.

#### Fixed: a goatlite names its Ory containers as its compose does

The Ory replication roles wait for the Kratos and Hydra containers by name,
`kratos-a` and `hydra-a` unless a site says otherwise, and a goatlite's compose
names them `mgmt-host-kratos-1` and `mgmt-host-hydra-1`. A goatlite that grew a
second site waited for containers that do not exist. A goatlite now renders
`ory_spock_kratos_container` and `ory_spock_hydra_container` with its own names.

#### Changed: host-net-publish ends at once on a host whose switch is off

`host-net-publish-deploy.yml` failed on a host where `host_net_publish_enabled`
was off, because its first task asserted the switch. It now ends at once there:
it says so in one line, changes nothing and writes no deploy-ledger row. With the switch on it runs
as before, and it still refuses a missing goatnet, ingest URL or bearer token.
A site that publishes keeps the switch on, as before. This lets a type phase
run the play on every core machine of a joining site.

#### Added: goatbuilder image rpi5 builds a Raspberry Pi 5 one proven step at a time

`goatbuilder image rpi5` runs `ops/rpi-base-image/`'s numbered steps one at a
time: each step's script, or, where a person is needed (the card, the console
during encryption, the YubiKey), the builder's directions. A step runs only
when the step before it is proven and the Pi's copy of its script is this
checkout's; its own result is read after it, and a step whose result already
holds runs nothing. Two steps are new: `verify-image` (`01b-verify-image.sh`
reads the flashed card back against the pinned image and this checkout) and
`verify-box` (every `doctor --target --live` small-computer row). With no
`--step` it reads every proof it can and names the next step. GB-411, GB-412
and GB-413. The README gains a bench procedure (#1346).

#### Fixed: a NetBird token that does not authenticate is no longer read as a GitHub 404

The error interpreter read any `HTTP 404` as `X-GH-001` (GitHub returned 404),
so a phase 12 log line such as `UNVERIFIED, token does not authenticate (HTTP 404)`
from `ops/scripts/netbird-service-identities.py` pointed at `gh`. `X-GH-001` now
matches only the `gh` CLI's own wording or a github.com URL, and the new
`X-NETBIRD-003` explains a service-identity token that NetBird management does
not authenticate, with the `--live` and `--mint` commands that check and replace it.

#### Changed: join-node refuses a core joiner whose founder's ACL does not let INFRA reach INFRA

A core or phone node of a joining site replicates with the founder's
management host over the mesh, and a goatlite's first ACL has no rule between
management hosts, because it has one. join-node now refuses such a join before
the node enrols (GB-442) and names the rule to add to the founder's rule
intents (INFRA to INFRA, any protocol, ADRs 1131 and 1114), how to regenerate
the matrix, and the standup phase that applies it.

#### Fixed: join-node refuses a core at the founder's site that declares no standby

Standup builds a founder site's first core, so a core `join-node` adds to that
site is its streaming standby. A site that does not declare
`intra_site_pair: true`, such as a goatlite, is now refused with GB-440 at the
run's first phase, before the node changes. Before, the node came up as a
second primary with its own empty NetBird database, and its management service
restarted until phase 13 failed. Declare the pair, or join the machine as the
first core of a new site.

#### Fixed: join-node's mesh DNS step reaches a LAN goatlite founder's management

join-node phase 13 writes the joining site's nameserver group through the
founder's management API, and it built that URL from the founder's zone. A LAN
goatlite's zone (`<name>.lan`) answers nothing: its management is
`netbird.<zone>`. The step now uses the founder's `public_mgmt_fqdn`, and the zone only when
the founder declares none.

#### Fixed: join-node stops before phase 13 when a site does not replicate the NetBird management tables

The NetBird management tables replicate between sites only where a site's
`spock_mesh_databases` names the netbird database pulling the `netbird_mgmt`
set (ADR 1084 D1). `join-node` seeds exactly those tables and checks them
before and after the Spock wiring, so a site that does not declare the set
would be seeded once and then drift from its founder. GB-417 now also refuses
a joining node or founder whose `spock_mesh_databases` lacks that entry, pulls
another set, or whose `netbird_mgmt` repset holds other tables than the seed's.

#### Fixed: join-node stops before phase 13 when a joining node or its founder declares no replication

`join-node` phase 13 at a joining site wires Spock on the node and on the
founder, and those plays do their work only on a host that declares
`participates_in_spock`, an `inter_site_spock_topology` other than `none` and
`ory_spock_enabled`. On a founder without them, which a goatlite is until it
grows, the founder's half did nothing and phase 13 went on, so the joiner had no
Ory replication node to subscribe to. Phase 13 now reads those variables on both
sides first, changes nothing, and stops with GB-417 naming each missing value and
the group_vars it belongs in. Declare them, then resume with `--from 13`.

#### Changed: join-node --reseed rebuilds a site whose Spock slots were lost, keeping the rows only that site holds

`goatbuilder join-node <env> --site <site> --node <node> --class <core|phone> --reseed [--peer <site> ...] [--accept <digest>]`
now runs eight steps instead of six. Before anything is truncated, the new
`export` step compares each replicated table with the founder by primary key
and row digest. It writes the rows only the node holds to a file beside the
journal (mode 0600) and refuses (GB-388) until run with `--accept` and that
file's digest. After the copy, the new `replay` step writes the node's own
rows back, so they replicate to the founder. A row it cannot write is handed
back, with Postgres's reason (GB-391). Lost subscriptions are created again in
both directions. The founder's subscription from the node is included when
its slot on the node is lost, and the `caught-up` step then passes with a
note. The node's other subscriptions pause during the copy. Only the tables that
differ from the founder's, and the replicated tables that reference them, are
copied. They are truncated once, in repair mode, before each is copied again:
`spock.sub_resync_table`'s own truncate cascades to child tables, which are
then not copied again. A table that is not replicated and that the truncate
empties, such as a site's sessions, is named in the export, and accepted with
it. Each step refuses while a client other than the
rebuild is connected (GB-389), and when a provider is not one of the sides
given or a table has no primary key (GB-390). A journal from the six-step
helper is refused; finish that run with the helper it began with. The runbook
is `docs/operations/spock-site-rebuild.md`.

#### Fixed: a joining site's data router renders its slots unassigned instead of refusing

In per-uuid-slot-pool mode the router's role refuses to render without the
portal's slot fragment, and a joining site runs no portal yet (gate row I4), so
join-node phase 13 stopped at the site's data router. join-node now asks for the
first-render check that standup phase 9 uses: a router that serves no holder
renders every slot unassigned, granting nobody, and holders keep using the
founder's router until the site has a portal.

#### Added: join-node --slots lists a node's Spock slots and names the ones that cannot recover

`goatbuilder join-node <env> --site <site> --node <node> --class <core|phone> --slots [--peer <site> ...]`
reads, in every database with a Spock node, each subscription the node holds
and each slot it keeps. It reads each slot's `wal_status` where the slot
lives: at the founder, at each `--peer`, or on the node. A slot that reads
`lost` (or `conflicting`) can never be read again. Its line says so and what
rebuilds it, and the run refuses with GB-387. It reads only and needs no
`--yes`. The script avenue is `ops/scripts/spock-reseed.py slots`, with
`--json`.

#### Fixed: a joined node takes its automatic updates again without a reboot

`join-node` phase 4 masks the node's `apt-daily` and `apt-daily-upgrade` timers
for the run, and phase 14 unmasked them. Unmasking alone leaves a timer stopped
until the next boot, so a joined node took no automatic updates until it
rebooted. Phase 14 now enables and starts both after unmasking them.

#### Fixed: the mesh DNS play verifies a LAN goatnet's management against the goatnet's root

`goat-coredns.yml` registers the site's NetBird nameserver group through the
management API from this machine, and a LAN goatnet's management serves the
goatnet's own certificate, so every call failed certificate verification. The
play now verifies against the goatnet's root in the repository, as the ACL
playbooks do (`netbird_api_ca`, default auto; `public` uses the system roots).

#### Fixed: a LAN site's NetBird client trusts the goatnet's root before it enrols

A LAN site's management serves certificates from the goatnet's own CA, and a
fresh host trusted only the public roots, so its NetBird client could not
verify management and `netbird up` timed out. Standup phase 12 stopped there
on a goatlite founder that declares `mesh_enrollment_url`, and join-node
phase 10 enrols with the same play. `mesh-enroll-host.yml` now gives the
goatnet's root to the NetBird client alone first, where the site serves file
certificates and the root is in the checkout: the file in
`/etc/goat/netbird-trust/` and a `netbird.service` drop-in that adds that
directory to `SSL_CERT_DIR`. The host's system store is not changed.
`netbird_api_ca: public` leaves the host alone.

#### Changed: names-collector runs only where names_collector_enabled is set

`names-collector-deploy.yml` has a switch, `names_collector_enabled`, off by
default. A site that runs the self-claims collector sets
`names_collector_enabled: true` in its host group's group_vars. Until it does, a
run of the play says in one line that the switch is off and changes nothing.
With the switch on the play runs as before.

#### Changed: join-node plans a network-jump machine's phases 11 to 14 at its declared address, not the mesh

Nothing may reach the network-gear jump box over the mesh (ADR 1131), so
`join-node --class network-jump` now finishes it at the LAN or out-of-band
address its site declares in the type's own inventory:
`<machine> ansible_host=<address>` under `[<site>_network_jump_hosts]` in
`inventory/<site>-network-jump.ini`. The plays of phases 11 and 13 are given
that inventory last, phase 12 checks the machine is declared there and not at
its mesh address, and phase 14 connects there. A run that reaches phase 11
without a usable address, or with an `--address` that names another, is
refused at its first phase, before the machine changes (GB-432). A type file
says this with `reach: declared`; `mesh` is the default. The class still
cannot enrol until it declares its own mesh groups (GB-430).

#### Changed: oci-substrate stops when the admit-audit password variable is unset

The admit-audit play of `oci-substrate-deploy.yml` reads `admit_audit_password`
from the deploy environment (`ADMIT_AUDIT_PASS`, or the variable
`admit_audit_password_env` names) with no fallback value. When the variable is
unset, the play stops at the admit-audit role's own "Require
admit_audit_password" check, with that check's message. Set the variable before
running the play with `oci_substrate_enabled` on.

#### Changed: oci-substrate runs only where oci_substrate_enabled is set

`oci-substrate-deploy.yml` has a switch, `oci_substrate_enabled`, off by
default. Its first step restarts docker, so it must not run where nobody asked
for it. A site that uses the image distribution substrate sets
`oci_substrate_enabled: true` in its host group's group_vars. Until it does, a
run of the play says in one line that the switch is off and changes nothing.
With the switch on the play runs as before. The T2 sync step keeps its own
switch, `oci_t2_sync_enabled`.

#### Added: the `octo-pod` type, installed at octo-pod's pinned, signed release

`join-node --class octo-pod` builds an octo-pod by push, on a small computer or
a host-class machine; the type requires an encrypted root. Its phase 13 installs
the release component `octo-pod` where `ops/pins/fleet-pins.yaml` pins it for the
pod's group: goatbuilder verifies the release's signed checksums file on the
operator's machine (phase 3 runs `goatbuilder deploy --dry-run` for it first),
and `ops/ansible/octo-pod-deploy.yml` installs the package and runs octo-pod's
own `bootstrap`, `init` (for a pod with no identity, named for the machine),
`apply` and `verify`. Where there is no pin, phase 13 is a declared skip that
says which pin is missing, and the machine is not a pod. The public pins carry
no octo-pod row; a deployment with pods adds one. `standup` builds none.

#### Added: a component can run on one host of each group, named by a group variable

A component may declare `one_host_var: <variable>`. Each member group's
group_vars then set that variable to the inventory name of the one host that
runs it. `goatbuilder deploy` and `deploy-component.sh` verify a ledger row on
that host only, and so does `verify`; `diff` and `status` skip the group's other
hosts. When the variable is unset, empty or templated, or names a host outside
the group, verification refuses: it cannot know which host must answer, so it
does not report the group converged. Both resolvers refuse a `one_host_var:` that
is not a variable name, and one declared beside `single_homed_role`.

#### Added: goat-relay and crutch-tier are opt-in components on their fixed cloud groups

`ops/pins/fleet-pins.yaml` declares `goat-relay` (the Rust relay tier) and
`crutch-tier` (the public mTLS front) as opt-in components. Each is pinned to
the multi-arch digest its role pins. Their plays target a fixed group by name
(`goat_relay_hosts`, `crutch_tier`). A goatnet runs one by listing it under
`opt_in:` and listing that group among its members; `goatbuilder deploy` then
runs the play limited to that group. A deploy does not run goat-relay's
localhost play, which uploads an image archive for an offline install. Its
relays' archive-load step now runs only where that play ran, and otherwise the
role pulls the pinned image from the registry.

#### Added: compliance-proxy is an opt-in component

`ops/pins/fleet-pins.yaml` gains an opt-in row for `compliance-proxy`, the mesh
front of a cloud compliance dashboard, at the oauth2-proxy digest its role pins.
A goatnet that lists it under `opt_in:` gets it with
`goatbuilder deploy compliance-proxy`, which runs
`compliance-proxy-deploy.yml` on the goatnet's member groups and verifies its
ledger row. No other goatnet resolves, deploys or verifies it. The play turns
the proxy on wherever it runs, and it needs the cloud function it fronts to
exist first. The Traefik route to it still follows the site's
`compliance_proxy_enabled`.

#### Added: dataflows is an opt-in component

`ops/pins/fleet-pins.yaml` gains an opt-in row for `dataflows`, goatstuff's
data-flow patterns surface, at the multi-arch index its role pins. In a tree
that layers goatstuff, a goatnet that lists it under `opt_in:` gets it with
`goatbuilder deploy dataflows` on its member groups. No other goatnet resolves,
deploys or verifies it. Opt-in is its only lock, because the role's
`dataflows_enabled` defaults to true.

#### Added: gym is an opt-in component

`ops/pins/fleet-pins.yaml` gains an opt-in row for `gym`, goatstuff's training
surface (ADR 1132). Its role names only the tag `nginx:1.27-alpine`, so the row
pins the index that tag resolves to. In a tree that layers goatstuff, a goatnet
that lists it under `opt_in:` gets it with `goatbuilder deploy gym` on its
member groups. The goatnet also sets `gym_enabled`, without which the play
refuses with the role's own message. No other goatnet resolves, deploys or
verifies it.

#### Added: isitup, goat-logship, surface-visit and node-exporter are opt-in components

`ops/pins/fleet-pins.yaml` gains four opt-in components: `isitup`,
`goat-logship`, `surface-visit` and `node-exporter`. Each is pinned to the image
digest its role pins and deployed by its own `*-deploy.yml`. The
`node-exporter` role pinned a tag only; it now pins that tag's multi-arch digest
too. A goatnet that lists
one under its row's `opt_in:` runs it with `goatbuilder deploy <component>`
or `deploy-component.sh`; `verify` reads it back from the deploy ledger. A
goatnet that lists none resolves, deploys and verifies none of them, and its
resolved components do not change. The pins file's bytes change, so every
committed intent's `sources` hash moves and the intent is signed again, as on
an image bump.

#### Added: relay-health-cloud is an opt-in component

`ops/pins/fleet-pins.yaml` gains an opt-in row for `relay-health-cloud`, the
relay-fleet health dashboard in standalone mode on the goatnet's cloud box. A
goatnet lists it under `opt_in:` and its `<site>_relay_health` group among its
members, and `goatbuilder deploy relay-health-cloud` runs
`relay-health-cloud-deploy.yml` there. The group's `relay_health_standalone`
picks the mode. The row governs its own var, `relay_health_cloud_oauth2_proxy_image`, since a var belongs to one component, and the play hands it to the role as `relay_health_oauth2_proxy_image`. Each relay-health play now ends, with one line, a host of the
other's kind: `relay-health-cloud-deploy.yml` a host in no `<site>_relay_health`
group, and `relay-health-deploy.yml` a host in one. A goatnet can list both
rows.

#### Added: relay-health is an opt-in component

`ops/pins/fleet-pins.yaml` gains an opt-in row for `relay-health`, the
relay-fleet health dashboard on a mgmt host, at the oauth2-proxy digest its role
pins. A goatnet that lists it under `opt_in:` gets it with
`goatbuilder deploy relay-health`, which runs `relay-health-deploy.yml` on the
goatnet's member groups. No other goatnet resolves, deploys or verifies it. The
play follows `relay_health_enabled`: with it off, the role takes the mesh
dashboard down and keeps the feeders the cloud dashboard reads.

#### Added: a peering with `package: v2` emits package v2 at phase 3 and composes the v2 pair at phase 6

A peering that declares `package: v2` in `goatbuilder.yaml` (ADR 1242) is no
longer refused by `goatbuilder validate`. Phase 3 emits a v2 package and phase 6
composes the v2 pair (`goatbuilder federate init` and `compose` take
`--package-version v2`, and the selection reaches the phases as
FED_PACKAGE_VERSION). A v1 peering's phases are unchanged. A v2 peering's partner
must select v2 too: a pair of one v1 and one v2 package is refused at phase 6
before any agreement is written. Nothing yet announces a next CA.

#### Added: an opt-in component runs only on a goatnet that lists it

A component in `ops/pins/fleet-pins.yaml` may declare `opt_in: true`. It then
resolves only for a goatnet whose row lists it under `opt_in:`. For every other
goatnet it is absent: `goatbuilder pins` and `generate-pins.py` write no pin for
it, the goatnet's intent leaves it out, and `goatbuilder deploy`,
`deploy-component.sh` and `verify` refuse it there (GB-003). A new opt-in row
therefore changes no goatnet's resolved components. Like any edit to the pins
file, it moves each intent's `sources` hash, so intents are signed again as on
an image bump. A value deviation for a goatnet that has not opted in is refused,
and so is an `opt_in:` list naming a component that is not opt-in.

#### Fixed: an opt-in component's var is governed only where a goatnet opted in

`generate-pins.py --check` and `goatbuilder pins --check` treated the var of
every component as governed for every member. A member of a goatnet that has not
opted in to an opt-in component may set that var by hand, for example to run the
play by hand. Both checks refused that as a hand pin shadowing a generated one,
although no pin is generated there. They now check it against
`ops/pins/unmigrated-pins.txt`, as they did before the row existed.

#### Added: a release component whose files are attested, not its checksums file (`release.bundle: attestation`)

A release component may say `bundle: attestation` in its `release:`
declaration. Its checksums file is fixed by the pin's digest and carries no
signature; each file is verified by its own GitHub artifact attestation (SLSA
provenance v1 in a DSSE envelope, Sigstore bundle v0.3), signed by the
component's `release.signer` at the pin's tag and naming the file and its
SHA-256. goatbuilder reads it from GitHub's attestations API, or as
`<file>.attestations.json` from a mirror (`GOATBUILDER_RELEASE_MIRROR`) or the
files an earlier run kept.

#### Added: a release component may run the play its own archive carries (`release.play`)

A release component's `release.play` names a play inside its archive.
`goatbuilder deploy`, `join-node`, `rollback` and `deploy-component.sh` verify the
archive as before, unpack the play's directory from the verified bytes on the
operator's machine, hold what is there to the archive on every run, and run it
through `release-archive-play.yml`. The play reads this checkout's group_vars,
host_vars and roles; an archive that brings its own, or a role goatcore has, is
refused, as is one that brings Ansible modules, plugins or collections, or a play
whose `hosts:` is not exactly the target group (GB-381, check `play`). The play runs
with the operator's whole authority, so its signer is trusted with that much.

Fixed: a component's play in another repository (`source:`) reads this checkout's
group_vars and host_vars too. Before, Ansible read neither.

#### Added: a release component whose checksums file is signed as a Sigstore bundle (`release.bundle: sigstore`)

A release component may say `bundle: sigstore` in its `release:` declaration.
goatbuilder then verifies `<checksums>.sigstore.json`, a Sigstore bundle of
media type `application/vnd.dev.sigstore.bundle.v0.3+json`, and nothing else.
Without it, or with `bundle: cosign`, it verifies `<checksums>.cosign-bundle`
as before. Who must have signed, at which tag, is the same for both. The pins
choose the format; one is never tried after the other.

#### Fixed: `federate rotate <partner> carrier` puts the new key on the carrier, refuses a peering with no carrier, and re-runs phase 3

Fixes to `goatbuilder federate rotate <partner> carrier`:
- The edge's carrier now restarts onto its new key. Before, the key file
  changed but the running carrier kept the old key, because its environment
  file names the key's path, not the key.
- A peering that declares no forwarder has no carrier. Rotating its carrier is
  now refused before anything runs, with GB-317 and exit 1. Before, the run
  passed with exit 0 and changed no key. A forwarder counts as declared in
  goatbuilder.yaml or, for a hand-run deployment, by
  `peering_wg_via_forwarder: true` in the edge group's group_vars.
- A forwarder declared that way by hand cannot take the edge's new key from
  the rotation. Rotating its carrier now stops before anything runs, with
  GB-312 and exit 1. Before, the run went ahead with exit 0 and the forwarder
  kept the edge's old key. The refusal names the forwarder's value and play.
  To rotate it, declare the forwarder in goatbuilder.yaml and run
  `goatbuilder federate allocate`. A forwarder declared in goatbuilder.yaml
  takes the new key in the same phase 2.
- The rotation re-runs phase 3. After phase 11 the federation interface
  carries the agreed MTU, which is the lower of both offers. When the partner
  offered less than we did, phase 3 refused our own offer as larger than the
  interface. While our declared offer is still the one we made in the
  agreement the interface carries, it now reports that cross-check as skipped
  and names the agreement. A changed offer is refused as blocked, asking for a
  measurement off the federation interface, since the interface cannot bound
  it. The same applies to a re-run after `rotate <partner> transport`. The
  role's state file counts only when it records a decision that applies, is a
  regular file owned by root, writable by root alone, and is not a link. Our
  offer in the agreement is read from `<work>/ours.composed.json`, the copy of
  our package that phase 6 now keeps beside the agreement; without it the
  cross-check is blocked. A phase 6 that cannot write the copy fails with
  GB-184, as for the working folder's lock and journal. A peering stood up by an earlier build has no copy:
  its first phase 3 takes ours.canonical.json when it is no newer than the
  agreement, and writes the copy from it.
- The peering and carrier key paths, and the ruleset paths beside them, are
  quoted wherever a shell or systemd's EnvironmentFile reads them, so a path
  with a space, `$` or a backtick is read as written. A path holding a newline
  is refused. The forwarder's back-out and the host firewall's apply hand the
  ruleset path to `nft` as one argument.

#### Fixed: a join-node resumed from phase 13 after Spock is wired no longer refuses at the seed

When phase 13 stopped after pass 3 had wired Spock, a resume with `--from 13`
ran the seed again, and any write the founder made in the meantime made the
seed tables differ, so the seed refused ("already seeded or already
federated"). Each database is now read on its own: one whose subscription from
the founder is replicating is past its seed and is compared once it has caught
up; one with no subscription must still equal the founder, as before (GB-367).

#### Added: doctor --target --live checks a small computer against what its model delivers

`goatbuilder doctor --target <type> --site <site> --live` now reads, as root over
Ansible, each machine that declares `platform_family: small-computer`, and holds
it to its model's `delivers:` entry in `ops/bootstrap/hardware-classes.yaml`
(today `rpi5`). One row each: the Ubuntu version and the board; the root on
LUKS2 on NVMe, with FIPS-approved primitives and no unfinished reencryption;
every way the root unlocks at boot; FIPS mode; SSH key-only with approved
algorithms; first boot finished. The collector,
`ops/scripts/small-computer-endstate.py`, reads and changes nothing, and prints
no salt, digest, key or address. A fact it cannot read is unknown, never a
pass. A model entry that cannot be read is GB-410 (#1331).

#### Added: a source may be pinned by a signed tag and the key that signs it

A component's or a target type's `source:` may name `tag` and `signer` (the
SSH public key that signs the tag) in place of `commit`. Every run fetches the
tag, takes it only when its SSH signature is that key's, and uses the commit
it names now. A missing tag, a lightweight or unsigned tag, another key's
signature, or another tag under its name is refused before any host or phase
(GB-385, GB-420); a tag with no signer is refused when the file is read.

#### Fixed: a site whose Spock publisher host is a peer's is refused before anything is wired

A joining site whose `signal_uri` names its founder, with no
`spock_mesh_publisher_host`, advertised the founder's own host as its Spock
publisher, so the founder's subscription pointed at itself and failed after the
joiner's own subscription was made. `spock-mesh-peering` now refuses such a
site with GB-441 before it wires anything and names the value to set.

#### Added: standup runs the dashboard's fences in phase 10

`goatbuilder standup` and `ops/scripts/goat-standup.sh` now run
`dashboard-fence-deploy.yml` in phase 10 on a site whose
`group_vars/<site>_hosts/vars.yml` sets `dashboard_oauth2_proxy_enabled` or
`netbird_dashboard_split_enabled`. It runs after the dashboard on a LAN site and
after the OIDC clients on an internet site. A site that sets neither, such as a
goatlite, gets no new step. A site that sets
`dashboard_oauth2_proxy_enabled` gets its everyday fence, and Traefik already
routes the dashboard through that fence from phase 7. Before this change the
dashboard was not served until a person ran the fence play. A site that sets
`netbird_dashboard_split_enabled` also gets its admin fence. Each fence ends at
once where its switch is off. `teardown` stops the two fence containers, and
their Hydra clients stay.

#### Added: standup deploys the services of a type it builds in phase 14

A target type that `standup` builds in phase 14 may now list `services:`. After
the type's plays, phase 14 deploys each to the type's machines at the site
through `goatbuilder deploy`, and a listed service with no component, group,
pin or play is refused before any phase (GB-384), as `join-node` does.

#### Fixed: teardown clears a stored service-identity token its control plane no longer authenticates

`goatbuilder teardown` and `ops/scripts/goat-teardown.sh` now walk the
service-identity mint of standup phase 12, under `--services` too. Each stored
token is listed as live, stale or not verified against the standing control
plane. A stale one (rejected while the bootstrap token works, and its service
user holds no token there) is cleared where the mint wrote it: the value
store's entry, or the reference or export the mint appended to
`.envrc.local.d`. A 1Password item, the bootstrap token and any line the mint
did not write are never touched. A copy that cannot be cleared fails the step
(GB-447). A live token stays with the NetBird account, which a teardown keeps.

`--mint` over a stale token in a value store (env-file, sops, git-crypt) now
stores the new token. Before, the store kept the old value and the next run
failed with GB-445.

#### Changed: join-node refuses a network-jump machine whose herd_connector_image is unset

A type file can name `inputs`, values of the site's configuration a machine of
the type needs before it is changed. network-jump names `herd_connector_image`:
a machine with it unset, or set to the role's placeholder `PENDING`, is refused
before any phase (GB-414) by `join-node` (a dry run too) and by a `standup` run
that reaches phase 14, instead of failing in phase 13 after the machine was
changed. `doctor --target` shows the input (#1345).

#### Added: join-node --ack, and a service that needs one is refused before any phase

A service a target type lists whose rollout is not cleanly reversible (its
rollback is `none` or `restore-required`, ADR 1211) needs a name that accepts
the risk. `join-node --ack <name>` and `standup --ack <name>` pass it to that
service's deploy, which records it in the ledger row. A run without it is now
refused before its first phase (GB-421); before, it stopped at the service's
phase after the machine had changed.

#### GB-384 says how to opt in when a type lists an opt-in service

A target type whose `services:` names an opt-in component, on a goatnet that does
not list it under `opt_in:`, is refused before any phase with GB-384. Its help
now names that cause and its fix: list the component under the goatnet's
`opt_in:` in `ops/pins/fleet-pins.yaml`, then run `goatbuilder pins`.

#### Added: a target type's plays may be in another repository, at a pinned commit

A type file may declare `source:` with `repository` and `commit` (a full
commit), and mark its plays there `from: source`, each a path inside the
repository. `join-node` and `standup` fetch that commit with your own git access
before their first phase, hold the copy to it on every run, and run the plays
with goatcore's roles first; nothing of it is put in the checkout. A source that
cannot be reached, is not exactly the commit, has no such play, or carries a role
goatcore has is refused before any phase (GB-420). A play from a component's or a
type's source now reads the checkout's `group_vars` and `host_vars`; before, it
read neither.

#### Changed: the warrant registry gate counts a grant from a host site's group, and feed delivery is required of no pair

`ops/ci/check-warrant-registry.py` reads a rule source written `HOST:<GROUP>`
as the host site's `<GROUP>`, so a port set whose `required_by` names the plain
pair is met by such a grant (#1486). The `feed-delivery` port set (UDP 7005)
stays in the vocabulary and is no longer required of any pair: a deployment
grants it by a rule when it delivers feeds (#1522).

### For someone contributing

#### Added: the deploy-play check reads the other public repositories' plays (gate J28)

`ops/goatbuilder/deploy-plays.yaml` declares the other public repositories with
deploy plays (`repositories:`, today goatstuff and goatrodeo), each by its URL and
a full commit, with its own `unreached:` and `owed:`.
`ops/ci/check-deploy-plays-reached.py` reads their `ops/ansible/*-deploy.yml`
from a checkout at that commit (`--sibling NAME=DIR`, or `--fetch DIR`, which CI
uses). A play there is reached by a component of goatcore's pins whose play is
found in a tree that layers that repository, or whose `source:` names it.
`--strict` also fails on a declared repository that was not read, or a checkout
at another commit. Their 10 unrouted plays are listed as owed: goat-map to J25,
goat-feeds to J24, the rest to J28.

#### Changed: a new deploy play no goatbuilder verb reaches fails CI (gate J28)

`.github/workflows/deploy-play-reach.yml` now runs
`ops/ci/check-deploy-plays-reached.py --strict`. A new `ops/ansible/*-deploy.yml`
fails the job until a verb reaches it (a pins component, a type file's phase, or
goatbuilder's own source) or `ops/goatbuilder/deploy-plays.yaml` lists it. The
list has a new key, `owed:`, for a play a verb should run and none does yet: its
entry names the gate row that will route it, and the report counts owed plays
apart from those listed as rightly unreached. 18 plays are owed today. An entry a
verb now reaches fails too, so the change that routes a play takes it off.

#### Changed: the deploy-play reach check credits another repository's play that goatbuilder runs by name

`ops/ci/check-deploy-plays-reached.py` now counts a play in another public
repository as reached when goatbuilder's own sources run it by name and goatcore
has no play of that name, since a verb runs it from the tree's `ops/ansible/` in
a tree that layers that repository. goatstuff's
`zenoh-synth-vendors-slot-pool-deploy.yml`, which `standup` phase 12 runs, is
reached by this, and its `owed:` entry is removed.

#### Added: four deploy plays listed as unreached with their reason (gate J28)

`ops/goatbuilder/deploy-plays.yaml` now lists four plays no goatbuilder verb
runs, each with why: `e2e-canary-secret-deploy.yml` is a test play the e2e
harness deploys from its own overlay, and `netbird-boot-selfheal-deploy.yml`,
`netbird-client-pin-deploy.yml` and `ntp-health-agent-deploy.yml` each re-run one
role that a play a verb runs already holds. `ops/ci/check-deploy-plays-reached.py`
reports a reason that names a play no verb reaches, or one that does not exist,
so a reason that points to another route cannot outlive that route. 18 gaps
remain.

### To be removed

Nothing.

## 0.8.0 — 2026-11-26

What changed since 0.7.3, the previous release: `goatbuilder deploy` verifies
the goatnet's signed intent, requires a digest on every pin and applies the
release ladder before any host, and its dry run exits 1 when a real run would
refuse; a pins component may ship as a signed release file or bring its play
from another repository at a pinned commit; machine types are read from files,
with two new types, the federation boundary and the network tap; every error
goatbuilder raises carries its catalog code. Some exits change from 2 to 1 by
the contract's meanings; each is listed below.

### For someone deploying

#### Added: phase 14's acceptance can fire its probes on one machine and read the edge's trace from another

For a peering driven from two machines, `acceptance.sh` takes
`FED_ACCEPTANCE_TRACE=deferred`: it fires every probe, reads no edge log,
records the five rows that need the edge's ACL trace as PENDING, and writes the
ids it fired and their window to `<work>/acceptance/ids.json`. A PENDING check
is required and never a pass, so this half exits 3 (INCOMPLETE). On the edge,
`ops/federation/standup/edge_trace_filter.py --ids … --window …` keeps only
the log lines that carry one of those ids, within the window and 5 minutes
either side. `FED_EDGE_TRACE_FILE=<that file>` then decides the pending rows
by id, fires nothing, and refuses a file for other ids or another window.
With neither set, phase 14 runs as before. (#961)

#### Changed: the access-rule cutover has a cut-off mode that only updates existing policies

`ops/ansible/netbird-acl-cutover.yml -e cut_off=true` is for a site cut off
from the others. It updates the access-rule policies the site already has, by
their ids, and never creates or deletes one: NetBird assigns a created
policy's id, so two cut-off sites that each created the same rule would leave
two policies after the heal. A run that would create a policy, reap one
(`reap_orphans=true`), delete the Default policy, or tear down refuses with
GB-295 before it writes anything, naming each policy it would have created and
each id it would have deleted. Disabling the Default policy is an update and
still runs. `netbird-acl-bootstrap.yml`, which standup runs before the
cutover, honours the flag too: a missing group is refused with GB-295, since a
created group's id is NetBird's as well. The flag is the operator's statement;
nothing detects a cut. After the heal, run both at the hub without `cut_off` to
make the creates and deletes. Without `cut_off` both run as before (#708).

#### Added: ops/goatbuilder/c3-measure.sh runs gate row C3's check on a standing goatnet as one command

`ops/goatbuilder/c3-measure.sh --env <goatnet> --out <directory>` runs
`doctor`, `status`, `diff` and `verify` for each component `status` names,
then `ops/goatbuilder/c3-agreement.py`. It changes nothing on a host, in a
ledger or in the goat context; a door the verbs open for it is closed at exit,
and one already open is left open. Each verb is stopped after
`C3_VERB_TIMEOUT` seconds (default 600). It times each verb and keeps the
reports and a `record.json` in the directory, mode 0700, or in a new
directory under `$TMPDIR` when `--out` is missing. Its last line is one
summary that names no host, and shows the goatnet only as `<env>`. It exits
0 when the three verbs agree on every machine, 3 on a disagreement, and 2
when the run is not a measurement, a machine not reached included. A value
shaped like a credential, and the value of an environment variable that
`ops/ci/check-no-live-secret.sh` treats as a live secret, is left out of
`record.json`, the summary line and the kept stderr.

#### Added: a component's play may be in another repository, at a pinned commit

A component of `ops/pins/fleet-pins.yaml` may declare `source:` with
`repository`, `commit` (a full commit) and `play`, in place of
`deploy_playbook`. `goatbuilder deploy` and `ops/scripts/deploy-component.sh`
fetch that commit with your own git access, hold the copy to it on every run, and
run its play; nothing of it is put in the checkout. A source that cannot be
reached, is not exactly the commit, has no such play, or carries a role goatcore
has is refused before any host (GB-385). The script needs goatbuilder on PATH, or
`GOATBUILDER_BIN`.

#### Fixed: the stack's watcher no longer starts a joiner's old Postgres during its re-initialisation

A joiner whose existing Postgres cluster has another encoding than its
founder's is refused by `site-bootstrap.yml` (the play `goatbuilder join-node`
and `standup` run at phase 13 and 6), which says to stop the stack, remove the
`pgdata-a` volume and re-run. While the stack was stopped,
`mgmt-host-compose-watch` started the old `postgres-a` again within 30 s. The
watcher now honours a pause file, `/run/mgmt-host-compose-watch.paused`: while
it exists it revives nothing, logs that it is paused, and reports
`compose_watch_paused` 1. The refusal says to pause it first with the reason
`postgres-reinit`, and the re-run clears that pause, and only that one, once the
cluster has the founder's encoding (#1128).

#### Fixed: the stack's watcher starts only after a deploy has brought the stack up, and is paused during it

`mgmt-host.yml`, which `site-bootstrap.yml` runs in `join-node`'s phase 13 and
`standup`'s phase 5, installed and started `mgmt-host-compose-watch` before it
wrote the new compose files and ran `up -d`: a play's roles run before its
tasks. On a joiner's re-initialisation the watcher then started the old
`postgres-a` from the old compose file on the emptied volume, so Postgres
initialised without the founder's encoding. The watcher now starts after the
stack is up, and the deploy pauses it from its first step to its last
(`/run/mgmt-host-compose-watch.paused`, reason `mgmt-host-deploy`, kept if
another pause is set). A deploy that fails in between keeps the pause and says
so, with the command to clear it, and the new alert `ComposeWatchPaused` fires
when a pause lasts over 30 minutes. A reboot clears it (#1172).

#### Fixed: deploy applies the release ladder (GB-373) as deploy-component.sh does

`goatbuilder deploy`, dry run and real, now judges every member group's
declared digest against the release ladder (ADR 1120) before the secrets, the
transport or any host, with `ops/release/ladder_gate.py`, the module
`deploy-component.sh` calls. It refuses in the script's words when the rung
below pins another digest, or when no rung below pins the component at all
(fail-closed), and passes the lowest rung, a goatnet that is not a live rung,
and an open hotfix record. When the rung below pins the digest, a real run reads
that rung's ledgers (`--verify-only`) and refuses unless it converged; a dry
run names that read. Before, a dry run said it would deploy where the script
refused, and a real run met only `ansible-preflight.sh`'s gate for direct
plays, which does not read the rung below's ledgers.

New flags `--skip-rung --reason "<why>"`, with `--ack "<operator>"`, take the
recorded exception: the gate refuses either half alone, and the reason and the
ack go into the deploy ledger row (`ladder_skip`). `--reason` without
`--skip-rung` is refused. A gate that cannot run refuses. `--verify-only` is not
judged, and `release --dry-run` is not judged either, as `rc.sh`'s dry run runs
no deploy (#1187).

#### Changed: `deploy --dry-run` runs every check that touches no host, and exits 1 when a real run would refuse

A deploy dry run, with `goatbuilder deploy` or `deploy-component.sh`, now runs
the fresh-source check and the secrets gate as a real run does. Each refusal is
a failed row, the whole plan is still printed, and the run exits 1 (refused).
A release-ladder refusal, which ended a dry run before its plan, is reported the
same way. Before, a dry run ended `ok`, exit 0, on a tree whose pin had been
edited and with a required secret unset. A dry run now fetches the trunk
(`--offline` judges against the cached one).

Deploy itself refuses a pin with no `@sha256:` digest, before any host, in a real
run and a dry run on both avenues (new code GB-382). The pin is the pins.yml
value as YAML reads it, so a digest in a trailing comment does not count, and
the digest must be exactly 64 lowercase hex characters. `verify` and
`--verify-only` are unchanged.

`goatbuilder deploy` no longer opens a goatnet's door before refusing a run for
an unset secret; `deploy-component.sh` already refused first.

#### Changed: deploy verifies the goatnet's signed intent before any host

`goatbuilder deploy` and `deploy-component.sh` verify the goatnet's signed
intent from the checkout, with no network, before any host is touched: the
intent is there, its `content_hash` is its body's, its signature verifies
against the committed public key of its CA, it is what the tree renders, and
each member group's `pins.yml` is what the pins table renders. These are the
checks `goatbuilder pins --check` makes, for this one goatnet. One that does not
hold is refused (new code GB-383, exit 1); a dry run reports it after the whole
plan. `--verify-only` is not judged.

**A goatnet whose intent was never signed, or whose pins moved without signing
again, can no longer be deployed with either tool** until its intent is signed
and committed. `deploy-component.sh` needs the Python module `jsonschema`
beside PyYAML, as `ops/pins/generate-pins.py` does. The public key is read from
the checkout, so this check proves the pins are what that key signed, and not
that the checkout's key is the right one.

`ops/pins/generate-pins.py --check --goatnet <name>` is the script's half.

#### Added: `doctor --target <type> --site <site>` checks a site's machines of one type against its file

`goatbuilder doctor --target <type> --site <site>` (and `--node <machine>` for
one) reads the type's file and the checkout's inventory: the platform family
each machine of the type declares, accepted or refused as `join-node` would
(GB-376), and whether the type's plays are in this tree. It reaches no host and
changes nothing. The machine's end state (OS version, encryption, chrony before
docker and the rest of the list in docs/design/goatbuilder-build-targets.md
section 3.5) is a row that says it is not checked yet.

#### Changed: `goatbuilder endstate` grades pgBackRest active from its acceptance rows, and the unused sidecar is removed

pgBackRest runs inside the database container, and nothing ran the
`pgbackrest-runner` sidecar. `goatbuilder endstate` used to grade pgBackRest
active when that sidecar container was running. A service with no container of
its own is now active only when its acceptance rows pass (pgBackRest's stanza
`info`). It is FAIL when one fails, and UNKNOWN when none ran. An empty
container list is never read as running.

To take it off a host, deploy the pgbackrest role; it removes the retired sidecar
there: the container, running or stopped, the overlay
`docker-compose.pgbackrest.yml`, and the `PGBACKREST_IMAGE` line in `.env`. The
bind-mounted repository is not touched. Before that, the role
stops and names any file in the repository, log or spool directory that the
database user does not own. A pgbackrest command run as root, as the sidecar did
when exec'd into, leaves such files, and backups and restore then fail. The
role changes no ownership itself.

#### Fixed: the errors the rest of goatbuilder raises carry their catalog code

Sixty-four more errors had no catalog code, so a log of a run that met one
(stderr not a terminal, no explanation page) showed only `goatbuilder: <text>`.
Each now prints its code. They use existing codes where one fits: a file
goatbuilder reads or writes GB-254 (a pins file, a run record, the survey page,
teardown.yaml), a program that could not be started GB-320 (bash, ansible, ssh,
git, go, a checkout's script), the mock converger's fixture GB-024, the config
GB-025, a plan file that is not JSON GB-052, a missing deploy playbook GB-005,
a component block fleet-pins.yaml lacks GB-257, the assembled tree's marker
GB-259, a release graduation that printed no record GB-020, a git command
`doctor` runs that failed GB-258, an internal error GB-322, and a mutation
without a terminal GB-008. One is new: GB-326, a file of the checkout that is
not YAML (fleet-pins.yaml, doors.yaml, a role's deploy-history.yml,
teardown.yaml).

Five checks inside `goatbuilder federate` now carry a code: phase 1's and the slot
recheck's exit disagreeing with its result GB-315, phase 1 writing no results and
an edge result naming the wrong side GB-321, and an imported edge result that
changed while it was read GB-277.

Eighty-four more errors were a file, program or JSON/YAML error passed up as it
came, with no code. Each now carries one: a file that cannot be read or written
GB-254 (it names the file), a value that cannot be written as JSON or YAML
GB-322, a program that could not be started GB-320, fleet-pins.yaml that is not
YAML GB-326, a mock fixture's pins GB-024, and the end-state grader's output
GB-066. By file, under `crates/goatbuilder/src/`: converger.rs 10,
doctor.rs 2, endstate.rs 1, fastlane.rs 1, federate/backout.rs 3,
federate/handoff.rs 3, federate/measure.rs 1, federate/peering_files.rs 3,
federate/plan.rs 1, federate/rotation.rs 3, federate/state.rs 1,
federate/status.rs 2, inspect.rs 8, pins.rs 2, promote.rs 2, push.rs 1,
release.rs 5, runs.rs 3, standup.rs 10, survey.rs 2, tutor.rs 13, verbs.rs 7. One that carries GB-322, GB-320 or GB-066 exits 1, where it exited 2 (on
the federation verbs, an internal error already exited 1); the others still
exit 2.

Exit codes, by the contract's meanings (1 refused: a precondition failed; 2
usage: the command line was wrong). Each of these errors exited 2 with no code.
Every place here is on goatbuilder's own error path, where an uncoded error exits
2; none is on the federation verbs' path, where it exits 1. One that now carries
GB-020 (`release`), GB-025 (`validate` and every verb that loads the config: it
does not match the typed model, or does not convert to JSON), GB-258 (`doctor`'s
git, whose error every caller reads with a fallback), GB-277, GB-315, GB-320,
GB-321 or GB-322 exits 1, since none is a usage error. The others (GB-005,
GB-008, GB-024, GB-052, GB-254, GB-257, GB-259, GB-326) still exit 2. Every other exit is unchanged.

#### Added: `goatbuilder explain teardown` and `explain federate-backout` answer for each of their steps

The phase catalog now describes `teardown` and `federate backout`.
`goatbuilder explain teardown` lists the standup phases teardown takes down,
in reverse (2, 5, 6, 7, 8, 9, 10, 12, 14), and `explain teardown 12` says
which of the phase's steps come down, which are kept, and which a teardown
refuses because reversing them destroys data or reaches another site.
`goatbuilder explain federate-backout` lists the back-out's seven steps
(survey, confirm, remove, recheck, core, directory, record) and answers for
each. Tests hold the entries to what each verb walks, so a new step cannot
ship without one. Nothing a run does changes.

#### Fixed: a failed step's row prints its own catalog code

When a step stopped a run, its `failed` row named the phase and the exit
code but no catalog code. A drill log that kept the terminal output then
held an error without a code whenever the interpretation under it named
none, or named only another tool's code (X-ACCEPT-001 at phase 14). Each
row now prints its code: GB-183 for a `federate` phase, and five new codes:
GB-331 for a `standup` phase, GB-332 for a `join-node` phase, GB-333 for
standup's image pull, GB-334 for an observability leg and GB-335 for a
`teardown` stop. No exit code changes.

#### Fixed: `fastlane` reads and pins an image under the owner its fleet ref names

A component whose image another organisation builds is pinned as an absolute
`ghcr.io/<owner>/<name>` ref. `goatbuilder fastlane` looked it up under this
checkout's own owner, and would have pinned it there. It now reads and pins it
under the owner the ref names, as `ops/scripts/fastlane.sh` does.

#### Changed: phase 6 composes the agreement only with the peering's declared partner

Phase 6 now tells `compose` which two parties the agreement is between: us
and the peering's declared partner (`FED_COUNTERPARTY_ID`, from
`goatbuilder.yaml`). A counterparty package of any other party is refused
(GB-191) and no agreement is written, even when the keyring binds that party's
key, as a keyring shared by several peerings can. Only the two parties' keyring
lines are passed to compose. `goat federate compose` takes the parties as
`--party <sovereign_id>`, once or twice; without it, compose behaves as before.

#### Added: a two-driver peering's phase 2 runs on the edge driver and the controller

A peering declared `drivers: two` used to stop at phase 2's hand-off with
nothing to run on the other side. Now the edge driver runs the hand-off's
command, `goatbuilder federate <peering> --side edge --from 2 --to 2
--expect-commit <commit>`. It makes the federation interface on the edge and
prints the way back with a confirm code. The result holds the interface's
public key, and no private key leaves the edge. On the controller,
`goatbuilder federate import <peering> 2 <file> --sha256 <code>` takes it in,
and `--from 2` runs the controller's half: the SPIRE bundle export on the
SPIRE server host, which never reaches the edge host. Phase 3's import then
refuses an edge half that measured another interface or another public key
than phase 2's result handed over (GB-114). When there is nothing to compare,
the import says in a row of its own that the key was not checked, and why. A phase 2 that also runs
a forwarder's steps is refused as not built (GB-267), as are the edge's own
leaf keys, which phase 8 still makes on the controller.

#### Added: the `federation-boundary` type

`join-node --class federation-boundary` builds the machine that peers with
another goatnet, on a small computer or a host-class machine. Its phase 13
installs nothing: `goatbuilder federate` makes each peering on it, from an
agreement both sides approve. `standup` builds none.

#### Fixed: a federation verb's fault prints a catalog code

The federation verbs (`goatbuilder federate init|lint|compose|diff|verify|apply`,
on their own or inside a peering run) printed a fault their library raised as
`goatbuilder: <text>` with no code. It now prints the new code GB-338, a
federation verb faulted, under the same message, which names what failed (a
file, a flag, a party). It still exits 1, as before and as `goat federate`
does.

#### Added: a peering's forwarder declares its machine's SSH user, interface and SSH sources

`forwarder:` on a peering in goatbuilder.yaml takes `ansible_user`,
`public_interface` and `ssh_sources`, the forwarder machine's own values.
`goatbuilder federate allocate` renders each declared one into the forwarder
group's `peering-forwarder.yml` (`ansible_user`,
`peering_forwarder_public_interface`, `peering_forwarder_ssh_sources`), so the
forwarder needs no hand-written host file. Peerings on one forwarder that
declare different values are refused (GB-339). A value left out stays where
it was: in your own group_vars file, or the role's default. (#934)

#### Fixed: under goatlite, the doctor and the browser step name the right phase and command

`goatbuilder doctor` says a goatlite's missing secrets file is created by
phase 1 of the standup, the phase whose "create the local secrets store" step
writes it; it said phase 3. The browser step that pauses a LAN standup at
phase 11 names `goatbuilder secrets hint <SITE>_NB_API_TOKEN` as the command
that says where to store the token, instead of the posture script behind it.

#### Fixed: a goatlite standup no longer points at 1Password or goatbuilder.yaml

Phase 6 of a goatlite standup told the learner to copy the bootstrap setup key
to 1Password. It now says to keep the key only until it enrols the first peer,
and only in the goatnet's local secrets store. Phase 1 told a goatlite to
declare `secrets: {store: env-file}` in `ops/goatbuilder/goatbuilder.yaml`, a
file a goatlite does not have; under goatlite it no longer gives that advice.
The full preset's text is unchanged in both places.

#### Changed: an IPsec rotation proves the leaf charon signs with, and checks the strongSwan version

`goatbuilder federate rotate <partner> ipsec-leaf` and `ipsec-ca` now check
more on the edge (`goat-peering-edge`). Before anything moves, the rotation
reads the running charon's version (`swanctl --version --daemon --raw`) and
refuses a strongSwan series it was not tested with, or a version it cannot
read, with GB-341. The tested series are 5.9 and 6.0, in
`peering_edge_rotation_strongswan_tested`; add a series there only after
running the rotation on it. It also refuses a staged leaf on the live leaf's
key (GB-290), and refuses, naming the peering, when another peering on the
edge lacks its certificate, key or CA files (GB-343). Once the new IKE SA is
up, the rotation reloads the credentials from the files alone
(`swanctl --load-creds --clear`), which drops the old certificate that a
plain `--load-creds` keeps listed. The confirm then needs charon to list
exactly one certificate of our id: the live leaf's serial, holding its
private key, on a key other than the old leaf's. Otherwise the old pair is
put back (GB-342), and the message names the serials. `swanctl --list-sas`
names only the identities, which an old and a new leaf share, so the SA alone
never showed which leaf it ran on. The confirm record
`.previous-<id>/confirmed` now also names the serial, both keys' digests and
the strongSwan version. Measured on a real charon, strongSwan 5.9.8 and
6.0.4, with one and with two peerings on the edge.

#### Added: join-node checks a joining site's own copy of the seed play before phase 13 (GB-362)

A site that keeps its own `ops/ansible/<site>-seed-from-peer.yml` has it
checked against the generic `site-seed-from-peer.yml` it was derived from, as
`goatbuilder standup` already did: `goatbuilder join-node` runs
`ops/scripts/check-site-play-current.py` as phase 13's first step at a joiner's
core node. A copy with no `# derived-from:` line, or one made from an older
generic play, stops the run there with GB-362, before any phase-13 play
changes the node. A site with no copy runs as before.

#### Fixed: join-node reads goatnet_founder as Ansible does

`join-node` decided whether a site joins a goatnet by matching the line
`goatnet_founder: false` in the site group's vars.yml. So `False`, `"false"`,
`no` and `off` read as a founder, and a `goatnet_founder` nested under another
key read as the site's own. It now reads the top-level key with Ansible's
booleans, as site-bootstrap does (`goatnet_founder | default(true) | bool`).

#### Fixed: a joiner's join-node needs no OWNER_EMAIL

A joiner's phase 13 passed `-e bootstrap_owner_email="$OWNER_EMAIL"` to its
bootstrap passes. A joiner's account arrives from the founder, so the value
was never used, but a run with no `OWNER_EMAIL` set stopped at phase 13
(unbound variable). A joiner's phase 13 no longer passes it. A founder site's
join-node still does.

#### Fixed: join-node reaches the node at its mesh address from phase 12 on

Phase 14 of `goatbuilder join-node` unmasks the apt timers over ssh. It used
`--address`, the node's LAN address, while every play from phase 12 on already
reached the node at the mesh address phase 10 records. A node whose LAN address
no longer answered after enrolment stopped the run at phase 14. Phase 14 now
takes the node's address from the mesh inventory; `--address` is used only by
phases 1 to 11. Through an env door (`--via door`), which does not reach the
mesh, phase 14 still uses `--address`.

#### Changed: join-node's phase 1 checks the node answers and goes on, so one run goes from phase 1 to 15

Phase 1 of `goatbuilder join-node` used to be a person's step, "reach the box
on the site LAN". Every run stopped there and went on only with `--from 2`.
It is now a check: the node answers over SSH at `--address`, or a phone answers
over USB (`adb get-state`). The run goes on to phase 15 with no operator step.

A box that refuses the login still counts as answering. Before phase 2 seeds
your key, a box that takes only its first-login password refuses every batch
login, and phase 2 proves the login.

A box that does not answer stops the run at phase 1 with GB-314 and the step
for a person. Resume with `--from 1`. So does a Jetson's USB bridge address,
192.168.55.0/24: its sshd answers, but it is reachable only over a direct
USB-C cable. Pass the box's real LAN address.

#### Fixed: join-node's phase 15 runs the acceptance rows against the site's end state

Phase 15 ran `run-acceptance.py` with no `--endstate`. A row for a service the
site declares absent read FAIL and stopped the run. Phase 15 now runs the same
acceptance line as standup: it writes the site's end-state model to the state
directory and passes it with `--endstate`, so such a row reads N/A.

#### Changed: join-node's phase 1 says which case it hit when ssh fails and prints nothing

When `goatbuilder join-node`'s phase 1 reach check gets an ssh failure with
no words, GB-314 now says which case it was: ssh exited with its code and
printed nothing on stderr, or the file its stderr went to was gone before the
check read it. Before, both read only `ssh exited <code>`. The check also reads
ssh's stderr before it stops its own timeout, and the timeout can no longer
remove the run's files. A node that answers, or that fails with ssh's own
words, is reported as before (#1048).

#### Added: join-node refuses a health publisher with no leaf in the site's manifest before any phase runs (GB-364)

A joining site's core node runs each health publisher the end-state model marks
present, with the leaf certificate phase 13 mints from
`ops/enrollment/manifests/<site>-certs.yaml`. A present publisher whose leaf the
manifest did not carry was found only when the staging play or the publisher's
role refused it, partway through phase 13. `goatbuilder join-node` now refuses
the plan before any phase runs, with GB-364, naming the publisher and the
manifest. A publisher the site declares absent needs no leaf.

#### Added: `goatbuilder join-node ... --reseed` seeds a node again after its founder lost the node's slot

A replicating node (class `core` or `phone`) away longer than its founder's
`max_slot_wal_keep_size` allows loses the slot the founder keeps for it, and
from then on receives nothing the founder writes. `goatbuilder join-node <env>
--site <site> --node <node> --class <class> --reseed` copies it again from the
founder in six steps, each one call of `ops/scripts/spock-reseed.py` over the
mesh: the slot is lost (GB-345), the founder has taken the node's own writes
(GB-346), the copy is well under the node's own slot cap (GB-347), the
subscription is dropped and created with no copy and each table copied again
after a local truncate, every table is copied with no slot lost (GB-348), and
every copied table is the same on both by count and digest (GB-349). The
container it reaches is `spock_mesh_postgres_container` (GB-350 when none is
set). Each step is journaled, a rerun starts at the step that stopped, and
`--dry-run` prints the six commands and runs nothing. The verb reads the
founder only; another site that lost its slot for the node is still re-seeded
by hand (docs/design/goatbuilder-hardware-measurement.md, "The re-seed in
goatbuilder").

#### Added: join-node refuses to leave a joiner subscribed over a seed the founder changed since (GB-367)

A joining site's seed carries the founder's data, and its Spock subscriptions
carry only writes made after they exist, so a founder write made between the
seed and the Spock wiring never reached the joiner, and nothing said so. Phase
13 now compares every seed table on the founder and the joiner (row counts and
checksums, read-only) before it wires Spock, and again after, once the
subscriptions from the founder have caught up. A table that differs stops the
run with GB-367, naming the table and its two row counts. Before Spock is
wired, re-seed and resume with `--from 13`.

#### Added: `goatbuilder join-node` runs a single-host joining site's observability stack

At a joining site with no obs host of its own (no `has_obs_host: true`), the
core run's phase 13 now ends with `ops/ansible/obs.yml` on the node: it
deploys Prometheus, Alertmanager and the obs exporters. Grafana is left off
(`grafana_enabled=false`), because its OAuth2 client would be written to the
site's Hydra, a write to the identity store at a second site that gate rows I1
and I4 hold back; the plan names it under "does not run yet" with gate row I3.

The step needs `obs_colocated_site_zones` in the site's group_vars (its site_id
mapped to its DNS zone) and `<SITE>_POSTGRES_EXPORTER_PASS` in the environment.
Without the declaration the step is a SKIP that names it, and the four
services are named under "does not run yet". `obs.yml` itself no longer asks
for Grafana's two secrets when the site sets `grafana_enabled: false`.

#### Added: `goatbuilder join-node` gives a joining site its secrets in phase 3

A joining site's core node used to need its secrets written by hand before
phase 13. Phase 3 now runs `ops/scripts/join-site-secrets.py`. The values
every site of a goatnet shares (NetBird's datastore key, the replicator, the
relay secret, Ory's network id, the Kratos cipher and the Hydra system secret,
the lines of `newsite-secrets.sh` marked `cluster`) are taken from the
founder's: as a reference to the founder's entry under a store of references,
or as the founder's value under a store of values. `newsite-secrets.sh` then
mints the site's own values, and each shared value is compared with the
founder's by digest, printing names only. Nothing is overwritten: a joiner
value that differs is refused and kept (GB-353), a founder value that is
missing or does not resolve is refused (GB-352), and under the `env` store a
joiner name that is not exported is refused (GB-354). `newsite-secrets.sh
--cluster-json` lists the shared names.

#### Fixed: join-node refuses a joining site whose data router and health publishers would name its Zenoh stack differently (GB-361)

`zenoh_stack` names a site's data router directories, its container and its
network. The router's role defaults it to `<site_id>-zenoh`, while each health
publisher's role defaults it to `goat-zenoh` (fabric-crawler requires it), and
Ansible gives each role only its own defaults. So a joining site whose
group_vars set no `zenoh_stack` got a router under one name and publishers that
looked for another. `goatbuilder join-node` now refuses such a site before any
phase runs, with GB-361, naming each publisher and the value it would read, and
the line to add: `zenoh_stack: <site_id>-zenoh` in `group_vars/<site>_hosts/`.
A site that sets it runs as before.

#### Fixed: a joining site provisions no bootstrap administrator of its own

`join-node` phase 13 runs `ory-deploy.yml` at a joining site, and the ory role
created a Kratos identity, with a generated password, for each `site_admins`
entry that site's Kratos did not yet hold. A joiner's identities arrive from its
founder by replication, so that gave each administrator a second identity at the
joiner. The role now runs its bootstrap-admin tasks only at a founder site:
`goatnet_founder` unset or true, read as site-bootstrap reads it. A founder's
run is unchanged.

#### Fixed: standup's and tutor's last uncoded errors, and pins' schema refusals, carry a code

Eight places in `goatbuilder standup` and `goatbuilder tutor` passed a system
error up with no catalog code, so a log of a run that met one showed no
code. A phase log that could not be opened for both of a phase's streams now
prints GB-254 and names the log. A tutor workspace whose fixture directory
could not be listed prints GB-254 and names the directory. Both still exit 2.
A failed wait for a phase, image pull or observability leg that standup
started now prints GB-322 and exits 1, as every GB-322 does, where it exited 2.

`goatbuilder pins`, and the verbs that run its check (`release`, the
preflight, the fast lane), refused a pins file that broke the pins schema with
no catalog code. Each of those refusals now carries the new code GB-365 and
names the file and the rule. It still exits 2. An unmigrated-pins list that
cannot be read now prints GB-254 and names the file, still exit 2.

#### Fixed: the last goatbuilder errors with no catalog code carry one

The last eight places in goatbuilder's source that raised an error with no
catalog code now raise one, so a log of a run that met one shows the code. The
federation verbs' context flags (`--context-dir`, `--cert`, `--ca-roots`,
`--context`, `--profile-dir`) and `--over-ssh` given to `goatbuilder federate
plan` or to a peering run print GB-239. `goatbuilder federate allocate
<peering>` naming a peering the config does not declare prints a new code,
GB-359. Both still exit 2. A key rotation's working files that cannot be
written print GB-254, still exit 2. A grown config that cannot be written as
YAML prints GB-322 and now exits 1, as every GB-322 does, where it exited 2:
a script that checks `goatbuilder grow`'s exit code sees the change. The check that holds the source to its list of uncoded errors now has
an empty list (#1093).

#### Changed: a checkout file that is not well formed is refused with GB-329, exit 1

A YAML file goatbuilder reads from the checkout that does not parse (a pin
table, the ladder, a record, a workflow), and an intent schema
(`ops/consistency/schema/intent-v1.schema.json`) that is not JSON or does not
compile, now stop with GB-329, "a file goatbuilder reads from the checkout is
not well formed", and exit 1: refused, a precondition failed. The message names
the file and the parser's reason.

#### Compatibility for scripts

- A YAML file that does not parse, and a schema that does not compile, were
  GB-254, "cannot be read or written", with exit 2. They are now GB-329 with
  exit 1.
- An intent schema that is not JSON had no code and exited 2. It is now
  GB-329 with exit 1.

A script that tests for exit 2, or matches GB-254, after one of these sees
exit 1 and GB-329. A file that is missing or cannot be read stays GB-254 (#929).

#### Added: the `network-tap` type; a tap states its mode, and inline is shown fail-closed

`ops/goatbuilder/targets/network-tap.yaml` is the network tap's type. A machine
of it declares `tap:` in its host_vars: `mode: listen` (fail-open, with its
`source`) or `mode: inline` (fail-closed: the link is down whenever the machine
is), its `ports` and its `management` interface. There is no default, and
`join-node` and `doctor --target` refuse a machine with none or a wrong one
(GB-380), as they refuse `tap:` set in more than one host_vars file. Both print
`inline, fail-closed` on an inline tap. The type requires an encrypted root,
which `doctor --target` reads from the checkout only, so it reports it UNKNOWN,
not as a pass.

`join-node` phase 13 installs goatrope, the tap's installer, as a release
component where `ops/pins/fleet-pins.yaml` pins it for the tap's group; phase 3
runs `goatbuilder deploy --dry-run` for it before anything on the machine
changes, so every check deploy makes before a host applies, and what deploy
would refuse is not installed. Where there is
no pin, phase 13 is a declared skip that says why. goatrope has no release yet,
so a machine joined as `network-tap` today is not a working tap.

#### Added: `peerings[].package` names a peering's federation package version; v1 runs, v2 is refused for now

A peering in `goatbuilder.yaml` may now declare `package: v1` or `package: v2`
(ADR 1242). Absent, it is v1, as every peering has run until now, and any other
value is refused by `goatbuilder validate`. v2 adds the announcement of a next
CA, so a CA can rotate without a gap; both parties select it in reviewed
configuration before either emits it. This release does not run v2 yet, so
`goatbuilder validate` refuses `package: v2` with GB-025 ("package v2 is not yet
supported by this goatbuilder") rather than quietly run the peering as v1.

#### Fixed: join-node refuses before phase 1 when a phase would read an unset variable (GB-369)

A phase whose command expands a variable that is not set, such as a founder's
`OWNER_EMAIL` in phase 13, stopped on bash's own `unbound variable` partway
through the node, and goatbuilder said only "No known error in its output".
join-node now checks every phase it will run before the first one and
refuses with GB-369, naming the phase and each variable. `goatbuilder explain`
and a failed phase's `interpreted` row name bash's line GB-369 too.

#### Changed: a member pin deviation names the goatnet value it overrides, or `goatbuilder pins` refuses (GB-357, GB-358)

A host group's own deviation in `ops/pins/fleet-pins.yaml` used to keep winning
after its goatnet moved, for example to a hotfix, and that group silently kept
the old image (ADR 1256). A member deviation with a `value:` now carries
`over:`, the value its goatnet resolves the component to without it: a ref,
`absent` or `none`.

**What refuses after you move your goatcore pin.** `goatbuilder pins`,
`ops/pins/generate-pins.py` and `ops/pins/report.py` stop with:

- **GB-358**, for each member value deviation with no `over:`. The message
  prints the line to paste, for example:
  `over: "ghcr.io/example/signal-server@sha256:<the goatnet's value>"`.
  Paste it under that member deviation to keep the member's pin, or delete the
  deviation so the member takes the goatnet's value.
- **GB-357**, when `over:` no longer matches because the goatnet's value changed.
  Delete the deviation to take the new value, or set the printed `over:` line to
  keep the member's pin deliberately.

An `absent: true` member and a goatnet-scope deviation need no `over:`, and
`over:` on either is refused. A member deviation that pins its goatnet's own
value prints a warning. Nothing stamps `over:` for you: deciding each one is
the point. `graduate.py hotfix` now names the members a hotfix would miss.

#### Fixed: the preflight's refusal of an unresolved secret reference has its own code, GB-368

When `ops/scripts/ansible-preflight.sh` finds a variable whose value is still
an `op://`, `bao://` or `bw://` reference, it refuses with GB-368 and names the
variable. `goatbuilder explain` and a failed phase's `interpreted` row used to
read that refusal as X-ANSIBLE-005, the stale-checkout refusal, and suggest a
`git pull`; they now say to run the command through `ops/scripts/with-secrets`,
or to unset a variable the play does not need.

#### Added: a pins component may ship as a release file (`artifact_type: release`)

`ops/pins/fleet-pins.yaml` takes a component that ships as a file, not an image
(gate J23). It declares `artifact_type: release` and a `release:` mapping: the
release's checksums file, the file for each architecture (`amd64`, `arm64`) and
the signer its signature or attestation must name. Its pin is
`<owner>/<repository>@<tag>@sha256:<digest of the checksums file>`. `goatbuilder
pins` checks the declaration and every pin (GB-365). Nothing changes for an
image component.

#### Added: `deploy`, `verify` and `rollback` work on a release component

A component that ships as a file (`artifact_type: release`) is fetched and
verified on the operator's machine before any host is touched: the checksums
file's digest, its signature by the declared workflow at the pin's tag, and each
architecture's file (GB-381). `goatbuilder deploy` and
`ops/scripts/deploy-component.sh` then install the host's own architecture's
file with the `release-file` role, and refuse in the same words. The script
needs goatbuilder on PATH, or `GOATBUILDER_BIN`.

`deploy --dry-run` fetches and verifies too, prints the whole plan and exits 1
when a real run would refuse. `verify` also reads the file each host runs and
requires the pin's. `rollback` switches every host of one goatnet back to the
file it ran before, with no fetch, one step (GB-379 for more). Verified files
are kept under the state directory; `GOATBUILDER_RELEASE_MIRROR` names a
directory to read instead of GitHub.

A deploy that follows a rollback to the same ref now writes its own ledger row,
for an image component too. Before, the host kept reading as rolled back.
`status`, `diff` and `survey` now list release components.

#### Added: `promote` and `fastlane` take a release component

`promote open`, `promote hotfix` and `fastlane` take a release component
(`artifact_type: release`) at its whole pin,
`<owner>/<repository>@<tag>@sha256:<digest>`, and refuse any other ref; a release
pin is refused for an image component. `promote check` refuses an open record or
a graduation-set member of the wrong kind. `fastlane` fetches and verifies the
release before it moves anything (GB-381).

A file has no container, so a `runtime-health` gate cannot be captured for one:
`promote graduate` says so, and passes it only with `--override-runtime-health
"<reason>" --ack "<name>"`, recorded on the record. `graduate.py` and
`fastlane.sh` do the same, in the same words.

#### Changed: a release component's `release.signer` is a workflow with no ref, and its tag may hold a slash

A release component's `release.signer` is the workflow that signs its
releases, `https://github.com/<owner>/<repository>/.github/workflows/<file>.yml`,
with no ref: the pin's tag is its ref, so one declaration serves every pin.
`goatbuilder pins` and `goat_consistency.resolve` refuse any other shape
(GB-365). A pin's tag may hold a slash (`tool/v1.2.0`). A release pin's
repository must be its signer's repository, compared without regard to case,
and each file name in `release:` is one segment of `[A-Za-z0-9._+-]`, as the
role on the host requires.

#### Fixed: a run record's probe log names only the variables the run reads

join-node, standup, deploy and doctor ask the secrets posture which of their
variables are available. That probe printed the name of every variable with a
value on the machine (never a value), and a run keeps each probe's output, so
every run record's `logs/NNN-probe.log` listed every environment variable's
name. The probe now asks for the variables the verb reads and answers for
those only. `goatbuilder secrets available NAME…` takes names the same way;
with none it still lists every name, for your own terminal.

#### Changed: a site's own seed play must say which generic play it was made from

A deployment may keep its own `ops/ansible/<site>-seed-from-peer.yml`, which
`goatbuilder standup` runs at phase 6 in place of the generic
`site-seed-from-peer.yml`. A copy made from an older generic play missed every
fix made to it since, and nothing said so. Such a copy now starts with
`# derived-from: site-seed-from-peer.yml sha256:<digest>`, the digest of the
generic play it was made from. Right before running it, standup checks that
digest against the current generic play (`ops/scripts/check-site-play-current.py`)
and refuses a copy with no such line, or made from an older version, with
GB-362. The message prints the digest to set once the copy is brought up to
date. A site with no copy, or whose file imports the generic play, is not
affected. An existing copy needs the line before its next standup run (#1129).

#### Fixed: a standup play limited to the founder is refused when its limit selects no host, instead of passing

Six standup plays run on the site's first management host alone, limited
with `-l 'mgmt-<site>-01*'`: SPIRE, the LAN service surface, the LAN TLS
routes, the dashboard, the portal and grant-keyd. When the site's founder was
named otherwise and another inventory host matched the pattern, ansible
skipped the play and exited 0, so the phase passed having done nothing. Each
of those commands now checks first that a host of `<site>_hosts` in the two
management inventories matches the limit, and refuses with GB-355, naming the
pattern, the group and the inventories, when none does. `goatbuilder standup`
and `ops/scripts/goat-standup.sh` run the same check. The naming rule is
unchanged.

#### Changed: standup passes secrets through the environment, not the command line

A standup phase that needs the Postgres superuser password, the NetBird
datastore key, the pgBackRest cipher pass, the relay secret or the Cloudflare
token now gives the play `-e 'name={{ lookup("env", "<SITE>_NAME") }}'`, as
`join-node` already did. Before, the shell expanded `$(printenv <SITE>_NAME)`
into the `ansible-playbook` command, and the phase-7 relay line wrote its
secrets to a temporary vars file. The play now reads each value from its own
environment, so the same variables must be set as before. A phase whose
`lookup("env", ...)` names an empty variable is refused before it runs, naming
the variable, as an empty `$(printenv ...)` was. `goat-standup.sh` prints the
same lines. A dry run shows the new form, and the recorded fixture plans are
regenerated.

#### Fixed: a standup phase that would read an unset variable refuses before it runs (GB-369)

A standup phase line with no bootstrap administrator declared carries
`"$OWNER_EMAIL"`. With it unset, the phase stopped on bash's own
`unbound variable`. `ops/scripts/standup-phase-run`, which runs every standup
phase for both drivers, now checks each variable the line expands, after it
loads the secrets store, and refuses with GB-369, naming each one, before the
phase runs (#1176).

#### Added: status and verify say each machine's state as data in -o json

Every `status` and `verify` document in `-o json` now carries `machines`: one
entry per graded machine row, with its `environment`, `host`, `component`,
`state` (`converged`, `pending` or `unknown`), a `reason` from a closed set
(`declared`, `unfinished`, `other-ref`, `no-record`, `other-image`,
`served-off`, `unreachable`, `no-answer`, `unreadable`) and `check`, the row it
grades. The list is empty when nothing was graded, and no other verb's document
carries it. A script no longer has to read the first word of a row's `detail`
to tell a machine that has not converged from one that could not be read. The
`checks` rows, the text pages and the exit codes are unchanged.

#### Added: `doctor --target network-tap --live` checks a tap's end state on the machine; `status` prints its mode

`goatbuilder doctor --target network-tap --site <site> --live` reads each tap
over Ansible, changes nothing, and holds it to its declared mode: no address on
a tap port or the bridge, nothing that sends, management and the default route
on the third interface, the bridge (inline) or the dropped egress (listen),
receive offloads and Energy-Efficient Ethernet off, the recorder on a port, no
port that boot waits for, a hardware watchdog, and an encrypted root. A fact that
cannot be read is unknown, which fails. Without `--live` no machine is reached.

`goatbuilder status` prints each tap's mode, `inline, fail-closed` or `listen,
fail-open`, from the checkout.

#### Added: `join-node` and `standup` read each machine type from a file, and a private overlay can add its own types

What a machine of each type (`core`, `obs`, `breakglass`, `network-jump`,
`phone`) converges as is now a data file in `ops/goatbuilder/targets/`, and the
kinds of hardware a type accepts are files in `ops/goatbuilder/families/`
(ADR 1257). Every plan is unchanged. A checkout without those directories uses
the files in goatbuilder; one that has them reads only its own. A private overlay adds types and families in
`ops/goatbuilder/overlay/`, with no public change. The format is in
`ops/goatbuilder/targets/README.md`.

New refusals, each before any phase: a type or family file that is not valid,
an unknown field included (GB-374); a platform family with no file (GB-375); a
machine whose declared `platform_family` its type does not accept (GB-376); and,
for a run, a play of the type that is not in the tree, with the repository it
comes from (GB-377). In an assembled tree, a file in `targets/` or `families/`
that is not the tree's goatcore's own is refused (GB-378): an overlay only adds.
A machine's `platform_family` is read as Ansible resolves it; one that declares
none is not checked. The list of known classes in GB-247's message is now in alphabetical
order.

#### Fixed: `teardown` says what each host had, stops the LAN surfaces, and names a refused stop's cause

Each stop of `goatbuilder teardown` and `ops/scripts/goat-teardown.sh` now
asks the host whether the component is there at all: a compose project's
file or containers, a service's containers, a systemd unit. A component that
was never deployed on the host, such as a phase-12 service after a standup
paused at the browser step (phase 11), is reported as "nothing to stop" and
writes no `teardown.jsonl` row; before, each such stop wrote a row for a
service that had never run. The run ends with how many stops took a
component down and how many found nothing on the host.

`teardown --services` now also stops the LAN name server (`lan-dns`), the
LAN Traefik and the SPIRE agent, which it left running on a goatlite. STUN
(the coturn unit) is still left running, and says so.

A stop that fails names the catalogued error its output carries, in its
failure row, an `interpreted` row and the cause column of
`teardown-<site>-timings.tsv`. The playbook preflight's refusal of a stale
checkout is X-ANSIBLE-005, with the `git pull --ff-only` that fixes it; it
was recorded as "uncatalogued". GB-021, fastlane's refusal, no longer
matches every line containing "REFUSE —", so other tools' refusals are not
read as a fastlane refusal.

#### Added: a target type lists its services, and `deploy --node` deploys to one machine of a group

A type file may list `services:`, components of `ops/pins/fleet-pins.yaml`.
`join-node` phase 13 deploys each to the machine it joins, and
`doctor --target --live` reads each back. One the pins cannot supply is refused
before any phase (GB-384). No shipped type lists one yet.

`goatbuilder deploy --group <group> --node <machine>` and
`deploy-component.sh --group <group> --node <machine>` play on, and read back,
that machine alone, so a neighbour that is down does not stop it. The name must
be one host of the group in `inventory/mgmt-hosts.ini`; a group's name or a
host of another group is refused before any door opens or play runs.

The rollout preflight now grades a release component's declared `pin-revert` as
one; it read as not revertible, so every deploy of one asked for `--ack`.

#### Fixed: goatbuilder update trusts the release signers it declares, so a repository move no longer strands an install

`goatbuilder update` used to trust only the repository that built the running
binary, or the one a checkout's `repo.release_source` named instead. A binary
built before the repository move therefore refused every later release.
From this release, goatbuilder carries a list of the release signers it
trusts, and checks a release against each of them. A checkout's
`repo.release_source` (else `repo.source`) is trusted beside that list,
never instead of it, and
an update run outside a checkout no longer stops with GB-078. A signature
must also name the signer's reusable release workflow at the release's tag
as its certificate's subject, and, when the certificate carries them, its
GitHub workflow repository, ref and name: the fields a cosign reinstall line
pins. With `repo.release_source` omitted, `repo.source` is the addition, as
before. When no signer
matches, GB-261 names each signer it checked and why each one refused. When
the signer changes in future, one release first trusts both the old signer and
the new one (ADR 1252). An install from before the move still needs one
reinstall: see GB-074. (#1036)

### For someone contributing

#### Designed: platform families and build target types for every machine kind, before 1.0

ADR 1257 (Proposed) and `docs/design/goatbuilder-build-targets.md` declare two
things as data:

- platform families, which hold hardware and its preparation, and where the
  golden path lives; a model joins a family;
- target types, a machine's role with its plays and acceptance, read by
  `standup`, `join-node` and the image tooling. The types are core, obs,
  break-glass, the network-gear jump box, octo-pod, the Billie node, the
  vendor gateway, first-bite, the network tap, the federation and simple boundaries,
  goat-processors and the phone.

A Billie node runs the sensor kit's relays for the sensors declared on it. A
site's network gear is not built by goatbuilder; it is reached only through the
network-gear jump box. The design also covers `goatbuilder doctor --target
<type>`, which checks a host's end state however it was installed,
`goatbuilder image <model>` as an optional golden path, and standup phase 11
without a manual step.

The network tap declares its mode: listen, which fails open, or inline, where
the link is down whenever the machine is. Both are supported.
Services are not types: `goatbuilder deploy` places them, and a new `release`
artifact type covers the ones that ship as files. A private overlay can add
types and services.

The 1.0 gate gains group J: one foundation, then five lanes in parallel (host
site, boundary, processing, small computer, services), with a CI-tier row for every type
and hardware-tier rows where there is equipment. Nothing is built yet, and no
command changes in this release.

#### Changed: a changelog entry is committed alone; the Unreleased section is one pointer line

A pull request that adds an entry in `crates/goatbuilder/changelog.d/` no
longer commits its render into `CHANGELOG.md`. The Unreleased section there is
one fixed line, and `changelog.py check` refuses anything else, so merging one
pull request no longer makes every other open one with an entry conflict.
`python3 ops/release/changelog.py show` prints the entries as the next
release will, and the `docs-guards` run puts that in its summary. A pull
request that only adds entry files merges at any base; one that changes
`CHANGELOG.md` itself (a release, or release notes) still has to be on a base
that holds every release (#1033).

#### Changed: the compatibility check is held to goatbuilder/v0.7.3

`ops/ci/check-goatbuilder-compat.sh` now compares each build with
`goatbuilder/v0.7.3`, the last published release: its command surface and its
kept `-o json` documents. The upgrade tests' list pins the four published
binaries of v0.7.2 and v0.7.3 (`crates/goatbuilder/tests/upgrade/releases.sha256`),
and the configuration files of both are kept for gate row A2 with the outcome
each release's published binary gives them.

#### Added: a report of every deploy play no goatbuilder verb reaches (gate J28)

`ops/ci/check-deploy-plays-reached.py` reads every `ops/ansible/*-deploy.yml` and
says how a goatbuilder verb reaches it: a pins component `goatbuilder deploy`
finds, a play a type file names, a play goatbuilder's own source runs, or one
of those plays' imports. A play none of them reaches is a gap, unless
`ops/goatbuilder/deploy-plays.yaml` lists it with its reason. It runs as a
report today and names 22 gaps; it becomes blocking with `--strict` once each
gap has an answer.

#### Changed: the standup and teardown parity gates say at which column two lines differ

`ops/goatbuilder/parity-standup.sh` and `parity-teardown.sh` compare the
script's plan with goatbuilder's. On a difference they printed a `diff` cut at
220 characters, so two long lines that differed further along printed the same.
They now print, for each differing line, its line number, the column of the
first different character, both lengths and the text around that column on
both sides (`ops/goatbuilder/parity-line-diff.py`) (#1181).

### To be removed

Nothing.

## 0.7.3 — 2026-11-17

What changed since 0.7.2, the previous release. `goatbuilder federate directory
ls|show|check` reads the peering directory and says, for a file a peering
cannot fetch, whether the party has not uploaded it or the directory's release
lacks the route. Every error `goatbuilder federate` raises carries its catalog
code, and `explain release` and `explain fastlane` answer for each step.

### For someone deploying

#### Changed: a joining site is declared to run the data router, admit-audit and SPIRE

The end-state catalog declares the data router (zenoh-router) and admit-audit
at every site that replicates, a founder and a joiner alike, since
`goatbuilder join-node` builds both at a joining site's core node. A pin's
`absent: true` or the site's own `admit_audit_enabled: false` still decides.
SPIRE (spire, spire-agent) is declared at every site too. A joining site's own
SPIRE server and trust domain (ADR 1164) is designed, not built, so at a joiner
`goatbuilder endstate` grades it `GAP` and the `join-node` plan lists it under
"does not run yet", each ending "(ADR 1164)" where the other gaps name their
gate row.

#### Added: `goatbuilder explain release` and `explain fastlane` answer for each of their steps

The phase catalog now describes `release`'s eight numbered steps (preflight,
tag, dev pin, dev deploy, dev rows, preprod, soak, prod) and `fastlane`'s
eight (component, graduation set, digest, dry run, move fleet, record the
debt, land, deploy). `goatbuilder explain release` lists them, and
`goatbuilder explain release 6` (or `explain release preprod`) says what the
step does, why, what it changes, how to tell it worked, the command by hand
and what to do when it failed, as `explain` already did for `standup`,
`join-node`, `deploy` and `federate`. A test holds each verb's entries to the
step lines it prints, so a new step cannot ship without one. Nothing a run
does changes.

#### Fixed: acceptance on a derived session learns a partner's challenge from its run stamp

Phase 14's acceptance script, run on a derived session
(`ops/federation/standup/acceptance.sh` with `FED_ACCEPTANCE_ATTEMPT`),
staged only its start time beside its samples, so a partner's rerun soon
after a first run could be judged by the first run's challenge, giving a
false FAIL. Each run now stages a run stamp beside its samples, holding its
challenge and the time it started in one value. A reader learns the
partner's challenge from the stamp and waits for the sample carrying it. It
ignores a stamp that started more than twice `FED_SESSION_WAIT` before its
own start, says so, and keeps waiting for this run's; a stamp it cannot read
is waited for, never taken as missing. The challenge is the one of the stamp
whose sample it found, so a rerun whose first run's sample never arrived is
judged by the rerun's; two runs' stamps on two sets end BLOCKED, never FAIL.
With only an earlier run's sample there, the delivery rows are BLOCKED, say
that an earlier run's sample is what is there, and the run ends open
(exit 3). A partner whose runner stages no stamp is read once a whole
`FED_SESSION_WAIT` has passed with no stamp of its own, since this run's
stamp may still be in flight; once a partner's stamp has been read (a
garbled one included), a sample without one is never learned; an unstamped
sample's row says its run identity is not proven, and a second unstamped
challenge is BLOCKED as two runs.

Limits: a partner's current run is kept when both sides start phase 14
within `FED_SESSION_WAIT` of each other and their clocks agree within
`FED_SESSION_WAIT`, which `goatbuilder federate test <partner> --bilateral`
checks first (GB-268). An earlier run that started less than twice
`FED_SESSION_WAIT` before ours is not told apart, nor is one from a runner
that stages no stamp; its result is still refused (GB-273), so the verdicts
can differ until a rerun, but a stale result never passes. Tested on the
in-process fabric only, not on hosts (#792).

#### Added: `goatbuilder federate directory ls|show|check` reads the peering directory

`goatbuilder federate directory` reads the peering directory (saltlick) and
changes nothing. `ls` lists the directory's release and every party with the
files it hosts; `show <party>` gives each hosted file's size and sha256;
`check <party> --for <counterparty>` checks each file a peering reads and says,
for a missing one, whether the party has not uploaded it (`NOT HOSTED`: the
party runs phase 5) or the directory's release does not serve the route
(`ROUTE MISSING`: its operator moves the directory to a newer release). The
URL is `--url` or `FED_DIRECTORY_URL`. New codes GB-370, GB-371 and GB-372 (#1000).

#### Fixed: every error `goatbuilder federate` raises carries its catalog code

Fifty errors the federate stages and verbs raised had no catalog code, so a log
of a run that met one (stderr not a terminal, no explanation page) showed only
`goatbuilder: <text>`, with nothing to look up. Each now prints its code and
`goatbuilder explain <code>` answers it. They use existing codes where one fits
(an undeclared environment GB-241, the working folder GB-184, a declaration
GB-144, a flag for another verb GB-239, a peering on several environments
GB-252, a host's back-out survey answering for another peering GB-253, a verb
line the driver cannot parse GB-242), and eight new ones: GB-315 a program a
step ran gave output or an exit that cannot be used, GB-316 a confirmation could
not be read from the terminal, GB-320 a program the run starts could not be
started, GB-321 a file a step wrote is missing or not what it wrote, GB-322 an
internal error, GB-323 a file outside the working folder cannot be written,
GB-324 a setting in the environment has a value goatbuilder does not take, and
GB-325 flags given to a stage or verb that do not go together, or one without
the flag it needs (a recheck given `--edge-group` or `--as` other than the saved
plan's among them).

Exit codes, by the contract's meanings (1 refused: a precondition failed; 2
usage: the command line was wrong). Each change is from the last release:

- `goatbuilder federate <partner>` and its stages (plan, deploy, backout, rotate,
  status, import, the edge run): an error with no code exited 2. One that now
  carries GB-184, GB-315, GB-316, GB-320, GB-321, GB-322 or GB-323 exits 1,
  since none is a usage error. One that carries GB-241, GB-252, GB-253, GB-324
  or GB-325 still exits 2.
- The federation verbs (`goatbuilder federate init|lint|compose|diff|verify|apply`,
  and the phases that run them in process): an error with no code exited 1. A
  command-line error now exits 2, the contract's usage error: `--over-ssh` given
  to a verb other than init (GB-239); a host flag or `--side` on init without
  `--over-ssh`, `--side` without the files it reads or writes, and
  `init --over-ssh` without `-C` (GB-325). The others still exit 1 (GB-144,
  GB-322, GB-323), and a verb line the driver cannot parse still exits 2
  (GB-242).

`federate allocate <peering>` naming an undeclared peering is not coded yet and
still exits 2. Every other exit is unchanged.

#### Changed: `goatbuilder join-node` names each declared service its run does not build

At a joining site, the dry-run plan and the run's summary already listed the
end-state model's gaps and the services the site turns off. They now also
list each service the model marks present on the node that no step of the run
builds. At a site with its own obs host, a service the node's other class
builds names that run, for example `join-node --class obs`. At a single-host
site, the observability stack the model places on the core node is not built
by any verb yet, and reads as the gap it is. A service
no step builds reads "no join-node step builds it yet (gate row I3)". The
admin surfaces keep their gap line (gate rows I1 and I4). Nothing a run does
changes (#953).

### For someone contributing

Nothing.

### To be removed

Nothing.

## 0.7.2 — 2026-11-15

What changed since 0.7.1, the previous release. `goatbuilder federate rotate
<partner> ipsec-leaf` and `ipsec-ca` rotate an `ipsec-fips` peering's IPsec
leaf: the edge role switches to the staged leaf and puts the old pair back if
the link does not come up. `goatbuilder grow` hands a goatlite over to the full
preset in the checkout, never on a host.

One behaviour change: the edge role sets `make_before_break = yes` on every
IPsec peering edge, so the first apply after this release restarts strongSwan
once on each ipsec-fips edge and drops that peering's link briefly. Apply both
sides of a peering in one window.

### For someone deploying

#### Fixed: a failed phase prints its fix once, and an incomplete acceptance names the command that resumes it

A failed phase's `interpreted` row printed the error catalog's fix twice:
inside the row's text, then again on its own `Fix:` line. It now prints
it once, on the `Fix:` line, and `-o json` keeps it in the row's `fix`
field. This applies to `standup`, `join-node`, `deploy` and `federate`.
When phase 14 ends INCOMPLETE (X-ACCEPT-001), the fix now names
`goatbuilder federate <peering> --from 14` and no longer names the scripts
avenue's `ops/scripts/peering-standup.sh` (#911).

#### Added: `goatbuilder federate rotate <partner> ipsec-leaf` and `ipsec-ca` rotate an ipsec-fips peering's leaf

On a peering whose agreement chose ipsec-fips, `goatbuilder federate rotate
<partner> ipsec-leaf` runs phases 11 to 14 and passes the rotation to
goat-peering-edge, which checks the leaf an operator staged, sets the live
pair aside once, switches and rolls back if the link does not come up.
`rotate <partner> ipsec-ca` also needs `--partner-holds-ipsec-ca <sha256>`,
the partner's attestation that it placed our new CA: the fingerprint it read
back (GB-303).
The rotation's record, `<work>/.rotation-ipsec`, lets a stopped run resume
with the same id; a run of another kind is refused (GB-298). `--retire <id>`
removes the set-aside key, only once phase 14 passed here after the switch
(GB-309; the partner's phase 14 is theirs to confirm on the call), and never while another rotation is under way. A
new rotation waits for the last one's retire (GB-298). A WireGuard
peering's keys are rotated with `leaves`, `carrier` or `transport`.

#### Added: goatbuilder grow hands a goatlite over to the full preset

`goatbuilder grow` rewrites `goatlite.yaml` as a full configuration with the
same values. Before it changes anything, it shows:
- the difference, leaf by leaf;
- the configuration file it writes;
- each file whose generated header it takes off;
- the removal of `goatlite.yaml`;
- the renderer command it runs, exactly as it runs it.

`--dry-run` stops there. At a terminal it then asks, and goes on only when
you type yes. It asks only when stdin and stderr are both a terminal; otherwise,
including `goatbuilder grow 2>file`, it needs `--yes`. With `--yes` it does not ask. A run writes
`ops/goatbuilder/goatbuilder.yaml`, takes the generated header off every file
the goatlite's render wrote, so each is yours, and removes `goatlite.yaml`.
It changes files in the checkout only, never a host. Before you commit, git
undoes it: restore `goatlite.yaml` and the files it handed over, and delete
`ops/goatbuilder/goatbuilder.yaml`.
It refuses, and changes nothing, when `goatlite.yaml` is not a goatlite
(GB-304), when `ops/goatbuilder/goatbuilder.yaml` already holds another
configuration (GB-305, which says so when the file is grow's own from an earlier run, since edited), or when the grown configuration is incomplete
(GB-306: a four-fact file names no `repo` or `components`). A renderer that
fails or refuses stops it with the renderer's own words (GB-258). Run again
after it finished, it says the goatlite was already handed over. It is step 3 of
the growth design; the other steps are not built, and it has not run on
hardware.

#### Added: goat-peering-edge rotates an IPsec peering's leaf from staged material, and puts the old one back if the link does not come up

An `ipsec-fips` peering's edge role, `goat-peering-edge`, rotates its IPsec
leaf when `peering_edge_rotation` names a rotation id. The role still writes
no secret: the offline ceremony issues the new leaf, and an operator stages it
beside the live files as `.next` files. The role checks the staged pair
(GB-289, GB-290), sets the live pair aside once in `.previous-<id>/`, switches,
re-authenticates the IKE SA, and puts the old pair back if the SA does not
come up (GB-302); a rotation rolled back stays reported as rolled back on
every later run of its id. An `ipsec-ca` rotation also needs the partner's
read-back of our new CA's fingerprint (GB-303) before our new CA replaces the
current one. `peering_edge_rotation_retire` removes the set-aside key only once
the confirm recorded the new leaf live (`.previous-<id>/confirmed`, the IKE SA
the re-authentication made), and never moves the live pair, the staged pair or
our CA (GB-309 for an id with nothing to retire, or a rotation not confirmed
or with an unreadable record; a re-run with the same id confirms it). The
confirm is recorded only once the SA from before the re-authentication is gone,
and a roll-back removes the record. A run killed during the set-aside or between
the switch's two moves is finished by the next run, or refused with nothing
moved (GB-311); the live pair is never left mixed. The confirm counts only an IKE SA the
re-authentication made, not the old one still up beside it, and the role now
sets `make_before_break = yes` in its charon drop-in on every IPsec peering
edge, instead of leaving it to the packaged strongSwan's default
(`peering_edge_make_before_break`). The first apply after this change restarts
strongSwan once on each ipsec-fips edge, which drops that peering's link
briefly: apply both sides of a peering in one window. The rotation always
rekeys the IKE SA before the re-authentication, so no rekey of either side, which
keeps the old authentication, can pass the confirm on the old leaf, and it refuses
an IKE rekey interval too short to hold the confirm. `peering_edge_remote_ca_next_path` accepts a
partner's new CA beside the current one during their rotation. It is opt-in,
and without a rotation id nothing changes. `goatbuilder federate rotate
<partner> ipsec-leaf` and `ipsec-ca` drive it.

#### Changed: `federate rotate <partner> ca` says the CA rotation is decided, not built

`goatbuilder federate rotate <partner> ca` is still refused with GB-282, and
nothing runs. Its message used to say that the CA rotation needed a decision
first. That decision is now made: ADR 1242 announces our next CA in package v2,
so the partner trusts both CAs for an overlap. The message now says the
rotation is decided and not yet built in this goatbuilder. Rotate the leaves
under the same CA with `rotate <partner> leaves` meanwhile.

### For someone contributing

#### Changed: the compatibility check is held to goatbuilder/v0.7.1

`ops/ci/check-goatbuilder-compat.sh` now compares each build with
`goatbuilder/v0.7.1`, the last published release: its command surface and its
kept `-o json` documents. The upgrade tests' list pins v0.7.1's four
published binaries (`crates/goatbuilder/tests/upgrade/releases.sha256`), and
v0.7.1's configuration files are kept for gate row A2 with the outcome its
published binary gives each.

### To be removed

Nothing.

## 0.7.1 — 2026-11-15

What changed since 0.7.0, the previous release. `join-node` builds a node on a
phone with `--class phone --via usb`, on a fixture and not yet measured on a
phone, runs a joining site's own mesh DNS, and refuses a node whose clock is
off. `standup` for a joiner turns signal federation on, and standup,
join-node and teardown keep timings files whose rows name their cause. Every
site's end state declares every service a cut-off site needs, and what a
joining site does not run yet is named as a gap. `federate rotate <partner>
leaves` replaces a running peering's leaves; `federate test
--bilateral` completes the partner's half of acceptance, opt-in; on a
two-driver peering the edge driver runs phases 1 and 3. A back-out keeps the
core leaf another peering still uses and removes the peering's host-firewall
entry. After a signing-key rotation, phase 5 hands the peering directory over
to the new key, and a host-allocation SKIP says what clears it or is accepted
into the plan. `goatbuilder.yaml` takes three optional `deploy` fields,
`cloud`, `owner` and `cross_goatnet`; undeclared, nothing changes.

Three behaviour changes: an environment that declares `converger: pull-agent` is
refused by `doctor` and by every verb that pushes to real hosts, with GB-307;
`join-node` refuses a node whose clock is unsynchronized or more than 250 ms
off, with GB-297; and a back-out with no other peering set up, and no record
of what the core leaf's paths held before, stops with GB-293 where it stopped
with GB-221.

### For someone deploying

#### Fixed: phase 14's round trip sends a fresh probe until one is acknowledged, so one dropped probe does not fail it

In a bilateral acceptance session both sides run the round trip at once.
Our probe could reach the partner's edge just behind their responder's
acknowledgement of their own probe, and the edge's downsampling dropped it
with nothing logged, so the round trip on that set failed after its
timeout although the peering worked. `fedcheck.sh` now sends a probe with
a fresh nonce until one is acknowledged: the first resend one gap after the
first probe (phase 14's sample gap), each later one twice as long after
the last, up to 4 seconds. Any acknowledged probe passes, and the check
ends within its timeout. A first probe our core refuses fails the check at
once with its HTTP status; a later refusal is counted and the check keeps
waiting. `responder.py` no
longer stops when one acknowledgement cannot be written; it tries it again (#808).

#### Fixed: phase 14 in a bilateral session no longer fails each side's own staging row

In a bilateral acceptance session (`FED_ACCEPTANCE_SESSION` or
`FED_ACCEPTANCE_ATTEMPT`), each side checked that its own samples were staged
by reading them back from `release/<set>/**` on its own core. A core keeps no
store on that staging name, so the read found nothing and both verdicts
failed on `publish/outbound/<set>`, although the partner saw the samples
arrive. The row now passes when our core accepts both samples (HTTP 2xx),
fails when it refuses one and is BLOCKED when it does not answer; the
partner's `delivery/inbound/<set>` still observes the arrival. (#789)

#### Fixed: backing a peering out removes its entry from the edge's host firewall

`goatbuilder federate backout` left the backed-out peering's entry in the edge's
host firewall baseline (`/etc/goat-host-firewall/peerings/`), so its ports stayed
open. The back-out now removes that entry and no other. When another peering
stays on the edge, the ruleset is loaded again without it, through the role's
lockout check and timed rollback. When none stays, the baseline is unloaded and
removed, and the edge is as it was before its first peering. If the reload or
the unload fails, the entry is put back so the back-out can run again. A pending
rollback of an earlier run refuses (GB-214), and `--dry-run` only reports.

#### Fixed: the C3 comparison says when a verify report read no machine

`ops/goatbuilder/c3-agreement.py` compares the `-o json` reports of `status`,
`diff` and `verify` for gate row C3. When a `verify` run read no machine,
because its transport or inventory read failed, the script used to say that
`verify` had not been run for that component, and exit 3 as if the three verbs
disagreed. It now names the report that read no machine and exits 2: the run is
not a C3 measurement. Fix the reach and run the sequence again. A component
with no ledger coverage (`ledger_component: null`) used to be reported as a
disagreement on every machine; it is now left out of the comparison and named
(#809).

#### Changed: an environment that declares converger: pull-agent is refused until pull is built

No pull converger is built, yet `deploy` and the other verbs that reach real
hosts used to push to an environment declared `converger: pull-agent`, and
`doctor` passed it. Now `doctor` fails it in an `env:<name>:converger` row.
`deploy` (its dry run too), `release`'s deploy rungs, `fastlane`'s deploy and
`rollback` refuse it with GB-307 before any step. The refusal names each place
the value is declared: the environment, a site or a class. `deploy --verify-only`
still reads, `validate` still accepts the value, and `--mock` still converges
it on a fixture. Declare `converger: push-ansible` for those machines until
the pull converger is built (#803).

#### Added: goatbuilder.yaml takes deploy.cloud, deploy.owner and deploy.cross_goatnet

Three optional `deploy` fields say what a goatlite decided from its preset,
so a full configuration grown from one behaves the same: `cloud: none`
means no play asks for a cloud account; `owner` is the bootstrap owner,
used in place of `$OWNER_EMAIL`; `cross_goatnet: false` means standup
phase 14 does not reach the cross-goatnet boxes. Undeclared, nothing
changes. The `grow` command that writes them is not built yet (#765).

#### Changed: every site's end state declares every service, and a joining site's missing ones are named gaps

`goatbuilder endstate` and `ops/goatbuilder/endstate/endstate.py` now declare
every service a site cut off from the others needs at every site that
replicates: the replication core (Traefik, NetBird management, signal, Ory,
the Kratos self-service UI), the NetBird dashboard, the portal, the id console,
the onboarding engine and mesh DNS. No catalog row is founder-only. What a
joining site does not run yet is graded `GAP`, "declared, not yet built at
this site", with the gate row that closes it: I1 and I4 for the admin
surfaces. Mesh DNS carries no gap, because `join-node` runs it at a joining
site (ADR 1235). A `GAP` is counted and printed and does not by
itself make the site red. Acceptance run with `--endstate` reports a row such a
service owns as `SKIPPED` with the same text instead of N/A. `goatbuilder
join-node` lists the gaps under "What <site> does not run yet", from the
catalog, before the services the site turns off (ADR 1233, #671).

#### Fixed: acceptance on a derived session ignores a partner sample left by an earlier run

Phase 14's acceptance script, run on a derived session
(`ops/federation/standup/acceptance.sh` with `FED_ACCEPTANCE_ATTEMPT`),
learns the partner's challenge from the partner's sample on our core.
Samples stay on the cores between runs, so a sample left by the partner's
earlier run taught that run's challenge: our signed result echoed a stale
one, the partner refused it (GB-273), and the two sides could end with
different verdicts until both ran again. Each run now stages the time it
started beside its samples, and a reader ignores a partner sample whose
start time is more than `FED_SESSION_WAIT` before its own, says so, and
keeps waiting for this run's. With only an earlier run's samples there, those
rows are BLOCKED and the run ends open (exit 3). A partner whose runner
stages no start time is read as before.

Limits: this rests on both sides' clocks agreeing within `FED_SESSION_WAIT`.
`goatbuilder federate test <partner> --bilateral`, which runs phase 14 on a
derived session (#720), runs phase 1's clock check (GB-268) alone first and
stops on a clock that is unsynchronized or over the budget. A partner's
earlier run that started within `FED_SESSION_WAIT` of ours is not told
apart; its result is still refused (GB-273), so the verdicts can differ
until a rerun, but a stale result never passes. Tested on the in-process
fabric only, not on hosts (#786).

#### Fixed: backing out one of two peerings keeps the core leaf the other still uses

Our core router serves one leaf to every peering. `goatbuilder federate
backout <partner>` no longer touches it while another peering is still set
up from this machine (its working folder beside this one holds an
`agreement.json`): the `core leaf` row reads `keep` and names that folder,
and the back-out removes everything else of the peering. When no other
peering is set up and nothing records what the leaf paths held before, the
back-out stops with GB-293, naming each path and the choice to make, instead
of stopping as GB-221 or showing the leaf as `absent` (#716).

#### Fixed: after a signing-key rotation, phase 5 hands the directory over to the new key

The peering directory binds our identity to the first key that wrote it and
takes a new key only on a request signed by the old one. Phase 5's directory
step now reads the key the directory binds. When it is not ours, it signs
the pointer's write with the previous seed, `FED_PREVIOUS_SIGNING_KEY` (or
`--previous-key`), and prints both keys. Before, every write after a
rotation was refused. If the previous seed is missing, unreadable or of a
third key, it prints GB-285 and publishes nothing; the step stays advisory
and phase 5 goes on. The `rotate … signing` stage is not built (#683).

#### Added: a two-driver peering's edge driver runs phase 1's edge checks and prints the way back

On a peering declared `drivers: two`, the edge driver runs the command the
controller's phase 1 hand-off names: `goatbuilder federate <peering> --side
edge --from 1 --to 1 --expect-commit <commit>`. It refuses to run unless its
checkout is that commit with nothing changed, and each file given with
`--expect <file>=<sha256>` has that digest (GB-278). It then runs preflight's
edge checks into `<work>/handoff/1/edge.json` and prints the way back: the
confirm code, and the `import` and `then` commands for the controller. The
edge driver's run of phase 3 is built too; phase 2's and those of 11 and
later are not yet (gate row B10).

#### Added: a two-driver peering hands phase 3 to the edge driver and joins its edge half

On a peering declared `drivers: two`, the controller now stops at phase 3
with a hand-off object whose result is the edge half
(`handoff/3/edge-half.json`). On the edge driver, `goatbuilder federate
<peering> --side edge --from 3 --to 3 --expect-commit <commit>` measures the
edge half over SSH, reaching only the edge host, and prints the way back with
its confirm code. On the controller, `goatbuilder federate import <peering> 3
<file> --sha256 <code>` checks the file as the core half would (GB-114): the
code, the peering, the 24-hour bound, and the edge host the inventory names
(`--edge-group` for a group other than `<peering>_edge`). Then
`goatbuilder federate <peering> --from 3` hashes the file again and measures
the core half against it, reaching only the core host. A two-driver run from
phase 3 with `FED_MEASURE=here` is refused before it acts (GB-267). Phase 2
and phases 11 to 14 are not built yet (gate row B10).

#### Added: `goatbuilder federate rotate <partner> leaves` and `carrier` replace a peering's keys, and an interrupted rotation finishes

`goatbuilder federate rotate <partner> leaves` replaces every peering leaf of
one running peering and runs the command again from phase 8 to 14. Phase 10
stops, as in every run, for the review of the new leaves, and phase 12 installs
them. Once phase 8 has passed, the command that carries on is the plain resume.

Phase 8's rotation is now resumable. The old pairs are copied aside at mode
0600 under the peering's own `pki` folder, and removed once the new pairs are
installed and validated. A run killed during the rotation is finished by the
next run from the pairs it had already minted, or, if they do not validate,
rolled back to the old pairs. No run mints a third pair.

`goatbuilder federate rotate <partner> carrier` replaces the forwarder carrier
keys of one running peering and runs the command again from phase 2 to 14.
Phase 2 sets each carrier key aside once and makes a new one. Until phase 2
passes, running the same `rotate <partner> carrier` again is the resume: it
reuses the rotation that is under way and sets nothing aside twice.

The other keys are refused before anything runs, each saying why: `transport`
and `signing` with GB-189, `transport` while the partner cannot yet receive
our new package; `ca` with GB-282, because rotating our CA needs an ADR first.

#### Added: `federate test --bilateral` completes the partner's half of acceptance, opt-in

`goatbuilder federate test <partner> --bilateral` runs phase 14 on a session
both sides work out from the agreement, with no manifest or result file
passed between the operators. Each side signs its result with its federation
signing key and publishes it on its own core, reads the partner's, and
verifies it under the key confirmed at phase 5; the combined result in
`<evidence>/bilateral/` is then marked authenticated. Both sides start phase
14 within `FED_SESSION_WAIT` (300 seconds by default) of each other, normally
on the same call; phase 1's clock check (GB-268) runs first, alone, and stops
the run on a clock that is unsynchronized or over the budget. It is opt-in:
without `--bilateral`, phase 14 runs as before and its exit is unchanged. A partner result that does not verify is GB-272,
one from another session or run GB-273, and an unset or unresolved signing key
GB-142. (#720)

#### Added: join-node refuses a node whose clock is off, before changing it

`goatbuilder join-node` phase 3 now reads the joining node's clock from its
own time service (`chronyc -c tracking`, else `timedatectl`), read-only, before
anything on the node changes. A node that is not synchronized to an outside
time source, or is more than 250 ms from UTC (`JOIN_NODE_CLOCK_BUDGET_MS`), is
refused with GB-297, naming the node and what it read. A Zenoh router refuses
a timestamp more than 500 ms ahead of its own clock, and nothing tells the
machine's owner. A clock that could not be read is reported as not verified,
never as passed. The rule is the federation preflight's clock check
(GB-268) (#766).

#### Added: join-node runs mesh DNS at a joining site

A site that joins a goatnet now runs its own mesh DNS, so it still resolves
the goatnet's service names when it is cut off from its founder. Phase 13
of `goatbuilder join-node`, for a joining site's core node, runs a replica
of the goatnet's zone on the node and registers the site's own nameserver
group, `<site>-mesh-dns`, which lists the site's replica first and the
founder's second. The group is written through the founder's management
API, with the founder's token (`<FOUNDER>_NB_API_TOKEN`), resolved through
the secrets injector; an unset or unresolved token is refused before the
step (GB-281). A site with no zone file to serve is refused when the plan
is made (GB-280). See ADR 1235 (#678).

#### Added: join-node builds a node on a phone with --class phone --via usb

`goatbuilder join-node <environment> --site <site> --node <node> --class phone
--via usb` joins the Linux VM on an Android phone as a `core` joiner
(docs/design/phone-node.md). Built on a fixture; not measured on a phone.

- `--via usb` reaches the node over the Android debug bridge until it is
  enrolled. The run writes the SSH configuration and the Ansible inventory
  line it uses into the state directory (`ops/scripts/phone-node-ssh.sh`), so
  none is written by hand, and takes no `--address`. From phase 12 the node is
  reached at its mesh address. A phone that does not answer is refused
  (GB-299).
- For `--class phone`, phase 2 prepares the phone's VM (Debian's kernel with
  its boot settings, Docker Engine, the deploy user) and then runs the
  integrity checks in it (`ops/scripts/phone-node-provision.sh`). A check that
  fails stops the run (GB-300). A VM already prepared goes straight to the
  checks. The script also runs by itself.
- The machine class `phone` declares once what a phone node differs in
  (`ops/ansible/group_vars/class_phone.yml`): no LAN address, no public
  ingress, no disk encryption inside the VM, memory limits for 4 GB, no
  observability host. The site lists its node under `[class_phone]` in
  `inventory/mgmt-hosts.ini` and writes none of those values; the config
  preflight takes `--class phone` and refuses a site that contradicts them
  (GB-301).

Every other class and transport plans and runs as before (#747).

#### Added: join-node and teardown keep a timings file, as standup does

`goatbuilder join-node` now writes a row for each step it runs to
`<state_dir>/join-node-<site>-<node>-timings.tsv`, and `goatbuilder teardown`
writes a row for each component it stops to
`<state_dir>/teardown-<site>-timings.tsv`. The columns are standup's: time
written, phase, step label, seconds, exit code. Both runs now end with
standup's timing line (the total and the five slowest steps), and join-node
prints "phase <n> took <s>s" for each step. A dry run writes nothing, and a
failed step is the last row, with its exit code (#802).

#### Added: a report's -o json document lists the deprecated items a run used

A run that uses a deprecated command, flag or value now lists each one in a
`deprecations` field of a report's `-o json` or `-o yaml` document and of a
refused run's error document, so a pipeline sees it without reading stderr.
The documents a verb prints in a shape of its own (`survey`, `show --json`,
`federate status`, `explain`, and `promote status --json`, `review --json` and
`readiness`) do not carry it.
Each entry names the command, the flag or value, the replacement, the release
that first warned and the warning line printed on stderr. A run that used none
has no such field, so every document is unchanged until the list in
`ops/goatbuilder/compat/deprecations.yaml` names something (#818).

#### Added: goatbuilder federate plan --accept host-allocation records a judged SKIP

A deployment that declares its other peerings by hand may not be able to make
every value the host-allocation check compares resolve. That check is not run
again by deploy, so its SKIP used to stop deploy for good. `goatbuilder
federate plan <partner> --accept host-allocation` now records that SKIP with
its exact detail inside the plan and its hash. The plan view shows it at
approval, and deploy goes ahead while the check reads exactly the same. When
it reads differently, deploy refuses (GB-188) and names what it reads now and
what was accepted. Only a check deploy does not run again can be accepted,
and only when it is SKIP (#779).

#### Fixed: a host-allocation SKIP says which case it is and what clears it

A plan whose host-allocation check was SKIP cannot be deployed as it stands:
deploy does not run that check again, so it refuses the plan (GB-188), and a
new plan records the same SKIP, unless the plan accepts it (`--accept
host-allocation`, below). The refusal used to say only "host-allocation was SKIP
when the plan was made". Now the plan view, the refusal and the run record
carry the check's detail, which gives the case and the route:
- the inventory names no host for this peering: run `goatbuilder federate
  allocate <partner>`, or name the hosts in `peering-edges.ini`;
- another peering on a shared machine has a value that does not resolve: each
  value is named with its key and the group whose vars set it;
- its agreement was not found: both paths that were looked at are named.

GB-188's catalog entry gains this cause (#753, fixes #742).

#### Changed: standup for a joiner site turns signal federation on

`goatbuilder standup <env> --site <joiner>` now runs the joiner's signal
federation with its founder in phase 9, after the mesh enrolment and before
the data router. It uses the same steps `join-node` runs in its phase 13: a
gate on both sites' declarations, the token and proxy on the joiner and then
the founder, each node's federation router, the joiner's relay tunnel and
pin, and the delivery proof. A joiner that declares
`signal_federation_absent_reason` gets the gate and a SKIP line. Before this,
standup left signal federation off, and the operator ran those plays by hand.
`ops/scripts/goat-standup.sh` plans the same steps. A founder's plan is
unchanged. `goatbuilder teardown` refuses those steps by name, since they
leave state at the founder. (#824)

#### Added: each timings row names its cause, and standup times phase 11 and sums the run

Every row of the timings files that `goatbuilder standup`, `join-node` and
`teardown` write now has a sixth column, its cause: `ok` for a step that
passed, the error code a failed step's output matched, or `uncatalogued` when
no code covers it. When standup stops at phase 11 for the operator step it
writes an open row for it, and the run resumed with `--from 12` closes that
row with the time the step took. The resumed run's timing line then adds the
total since phase 1 across every resume, phase 11's time, the total without
it, and the run's stops. `ops/scripts/goat-standup.sh` writes the sixth column
too, as `ok` or `failed` (#805).

#### Added: goat-standup.sh times phase 11, and standup's timing line names the slowest phases

`ops/scripts/goat-standup.sh` now writes an open row to the timings file when
it stops at phase 11 for the operator step, and the run resumed with
`--from 12` closes it with the time the step took, as `goatbuilder standup`
does. A run driven by the script, or by both drivers in turn, now has phase
11's time in its record. `goatbuilder standup`'s timing line now ends with the
three slowest phases across every resume, phase 11 left out, each counted by
wall time, so steps run side by side count once (#814).

### For someone contributing

#### Fixed: a changelog entry title written in quotes renders without them

`ops/release/changelog.py` read an entry's `title:` and `heading:` verbatim,
so a title written YAML-style, `title: "Added: …"`, rendered as a heading
with its quotes, and a quoted heading was refused as not one of the three.
A value wrapped in one matching pair of `"` or `'` is now read without that
pair; quotes inside a title are kept. The entries directory's README says a
title needs no quotes for its colon (#764).

#### Added: from a 1.0 baseline, a kept exit code no longer moves with a reason

`ops/goatbuilder/compat/compat.py` lets a pull request change a kept
invocation's exit code with its reason in `exit_changed:` only while the
last release is 0.x. Once the baseline is `goatbuilder/v1.0.0` or later, it
refuses `exit_changed:` unless the build's version in
`crates/goatbuilder/Cargo.toml` is a later major release, since a kept exit
code is part of the 1.0 promise (ADR 1228). Today's 0.7.0 baseline is
unaffected. (#813)

#### Changed: the compatibility check is held to goatbuilder/v0.7.0

`ops/ci/check-goatbuilder-compat.sh` now compares each build with
`goatbuilder/v0.7.0`, the last published release: its command surface and its
kept `-o json` documents. The upgrade tests' list pins v0.7.0's four
published binaries (`crates/goatbuilder/tests/upgrade/releases.sha256`), and
v0.7.0's configuration files are kept for gate row A2 with the outcome its
published binary gives each (#776).

#### Added: a deprecated command, flag or value warns on stderr when a run uses it

`goatbuilder` now reads the deprecation list it ships
(`ops/goatbuilder/compat/deprecations.yaml`) on every run. A run that uses a
command, a flag, or one value of a flag or positional argument that the list
names still works. It prints one line on stderr naming what it used, the
release that first warned, and what to use instead. A flag renamed with its
old name kept as an alias warns only when the old name is typed. An entry can
now deprecate one value of a positional argument (`flag: <COMPONENT>` with
`value:`), as the compatibility check already allowed. The list is empty
today, so no run prints a warning yet. The run's `-o json` document does not
carry the warnings yet (#798).

#### Added: CI holds the deprecation period once the last release is 1.0

The compatibility check (`ops/ci/check-goatbuilder-compat.sh`, in
goatbuilder-pr) now enforces ADR 1228's deprecation period. Once the last
release is 1.0 or later, a deprecation entry excuses a removed command, flag
or value only when all of these hold: the build is a later major release,
and this is the pull request that sets that version (its base branch is
still on the earlier major); the release the entry names shipped a
deprecation list that names the item, so its binary warned; two minor
releases, of any major, have been tagged since that release and before the
build's version; and 90 days have passed since that release was tagged. A refusal names the date it compared
against (today, UTC) and the date the 90 days end. Before 1.0 an entry
excuses a removal at once, as before. goatbuilder-pr fetches the release tags
for this check, and reads each named release's list from its tag (#800, #826).

#### Added: join-node's peer-groups query is measured against NetBird's own schema

`ops/netbird/tests/peer-groups-query.sh` starts the pinned NetBird management
on a disposable Postgres, enrols two real clients with keys from
`mgmt-host-bootstrap`, and runs the query `mesh-enroll-host.yml` uses at
join-node's phase 10 to read the groups the minting host's peer holds.
`tests/test_mesh_enroll_peer_groups.py` holds the query's shape always, and
its result when the script runs it. The query was designed and is now
measured. (#754)

#### Added: the release check starts at the cut-off, and the tag's tree check decides a rerun

The rules that hold while a release is cut (`docs/reference/goatbuilder/02-install.md`)
gain a fourth: the release check in the federation test environment starts on the version
commit at the cut-off, before the version pull request is opened. The tag goes on that pull
request's merge commit. Before the tag, a diff between the checked commit and the merge
commit must name nothing under `crates/`, `ops/ansible/` or `ops/federation-e2e/`, or each
stage those paths feed runs again on the merge commit (#772).

### To be removed

Nothing.

## 0.7.0 — 2026-11-14

What changed since 0.6.1, the previous release. Every refusal now names its
error code, and a failed phase of any verb names the error in its output with
its fix; `explain` answers for the phases of every verb.
A run records every value it uses and where each came from. `goatbuilder
status` reads real hosts, and `goatbuilder update verify-release` checks a
downloaded release without installing it. `join-node` names what a joining site
does not run and why, adds a node at a third site from phase 1 to 15, has no
manual phase after reaching the node, and deploys a joining site's data router,
its leaves, the health publishers it declares and, with signal federation off,
its front door. Phase 10 places and restarts nothing when its admission is
already in place. A back-out stops on a probe that
cannot tell, takes back what admission placed, and drops a role core partner's
store whole.

Two behaviour changes: an undeclared peering exits 1, refused, where it exited
2; and a back-out that used to pass over a probe that could not tell now stops
on it. Nothing that is half built ships switched on.

### For someone deploying

#### Changed: phase 10 leaves our core router running when the admission it would make is already in place

`goatbuilder federate deploy <partner>` with the admission done by the command
no longer places, dry-runs and restarts our core router again when nothing it
would place has changed. After a restart passes, the run journal records the
admission as placed. A later phase 10 is the same admission when it has the same
digest of what is placed (the approval digest without the plan hash) and every
file on the core is byte for byte what it would place. That phase 10 then
places nothing, restarts nothing and asks for no approval. This happens when
phase 10 runs again because a rotated leaf the core does not hold changed its
inputs. A file on the core changed by hand, or an admission whose restart
failed, is admitted again as before.

#### Changed: a back-out drops the partner's store whole on a goat-zenoh role core

`goatbuilder federate backout <partner>` now takes the partner's entry out of
`zenoh_sovereign_peerings` in `group_vars/<core router group>/peerings.yml`,
keeping every other line, runs the role's play, which restarts the router
without the partner's store, and then runs `ops/ansible/zenoh-drop-partner-store.yml`,
which deletes `<storage path>/sovereign_from_<partner>` once the router runs
without it (ADR 1234). Commit the edited `peerings.yml` through review. A store
the role kept because the router does not yet run without it is reported as
GB-270. The role no longer renders the shared `sovereign_from` store on
`from/**`: on a core that had it, its directory stays on disk with no retention
and is listed in `.undeclared-stores` until you dispose of it. The federation
partner bundle changed with the specification; partners holding the previous
bundle need the new one (#629).

#### Fixed: a back-out stops on a probe that cannot tell, and takes back what admission placed

`goatbuilder federate backout` reads a thing as absent only on the exact
"not found" line its tool prints for that name (docker, podman, `wg`, `ip`,
`nft` and SPIRE). A probe that failed any other way, such as a folder it
could not list or a system bus it could not reach, reads `unknown`, and an
`unknown` row stops the back-out instead of counting as absent.
**Behaviour change:** a back-out that used to pass over such a probe now
stops on it.

The back-out also takes back what admission placed, by the route admission
took. A core fragment the driver placed (`FED_CORE_*`) is removed the same
way. On a core deployed by the goat-zenoh role, the core router's
certificate and key are deleted only where they are byte for byte this
peering's leaf, and our core router's leaf is restored from the earliest
admission that touched it. An IPsec link's MSS clamp rules are removed by
their own handles (#554).

#### Fixed: the docker-engine role checks the root the running containerd uses

The `docker-engine` role reads the root directory the running containerd uses
before it writes `/etc/containerd/config.toml`. When the two differ and
containers are running, the play fails and writes nothing; with no container
running, the role writes the file and restarts containerd in the same play.
A final check compares the running daemon's root with
`docker_engine_containerd_root`. Before, a restart the handler missed could
leave containerd on an empty root after its next restart, so `docker exec` and
every healthcheck answered `NotFound` while the services kept running. The
data-root migration runbook gives the check by hand (#664).

#### Added: the end state grades federation-proxy where a site turns it on

`goatbuilder endstate` now has a row for `federation-proxy`, the node-local
proxy signal federation dials its partner through. A site that sets
`signal_federation_proxy_enabled` and does not run it, or runs it without
the flag, is now reported. The flag defaults to false, so a site that does
not set it is graded as not running the proxy. A site without the
`signal-federation-transport` ledger grades its deployment as unknown, never
as failed (#637).

#### Changed: every refusal names its catalog code, and an undeclared peering exits 1

The refusals that printed no catalog code now print one, on the line after
the message (`(GB-NNN — goatbuilder explain GB-NNN)`): a command line goatbuilder
cannot parse (GB-242); a mutation without `--yes` and without a terminal for
`apply`, `standup`, `teardown`, `join-node` and `federate` (GB-008); a
federation verb given site flags before it (GB-238) or a flag it does not take
(GB-239); an unknown `FED_VERBS` (GB-240); `--mock` on a verb that reads the
checkout (GB-276, new); and a peering that is not declared (GB-149). The
undeclared peering now exits 1, refused, as GB-149 says and as `federate
allocate`'s same refusal already did; it exited 2 (gate row C5) (#656).

#### Added: a two-driver peering's controller imports phase 1's edge result and runs its core half

On a peering declared `drivers: two`, `goatbuilder federate import <peering> 1
<file> --sha256 <code>` takes in the edge driver's phase 1 result: it checks
the file against the confirm code the edge driver printed, places it under
`<work>/handoff/1/` and records its sha256 in the run journal. `goatbuilder
federate <peering> --from 1` then hashes the file again, runs phase 1's core
checks (preflight `--side core`), joins the two sides' results, and goes on to
phase 2's hand-off. A result that cannot be imported is GB-277. The edge
driver's own run, and the import of later phases, are not built yet (gate row
B10).

#### Changed: what federate says about phase 10 names the command that runs it first

Phase 10 admits the partner's edge on our core, and `goatbuilder federate
deploy` runs it once you approve the plan and what our core admits. A dry run's
plan page now says "At phase 10, goatbuilder runs this for you:" and names
`goatbuilder federate plan`, `deploy` and `test` before the steps by hand. When a
run stops at phase 10 without a terminal, it names `plan`, then `deploy
--approve-plan <plan hash> --approve-admission <digest>`, then `test`, and gives
admitting by hand, then `--from 11`, as the fallback, which still works.
`goatbuilder explain federate 10` leads with the same commands. Phase 10 is
still listed as a manual phase.

#### Fixed: federate status resumes from the first phase it cannot show passed

`goatbuilder federate status` named the next command from the phase the last
run ended on, plus one. On a journal a later goatbuilder wrote, with phases
recorded as an outcome this build does not know (for example `deferred`), it
advised a `--from` past those phases, although such an outcome never counts as
passed. It now advises `--from` the first phase the journal does not show
passed. After a failure or an operator step, the advice is unchanged (#632).

#### Added: explain answers for join-node's phases and deploy's steps, and their failures name the error

`goatbuilder explain join-node [<phase>]` and `goatbuilder explain deploy
[<step>]` answer from the phase catalog, as they already do for `standup` and
`federate`: what the phase does, why, what it changes, how to tell it worked,
what it runs and the command by hand. With no phase given, they list the
verb's phases.

When a join-node phase or a group's deploy play fails, its output is matched
against the error catalog. The failure then carries an `interpreted` row: the
error's code, its likely cause and fix, the log, and the command that runs
that step again by hand. With no known error, the row gives the phase's own
guidance.

The standup runbook's phase table and the federate table in the sites chapter
of the reference are now rendered from the phase catalog. The runbook's table
has one row a phase, with what it does and how to tell it worked; `explain
standup <phase>` gives the rest.

#### Added: join-node deploys the data router at a joining site

`goatbuilder join-node` now runs the site's own Zenoh router on a joining
site's core node, in phase 13 after signal federation: `zenoh-deploy.yml`
for the site's core group, limited to the node. It was a hand step after
the command. The play still needs the node's router leaf certificate,
which join-node does not stage yet.

#### Added: join-node deploys the health publishers a joining site declares

`goatbuilder join-node` now deploys a joining site's health publishers on
its core node, in phase 13 after the data router. It reads the site's end
state (`endstate.py model <site>`) and runs the deploy play of each
publisher the model marks present (fabric-health, mesh-health,
presence-health, time-health, consistency-health, fabric-crawler), for the
site's core group limited to the node. They were hand steps after the
command. A publisher the model marks present whose play is not in the
checkout is refused when the plan is made (GB-288). When the model cannot be
read, the plan says so on a SKIP line and deploys none.

#### Added: join-node sets up a joining site's front door when signal federation is off

`goatbuilder join-node` now sets up the front door of a joining site that
declares signal federation off, in phase 13 after the data router, for the
site's core group limited to the node. A site that declares
`dashboard_cert_delivery_mode: acme` gets its public certificate and routes
(`traefik-acme.yml`); any other site gets its LAN routes
(`lan-traefik-routes.yml`, from the internal-CA leaf the phase mints before
the router). Before, only signal federation set up the front door, so such a
site had none. With federation on, nothing changes.

#### Added: join-node mints and stages a joining site's leaves

`goatbuilder join-node` now mints a joining site's router and service leaves
and stages them, in phase 13 before the data router. It runs
`mint-site-certs.sh <site>` from the site's manifest
(`ops/enrollment/manifests/<site>-certs.yaml`), which keeps any leaf already
minted, then `stage-service-leaves.yml` for the service leaves the manifest
carries, limited to the node. Both were hand steps after the command. A
site with no manifest is refused when the plan is made (GB-286), and so is a
manifest with no router leaf (GB-287).

#### Added: `join-node` names what the site does not run, and why

The dry-run plan and the summary of a real `join-node` run end with a section
headed "What <site> does not run". It lists every catalog service the
end-state model (`endstate.py model <site>`) marks absent at the site, each
with the model's reason. A service the site turns off reads its flag, for
example "`isitup_enabled` is false in group_vars". At a joining site, the
NetBird dashboard, the portal, the id console and the onboarding engine read
"single-homed at the founder (ADR 1084 §D3); every site once ADR 1165 lifts
it for this class", followed by the declaration that keeps each one off.
`goatbuilder endstate` gives an absent service the same reason, so the plan
and the grade cannot disagree. When the model cannot be read, the section
says so in one line and lists nothing; the run is not stopped. (#612)

#### Changed: join-node has no manual phase after reaching the node

`goatbuilder join-node` stopped at phase 8, to mint a setup key, and at
phase 10, to enrol the node by hand. Now phase 10 enrols the node itself. It
mints a single-use, one-hour key where the NetBird database is (for a joiner
site, the founder's first host), hands it to `netbird up` through a 0600 file
on the node, and checks that the node is on the kernel ACL plane. The key
never reaches your machine and is not stored. Phase 10 then writes the node's
mesh address into your checkout; the run's summary and its run record name
each file it wrote, for you to review and commit. Phase 8 now checks that the
site declares `mesh_enrollment_url`, and phase 9 sends no setup key. Phase 2
resolves the first-login password through the secrets injector and refuses
one that still holds a reference (GB-269); the password reaches `sudo` on
standard input. Only phase 1, reaching the node, stops the run (#661).

#### Fixed: join-node adds a node at a third site, phases 1 to 15

Three refusals stopped `goatbuilder join-node` for a node not yet enrolled at
a goatnet that already has a joiner. Phases 3 and 7 refused the mesh-address
placeholder that phase 12 fills: they now run the config preflight with
`--before-enrolment`, which warns on that one placeholder and still fails on
any other. Pass 1 of phase 13 waited for a management service that needs
the Ory deployed by the next step: it now runs the stack plays only, as
`standup` does. A third site that declares signal federation off, with its
reason, was refused because its founder federates with another site: it now
passes, unless the founder's federation names it (#613).

#### Changed: container memory limits and Postgres memory are settable, and cron is installed

Every container memory limit and reservation in the roles and compose files
is now a variable whose default is the value it had, so a small host can
lower them in its group_vars. Postgres `shared_buffers` and
`max_connections` keep the image's values unless
`mgmt_postgres_shared_buffers` or `mgmt_postgres_max_connections` is set;
`mgmt-host.yml` refuses an `mgmt_postgres_max_connections` that differs
from `postgres_max_connections`. The roles that schedule jobs with cron
(`apt-cacher-ng`, `docker-registry-mirror`, `oci-substrate-t2-sync`,
`isitup`, `operator-idp-postgres` and the observability play) now install
`cron` first, so a minimal Debian host runs those jobs (#615).

#### Changed: the forwarder's carrier read-back reads each peer's public key and allowed address

`goat-peering-forwarder` reads each carrier back with `wg show <carrier>
allowed-ips` and `listen-port`, and a back-out checks that a carrier exists with
`listen-port`. When a carrier does not hold what the declaration says, the failure
message lists each peer's public key and allowed address, then the port the
carrier listens on (#663).

#### Changed: the WireGuard read-back of phase 11 reads each peer's public key and allowed address

`goat-peering-wg` reads the interface back after phase 11 with `wg show
<interface> allowed-ips`, and the carrier's with `allowed-ips` and
`latest-handshakes`. When the interface does not hold what the agreement says,
the failure message lists each peer's public key and allowed address, then the
interface's addresses. GB-271's explanation describes the message as it is now.

#### Fixed: a phase 11 link that did not come up is named as GB-271

When phase 11 of `goatbuilder federate` fails because the peering's
WireGuard interface does not hold the agreed peer and address, the failure's
`interpreted` row now names GB-271 instead of X-ANSIBLE-003, which pointed
at an empty secret and `deploy --dry-run`. The likely causes, most likely
first: the link unit is still running as it was before phase 11 and was not
restarted; the unit was restarted but its link script stopped partway; or
something else changed the interface afterwards. The next step: restart
`goat-peering-wg@<interface>.service` on the edge and check the interface
again, read the unit's journal if it still does not match, then resume with
`goatbuilder federate <peering> --from 11`. `goatbuilder explain GB-271`
gives the same. Every other failed assertion still reads X-ANSIBLE-003
(#646).

#### Fixed: the command reference lists federate's own flags

`goatbuilder docs --markdown` and `docs/reference/goatbuilder/command-reference.md`
documented a global flag only on the root command. The flags `federate`
declares for all its verbs (`--over-ssh`, `--side`, `--half-out`,
`--edge-half`, `--edge-half-sha`, the host, group and router-container flags,
and the goat context flags) appeared on no command. They are now documented
once, on `goatbuilder federate`, so the compatibility check also holds them
against the last release (#633).

#### Changed: a refusal names its error code

A refusal from `standup`, `join-node`, `release`, `rollback`, `pins`,
`doctor`, `promote`, `fastlane`, the fresh-source check, the converger,
`inspect` and the configuration loader now prints its `GB-nnn` code, so
`goatbuilder explain <code>` gives its causes and fixes. The error catalog gains
GB-238 to GB-260, GB-263 and GB-264 for refusals that had no code. A
refused `release` step ends its row with the code instead of dropping it,
and GB-008 names every verb that asks for `--yes`. A few refusals of the
command line itself and two of `federate`'s still print no code; they get
theirs in a later change (#560).

#### Fixed: a release re-run on a later day opens no dev-pin PR

`goatbuilder release` declares a candidate on the dev rung with a reason that
carries the day. Re-running a dev step that had already landed, on a later
day, rewrote that reason and landed a pin PR that changed nothing but the
date. A rung that already declares the candidate now keeps its deviation as
it stands, reason and date included (#622). The script avenue,
`ops/scripts/rc.sh`, does the same (#621).

#### Fixed: rollback reaches a goatnet through its door, as deploy does

`goatbuilder rollback --site <goatnet>`, on a site whose map is one host,
tries the host directly. When it does not answer, rollback goes through the
env door that `deploy` uses for that site (the netbird profile, the mesh
host on tcp/22, then the door registry). The connection still goes to the
ledger's own host and checks that host's key: the door only carries it,
so a door that lands on another host can never stand in for it. A door that
does not open falls back to direct ssh. Without `--site`, or for a site of
several hosts, nothing goes through a door. `ops/scripts/rollback.sh` now
reaches the ledger's host the same way, where it used to reach whatever
host the door landed on, and the live canary passes `--site` to both
rollback avenues and to `rollback --list` (#644).

#### Added: a run lists every value it uses and where each came from

`goatbuilder standup`, `join-node`, `deploy` and `federate` now record every
value their commands use in the run record's `inputs` (`goatbuilder show <run>`,
`goatbuilder runs diff`), each with its source: a file and line, the
declaration and rule it was derived from, an environment variable, a default,
an allocation or an argument. A dry run prints the same list, as `input` rows
under `-o json` and as a section of the plan page, and names the secrets
posture probes it ran to read them. A secret is shown by its source only,
never its value (#649).

#### Added: site bootstrap installs the hub-directive applier at Spock sites that name a hub

`site-bootstrap.yml` now applies the `spock-hub-directives` role (ADR 1205)
at each site that replicates with Spock and sets `goatnet_hub_site`. A Spock
site that names no hub gets a message and no applier. The play carries the
tag `hub-directives` beside its phase tag, so it can be run alone. (#596)

#### Fixed: deploy no longer refuses a plan with an edge host firewall as changed (GB-188)

With the host firewall baseline on for an edge, `goatbuilder federate` phase 10's
deploy refused the approved plan on every attempt with GB-188 ("host_firewall
changed since the plan; host-firewall BLOCKED") and printed the renderer's JSON
into the transcript. Inside a run, a command started in the background lost
the output its caller had piped to the runner's own streaming, so deploy's
recheck read no ruleset from the renderer. The runner now leaves a stream the
caller set to the caller, and deploy's recheck reads the same ruleset and hash
the plan did.

#### Fixed: phase 13 no longer replaces the partner's refreshed SPIFFE bundle with the older exchanged one

`goat-peering-spire` imported the partner's bundle from the file exchanged in
phase 5 on every phase 13, with `spire-server bundle set`. That overwrites
the bundle our server had already refreshed from the partner's bundle
endpoint. After the partner's SPIRE rotated its keys, a rerun of phase 13
put the old keys back: their new identities stopped verifying until the next
refresh, and that refresh authenticates the endpoint with the bundle held.

Phase 13 now imports the file only in two cases: when our server holds no
bundle for the partner, or when the file's `spiffe_sequence` is newer than the
one held. Otherwise it keeps the held bundle and says so. For a partner whose
SPIRE server was rebuilt with new keys, confirmed on the call, set
`peering_spire_bundle_replace: true` to import the file over any bundle held.

#### Fixed: the audit-subscriber leaf is staged with the other service leaves

`stage-service-leaves.yml` now stages the audit-subscriber leaf and its key
into `/opt/audit-subscriber/certs`, where the audit-subscriber role reads
them, and `goatbuilder join-node` stages it in phase 13 when the site's
manifest carries it. Before, a site that declared its own audit-subscriber
copied the leaf by hand before `audit-subscriber-deploy.yml` could pass. The
role reads the CA root from the router's TLS directory, which the data
router's play fills, so the CA root is not staged.

#### Added: a failed standup phase names the error in its output

When a standup phase fails, its output (the log the run kept of it) is matched
against the error catalog, as `goatbuilder federate` already does. The failure
then carries an `interpreted` row: the error's code, its likely cause and fix,
the log, and the command that runs that phase again by hand. With no known
error in the output, the row gives the phase's own guidance from the phase
catalog. This covers the numbered phases, the image pull, the observability
legs and the phase-12 steps that `--parallel` runs in waves, each read from its
own log (#652, #669).

#### Added: goatbuilder status reads real hosts

`goatbuilder status --env <env>` without `--mock` refused with GB-026. It now
reads each machine's deploy ledger the way `goatbuilder diff` reads it and grades
it the way `goatbuilder verify` grades it, so the three agree about every
machine. It reads only: no play runs and nothing is written. It exits 3 while
any machine is pending or unknown. GB-026 is retired: no release after this one
prints it (#648).

#### Fixed: a back-out that stops after its plan says why, with its code

`goatbuilder federate backout <partner>` printed its plan and then stopped
without saying why when the survey refused (GB-221) or the slot recheck was
blocked (GB-223). The plan was all that reached the terminal. The refusal, its code and
its fix are now printed after the plan, as are a later stop's rows: an
unconfirmed back-out, a removal play that failed (GB-225), and a back-out
that did not converge. A `federate` dry run whose values could not be listed
now says so after its plan, too.

A run record (`<state>/runs/<id>/run.json`) of a run that stopped without an
error now keeps the rows that stopped it, under `stop`, and
`goatbuilder show <run>` prints them (#668).

#### Added: `goatbuilder update verify-release` verifies a downloaded goatbuilder release without installing it

`goatbuilder update verify-release <dir> --signer <owner>/<repo> --version
<x.y.z> [--trusted-root <file>]` verifies a downloaded goatbuilder release
without installing it, with the checks `goatbuilder update` makes before it
installs: the keyless signature over `SHA256SUMS` (`SHA256SUMS.cosign-bundle`)
for the release workflow of `<owner>/<repo>` at `goatbuilder/v<version>`, and
every other file in `<dir>` against that `SHA256SUMS`. It reads only. A
refusal names the failed check: GB-261 for the signature, GB-074 for a file
(#655).

#### Fixed: an edge deployed from a workspace gets the certificates it mounts, or phase 12 says why

`goatbuilder federate` run from a machine that is not the edge host (an operator's
workspace) used to deploy an edge whose leaves and CAs lived only on the
workspace, in `<work>/pki`: the edge started, mounted nothing and never reached
the core. Phase 12 now refuses first (GB-275) when the edge group's vars point
the edge at files in `<work>/pki`, the inventory names the edge as another
machine, and `goat_zenoh_edge_install_certs` is off; the fix is to turn that
switch on. With it on, the `goat-zenoh-edge` role now also installs our CA's
certificate as `<cert_dir>/our-ca.pem`, from `<work>/pki/our-ca.pem` (never the
CA's key: a source holding a private key is refused), and `goatbuilder federate
allocate` renders our CA's path and the core endpoint's override at that path
(#658).

### For someone contributing

#### Added: a library that signs a side's acceptance result and verifies the partner's

`crates/goat-federation/src/acceptance_sig.rs` signs a phase 14 result with
the side's federation signing key and verifies a partner's under the key
bound to the partner at phase 5. The signature covers a fixed-format
statement whose first line is `goat-acceptance-result/v1` and which names
the agreement, session, attempt, both parties, the echoed challenge and the
sha256 of the exact result bytes. Nothing else the key signs begins that
way, and the package and directory signers refuse it. A result that does
not verify is GB-272, and one from another session is GB-273. No command
reaches the library yet; it is the first part of gate row B2 (#654).

#### Fixed: CI runs on main to the end, and several checks say why they fail

- A run on `main` is no longer cancelled by the next push to `main`, so the
  commit a release is tagged on keeps its own complete run (#618).
- The playbook syntax step prints each failing playbook's error, and an
  Ansible collection that a timed-out install left half written is
  installed again (#625).
- `.envrc.example` is regenerated, and a check holds it to the environment
  variables the repository reads (#627).
- The filter plugin tests moved out of `ops/ansible/filter_plugins`, so
  Ansible no longer imports them on every playbook run (#626).
- The hermetic deploy job's release re-run and soak cases pass on a run
  that crosses midnight UTC (#621).

#### Changed: the compatibility check holds more of the last release, now goatbuilder/v0.6.1

`ops/ci/check-goatbuilder-compat.sh` compares each build with the last
published release, now `goatbuilder/v0.6.1`. It keeps `-o json` documents
for the verbs that change state (`deploy`, `rollback`, `plan`, `standup`,
`teardown`) and for run journals, and holds a field that only some entries
of a list carry from a reviewed list (`conditional.yaml`). A kept command's
exit code changes only with a reason in `exit_changed`, and a value a flag
accepted in the last release is still accepted. The published binaries'
checksums are one list, `crates/goatbuilder/tests/upgrade/releases.sha256`,
which the upgrade tests own and the check only reads, and it holds
v0.6.0's and v0.6.1's binaries. The configuration files of both are kept
for gate row A2 beside those of the earlier releases (#566, #617, #562,
#563, #631, #634, #616, #674, #675, #676).

#### Added: contract clause C11, legibility, is written beside C1 to C10

Clause C11 is now in the deploy contract, in `docs/design/goatbuilder.md`
and the contract chapter (`docs/reference/goatbuilder/06-contract.md`):
for every action the tool takes, its command, its inputs with their
sources, and its reason can be read before, during and after the run. Both
name its conformance test, `crates/goatbuilder/tests/legibility.rs`, and
say what each of its four checks requires. C11 does not hold yet: the
checks that fail today are listed in
`crates/goatbuilder/tests/legibility-known-failing.txt` (#647).

#### Changed: a documents-only pull request runs only the documents' configuration examples

`goatbuilder-pr` decides from the pull request's own diff whether it changes
documents only (`ops/ci/goatbuilder-pr-scope.sh`). A documents-only pull
request then runs the check that every whole configuration example in the
documents validates, and not the whole build, test and macOS jobs; a change
to the tutorials or to anything else still runs everything (#685).

#### Fixed: the federation test environment's other clones own their objects

The watcher's preview and reverts and the upgrade unit made `--shared`
clones, which read every object from the source and lose a commit once the
source prunes it. They now use `src_clone_ref` in
`ops/federation-e2e/lib/srctree.sh`: a plain local clone at a branch, tag
or sha, which keeps its objects and refuses a shallow source or an empty
argument before anything is removed. No harness script makes a `--shared`
clone any more (#643).

#### Fixed: the federation test environment's source clone holds every object of the commit under test

The federation test environment builds each commit under test from its own
clone. From a shallow source repository, that clone could miss a commit
that no ref held, so the checkout failed with `fatal: unable to read tree`
and the build found no `crates/` directory. The clone
(`ops/federation-e2e/lib/srctree.sh`, used for goatcore and for the
saltlick directory) is now a plain clone, and fetches the commit by sha
when it cannot read its tree, so it holds the commit's objects itself. A
clone from an earlier run is reused only when it is checked out at that
commit and can read its tree. A failure stops with `no tree for <sha>`
instead of going on to build nothing, and a sha that is not 40 lower-case
hex characters is refused before anything is removed: an empty one would
have named the directory of every cached tree (#638).

#### Fixed: the goat client's doctor tests write their fake netbird from a child process

Two tests of `goat doctor` failed at random: each wrote a fake `netbird`
script and ran it at once, and when another test thread forked while the
script was still open for writing, running it failed with ETXTBSY. A test
helper now writes the script and sets its mode from a short-lived child
process, so the test process never holds it open. Only test code changes
(#314).

#### Fixed: an in-process federation verb no longer writes the process environment

When goatbuilder runs a federation verb in process, phase 3's `init` used
to read `DOCKER_HOST` and `FED_ROUTER_CONTAINER` from the process
environment, so goatbuilder wrote both into it with `std::env::set_var` for
the verb's duration, which every thread shares. The values are now passed
to the measurement (`derive::RouterEnv` in goat-federation), and
`DOCKER_HOST` reaches the container runtime's commands as their own
environment. `goat federate init` reads its environment as before. A test
refuses any `set_var` or `remove_var` under `crates/goatbuilder/src/federate/`
(#641).

#### Changed: the federation test environment's kill-resume aims phase 11's kill

The kill-resume scenario kills phase 11 once the WireGuard role has written
the link's files and before its handler restarts the link, instead of a
fixed delay after the phase starts. The gap that 0.6.1 fixed (#597) is now
found on every run, not by chance (#620).

#### Changed: a changelog entry is a file of its own, and a new ADR's index row is rendered

A pull request adds its goatbuilder changelog entry as a file in
`crates/goatbuilder/changelog.d/` instead of editing `CHANGELOG.md`;
`ops/release/changelog.py` renders the Unreleased section and folds the
entries into a release. The index row of an ADR above 1234 is
rendered from the ADR's own header by `ops/release/adr_index.py`, so adding
an ADR edits no shared file. `docs-guards` checks both (#623, #636).

#### Changed: the pull request template drops its co-author trailer line

The pull request template no longer carries a checklist line about
co-author trailers added by tooling. The rule is unchanged: ADR 0109 still
states it, and `pr-readiness` still refuses such a trailer in a commit
message (#315).

#### Added: the rules that hold while a release is cut

The release procedure (`docs/reference/goatbuilder/02-install.md`) now says
when the tag goes on, and three rules from the version branch's cut-off to
the tag: merges freeze except for the version pull request and the changes it
names; a run on `main` cancelled by a later merge is run again once and is not
a failure; and an engineering question that comes with a recommended option
does not hold the release once 30 minutes pass without an answer, while a
question of policy, cost or people, or about an act that cannot be undone,
waits (#673).

#### Added: rotating the WireGuard peering key, as a library and in the role, not yet on the command line

`rotation::transport_run` rotates a peering's WireGuard key (`wg-fed0`). It
writes `<work>/rotation.json` naming the rotation once, keeps the rotation's
id in `<work>/.rotation-transport` until phase 2 passes, and runs from phase
2. `goat-peering-wg`'s `tasks/transport-key.yml` then sets the key aside once,
in a `.previous-<id>/` directory, and makes a new one, and
`tasks/transport-live.yml` restarts the link while the interface holds a key
other than the one on disk. Without a rotation id, phase 2 never rotates the
key. The `rotate` verb does not call it yet, and the partner taking the new
package is not built (#680).

#### Fixed: standup passes the trunk and the mirror token to its phases as run state

`goatbuilder standup` no longer writes `GOAT_FRESH_SOURCE_TRUNK` and the
pub/sub-state mirror bot's token into its own process environment in the
middle of a run. Both are run state, given to each phase's process as its
own environment. The trunk goes to every phase, as before. The token goes
only to the two phases that read it, the mint step and the mirror play, and
is removed from every other phase's environment, even when the operator's
own environment holds it: least privilege for child processes. A test
allows a process-environment write only in `main`, before any thread
starts (#642).

#### Added: standup's phases are in the phase catalog, and explain answers for them

`ops/phases/catalog.yaml` now describes standup's 14 phases and its named
steps (the image pull and the observability legs, with their joins), each
with what it does and why, what it changes, how to tell it worked, what it
runs, the command by hand and what to do when it failed. A test builds
standup's plan for six site shapes and holds the catalog to it, so the two
cannot drift. `goatbuilder explain standup [<phase>]` answers from the
catalog, by number or name, as it does for federate (gate row F4) (#651).

#### Added: a test that backing out a role-admitted core gives its org fragment back

A unit test holds the back-out to the federation test environment's real
fixtures: admission's `merge_org` turns the core's org fragment from before
the peering into the admitted one, and `backout_core.py plan` turns the
admitted one back into the fragment from before, byte for byte
(`crates/goatbuilder/tests/fixtures/backout-role-core/`) (#547).

#### Added: every whole configuration example in the docs is validated

`crates/goatbuilder/tests/doc_configs.rs` runs every `yaml` block under
`docs/` that holds `schema: goatbuilder/v1` through this build's
`goatbuilder validate`. An example meant to be refused says so, with its
code, on its first line. The two examples that their own release refused,
in the configuration reference and tutorial 00, are fixed, and the test
runs on every pull request that touches goatbuilder or a document (#568).

### To be removed

Nothing.

## 0.6.1 — 2026-11-13

The fix for 0.6.0's known issue: a `goatbuilder federate` run killed in phase
11 now resumes and brings the WireGuard link up. It also carries the first
piece of the two-driver run (gate row B10), which changes `--side edge` on a
peering run and reserves the peering name `import`; see below.

### For someone deploying

#### Fixed: a federate run killed in phase 11 resumes and brings the link up

A run killed after phase 11 wrote the WireGuard link's files, and before it
restarted the link, left the interface with no peer. Resuming with `--from 11`
changed no file, so the link was never restarted and phase 11 refused, then
phase 12. The `goat-peering-wg` role now reads the interface and restarts the
link whenever the interface does not hold the agreed peer and address (#597).

#### Added: a two-driver peering stops at the first phase that needs the edge

A peering may declare `drivers: two` on its own `peerings:` entry (schema
`peering.drivers`, `one` or `two`, default `one`), for a site where no one
machine reaches both the edge host and the core host. Such a run stops before
acting at phase 1 or 2 and hands the edge driver a printed object naming every
command it runs (GB-265, exit 0; with `-o json`, the report's `handoff`
member). A two-driver run that would reach phase 3 or 11 to 14, and a
two-driver `federate deploy`, are refused before acting (GB-267). A controller
whose checkout is not clean gives no object (GB-266). Nothing after the stop
is built yet: the edge driver's run and `import` are refused with GB-267
(#601).

Behaviour changes for every peering:

- `goatbuilder federate <partner> --side edge`, with no other measure flag, is
  refused with GB-267 (exit 1) instead of the uncoded measure-flag message
  (exit 2).
- `import` is a reserved peering name, and a declared peering named `import`
  is refused by the configuration check.
- `goatbuilder federate` gains the subcommand `import` (refused, GB-267) and
  the flag `--expect-commit`.

A peering without `drivers: two` runs as before.

#### Images and roles built from this repository

- `ory-deploy.yml` reads the Postgres superuser password from the site's
  `<SITE>_PG_PASS` in the deploy environment when no `-e` gives it, and checks
  it is set before anything reaches the host. The sign-in provider's secret is
  checked before its file is written, and the migrations and the start carry
  `--no-deps`, so an Ory deploy never recreates `postgres-a` (#593).
- The audit-subscriber role's lifecycle steps run `mc` with a writable `HOME`,
  so they no longer stop at the first step on a host with a new MinIO
  container (#595).

### For someone contributing

- The federation test environment's two-sovereign job runs as a build job, a
  job per scenario and the required check over them, under its unchanged
  name (#602). A script gives each stage a key from its whole input
  directories (#603); reusing a stage's result by that key is not built.
- CONTRIBUTING: a fix shows its failure on main before its pull request
  opens (#588).
- Tests: deploy's success path is held to what it prints and records (#606);
  the federation test environment records a link that does not re-form
  (#600), declares `drivers: two` in its two-driver scenario (#608), and its
  hermetic job bounds and retries its package installs (#548).
- Designs: one path for faults on peers we do not own, ADR 1232 (#594);
  `join-node` builds the whole declared site, designed (#604); island mode's
  pre-minted certificate batch (#605); ADR 1233, a joiner runs the
  replication core, proposed (#607).

### To be removed

Nothing new. `goat federate <verb>` remains announced for removal as in 0.6.0.

## 0.6.0 — 2026-11-13

What changed since 0.5.3, the previous release. Every run that drives hosts
keeps a record, read with `goatbuilder runs`, `show` and `runs diff`, and
every process it starts is named before it prints. `goatbuilder update`
verifies the release signature itself, without `cosign`. Admission keeps
everything else in the core's peerings file and refuses one it cannot read as
literal entries. A back-out reads the core the way admission wrote it and
stops on anything it cannot read. Several peerings each keep their own
directory package by default, which is a behaviour change.

Nothing that is half built ships switched on. Work that was not proven by
this release's cutoff is listed under "Not in 0.6.0" below; no command in
0.6.0 reaches any of it.

### For someone deploying

#### Changed: `update` verifies the release signature itself, and always

`goatbuilder update` now verifies the keyless signature over the release's
`SHA256SUMS` in the binary, with no `cosign` needed and nothing fetched beyond
the release's own signature bundle. Before, the signature was checked only
when `cosign` was on PATH; without it, the update installed with the
signature "not checked". Now an install without cosign enforces it too. A
release whose signature does not verify, or that serves none, is refused
(GB-261), and nothing is installed. Every goatbuilder release published
with a signature (0.4.1, 0.4.2, 0.4.3, 0.5.1 and 0.5.3) verifies.

The signature must be the release workflow's (`goatbuilder-release.yml`) in
the repository `goatbuilder.yaml` names, at the served version's tag. The
Sigstore trusted root is built in. After a Sigstore key rotation, set
`GOATBUILDER_UPDATE_TRUSTED_ROOT` to a `trusted_root.json` that holds the new
key.

#### Changed: a run journal a later goatbuilder wrote is read, not refused

`<work>/state.json` written by a later goatbuilder, with an outcome word or a
field this one does not know, is now read. The word is shown as written
(`14 deferred (written by a later goatbuilder)`), never counts as passed, so a
resumed run runs that phase again, and a rewrite keeps what it does not know.
Only a later schema is refused (GB-182), naming the goatbuilder that wrote it.
A plan a later goatbuilder made is refused by name (GB-201): make a new plan.

#### Added: a record of every run, read with `runs`, `show` and `runs diff`

Every run of a verb that drives hosts writes a record,
`<state>/runs/<id>/run.json` (`goatbuilder.run/v1`, mode 0600), where
`<state>` is `deploy.state_dir`, else `~/.goat/state`. It holds the run's id,
the goatbuilder version and the tree's commit, the verb and its arguments,
the start and end times, the exit code and the error that ended the run, each
phase, and each command with its host, log and exit code. A run that stops
inside a phase writes its record too; a refusal of the arguments before any
phase, and a dry run, write none. The record has a place for the run's inputs
and their sources, but `standup`, `join-node`, `deploy` and `federate` leave
it empty in 0.6.0. A secret's value is never written.

- `goatbuilder runs [--verb V] [--last N]` lists the records, newest first.
- `goatbuilder show <run>` prints one record phase by phase and command by
  command; `-o json` prints the record itself.
- `goatbuilder runs diff <a> <b>` compares two records: arguments, inputs,
  commands in order, and each phase's exit code.

A run is named by its id, a unique prefix of it, or `last`.

#### Added: every process goatbuilder starts is named before it prints

Every child process `goatbuilder` starts goes through one runner. Inside a
run, before the process can print anything, a frame on stderr names the
phase, its purpose, the exact command, the host and its log, under
`<state>/runs/<id>/logs/`, and the process's own output follows live.
`standup`, `join-node`, `deploy`, `federate` and the other verbs that drive
hosts all start their processes this way, and `-v` prints each command a run
starts. Under `-o json` or `-o yaml`, a child's output inside a run goes to
stderr, so stdout carries only the document.

#### Added: a dry run prints the commands the real run executes

`--dry-run` now prints, on a terminal as well as in `-o json`, the command
each step will run, exactly as the real run runs it: every phase of
`federate`, `standup`, `deploy` and `join-node`, verbatim and on one line, so
it can be pasted. What the dry run had to run itself to make the plan, such
as a read-only probe, is listed under "This dry run ran", and what only a
real run will run is listed under "A real run also runs", so nothing the real
run does is left out. `release`'s dry run still describes each step in the
plan's words, and labels them so.

#### Added: a catalog of federate's fourteen phases, and `explain federate <phase>`

Each phase of `goatbuilder federate` is described in one catalog,
`ops/phases/catalog.yaml`: what it does, why, what it changes, how to tell it
worked, and the command by hand. The runbook's phase table is rendered from
it. The other verbs' phases are not in a catalog yet.

`goatbuilder explain federate <phase>`, by number or name, answers from the
catalog, as `explain` answers for an error code, and `goatbuilder explain
federate` lists the phases.

#### Added: a failed federate phase is matched against the error catalog

When a phase of `goatbuilder federate` fails, the end of its logged output
(the last 64 KiB) is matched against the error catalog. The failure then
carries an `interpreted` row: the matching code with its title, likely cause
and fix, the log, the phase's command by hand from the phase catalog, and the
`goatbuilder explain <code>` that tells more. When no known error matches,
the row says so and gives the phase's own guidance. The failure line, the
resume hint and the exit code are as before. Standup, join-node and deploy
do not interpret a failed phase yet (#585).

#### Changed: several peerings each keep their own directory package by default

The peering directory (the `saltlick` directory service, proven against its
v0.5.0 release) keeps one package per counterparty by default, so one
environment can hold several peerings, each with its own package.
`FED_DIRECTORY_PER_COUNTERPARTY` is now on unless set off. **Behaviour
change:** a deployment that relied on one package for every partner sets
`FED_DIRECTORY_PER_COUNTERPARTY=0`.

**With a directory older than saltlick v0.5.0**, which has no package per
counterparty, phase 5 says so (`WARN the directory does not host a package per
counterparty`), publishes to the single package slot, and then holds the
partner's package behind `theirs.pointer.json` until it is confirmed. Nothing
unconfirmed is placed. A party with more than one peering keeps the single
package its first peering published, so it is never replaced (0.5.x replaced
it, which gave the first partner the second partner's package). A later
partner then reads that first package, and its agreement does not match: the
digest compared at phase 6 shows the mismatch, and no data crosses on it.
Before adding a second peering, move the directory to saltlick v0.5.0 or
later. Where 0.5.x
placed the partner's package directly, 0.6.0 stops for a confirmation: confirm
the package on the call and re-run with
`FED_DIRECTORY_PLACE_POINTER_PACKAGE=1`, or keep the 0.5.x behaviour, its
replaced package included, with `FED_DIRECTORY_PER_COUNTERPARTY=0`.

#### Added: phase 3 and phase 1 can run one side at a time

For a site where no single machine reaches both the edge host and the core
host, phase 3's measurement runs in two halves, each on the machine that
reaches its host: `goatbuilder federate init --over-ssh <peering> --side
edge --half-out <file>` measures the edge, and the core side reads that file.
Phase 1's preflight takes `--side edge` or `--side core` in the same way.
The full run does not yet hand over between the two machines.

#### Fixed: admission keeps the other variables of the core's peerings file

On a core deployed by the goat-zenoh role, phase 10's admission writes the
partner's entry into the core router group's `peerings.yml`. It used to
rewrite that file holding only `zenoh_sovereign_peerings`, dropping every
other variable and every comment. It now replaces only that list's block and
keeps every other line byte for byte, so a value such as `0644` is never
written back with another meaning.

#### Fixed: admission refuses a peerings file it cannot read as literal entries

An entry whose `sovereign` was written as a template never matched, so
admission appended a second entry for the same partner. A
`zenoh_sovereign_peerings` written as a template string, a mapping or a
scalar was read as empty, so admission wrote back a file holding this
partner alone. Admission now refuses both forms with GB-237 before anything
is written, and names the entry by its position.

#### Fixed: a back-out reads the core the way admission wrote it

`goatbuilder federate backout <partner>` now passes the same inventories as
the admission (`peering-edges.ini`, then every `peering-*.ini`), so a site
whose hosts are listed only per peering is surveyed. On a core admitted
through the goat-zenoh role, it reads the seed, org fragment and live
configuration at the paths admission resolved, instead of guessing them; a
role core whose paths do not resolve is refused with GB-221. A survey that no
host answers, when this peering's `agreement.json` exists, is refused with
GB-222. A survey row that cannot be read stops the back-out (GB-221) instead
of being counted as absent.

The back-out also takes out the two marker lines admission puts around a
partner's lines in the core's org fragment (`// BEGIN peering <partner>` and
`// END peering <partner>`), so a fragment admitted and then backed out is
byte for byte what it was before. A block that holds anything other than
that partner's lines, begins twice, or never ends is refused, and nothing is
written. Another partner's blocks stay.

#### Fixed: a killed federate run no longer leaves its journal's temporary file

The run that takes a peering's lock removes every `.state.json.<pid>.tmp`
that a killed run left in the peering's working folder, before it reads the
journal, and reports each one as a `journal` row.

#### Fixed: values reach the phases as one word each

Values standup reads from a site's group_vars and inventory, among them
`join_founder_site`, `join_founder_group`, the ACL site and
`public_mgmt_fqdn`, are passed to its planned commands as one shell word
each, as declared values already were. A value containing `$(…)`, a backtick
or `;` is no longer run by the shell. A plain value is written exactly as
before, so existing plans are unchanged. `deploy` passes a group's target to
`ansible-playbook` as two words, the flag and its value, instead of one.

#### Fixed: `update` orders release candidates correctly

A release candidate is now older than its release and older than the next
candidate, so `goatbuilder update` on `1.0.0-rc.1` offers `1.0.0` and
`1.0.0-rc.2` instead of answering that it is up to date.

#### Fixed: every error's "read more" path ships with goatcore

Twenty-five error-catalog entries pointed `explain` at documents that are not
in this repository. Each now names a document that is, on the same subject.
GB-120 now lists `backout` and `rotate` among the reserved peering names.

#### Fixed: the documented signature check matches the release's certificate identity

The by-hand `cosign verify-blob` in the install reference
(`docs/reference/goatbuilder/02-install.md`), the first-run guide and
tutorial 1 gave `--certificate-identity-regexp
'^https://github.com/usareur-af/goatcore/'`. cosign matches that expression
case-sensitively against the certificate's subject, which names the
repository in upper case, so the documented check always failed. The
documents now give the release's own identity:
`'^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goatbuilder/v'`.

#### Images and roles built from this repository

- **The republisher and keyd images built from this release on use
  quinn-proto 0.11.19 and quinn-udp 0.5.16**, for RUSTSEC-2026-0523 (a
  MAX_STREAM_DATA frame can open streams beyond the stream limit),
  RUSTSEC-2026-0524 (a long Retry token can panic or exhaust memory in a QUIC
  client) and RUSTSEC-2026-0538 (a receive loop can spin after a truncated
  datagram). A host runs them once its image pin moves to a digest built
  after this change. goatbuilder does not use them (#590).
- **The edge reads only the configuration path the core router names.** The
  edge role's ingress check reads the core's configuration at the path the
  router's own arguments name (`-c` or `--config` in any of their forms), and
  `/etc/zenoh/config.json5` only when they name none. An attached `-c<path>`
  is read as a path only when it starts with `/` or `.`, never as another
  option's value. Arguments it cannot read, a configuration argument with no
  usable path, two different paths, or an override that contradicts the
  router are now refused with the reason. **Behaviour change:** a core whose
  arguments the check cannot read now stops phase 12.
- **The edge refuses a key storage wider than the key-bundle grant.** The
  comparison of the core router's `keys/` storages with
  `goat_zenoh_edge_key_bundle_key_exprs` reads the core where it runs and
  fails closed when it cannot. It refuses every storage under `keys/` that
  the grant does not include, not only a literal `keys/**`. **Behaviour
  change:** a core with such a storage, or one the check cannot read, now
  fails the edge role.
- **The Docker apt repository follows the host's distribution.** The
  docker-engine role took Docker's Ubuntu repository for every host, so a
  Debian 13 host's baseline stopped at the apt refresh. It now takes the
  repository from the host's distribution (`docker_engine_apt_distro`).
  Ubuntu hosts render the same source line as before.
- **The status page's list can be refreshed on its own.** A list-only play,
  `ops/ansible/isitup-rows.yml`, renders the isitup status page's probe list
  and recreates only its container when the list changed, reading no
  sign-in secret. `data/meta.json` now records a stamp of the list it was
  rendered from, and `ops/scripts/isitup-list.py check` (or the play with
  `-e isitup_rows_verify_only=true`) fails when a host's list is behind its
  declaration, writing nothing.
- **The pgbackrest role installs `cron`** before writing its backup schedule,
  so a minimal Debian 13 host no longer stops at the schedule task.

#### Known issue: a federate run killed in phase 11 does not bring the link up on resume

If a `goatbuilder federate` run is killed in phase 11 after it wrote the
WireGuard link's files and before it restarted the link, the interface is
left with no peer. Resuming with `--from 11` changes no file, so the link is
not restarted: phase 11 refuses with "The interface does not hold what the
agreement says", then phase 12 refuses. To recover, restart the peering
WireGuard unit on the edge host (`systemctl restart` on the unit the role
names in `peering_wg_service`), then resume with `--from 11`. A run that is
not killed is not affected. 0.5.3 has the same gap. Fixed in the next
release (#597).

#### Fixed: the pre-deploy source check accepts a fix carried in two repositories

The check that runs before every deploy (`ops/scripts/lib/source_of_record.py`,
run by `fresh-source.sh` and by goatbuilder) refused a valid assembled tree
when a pre-disclosure fix carried one patch in goatcore and one in goatstuff
and both touched a file the two repositories share. Each patch is now judged
against its own repository (#368). This shipped in 0.6.0 and was missing
from its notes.

#### Not in 0.6.0

None of these ships switched on, and no command in 0.6.0 reaches them.

- **`goatbuilder inputs` and `goatbuilder why`.** The libraries that list and
  trace every value's source are built; no command lists or traces them yet,
  and no verb fills the run record's inputs.
- **`goatbuilder federate rotate`.** Rotating a peering's leaves is built as
  a library; no command reaches it.
- **The two-driver hand-over in the command.**
- **`--step`.**
- **`status` measured against a standing goatnet.**
- **`goatbuilder grow`, a goatlite becoming a full environment.**
- **Phase catalogs for standup, join-node and deploy.**
- **The back-out measured on running hosts.**

### For someone contributing

- **Compatibility with the last release is checked on every pull request.**
  Configuration files from each published release since 0.4.1 are kept and
  validated (gate row A2); the commands, flags, documents and error codes are
  compared with a baseline recorded from the published 0.5.1 binary (A3,
  A4); and an error code a release printed cannot be dropped or retitled
  (A5). The upgrade tests list the
  published 0.5.3 binaries, and `update` is tested moving a 0.5.1 install to
  this build and back (E3).
- **Deprecation.** ADR 1228 is accepted: a deprecated command, flag or
  configuration field warns for at least two minor releases and 90 days, and
  only a major release removes it. The library that prints the warning is
  built; no command is deprecated with it yet.
- **A stable line that follows releases (ADR 1231).** All work lands on
  `main`. A whole-tree release is the signed tag `goatcore/vX.Y.Z` at the
  commit of the goatbuilder release with the same version, and the branch
  `stable` follows it, moved only by `.github/workflows/stable.yml`. Nothing
  runs until the first such tag is cut.
- **Release notes** from this release on have three parts: for someone
  deploying, for someone contributing, and to be removed.
- **Outside pull requests** carry the label `community`, and
  `CONTRIBUTING.md` says what a contributor can expect.
- **CI.** A workflow that calls another whose permissions it does not grant
  fails a check. The documented `cosign` identities are checked against the
  release signers (`ops/ci/check-doc-signer-identity.py`), and the error
  catalog's full check runs whenever a document changes.
- **The federation test environment** proves one directory package per
  partner against saltlick v0.5.0, backing a peering out to the hosts'
  state before it, each key rotated in turn on a running peering, a peering
  finished by a released goatbuilder, and a flow monitor that measures
  whether data keeps arriving while a step runs.
- **Tests.** A test that writes a stand-in script and then runs it writes it
  from a child process, so another test thread can no longer make running it
  fail with ETXTBSY. goatbuilder's unit tests pass the environment they need
  instead of setting it; the standup bats test has a home of its own; the sshd and
  Ansible tests fail instead of skipping when their tools are missing; and
  the back-out tests remove their working directories.
- **Dependencies.** The quinn-udp dependency of the `goat` client and
  panoscope-core (through zenoh) and of goat-relay moves to 0.5.16, for
  RUSTSEC-2026-0538 (a receive loop can spin after a truncated datagram), and
  goat-relay's quinn-proto moves to 0.11.19, for RUSTSEC-2026-0523 and
  RUSTSEC-2026-0524. goatbuilder does not use them (#590).
- **Libraries.** An error-catalog entry printed as a document carries its
  version (`goat-errors.entry/v1`); `explain` does not print it yet.
- **Design documents.** The 1.0 gate gains group H (a node on a phone) and
  group I (a joined site that runs cut off), and rows B1, B3 and E4 are
  stated. ADR 1229 is proposed. The island-mode documents say that the
  administration surfaces run at one site per goatnet until ADR 1165 lifts
  each write class.

### To be removed

- **`goat federate <verb>`**, in the `goat` client, as announced in 0.5.0:
  it still runs and names the `goatbuilder federate` command to use. It is
  removed from `goat` no earlier than 30 days after 0.5.0, and not before one
  peering between two standing environments has been completed with
  `goatbuilder federate`.
- Nothing in goatbuilder.

## 0.5.3 — 2026-11-12

0.5.2 was tagged but never published: its release run stopped at startup,
because the shared release workflow's docs job asks for `packages: read` and
neither release workflow granted it. 0.5.3 is the first published release of
everything in 0.5.2 below, plus that fix and the fixes merged since.

### Fixed: the release workflows grant what their shared workflow asks for

`goatbuilder-release.yml` and `goat-release.yml` now grant `packages: read`,
which the docs job of `_release-binary.yml` needs for the project's package
cache.

### Fixed: declared values reach the phases as one word each

The goatlite's administrator address reaches the bootstrap phases through the
environment as data, never through the shell, and a bootstrap command run
without that variable is refused, naming it. `join-node`'s founder site, SSH
user, AWS profile and enrolment name are passed the same way, including the
line run on the new node.

### Fixed: `verify` reads a failed ledger read as unknown

A host whose ledger could not be read is reported as unknown, not as not
converged.

### Changed: `rotate` is a reserved peering name

A `peerings:` entry named `rotate` is refused with GB-120, as the other
words of `goatbuilder federate` already were, because `goatbuilder federate
rotate` is the stage that rotates a peering's keys (#493). This shipped in
0.5.3 and was missing from its notes.

### Fixed: a federate run keeps its derived values out of the process environment

The values `goatbuilder federate` derives (phase 1's inputs,
`GOAT_PROFILE_DIR` and `FED_EDGE_GROUP`) are kept in the run's own
environment and passed to every process the run starts, instead of being
written into goatbuilder's process environment (#498). Within one run, the
same values reach the same commands as before. This shipped in 0.5.3 and was
missing from its notes.

### Fixed: the republisher warns when a release stops taking new keys

When an agreement's `envelope.distinct_keys` ceiling is reached, the outbound
republisher refuses each new wire key, as before, and now logs that refusal
at WARN, at most once a minute, instead of at debug level only. The warning
names the release, never the key. Keys already admitted keep flowing (#500).
This shipped in 0.5.3 and was missing from its notes.

## 0.5.2 — 2026-11-12

The federation documents corrected against the code, declared values passed
to standup's phases as one word each, `status` read from the hosts themselves,
an edge ingress check that now runs when the core is on its own host, and
several smaller fixes.

### Added: `status` reads real hosts

`goatbuilder status <env> <component>` now reads each member group's hosts the
way `diff` reads them, and grades each host by `verify`'s rule: the declared
digest and a converged action. A host that cannot be read is reported as
unknown, never as converged or not provisioned.

### Fixed: declared values reach standup's phases as one word

A declared state directory, AWS profile or other path is passed to each phase's
shell as one word, exactly as declared. A value containing a space, a quote or
`$(…)` is no longer split or run by the shell. A plain value is written exactly
as before, so existing plans are unchanged.

### Fixed: an edge's ingress check reads the core on its own host

When the edge and the core run on separate hosts, the edge role's ingress check
used to find no core, print a skip, and let phase 12 pass with a core whose only
store was `from/**`. It now reads the core on the core host, at the
configuration path the router was started with, and a check that cannot run
fails phase 12 instead of skipping. **Behaviour change:** a deployment whose core
keeps only a broad `from/**` store, or whose core cannot be read, now stops at
phase 12.

### Fixed: `validate` names GB-025 on every failing row

Each failing row now starts with `GB-025:`, so `goatbuilder explain GB-025`
applies, in the text output and in `-o json`.

### Fixed: `release` and `rc.sh` print commits at a fixed length

Both print a commit as 12 characters, so the two avenues print the same line
however large the repository grows, and the release parity check compares them
equal.

### Changed: a recorded key rotation makes phase 3 run again

When a key rotation leaves its record, `<work>/rotation.json`, phase 3 measures
and signs our package again instead of being skipped on resume. Without that
file, every phase's recorded inputs are unchanged, so an upgrade reruns
nothing. No command writes the record yet.

### Fixed: the federation documents match what the code does

The operator runbook, the two-sovereigns and boundary-node tutorials, the
design document, the reference and the roadmap were read against the release
code and corrected. A peering names its `tunnel`, never a `transport`.
`goatbuilder federate plan` writes the plan, and phases 1 to 9 run under
`goatbuilder federate <partner>`. The core router's dry run comes after the
admission is approved. `status` reads the run journal and the evidence, not
the live peering. The run asks at phases 5, 6 and 10. The runbook now lists
the admission settings for a core that the goat-zenoh role does not deploy,
and gives the acceptance session's commands.

### Fixed: GB-129 says when a narrower offer is refused

A peering's `offer:` may narrow what it offers whenever goatbuilder generates
its federation.toml. GB-129 now says that the narrower list is refused only
for a hand-written federation.toml (`federation_toml: hand`), which phase 3
offers whole.

### Fixed: an interrupted phase 8 no longer leaves private keys behind

Phase 8 mints new leaves in a private staging directory, `<out>/.mint-*`, and
renames them into place. A run killed while minting left that directory, and
the private keys in it, behind for good. The next run now removes every
`.mint-*` entry once it holds the output directory's lock and has found no
interrupted rotation to recover. Installed leaves, the CA certificate, the lock
file and a rotation's retained previous set are never touched.

### Changed: CI no longer depends on the Ubuntu archive

When a runner cannot reach Ubuntu's mirror, the jobs that install packages
or build images fail over to the project's own package cache, and say so in
one line. A forced-failover self-test proves that path on a real runner.
This changes how goatbuilder is built and checked, not the binary.

## 0.5.1 — 2026-11-11

The same goatbuilder as 0.5.0. Version 0.5.0 was tagged and its binaries were
built, but its release was not published: the release's documentation job
installs gettext from the runner's Ubuntu mirror, and that mirror did not
answer. 0.5.1 is the first published release that carries everything listed
under 0.5.0 below.

### Fixed: a release no longer waits on a distribution mirror

The release's documentation job uses gettext when the runner already has it,
tries the Ubuntu mirror for three minutes, and otherwise installs it with
Homebrew from the runner image.

## 0.5.0 — 2026-11-11

Federation moves from `goat` into goatbuilder. An operator now federates
with a partner from goatbuilder alone: one decision (the partner, and what
it receives) and two confirmations, typed at the terminal.

### Added: `goatbuilder federate <partner>` runs the whole procedure

```bash
goatbuilder federate xab
```

At a terminal, one run does every phase. It asks for the partner's
verifying key and CA fingerprint (read aloud and typed back) and for the
agreement digest. It then makes the plan, shows it, and asks you to approve
the plan's hash. Next it shows what our core will admit and asks you to
approve that. Our core router restarts only after that approval. The run
then opens the transport, deploys the edge, federates SPIRE, and runs
acceptance last. A run that stops resumes where it stopped (`--no-resume`
starts over), and every phase is safe to run again. Without a terminal, or
in a dry run, it stops at phase 10 and names `goatbuilder federate plan`,
`deploy` and `test` instead. `--no-confirm` keeps the two confirmations by
hand as before. The verified agreement decides what may flow:
`federation.toml` owns the offered release sets, and a `peerings:` entry
(`offer:`, or `--offer`) may only narrow them.

### Added: `plan`, `deploy`, `test`, `status` and `backout`, each on its own

```bash
goatbuilder federate plan xab          # the bounded plan, written to <work>/plan.json with a stable hash; changes no host
goatbuilder federate deploy xab        # carry out the approved plan (--approve-plan <hash>), phases 10 to 13
goatbuilder federate test xab          # acceptance alone; evidence in <work>/evidence/acceptance/
goatbuilder federate status [xab]      # what each peering's journal and evidence say
goatbuilder federate backout xab --dry-run   # survey what backing one peering out removes, per host
goatbuilder federate backout xab       # remove that one peering and leave every other one as it was
```

`deploy` takes the admission by flag too: `--approve-admission <digest>`,
or `--review-in-pr` to write the summary for a pull request and stop.
`goatbuilder federate init|lint|compose|diff|verify|apply` are the package
verbs `goat federate` had, with the same flags and exit codes. They now run
in goatbuilder, and `goat federate <verb>` prints one line naming the
goatbuilder command.

### Added: `goatbuilder federate allocate [<peering>]` writes the per-peering files

```bash
goatbuilder federate allocate xab --dry-run   # show every file it would write
goatbuilder federate allocate xab             # one peering, beside peerings still written by hand
goatbuilder federate allocate                 # every declared peering
```

`allocate` gives each peering its own values: the tunnel interface, the
listen ports, the link subnet, the edge router port and the republisher
metrics port. No two peerings on one machine collide, and a re-run never
moves a value. A peering that already runs by hand keeps its values unless
you pin them or move it on purpose (`FED_ALLOCATE_MOVE`). For a new
peering, `allocate` renders the files a person used to write, for review
and commit:

- its inventory, `ops/ansible/inventory/peering-<edge group>.ini`, beside a
  hand-written `peering-edges.ini`;
- both deployment halves, the edge's and the core's;
- its `federation.toml`.

A peering that already runs by hand keeps its hand-written files.

### Added: values come from the declarations the deployment already has

The run derives what used to be exported by hand. A variable set in the
environment still wins, as an override.

- **Signing key and CA:** `secrets.federation` in `goatbuilder.yaml` names
  the signing key, our CA certificate and our CA key (`signing_key`,
  `ca_cert`, `ca_key`). A relative path is read inside the goat context.
- **Peering directory:** `environments[].peering_directory` names its `url`
  and, when it is not a public one, its `ca_cert`.
- **Machines:** a peering without `hosts:` takes its edge and core from the
  site inventory.
- **Site values and core certificate:** the site values the rendered halves
  need, and the core certificate's names, come from their owners.
- **Phase 14's surfaces:** our core's REST endpoint, the edge log and the
  SPIRE server come from the core and edge declarations.

A declaration that is ambiguous stops with a catalog error that names
what was looked for and where.

### Added: admission on a core deployed by the goat-zenoh role

On a core deployed by the goat-zenoh role, phase 10 needs no restart
command. Admission finds the core router's inventory group, its `site_id`
and the role's play from the role's own declarations. It reads and places
the org fragment at the role's `goat_zenoh_acl_org_path` on the core host,
and places our router leaf where the role reads it. It writes the partner
into the role's `zenoh_sovereign_peerings`
(`group_vars/<core router group>/peerings.yml`) as part of the reviewed
change. It runs the role's play with `--check --diff` as the dry run, then
for the restart. The slot check is not applicable when the core keeps no
committed slot list. `FED_CORE_PLAY`, `FED_CORE_RESTART` and the other
`FED_CORE_*` settings stay overrides.

### Deprecated: `goat federate <verb>`

`goat federate <verb>` still runs in 0.5.0 and prints one line naming the
`goatbuilder federate` command. It is removed from `goat` 30 days after the
0.5.0 release, and not before one peering between two standing environments
has been completed with `goatbuilder federate`. After that, `goat federate`
answers only with an error that names `goatbuilder federate`. The script
driver `ops/scripts/peering-standup.sh` stays as it is: documented, not
supported (ADR 1201), running the same fourteen phases.

## 0.4.3 — 2026-11-08

### Changed: `update` takes its release signer from the checkout

`goatbuilder update` verifies a new binary against the repository named by
`repo.release_source` in `ops/goatbuilder/goatbuilder.yaml`, else `repo.source`;
no repository name is compiled in. The config accepts `repo.release_source`.

### Added: `join-node` turns on signal federation for a joiner's core node

After the joiner's Spock wiring, phase 13 runs the signal-federation steps
(docs/design/signal-federation-pair.md): a gate,
`ops/scripts/signal-federation-check.py <site> --peer <founder> --resolve
--require-env`, that refuses a half-configured pair from the repository;
`signal-federation-transport.yml` on the joiner, then the founder;
`traefik-acme.yml` on both; the joiner's relay tunnel; the founder's relay pin
(`relay-ingress-add-site.yml`); and `signal-federation-verify.yml`, which
proves an offer forwarded and delivered. A joiner declaring
`signal_federation_absent_reason` gets the gate and a SKIP line.

### Added: `join-node --via door`

`join-node` gave every play `-i inventory/mgmt-hosts.ini -i
inventory/mgmt-hosts-mesh.ini`, so it ran only from a machine on that
goatnet's mesh. `--via <mesh|door>` (default `mesh`) picks the transport;
`door` gives every play `-i inventory/mgmt-hosts.ini -i
inventory/doors-groupvars.ini` and never the mesh inventory too
(docs/design/env-doors.md). The plan's first line is the door step,
`ops/scripts/door-open.sh <env>`, and a run opens the door before phase 1,
refusing if it does not open.

### Changed: `join-node` phases 2, 6 and 13 at a joiner obs site

- Phase 2 first probes `ssh -o BatchMode=yes <user>@<address> sudo -n true`
  and skips `seed-ssh-key.sh` with a note when it passes (a box installed
  unattended with the operator's key and NOPASSWD sudo). The dry-run prints
  the probe.
- Phase 6 no longer masks every failure of the first `wireguard-kmod.yml`
  pass. It passes only when the run succeeds, or when its sole failure is the
  role's `verify wt0 is kernelspace wireguard` check reporting that `wt0` does
  not exist (the node is not enrolled yet). Any other failure stops the run,
  with the play's output kept in a temporary file the message names.
- Phase 13 for class `obs` at a joiner site (the core group's
  `goatnet_founder: false`) skips `utility-host-bootstrap.yml` (Forgejo, the
  pub/sub state-of-record primary): the state of record stays with the
  founder. The plan line says so, as a `SKIP` phase.

### Fixed: a joiner's bootstrap wires its peers, and Ory replicates both ways

`join-node` (phase 13) and `standup` ran a joiner's bootstrap as
`site-bootstrap.yml -e site_id=<site>`. An extra variable sets site_id on every
inventory host, so the Spock roles' walk over the other sites found none and
wired zero peers. A joiner's passes now run `site-bootstrap-for.yml -e
bootstrap_site=<site>`, which sets site_id as a play variable, or the site's
own `<site>-bootstrap.yml` when it keeps one.

- Ory (Phase 7D) is staged across both sides: pass 3 builds the joiner's
  ory_narrow node and repset only (`-e ory_spock_wire_subscriptions=false`);
  the founder-side mirror now runs Phase 7D as well as 7B
  (`spock-mesh-wire.yml`, `ory_spock_reconcile_history: false`); then a new
  step re-runs `spock-mesh-wire.yml` on the joiner, which subscribes to the
  founder and reconciles revocation history in both directions.

### Fixed: `join-node` runs every node against its own class's group

An obs, breakglass or network-jump node was baselined, kmod-converged and
gated against the site's CORE group: `-e target=<site>_hosts -l <obs node>`
matches no host, so the play passed having done nothing. Phases 3-12 now use
the class's group, and an obs node's config preflight runs as
`standup-config-preflight.py <site>_hosts --obs <site>_obs_hosts`.

- Phase 12 refuses any `TBD_` left in the node's group_vars. It only tripped
  on a line carrying the node's name, which a `mesh_ip_a: "TBD_…"` never does.
- Phase 7 refuses the unnamed default CA (`<mode>-goat-ca-<date>`). It refused
  any `ca_id` starting `dev-`, which is the key-mode prefix every goatnet's own
  CA id carries.
- Phase 8 names the dashboard of the goatnet a joiner enrols into (its founder).
- Phase 1 says the Jetson USB-bridge address applies to a Jetson only.
- Phase 9 passes the goatnet's enrolment apex (`site_enrollment_dns`) and the
  setup key over stdin; it checked a placeholder URL with no key, and its
  command carried an unclosed quote.
- Phase 13 reads secrets inside the play (`lookup('env', …)`) instead of
  `"$(printenv …)"` on the command line, which the calling shell expanded to the
  unresolved `op://` reference before `with-secrets` ran, and put values on argv.

### Fixed: `wireguard-kmod` on a kernel with WireGuard in-tree

A stock distribution kernel ships WireGuard; the role now ends for such a host
instead of refusing for want of prebuilt artifacts.

## 0.4.1 — 2026-11-02

goatbuilder names no deployment of its own: what a person reads uses
placeholders, and `deploy` and `release` honour the checkout's values.

**Upgrading from 0.4.0:** nothing changes for goat, whose values are declared in
`ops/goatbuilder/goatbuilder.yaml`. Another project should declare `deploy:`
(`aws_profile`, `ssh_user`, `state_dir`); with no `deploy.ssh_user`, a real
`join-node` refuses. `fastlane` refuses a checkout with no `repo.source`.

### Changed: goatbuilder names no deployment of its own

Help text, error messages, the error catalog, the reference pages and the tutor
use placeholders instead of goat's goatnets, profile and organisation; lessons
that run against the checkout take their goatnet, site and component from it.
`deploy`, `release`, `doctor`, `federate` and `standup` read the AWS profile
and image organisation from the checkout, so `GOAT_AWS_PROFILE` and `GHCR_ORG`
work on every verb. `deploy.state_dir` declares the local state directory
(undeclared: `~/.goat/state`). See docs/design/goatbuilder-portability.md.

## 0.4.0 — 2026-11-02

Plain pages a person can act on, a `doctor` that prompts for nothing, an
`env-file` default store, placeholder acks refused everywhere, and fastlane
working again with identity and control-plane components refused.

**Upgrading from 0.3.0:** `doctor` checks stored credentials only with
`--credentials`; `fastlane --set` is gone; `--ack "<your name>"` is refused;
a checkout that declares no secrets store now gets `env-file` (goat declares
1Password in `ops/goatbuilder/posture.yml`, so goat is unchanged).

### Added: a project declares how it is deployed

An optional `deploy:` block in `goatbuilder.yaml` holds `aws_profile` and
`ssh_user`. `join-node` reads both and refuses a real run with no SSH user
declared; `adopt` takes the image organisation from `repo.image_namespace`, and
`--env` completion offers the stage names of the checkout. See
docs/design/goatbuilder-portability.md.

### Changed — the human surface (#2341)

A first operator walked `goatbuilder tutor` end to end; everything a person
sees was rewritten against docs/design/goatbuilder-output.md. `-o json`,
`-o yaml` keep their rows, with one addition: a check that did not run carries
`"skipped": true`. Piped output is unchanged except that `doctor`, mock `status`
and `federate` print their pages on a pipe too.

- `doctor`: a summary page — how many checks passed, then one entry per problem
  with its fix; `--all` prints every row. Secrets are judged by what this
  machine holds, not what one command loaded, and no fix suggests
  `aws-vault remove`.
- `status` and `diff`: one table (COMPONENT, MACHINE, STATE, RUNNING,
  DECLARED). Pending, drift and unknown are states, never `FAIL`.
- `history`, `promote status`, `survey`, `endstate`, `assay --plan`,
  `explain --list`: titled columns on a terminal.
- `deploy`, `verify`, `rollback`, `release`, `fastlane`: titled checks in plain
  English (stage, wait before prod, test version). A dry run counts its
  commands, lists any secret that would stop a real run, and ends with what
  actually happened. The page keeps one line per machine, and a failure names
  the machine to fix.
- `standup`, `teardown`, `join-node`, `federate`: a plan is a table plus the
  steps you do yourself, laid out like tutor steps, and says up front that
  nothing has run.
- `tutor`: 18 lessons (the old lesson 11 split into three), `--lesson N`
  reopens a finished lesson, each ticked step prints the next command, the
  first page welcomes the learner (the ASCII banner and the progress line's
  goat are gone), and all 29 locales moved with their lessons.
- `completion` survives a closed pipe (`goatbuilder completion zsh | head`).

### Fixed — fastlane works again (#2341)

`fastlane` refused every component: it read the retired `goat-maintainer` GHCR org
first (ADR 1195) and only the newest 40 image versions. It now reads every
page of `ghcr.io/usareur-af` only, honours `deploy_playbook:` through the same
resolver as `push`, refuses a component whose declared rollback is not a pin
revert (ADR 1127), and drops `--set`, which claimed to ship a whole graduation
set while moving one component.

### Fixed — pages that claimed what they had not seen (#2341)

An independent read of every verb's output, and of the diff, found pages that
said things that were not so. Each is now what it observed.

- `doctor` reported "All N checks passed" on a machine whose 1Password session
  was closed and whose credential store was locked, and exited 0 where it used
  to exit 1: not reading a credential (so that nothing prompts for a password)
  had been recorded as a pass. Not checked is now its own state, counted
  separately, named on the page, and shown as `skip` in `--all`. Its component
  count counted rows, so one component on three goatnets read as three; a
  variable templated twice was named twice inside its own count; and a play
  that takes no argument printed a bare `:;`.
- `update --check` answered an HTTP connect failure with an SSH diagnosis,
  because the X-SSH-002 catalog entry matched the bare words "Connection
  refused". Its patterns now carry the port ssh names.
- A machines table counted only the machines it held, so a deploy where two of
  five failed read "3 of 3 converged". A run with a failure in it reads as its
  steps.
- `federate --dry-run` printed "Nothing has run" and created the peering's work
  directory.
- An error document's `Why` listed every cause the error can have, which reads
  as a claim about this one. It is `Causes`.
- `promote review` cut the NEXT column mid-word, which is the only place a row
  says what to do, and then explained a token the cut had removed.
- `survey` ended without a newline, so a shell prompt landed on its last
  command.

### Changed — flags, rows and the tutor's log (#2341)

- `--mock <dir>` is refused by the verbs that do not read a fixture
  (`validate`, `doctor`, `release`, `fastlane`, `pins`, `promote`, `secrets`,
  `endstate`, `assay`, `join-node`, `update`), which used to accept it and read
  the real checkout. The refusal names the fourteen verbs that take one.
- `promote readiness` prints a page on a terminal (how many components are at
  the same version everywhere, how many are mid-release, what to do) instead of
  the 400-line document. A pipe, a redirect and `-o json` still get the
  document, unchanged.
- The tutor's log is written 0600 in a 0700 directory and capped at a megabyte,
  and `secrets exec -- <command>` is no longer logged at all: it carries
  someone else's command line.
- `assay --plan` calls its rows checks, as every other verb does, and prints
  AREA, CHECK and EXPECT; how each check is made stays in `-o json`.

## 0.3.0 — 2026-10-31

Readiness and reversibility before a rollout, a boundary-node worked example,
and `goat`-CLI parity on top of the 0.2.0 verb set.

### Added — `preflight` (ADR 1211)

`goatbuilder preflight <component> --env <env>` prints three facts before a
rollout — State (stateless | stateful), Rollback (pin-revert |
restore-required | none, with the restore pointer and retention window) and
Scope (single | coupled) — and `deploy` runs it as its first (prep) phase. The
facts are declared per component beside `artifact_type` in fleet-pins
(`owns_state`, `rollback`, `restore_from`, `coupled_with`); coupling also
derives from an open graduation set (ADR 1125). An undeclared component fails
closed to stateful / rollback none and grades not-clean (GB-076) — a gap made
visible, never guessed green. A declared rollback is trusted only where it
agrees with the recorded artifact type (ADR 1127's safe-class rule); a
`none`/`restore-required` rollout proceeds on `deploy` only with `--ack`,
written into the deploy ledger row. Both avenues stay coherent (ADR 1201):
`deploy-component.sh --preflight` and `ops/scripts/rollout-preflight.py` print
the same facts.

### Added — `federate --mock`; tutorial 3; in-tree fixture renamed

`federate` now honours `--mock <dir>`, loading the fixture's flat
`goatbuilder.yaml` the way `standup` does, so a worked-example peering is
planned self-contained and an undeclared peering is refused (the plan's
commands still name the repository's own federation scripts). Adds the
boundary-node worked-example step and tutorial 3. The in-tree worked-example
fixture directory is renamed `ops/goatbuilder/fixtures/hello-galaxy/` ->
`ops/goatbuilder/fixtures/goatnet-from-scratch/` (and
`sync-hello-galaxy.sh` -> `sync-goatnet-from-scratch.sh`): in-tree this is only
the tutor's fixture, named for what it is; the standalone `hello-galaxy-*` demo
repos and the tutorial cross-references are unchanged.

### Added — CLI parity with `goat` (`completion`, `docs`, `--color`, `-v`, `--timeout`)

`goatbuilder completion <shell>` prints a shell completion script; `goatbuilder
_complete <site|component|env> <partial>` (hidden) feeds live candidates — the
sites, components and goatnets this checkout declares — to a shell hook.
`goatbuilder docs --markdown` emits the full command reference, walked from the
live clap tree, so it can never drift from `--help`; the committed copy is
`docs/reference/goatbuilder/command-reference.md` and a hermetic test
regenerates it and refuses a diff. New globals: `--color auto|always|never`
(honouring `NO_COLOR`/`CLICOLOR_FORCE`) colours the table's glyph and verdict
only; `--verbose`/`-v` logs the external commands a run shells out to and
`update`'s network phase to stderr (`RUST_LOG=goatbuilder=debug`); `--timeout`
(`GOATBUILDER_TIMEOUT`) bounds the connect/reach phase so an unreachable surface
fails fast, without capping a play or the stall-bounded binary download.

### Added — `update`

`goatbuilder update [--site <site>] [--check] [--force]` replaces the binary
with the release `get.<site>.<zone>/goatbuilder/` serves, as `goat update`
does: `.sha256`, `SHA256SUMS` and (with cosign on PATH) the signature checked
before anything is touched, atomic swap, a 30 s stall bound on the download.
`--check` exits 3 when behind. Other verbs print one behind-version line on a
terminal at most once a day (`GOATBUILDER_NO_VERSION_CHECK=1` silences it);
`doctor` adds a `goatbuilder version` row. New errors GB-072..GB-075. The
platform, version-compare, checksum and replace code is shared with `goat` in
`crates/goat-selfupdate`.

### Changed — phase numbers (breaking for `--from`/`--to`)

Every numbered sequence an operator sees is now whole numbers from 1 with no
gaps and no letters, in both avenues (`goatbuilder` and the scripts).

`standup` and `teardown` (and `goat-standup.sh`, `goat-teardown.sh`):

| Old | New | What |
|---|---|---|
| 0 (gates, incl. 0b host preflight) | 1 | gates: config, inputs, ACL, door, hosts |
| 0 (host baseline) | 2 | host baseline + LUKS |
| 4 | 3 | per-instance secrets |
| 5, 5b | 4 | leaf certs + name snapshot |
| 6, 6b | 5 | mgmt stack, relay-connect |
| 7, 7a, 7b, 7c | 6 | identity stack, re-run site-bootstrap, joiner seed + mirror |
| 9, 9b, 9c | 7 | public TLS + relay tier |
| 10 | 8 | mesh enrolment (MANUAL) |
| 11, 11b | 9 | router + SPIRE |
| 12 | 10 | dashboard + OIDC clients / LAN services |
| 12m | 11 | first login + bootstrap NetBird token (MANUAL) |
| 13 | 12 | declared ACL, service identities, services (the `--parallel` waves) |
| 14 | 13 | acceptance gate (`assay`) |
| 15 | 14 | rescue nodes + cross-goatnet surfaces |

`--from`/`--to` take the new numbers only. A lettered id (`6b`, `7b`, `12m`, …)
and `0` are refused (exit 2) with the phase they became; an old bare number is
read as the new one, so check the table before resuming a run started on an
older binary. The observability legs are named `host` and `stack` (were
`O1O2`, `O3`); their logs are `standup-<site>-obs-host.log` and
`-obs-stack.log`.

`federate` (and `peering-standup.sh`): phases are 1..11 (were 0..10; every
number moved up by one).

### Added

- `endstate <site>`: is the goatnet in its declared end state (ADR 1206)? The
  end state is derived from the site's own declarations and the service catalog
  (`ops/goatbuilder/endstate/catalog.yaml`), so a site without Grafana or the
  sandbox, or on a single machine, says so in its group_vars. Every declared
  service is graded deployed, active, healthy and functional (the assay's rows),
  with its edges: served name and certificate, OIDC client, SPIRE entry; anything
  running that nothing declares is an orphan. Exit 3 while anything is off
  (GB-068), 1 when it cannot run (GB-066); `--facts`, `--assay-rows`,
  `--no-assay`, `--strict`, `--root`. The script avenue is
  `ops/scripts/goatnet-endstate.sh`; `parity-endstate.sh` holds the two alike.
- `assay` runs its Python under the interpreter that has PyYAML (python3 when it
  does, else Ansible's own), as the deploy path does since #2120.

- `assay <site>`: prove a built goatnet layer by layer — every applicable row
  of the acceptance manifest, including the goat CLI rows, graded per layer;
  exit 3 while any row fails or cannot answer (GB-048), 1 when it cannot run
  (GB-049). `--plan` lists the applicable rows; `--values` takes a fixture's
  value set. Standup phase 13 (both avenues) prints the same per-layer table.

### Changed

- The long-running verbs (deploy, rollback, release, fastlane, standup,
  join-node, federate, teardown, apply, assay) hold the Mac awake for their own
  lifetime with `caffeinate -i -w <pid>`, as the shell drivers now do; one
  assertion per run, `GOAT_NO_CAFFEINATE=1` opts out (#2122). `doctor` shows
  whether `caffeinate` is on PATH on macOS.

## 0.2.0 — 2026-10-29

The release that runs the tutorials: every verb the design names is in it.

### Added

- **Sites:** `standup` (founder and joiner sites, `goat-standup.sh` phase for
  phase, `--dry-run`, `--from`/`--to`, `--parallel` phase-13 waves, the
  required-input scan as phase 0's gate), `join-node` (a machine joining a live
  goatnet, node-addition.md as fifteen phases), `federate` (`peering-standup.sh`
  phase for phase), `teardown` (fixture, and `--services` on real hosts).
  `standup --mock` rehearses a site on a fixture.
- **Release ladder as typed verbs:** `pins` (`generate-pins.py`'s resolution,
  `--check`, the typed deviation edits) and `promote` (`graduate.py`
  subcommand for subcommand). `release` and `fastlane` use them in process.
- **Reading state:** `verify`, `diff`, `history`; `plan deploy|rollback` and
  `apply <plan>`, which refuses when a planned fact moved; `adopt`, which
  proposes pins for what hosts already run.
- **Secrets posture (ADR 1204):** `secrets` — the declared store (1Password,
  OpenBao, sops, git-crypt, env-file, env, custom) and `secrets init`, the
  zero-SaaS quickstart.
- **Errors:** `explain <code|text>` over the shared catalog
  (`ops/errors/catalog.yaml`), including another tool's output embedded in an
  error.
- **Learning:** `tutor`, eleven lessons run with the real verbs on fixtures.
- **Languages:** every string in 29 languages; `--lang` / `GOAT_LANG`.
- **Speed:** SSH multiplexing for direct hosts (6.4 s → 1.5 s per Ansible
  call, M-120) and per-phase timing.
- **Tests:** contract clauses C1–C10 as tests; parity gates against the
  scripts for deploy, verify, history, release, rollback, fastlane, pins,
  promote, standup and teardown; the three-tier e2e harness (ADR 1200).

### Changed

- `deploy`, `rollback` and `standup` on a fixture (`--mock`) need
  `--ack "<name>"`; without it they exit 1 with GB-047 before anything is
  published. Every record names its actor (C4).
- Published declarations on a fixture are sealed and ordered (C2, GB-045); a
  fixture's local copy that is ahead of or diverged from its source is refused
  (C3, GB-046).

### Fixed

- `rollback --list` prints one row per ledger entry under either `yq`
  (#2066); a rollback whose target is another image is refused with exit 3.
- `release --from dev` reuses preprod's open record for the same ref instead
  of opening a second one (#2086); a re-declared deviation stays in place, so
  a re-run lands nothing.

## 0.1.0 — 2026-10-28

First signed release: `validate`, `doctor`, `status`, `deploy`, `release`,
`rollback`, `fastlane`.
