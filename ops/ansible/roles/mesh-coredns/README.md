# mesh-coredns

Deploy CoreDNS as the per-site mesh-internal DNS server for `*.netbird.legacy.example`. Generic across every mgmt-host site.

## Why this exists

Bare `netbird.legacy.example` is **public** Cloudflare DNS — round-robin to VPS relays, used for first-contact peer enrollment.

`*.netbird.legacy.example` is **mesh-internal only** — services + per-site VIPs resolved by mesh CoreDNS, pushed to enrolled peers via netbird's nameserver group. **Cloudflare must NOT hold A/CNAME records for `*.netbird.legacy.example`.** This is the silent-control-plane invariant per ADR 0313 + ADR 0314.

This role replaces the previous NETHOST-only inline play (`ops/ansible/nethost-dns.yml`) with a parameterized, multi-site-capable role.

## What it does

1. Render `Corefile` from `templates/Corefile.j2` with the host's mesh IP as the listen address (NOT LAN IP — explicit assertion enforces).
2. Render `docker-compose.yml` from template.
3. Copy the canonical mesh-hosts zone file (`ops/dns/mesh-hosts`) to the host.
4. `docker compose up -d` (idempotent — re-runs are no-ops on healthy hosts).
5. Smoke-test via `dig` against a known record.

## Required variables

| Var | Required? | Description |
|---|---|---|
| `mesh_coredns_bind_ip` | **Yes** | Host's **mesh IP** (`100.X.Y.Z`), the netbird overlay address. Role refuses to run if empty or set to the LAN IP. |

## Optional overrides

| Var | Default | Description |
|---|---|---|
| `mesh_coredns_dir` | `/opt/goat/dns` | Where Corefile + zone + compose live |
| `mesh_coredns_image` | `coredns/coredns:1.11.3` | Pin per Block 13C / Chainguard procurement |
| `mesh_coredns_port` | `5353` | UDP port the resolver listens on |
| `mesh_coredns_bind_loopback` | true, false where lan-coredns runs on `mesh_coredns_port` | Whether mesh-dns also listens on 127.0.0.1. A host with a LAN name server on the same port leaves 127.0.0.1 to it. The role refuses (GB-581) an address another server already answers on: lan-coredns's, or the mesh IP at port 53, where the netbird daemon answers DNS. `goat-coredns.yml` runs the replica on 5353 |
| `mesh_coredns_zone_dir` | `{{ playbook_dir }}/../dns` | Source location for mesh-hosts file |
| `mesh_coredns_smoke_test_name` | `mgmt.{{ site_id }}.{{ site_dns_zone }}` | Known mesh record for post-deploy verification (per-instance; derives from site identity) |
| `mesh_coredns_forwarders` | `["1.1.1.1", "8.8.8.8"]` | Where a name outside the mesh zone is forwarded: CoreDNS `forward` destinations, in order. `[]` forwards nothing: the zone is answered and every other name gets NXDOMAIN. See [Outside forwarders](#outside-forwarders) |
| `mesh_coredns_negative_ttl` | `30` | With `mesh_coredns_forwarders: []`, how long a resolver caches this resolver's NXDOMAIN (the root zone's SOA minimum). Unused while forwarders are set |

## The host's own resolver

With `mesh_coredns_host_zone_route_enabled` (`goat-coredns.yml` sets it), the role writes `/etc/systemd/resolved.conf.d/50-goat-mesh-zone.conf` with `DNS=<mesh-dns's own address>:<port>` and `Domains=~<zone>`. A `DNS=` in the global `[Resolve]` section is a server for every name, not only for the zone: mesh-dns answers the zone and forwards every other name, and if it does not answer, resolved asks the next global server. It never names 127.0.0.1, which on a LAN site is lan-coredns, a server that forwards nothing and answers an outside name NXDOMAIN, which resolved takes as final.

### The enrollment apex on a management host

