# Tutorial 2 — The first federated node

You will attach a second site to the goatnet from tutorial 1. The new site is a
**joiner**: it does not originate an account, a certificate authority or an
access policy; it receives the founder's by replication and serves the same
goatnet from a second place. `goatbuilder join-node` builds its machines, and
its run also changes the founder, once, so replication runs in both directions. You rehearse it on the worked example,
starting exactly where tutorial 1 ended, then run it on your hardware.

| | |
|---|---|
| Audience | A platform admin who has finished tutorial 1, or who runs an existing goatnet |
| Time | The rehearsal: ten minutes. The real run: a working day the first time |
| You need | A founder site whose acceptance gate is green, the `goatbuilder` binary, and the joiner's hardware |
| You finish with | Two sites serving one goatnet, replication proven in both directions, every record verified |
| Next | Tutorial 3, the boundary node for ally and partner sharing (sequenced; see the tutorial program) |

A goatnet federating with **another** goatnet, owned by someone else, is a
different act with its own trust model; that is tutorial 3's ground, not this
one. Here both sites belong to the same goatnet and the same owner.

## The four things that make a joiner different

1. **It declares itself a joiner.** Its site configuration says
   `goatnet_founder: false` and names the founder it attaches to
   (`join_founder_site`). The driver reads both from configuration, never from
   the command line: declaring it wrong seeds a second account into a
   replicated database.
2. **Its management stack runs in three passes.** Pass 1 brings the stack up
   without seeding an account. Pass 2 copies identity and mesh state from the
   founder. Pass 3 turns replication on. The passes cannot be reordered.
3. **It changes the founder.** The founder-side mirror (phase 6) adds the
   founder's half of the replication subscriptions. Without it, writes flow one
   way only.
4. **Its signal federates with the founder's.** A peer holds its signalling
   stream on one signal server; the two forward offers to each other over the
   mesh, with a relay-tunneled backup. Both sides are turned on in the same
   change, after replication
   ([signal-federation-pair.md](../design/signal-federation-pair.md)).

## Rehearse it on the fixture

The worked example's second step declares a joiner site, `beta`, attached to
`alpha`. Its records start where tutorial 1 ended: the founder's four machines
already carry their converged records, and publication serials continue from 6.
From a clone of `USAREUR-AF/hello-galaxy-goatenv`, drop the
`ops/goatbuilder/fixtures/goatnet-from-scratch/` prefix from the paths below.

First, see exactly what tutorial 2 declares, as a difference from tutorial 1:

```bash
diff ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder/goatbuilder.yaml \
     ops/goatbuilder/fixtures/goatnet-from-scratch/02-first-federated-node/goatbuilder.yaml || true
```

Then stand the joiner up on the fixture and read the whole goatnet's state. The
fixture rehearses the joiner with `standup --mock`, its one verb for a site; on
hardware, `join-node` builds the joiner's machines (below).


```bash
WORK="$(mktemp -d)/zagros"
cp -R ops/goatbuilder/fixtures/goatnet-from-scratch/02-first-federated-node "$WORK"
goatbuilder standup zagros --site beta --mock "$WORK" --ack "A Platform Admin" --yes
goatbuilder status --env zagros --mock "$WORK"
goatbuilder assay zagros --values ops/goatbuilder/fixtures/goatnet-from-scratch/02-first-federated-node/assay-values.yaml --plan
```

**Checkpoint 1.** The output of both blocks above, the `diff` first and then the
three commands, matches
`ops/goatbuilder/fixtures/goatnet-from-scratch/checkpoints/02-first-federated-node.txt`
apart from the milliseconds. Read it for four things:

- The difference adds one site (`role: joiner`, `joins: alpha`) and two
  components. That is the whole declaration.
- Phase 6 runs twice: once on the joiner (`[core] spock-subscriptions`) and once
  on the **founder's** machines (`[alpha/core] spock-mesh-wire`). The mirror is
  recorded where it happens, on `alpha-core-1` and `alpha-core-2`.
- `status` covers both sites: the founder's five components carried from
  tutorial 1 and the joiner's new ones, all converged. A joiner that broke the
  founder would show here.
- `assay --plan` for the joiner adds the federation layer: replication running
  both ways, the founder's rows present on the joiner, a sample published at
  the joiner received through the founder's router, and the one check that must
  be refused, site-local tables staying out of the replicated set.

The rehearsal proves the order of the phases, that the founder is touched, and
that every record is verified. It does not replicate a database; that is what
checkpoint 2 on hardware proves.

## Before the real run

If a newer `goatbuilder` release has come out since tutorial 1, take it and
move the checkout to its tag together (tutorial 1, step 1: the binary and the
checkout are one release). Your edits to tracked files, such as
`ops/pins/fleet-pins.yaml` and `netbird_acl_taxonomy.yml`, make a plain
`git checkout` refuse when the release changed the same files. Set them aside,
move, and put them back:

```bash
git fetch --tags origin
git stash push -m "my site before <new tag>"
git checkout <new tag>
git stash pop
```

Files you created, such as your site's group_vars, are untracked and stay
where they are. If `git stash pop` reports a conflict, the file holds both
versions between `<<<<<<<` and `>>>>>>>`: keep your values on top of the
release's, then `git stash drop`.

