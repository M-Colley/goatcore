# ADR 1282 — A machine's name says its role, its pair slot, its goatnet's rung, its site and its hardware, and the machine wears it on a label

| Field | Value |
|---|---|
| Status | Proposed. The name check (`ops/ci/check-machine-names.py`) and its vocabulary (`ops/bootstrap/machine-names.yaml`) are built; the label sheet output of goatbuilder is designed, not built |
| Date | 2026-12-02 |
| Repo scope | goat core (`ops/bootstrap/machine-names.yaml`, `ops/ci/check-machine-names.py`, `docs/design/site-node-naming.md`, `docs/operations/bare-metal-install.md`); each deployment's overlay (its inventory) |
| Supersedes | [ADR 0311](0311-peer-naming-convention.md), on acceptance |
| Superseded by | — |
| Related | [ADR 0205](0205-intra-site-vrrp-failover.md) (`router_role` A and B), [ADR 1141](1141-four-node-host-site-baseline.md) (the core pair and the obs pair), [ADR 1183](1183-rescue-nodes-are-part-of-the-site-baseline.md) (break-glass and network-jump in every site), [ADR 1257](1257-every-machine-kind-is-a-goatbuilder-build-target-type-declared-as-data.md) (target types), [ADR 1261](1261-systems-are-named-and-placed-when-they-join-and-archived-with-what-brings-them-back.md) (names of field systems enrolled with `goat machine enroll`), [`site-node-naming.md`](../design/site-node-naming.md) |

## TL;DR (for a layperson)

A site's machines look identical: a shelf of the same small computers. This decision gives
every machine one name that says what it does, whether it is the active or the standby half of
a pair, which stage of the release ladder its goatnet is (dev, preprod or prod), which site it
is at, and what hardware it is, for example `core-a-prod-north-karbon`. The same name is the
machine's host name, its mesh name and its inventory name, and it is printed on a durable label
on the case and the box together with the address of the network port it is cabled on. We
assign the name before the machine is switched on, print the labels from the site's inventory,
and the technician at the site applies them. A check in CI refuses an inventory whose names
break the rule.

## Context

Two conventions were in force and disagreed. ADR 0311 named a mesh peer
`<role>-<site>-<nn>-<hw>`, with roles from an older mesh vocabulary (`infra`, `cp`, `router`).
`docs/design/site-node-naming.md` recommended `<site>-<role>-<ordinal>` for host-site nodes and
was enforced by nothing. Neither carried the goatnet's rung, so a dev machine and a prod machine
with the same role at the same place had names that differed only by a site id, or not at all.
Neither said how the two halves of a pair are told apart, and ADR 1141's roles (core, obs) and
ADR 1257's target types were in neither vocabulary.

On a bench and in a rack, a site's machines are the same model with the same case. Section 5 of
`bare-metal-install.md` asked for "hostname and first MAC" on the case. The first MAC is not
the port the machine is cabled on, and nothing said who prints the label, who applies it, or
when.

## Decision

### 1. The form

A machine's name is five fields, lower case, each `[a-z0-9]+`, joined by `-`, at most 63
characters:

```
<role>-<slot>-<env>-<site>-<hw>
```

| Field | Value | Read from |
|---|---|---|
| `role` | what the machine is: a key of `roles` in `ops/bootstrap/machine-names.yaml` | the vocabulary |
| `slot` | `a` or `b` for a paired role: the designed `router_role` A or B (ADR 0205), the role it is built as and not which half is live after a failover. Two digits from `01` for any other role (several relays, several sensors) | the host's `router_role`, for a paired role |
| `env` | the rung of the machine's goatnet: `dev`, `preprod`, `prod`, or `lab` for a goatnet on no rung | the site's `goatnet_rung` |
| `site` | the site's name code | the site's `site_name_code`, else its `site_id` |
| `hw` | a hardware tag: a key of `hw` in the vocabulary, which lists the `ops/bootstrap/hardware-classes.yaml` platforms it covers | the vocabulary |

