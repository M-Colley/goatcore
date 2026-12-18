# Target types and platform families

A machine is one platform family (its hardware) carrying one target type (its
role). Each is a data file: `targets/<type>.yaml` here, `families/<family>.yaml`
beside it. `goatbuilder join-node --class <type>` and `goatbuilder standup`
read them. A new type is a new file.

| Where | What |
|---|---|
| `ops/goatbuilder/targets/`, `families/` | the types and families this repository ships. goatbuilder also carries them, for a checkout with no such file; a checkout whose directory has any reads only its own there |
| `ops/goatbuilder/overlay/targets/`, `overlay/families/` | a private overlay's own types and families. A name goatbuilder or the tree already has is refused (GB-374) |
| `ops/goatbuilder/schema/target-type-v1.schema.json`, `platform-family-v1.schema.json` | the two schemas. An unknown field is refused (GB-374) |

In an assembled tree (`.goat-assembled`) the first row's files must be
goatcore's: byte for byte the marker's `goatcore_ref` commit, read from the
tree's own git, or that commit plus the recorded pre-disclosure patches. Any
other file there is refused (GB-378), and so is a `goatcore_ref` that is not a
commit id of 40 hexadecimal characters. A plain checkout's files are read as
they are. A tree assembled from local directories plans and does not run. The
rule keeps an overlay from replacing a type by accident; a tree without the
marker is a checkout, so it is not a control against someone who edits the tree.

## A type file