A founder built by tutorial 1, whose `ops/goatbuilder/goatbuilder.yaml`
`gen-config.py` wrote, then regenerates it from the new release's pins and
ladder; without it, `doctor` refuses the file as edited by hand (GB-613,
"`components:` differs from what its sources generate"):

```bash
python3 ops/goatbuilder/gen-config.py
```

A founder that started as a goatlite skips this: its ladder has no live rung,
so `gen-config.py` writes nothing and `doctor` makes no such check.

A founder that started as a goatlite has `goatlite.yaml` and no
`ops/goatbuilder/goatbuilder.yaml`, so `join-node` stops with GB-244. Grow it first, then declare the joining site in the grown config,
as the fixture's `02-first-federated-node/goatbuilder.yaml` does:

```bash
goatbuilder grow --yes
```

In `ops/goatbuilder/goatbuilder.yaml`, add `<joiner node>_hosts` to the
environment's `groups`, and the site under its `sites`. A config that
`gen-config.py` wrote (tutorial 1) has no `sites:` yet: add it under the
environment, after `groups`, with the founder site first (`role: founder`,
its classes) and then the joiner, as the fixture does. `sites:` is yours:
`gen-config.py` keeps it as you write it when it regenerates the file, and
`doctor` does not count it as a hand edit (GB-613). A site's group name is
its `site_id` with `-` written as `_`, then `_hosts`: the joiner `zagros-b`
has the group `zagros_b_hosts`, and its group_vars directory has the same
name. `<founder node>` and `<joiner node>` below are always written that way.

```yaml
    sites:
      - name: <founder-site>
        role: founder
        classes:
          core: {}
      - name: <joiner-site>
        role: joiner
        joins: <founder-site>
        classes:
          core: {}
```

The founder's entry lists the classes its site runs; a grown goatlite's config
already has it, so add only the joiner's.

