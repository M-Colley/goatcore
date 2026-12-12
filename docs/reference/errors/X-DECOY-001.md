# X-DECOY-001: a decoy NetBird setup key would grant access, so the decoy run refused

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOY-001` is an error of `decoy.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOY-001` or `goatbuilder explain X-DECOY-001`.

## What it means

A decoy setup key (ADR 1247) grants nothing only while no NetBird access rule names the All group, which every peer joins, or the group the key puts its peer in, and no network route is distributed to either group without an access-control group. decoy.py found such a rule in GET /api/policies or such a route in GET /api/routes and named it. The plant run stops before it plants a setup key; the issued watch still records touches and writes goat_decoy_issued_key_exposed 1, which fires DecoyIssuedKeyExposed, and exits non-zero.

## Why it happens

- an access rule was written with All as a source or destination (NetBird's default policy does this)
- an access rule names the empty group the decoy key was minted for
- a network route is distributed to All (or the key's group) with no access-control group, so every peer gets the routed network without a policy

## What to do

One line per step or alternative:

```text
remove the All group, or the decoy key's group, from the rule the message names, in the NetBird dashboard or with PUT /api/policies/<id>
for a route: distribute it to a narrower group, or give it an access-control group (PUT /api/routes/<id>)
if that rule is needed as it is, revoke the decoy key (PUT /api/setup-keys/<id> with revoked true) and plant no setup key on this goatnet
run the decoy play again; the watch clears goat_decoy_issued_key_exposed on its next pass
```

## Read more

- [`docs/operations/decoy-layer-runbook.md`](../../../docs/operations/decoy-layer-runbook.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
