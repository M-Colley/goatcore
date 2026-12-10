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

## Every name goat derives from a site

Measured at goatcore `6ce4ae2ad` (4 December 2026). Each row is one kind of name, what it is built
from, and every place that builds it. A place counted under "copies" holds its own copy of the rule
rather than reading the name from one source.

| Name kind | Form today | Built from | Built at (copies) | Consumer's allowed characters |
|---|---|---|---|---|
| Machine name | `<role>-<slot>-<env>-<site>-<hw>` | role, `router_role`, `goatnet_rung`, `site_name_code` else `site_id`, hw tag | `ops/ci/check-machine-names.py:52,183,206`; `crates/goatbuilder/src/labels.rs:307,363` (a port of the check) | `[a-z0-9]+` per field, 63 in all (DNS label) |
| Founder host name | `mgmt-<site>-01` | the `--site` argument or `site_id` | `crates/goatbuilder/src/standup.rs:264`; `ops/scripts/goat-standup.sh:297`; `crates/goatbuilder/src/joinnode.rs:2893`; `ops/ansible/lan-coredns-deploy.yml:46`; `ops/scripts/goatlite-render.py:869,1206` (5) | DNS label |
| `site_name` (per host) | host name with `mgmt-host-` cut, or `site_id`, or `<site>-a` | `inventory_hostname`, `site_id` | `ops/ansible/mgmt-host.yml:69`; `ops/ansible/roles/ory/defaults/main.yml:245`; `ops/scripts/goatlite-render.py:1206`; strip rules `mgmt-host-luks.yml:102` (`-[ab]$`) and `wg-cp0-rotate-bundles.yml:340` (`-[abc]$`) (5) | none checked |
| `site_id` | typed by hand | — | group_vars of each site; `goatlite-render.py:579`; joiners fall back to `--site` (`joinnode.rs:808,923`) or the group name (`ops/scripts/join-readiness.py:259`) | nine grammars disagree: `[a-z0-9]+` (machine name), `^[a-z][a-z0-9_-]*$` (`goatbuilder-v1.schema.json` `definitions/name`), `^[a-z][a-z0-9-]{1,23}$` (goatlite), `[a-z0-9][a-z0-9-]*` (`join-site-secrets.py:44`), one DNS label (`dashboard-oidc-client-at-hub.yml:171`), `^[a-z][a-z0-9-]+[a-z0-9]$` (`netbird-acl-bootstrap.yml:101`, `operator-onboard.yml:797`), `[A-Z0-9_]+` after upper-casing (`standup.rs:418`) |
| `site_name_code` | typed by hand | — | read only by the machine-name check and the label sheet | `[a-z0-9]+` |
| Ansible group | `<site_us>_hosts`, `<site_us>_<type>_hosts` | `site_id` or `--site`, `-` to `_` | about 30 places in `crates/goatbuilder/src` (standup, joinnode, reseed, bundle, targets, config, rollback, update), 4 shell, 3 Python, about 12 plays; reversed `_` to `-` in 9 places (`release_deploy.rs:403`, `push.rs:466`, `survey.rs:158`, `converger.rs:59`, `deploy-component.sh:303`, `join-readiness.py:259`, `standup-config-preflight.py:618`, `check-no-foreign-goatnet-config.py:159`, `rosenpass_revoke_and_reinvite.py:58`) | Ansible variable name; the reverse is lossless only if a site id holds no `_` |
| Spock node | `spock_node_name` when the site declares it, else `<site_us>` plus `_a` when `intra_site_pair` | `spock_node_name`, `site_id`, `intra_site_pair` | `roles/spock-mesh-peering/tasks/main.yml:106,127`; `roles/spock-hub-directives/defaults/main.yml:13`; `roles/postgres-encoding-migrate/tasks/preflight.yml:455`; `dashboard-oidc-client-at-hub.yml:119`; `grafana-oidc-client-at-hub.yml:100`; `crates/goatbuilder/src/joinnode.rs:1478-1495`; `ops/validation/generate-values.py:145` (8) | Postgres `name`, 63 bytes |
| Spock node, Kratos and Hydra | `<site_us>[_a]_<db>` | as above, plus the database | `roles/ory-narrow-repset/tasks/per_db.yml:38`; `per_subscription.yml:48,54` (3) | as above |
| Hand copies of a node name | `goatnet_site` (per host), `goatnet_hub_site` (per goatnet), keys of `goatnet_slot_ranges`, `goatnet_ory_site_kratos_admin_host_map[*].site` | typed by hand | read by `roles/goat-zenoh-portal`, `id-admin-console`, `onboard-runner`, `ory-narrow-repset/tasks/per_db.yml:162-192` (table `goat_hub_site`, setting `goat.hub_site`), `spock-hub-directives`, `filter_plugins/kratos_owner.py:18`; nothing compares them with the derived node name (`tasks/assert-admin-write-host.yml:100-121` checks only that they are present and distinct) | `^[A-Za-z0-9_.-]{1,63}$` (`internal/siteid/siteid.go:43`, three copies) |
| Spock subscription | `sub_<provider>_to_<subscriber>`; `ory_sub_<provider>_<db>_to_<subscriber>_<db>` | node names | `roles/spock-mesh-peering/tasks/per-database.yml:408,451`; `roles/ory-narrow-repset/tasks/per_subscription.yml:58,119`; `preflight.yml:470,476`; `generate-values.py:545,605-608`; alert selector `ops/monitoring/prometheus/rules/spock.yml:108,127` (`ory_sub_.*`) | Postgres `name`; a status poll compares text, so a name over 63 bytes never matches |
| Spock slot and replication origin | `spk_<db>_<provider>_<subscription, shortened with a hash>`, built by Spock | — | goat reads `sub_slot_name` from the catalog (`ops/scripts/spock-reseed.py:204-221`); test copies only (`ops/postgres/spock/tests/site-rebuild/run.sh:225`, `crates/goatbuilder/tests/join_node_reseed.rs:115`) | Postgres `name` |
| Change-journal origin | `cj_<origin>`, default origin the database name | `cj.start('<node>')`; the role `change-journal` sets it to the site's Spock node name | `ops/postgres/change-journal/sql/change_journal.sql:68-71,284-291`; `install.sh:8` | Postgres `name` |
| pgBackRest stanza, Hydra pairwise salt | `<site_name>-netbird`; `sha256('hydra-pairwise-' + site_name)` | `site_name` | `roles/pgbackrest/defaults/main.yml:37`; `roles/ory/templates/ory/hydra.yaml.j2:86` | stanza: file name; salt: any |
| Streaming standby application name | `postgres_primary_app_name`, `postgres_standby_app_name` | typed by hand | `roles/postgres-streaming-replication/defaults/main.yml` | Postgres `name` |
| Environment variable and secret prefix | `<SITE_UP>_<SUFFIX>` (upper case, `-` to `_`) | `site_id` or `--site` | about 25 code places (`standup.rs:346`, `joinnode.rs:827,922,1155,1293,1375,1562,2151,2196`, `goat-standup.sh:289,480,491`, `join-readiness.py:89`, `join-site-secrets.py:58`, `netbird-service-identities.py:132`, ...) and about 40 role defaults; hyphen kept by `roles/onboard-runner/defaults/main.yml:162` and `ops/ansible/obs.yml:657-703` | `[A-Z0-9_]` (POSIX shell) |
| 1Password item, NetBird service user | `{goatnet}-netbird`, `svc-{goatnet}-<x>`, `goat site {site} services` | `site_id` | `ops/netbird/service-identities.yaml:34-162`; `ops/scripts/newsite-secret-store.py:166` | item title: any; NetBird user: DNS-like |
| NetBird group | `<SITE_HY>-<SUFFIX>` (upper case, `-` kept) | `site_id` | `netbird_acl_taxonomy.yml:7`; `operator-onboard.yml:606`; `goat-coredns.yml:121`; `netbird-infra-peers.yml:94`; `roles/goat-zenoh-portal/defaults/main.yml:432`; `roles/goat-get/defaults/main.yml:452`; `roles/onboard-runner/defaults/main.yml:247`; `wg-cp0-rotate-bundles.yml:354`; `ops/warrant/membership.py:175`; `crates/goat-cli/src/cmd/warrant_membership.rs:557`; `joinnode.rs:2136`; `ops/scripts/lifecycle-sweep.py:618`; with `_` in place of `-`: `goatlite-render.py:1523,1547` | NetBird group name: any printable |
| NetBird nameserver group | `<site>-mesh-dns`, `<site>-handset-dns` | `site_id` or `--site` | `goat-coredns.yml:77`; `joinnode.rs:1291`; `goat-standup.sh:478`; `roles/mesh-coredns/defaults/main.yml:46` | as above |
| NetBird peer name of a person's device | `peer-<handle>[-<org>]-<site>-<date>[-<host>]` | `ops/identity/peer-name-grammar.yaml` (generated into Go and Rust) | hand mirrors: `operator-onboard.yml:964-1009,2034`, `reap-orphans.py:233`, `peer-attribution.py:133`, `goat-id-console meshstate.go:483`, `holds.go:492`, `goat-cli platform_admin.rs:1118`; off-grammar `rosenpass_revoke_and_reinvite.py:257` | DNS label |
| Service host name | `<svc>.<site_id>.<site_dns_zone>` | `site_id`, zone | 177 places in `ops/`; `crates/goatbuilder/src/update.rs:139`; parsed back by `crates/goat-cli/src/profile.rs:503` | DNS label per field |
| Mesh zone | `ops/dns/<site_id>/mesh-hosts`, `isitup.<site_id>.<zone>` | `site_id` | `ops/dns/generate-mesh-hosts.py:176,255,481`; LAN zone `joinnode.rs:2876-2893`, `lan-coredns-deploy.yml:43` | DNS label |
| Certificate identity | `urn:goat:<site_id>:infra:<svc>`, `urn:goat:<site_id>:org=`, `zenoh.<site>.netbird.<apex>` | `site_id` | `TEMPLATE-certs.yaml:66-114`; `roles/goat-zenoh-portal/defaults/main.yml:272`; `goatlite-render.py:798,1155` | URI |
| CA path, Zenoh stack, router leaf | `enrollment/ca/<site_id>/`, `<site_id>-zenoh`, `goat_router_leaf_site` | `site_id` | `roles/goat-zenoh/defaults/main.yml:9,293,297`; `zenoh_stack.rs:6,153` | path |
| Zenoh router ZID | `sha256(<inventory_hostname>\|<site_id>\|zenoh-router)[:32]` | host name, `site_id` | `roles/goat-zenoh/defaults/main.yml:156-158` | hex |
| SPIFFE trust domain and agent id | `<site_id>.<site_dns_zone>`; `spiffe://<td>/agent/<inventory_hostname>` | `site_id`, zone, host name | `roles/spire/defaults/main.yml:14,196`; `joinnode.rs:604` | DNS name |
| Door group match | prefix `<env_us>_` | env | `ops/scripts/generate-door-inventory.py:63` (env `zagros` also matches `zagros_dev_hosts`) | — |
| Label text | `rung <env> · site <site> · <location>` | fields split back out of the machine name | `labels.rs:509` | — |
| Deploy and verify ledgers | `/var/lib/goat/<component>/deploy-history.jsonl`, `ops/consistency/intent/<goatnet>/intent.json` | component; fleet-pins goatnet key | `rollback.rs:157`, `release_deploy.rs:586` | path; no site key |

