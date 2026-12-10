# ADR 1299 — The network-gear connector is goat's own public component, and a deployment may still pin its own

| Field | Value |
|---|---|
| Status | Accepted (2026-12-05). Decided by the program coordinator for goatbuilder 1.0; confirmed by the maintainer on 2026-12-07, with the connector in goatbuilder 1.0. Reverting this change returns ADR 1280 decision 5 to force: the connector's image is the deployment's alone and the public VM run keeps a stand-in |
| Date | 2026-12-05 |
| Repo scope | Multi (goatstuff `ops/herd-connector/`, `ops/ansible/roles/herd-connector/`; goat core `ops/e2e/vm/types/network-jump.sh`) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md) (decision 5: the connector's image) |
| Related | [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (the network-jump class and the connector's reach), [ADR 0112](0112-tech-strategy-workload-shape-language-boundary.md) (Go for services) |

## TL;DR (for a layperson)

The network-gear jump box runs one program, the connector, which lets an approved person reach a site's switches and routers. Until now goat did not publish that program, so every deployment had to supply its own and goat's own tests ran an empty stand-in in its place. This decision makes the connector part of goat: written in Go, published from goatstuff as an open image, and tested end to end. A deployment can still run a connector it builds itself. Had we kept it private, goat could not show that the jump box works, only that the machine around it does.

## Context

[ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) puts the SSH egress to network gear on its own machine, the network-jump machine, which nothing on the mesh may reach. The connector on it dials the herd console, waits to be asked, and opens SSH to a device. [ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md) decision 5 left the connector's image to each deployment and said goatcore ships none, so the network-jump VM test (gate row J15) runs the pause image in its place and measures the machine, not the connector.

The connector that existed was written in TypeScript in a repository that is not published. It did not check a device's SSH host key, accepted any console in the trust domain rather than the console's own SPIFFE ID, could open more than one connection after a drop, acted on console frames without validating them, dropped keystrokes sent before a shell was ready, and opened a shell whatever mode the console asked for.

## Decision

1. **The connector is goatstuff's `ops/herd-connector/`, in Go.** One static binary with no CGO, on distroless static, run as a non-root user. It speaks the herd console's wire protocol v1 unchanged (hello, open, data, close, error as JSON frames on one WebSocket the connector dials), so herd's console needs no change.
2. **It holds these rules, each with a test in its module:** it accepts the console only by the console's exact SPIFFE ID (`HERD_CONSOLE_SPIFFE_ID`); it opens a session only when the device presents the host key declared for its address in known_hosts, and answers `hostkey_mismatch` otherwise; it runs one reconnect loop with capped exponential backoff and jitter; it validates every console frame and a bad frame ends only the session it names; it keeps keystrokes sent before the shell is ready, to a stated limit; it carries the `ssh` mode only and answers any other with `refused`.
3. **goatstuff publishes it.** `ghcr.io/usareur-af/herd-connector`, multi-arch (amd64, arm64), from goatstuff's image workflow, with a stand-in console and SSH device as `ghcr.io/usareur-af/herd-console-stub` for testing a deployed connector.
4. **A deployment may still pin its own.** The role keeps `herd_connector_image: "PENDING"` and refuses to deploy until the deployment pins an image by its index digest (GB-414, unchanged). The deployment chooses goatstuff's published image or one it builds; goatcore names neither as a default.
5. **The public VM test runs the published connector.** `ops/e2e/vm/types/network-jump.sh` runs the connector image, pinned by index digest, against the stand-in console and SSH device on the VM, and gate row J15 records what that run measured. This replaces ADR 1280 decision 5's "the public tree's VM run keeps the pause image" and "no public build of the connector is planned".

ADR 1280 decisions 1 to 4 are unchanged.

## Alternatives considered

- **Keep the connector private and fix it there.** The defects would be fixed, but no public test could run it and gate row J15 would stay measured in part. Rejected.
- **Publish the TypeScript connector.** It needs a Node runtime in the image and fixing it is most of a rewrite; Go gives one static binary with x/crypto/ssh and go-spiffe, both maintained upstream. Rejected.
- **Make goatstuff's image the role's default.** A default image moves when goatstuff publishes, and every deployment pins its images by digest in its own overlay already (ADR 1256). Rejected.

## Consequences

**Positive.**
- Gate row J15 can measure the connector itself: a VM run where the deployed container dials a console, opens a shell and is refused an unsupported mode.
- The six defects above are closed in the connector goat publishes, each by a test.
- A deployment without its own build can run goat's.

**Negative.**
- goatstuff owns the connector's security fixes and releases; a deployment that pins goatstuff's image takes a new digest to get one.
- The role now requires the console's SPIFFE ID, an SSH key and a known_hosts file on the host; a deployment that ran the earlier connector adds them before its next deploy.

## Assessor view (SCA-R)

Identification and authentication (IA-3, IA-9): the connector authenticates the console by its exact SPIFFE ID over mutual TLS and each device by its declared host key, and refuses both otherwise. Configuration management (CM-2, CM-14): the image is built from public source by a reviewed workflow and pinned by digest in each deployment. Access control (AC-3, AC-6) is unchanged: the connector authorizes nothing, and the console's checks under ADR 1131 decide who may open a session. No waiver is needed.

## Trigger conditions for revisit

- The herd console's wire protocol changes version.
- A mode other than `ssh` is needed on network gear.
- A deployment needs the connector to authorize, which ADR 1131 places on the console.