1. **The joiner's declaration.** Nothing writes a joiner's group_vars for you:
   `ops/scripts/goatlite-render.py` and `ops/scripts/example-site.py` write a
   founder only. Start from a copy of the founder's:

   ```bash
   mkdir -p ops/ansible/group_vars/<joiner node>_hosts
   cp ops/ansible/group_vars/<founder node>_hosts/vars.yml ops/ansible/group_vars/<joiner node>_hosts/vars.yml
   ```

   Delete the copy's first line (`# generated by ops/scripts/goatlite-render.py
   ...`): the file is now yours, and the renderer never writes it. Copy
   `vars.yml` here, and `spire.yml` as below; the joiner's `pins.yml` comes
   from the item "The pins" below. In
   the copy, the site's own names become the joiner's: `site_id`,
   `site_id_upper`, `goatnet_site: <joiner node>`, and
   `goatlite_host: <joiner host address>`, the joiner's own machine, which
   its router and its goat context use. The copy also carries the founder's
   machine address in `lan_bind_ip` and `mesh_ip_a`. Set `lan_bind_ip` to the
   joiner's machine address. Set `mesh_ip_a` to the placeholder
   `"TBD_<JOINER>_MESH_IP_A"`: `join-node` records the joiner's mesh address
   there in phase 10, when the node has enrolled. A real address
   declared before then must already be in the router certificate's names, or
   phase 0 refuses with GB-503. Then each secret the
   file reads, `lookup('env', '<FOUNDER>_...')`, takes the joiner's prefix,
   `<JOINER>_...`: `join-site-secrets.py` makes the joiner's name of each
   shared secret resolve to the founder's value, and mints the rest. Then add
   `goatnet_founder: false`, `join_founder_site: <founder-site>` and
   `zenoh_stack: <joiner-site_id>-zenoh`, the name its data router and every
   health publisher read. Without these three, `join-node` refuses the plan
   with GB-361.
   Add `netbird_dashboard_oidc_client_id: "netbird-dashboard-<joiner-site_id>"`
   too, the joiner's own dashboard client: the copied `auth_audience` is built
   from it, so without it the joiner's management audience is the founder's, and
   the hub refuses to write the joiner's client (GB-476).
   Keep the copy's `netbird_version`: the joiner's machine installs the same
   NetBird client as the founder's, and a site that declares none is refused
   at the run's first phase (GB-624).

   The joiner runs its own SPIRE server, federated with the founder's, and its
   key service in standby. Copy the founder's `spire.yml` to
   `group_vars/<joiner node>_hosts/spire.yml` and change the founder's names to
   the joiner's: `spire_trust_domain`, the router trust file
   `spire_trust_sync_router_trust_file` and the router container in
   `spire_trust_sync_restart_containers` name the joiner's `zenoh_stack`, as
   the founder's name its own (GB-465). Both sites' `spire.yml` then declare
   SPIRE federation with each other: `spire_federation_enabled: true`,
   `spire_federation_publish_bundle_endpoint: true`,
   `spire_federation_bundle_host_bind` on the machine's mesh address, and a
   `spire_federates_with` entry for the other site (GB-467). Last, in
   `group_vars/<joiner node>_hosts/grant-keyd.yml`, set
   `grant_keyd_standby: true`: the founder's key service is the goatnet's one
   writer of keys (GB-487). `join-node --dry-run` names each missing line of
   these three, with the value it expects.

   The joiner also declares where its machines enrol on the mesh. A joiner
   enrols into the founder's NetBird, so this is the founder's enrolment name;
   a LAN goatlite renders none, and `join-node`'s phase 8 refuses a site
   without it:

   ```yaml
   mesh_enrollment_url: "https://netbird.<founder zone>:443"
   ```

   The port follows where the joiner's machine resolves that name
   (`ops/ansible/mesh-enroll-host.yml` refuses a pair that disagrees): `:443`
   when it resolves to another machine, the founder's box on a LAN or the
   relays on the internet; `:8443` only when it resolves to the machine
   itself. The joiner's machine does not ask the founder's LAN name server for
   it: on a LAN founder, `join-node`'s phase 9 writes the name, at the address
   the founder's zone file (`ops/dns/<founder-site>/<zone>.hosts`) gives it,
   into the machine's `/etc/hosts` before its enrolment checks.

   A joining site has no SPIRE agent of its own, so its fabric-health reads a
   static identity. In `group_vars/<joiner node>_hosts/fabric-health.yml`:

   ```yaml
   fabric_health_identity_source: "static"
   ```

   Without it, phase 0 refuses with GB-509. A founder rendered by a release
   before 0.18.2 also sets `fabric_health_identity_source: "spire"` in its
   `spire.yml`: delete that line from the joiner's copy, because `spire.yml`
   is read after `fabric-health.yml` and its value wins. GB-509 names the file
   whose value wins.

   `join-node` mints the joiner's key with the groups the founder's peer
   holds, so phase 10 fails unless the founder's box is on its own mesh. Check
   on the founder's box: `sudo netbird status` must show the management
   service connected. Phase 12 enrolled the box as root, so without `sudo` it
   answers "the connection belongs to another user". A goatlite founder on a LAN may not be: its box may have no
   NetBird client, and its `vars.yml` may have no `mesh_enrollment_url`. Then,
   before the run, give the founder's `vars.yml` the same
   `mesh_enrollment_url` line, install the NetBird client on the founder's box
   if it has none (the installer in tutorial 0, section 1), and enrol it by
   rerunning the founder's phase 12, which enrols a site's own hosts once the
   site declares that URL:

   ```bash
   ops/scripts/with-secrets goatbuilder standup <goatnet> --site <founder-site> --from 12 --to 12 --yes
   ```

   The two sites' data routers dial each other over the mesh, and each site
   declares the link in its own group_vars. A router dials the other router's
   mesh address, the `mesh_ip_a` recorded for each site (by `standup`'s
   phase 8 for the founder, by `join-node`'s phase 10 for the joiner). Name it by reference rather
   than copying the address, because a mesh address changes when a machine
   enrols again. In the joiner's `group_vars/<joiner node>_hosts/zenoh.yml`,
   name the founder's router:

   ```yaml
   goat_zenoh_connect_endpoints:
     - "tls/{{ hostvars['<founder host>'].mesh_ip_a }}:7447"
   ```

   In the founder's `group_vars/<founder node>_hosts/zenoh.yml`, name the
   joiner's router the same way:
   `"tls/{{ hostvars['<joiner node>'].mesh_ip_a }}:7447"`. For the example
   goatnet `zagros`, with its founder host `mgmt-zagros-01` and a joiner node
   `zagros-b-core-1`, the joiner names `hostvars['mgmt-zagros-01']` and the
   founder names `hostvars['zagros-b-core-1']`.

   On a LAN goatlite, each router listens on `goatlite_host`, where your goat
   contexts dial it. The `zenoh_listen_host_override` line that both sites'
   `vars.yml` carry from the renderer makes a router listen on every address
   once it names a peer router here, so the other router's dial to its mesh
   address arrives too. Keep that line as the renderer wrote it.

   The founder's router takes its entry when it is redeployed, and the
   joiner's mesh address exists only once `join-node` has recorded it in
   phase 10. `join-node` does not redeploy the founder's router, so the run
   below stops after phase 12, redeploys it, and resumes at phase 13, where
   the joiner's own router is deployed.

   Without the joiner's entry its router only listens, and no sample crosses
   between the sites: `join-node` refuses the plan with GB-602. Without the
   founder's entry, the founder's router denies the joiner's dial: GB-508.

   The joiner also needs its certificate manifest,
   `ops/enrollment/manifests/<joiner-site>-certs.yaml`. Phase 4 runs
   `mint-site-certs.sh <joiner-site>`, which mints the joiner's router and
   service certificates from it and stops when the file is missing. Start from
   a copy of the founder's:

   ```bash
   cp ops/enrollment/manifests/<founder-site>-certs.yaml ops/enrollment/manifests/<joiner-site>-certs.yaml
   ```

   In the copy, change the founder's site name to the joiner's in `site_id`,
   `out_dir`, every URI SAN (`urn:goat:<joiner-site>:...`), the site part of
   each DNS name (`zenoh.<joiner-site>.<founder zone>`; the zone stays the
   founder's), and the router's mesh address marker (`TBD_<JOINER>_MESH_IP_A`,
   filled from the joiner's `mesh_ip_a`). Leave the `ca:` block as it is. The
   joiner's certificates are signed by the founder's CA, whose root the plays
   read at `ops/enrollment/ca/<founder-site>/root-cert.pem`, so no CA is
   created for the joiner: `mint-site-certs.sh` refuses a joiner's manifest
   that names another CA, and never mints one for a joiner, with GB-588. The
   CA's encrypted key (the block's `root_key`) and the age identity that opens
   it must be on the machine that runs the joiner's `join-node`. In this tutorial
   that is the machine that stood up the founder.
   [`joiner-certs.yaml.example`](../../ops/ansible/group_vars/_examples/zagros_hosts/site-files/joiner-certs.yaml.example)
   is the result for a joiner `zagros-b` of the example goatnet `zagros`.
2. **The founder names the joiner.** The founder's configuration must list the
   joiner as a replication peer before the mirror runs. The driver cannot
   supply this; the configuration must. Both sites' groups are children of
   `[mgmt_hosts:children]` in `inventory/mgmt-hosts.ini`: replication finds its
   peers by walking that group, and the config preflight fails, naming the line
   to add, when a site running the management stack is missing from it. The
   joiner's group also lists its machine, in the same form as the founder's
   block in that file. For a joiner `zagros-b` of the example goatnet `zagros`,
   on one machine at `192.0.2.60`:

   ```ini
   [zagros_b_hosts]
   mgmt-zagros-b-01 ansible_host=192.0.2.60 ansible_user=ubuntu site_name=zagros-b-a router_role=A signal_uri=netbird.zagros.lan:443

   [mgmt_hosts:children]
   zagros_b_hosts
   ```

   `signal_uri` stays the founder's, and if the founder's group has a
   `[<founder node>_hosts:vars]` block, copy it as `[<joiner node>_hosts:vars]`.
   The joiner is reached through the founder's door: in
   `ops/ansible/inventory/doors.yaml`, list the joiner's machine under the
   founder's door, beside the founder's own, with the joiner's group as its
   `gv_group`. Phase 1 refuses a joiner with no door entry:

   ```yaml
       mgmt:
         - {name: mgmt-zagros-01, router_role: A, group: zagros_door_hosts, gv_group: zagros_hosts, landed: true}
         - {name: mgmt-zagros-b-01, router_role: A, group: zagros_door_hosts, gv_group: zagros_b_hosts}
   ```

   Both sites also name the goatnet's hub, the founder site, with the same
   `goatnet_hub_site: <founder node>` in their group_vars
   ([`goatnet-hub.example.yml`](../../ops/ansible/group_vars/_examples/goatnet-hub.example.yml)),
   and each names itself, `goatnet_site: <its own node>`. Both are Spock node
   names: the site's `site_id` with `-` written as `_`. A site with a name
   also declares each site's share of the portal's slot pool,
   `goatnet_slot_ranges: "<founder node>:0-499,<joiner node>:500-999"` for a
   pool of 1000 (`portal_slot_pool_size`), the same list at both sites. Without
   the hub no site can make a platform admin, the founder included: the
   identity store refuses the grant until the hub is named before `join-node`
   wires replication (its phase 13 records the hub at both sites). Without its
   own name, or without the ranges, the site's portal deploy refuses to run.
   A goatlite renders none of these. For a founder `meadow` and a joiner
   `meadow-b`, each one host, the founder's `vars.yml` adds

   ```yaml
   goatnet_hub_site: meadow
   goatnet_site: meadow
   goatnet_slot_ranges: "meadow:0-499,meadow_b:500-999"
   ```

   and the joiner's the same with `goatnet_site: meadow_b`. A site of one
   host is its `site_id` with `-` written as `_` and no `_a`; the example
   file's `zagros_a` is a site of two hosts. The render already sets
   `portal_slot_pool_size: 1000`. The founder reruns nothing for this now:
   the joiner runs no portal (item 5), `join-node` records the hub at both
   sites, and the founder's portal takes its name and range at its next deploy.
3. **The founder turns on replication.** A goatlite founder renders
   `participates_in_spock: false` and `inter_site_spock_topology: none`, so it
   has nothing for a joiner to subscribe to. In the founder's `vars.yml`, and
   the same in the joiner's with the founder's `site_id` as the peer:

   ```yaml
   participates_in_spock: true
   inter_site_spock_topology: explicit
   inter_site_spock_peers: [<joiner site_id>]
   ory_spock_enabled: true
   spock_mesh_databases:
     - name: netbird
       replication_sets: [netbird_mgmt]
       repset:
         name: netbird_mgmt
         tables: "{{ spock_mesh_netbird_mgmt_tables }}"
   ```

   Each site also names the address the other site reaches its Postgres at,
   `spock_mesh_publisher_host`. Without it a site's publisher host defaults to
   the name in its `signal_uri`, which the two sites share, so the joiner's
   pass 3 refuses with GB-441; the other site's Postgres must also be able to
   resolve the value. On a LAN pair, with no mesh between the machines, it is
   each machine's LAN address: the founder's `vars.yml` sets
   `spock_mesh_publisher_host: "<founder host address>"` and the joiner's
   `spock_mesh_publisher_host: "<joiner host address>"`. On a mesh it is the
   site's mesh address (ADR 1084).

   `ory_spock_enabled` gives the founder an Ory replication node; the
   `netbird_mgmt` set is the NetBird tables the seed copies and both sites
   then compare (ADR 1084 D1). `inter_site_spock_peers` names the other site
   for the `explicit` topology. `join-node` checks both sites for the other
   four, `participates_in_spock`, a topology other than `none`,
   `ory_spock_enabled` and the `netbird_mgmt` set, before phase 13 changes
   anything, and refuses, naming each missing value, with GB-417. Why each one is needed:
   [goatlite-growth.md](../design/goatlite-growth.md#5-the-database-one-site-to-two).
4. **INFRA reaches INFRA.** The founder's management host and the joiner's
   replicate over the mesh, and a management host is INFRA. A goatlite's first
   ACL has no INFRA-to-INFRA rule, since it has one management host. Add one
   to the founder's rules in `ops/warrant/rule-intents/netbird-acl.yaml`:

   ```yaml
   - name: "infra <-> infra (management hosts replicate)"
     description: "Each site's management host reaches the other's on any port (ADRs 1131, 1114)."
     sources: [INFRA]
     destinations: [INFRA]
     protocol: all
     action: accept
     bidirectional: true
   ```

   With `assay_probe_enabled` on, as a goatlite renders it, the config
   preflight that `join-node` runs in phase 3 also refuses a joining site with
   no assertions of its own. In the
   same file, under `netbird_acl_tests`, give `<joiner-site>:` the founder's
   assertions, plus one for the new rule:

   ```yaml
   netbird_acl_tests:
     <joiner-site>:
       # the founder's assertions, copied, then:
       - name: "management hosts reach one another"
         src: INFRA
         proto: any
         accept: ["INFRA:*"]
   ```

   Regenerate the matrix with `python3 ops/warrant/generate.py` and apply it to
   the founder with `goatbuilder standup <goatnet> --from 12 --to 12`. Without
   it, `join-node` refuses a core joiner with GB-442 before the node enrols.
5. **The pins.** The joiner's member group added to the goatnet's row in
   `ops/pins/fleet-pins.yaml`, with `absent: true` for components that are
   single-homed on the founder. The admin write components (portal, id console,
   onboarding runner) are single-homed only until
   [ADR 1165](../adr/1165-island-mode-multi-writer-every-site-admits.md) lifts
   their write class; their intended placement is every site. The model decides
   what the site runs from this membership, so `join-node` refuses a joiner
   whose group is in no goatnet's members (GB-582). For a goatlite, and a
   goatlite grown to a full goatnet, the goatnet's row is in
   `ops/pins/lite-pins.yaml`, where the render wrote it: add the joiner's group
   there. Then write the group's pins, which the plays read for the images they
   start:

   ```bash
   python3 ops/pins/generate-pins.py
   ```

   It writes `group_vars/<joiner node>_hosts/pins.yml`. If it reports the
   goatnet's intent signature stale, re-sign it with the command it prints.
6. **Signal federation, declared on both sides.** Each site's group_vars name
   the other's mesh address and federation hostname, the shared token by
   reference, the proxy and the ingress
   ([signal-federation-pair.md](../design/signal-federation-pair.md) §"What a
   federating pair declares"); the founder's relay inventory
   `inventory/<founder>-goat-relay-alias.ini` pins each federation hostname to
   its own node; the hostnames have A records over the relays, applied. Check
   with `ops/scripts/signal-federation-check.py <joiner-site> --resolve`. A
   joiner that stays off declares `signal_federation_absent_reason` instead.
   That is the LAN pair's case: a goatlite founder on a LAN has no relays, no
   public A records and no DNS-01 certificate, and its peers all home on the
   founder's signal. The joiner's `vars.yml` then says why, in its own words:

   ```yaml
   signal_federation_absent_reason: "one LAN, no relays: every peer homes on the founder's signal"
   ```

   Checkpoint 3's signal federation row then reads SKIP and prints this line.
7. **Reach.** The joiner's machines reachable for the first key seeding, and
   your laptop able to reach both sites: on the goatnet's mesh, or through its
   door (`join-node --via door`, below).
8. **The site's own names.** A joiner that runs its LAN DNS serves
   `ops/dns/<joiner-site_id>/<zone>.hosts`. Start from
   `group_vars/_examples/zagros_hosts/site-files/lan.hosts.example` and keep the
   founder's lines, then add every name the joiner serves at its own node's LAN
   address: `mgmt-<site_id>-01.<zone>` (GB-520) and `<service>.<site_id>.<zone>`
   for each service, `oauth2.<site_id>.<zone>` among them. The joiner serves its
   own sign-in under that name, and its dashboard sends every login there;
   `join-node` refuses a zone without it, naming the line to add (GB-584).
   Add the same lines of the joiner's own names to the founder's
   `ops/dns/<founder-site_id>/<zone>.hosts` too: every machine that uses the
   founder's LAN DNS, a laptop on the goatnet's mesh included, resolves the zone
   there, so a name only the joiner's file has resolves nowhere else. `join-node` refuses a
   founder's file that lacks one, listing each line to add (GB-615), and phase
   13 runs the founder's LAN DNS again so it serves them.

## Run it on your hardware

Your hardware is any machine you reach over the network: a physical board or a cloud host.

For a physical machine, the site practice is to name each machine in the inventory before power-on and to label it at unboxing, with durable (laminated) tape from a label printer ([`bare-metal-install.md` section 5](../operations/bare-metal-install.md#5-standards-for-every-node-it-will-move), [ADR 1282](../adr/1282-machine-names-and-labels.md)). It is practice, not a prerequisite: nothing in this tutorial checks for a label, and a machine without one joins the same way.

A joining site's first machine, and every later one, is built by `join-node`.
`standup` builds a founder site only: for a site whose group_vars say
`goatnet_founder: false` it stops before phase 1 with GB-611 and prints the
`join-node` command to run instead.

```text
goatbuilder doctor --env <env> --credentials
goatbuilder join-node <env> --site <joiner-site> --node <node-name> --class core --dry-run
```

The plan shows the joiner's passes and the founder-side mirror by name.

For a joining site's first core machine, the run stops after phase 12, when
the joiner's mesh address is recorded. Redeploy the founder's router so it
takes its entry for the joiner (step 1 of "Before the real run"), then resume
at phase 13. The founder host is the founder group's host in
`inventory/mgmt-hosts.ini`. The router's play reads the goatnet's secrets
(its slot salt among them), so it runs under `with-secrets`. Each `join-node`
run does too: its phases read the goatnet's secrets and the joiner's, which its
phase 3 writes, so the run that resumes at phase 13 reads them afresh:

```text
ops/scripts/with-secrets goatbuilder join-node <env> --site <joiner-site> --node <node-name> --class core \
  --address <its LAN address> --yes --to 12