### Defects these copies cause today

| # | Defect | Where |
|---|---|---|
| 1 | Turning on `intra_site_pair` renames a live Spock node (`<site>` to `<site>_a`), orphaning every subscription to it, unless the site declares `spock_node_name`, which every copy reads first; join-node requires it for a joining site's standby core and checks it against the A host's live node (GB-644). A site with neither still renames; the suffix names a machine for what is a site | the node-name copies above |
| 2 | The join validation expects the founder's node without `_a`, so a paired founder is always reported wrong | `ops/validation/generate-values.py:539` |
| 3 | `goatnet_hub_site` written without `_a` for a paired hub refuses every platform-admin grant and every directive; the role's own comment gives the unsuffixed form | `roles/spock-hub-directives/defaults/main.yml:9` against `group_vars/_examples/goatnet-hub.example.yml:12` |
| 4 | goatlite writes the NetBird prefix with `_`; every other reader expects `-`, and the portal's assertion fails for a hyphenated name | `goatlite-render.py:1523,1547` against `roles/goat-zenoh-portal/tasks/main.yml:162-171` |
| 5 | Two environment variable names keep the hyphen (`ZAGROS-DEV_ONBOARD_RUNNER_PORTAL_KEY`), which no shell can export | `roles/onboard-runner/defaults/main.yml:162`; `ops/ansible/obs.yml:657-703` |
| 6 | A hyphenated `site_id` with no `site_name_code` fails the machine-name check, and neither standup, join-node nor goatlite writes `site_name_code` or `goatnet_rung` | `check-machine-names.py:52` |
| 7 | A founder named by ADR 1282 fails the founder limit `mgmt-<site>-01*` | the five founder-host copies |
| 8 | Re-seed re-creates a Kratos or Hydra subscription with the provider's local interface (`host=postgres-a`), unreachable across sites | `ops/scripts/spock-reseed.py:663` |

A probe on Spock 5 (image `postgres-spock`, two instances, databases `netbird` and `kratos`, one node name in both
databases of an instance) replicated both ways in both databases: Spock prefixes slots and origins with the database
(`spk_netbird_beta_sub_beta74ae5d4`, `spk_kratos_beta_sub_beta74ae5d4`) and gives a name the same node id in every
database. A node name need not carry the database.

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
