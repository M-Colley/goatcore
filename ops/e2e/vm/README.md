# A target type's machine, in a VM

`run.sh <type> --goatbuilder BIN` takes one machine of a target type from a
published Ubuntu cloud image to `doctor --target` (gate J1). It runs the real
goatbuilder and the real plays against a fresh clone whose only goatnet is
synthetic. It needs no root, and changes nothing outside `--work` and its image
cache (`VM_IMAGES`, default `~/.cache/goat-vm-images`).

- The image is held to the release's `SHA256SUMS`, and that file to Ubuntu's
  signature where `gpgv` and the `ubuntu-cloudimage-keyring` package are
  installed. The record says which.
- Every machine is built from the dated Ubuntu in `ubuntu-snapshot`: the
  release's dated cloud-image build (`release-YYYYMMDD/`), and on amd64 an apt
  that reads `snapshot.ubuntu.com` at the pinned time, set by the cloud-init seed,
  so a run never reads an archive that moves under it. arm64 machines keep
  `ports.ubuntu.com`, which the snapshot service does not serve.
  `VM_SNAPSHOT=none` leaves apt on the image's own sources. A pull request moves
  the pins; `tests/test_vm_ubuntu_snapshot.py` refuses a snapshot time older
  than an image it serves.
- KVM when the VM's architecture is this machine's and `/dev/kvm` is usable, else
  emulation. A machine with no emulator for the architecture runs it from the
  container in `Dockerfile`. The record's `accel` says which.
- Several runs may share one machine. A type whose tap interfaces have far ends
  on the loopback (`VM_TAP_FAREND`) takes its port base from `vm_tap_farend_base`
  in `vm.sh`, which holds the base for the whole run, so no two runs are given the
  same ports.
- Each interface has the name the seed gives it (`mgmt0`, `tap<N>`, `link0`) before
  any phase runs. Where cloud-init could not rename one on the first boot (on
  Ubuntu 26.04 the interface is already up), `vm_named` in `vm.sh` restarts the
  machine once, so it boots with the names, and stops the run if one is still
  missing (`tests/test_vm_harness_interface_names.py`).
- `--family <family>` (or `VM_FAMILY`) names the platform family the machine
  declares, one its type declares in `ops/goatbuilder/targets/<type>.yaml`.
  Without it the type file picks: host-class on amd64 and small-computer on arm64
  for billie, first-bite, network-jump, octo-pod and vendor-gateway; small-computer
  for breakglass and network-tap. What `doctor --target --live` must read follows
  the family, not the chip. A family the type does not declare, or a type file
  that takes none, is refused before any VM (exit 2). The record's `family` says
  which.
- `types/<type>.sh` says what the machine needs and what its checks must read. It
  may give the synthetic goatnet release components (`COMPONENTS`, rows of
  `fleet-pins.yaml`) and the pins rendered for the machine's group
  (`GROUP_PINS`), or keep rows of the checkout's own pins (`PUBLIC`, each rendered
  at its fleet pin) and list opt-in components (`OPT_IN`); the public pins are not
  changed.
  Its `type_tree` function, where it has one, writes more of the synthetic
  goatnet's files into the clone before it is committed.
  Its `type_preflight` function, where it has one, checks this machine for what
  the type's steps run here before a VM is made, and the run stops with exit 2
  naming what is missing: `small-computer` runs `tangd` here (packages `tang`,
  `jose`, `socat`).
- The cloud image's disk is not encrypted, so the synthetic goatnet declares the
  machine's group excluded from LUKS (`luks_volumes_mgmt_host: []`, in
  `group_vars/<group>/lab-disk.yml`), as a site with no encrypted volume does;
  phase 5 skips its LUKS steps and says so.

**What a pass is.** `result.json` lists every step and every phase that was not
run, with the reason. One machine alone has no founder to enrol with, so in `run.sh` join-node's
phases 3, 7 to 12, 14 and 15 are not run: a pass is the host baseline, the kernel
modules, the type's own phase 13 and `doctor --target`, and nothing else.

