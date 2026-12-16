# The core pair's direct link

**Status:** designed, not built.

At a site whose LAN addresses are assigned by network gear the operator does
not control, Core A and Core B are joined by one cable of their own, and the
pair's replication and failover run on it. The link does not pass through the
site's router or switch, so it keeps working whatever that gear does.

It is one way to carry the first of the three site management links in
[node-topologies-and-replication-mechanisms.md](node-topologies-and-replication-mechanisms.md#the-site-management-links)
([ADR 1326](../adr/1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md)
decision 2). The link's rules do not change: it stays inside the site, admits
only its named peer by address in the host firewall, carries its own mutual
TLS, and NetBird is never its fallback.

## Why the address has to stay fixed

In the configuration ADR 1326 decision 8 designs, the pair depends on each
core finding the other at one address, in three places. None of the three is
built yet in this form; "Not built" below lists them.

| Where | What uses the address |
|---|---|
| The standby's connection | Core B dials Core A at `postgres_primary_lan_ip` |
| The primary's admission | `pg_hba.conf` on each core admits `replication` from the peer as a `/32` (`postgres_standby_lan_ip` on Core A) |
| Failover | VRRP is sent unicast to the peer (keepalived `unicast_src_ip` and `unicast_peer`), if an ADR restores VRRP on the cores (see below) |

When a core's LAN address is a lease from a router the operator cannot
configure, a changed lease stops the `/32` matching. With TLS required the
stream is then refused, the standby falls behind, and the operator's failover
has to find the new address first. A reservation on that router fixes the address only for as long as the
router's owner keeps it.

## The link

| Part | Rule |
|---|---|
| Cable | One Ethernet cable from Core A to Core B, on a port of each machine that carries nothing else. No router, switch or patch panel shared with other equipment |
| Addresses | A private `/30` set statically on the two ports. It overlaps neither the site LAN, the NetBird mesh range, nor any other route either core holds, so the connected route never captures LAN or mesh traffic. The site's group values declare the two addresses; `postgres_primary_lan_ip` and `postgres_standby_lan_ip` take them |
| What it carries | PostgreSQL streaming replication (TCP 5432, mutual TLS) between the two cores, and VRRP (IP protocol 112) only once an ADR restores it. Nothing else is admitted on the two ports |
| Host firewall | Each core admits that traffic from the other end of the `/30` only, on that interface only |

Every other machine of the site stays on the site LAN. The two observability
machines need an address there that does not change, so the site reserves one
for each. The two cores get a reservation each as well: it is how
observability and the break-glass node reach them.

The link has no automatic second path: ADR 1326 rejects one, because two paths
double the configuration and the firewall rules. If the cable or a port fails,
the operator replaces it, or repoints the pair at the cores' reservations.

A repoint keeps Core B's copy, and moves the declared addresses with it:

1. In the site's group values, `postgres_primary_lan_ip` and
   `postgres_standby_lan_ip` change to the two cores' reservation addresses.
   Left at the `/30`, the next role run on Core A fails its check that the
   standby streams from `postgres_standby_lan_ip`, and a later rebuild on Core B
   writes the `/30` address back into `primary_conninfo`.
2. Core A admits Core B's reservation address in `pg_hba.conf`, and its host
   firewall admits that address on TCP 5432 on the LAN interface.
3. Core A's server certificate names its reservation address, or Core B's
   `primary_conninfo` gives the name the certificate carries as `host` and the
   reservation as `hostaddr`, so `verify-full` still passes.
4. Core B's `primary_conninfo` names Core A's reservation; Core B restarts and
   resumes streaming from where it stopped.

Resuming holds only while Core A still has the WAL Core B needs. The pair uses
no replication slot and Core B has no `restore_command`, so that is certain
only within `wal_keep_size` (the role's default is 2 GB), and further back only
if another slot on Core A happens to keep that WAL. A Core B that Core A no
longer holds the WAL for needs a rebuild, and the rebuild replaces its copy.

Running the replication role on Core B is not a repoint: with the cable down
Core B is not streaming, so the role takes its rebuild path, which empties the
data directory before the new base backup. The role runs on Core B only once
the repointed stream is streaming, when it finds Core B healthy and skips the
rebuild, or when the copy is already lost.

## Failover today

`site-bootstrap.yml` and ADR 1010 make failover at full-profile sites
operator-fired (`pg_ctl promote` on Core B) and remove VRRP from the cores.
ADR 1326 decision 2 puts unicast VRRP between the cores back. The two ADRs
disagree; this document does not settle it. Until one ADR does, the link
carries replication, and failover is the operator's promote of Core B. If VRRP
is restored, it rides the link as the tables above show.

## Which sites use it

| Site | Pair's link |
|---|---|
| The operator selects and manages the router and the switch | The management LAN, with fixed addresses on the operator's own router; the direct link is optional and removes the switch from the pair's path |
| The LAN's addresses come from gear the operator does not control | The direct link. Reservations on that gear cover the observability machines and the cores' other reach |
| One core machine | No pair, so no link |

## Accept when

- With NetBird stopped on both cores and the site's switch powered off, Core B
  holds a current copy, and the operator's promote makes it primary when Core A
  is switched off.
- With the site's router replaced or its leases cleared, replication does not
  pause.
- From any address other than the peer's end of the `/30`, a connection to
  5432 (or a VRRP packet, once restored) on the two ports is refused.

## Not built

None of this is in any role: the interface's static address, the firewall
rule for it, the replication admission of the peer's `/30` address in
`pg_hba.conf`, certificate-verified TLS (`verify-full`) on the standby's
connection, unicast VRRP, and the acceptance checks; for the repoint, a step
that changes Core B's `primary_conninfo` without the role's rebuild path, the
firewall row admitting Core B's reservation on the LAN interface, and a Core A
certificate that names its reservation address. Today a pair at such a site replicates through
NetBird, with `postgres_primary_lan_ip` set to Core A's mesh address.