(cd ops/ansible && ../scripts/with-secrets ansible-playbook -i inventory/mgmt-hosts.ini zenoh-deploy.yml -e target=<founder node>_hosts -l <founder host>)
```

Before you resume, give the machine that runs `join-node` a goat context for
each site and each site's operator. Phase 15's cross-site round trip runs as
each site's operator, through each site's router; a context missing there reads
`UNKNOWN`, which is never a pass, and phase 15 fails. On a goatlite, install all
four from the goatnet's certificate authority, on your laptop:

```text
ops/scripts/create-founder-identity.sh <founder-site>
ops/scripts/create-founder-identity.sh <founder-site> --operator
ops/scripts/create-founder-identity.sh <joiner-site>
ops/scripts/create-founder-identity.sh <joiner-site> --operator
```

The first is the context tutorial 0 installed, and running it again changes
nothing. The joiner's two read the joiner's `vars.yml` and its certificate manifest,
`ops/enrollment/manifests/<joiner-site>-certs.yaml`, and point each context at
the router on the joiner's `goatlite_host` (port 7447), or, at a joining site
that declares no `goatlite_host` (a full preset), on the `mesh_ip_a` that
`join-node` recorded at phase 10, which is why they are made now and not
before the run. If the joiner's
`vars.yml` still holds the founder's address there, the contexts reach the
founder's router, their `verified` lines still print, and the cross-site row
proves only one router: set it as in step 1 of "Before the real run".

The founder's two end `verified: goat --context <founder-site> status opens an
mTLS session to the router`. The joiner's two end `installed, not yet
verified` and exit 3: the joiner's router is deployed at phase 13, so nothing
answers there yet. The contexts are installed all the same, so go on: phase 15
uses them once phase 13 has deployed the router. After the run, check the
joiner's with `goat --context <joiner-site> status`, or run its two commands
again, which now end `verified`. The joiner's portal row reads N/A, naming
the gap: the joining site runs no portal yet, and the command records that in
the context. Resume the run:

```text
ops/scripts/with-secrets goatbuilder join-node <env> --site <joiner-site> --node <node-name> --class core \
  --address <its LAN address> --yes --from 13