Examples, all of the synthetic goatnet `zagros` at a site whose name code is `north`:
`core-a-prod-north-karbon` and `core-b-prod-north-pi` (the core pair), `obs-a-prod-north-karbon`,
`breakglass-01-prod-north-karbon`, `relay-02-prod-north-vm`.

The OS host name, the NetBird peer name and the inventory host name are the same string.

### 2. The vocabulary

`ops/bootstrap/machine-names.yaml` holds the rungs, the roles and the hardware tags:

- **Paired roles:** `core` and `obs` (ADR 1141).
- **Unpaired roles:** one per target type (`breakglass`, `jump` for network-jump, `tap` for
  network-tap, `fedboundary`, `simpleboundary`, `firstbite`, `processors` for goat-processors,
  `octopod`, `billie`, `phone`), `relay`, and the mesh roles carried from ADR 0311 (`infra`,
  `cp`, `router`, `sensor`, `test`). Each role has the words its label prints.
- **Hardware tags:** `karbon` (Karbon 801 and 802), `pi` (Raspberry Pi 5), `orin`, `thor`, `vm`,
  and ADR 0311's `nuc`, `pc`, `laptop`, `machine`. A tag names the persistent wired port its
  label carries the MAC of: Karbon case port 1, which the OS names `enp5s0`; the Pi's one wired
  port.

A role or tag a machine needs and the file lacks is added to the file in the same change that
first uses it. A name never leaves the form to fit a machine.

### 3. What the inventory declares

| Variable | Level | Meaning |
|---|---|---|
| `goatnet_rung` | site | `dev`, `preprod`, `prod` or `lab`; the `env` field. Required |
| `site_name_code` | site | the `site` field. When unset, the site's `site_id` is the code. It names the site in machine names only: `site_id`, and every secret and group name derived from it, are unchanged |
| `site_location` | site | the place in words, printed on the label's location line (designed, read by the label sheet) |
| `router_role` | host | `A` or `B` on a machine of a paired role; its `slot` is the same letter in lower case |
| `machine_canonical_name` | host | on a machine built before this decision: the name it takes when it is rebuilt |

### 4. Which machines

This decision names a goatnet's own machines: the ones its inventory lists and goatbuilder
builds. A person's device is named by the custody convention
(`peer-<handle>-…`, [`peer-identity-resolution.md`](../design/peer-identity-resolution.md)).
A field system enrolled with `goat machine enroll` is named by ADR 1261.

### 5. Existing machines are renamed only when they are rebuilt

A machine named before this decision keeps its host name until it is rebuilt. Its inventory
line declares `machine_canonical_name`, the check holds that name to the form, and its label
prints the canonical name with a line "host name today: <its host name>". A rename touches the
OS host name, the NetBird peer name and its mesh DNS name, the Zenoh router ZID seed (pin
`goat_zenoh_router_zid` first), the inventory host name and every `hostvars[...]` reference,
and every allowlist that names the peer (`host_net_allowed_names`, mesh-health peer classes);
[`site-node-naming.md`](../design/site-node-naming.md) keeps that list.

### 6. The check

`ops/ci/check-machine-names.py` refuses a host whose name (or `machine_canonical_name`) breaks
the form, uses a role, rung or tag outside the vocabulary, carries a slot that is not its
`router_role`, a number on a paired role or a letter on an unpaired one, a rung other than its
`goatnet_rung`, a site other than its site name code, or a name another host already has. It
reads INI inventories and their `group_vars`. CI runs it on `ops/bootstrap/examples/`; a
deployment runs it on its own inventory with `--inventory`.

### 7. The label

Every machine carries a durable label (laminated label-printer tape, or engraved) on the front
and on the top of its case, and the same on its box. The label carries:

1. the machine's name, largest;
2. its role in words (from the vocabulary);
3. the rung, the site name code and the location in words;
4. the persistent wired port it is cabled on (Karbon: case port 1, `enp5s0`; Pi: its one wired
   port) and that port's MAC, or a blank MAC line until the MAC is confirmed;