| Field | Meaning |
|---|---|
| `type` | the name, and the file's stem |
| `families` | the platform families the role accepts; never a model. A family with no file is refused (GB-375) |
| `group` | the inventory group; default `{site_us}_<type, - as _>_hosts` |
| `preflight` | the target of `standup-config-preflight.py`; default `{site_group}` |
| `inventory` | an inventory of the type's own, read when the checkout has it: every play from phase 5 on is given it after `mgmt-hosts.ini` and before the transport's override, so it may be the only file that names the type's machines |
| `reach` | how `join-node` reaches the machine once it is enrolled (phases 11 to 14). `mesh` (the default): at the mesh address phase 10 records. `declared`: at the address the site declares for it in the type's `inventory` (`<machine> ansible_host=<its LAN or out-of-band address>` under the type's group), for a machine nothing may reach over the mesh; the type's inventory is then given last to the plays of phases 11 and 13, phase 12 holds the machine to that address and not the mesh one, and phase 14 reaches it there. Without one, with one that is not an address or is the machine's mesh address, or with `--address` naming another, a run that reaches phase 11 is refused at its first phase (GB-432). network-jump is `declared` (ADR 1131) |
| `site` | the group_vars key that declares the machine (`declared_by`), the key that says why a site has none (`absent_reason`), and where `standup` builds it: `phase-14`, or `obs-legs` (obs alone) |
| `converges_as` | the type runs another type's phases, in the same group |
| `encryption` | the minimum encryption scope a machine of the type requires (`root`). Each family the type accepts must have a model that delivers it (GB-425, below). `doctor --target` names it from the checkout as UNKNOWN; `--live` reads the root of each network tap and each small computer instead |
| `declares` | what a machine of the type declares in its host_vars besides its family: `tap`, `sensors` or `decode-and-send` (below) |
| `inputs` | values of the site's configuration a machine of the type needs before it is changed: each `var` (an Ansible variable), the values in `refuse` that are a role's placeholder, and `why`, what to set. Each is read where Ansible reads it for the machine, as `platform_family` is (below); a templated value is taken as set. One unset or refused is refused before any phase (GB-414): by `join-node`, a dry run too, and by a `standup` run that reaches phase 14. `join-node` prints each as a `declared` row, and `doctor --target` as an `input` row. `kind: list` takes a YAML list in host_vars or group_vars: an empty one is the role's default and refused, and so is a value that is not a list; the row counts its entries. network-jump needs `herd_connector_image`; obs needs `obs_scrape_targets` (a list), which `standup`'s obs leg does not ask for before its run, since on an internet site the core's mesh addresses it names exist only from phase 10 |
| `mesh_groups` | the NetBird groups a machine of the type joins, as suffixes of the taxonomy prefix of the account it enrols into (`<PREFIX>-<SUFFIX>`, `ops/ansible/netbird_acl_taxonomy.yml`). `join-node` phase 10 mints the node's setup key with exactly these, read by name from the NetBird database, and refuses before any key exists unless each is there once. Without it a type takes the founder peer's groups (the site's INFRA group) only when it is `core` or `phone`; any other is refused (GB-430). Only a node-class tier whose reach its own ADR bounds may be declared, and only by the type that ADR names: today `BREAKGLASS`, by the breakglass type alone (ADR 1114 §2), or the substrate tier for the one type a decision puts there, `INFRA` for obs alone (ADR 1275), or the gear class a decision names for one type, `FUSION` for goat-processors alone (ADR 1275 2d), or a class a decision makes for one type, `SIMPLE-BOUNDARY` for simple-boundary alone, `TAP` for network-tap and goatrope alone and `VENDOR-GATEWAY` for vendor-gateway alone (ADR 1275 2a, 2b and 2f, none delegable), or `FIRST-BITE` for first-bite alone (ADR 1284, not delegable), or `SCAPEGOAT` for scapegoat alone (ADR 1300, not delegable), or `PEERING-EDGE` for federation-boundary alone (ADR 1219), which the membership declaration places and no key carries: phase 10 enrols such a machine with no group and waits until it is placed in exactly the declared groups (GB-456; ADR 1275 Decision 4); no other type may declare any of them, an overlay's included, and only where the site's taxonomy has the group and a rule of its rule intents declares PLATFORM-ADMIN reaching it, one way (ADR 1114 §2: `action: accept`, `protocol: all` or `tcp` with port 22, `bidirectional: false`; a drop rule, a mention as a source only, a rule whose ports leave out 22, a bidirectional rule and a qualified name such as `HOST:BREAKGLASS` do not count); a core or phone type declares none; otherwise the run is refused at its first phase (GB-431). `NETWORK-JUMP`, by the network-jump type alone ([ADR 1280](../../../docs/adr/1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md)), is held to the opposite check: the site's taxonomy has the group and no rule of its rule intents lets a peer reach it (ADR 1131 §2: reachable by nothing; a rule naming it as a destination, whatever its action, protocol or ports, or as a source of a rule that is bidirectional or leaves `bidirectional` out, refuses the run, GB-431), and its type is `reach: declared`, so join-node finishes it off the mesh |
| `services` | the components of `ops/pins/fleet-pins.yaml` a machine of the type runs. After the phases, `join-node` phase 13 deploys each to the one machine (`deploy --group <group> --node <machine>`), and `doctor --target --live` reads each back. One with no component, group, pin or play is refused before any phase (GB-384); one the pins declare `absent` for the group is skipped. For a type `standup` builds in phase 14, phase 14 deploys each to the type's machines at the site after its plays (`deploy --group <group>`), and refuses one it cannot have before any phase. One whose rollout needs an acknowledgement (ADR 1211) takes the verb's `--ack <name>`; a run without it is refused before any phase (GB-421). Not for a type built in `obs-legs` |
| `may_run` | components of `ops/pins/fleet-pins.yaml` a machine of the type may also run, put on it by `goatbuilder deploy --component <c> --group <group>` and never by `join-node` (a tap that runs first-bite, design section 3.8). The type's group carries their pins beside its own components' |
| `carries` | components of `ops/pins/fleet-pins.yaml` whose pins the type's own phases read, because a builtin or a play installs them (network-jump's SPIRE agent reads `spire_server_image` and `spire_agent_image`; its play installs herd-connector). The type's group carries their pins beside its other components', and neither `join-node` nor `goatbuilder deploy` puts them on a machine as components |
| `checks` | what `doctor --target --live` reads on each machine of the type and holds to its rule: `automatic-updates`, the machine installs security updates by itself (the `unattended-upgrades` package installed and its service enabled, the `apt-daily` and `apt-daily-upgrade` timers on, and `APT::Periodic` asking for both); `billie`, every kid a declared sensor names running (`billie-kid-<kid>.service` active), a running kid no sensor names reported as a warning, and the platform's own `billie verify` passing; `first-bite`, first-bite is installed and capturing as its machine declares (its release in place under `/opt/goat/releases/first-bite/current`, `/etc/first-bite/first-bite.env` capturing on the declared `first_bite_interface`, which is on the machine, and decoding with the installed dictionary when `first_bite_dictionary` is set, and the `first-bite` service active and running); `simple-boundary`, the sender and the boundary monitor running, the receiver file root's alone, the monitor on the mesh address only, and the declared encryption stage's tunnel up (a WireGuard handshake in the last 180 s at stage 1, an installed IPsec child SA at stage 2); `vendor-bridges`, for each bridge the machine's `vendor_bridges` names, an installed version under `/opt/vendor-bridges` that is the version of its release in place, its configuration files `root:vendor-bridges` mode 640, and its service enabled and running as `vendor-bridges` (a machine whose `vendor_bridges` names none fails, GB-469). A fact that cannot be read is UNKNOWN, never a pass. Without `--live` the row says it is not checked |
| `source` | the repository its plays `from: source` are in: `repository` (a git URL with no credential in it), and either `commit` (40 hexadecimal characters) or `tag` with `signer` (the SSH public key that signs the tag). A run of `join-node` or `standup` fetches it before its first phase, below |
| `phases` | what `join-node` phase 13 runs, in order |

