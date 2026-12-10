# ADR 1328 — NetBird's management and signal services answer on the site LAN for every peer, enrolled or not

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-10 |
| Repo scope | goat core: the LAN front door (`ops/ansible/templates/lan-traefik/`; its design is in goatcore #3327) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1326](1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md) decision 3 (exception 2), and decision 6 with a second named exception for a LAN-only goatlite |
| Related | [ADR 0206](0206-island-mode-by-construction.md) (island mode), [ADR 1273](1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) (a peer keeps the mesh when management is unreachable) |

## TL;DR (for a layperson)

A device joins a goat site's mesh by talking to NetBird's management and signal services. Those two services keep answering on the site's own network after the device has joined, because they are what set up and repair the mesh: if they could only be reached through the mesh, a broken mesh could not be repaired from inside the site. A small single-box goatlite that has not yet joined its own mesh also serves its data router on its LAN, and moves it to the mesh once it has a mesh address.

## Context

ADR 1326 decision 3 lets the site LAN serve a device that has not yet joined the mesh only what enrollment needs. NetBird's management and signal gRPC services are part of what enrollment needs, and a peer keeps using them for the whole of its life: it receives its network map and its peers' connection offers through them. If a joined peer reached them only through its own tunnels, a fault in the mesh would cut the peer off from the services that repair the mesh.

## Decision

1. NetBird's management and signal services answer on the LAN for every peer, enrolled or not: a control plane never rides the mesh it manages.
2. Exception 2 of ADR 1326 reads: the site LAN serves a device that has not yet joined the mesh only what enrollment needs, and NetBird's management and signal services, through which a device enrolls, remain its control channel on the LAN after it joins.
3. Every other service on the LAN front door stays as ADR 1326 decision 3 states it: enrollment only, for a device that has not yet joined.
4. A second named exception, to ADR 1326 decision 6: a LAN-only goatlite that has not yet joined its own mesh serves its data router to the goat contexts on its LAN, until `lite.mesh_ip` is set; then the router listens on its mesh address only.

## Alternatives considered

- **Management and signal over the mesh once a peer has joined.** Rejected: the peer would lose its control channel exactly when the mesh is the fault, and the only way back would be off the site.
- **A second, static WireGuard network for the control channel.** Rejected: it adds a key set and a rotation to protect a channel that already carries its own transport encryption and peer authentication, and it is one more thing that can fail during a mesh fault.

## Consequences

**Positive.** A site repairs its own mesh from inside the site. The rule and its exceptions name every path that does not ride NetBird.

**Negative.** The management and signal listeners on the LAN front door are reachable by every device on the site LAN, so their own authentication carries the whole of their protection there.

## Assessor view (SCA-R)

SC-7 is met by confining the LAN listeners to the site LAN front door and to the management and signal services. SC-8 and SC-13 apply to the management and signal channel as they do on every other path to those services. SC-37 is unchanged: the break-glass node's out-of-band path (ADR 1114) remains the way in when the site LAN itself is unavailable.

## Trigger conditions for revisit

- NetBird's client gains a way to receive its network map and peer offers without reaching management or signal, proven on a live goatnet.
- The LAN front door serves another service to joined peers.
- A goatlite keeps its data router on the LAN after `lite.mesh_ip` is set.
