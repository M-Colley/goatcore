# X-DECOYTUNE-002: the tuning harness refused a target, or the route-out proof did not show the range closed

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-002` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-002` or `goatbuilder explain X-DECOYTUNE-002`.

## What it means

The harness attacks only the range it builds and removes (ADR 1342 decision 1). Either the campaign file names something to attack (a target, an address or a list of hosts), or the route-out proof did not show every range machine cut off from the outside. A probe counts as no route only on a 5-second timeout or "Network is unreachable" or "No route to host". No provider was called.

## Why it happens

- the campaign file has a target, address, addresses or hosts field
- the range's network forwards to the outside: the isolated network or the host's forward-drop rule is missing
- an outside host answered (Connection refused): the range still has a route to it
- the probe could not run: bash or timeout is missing on the machine (rc 127), or the executor returned no rc line
- the control probe to an address in the range, such as the responder, did not connect

## What to do

One line per step or alternative:

```text
remove the field the message names; the range is described by campaign.range alone
rebuild the range on an isolated network and check the host's forward-drop rule before the next campaign
install bash and coreutils timeout on the range machine, and check that the harness can run commands on it
check that the responder is up and listening on the control port
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
