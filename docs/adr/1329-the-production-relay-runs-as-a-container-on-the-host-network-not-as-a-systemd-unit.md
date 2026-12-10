# ADR 1329 — The production relay runs as a container on the host network, not as a systemd unit

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-10 |
| Repo scope | goat core (`ops/ansible/roles/goat-relay/`, `ops/goat-relay/`) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 0709](0709-block-33-relay-rewrite-architecture.md) D3 and its amendment for systemd-native deployment |
| Related | [ADR 0207](0207-docker-compose-orchestration.md) (compose orchestration), [ADR 0859](0859-easy-rollback-engineering-principle.md) (easy rollback) |

## TL;DR (for a layperson)

ADR 0709 planned to run the Rust relay in production as a plain program
managed by the operating system's service manager, because a container on
its own private network cannot use the kernel's fast TLS path. What was
built instead runs the relay as a container that shares the host's network.
That gives the relay the same kernel view a plain program has, so the fast
path works, and the relay is deployed, pinned and rolled back the same way
as every other goat service. This ADR makes the written decision match what
runs.

## Context

ADR 0709 D3, as amended on 2026-05-01, decided that `goat-relay` ships as a
static binary with a systemd unit and a versioned tarball, and that the
docker role would retire after production rollout. The reason was kTLS: in a
bridged container the network namespace does not see the host's `tls` ULP
module (F-027), so the relay falls back to userspace TLS without saying so.
The amendment also needed the module loaded at boot (F-023).

Neither the systemd unit nor the tarball role was built. The relay runs from
`ops/ansible/roles/goat-relay/`: the role writes
`/etc/modules-load.d/goat-relay-tls.conf` and loads `tls` (F-023), then runs
the pinned image with `network_mode: host` (`tasks/main.yml`, the task
"F-027 — run goat-relay container with network_mode=host"). A host-network
container shares the host's network namespace, so it reads the same
`tcp_available_ulp` the host does and the kTLS path is taken. The two
invariants D3's amendment named are met in the container shape.

## Decision

1. Production `goat-relay` runs as a container from its digest-pinned image
   (`goat_relay_image`; `goat-relay` in `ops/pins/fleet-pins.yaml`, opt-in)
   with `network_mode: host`, deployed by the `goat-relay` role. This replaces the systemd-native shape in ADR 0709 D3's
   2026-05-01 amendment.
2. The role keeps both kTLS invariants: the `tls` module loaded now and at
   boot (F-023), and host networking (F-027). Changing the container to a
   bridged network breaks kTLS and is refused by this decision.
3. Rollback is a pin revert (`rollback: pin-revert` in the pin table, ADR
   0859), as for every other stateless component, not a unit-file edit.
4. The rest of ADR 0709 D3 stands: the relay is a separate process from the
   Go relay it replaced, and its process boundary is the container.

## Alternatives considered

- **Build the systemd unit and tarball role as D3 planned.** Rejected: it
  would add a second deployment and rollback path, with its own signing and
  distribution, for a workload the container shape already serves with kTLS
  working.
- **Bridged container with the module bind-mounted.** Rejected: the ULP list
  is per network namespace (F-027); a bind mount does not change it.

## Consequences

**Positive.** One deployment, pinning and rollback path for the relay and
every other service. The written decision matches the role a reader finds.

**Negative.** The relay container shares the host's network namespace, so
the namespace isolation a bridged container has is not there; the host's
firewall and the relay's own client authentication carry that boundary.

## Assessor view (SCA-R)

The relay's deployment is configuration-managed (CM-2, CM-3) by an ansible
role and a digest-pinned image, the same process as the rest of the stack
(SI-7, SA-10). Host networking removes the
container's network-namespace boundary (SC-7 at the host level), which the
host firewall and the relay's fail-closed client authentication cover.

## Trigger conditions for revisit

- The relay needs a kernel feature a container cannot reach even with host
  networking (AF_XDP or io_uring SQPOLL, ADR 0709 33C.1).
- The container runtime is removed from relay hosts.