| Type | What its VM proves |
|---|---|
| network-tap | a tap's mode refused before any phase when it is missing or puts management on a tap port (GB-380); phases 1, 2, 4, 5, 6 and 13: goatrope's published release, verified against the pin in `types/network-tap.sh`, its play run from the verified archive, inline. `goatrope check` matches and `doctor --target --live` passes every row but the encrypted root; a second phase 13 leaves the machine alone; declared listening, phase 13 installs it again, the same checks pass, and in 30 seconds neither port sends a frame. join-node phase 13 installs tcpdump and ethtool and loads the watchdog's module first (`network-tap-machine.yml`; the run declares `tap_watchdog_module: i6300esb` and installs nothing itself), which goatrope needs and installs none of. Not run: a feed across the link (each link has no far end) |
| goatrope | a listening tap on two interfaces that also runs goatrope's decode-and-send. Five declarations are refused by `join-node --dry-run` before any phase (GB-605): no `goatrope_extra_toml`, no role beyond the tap, a `[tap]` table, a `[relay]`, and text that is not TOML. Phases 1, 2, 4, 5, 6 and 13 install goatrope from this checkout's public opt-in pin. One `[[send]]` writes three UDP datagrams seen on the link to a file; another forwards 500 numbered ones to a UDP port on the host, where `udp-feed.py` counts each arriving once, and the machine sends no frame on the link meanwhile or while idle. Phase 13 again changes nothing, and `doctor --target --live` passes every tap row (the cloud image's root is not encrypted, so that row fails) |
| breakglass | on the small-computer family (or `--family host-class`), with a second wired interface as its out-of-band link (an address and a default route of its own above the primary's): phases 1, 2, 4, 5, 6 and 13 (its play, the clock step armed as at a site that blocks NTP); acceptance rows `breakglass-clock-recovery-armed` and `breakglass-oob-is-never-the-default-route` pass, and the route row fails once a default route below the primary's is added by hand; `breakglass-oob-binds-no-service` passes, and fails once a service listens on the out-of-band address; `doctor --target --live`'s small-computer rows fail, as a cloud image is not a built Pi; on host-class it reads the encrypted root UNKNOWN |
| network-jump | its play and role brought into the tree from goatstuff at a pinned commit, as an assembled tree has them; the machine runs goatstuff's published connector from the same commit, pinned by its index digest (ADR 1299), and goatstuff's console stub stands in for the herd console and an SSH device: it writes the test SPIFFE material, host key and SSH key the role requires, and its group a member of the goatnet, so `goatbuilder pins` writes it the goatnet's SPIRE images that phase 13's SPIRE agent reads: phases 1, 2, 4, 5, 6 and 13; acceptance row `network-jump-connector-runs` passes, and fails once the container is stopped by hand; `network-jump-accepts-only-ssh` passes, and fails once a TCP service other than SSH listens; then the stub, on the connector's container network so nothing listens on the machine, receives the connector's hello and checks a shell round trip, a session the device closes and an unsupported mode refused, and a device that presents a host key other than the declared one is refused (`hostkey_mismatch`); founder.sh's network-jump leg runs the same connector and stub (`herd-stub.sh`); on amd64 the machine is host-class, on arm64 a small computer, whose `doctor --target --live` rows fail on the cloud image |
| federation-boundary | phases 1, 2, 4, 5, 6 and 13 (the declared skip: `goatbuilder federate` makes each peering from an agreement, so nothing is installed); the machine has no WireGuard interface. A peering over it is not run here |
| octo-pod | phases 1, 2, 4, 5, 6 and 13: octo-pod's published release, verified against the pin in `types/octo-pod.sh` and installed by `octo-pod-deploy.yml`. On the image as published, octo-pod's `apply` fails (it names its Zenoh image by a short name) and the play leaves no file current; given one container search registry, phase 13 installs 0.6.0 and ends in octo-pod's own `verify`, a second run keeps the pod's identity, and `doctor --target --live` fails its automatic-updates row. Then the goatnet's pin moves to 0.6.1 and phase 13 updates the pod by push: the package is 0.6.1, the identity is unchanged, `verify` passes, and the automatic-updates row is ok; a further phase 13 keeps the identity |
| billie | phases 1, 2, 4, 5, 6 and 13: open-billie's published platform at the public pins' signed 0.3.0 release, installed by `billie-platform-deploy.yml` (the package, then billie's own `init`, `apply` and `verify`). With no sensor declared, no `billie-kid-*` unit exists and `doctor --target --live` reads that no kid runs. With one sensor declared (the example kid weather-station-bite, its UDP listener on the VM's second interface at a documentation address), phase 13 installs, configures and activates exactly that kid with `billie-kid-deploy.yml`, `billie kid status` says active, and the doctor's Billie rows pass; a second phase 13 neither restarts the kid nor changes the node's identity. With the declaration removed, phase 13 leaves the kid running and the doctor warns of it. Not run: NetBird enrolment and the fabric's certificates (no goatnet here), a frame through the kid |
| simple-boundary | phases 1, 2, 4, 5, 6 and 13 (`simple-bn.yml`, stage 0, notional input, a stand-in `wt0`); the sender and monitor are active, the monitor answers on the mesh address only, a receiver on the machine gets each feed's CAT034 and CAT048 from its declared source port, and a second phase 13 changes nothing |
| first-bite | phases 1, 2, 4, 5, 6 and 13: first-bite's published release, each archive verified against its own attestation, installed by `first-bite-deploy.yml` with the archive's own installer, capturing on one extra interface; a heartbeat of the release's weather-station dictionary sent on that link is decoded; an undeclared interface, a dictionary the release lacks and settings on another interface are each refused, and a second run passes |
| example-overlay | a synthetic overlay's type (gate J26): its file in `ops/goatbuilder/overlay/targets/`, its play in a synthetic repository at a full commit. Phases 1, 2, 4, 5, 6 and 13; phase 13 runs the play from the fetched copy and the run reads back the file it wrote on the machine; a kept copy changed afterwards is refused before its play (GB-420). Its type file and repository are written into the clone by `type_tree` |
| example-overlay-tag | a synthetic overlay's type whose source is pinned by a signed tag (gate J26): its play in a synthetic repository whose tag is signed with an SSH key made for the run, the type naming the tag and that key's public half. Phases 1, 2, 4, 5, 6 and 13; phase 13 runs the play from the commit the tag names and the run reads back the file it wrote. Then each refused before its play (GB-420), the machine unchanged: the tag's name signed by another key; after the signer moves the tag to a later commit, whose play phase 13 runs, a kept copy of that commit changed afterwards, and the first tag served again under the name. Its type file, keys and repository are written by `type_tree` |
| goat-processors | phases 1, 2, 4, 5, 6 and 13: the runner's public opt-in row, which the synthetic goatnet lists, installs its published release, verified against its Sigstore bundle; its fabric router is a container on this machine. Then the conformance vectors the package carries are compared with the repository's at the release's commit, and the runner's `selftest` must reproduce every one; a second phase 13 passes |
| example-services | a synthetic overlay type whose `services:` list one component of each kind (gate J27): an image whose play is in the tree, an image whose play is in a synthetic repository at a full commit, the public opt-in image node-exporter and the public opt-in release goat-processors-runner (its fabric router a container on this machine). Phases 1, 2, 4, 5, 6 and 13; phase 13 deploys each to the machine with `goatbuilder deploy --node`, which verifies the synthetic goatnet's intent, signed here with a key made for the run; `doctor --target --live` reads all four converged; the containers run their pinned images, node_exporter answers on the machine and the runner's package is the release's; a second phase 13 restarts no container; and with the goatnet no longer opting in to node-exporter, phase 13 is refused before it changes anything (GB-384). Its type file and repository are written into the clone by `type_tree` |
| vendor-gateway | phases 1, 2, 4, 5, 6 and 13: the bridge's public opt-in row, which the synthetic goatnet lists, installs vendor-bridges' picogrid-ecn 0.1.0, its SHA256SUMS verified against its Sigstore bundle, by `vendor-bridge-deploy.yml` with the archive's own `install.sh`; its fabric router is a container on this machine. First the goatnet supplies no configuration for the bridge, and phase 13 is refused before anything is installed (GB-469); then the bridge is installed, its configuration files are root's and read by its group, a weather-station position record published on the fabric reaches the gateway's CoT destination (a UDP listener on the machine), `doctor --target vendor-gateway --live` passes the bridge's row, a second phase 13 leaves the bridge's process as it was, and with the bridge's service stopped the row says so. Not run: the picogrid-ecn destination, which needs the vendor's service and credentials |

## small-computer on a real machine

With `RUN_HOST=<user>@<address>` (see `run.sh`'s header), `run.sh small-computer` runs the type's cases on a real machine in place of the VM (gate row J12 on hardware). Its initramfs is reached as root at the machine's address on port 22 with `RUN_HOST_KEY`, the key whose public half dropbear admits, and held to the dropbear host key the run reads on the machine over its verified SSH; it is never accepted unseen. The Tang server runs on the run's host, listening at `TANG_BIND` on `TANG_PORT` (a free port when not given), and the machine reaches it at `TANG_HOST`. Without `TANG_HOST` and `TANG_BIND` the run stops with exit 2 before it reaches the machine. The cases encrypt the machine's root in place, so the machine is a lab one, kept for the run (`tests/test_vm_type_run_real_node.py`).

## A prepared image

`prepare-image.sh --arch arm64` boots the published image, upgrades its packages
and writes a prepared image beside it in the cache, with a record: the base
image's digest, the prepared image's own, every package and version, and how long
it took. `run.sh --prepared` boots it only when the published image is still the
one it was made from and its digest is the recorded one. `result.json` says so
(`prepared_image`, `disk_sha256`). The baseline still runs whole and finds nothing
to upgrade, or only what was published since. The vm-types workflow runs the arm64 types on
GitHub's arm64 runner (`ubuntu-24.04-arm`). That runner has no `/dev/kvm` (read on
24 Nov 2026), so arm64 is emulated there as everywhere; `vm.sh` would use KVM on an
arm64 machine that has it (the record's `accel` says which). Measured on a 16-core machine with other work on it: making the image took 45 minutes for the upgrade; from it, the baseline takes 15 minutes, where from the published image it had not finished after an hour.

## A founder

`founder.sh` runs the phases a lone machine cannot: a goatlite founder, then one
cloud-image machine through join-node, on a private segment of VMs.

```bash
ops/vm-image/build.sh --out /path/image
ops/vm-image/zero-saas/lab.sh prepare-laptop --work /path/lab
ops/e2e/vm/founder.sh --work /path/lab --image /path/image/goatlite-ubuntu-24.04-amd64.qcow2 --record /path/record \
  [--phase-11-stand-in [--joiner-site beta]] [--keep]
```

`--arch arm64` and `--ubuntu 26.04`, given the same to all three commands, run the
founder, the node and every `--then` machine as arm64 VMs of that Ubuntu release, on
an arm64 machine with KVM (built; not yet measured). The emulator and its machine line
come from one place, `vm_machine` in `vm.sh`: q35 for amd64, virt with UEFI firmware for
arm64. The phone's stand-in (`--node-image debian-13`) and `--then first-bite` are
amd64 only, and refuse `--arch arm64`.

Three shapes, each named in the record (`declared_stop`, `node_site`, `stand_ins`,
`declarations`, `not_run`):

| | Run | Lab stand-ins | Not run |
|---|---|---|---|
| no flag | standup 1 to 6, 9 and 10 (a LAN site has no 7 or 8); the founder's own enrolment, with standup phase 8's play; join-node 1 to 12 for a second core machine at the founder's site. **It stops before standup phase 11, a person's step: the declared stop** | the group the founder's peer holds, which phase 12 makes: one group, no policy, written to the database | standup 11 to 15; join-node 13 to 15 |
| `--phase-11-stand-in` alone | nothing: refused before any VM, naming `--joiner-site <site>`. Past phase 12 a second core machine at the founder's site is its streaming standby, which the harness does not declare, and join-node phase 13 refuses it (GB-440). `--phase-11-self` alone is refused the same way | — | everything |
| `--phase-11-stand-in --joiner-site beta` | the whole standup; the founder's enrolment; join-node 1 to 15 for the first core machine of a new site `beta` that joins the founder's goatnet, then `doctor --target core` | the person at phase 11 (`ops/vm-image/zero-saas/laptop-phase11.sh`, lab only: a browser signs in with the one-time password, phase 10 runs once more, the service user and its token are made in the dashboard); the founder's peer put in the site's `<SITE>-INFRA` group through the API, since no phase gives it a group and join-node phase 10 mints the node's key with that peer's groups | what the run did not reach |
| `--phase-11-stand-in --joiner-site beta --write-classes 2` | as above, with `island_write_classes: [2]` in `group_vars/all.yml` (its one line for it, never a `group_vars/all/` directory, which would hide that file), which every host of the goatnet reads, so join-node phase 13 also builds beta's id console and onboard runner where the goatnet turns them on (gate rows I3 and I4). Beta turns its runner on (`onboard_runner_enabled: true` in `group_vars/beta_hosts/zz-vm-admin-surfaces.yml`), and before join-node the laptop installs its own `goat`, built from this checkout, at `/usr/local/bin/goat` on beta's node (step `host-goat`, offline), which the runner bind-mounts. The founder goes live with its runner too, after its console: the laptop's `goat` on its core (step `founder-host-goat`), `onboard_runner_enabled: true` in `group_vars/<founder>_hosts/zz-vm-admin-surfaces.yml`, then standup phase 12 again (step `founder-onboard-runner`), so an approval at either site is minted there; the goatnet is born on goat_admin (`admin_stores_shared_database: true` in `group_vars/<founder>_hosts/zz-vm-goat-admin.yml` before the founder's standup, which beta takes with the founder's group_vars, ADR 1296 D1) and both sites name `goat_admin` in `spock_mesh_databases`, its sets `portal_registry` and `id_console` (spock-mesh-peering's `spock_mesh_goat_admin_database`), so beta's portal is built once the hub's slot ranges reach its registry | the same | while the gate G3 record (`ops/ansible/files/island-write-class-g3.json`) has not passed class 2, everything from join-node on: it refuses before any phase (GB-475), and the harness leaves that record as it is Before the join it turns the identity console on at both sites (`ops/e2e/vm/admin-console-declare.py` writes `group_vars/<site>_hosts/zz-vm-console.yml` and lifts the goatlite's absent pin for it), renders the pins and signs the intent again, runs `goatbuilder secrets init` for both sites, mints the console's NetBird identity `console-enrollwatch` at the founder, and deploys the console at the founder, the hub. At beta, join-node phase 13 builds it: its OAuth2 client, `id-console-beta`, is written at the hub (`site-oidc-client-at-hub.yml`), and the console's play runs at beta with that client. |

With `--joiner-site` it declares the site as a person would for a goatlite's goatnet,
which a goatlite does not make: `goatbuilder.yaml` naming both sites; the node's line
with its group under `[mgmt_hosts:children]` and no mesh line before phase 12 writes
it; the goatnet's mesh DNS zone (two services in the founder's `isitup_services`,
then `ops/dns/generate-mesh-hosts.py --init`); the site's group_vars, copied from the
founder's with the joining site's own facts (join-node reads a site's facts from the
top level of its `vars.yml`), binding the LAN resolver on the node's own LAN address
(`lan_bind_ip`) and the router on the node's mesh address (`zenoh_listen_host_override:
"{{ mesh_ip_a }}"`, as a site's router binds; the copied values name the founder's
box), mapping its site_id to its DNS zone in `obs_colocated_site_zones` (so `join-node` builds
the obs stack on its core node, the site having no obs host of its own), signing in at the founder's public `oauth2.` name with
the goatnet's CA in `netbird_mgmt_trust_certs`; its ACL assertions, `netbird_acl_tests.<site>`
in `ops/warrant/rule-intents/netbird-acl.yaml`, written with `goatlite-render.py`'s
`acl_tests_block` as the render writes the founder's (the copied group_vars declare
`assay_probe_enabled`, which phase 1 refuses without them); and its certificate manifest
under the goatnet's CA. For the founder it declares where machines enrol and the client they
enrol with. For both, it declares the replication that join-node phase 13 wires, as a goatlite's
growth declares it ([goatlite-growth.md](../../../docs/design/goatlite-growth.md#5-the-database-one-site-to-two)):
`participates_in_spock`, an explicit topology naming the other site, and `ory_spock_enabled`; both sites name the founder site as the goatnet's hub (`goatnet_hub_site`) and each names itself (`goatnet_site`), as Spock node names, with the same slot ranges at both (`goatnet_slot_ranges`, the founder's portal pool split in half), in `zz-vm-hub.yml`, without which no site can make a platform admin (ADR 1205 D10). With `--then obs` (it needs `--joiner-site`), a fourth VM at 10.88.0.4 is an observability machine that joins the joining site once its core has passed `doctor --target`, as a person adds one to an existing site: the harness declares `has_obs_host` for the site, the machine's line in its own `[<site>_obs_hosts]` group (not a child of `[mgmt_hosts]`, as `obs-host-bootstrap.yml` requires), and `obs_scrape_targets` naming the core's exporter at its mesh address (read from the mesh inventory phase 12 wrote; `join-node` binds the core's exporter there only, and the obs machine reaches it INFRA to INFRA). It also turns the site's Prometheus, Alertmanager and Grafana on (`prometheus_enabled`, `alertmanager_enabled`, `grafana_enabled`), so phase 15 grades the observability rows rather than reading them N/A, and declares the founder's machine as the obs machine's dead-man watcher: off the joining site (`deadman_watch_enabled`, `deadman_watch_off_site`, the obs machine as its expected source), deployed by `deadman-watch-deploy.yml` before the obs machine's phase 13, with the obs machine's `deadman_webhook_url` pointing at it and a per-run token that only the laptop holds; the record checks that no log holds the token (`deadman-token-in-no-log`). That is the lab's placement: a goatnet puts its watcher on its relay-health box (standup phase 12), which the lab does not have, and with no paging key set the watcher pages nobody. Then it runs `join-node --class obs` phase by phase and `doctor --target obs`. The obs type's utility leg is the joiner's declared skip. With `--then goat-processors` (gate J11) the fourth VM is a goat-processors machine instead: the harness adds the type's NetBird group, FUSION, to the goatnet's taxonomy and a rule letting PLATFORM-ADMIN reach it on tcp 22, not bidirectional (ADR 1275 2d; `join-node` refuses the type without them, GB-431), applies them with standup phase 12 again, declares the class at the joining site, lists `goat-processors-runner` under the goatnet's `opt_in`, and gives the machine its own `[<site>_goat_processors_hosts]` group with `platform_family: host-class`, the site facts its plays read and the runner's configuration (no fabric section and no fabric output, so its doctor has no router to find, with the correlate and quality packs); then it runs `join-node --class goat-processors` phase by phase and `doctor --target goat-processors`, checks the runner is active at the pinned version, and runs the row's acceptance: the conformance vectors the installed package carries are byte for byte the engines' repository's at the release's commit (read by this host from that commit), and the runner's `selftest` replays every one of them and matches each. With `--then breakglass` (it needs `--joiner-site`), a fifth VM at 10.88.0.5 is a break-glass machine (ADR 1114) that joins the founder's site once the node has passed `doctor --target`: its second interface is the out-of-band link, QEMU's user network on 198.51.100.0/24 at a route metric above the LAN's, standing in for a bearer with its own way out (the record names it); the harness declares `has_breakglass_node` for the founder's site, the class there in `goatbuilder.yaml`, the machine's line in `inventory/<site>-breakglass-nodes.ini` and its `breakglass_oob_interface`; then it runs `join-node --class breakglass` phase by phase through phase 15's rows (the mesh row and ADR 1114 section 5's dual-homing rows) and `doctor --target breakglass`. Before any `--then` leg the operator machine trusts the goatnet's root, as section 6 of the goatlite tutorial has the person do; the break-glass leg needs it because its phase 15 runs the founder's own rows and the relay row judges the certificate by the system's trust. `doctor --target breakglass` reads UNKNOWN for the type's encrypted root on the lab's unencrypted VM, so the step passes only when that is the one check it refuses (the record lists it as not run). It needs a goatlite whose ACL carries the BREAKGLASS tier, or phase 1 refuses (GB-431). With `--then network-jump` (it needs `--joiner-site`), a sixth VM at 10.88.0.6 is a network-gear jump box (ADR 1131) that joins the founder's site the same way, into NETWORK-JUMP alone, which nothing reaches (ADR 1280): the harness declares `has_network_jump_node`, the class at the founder's site, the machine's line in `inventory/<site>-network-jump.ini` at its LAN address (where `join-node` finishes it, GB-432), and the connector's values; brings in goatstuff's play and role at the commit `types/network-jump.sh` pins; and runs goatstuff's published connector and console stub as that file pins them, each image's digest read from its registry first. The stub writes the test SPIFFE material, the device's host key and known_hosts and the connector's SSH key on the machine before phase 13 (`herd-stub.sh`, as the VM type runs it); after phase 15 and `doctor --target network-jump` it receives the connector's hello on the connector's container network and checks a shell round trip, a session the device closes and an unsupported mode refused, and a device with an undeclared host key is refused (`hostkey_mismatch`). The record names the stub as the stand-in for the herd console and the device. With `--then simple-boundary` (it needs `--joiner-site`), a seventh VM at 10.88.0.7 is a simple boundary (ADR 1253) that joins the founder's site the same way, into its own SIMPLE-BOUNDARY group (ADR 1275 2a). A goatlite's ACL has no such class, so the harness adds it as a person adds a class: the group in the goatlite's taxonomy and the rule PLATFORM-ADMIN to SIMPLE-BOUNDARY on tcp 22, one way (what `join-node` requires before it mints the key, GB-431), regenerated and applied by standup phase 12 again. It declares the class at the founder's site, the machine's line under `[<site>_simple_boundary_hosts]`, and that group's `simple_bn` at encryption stage 0 with notional input, as `types/simple-boundary.sh` declares it. The partner's receiver is a UDP listener on the machine itself, started before phase 13 and named in the record as a stand-in; phase 15 runs the simple-boundary acceptance rows, and after `doctor --target simple-boundary` the run reads that each feed's two categories reached the receiver from its declared source port. With `--then vendor-gateway` (it needs `--joiner-site`; gate J19), a tenth VM at 10.88.0.10 is a vendor gateway (ADR 1255) that joins the founder's site the same way, into its own VENDOR-GATEWAY group (ADR 1275 row 2f), which the harness adds to the goatlite's ACL as for the simple boundary. It declares the class at the founder's site, the machine's line under `[<site>_vendor_gateway_hosts]`, and that group's `vendor_bridges.picogrid-ecn` (a CoT destination on the machine, the fabric endpoint and the key expression it subscribes to); lists `vendor-bridge-picogrid-ecn` under the goatnet's `opt_in`, makes the group a member of the goatnet, and renders the pins and signs the goatnet's intent again, so phase 13 installs the bridge at the pinned, signed release. The fabric is a Zenoh router at a pinned digest in a container on the goatlite's box, on the LAN, and the CoT destination is a UDP listener on the machine; the record names both stand-ins. It runs `join-node --class vendor-gateway` phases 1 to 15 and `doctor --target vendor-gateway`, reads the bridge's installed version, its pin and its service, then publishes a weather-station position record on the router and reads the CoT event the bridge sends for it. With `--then federation-boundary` (it needs `--joiner-site`), an eighth VM at 10.88.0.8 is a federation boundary (ADR 1219) that joins the founder's site the same way. Its key carries no group: the site's membership declaration places its peer in PEERING-EDGE alone, and `join-node` phase 10 waits for that (GB-456; ADR 1275 Decision 4). The harness adds the PEERING-EDGE class to the goatlite's ACL as for the simple boundary, declares the machine under `[<site>_federation_boundary_hosts]` (its VM's host name is its node name, which the declaration names its peer by), and writes `ops/warrant/membership/<site>/` (`converge: enforce`, no person baseline, one `exact: [<SITE>-PEERING-EDGE]` entry). A governed goatnet runs the declaration's converger on its management host on a timer (`warrant-membership.yml`); a goatlite runs none, so while phase 10 runs the laptop runs the same `goat warrant apply --mode enforce --max-changes 1` every 15 seconds, in a goat context that names the goatnet's root as its CA (`ca-roots.pem`), and keeps its log, masked, as `fb-converger.log`; the record names it as a stand-in. Phase 13 is the type's declared skip; then `doctor --target federation-boundary`. With `--class phone --node-image debian-13` (it needs `--joiner-site`), the node is gate row J2's stand-in for a phone's Linux VM: a Debian 13 cloud image pinned by the SHA-512 Debian published for its build, and an `adb` on the laptop that answers what `ops/scripts/phone-node-ssh.sh` asks (the device, the VM's address, a connection to its port 22) with the VM's, so `join-node --class phone --via usb` runs every phase but 2. Phase 2 prepares the phone's VM over the debug bridge and is measured on hardware (gate rows H7 and H8); the record names it as not run, and both stand-ins. With `--then overlay` (it needs `--joiner-site`; gate J26), the fourth VM is a machine of a private overlay's type at the joining site, declared as a goatnet's owner keeps one (`laptop-overlay.sh`, on the operator machine): its type file in `ops/goatbuilder/overlay/targets/`, its play in a synthetic repository pinned by a tag signed with an SSH key made for the run, the class at the joining site in `goatbuilder.yaml`, and its own `[<site>_example_overlay_hosts]` group with `platform_family: host-class` and the site facts its plays read. Every public type's `join-node` plan and the `standup` plan are the same bytes, with the same exit, once the overlay's type file is in place, and the run knows the public types and the overlay's. A source that is not reachable, a missing tag, a tag with no signer and a tag signed by another key are each refused before any phase. Its type declares `EXAMPLE-OVERLAY`, a group of the site's own taxonomy (ADR 1275 row 2e); the harness adds that group to the goatnet's taxonomy and a rule letting PLATFORM-ADMIN reach it on tcp 22, one way, regenerates the ACL and applies it with `standup` phase 12 again, as the goat-processors leg does for FUSION. It runs `join-node` phases 1 to 15, phase 10 minting the machine's key with that group alone, then `doctor --target example-overlay --live`. Phase 13 runs the play from the copy fetched at the tag's commit; the run reads back the file it wrote, and a kept copy changed afterwards is refused before its play (GB-420). With `--then network-tap` (gate J21) a ninth VM, at 10.88.0.9, is a network tap at the founder's site: the harness adds the TAP class to the goatlite's ACL as for a simple boundary (ADR 1275 2b), gives the VM two wired links, `tap0` and `tap1`, each a QEMU hub whose far ends are UDP endpoints on the run's host (`FOUNDER_TAP_FAREND`, default the segment port plus 100; `tap-farend.py`), and QEMU's `i6300esb` watchdog, declares it in listen mode with both ports recorded and `tap_watchdog_module: i6300esb`, lists goatrope's public release row for the goatnet with the tap's group a member, and signs the intent again. It runs `join-node --class network-tap` phase by phase and `doctor --target network-tap --live` (passing when every refused row is the cloud image's unencrypted root), then reads what phase 13 put on the machine, `goatrope check`, that the tap sends no frame in 30 seconds, a feed of 500 frames on each link reaching its far end and recorded on that port alone, nothing of it reaching the other link, and, with the recorders stopped and both ports down, the far end still getting all 500. When a `join-node` phase from 13 on fails, the run reads the node before the VMs go (`ops/e2e/vm/node-diag.sh`: its containers, the router's start time, restart count and recent log, timed answers of its REST admin paths, the zenoh units and their journal, its listeners), with every credential-shaped value redacted, into `join-<n>-node-diag.log` in the record. `--mode sequential|max-speed` passes the run mode to every `standup` and `join-node` the harness runs, and the record's `result.json` names it; without it each verb runs in its own default mode. `--keep` leaves the VMs up after the run, to read or resume by hand. With `--then first-bite` (gate J20) an eleventh VM, at 10.88.0.11, is a first-bite machine at the founder's site: the harness adds the FIRST-BITE class to the goatlite's ACL as for a simple boundary (ADR 1284), gives the VM one wired link, `tap0`, a QEMU hub with no far end, declares `tap0` its capture interface with the release's `weather-station` dictionary, lists the public pins' opt-in first-bite release row for the goatnet with the machine's group a member, and signs the intent again. It runs `join-node --class first-bite` phase by phase and `doctor --target first-bite --live`, then reads the machine's NetBird groups from the founder's database: FIRST-BITE alone.

Before the standup, the harness sets each lab VM's clock once from this machine's
(`lab_clock` in `founder.sh`; offsets in the record's `lab-clock.log`). A QEMU guest
boots from an emulated clock that counts whole seconds, and chrony first starts at
phase 5, whose NTP smoke-test ceiling is 0.1 s. The ceiling is unchanged, and a real
machine named by `--node-address` keeps its own clock.

With `--then network-tap`, `--then network-jump`, `--then breakglass` or `--then federation-boundary`, `--node-address ubuntu@<address>` joins a real machine in place of that VM (gate rows J22, J16, J14 and J9 on hardware; for a break-glass machine `FOUNDER_OOB_INTERFACE` names its second interface, the out-of-band one); there is no default, and the run reaches only the machine named, over SSH as that user, with its host key already known (`FOUNDER_NODE_KNOWN_HOSTS` names the file; it is never accepted unseen). The user is the lab's first-reach account, `ubuntu`, with key login and NOPASSWD sudo: `join-node` reaches every new machine as the project's `deploy.ssh_user`, and the harness refuses any other account before a VM starts. The machine joins the lab's segment at its VM's address through `ops/e2e/vm/node-link.py`: on the run's host the segment end, a process with no root and no bridge, carries the segment's frames to the machine and back as UDP datagrams on `FOUNDER_NODE_LINK_PORT` (default the segment port + 200); on the machine the unit `goat-lab-link` makes the tap device `lan0` at every boot. The laptop's key goes into the user's authorized keys there; the machine is declared as that user, with the small-computer family on a Raspberry Pi and host-class otherwise, and its disk is left as it is: its group declares the exclusion (`luks_volumes_mgmt_host: []`, GB-481), so `join-node` does not manage it, whatever it holds; the run measures the machine's enrolment, not its encryption, and the record names its root device (`real-node.txt`). `FOUNDER_NODE_DATA_DISK=/dev/<disk>` (a jump box, break-glass machine or federation boundary) declares that data disk instead as `join-node` encrypts one: one LUKS volume, `goat-data` at `/opt/goat-data`, with the unlock modes passphrase and tpm2, formatted in phase 5 when the disk holds no LUKS header; its passphrase is made on the laptop for the run and stays out of the record. Before any VM is made the machine is asked about the disk, and the run stops unless it is a whole disk (`lsblk` TYPE disk), with no signature (`wipefs -n`, which only lists) and nothing mounted from it, so phase 5 never formats a disk in use. At the run's end the machine is rebooted once, and the step `real-disk-tpm-unlock` reads the volume open and mounted with no passphrase given and a TPM2 token in its header (`tests/test_vm_harness_node_data_disk.py`). A later run on the same disk needs that passphrase, or the disk wiped again. A real jump box is read before any VM is made: a TCP listener besides SSH and loopback, which phase 15's `network-jump-accepts-only-ssh` refuses, stops the run there, naming each listener's address and process. A real tap takes its ports from `FOUNDER_TAP_PORTS`, its mode from `FOUNDER_TAP_MODE` (listen or inline) and a watchdog module from `FOUNDER_TAP_WATCHDOG_MODULE`, and its management port from `FOUNDER_TAP_MANAGEMENT`: the port the machine's default route leaves by, such as `eth0`, which `doctor --target network-tap --live` checks (default `lan0`, `goat-lab-link`'s tap, right only for a machine with no other route; never one of its ports). Its checks on QEMU's far ends are not run: on hardware the link is fed and counted by `ops/e2e/bench/tap-run.sh`, on the machine as a `--keep` run leaves it. Without `--keep` the run's end takes `goat-lab-link`, its files and the laptop's key off the machine. LAB ONLY: the frames cross the network between the two ends unencrypted (`tests/test_vm_node_link.py`, `tests/test_vm_harness_node_address.py`).

Measured on KVM here, 26 Nov 2026, from a checkout that was main of that afternoon
plus this harness, the phase 11 stand-in's fixes, the client-hold retry, and a
first-render check for phase 9's router in `zenoh-deploy.yml`, which main now has
in its reviewed form; this harness has not run on that form yet.

- founder, every shape: standup 1 to 10 pass with no hook (phase 6 accepts the pinned
  sign-in image; phase 9 renders the router before its portal); with the phase 11
  stand-in, phases 12 to 14 pass.
- `--joiner-site beta`, whole run: 16 of 17 steps; join-node 1 to 12 pass; **it stops
  in join-node phase 13**, at the check that the seed is current (GB-367): the joining
  site's Hydra makes its own signing key before the seed, so `hydra_jwk` differs.
- Found by hand in the kept VMs after that stop, not fixed: a forced re-seed makes the
  tables equal, and a resume from 13 then refuses the seed again (the account is
  populated); run step by step from the check on, phase 13 stops where the seed should
  reach the wire, at the founder, whose `kratos` and `hydra` databases hold no Spock
  node.
- At the founder's own site (`--phase-11-stand-in`, no `--joiner-site`), found by hand:
  join-node phase 13 needs `OWNER_EMAIL` (standup takes goatlite.yaml's admin), then
  the node's management service never starts: a goatlite names its in-compose Hydra
  as the OIDC endpoint, and Ory runs only on `router_role` A.
- Not reached: join-node 14 and 15, the core type's acceptance, `doctor --target core`.

Once the founder has stood up whole (the phase 11 stand-in), the laptop joins the goatnet's mesh as the founder's admin peer (`laptop-mesh-enrol.sh`: the pinned NetBird client from its verified release, the goatnet's root for that client alone, a single-use key with the goatnet's PLATFORM-ADMIN group). From phase 12 on, `join-node` reaches the node at its mesh address over that path, as its default transport assumes of an operator machine; the step and its declaration are in the record.

`goatlite-vm-image.yml` has a job for it, started by hand: three VMs need about 14 GB
of memory, and a hosted runner has 16.

Both avenues and the finish (ADR 1201). `--avenue scripts` stands the founder up with
`ops/scripts/goat-standup.sh` instead of `goatbuilder standup` (the phase-10 re-run of
the phase 11 stand-in follows it). `--acceptance` runs a goatlite's acceptance phase
(`--check`). `--assay` ends the run as tutorial 00 sections 6 and 7 end a goatlite: the
laptop trusts the goatnet's root, the assay's values and probe identity are written,
and `goatbuilder assay` must exit 0. `goatbuilder status` and the standup's phase
timings (`timings.tsv`) go into the record, which names the avenue.

## A peering over two federation-boundary machines

`fed-peering.sh --goat BIN --goatbuilder BIN` (gate J8) builds two
federation-boundary machines at once with `run.sh --keep`, one per synthetic
sovereign. Each gets a second interface, `link0` (`VM_LINK` in `vm.sh`), and the
wire between them is the only path from one to the other: 192.0.2.11 and
192.0.2.12, each machine's public address. It then runs
`ops/federation-e2e/live.sh` scenario 1 against them, to phase 14's strict
acceptance from both sides.

- **The router image.** It is public, and this run holds no token. The image
  is pulled by live.sh's pinned digest into this machine's docker, saved from
  there, and loaded into each machine's docker. The loaded id must be that
  digest. The run then uses `live.sh --images-present`.
- **The binaries** are shipped to the machines, so they must run on Ubuntu
  24.04: built on an Ubuntu 24.04 runner, or the `federation-live-binaries`
  artifact of a `federation-e2e` run.
- **Not like a real goatnet.** live.sh puts each sovereign's core router and
  SPIRE server on its edge machine. Neither machine is enrolled in a mesh.
- **Where it runs.** In CI, the `fed-peering (amd64)` job of `vm-types.yml`:
  it builds goat and goatbuilder on the runner, pulls the image anonymously and
  runs scenario 1. It also runs locally.
- **`--machines-only`** stops before live.sh: the two machines and the wire,
  which need no image.

## Two goatnets with a wire between their boxes

`two-goatnets.sh --work DIR --image GOATLITE.qcow2 --record DIR` stands up two
goatnets at once, `zagros` and `pasture` (`--names A,B`), each by `founder.sh
--phase-11-stand-in --joiner-site beta --keep` from its own overlay of the controller in
`DIR`, so each has its own checkout, secrets posture and goat context. Each goatnet is its
founder's site and a joined site, `beta`, whose first core is the node. Each founder gets its own
laptop port and LAN segment from `--port-base` (default 2400). The two boxes share
one wire, `wire0`, at 192.0.2.1 and 192.0.2.2 with no route; the run passes when
both founders pass and each box pings the other over it. `--keep` leaves the six
VMs up and writes `kept.txt`; without it they are stopped by their recorded pids.

It is the environment for a peering between two goatnets stood up apart, the
fallback run for gate rows B9 and C2's tutorial 3: synthetic goatnets on one
machine, driven by one party. It is not two standing goatnets run by two parties,
and its `result.json` says so.

`founder.sh` takes the two settings it needs: `FOUNDER_NET` names the goatnet
(default `zagros`), and `FOUNDER_BOX_WIRE="<local udp port>:<remote udp port>
<address>/<prefix>"` gives the box the wire. Unset, a run is as before.