```

A joining site takes the founder's bootstrap NetBird token: NetBird's users and
tokens replicate from the founder, so the joiner never logs in to its dashboard
first and never makes a token of its own. Keep the founder's
`<FOUNDER>_NB_API_TOKEN`, which the founder's phase 11 made, where `with-secrets`
reads it; `join-node`'s steps that call NetBird read it from there.

Resume after a fixed failure with `--from <phase>`, as in tutorial 1.

`join-node` turns signal federation on in phase 13, after the Spock passes, with
the federation rows of the phase 13 table below, from the federation gate to
the federation proof ([signal-federation-pair.md](../design/signal-federation-pair.md)).
A joiner that declares `signal_federation_absent_reason` gets the gate and a
SKIP line instead.

A further machine at a site that already joined runs the verb once, without
`--to` and `--from`.

Like `standup`, `join-node` draws its graph first and takes `--mode`; its
graph is still a chain of its phases, so both modes run the same order. It prints the path of its log, then each phase's
heading and `ok in <time>`, with a running line while a phase runs long. Add `-q` for failures only, `-v` to see the full
output of Ansible and the scripts, or `-vv` to see every command as well; the
log always holds everything
([chapter 10 of the goatbuilder book](../reference/goatbuilder/10-sites.md#what-a-run-shows)).

A laptop that is not on the goatnet's mesh adds `--via door`. Every play then
takes `inventory/mgmt-hosts.ini` with `inventory/doors-groupvars.ini`, never the
mesh inventory as well, and the plan's first line opens the door
(`ops/scripts/door-open.sh <env>`); a run opens it before phase 1.

Phase 1 checks the box answers over SSH at `--address`, and the run goes on:
one batch-mode connection that reaches the box's SSH server is enough, even when
the box refuses the login, because before phase 2 seeds your key a box that
takes only its first-login password refuses every batch login. A box that does
not answer stops the run at phase 1 with GB-314: reach it on the site LAN
(`ssh <user>@<address>`), pass its real address, and resume with `--from 1`.

Phase 2 seeds the SSH key only when the box needs it: it first tries
`ssh -o BatchMode=yes <user>@<address> sudo -n true`, and a box installed
unattended with your key and passwordless sudo passes that and skips the seed.
Phase 3, after the repository checks and before anything on the box changes,
reads the box's clock over ssh, read-only: `chronyc -c tracking`, else
`timedatectl show`. A Zenoh router refuses a timestamp more than 500 ms ahead
of its own clock, so a box that is not synchronized to an outside time source,
or is more than 250 ms off (`JOIN_NODE_CLOCK_BUDGET_MS` changes the budget), is
refused with GB-297; repair its time synchronization and resume with
`--from 3`. A box whose time service answers neither command is reported as
not verified, never as passed, and the run goes on.
Phase 6, the first WireGuard pass, is expected to fail on one check before
enrolment, the one that looks for `wt0`; any other failure stops the run.

### What join-node runs for a joiner's core machine

Phase 13 is the joiner's three passes, the founder-side mirror and signal
federation, in this order. Each step depends on the one before.

| Step | Play | What it does |
|---|---|---|
| Replication declared | `spock-join-replication-declared.yml -e join_check_node=<node> -e join_check_founder_group=<founder group>` | Read-only. Refuses (GB-417) a node or a founder whose own variables do not declare `participates_in_spock: true`, an `inter_site_spock_topology` other than `none`, `ory_spock_enabled: true`, and `spock_mesh_databases` pulling the `netbird_mgmt` set with the seed's tables (ADR 1084 D1): without them the mirror and the rewire below do nothing, and the seeded management tables would drift. A goatlite founder declares none of them until it grows ([goatlite-growth.md](../design/goatlite-growth.md#5-the-database-one-site-to-two)) |
| Pass 1 | `site-bootstrap-for.yml -e bootstrap_site=<joiner-site>` (or the site's own `<site>-bootstrap.yml`) with `participates_in_spock=false` | Brings the stack up with no account. Postgres initialises with the founder's cluster encoding, read from the founder; an existing cluster with a different encoding is refused |
| Ory | `ory-deploy.yml` | Creates the identity schemas the seed loads into |
| Pass 2 | `site-seed-from-peer.yml` | Installs the hub directive ledger on both ends, then copies identity and mesh data from the founder. Refuses an account that is already populated |
| Pass 3 | the same bootstrap play with `ory_spock_wire_subscriptions=false` | Turns on mesh replication both ways; for identity, creates the joiner's node and replication set only |
| Mirror | `spock-mesh-wire.yml --limit <founder group>` with `inter_site_spock_peers=[<joiner-site>]`, `ory_spock_reconcile_history=false` | The founder's half: its node, replication set and subscription to the joiner. No history reconcile yet |
| Rewire | `spock-mesh-wire.yml --limit <node>` | The joiner's identity subscription, then the history reconcile, which copies history both ways now that both halves exist |
| Federation gate | `ops/scripts/signal-federation-check.py <joiner-site> --peer <founder-site> --resolve --require-env` | Refuses a half-configured federation: one side on, a proxy with no peer address, an ingress without a token, crossed names, a missing relay pin or DNS record, the token not in the environment. Off with a declared reason passes, and the steps below are skipped |
| Federation, joiner | `signal-federation-transport.yml -e federation_site=<joiner-site>` | The token and the dual-path proxy; proves the running signal enforces the token |
| Federation, founder | the same with `-e federation_site=<founder-site>` | The founder's half, in the same run |
| Routers | `traefik-acme.yml`, joiner group then founder group | Each node's federation hostname router, and its own certificate served for that name (a stale DNS-01 record is cleared and Traefik restarted once before the step fails) |
| Tunnel | the founder's `<founder>-rathole-client.yml` (else `site-rathole-client.yml`) on the joiner group, with `inventory/hosts-<founder>.ini` | The joiner's tunnel to every founder relay |
| Relay pin | `relay-ingress-add-site.yml` with the founder's relay inventory and alias file | The joiner's backend and its federation-hostname pin on every relay; every dispatcher backend UP, a DOWN one's tunnel client restarted once before the step fails |
| Federation proof | `signal-federation-verify.yml -e federation_site=<joiner-site> -e federation_peer_site=<founder-site>` | Transport up from both nodes; an offer forwarded and delivered in at least one direction; a probe that could not run is named and fails the step |

`site_id` reaches every pass as a play variable, set by the wrapper. Never pass
`-e site_id=...`: an extra variable sets the site on every host in the
inventory, the peer walk then finds no other site, and a joiner that would wire
zero peers is refused rather than reported as passing.

An obs machine at a joiner site runs the baseline, LUKS and the observability
stack, and skips the utility leg (Forgejo, the pub/sub state-of-record
primary): the state of record stays with the founder, and the plan says so.

**A renamed machine keeps its backups.** Each machine's pgBackRest repository
passphrase is derived from the site's backup key and a per-machine seed. The
seed is the machine's inventory name the first time the backup play runs, and
it is recorded on the machine in `/etc/pgbackrest/cipher-seed` (root only; it
holds a name, not the key). Later runs read the recorded name, so renaming the
machine in the inventory leaves the passphrase, and the repository, as they
were. To re-key a machine on purpose, remove that file together with the
repository it keys.

**The scripts avenue.** For every machine at the joining site, the `join-node --dry-run` plan above
is the by-hand sequence: every phase prints the command it runs and the gate
that proves it, so the same steps can be run one at a time.

## Done means proven, not deployed

join-node's phase 15 runs the acceptance rows against the site's end state
(`endstate.py model <site>`, passed as `--endstate`): a row for a service the
site declares absent reads N/A, not FAIL.

**Make your laptop resolve the joiner's names first.** Phase 15's rows reach the
joiner's services from your laptop by their names, `<service>.<joiner-site_id>.<zone>`.
A laptop on the goatnet's mesh resolves the zone through the founder's LAN DNS,
which serves the joiner's lines once they are in the founder's zone file (item 8
of "Before the real run"). A laptop that resolves the founder's names from its
hosts file, as tutorial 0 sets it up, needs one more line, for the joiner: replace
`192.0.2.60` with the joiner's core machine's address, and `zagros` and
`zagros-b` with your founder's and joiner's names. **On your laptop:**

```text
echo '192.0.2.60 dashboard.zagros-b.zagros.lan auth.zagros-b.zagros.lan oauth2.zagros-b.zagros.lan portal.zagros-b.zagros.lan mgmt.zagros-b.zagros.lan zenoh.zagros-b.zagros.lan' | sudo tee -a /etc/hosts
```

**Checkpoint 2.** `goatbuilder assay <joiner-site>` is green for the joiner,
with the fresh-peer rows run from the joiner's network and a goat context for
each site on the machine that runs it. The cross-site round trip puts a
sample on `ops/xsite/**` as one site's operator, through its router, and
listens through the other site's, then the other way round: two routers of one
goatnet carry each other's samples only under `ops/**` and `attest/schema/**`
(ADR 1020), and the operator is who writes `ops/**`. It uses each site's
operator context, `<joiner-site>-operator` and `<founder-site>-operator`,
beside the contexts named after the two sites, `<joiner-site>` and
`<founder-site>`: the four you made before resuming the run at phase 13
("Run it on your hardware"). Without them its row is `UNKNOWN`, which is never
a pass, and the assay exits 3 (GB-048). Run the assay where they are installed.
On a goatnet whose identity console
issues welcome packages, each site's context can come from the package; a
joining site runs no portal until the goatnet opens a write class (gate row I4),
so until then its two contexts come from those commands, on the machine
that holds the goatnet's certificate authority. A context missing on the machine
that runs the row reads `UNKNOWN`, naming the context and the command that
installs it, never a failed link.
Add `--var goat_context=<name> --var goat_context_peer=<name>` to the assay
when your contexts are named otherwise; the operator contexts are then
`<name>-operator`. **Checkpoint 3**, the federation
evidence: every replication subscription reports `replicating` in both
directions (`goatbuilder assay <founder-site>` reads the founder's half); a write on the founder appears in the joiner's database; the
same deletion replicates back; and `signal-federation-verify.yml` passes, naming
which directions a forward proved (a direction whose target peer is homed on
the sender's own signal reports UNPROVEN until peers home on the joiner). The
assay's `fed-signal-federation-proven` row runs that play when the joiner sets
`federation_peers_for_a`, reads SKIP with the joiner's
`signal_federation_absent_reason` printed as written when it declares federation
off (and runs the play when both are set), and fails when it declares neither.

The write and the deletion have their own probe. It writes, so it is optional
on a live goatnet and runs only with `--write`:

```text
ops/validation/identity-roundtrip.sh --write \
  --founder <founder's Kratos admin URL> --joiner <joiner's Kratos admin URL>
```

It creates one inactive test identity, `goat-roundtrip-<stamp>-<random>@example.org`,
at the founder. It waits for that identity at the joiner, deletes it there,
and waits for the deletion to reach the founder. It passes on exit 0 with
`identity-roundtrip: PASS …`. It refuses, writing nothing, when the address
already exists. When it fails part way, it still deletes what it created and
says so. Each admin URL is that site's Kratos admin API, which the management
host publishes on `127.0.0.1:4434` only. Forward one local port to each site's
management host, in a terminal you leave open:

```text
ssh -N -L 14434:127.0.0.1:4434 <user>@<founder host> &
ssh -N -L 24434:127.0.0.1:4434 <user>@<joiner host> &
```

Then run the probe with
`--founder http://127.0.0.1:14434 --joiner http://127.0.0.1:24434`, and stop
both forwards when it is done (`kill %1 %2`). **Checkpoint 4:**

```text
goatbuilder status --env <env>
```

Both sites' machines name their declared refs, the founder's included.

## Undo

Re-run from the failed phase. Federation is turned off on both sides at
once (`federation_peers_for_a: ""` on each, then the transport play or
`mgmt-host.yml` on each node); one side alone leaves offers to the other's peers
undeliverable. Removing a joiner reverses the mirror on the
founder in the same change that removes the joiner from the pins and the
founder's peer list; never remove the joiner's machines while the founder still
subscribes to them.

## What you have now

One goatnet served from two places. Tutorial 3 adds a boundary node, which lets
the goatnet release data to an ally or partner who runs their own goatnet.
