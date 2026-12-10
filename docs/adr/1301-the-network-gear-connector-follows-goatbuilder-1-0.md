# ADR 1301 — The network-gear connector follows goatbuilder 1.0

| Field | Value |
|---|---|
| Status | Accepted (2026-12-07). Reverting this change returns ADR 1299's Status sentence to force: the connector in goatbuilder 1.0, and gate row J15 waits for it |
| Date | 2026-12-07 |
| Repo scope | goat core (`docs/design/goatbuilder-v1-gate.md`); goatstuff (`ops/herd-connector/`, when built) |
| Supersedes | [ADR 1299](1299-the-network-gear-connector-is-goats-own-public-component.md) in part: its Status sentence that places the connector in goatbuilder 1.0 |
| Superseded by | — |
| Related | [ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md) (the network-jump machine, decision 5: the connector's image), [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (the network-jump class and the connector's reach) |

## TL;DR (for a layperson)

The network-gear jump box runs one program, the connector, which lets an approved person reach a site's switches and routers. ADR 1299 decided that goat writes and publishes that program, and its status said it would be in goatbuilder 1.0. The connector is not built yet, and the 1.0 gate now closes the jump box's row on the machine around it, with a stand-in in the connector's place. This decision moves the connector to just after 1.0. What ADR 1299 decided about the connector itself is unchanged.

## Context

[ADR 1299](1299-the-network-gear-connector-is-goats-own-public-component.md) makes the connector goatstuff's `ops/herd-connector/`, in Go, published as an open image and tested on the network-jump VM in place of the stand-in. Its Status line records it as confirmed "with the connector in goatbuilder 1.0".

The goatbuilder 1.0 gate ([goatbuilder-v1-gate.md](../design/goatbuilder-v1-gate.md)) was decided on 2026-12-07 with gate row J15, the network-gear jump box at the CI tier, measured with the stand-in image and closed on its records. The connector run on the jump box in place of the stand-in moved to the gate's "Fast follow after 1.0" list, as the item "Part of J15, moved out of the gate 2026-12-07". The gate and ADR 1299's Status line now disagree on whether 1.0 includes the connector.

## Decision

**The network-gear connector follows goatbuilder 1.0.** goatbuilder 1.0 does not wait for it. Gate row J15 closes at the CI tier with the stand-in image, and the connector is the fast-follow item "Part of J15, moved out of the gate 2026-12-07" in [goatbuilder-v1-gate.md](../design/goatbuilder-v1-gate.md#fast-follow-after-10).

This supersedes only the sentence of ADR 1299's Status that places the connector in goatbuilder 1.0. ADR 1299's decisions 1 to 5 stand as the connector's design and apply when it is built. Until then, the public VM run of the network-jump type keeps the stand-in image, and a deployment pins its own connector image: the role refuses to deploy while `herd_connector_image` is unset or the role's placeholder (GB-414).

## Alternatives considered

- **Keep the connector in 1.0.** 1.0 would wait for a component that is not built, and J15 would stay open until goatstuff publishes the image and the VM run measures it. Rejected.
- **Rewrite ADR 1299's Status line.** An accepted ADR's text is the record of what was decided and when; a later decision that changes part of it is a new ADR that says so, and the index links the two. Rejected.

## Consequences

**Positive.**
- The 1.0 gate and the ADR series agree: J15 closes on the machine and its stand-in, and the connector is listed after 1.0.
- ADR 1299's design for the connector is kept unchanged for when it is built.

**Negative.**
- goatbuilder 1.0 ships with no connector of goat's own: a deployment that runs network-gear jump boxes supplies and pins its own image until goatstuff publishes one.
- The defects ADR 1299 lists in the earlier, unpublished connector stay the concern of any deployment that still runs it until then.

## Assessor view (SCA-R)

No control changes with this decision. Access control (AC-3, AC-6) stays with the console under ADR 1131, and the jump box's isolation stays ADR 1280's. Configuration management (CM-2, CM-14): a deployment's connector image is pinned by digest in its own overlay and refused when unset (GB-414), as before. No waiver is needed.

## Trigger conditions for revisit

- goatstuff publishes the connector image and the network-jump VM run measures it: the fast-follow item closes, and J15's record can name the connector.
- A deployment needs the connector in a release before goatstuff publishes it.