On a host that serves NetBird management, the role pins the enrollment apex (`mesh_coredns_mgmt_apex_fqdn`, by default `site_dns_zone`) to 127.0.0.1 in `/etc/hosts`, so the host's own NetBird client reaches management through local Traefik rather than through its own mesh address. The pin goes on only where the site's own management may take the client: a founder, or a joining site whose `signal_federation_proxy_enabled` is on. A joining site (`goatnet_founder: false`, or `join_founder_site` set) with signal federation off keeps the founder's apex, and the role removes a pin an earlier run wrote, because a pinned client reattaches to the joiner's own management and Signal, which reach the founder only through signal federation. A streaming standby (postgres-a in recovery) runs no management and keeps the public apex too. `tests/apex-pin-standby.sh` runs these tasks for each case; the acceptance row `mesh-dns-joiner-apex-not-loopback` checks a joiner's DNS host.

## Outside forwarders

`mesh_coredns_forwarders` names where CoreDNS sends a name that is not in the mesh zone. The default keeps the forwarders every goatnet ran before the variable existed. A goatnet that reaches no outside DNS service sets `mesh_coredns_forwarders: []`: no `forward` directive is rendered, and no query leaves the resolver. It is then the only source of answers, so the mesh-hosts file falls through to a zone file for the root, `mesh-root.zone` (rendered and mounted only then), that holds one SOA and one NS: a name the mesh-hosts file and the decoy stanzas do not hold gets NXDOMAIN, outside names and names under an extra name included. A resolver caches that NXDOMAIN for `mesh_coredns_negative_ttl` seconds (30 by default, the SOA's minimum), so a name added to mesh-hosts later is not taken for missing for long. Without the root zone, CoreDNS's hosts plugin would answer SERVFAIL, which a resolver retries or takes to another server. A goatnet that runs its own resolver lists it. The shape is in `ops/ansible/group_vars/_examples/mesh-dns-forwarders.example.yml`; the design is in [mesh-dns-redundancy.md](../../../../docs/design/mesh-dns-redundancy.md#outside-forwarders).

With handset DNS on (below), phones send every query here, so an empty list leaves them with mesh names only.

## Pre-requisites

- Docker + docker-compose plugin installed (handled by `mgmt-host-baseline.yml` → `docker-engine` role).
- Host has a netbird mesh IP — host must be **enrolled** into the mesh before this role runs.
- `ops/dns/mesh-hosts` populated locally (sourced from the NetBird API by the network host's peer-sync script).

## Wiring netbird's nameserver group

This role does NOT update netbird's nameserver group — that's a wrapper-level operation (per-site, may be additive across sites). The wrapper play should:

1. Mint or look up the per-site nameserver group via the netbird API.
2. Add this host's mesh IP + port to the group's `nameservers` list.
3. Set the group's domains to `["netbird.legacy.example"]`.
4. Set `groups` to the mgmt + observer ACL groups for the site.

See `ops/ansible/nethost-dns.yml` for the canonical wrapper pattern (single-site NETHOST) and `ops/ansible/mgmt-host-dns.yml` for the multi-site mgmt-host pattern.

## Standard usage in a wrapper play

```yaml
- name: Deploy mesh DNS on this site's mgmt-host
  hosts: "{{ target | default('mgmt_hosts') }}"
  become: true
  vars:
    mesh_coredns_bind_ip: "{{ mesh_ip }}"   # set per-host in inventory or group_vars
  roles:
    - role: mesh-coredns
```

## Handset nameserver group (ADR 1175, default-off)

NetBird documents match-domain nameserver groups as applied by desktop clients only. An iPhone resolved mesh names through `<site_id>-mesh-dns` anyway; Android is unmeasured. For the case where a phone does not, `goat-coredns.yml` can provision a second group, `<site_id>-handset-dns`: the same CoreDNS replicas, `primary: true`, no match domains, distributed only to `<SITE_PREFIX>-HANDSET` (declared in `netbird_acl_taxonomy.yml`, created by `netbird-acl-bootstrap.yml`, held by phones enrolled on a handset key beside OBSERVER). Every DNS query from a connected phone then reaches CoreDNS, which forwards non-mesh names upstream (`Corefile.j2`, `forward .`). Desktops keep the match-domain group. Switch it on per goatnet with `handset_dns_enabled: true` in group_vars and a `goat-coredns.yml` run; the play refuses if the HANDSET group is missing.