5. for a machine not yet renamed, "host name today: <host name>".

The box label adds the model and a line for the serial number.

The label sheet is generated from the site's inventory by goatbuilder, for Letter and A4 paper
(designed, not built; [`site-node-naming.md`](../design/site-node-naming.md) describes it).

### 8. Who labels, and when

| When | Who | What |
|---|---|---|
| Before power-on | platform engineer | assigns each machine's name in the site inventory and generates the label sheet |
| At unboxing | the site's technician | applies the name label to the front and top of the case and to the box |
| After power-on | platform engineer | matches each MAC to its name from the installer's boot log, records the MAC, and tells the technician |
| After the match | the site's technician | adds the MAC line to the label and sends one photo per labelled machine |
| At the record | platform engineer | records name, serial, MAC, switch port and photo in the site inventory and the team store |

A machine is not built until its label is verified against its photo.

### 9. The label printer is on every site checklist

Every network technician or administrator and every platform engineer or administrator carries a
label printer with durable (laminated) tape for site work. Each site build-out and hand-over
document lists it under what you need, and names the step at which a machine is labelled; the
label is applied at that step, never later.

### 10. Stale peers

ADR 0311's stale-peer cleanup stands unchanged: peers with no handshake in 30 days are reviewed,
and revoked unconditionally at 90 days; a retired peer is revoked with
`ops/ansible/scripts/revoke-peer.sh`.

## Alternatives considered

- **Keep ADR 0311's form.** It carries no rung and no pair slot, so `core-north-01-karbon` could
  be the dev or the prod core, and the active or the standby. Rejected.
- **Site first (`<site>-<role>-<ordinal>`, as `site-node-naming.md` recommended).** It sorts a
  peer list by site, but the role, which a technician looks for first, is buried, and it was
  never enforced. Rejected in favour of role first.
- **The site's `site_id` as the site field, always.** Site ids are chosen for configuration and
  secret names and often carry a goatnet prefix or differ from the name people use for the place.
  Renaming a site id changes secret names. A separate name code that defaults to the site id
  costs one optional variable and changes nothing else.
- **Two digits for pairs (`core-01`, `core-02`).** A number does not say which half is the
  designed active; `a` and `b` match `router_role` and are checked against it.
- **Rename every existing machine now.** A rename touches mesh DNS, the Zenoh router id,
  allowlists and the inventory, and is cheapest at a rebuild. The canonical name is declared now
  and printed on the label, so a machine is identifiable before it is renamed.

## Consequences

**Positive.** A peer list, an inventory and a physical shelf read the same way. A technician can
find the standby core of the dev goatnet by its label. A machine's cabled port and MAC are on
the case, so the installer's boot log can be matched to a machine without opening it. An
inventory that breaks the rule fails CI or the overlay's own run of the same script.

**Negative.** Names are longer (up to five fields). Each site declares `goatnet_rung`, and each
machine built before this decision declares its `machine_canonical_name` before an overlay can
run the check clean. A goatnet that moves rung renames its machines at their next rebuild.
Labelling adds a step and a photo per machine at each install.

## Assessor view (SCA-R)

The name and the label serve CM-8 (system component inventory): each component is identified
by one name across the OS, the mesh registry and the inventory, and is physically marked with it
and with its network identity (MAC). The recorded serial, MAC, switch port and photo serve CM-8
(accountability information) and support PE-3 and PE-16 checks of what is installed where. The
stale-peer cleanup carried from ADR 0311 serves AC-2 and IA-5. The name check is the control
that keeps the inventory conforming; its residual risk is a host added outside an inventory the
check reads, caught at the next stale-peer review.

## Trigger conditions for revisit

- A machine needs a role that cannot be written as one `[a-z0-9]` code.
- A site needs more than two members of a paired role.
- The release ladder gains or renames a rung.
- A host name limit below 63 characters is met on a platform in use.
