# Machine names and labels

A goatnet's machines are named `<role>-<slot>-<env>-<site>-<hw>`, and each wears its name on a
label printed from the site's inventory. [ADR 1282](../adr/1282-machine-names-and-labels.md)
is the decision; this document is how each part works and what state it is in.

| Part | Status |
|---|---|
| The vocabulary, `ops/bootstrap/machine-names.yaml` | built |
| The name check, `ops/ci/check-machine-names.py`, run in CI on `ops/bootstrap/examples/` | built |
| The check run by a deployment on its own inventory | built (`--inventory`); not run on any deployment |
| The label sheet, `goatbuilder labels` | built |
| Labelling steps in the site build-out documents | written |

## The name

Five lower-case fields, each `[a-z0-9]+`, joined by `-`, at most 63 characters:

| Field | Value | Example |
|---|---|---|
| `role` | a key of `roles` in the vocabulary | `core` |
| `slot` | `a` or `b` for a paired role (its `router_role`); `01`, `02`, … for any other | `a`, `01` |
| `env` | the goatnet's rung: `dev`, `preprod`, `prod`, or `lab` for a goatnet on no rung | `prod` |
| `site` | the site's `site_name_code`, else its `site_id` | `north` |
| `hw` | a key of `hw` in the vocabulary | `karbon` |

A host site of the synthetic goatnet `zagros` (the example inventory
`ops/bootstrap/examples/zagros-host-site.ini`, site name code `north`, rung `lab`):

| Machine | Name |
|---|---|
| core, designed active | `core-a-lab-north-karbon` |
| core, designed standby | `core-b-lab-north-pi` |
| observability pair | `obs-a-lab-north-karbon`, `obs-b-lab-north-pi` |
| break-glass | `breakglass-01-lab-north-karbon` |
| network jump, built before ADR 1282 | host name `zagros-jump`, canonical name `jump-01-lab-north-thor` |
| two relays | `relay-01-lab-north-vm`, `relay-02-lab-north-vm` |

The slot of a paired role is the role the machine is built as. After a failover the `b` machine
may be live; its name does not change.

A dedicated backup receiver, a machine that holds copies and serves nothing, is not a member of
the pair it backs up. It takes an unpaired role and a number (a role for it is added to the
vocabulary when the first one is built), so a name with `a` or `b` always means a machine that
can take over.

## The inventory

The check and the label sheet read these variables; a deployment's inventory declares them.

| Variable | Level | Meaning |
|---|---|---|
| `goatnet_rung` | site | the `env` field. Required |
| `site_name_code` | site | the `site` field; when unset, `site_id`. It is used in machine names only: `site_id` and the secret and group names derived from it do not change |
| `site_location` | site | the place in words, for the label |
| `router_role` | host | `A` or `B`, on a machine of a paired role |
| `machine_canonical_name` | host | on a machine built before ADR 1282: the name it takes when it is rebuilt |
| `goat_model` | host | the machine's platform in `ops/bootstrap/hardware-classes.yaml`, for the label sheet. Required by `goatbuilder labels` |
| `goat_mac` | host | the confirmed MAC of the machine's persistent port; unset, the label prints a blank MAC line |
| `goat_serial` | host | the machine's serial number; unset, the box label prints a blank serial line |

## The check

`ops/ci/check-machine-names.py` reads an INI inventory, gives each host its variables (its own
line over its groups' `[group:vars]` and `group_vars/` files, a child group over its parent,
`all` lowest) and refuses each name that breaks the form. A host with
`ansible_connection=local` is not a machine and is skipped. A value that is a Jinja expression
cannot be read by the check and counts as unset.

```bash
python3 ops/ci/check-machine-names.py                                 # the examples
python3 ops/ci/check-machine-names.py --inventory <overlay>/ops/ansible/inventory/mgmt-hosts.ini
python3 ops/ci/check-machine-names.py --self-test
```

The `ops-ci-guards` job in `ci.yml` runs the self-test and the check on every pull request. An
overlay adopting the convention first declares `goatnet_rung` and `site_name_code` for each
site and `machine_canonical_name` for each machine built before ADR 1282; until then the check
names every host it cannot pass.

## Renaming a machine

A machine is renamed when it is rebuilt, not before. Most identities do not depend on the host
name: anything derived from `site_id`, the Spock node name, the pgBackRest stanza and service
certificate names carry through a rename. A rename does touch:

- the OS host name;
- the NetBird peer name and its mesh DNS name (rename through the API to keep the mesh address);
- the Zenoh router ZID, seeded from `inventory_hostname`: pin `goat_zenoh_router_zid` before
  the rename to avoid a federation re-link;
- the Ansible `inventory_hostname` and every `hostvars[...]` reference;
- every allowlist that names the peer (`host_net_allowed_names`, the mesh-health peer classes of
  the founder).

When the rebuilt machine takes its canonical name, its inventory line drops
`machine_canonical_name` and its label drops the "host name today" line.

## The label

A durable label (laminated label-printer tape, or engraved) on the front and the top of the case,
and the same on the box:

| Line | Source |
|---|---|
| name, largest | the canonical name |
| role in words | `words` of the role in the vocabulary |
| rung, site, location | `goatnet_rung`, the site name code, `site_location` |
| port and MAC | the hardware tag's `port` in the vocabulary (Karbon: case port 1, `enp5s0`; Pi: its one wired port) and `goat_mac`, or a blank line to fill once the MAC is confirmed |
| host name today | the host name, for a machine with `machine_canonical_name` |
| model and serial (box only) | `goat_model`, and `goat_serial` or a blank line |

## The label sheet

`goatbuilder labels` writes the sheet from the inventory. It reads only the inventory and
writes one self-contained, print-ready HTML file per paper size, with a front label, a top label
and a box label for each machine of an inventory group (directly or through its child groups).
A PDF is made with the browser's print.

```bash
goatbuilder labels zagros_site --inventory ops/bootstrap/examples/zagros-host-site.ini --out /tmp
goatbuilder labels <site group>                       # the checkout's ops/ansible/inventory/mgmt-hosts.ini
goatbuilder labels <site group> --paper a4 --out <dir>
```

| Option | Default |
|---|---|
| `--inventory <file>` | `ops/ansible/inventory/mgmt-hosts.ini` of the checkout |
| `--group-vars <dir>` | the inventory's `../group_vars` |
| `--paper letter\|a4\|both` | `both`: `labels-<group>-letter.html` and `labels-<group>-a4.html` |
| `--out <dir>` | the current directory |

Before it writes anything, it holds every machine of the group to the name, with the rules of
`ops/ci/check-machine-names.py` (GB-473), and refuses a machine whose label cannot be filled
(GB-474): a site with no `site_location`, a machine with no `goat_model`, a model that
`hardware-classes.yaml` does not list or that its name's hardware tag does not list, or a
`goat_mac` that is not a MAC. The vocabulary and the platforms are carried in the binary; the
inventory is the deployment's.

## Who labels, and when

| When | Who | What |
|---|---|---|
| Before power-on | platform engineer | assigns each name in the site inventory and generates the label sheet |
| At unboxing | the site's technician | applies the name label to the front and top of the case and to the box |
| After power-on | platform engineer | matches each MAC to its name from the installer's boot log, records it as `goat_mac`, and tells the technician |
| After the match | the site's technician | adds the MAC line and sends one photo per labelled machine |
| At the record | platform engineer | records name, serial, MAC, switch port and photo in the site inventory and the team store |

A machine is not built until its label is verified against its photo.

Every network technician or administrator and every platform engineer or administrator carries a
label printer with durable (laminated) tape for site work.