A phase entry is one of four kinds. `when: founder` or `when: joiner` limits
it to that kind of site. `when: standby`, allowed only in a type of the core
group, marks an entry run only for a joining site's second core (its
`router_role: B` host beside the site's one A host), in place of every other
entry.

- **Plays:** `label`, and `plays:`, each with `play`, `args`, and `from` when the
  play is not in this repository (`overlay`, `source`, or `owner/repository`).
  Nothing requires the play when the file is read or a plan is printed. A run
  that reaches a missing play is refused before its first phase (GB-377). A
  play `from: source` is a path inside the type's `source:` repository; any
  other is a file of `ops/ansible`, named alone. join-node
  adds `-l <node>`; standup's phase 14 adds no limit, so `args` keep the play
  to the type's group. They are `-e key=value` pairs and nothing else (no
  other option, no `@` file), and exactly one sets target, to `target={group}`
  (a type in the core group may write `target={site_group}`).
- **A built-in step:** `builtin: <name>`, whose logic is goatbuilder's own. A
  name goatbuilder does not have is refused (GB-374).
- **A release component:** `label`, `component: <name>` and `skip: <the reason>`.
  Where the pins have a release pin of it for the type's group, `join-node` adds
  a phase 3 gate that runs `goatbuilder deploy --dry-run` for it (every check
  deploy makes before a host, the release's verification included) and a phase
  13 step that runs its
  play on the machine; where they have none, the entry is a declared skip with
  that reason and what is missing. Not for a type standup builds. In a type
  that declares `sensors`, a component entry may name `sensor_kid: <kid>`: it
  runs only where a sensor the machine declares names that kid, and is a
  declared skip elsewhere (below).
- **A declared skip:** `label` and `skip: <the reason>`.

### A type's plays in another repository

A type may declare `source:` with `repository` and a full `commit`, and mark the
plays that are in it `from: source`. In place of the commit it may name a
`tag` and its `signer`, an SSH public key (`ssh-ed25519 AAAA...`, no comment):
on every run the tag is fetched, must be an annotated tag of that name with one
SSH signature that `ssh-keygen` verifies for that key alone, and the commit it
names is the one used; when the signer tags another commit, the kept copy is
replaced; one made before the tag an earlier run took is refused. A tag with no
signer, a lightweight tag, an unsigned tag, another key's, and another tag
under the name are refused. A tag's name starts with a letter. The signature
does not name the repository, so a signer keeps one key per repository. On the operator's machine, before its
first phase, a run of `join-node` or `standup` fetches that commit with the
person's own git access into `<state_dir>/goat-type-sources/<type>/<commit>`, and
on every later run holds the kept copy to the commit: HEAD is the commit and no
file differs. Each play `from: source` must be a file there. The copy may carry
nothing that would change what goatcore's own roles mean: no directory named
after a role goatcore has, no `group_vars` or `host_vars` (beside a play they
win over the checkout's), no `library`, `module_utils`, `collections` or
`*_plugins` directory, in any case of letters, no link and no submodule, and
nothing where a role of goatcore's reads a file beside the playbook
(`{{ playbook_dir }}/../enrollment/...` and the like): for a play from a source,
`playbook_dir` is the play's own directory in the copy, so such a role finds
nothing there and fails, rather than reading the source's file. The
files are read from the commit's own tree, and an index entry marked so that
git does not compare it is refused. Its plays run with goatcore's
roles first on the roles path, then the roles beside the play, then the copy's
own, and with `-i vars-here.ini`, an inventory that names no host, so Ansible
reads the checkout's `group_vars` and `host_vars`. Anything else is refused
before any phase (GB-420), and each play's command checks the copy again just
before it runs, and refuses a type file that pins another commit than the run's
plan. That check and the play are two processes: files the play reads later
(an `include_tasks`, a template) are read as they are then, so the copy is only
as safe as the state directory is from others who can write to it. A plan prints where the copy is kept and fetches nothing.
goatbuilder holds no credential for the repository. A type `standup` builds in
`obs-legs` has no play from its source.

Text may use `{site}`, `{site_us}` (`-` as `_`), `{site_group}`, `{group}` and
`{founder}`. `{founder}` is several words ("the founder zagros"), so only a
label or a skip reason names it, never `args` or `preflight`.

## A machine's family

A machine declares its family with the Ansible variable `platform_family`. It
is read as Ansible resolves it, highest first: `host_vars/<node>`; the
machine's inventory line, `mgmt-hosts-mesh.ini` before the type's own
inventory before `mgmt-hosts.ini`; its group's `group_vars`, then
`group_vars/all`; its group's `[<group>:vars]`, then `[all:vars]`. In a vars
directory the last file wins. A family its type does not accept is refused
before any phase (GB-376), by `join-node` and by `standup`. A machine that
declares none is not checked, and neither is a templated value or one set only
on a parent group.

A type that converges as another shares its group: a phone sits in the core's
group, so it inherits that group's `group_vars`. Declare a phone's family in
its `host_vars`. At a joining site `standup` cannot tell a phone from a core
machine in that group, so it passes a machine there that the core type or a
type converging as core accepts; at a founder, which has no phone, it asks the
core type alone. `join-node --class` holds a machine to its own type.

A family's `models` are keys of `platforms` in
`ops/bootstrap/hardware-classes.yaml`; each platform is in exactly one family.
Each model maps to its entry, the way a machine of it is prepared up to a
reachable Ubuntu host:

| Field | What it holds |
|---|---|
| `name`, `arch` | the model's name, and `amd64`, `arm64` or `unknown` |
| `firmware`, `boot_media` | one line each: the firmware settings or boot chain, and what the OS is installed from and onto |
| `os` | `image`, one line; `ubuntu`, each release and its state on the model (`measured`, `built`, `designed`, `not built`, `not supported`, `unknown`). `24.04` and `26.04` are always stated |
| `encryption` | `scope`, what the preparation encrypts: `root`, `data` (a data volume, not the root), `none` or `unknown`; `unlock` and `recovery`, how the disk opens at boot and when that fails (`tpm2`, `tang`, `yubikey-hmac`, `fido2`, `usb-key`, `console-passphrase`, `ssh-passphrase`, `cloud-kms`, `phone-unlock`, `unknown`) |
| `extras` | what the model needs beyond the image, one line each: a kernel module, a library, a configuration |
| `builder` | the golden-path builder, a path in this repository, or `none: ` and the reason |
| `directions` | written directions, a path in this repository, where there are any |

A family may instead list its models' names (`models: [rack-1]`), which says
nothing about them. A type's `encryption` is accepted only for families at
least one model of which has that `scope`; any other family is refused when the
files are read (GB-425), and a listed name or an `unknown` scope delivers
nothing. `doctor --target` names the models that deliver it and the ones that
do not. Every value in the shipped files is cited to its source in
`docs/design/goatbuilder-build-targets.md` section 3.1.

## A network tap's mode

A machine of a type that `declares: [tap]` (`network-tap.yaml`) states in its
host_vars how it sits on the link it records. There is no default: `join-node`
and `doctor --target` refuse a machine with no `tap:` or a wrong one (GB-380).

```yaml
tap:
  mode: inline                 # listen (fail-open) | inline (fail-closed)
  ports: [eth1, eth2]          # the link's interfaces
  management: eth0             # management, the mesh, the default route
```

- **listen** fails open: the link does not pass through the machine. It names
  its `source`: `copper-tap` (two ports, one per direction), `mirror-port`
  (one port) or `bypass-relay` (one or two).
- **inline** fails closed: the machine bridges exactly two ports, so the link
  is down whenever the machine is off, restarting or broken. It has no
  `source`. `join-node` and `doctor --target` print `inline, fail-closed` on
  the machine.
- The management interface is never a port. A value is read as written; a
  templated one is refused.

The file is read from `host_vars/<machine>.yml` (or `.yaml`), then the files
of `host_vars/<machine>/` in order; the last that sets `tap` wins.

goatrope installs the tap itself (its ports, the bridge or the egress drop,
the watchdog, the recording ring) at a pinned, signed release. The type names it
as a `component`: where `ops/pins/fleet-pins.yaml` pins the release component
`goatrope` for the tap's group, `join-node` runs deploy's own dry run for it in
phase 3 (fresh source, ladder, digest, signed intent, release, secrets), before
anything on the machine changes, and phase 13 installs it. The play is the
component's own `deploy_playbook`, which brings the tap up, else
`release-file-deploy.yml`, which puts the file in place and starts nothing.
Where there is no pin, phase 13 is a declared skip that says why: goatrope has
no release yet, so a machine joined as `network-tap` today is not a working tap.
A pin that is not a release pin, or a `goatrope` that is not a release
component, is refused before any phase (GB-381), never skipped. No site declares a tap, so `standup`
builds none.

## A goatrope machine

`goatrope.yaml` is a network tap that also runs goatrope's decode-and-send
role. It declares its `tap:` as a network tap does (GB-380), the input
`goatrope_record`, the recording goatrope's play is written from (GB-414 when
unset or empty), and its decode-and-send in `goatrope_extra_toml` (below,
GB-605); a machine that only records the link is a `network-tap`. Phase 13 is the network tap's:
`network-tap-machine.yml`, then the release component `goatrope` where the
pins have one for the type's group, else a declared skip. A goatnet that opts
in to goatrope carries its pin on this type's group too. Its node joins TAP
alone, the network tap's class, while it declares no relay. goatrope's relay
role is not part of the type.

### Its decode-and-send

A machine of a type that `declares: [decode-and-send]` (`goatrope.yaml`) is a
tap that also sends or decodes what it records. Beside its `tap:`, its host_vars
hold the rest of goatrope's declaration as TOML: one or more `[[send]]` or
`[[decode]]` tables (goatrope's `examples/send.toml`). goatrope's play writes
`schema`, `[tap]` and `[tap.record]` from `tap:` and `goatrope_record:` and
appends this text after them, unread.

```yaml
goatrope_extra_toml: |
  [[send]]
  name = "feed-a"
  port = "eth1"
  match = { protocol = "udp", dst_port = 5000 }
  to = ["udp://192.0.2.20:5000"]
```

`join-node` and `doctor --target` print the machine's roles
(`decode-and-send: send feed-a on eth1 to 1 destination`) and refuse, before any
phase (GB-605): no `goatrope_extra_toml`, or one with no `[[send]]` or
`[[decode]]` (a machine that only records is a network-tap); `[relay]`, which is
not built in goatbuilder; `schema`, `[tap]` or a key before the first table,
which would land in `[tap.record]`; a table goatrope's declaration does not
have; TOML that does not parse, or a templated value. goatrope checks each
entry's own keys when it starts. As with `tap`, one host_vars file sets it.

## An octo-pod

`octo-pod.yaml` names the release component `octo-pod`, as the tap names
goatrope. Where the pins have a release pin of it for the pod's group, phase 13
runs `ops/ansible/octo-pod-deploy.yml`: the verified package, then octo-pod's
own `bootstrap`, `init --pod <machine>` for a pod with no identity, `set-site`
where the release has it, `apply` and `verify`. Where they have none, phase 13 is
a declared skip.

The group_vars of the pod's group name the site that receives the pod's data,
which the pod's audit records carry:

```yaml
octo_pod_receiving_site: zagros
```

Unset, it is the group's `site_id`. With neither, phase 13 stops before it
installs anything (GB-653). The deployment's value replaces one set on the pod.

The public pins have no octo-pod row; a deployment with pods declares it in its own:

```yaml
  octo-pod:
    var: octo_pod_release
    artifact_type: release
    owns_state: true             # the pod's identity and what it keeps
    rollback: pin-revert         # the package before; the identity and data stay
    fleet: "USAREUR-AF/octo-pod@octo-pod-v0.6.0@sha256:9a6db6919fad34486a6643066a30e26b487e7e4f9307ac6b62d61d7dcc86a538"
    release:
      checksums: SHA256SUMS
      files: {amd64: octo-pod_0.6.0_all.deb, arm64: octo-pod_0.6.0_all.deb}
      signer: https://github.com/USAREUR-AF/octo-pod/.github/workflows/release.yml
```

The package's name carries its version, so a new pin moves `files` with it.

## A scapegoat

`scapegoat.yaml` names the release component `scapegoat`, as the tap names
goatrope. Where the pins have no pin of it for the machine's group, phase 13
is a declared skip that says which pin is missing, and the machine speaks to
no sensor. A machine of it joins `SCAPEGOAT` alone (ADR 1300), so a site
whose taxonomy or rule intents lack that class refuses the run at its first
phase (GB-431).

## A first-bite

`first-bite.yaml` names the release component `first-bite`. A machine of it
declares, in its host_vars, the interface first-bite captures on, and may name
one of the release's dictionaries (its archive's `dictionaries/<name>`):

```yaml
first_bite_interface: eth1
first_bite_dictionary: weather-station
```

There is no default: phase 13 refuses a machine with no interface, or a
dictionary the release does not have (GB-415). Where the pins have a release pin
of `first-bite` for the machine's group, phase 13 runs
`ops/ansible/first-bite-deploy.yml`: the verified archive, then its own
`deployment/install.sh`, then the settings and the service checked (GB-416 when
the settings file it keeps captures elsewhere). first-bite attests each archive
instead of signing its checksums file, so its row says `bundle: attestation`:

```yaml
  first-bite:
    var: first_bite_release
    artifact_type: release
    owns_state: true             # its settings and dictionary stay on a rollback
    rollback: pin-revert
    fleet: "USAREUR-AF/first-bite@v1.1.0@sha256:b8776f12584ae4bf283ca647b87c86d21b5e0835ff3ae153c4d8e7d89f4bc499"
    release:
      checksums: SHA256SUMS
      bundle: attestation
      files: {amd64: first-bite-1.1.0-x86_64-linux-gnu.tar.gz, arm64: first-bite-1.1.0-aarch64-linux-gnu.tar.gz}
      signer: https://github.com/USAREUR-AF/first-bite/.github/workflows/release.yml
```

The public pins carry this row at `v1.1.0`, opt-in: a goatnet runs it only when its row lists `first-bite` under `opt_in:`.

## A Billie node

`billie.yaml` names the release component `billie-platform` and one entry per
kid, each a release component with `sensor_kid:`. A machine of it declares, in
its host_vars, the sensors wired to it:

```yaml
billie_sensors:
  - kid: weather-station-bite     # a kid the type installs
    listener: wx-udp              # optional: the kid's declared input
    transport: udp                # udp | tcp
    port: 40100                   # the host port on the node
    bind_address: 192.0.2.20      # the node's address on the sensor link
    source_cidr: 192.0.2.0/24     # where the sensor sends from
    interface: eth1               # optional, with address: the sensor link
    address: 192.0.2.20/24
```

No list, or an empty one, is a node with no sensor. `join-node` reads it before
any phase and prints it as a `declared` row; a declaration that is not valid is
refused (GB-470), and so is a sensor whose kid the type does not install
(GB-471). Phase 13 installs the platform where the pins have a release pin of
it for the node's group, and then each kid a declared sensor names. A kid no
sensor names is a declared skip, so a node with no sensor runs no kid. A
declared sensor whose kid has no pin is refused at the run's first phase
(GB-471), never skipped. Each pin is a file of open-billie's one signed
`SHA256SUMS`; the public pins carry the platform and the example kid as opt-in
rows. The plays that call the platform's own commands are not built yet, so a
pinned component's phase 13 puts the file in place and starts nothing.

## Checking a site's machines

`goatbuilder doctor --target <type> --site <site>` (`--node <machine>` for one)
reads the same: each of the site's machines of the type, its declared family,
and the type's plays. It reaches no host.

With `--live` it also reads each network tap over Ansible, changes nothing, and
holds its end state to its declared mode: addresses, what sends, the default
route, the bridge or the egress drop, offloads, the recorder's interface, what
boot waits for, the watchdog and the encrypted root. A fact it could not read is
unknown, which is not a pass.

With `--live` it also reads, as root over Ansible, each machine that declares
the `small-computer` family, and holds it to what its model delivers
(the model's entry in its family's file, with its `end_state:`; one it cannot
read is GB-410): the Ubuntu version and the board; the root on LUKS2 on
the model's disk; the header's primitives (AES-XTS, PBKDF2 with SHA-2, no
unfinished reencryption); every way the root unlocks at boot, each one the
model delivers; FIPS mode (the OpenSSL FIPS provider active, `fips=1`, and the
kernel's mode where the model delivers it; whether the provider holds the
defaults is reported); SSH key-only,
with FIPS-approved algorithms alone; and first boot finished. The collector is
`ops/scripts/small-computer-endstate.py`. A machine whose root was read in
either way has no UNKNOWN encryption row.

## Not built

OS versions, acceptance rows, and `doctor --target`'s checks on the machine
beyond a network tap's end state, a small computer's and a type's `checks:` are
later changes (docs/design/goatbuilder-build-targets.md). The schema takes
no field for OS versions or acceptance rows yet.

`standup` reads which plays each obs leg runs from `obs.yaml`. It keeps its own
leg labels, and it runs every leg at a founder and a joiner alike, as it did
before the type files: a leg entry's `label` and `when` are read by `join-node`
only. Moving them onto the file changes standup's plans, so it is its own
change.

## A vendor gateway

`vendor-gateway.yaml` names the release component `vendor-bridge-picogrid-ecn`, one
vendor bridge (ADR 1255). Where the pins have a release pin of it for the machine's
group, phase 13 runs `ops/ansible/vendor-bridge-deploy.yml`: the verified archive,
unpacked as root with every member judged, then the archive's own `install.sh`, then
the bridge's configuration and its service checked. The configuration is the
goatnet's, in the group's group_vars, with no default (GB-469):

```yaml
vendor_bridges:
  picogrid-ecn:
    gateway: {destinations: [...], mappings: /opt/vendor-bridges/picogrid-ecn/current/share/mappings}
    fabric: "{mode: 'client', connect: {endpoints: ['tcp/192.0.2.10:7447']}}"
    keys: [zagros/site-a/tracks/**]
```

The type declares no NetBird group: no row of ADR 1275 names one for it, so
`join-node` refuses its enrolment (GB-430).
